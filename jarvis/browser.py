"""背景（headless）瀏覽器：開網頁、跑 JavaScript 後讀文字、必要時點擊。主人看不到視窗。

省 token：只回精簡文字（去掉空白、只留跟關鍵字有關的段落），不回 HTML 或截圖。
安全：只開 http(s) 的公開網址（不開本機和區網位址）、不下載檔案、不填表單；
點擊看起來是送出／登入／付款／購買的按鈕前，由呼叫端先問主人（looks_sensitive）。
瀏覽器閒置 5 分鐘自動關掉。
"""
from __future__ import annotations
import logging
log = logging.getLogger(__name__)

import asyncio
import ipaddress
import re
import socket
import time
from urllib.parse import quote_plus, urlparse

IDLE_CLOSE = 300
MAX_CHARS = 6000
_lock = asyncio.Lock()
_st: dict = {"pw": None, "browser": None, "ctx": None, "page": None, "used": 0.0, "links": [], "reaper": None}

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


async def _ensure():
    if _st["page"] and not _st["page"].is_closed():
        return _st["page"]
    from playwright.async_api import async_playwright

    if not _st["pw"]:
        _st["pw"] = await async_playwright().start()
    if not _st["browser"] or not _st["browser"].is_connected():
        _st["browser"] = await _st["pw"].chromium.launch(headless=True, args=["--disable-dev-shm-usage"])
    _st["ctx"] = await _st["browser"].new_context(
        locale="zh-TW", timezone_id="Asia/Taipei", accept_downloads=False, viewport={"width": 1280, "height": 900},
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36")
    await _st["ctx"].route("**/*", _route)
    _st["page"] = await _st["ctx"].new_page()
    _st["page"].on("dialog", lambda d: asyncio.ensure_future(d.dismiss()))
    _st["page"].on("popup", lambda p: asyncio.ensure_future(p.close()))
    if not _st["reaper"] or _st["reaper"].done():
        _st["reaper"] = asyncio.create_task(_reap())
    return _st["page"]


async def _reap():
    while True:
        await asyncio.sleep(60)
        if _st["browser"] and time.time() - _st["used"] > IDLE_CLOSE and not _lock.locked():
            await close()
            return


async def close() -> None:
    for k in ("ctx", "browser"):
        try:
            if _st[k]:
                await _st[k].close()
        except Exception:  # noqa: BLE001
            pass
    try:
        if _st["pw"]:
            await _st["pw"].stop()
    except Exception:  # noqa: BLE001
        pass
    _st.update(pw=None, browser=None, ctx=None, page=None, links=[])


_JS_LINKS = r"""() => {
  const out = [], seen = new Set();
  const vis = (e) => { const r = e.getBoundingClientRect(); return r.width > 2 && r.height > 2 && getComputedStyle(e).visibility !== 'hidden'; };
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


async def _read(page, find: str, max_chars: int, links: bool) -> dict:
    try:
        await page.wait_for_load_state("networkidle", timeout=6000)
    except Exception:  # noqa: BLE001  一直有連線的網站：就用目前的內容
        pass
    text = await page.evaluate("() => document.body ? document.body.innerText : ''")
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
        _st["used"] = time.time()
        page = await _ensure()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=25000)
        except Exception as e:  # noqa: BLE001
            raise BrowserError(f"打不開：{str(e).splitlines()[0][:200]}") from None
        r = await _read(page, find, max_chars, links)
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
    from .config import settings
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
    from .config import settings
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
            "yahoo": ("https://search.yahoo.com/search?p=" + quote_plus(query), _JS_YAHOO)}
    err = ""
    async with _lock:
        _st["used"] = time.time()
        page = await _ensure()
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
    return [], "", err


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
        page = _st["page"]
        if not page or page.is_closed():
            raise BrowserError("網頁已經關掉了，重新用 browse_page 開")
        _st["used"] = time.time()
        if item.get("href") and not item.get("form"):
            href = await asyncio.to_thread(_check_url, item["href"])
            await page.goto(href, wait_until="domcontentloaded", timeout=25000)
        else:
            loc = page.get_by_text(item["t"], exact=True).first
            try:
                await loc.click(timeout=8000)
            except Exception:  # noqa: BLE001
                try:
                    await page.get_by_role("button", name=item["t"]).first.click(timeout=5000)
                except Exception as e:  # noqa: BLE001
                    raise BrowserError(f"點不到：{str(e).splitlines()[0][:150]}") from None
            await asyncio.sleep(1.5)
        r = await _read(page, find, max_chars, links)
        _st["used"] = time.time()
        return r
