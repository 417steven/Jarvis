"""背景（headless）瀏覽器：開網頁、跑 JavaScript 後讀文字、必要時點擊。主人看不到視窗。

省 token：只回精簡文字（去掉空白、只留跟關鍵字有關的段落），不回 HTML 或截圖。
安全：只開 http(s) 的公開網址（不開本機和區網位址）、不下載檔案、不填表單；
點擊看起來是送出／登入／付款／購買的按鈕前，由呼叫端先問主人（looks_sensitive）。
瀏覽器閒置 5 分鐘自動關掉。

兩個瀏覽器互相補（主人 2026-12-27 決定）：開網頁先用 Chromium（快），被擋、打不開或讀到空白就換 Obscura
（Rust 寫的輕量瀏覽器，github.com/h4ckf0r0day/obscura）；搜尋先用 Obscura（Yahoo 會擋 Chromium），不行再換 Chromium。哪個網站適合哪個會記一小時。
程式放 data/bin/obscura（不在 git 裡；目前 v0.2.9，官方 release 的 obscura-x86_64-linux.tar.gz）。沒有這個檔就全部用 Chromium，要換回去把它移走就好。
"""
from __future__ import annotations
import logging
log = logging.getLogger(__name__)

import asyncio
import ipaddress
import json
import re
import socket
import time
from urllib.parse import quote_plus, urlparse

from .config import settings

IDLE_CLOSE = 300
MAX_CHARS = 6000
_lock = asyncio.Lock()
# on：開著的瀏覽器 {"chromium"／"obscura": {browser, ctx, page, proc}}；engine：現在這個網頁開在哪一個；pick：網站 → (適合的瀏覽器, 記到什麼時候)
_st: dict = {"pw": None, "on": {}, "engine": "", "pick": {}, "used": 0.0, "links": [], "reaper": None}
OBSCURA = settings.data_dir / "bin" / "obscura"

SENSITIVE = re.compile(
    r"送出|提交|確認訂|下單|訂購|購買|結帳|付款|支付|登入|登录|註冊|注册|刪除|轉帳|捐款|預約|訂位|報名|寄出|發布|發表|"
    r"submit|sign ?in|log ?in|sign ?up|register|checkout|check out|pay|purchase|buy|order|book now|reserve|delete|confirm|send|post",
    re.I)


class BrowserError(RuntimeError):
    pass


def _check_url(url: str) -> str:
    u = urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise BrowserError("只能開 http／https 網址")
    host = u.hostname
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise BrowserError(f"找不到這個網站：{host}") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified \
                or ip in ipaddress.ip_network("100.64.0.0/10"):
            raise BrowserError("不開本機或區網的位址")
    return u.geturl()


async def _route(route):
    req = route.request
    if req.resource_type in ("image", "media", "font"):
        return await route.abort()
    try:
        if req.is_navigation_request() and req.frame == req.frame.page.main_frame:
            _check_url(req.url)  # 轉址到區網也擋
    except BrowserError:
        return await route.abort()
    except Exception:  # noqa: BLE001
        pass
    await route.continue_()


async def _start_obscura(on: dict) -> str:
    """開 Obscura（程式記在 on["proc"]），回傳連線網址。只綁本機、隨機埠；不給它 JARVIS 的環境變數（裡面有金鑰）。"""
    home = settings.data_dir / "bin" / "obscura-home"
    home.mkdir(parents=True, exist_ok=True)
    ready = home / "ready.json"
    ready.unlink(missing_ok=True)
    on["proc"] = p = await asyncio.create_subprocess_exec(
        str(OBSCURA), "serve", "--port", "0", "--ready-file", str(ready), "--quiet", cwd=home,
        env={"HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "TZ": "Asia/Taipei"},
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    for _ in range(100):
        if ready.exists():
            return f"http://127.0.0.1:{json.loads(ready.read_text())['port']}"
        if p.returncode is not None:
            break
        await asyncio.sleep(0.05)
    raise BrowserError("Obscura 開不起來")


async def _guard(page) -> None:
    """Chromium：每一次轉址都再檢查一次位址（page.route 只看得到第一個網址，公開網址轉到區網會漏掉）。Obscura 自己會擋。"""
    cdp = await page.context.new_cdp_session(page)

    async def paused(e: dict) -> None:
        try:
            await asyncio.to_thread(_check_url, e["request"]["url"])
            await cdp.send("Fetch.continueRequest", {"requestId": e["requestId"]})
        except BrowserError:
            await cdp.send("Fetch.failRequest", {"requestId": e["requestId"], "errorReason": "Aborted"})  # 不用 AccessDenied：它的錯誤頁會打斷下一次開網頁
        except Exception:  # noqa: BLE001  頁面已經關了
            pass
    cdp.on("Fetch.requestPaused", lambda e: asyncio.ensure_future(paused(e)))
    await cdp.send("Fetch.enable", {"patterns": [{"urlPattern": "http*", "resourceType": "Document"}]})


async def _ensure(engine: str):
    on = _st["on"].get(engine)
    if on and on.get("page") and not on["page"].is_closed() and on["browser"].is_connected():
        return on["page"]
    if on and not (on.get("browser") and on["browser"].is_connected()):  # 斷線了：清乾淨再重開
        await close(engine)
    from playwright.async_api import async_playwright

    if not _st["pw"]:
        _st["pw"] = await async_playwright().start()
    on = _st["on"].setdefault(engine, {})
    if not on.get("browser"):
        if engine == "obscura":
            on["browser"] = await _st["pw"].chromium.connect_over_cdp(await _start_obscura(on), timeout=8000)
        else:
            on["browser"] = await _st["pw"].chromium.launch(headless=True, args=["--disable-dev-shm-usage"])
    on["ctx"] = await on["browser"].new_context(
        locale="zh-TW", timezone_id="Asia/Taipei", accept_downloads=False, viewport={"width": 1280, "height": 900},
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36")
    await on["ctx"].route("**/*", _route)
    page = await on["ctx"].new_page()
    if engine == "chromium":
        await _guard(page)
    page.on("dialog", lambda d: asyncio.ensure_future(d.dismiss()))
    page.on("popup", lambda p: asyncio.ensure_future(p.close()))
    on["page"] = page
    if not _st["reaper"] or _st["reaper"].done():
        _st["reaper"] = asyncio.create_task(_reap())
    return page


async def _auto(url: str, work, first: str = "chromium"):
    """work(page, engine, last) 先用 first 做，出錯（打不開、被擋、空白、逾時）就換另一個再做一次；換了才成功的網站記一小時。"""
    host = urlparse(url).hostname or ""
    pick, until = _st["pick"].get(host, ("", 0))
    if time.time() < until:
        first = pick
    order = [first, "obscura" if first == "chromium" else "chromium"] if OBSCURA.exists() else ["chromium"]
    for engine in order:
        last = engine == order[-1]
        try:
            async with asyncio.timeout(35):
                out = await work(await _ensure(engine), engine, last)
        except Exception as e:  # noqa: BLE001
            why = (str(e).splitlines() or [""])[0][:200] or ("太久沒反應" if isinstance(e, TimeoutError) else type(e).__name__)
            if engine == "obscura":  # 出過錯的分頁可能已經壞了：關掉，下次重開（約 0.3 秒）
                await close("obscura")
            if "private/internal" in why:
                raise BrowserError("不開本機或區網的位址") from None
            if last:
                raise BrowserError(why) from None
            log.info("%s 開 %s 不成，換另一個瀏覽器：%s", engine, host, why)
            continue
        if engine != order[0]:
            _st["pick"][host] = (engine, time.time() + 3600)
        return out


async def _reap():
    while True:
        await asyncio.sleep(60)
        if _st["on"] and time.time() - _st["used"] > IDLE_CLOSE and not _lock.locked():
            await close()
            return


async def close(engine: str = "") -> None:
    """關掉一個瀏覽器；不指定就全部關掉。"""
    for name in [engine] if engine else list(_st["on"]):
        on = _st["on"].pop(name, {})
        p = on.get("proc")
        if p and p.returncode is None:  # 先關 Obscura：它卡住時，下面的 close 才不會一直等
            p.kill()
            await p.wait()
        for k in ("ctx", "browser"):
            try:
                if on.get(k):
                    await asyncio.wait_for(on[k].close(), 5)
            except Exception:  # noqa: BLE001
                pass
        if name == _st["engine"]:
            _st.update(engine="", links=[])
    if engine:
        return
    try:
        if _st["pw"]:
            await _st["pw"].stop()
    except Exception:  # noqa: BLE001
        pass
    _st["pw"] = None


_JS_LINKS = r"""() => {
  const out = [], seen = new Set();
  const vis = (e) => { const r = e.getBoundingClientRect(); return r.width > 1 && r.height > 1 && getComputedStyle(e).visibility !== 'hidden'; };
  for (const e of document.querySelectorAll('a[href], button, [role=button], input[type=submit], input[type=button], summary')) {
    if (!vis(e)) continue;
    const t = (e.innerText || e.value || e.getAttribute('aria-label') || e.title || '').replace(/\s+/g, ' ').trim().slice(0, 60);
    if (!t) continue;
    const href = e.tagName === 'A' ? e.href : '';
    const k = t + '|' + href; if (seen.has(k)) continue; seen.add(k);
    const inForm = !!e.closest('form') && (e.type === 'submit' || e.tagName === 'BUTTON' || e.tagName === 'INPUT');
    out.push({t, href: href.slice(0, 200), form: inForm});
    if (out.length >= 300) break;
  }
  return out;
}"""


def _compact(text: str) -> list[str]:
    lines = []
    for ln in text.splitlines():
        ln = re.sub(r"[ \t 　]+", " ", ln).strip()
        if ln and (not lines or lines[-1] != ln):
            lines.append(ln)
    return lines


def _focus(lines: list[str], find: str, max_chars: int) -> str:
    keys = [k.lower() for k in re.split(r"[\s,，、|]+", find) if k]
    if not keys:
        return "\n".join(lines)[:max_chars]
    hit = [i for i, ln in enumerate(lines) if any(k in ln.lower() for k in keys)]
    if not hit:
        return "（頁面裡找不到這些關鍵字，以下是開頭）\n" + "\n".join(lines)[: max_chars // 2]
    keep: list[int] = []
    for i in hit:
        keep += [j for j in range(max(0, i - 2), min(len(lines), i + 3)) if j not in keep]
    out, last = [], -2
    for j in sorted(keep):
        if j != last + 1:
            out.append("…")
        out.append(lines[j])
        last = j
    return "\n".join(out)[:max_chars]


async def _settle(page) -> None:
    """等文字長完（長度幾乎沒變），大約 6 秒為限。不等網路全部安靜：有廣告的網站常常要等滿。"""
    last, same, end = -1, 0, time.time() + 6
    while time.time() < end:
        n = await page.evaluate("() => document.body ? document.body.innerText.length : 0")
        same = same + 1 if abs(n - last) <= last * 0.01 else 0
        if same >= (1 if n > 5000 else 2 if n > 1000 else 5):  # 字越少越可能還在載入，多等一下
            return
        last = n
        await asyncio.sleep(0.4)


async def _read(page, find: str, max_chars: int, links: bool, strict: bool = False) -> dict:
    await _settle(page)
    text = await page.evaluate("() => document.body ? document.body.innerText : ''")
    if strict and len(text.strip()) < 50:
        raise BrowserError("頁面是空白的")
    body = _focus(_compact(text), find, max_chars)
    _st["links"] = await page.evaluate(_JS_LINKS)
    out = {"title": (await page.title())[:120], "url": page.url[:300], "text": body}
    if links:
        out["clickable"] = [f"[{i}] {x['t']}" + (" (表單按鈕)" if x["form"] else "") for i, x in enumerate(_st["links"][:40])]
    return out


async def open_page(url: str = "", query: str = "", find: str = "", max_chars: int = 3000, links: bool = False) -> dict:
    max_chars = max(500, min(int(max_chars or 3000), MAX_CHARS))
    if not url and query:
        return await _search(query)
    if not url:
        raise BrowserError("要給 url 或 query")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    url = await asyncio.to_thread(_check_url, url)
    async with _lock:
        return await _goto(url, find, max_chars, links)


async def _goto(url: str, find: str, max_chars: int, links: bool) -> dict:
    _st["used"] = time.time()

    async def work(page, engine, last):
        try:
            r = await page.goto(url, wait_until="domcontentloaded", timeout=25000 if last else 15000)
        except Exception as e:  # noqa: BLE001
            raise BrowserError(f"打不開：{str(e).splitlines()[0][:200]}") from None
        if r and (r.status in (401, 403, 429) or r.status >= 500):
            raise BrowserError(f"這個網站擋住了（{r.status}）")
        out = await _read(page, find, max_chars, links, strict=not last)
        _st["engine"] = engine
        return out
    r = await _auto(url, work)
    _st["used"] = time.time()
    return r


_JS_GOOGLE = r"""() => [...document.querySelectorAll('#search a:has(h3)')].map(a => {
    const box = a.closest('div.g, div[data-hveid], div[data-ved]'); const s = box && box.querySelector('[data-sncf], .VwiC3b, [style*="-webkit-line-clamp"]');
    return {title: a.querySelector('h3').innerText.replace(/\s+/g, ' ').trim().slice(0, 120), url: a.href.slice(0, 300),
            snippet: s ? s.innerText.replace(/\s+/g, ' ').trim().slice(0, 160) : ''};
}).filter((x, i, all) => x.title && /^https?:/.test(x.url) && !/^https?:\/\/([^/]*\.)?google\./.test(x.url)
                        && all.findIndex(y => y.url === x.url) === i).slice(0, 8)"""

_JS_YAHOO = r"""() => [...document.querySelectorAll('#web li .algo, #web li .dd.algo, #web ol > li')].map(r => {
    const a = r.querySelector('h3 a, .compTitle a, a'); const s = r.querySelector('.compText, p');
    let h = a ? a.href : '';
    const m = h.match(/\/RU=([^/]+)\//); if (m) { try { h = decodeURIComponent(m[1]); } catch {} }
    const t = a ? (a.querySelector('h3') || a).innerText.replace(/\s+/g, ' ').trim() : '';
    return {title: t.slice(0, 120), url: h.slice(0, 300), snippet: s ? s.innerText.replace(/\s+/g, ' ').trim().slice(0, 160) : ''};
}).filter((x, i, all) => x.url && x.title && /^https?:/.test(x.url) && !/search\.yahoo\.com/.test(x.url)
                        && all.findIndex(y => y.url === x.url) === i).slice(0, 8)"""


async def _cse(query: str) -> list[dict]:
    """Google 官方 Custom Search API；沒設定金鑰或失敗（額度用完等）回空的。"""
    if not (settings.google_cse_key and settings.google_cse_cx) or time.time() < _st.get("cse_block", 0):
        return []
    import httpx
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get("https://www.googleapis.com/customsearch/v1",
                            params={"key": settings.google_cse_key, "cx": settings.google_cse_cx, "q": query, "num": 8, "hl": "zh-TW"})
        if r.status_code in (403, 429):  # 額度用完／沒權限：一小時內不再試
            _st["cse_block"] = time.time() + 3600
        r.raise_for_status()
    except Exception as e:  # noqa: BLE001
        log.info("Custom Search 失敗：%s %s", e, getattr(getattr(e, "response", None), "text", "")[:200])
        return []
    return [{"title": (i.get("title") or "")[:120], "url": (i.get("link") or "")[:300], "snippet": (i.get("snippet") or "").replace("\n", " ")[:160]}
            for i in r.json().get("items") or []]


async def _tavily(query: str) -> list[dict]:
    """Tavily 搜尋 API；沒設定金鑰或失敗（額度用完等）回空的。"""
    if not settings.tavily_key or time.time() < _st.get("tv_block", 0):
        return []
    import httpx
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post("https://api.tavily.com/search", headers={"Authorization": f"Bearer {settings.tavily_key}"},
                             json={"query": query, "max_results": 8, "search_depth": "basic"})
        if r.status_code in (401, 403, 429, 432, 433):  # 金鑰錯／額度用完：一小時內不再試
            _st["tv_block"] = time.time() + 3600
        r.raise_for_status()
    except Exception as e:  # noqa: BLE001
        log.info("Tavily 失敗：%s", str(e)[:200])
        return []
    return [{"title": (i.get("title") or "")[:120], "url": (i.get("url") or "")[:300], "snippet": (i.get("content") or "").replace("\n", " ")[:300]}
            for i in r.json().get("results") or []]


_CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


async def _browse_search(query: str, names: list[str]) -> tuple[list[dict], str, str]:
    """用背景瀏覽器開搜尋頁；回傳 (結果, 用哪個, 錯誤)。Google 跳驗證碼一小時內跳過。"""
    urls = {"google": ("https://www.google.com/search?hl=zh-TW&q=" + quote_plus(query), _JS_GOOGLE),
            "yahoo": ("https://tw.search.yahoo.com/search?p=" + quote_plus(query), _JS_YAHOO)}  # 國際版會擋 Obscura

    async def work(page, engine, last):
        err = ""
        for name in names:
            url, js = urls[name]
            if name == "google" and time.time() < _st.get("g_block", 0):
                continue
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=25000)
                if name == "google" and ("/sorry/" in page.url or await page.query_selector("#captcha-form, form#challenge-form")
                                         or "異常" in (await page.title()) + (await page.evaluate("document.body.innerText.slice(0,300)"))):
                    _st["g_block"] = time.time() + 3600
                    raise BrowserError("Google 要驗證碼")
                res = await page.evaluate(js)
                if not res:  # 有時頁面還沒長完：等一下再抓一次
                    await asyncio.sleep(1.5)
                    res = await page.evaluate(js)
            except Exception as e:  # noqa: BLE001
                err = str(e).splitlines()[0][:200]
                log.info("搜尋 %s 失敗：%s", name, err)
                continue
            if res:
                return res, name, ""
            log.info("搜尋 %s 沒結果：%s｜頁面：%s %s", name, query[:60], (await page.title())[:60],
                     (await page.evaluate("document.body.innerText.slice(0,150)")).replace("\n", " "))
        if err and engine == "obscura":  # 出過錯的分頁可能已經壞了
            await close(engine)
        return [], "", err

    async with _lock:
        _st["used"] = time.time()
        return await _auto(urls[names[0]][0], work, first="obscura")


async def _search(query: str) -> dict:
    """中文查詢：Yahoo → Tavily → Google；英文：Tavily → Google → Yahoo（主人 2026-12-20：Tavily 中文在地結果差）。"""
    if _CJK.search(query):
        order = [["yahoo"], "tavily", ["google"]]
    else:
        order = ["tavily", ["google", "yahoo"]]
    err = ""
    for step in order:
        if step == "tavily":
            res, name = await _tavily(query), "tavily"
        else:
            res, name, e = await _browse_search(query, step)
            err = e or err
        if res:
            return {"query": query, "engine": name, "results": res}
    raise BrowserError(f"搜尋失敗：{err or '沒有結果'}")


def looks_sensitive(item: dict) -> bool:
    return bool(item.get("form")) or bool(SENSITIVE.search(item.get("t", "")))


def link_item(target: str) -> dict:
    links = _st["links"]
    if not links:
        raise BrowserError("目前沒有開著的網頁，先用 browse_page")
    t = str(target).strip().lstrip("[").rstrip("]")
    if t.isdigit() and int(t) < len(links):
        return links[int(t)]
    hit = [x for x in links if x["t"] == t] or [x for x in links if t.lower() in x["t"].lower()]
    if not hit:
        raise BrowserError(f"頁面上找不到「{t[:40]}」可以點")
    return hit[0]


async def click(item: dict, find: str = "", max_chars: int = 3000, links: bool = False) -> dict:
    async with _lock:
        page = _st["on"].get(_st["engine"], {}).get("page")
        if not page or page.is_closed():
            raise BrowserError("網頁已經關掉了，重新用 browse_page 開")
        _st["used"] = time.time()
        if item.get("href") and not item.get("form"):
            return await _goto(await asyncio.to_thread(_check_url, item["href"]), find, max_chars, links)
        else:
            loc = page.get_by_text(item["t"], exact=True).first
            try:
                await loc.click(timeout=8000)
            except Exception:  # noqa: BLE001
                try:
                    await page.get_by_role("button", name=item["t"]).first.click(timeout=5000)
                except Exception as e:  # noqa: BLE001
                    if _st["engine"] == "obscura":  # 不自動用 Chromium 重點一次：按鈕可能已經按到，會重複送出
                        _st["pick"][urlparse(page.url).hostname or ""] = ("chromium", time.time() + 3600)
                        raise BrowserError("這個瀏覽器點不到。再用 browse_page 開一次同一頁（會改用 Chromium），再點") from None
                    raise BrowserError(f"點不到：{str(e).splitlines()[0][:150]}") from None
            await asyncio.sleep(1.5)
        r = await _read(page, find, max_chars, links)
        _st["used"] = time.time()
        return r
