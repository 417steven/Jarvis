"""NTU COOL（台大的 Canvas，cool.ntu.edu.tw）：只讀。

- NTU COOL 沒有開放存取權杖，改用主人在瀏覽器登入後的 session cookie，走 Canvas REST API，只發 GET。
- cookie 用 scripts/set_secret.sh NTU_COOL_COOKIE 貼（先試能不能用，能用才存），只存在這台的 data/ntu_cool.secret.json，只有主人讀得到。
  只收登入那一個，不收 _csrf_token：沒有它，NTU COOL 不接受交作業、發文這類寫入。
- 登入大約一天會過期。NTU COOL 回新的 cookie 就跟著換，keep() 每幾小時看一次，盡量不要因為放著而過期。
- 自動登入（主人 2026-12-28 同意）：scripts/set_secret.sh NTU_COOL_LOGIN 輸入台大帳密，登入成功才存在 data/ntu_cool_login.secret.json。
  過期後有人要查才登入。密碼只送 adfs.ntu.edu.tw；被拒絕一次就停，等主人重新輸入，免得一直試把帳號鎖住。
"""
from __future__ import annotations

import asyncio
import getpass
import json
import logging
import re
import sys
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

import httpx

from .config import settings
from .gmail import _html_to_text
from .storage import read_json, write_json

log = logging.getLogger(__name__)
_FILE = settings.data_dir / "ntu_cool.secret.json"  # {cookie 名稱: 值}；檔名有 secret，files.py 不會把它傳出去
_NAMES = ("canvas_session", "_normandy_session")  # Canvas 新舊版的 session cookie
_LOGIN = settings.data_dir / "ntu_cool_login.secret.json"  # {user, password, stop}；stop：被拒絕過，不再自動試
_ADFS = "https://adfs.ntu.edu.tw"  # 台大的登入頁：密碼只送到這裡
_lock = asyncio.Lock()
SETUP = ("請主人到 JARVIS 那台的終端機跑 bash ~/jarvis/scripts/set_secret.sh NTU_COOL_LOGIN，輸入台大帳號和密碼（之後會自動登入）。"
         "帳號密碼不要在對話裡說。")


class CoolError(RuntimeError):
    pass


class Expired(CoolError):
    pass


class Rejected(CoolError):
    pass


def configured() -> bool:
    return _FILE.exists() or _LOGIN.exists()


class _Form(HTMLParser):
    """頁面上第一個表單：送去哪、有哪些欄位。"""

    def __init__(self, html: str):
        super().__init__()
        self.action, self.fields, self.types = None, {}, {}
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and self.action is None:
            self.action = a.get("action") or ""
        elif tag == "input" and a.get("name"):
            self.fields[a["name"]] = a.get("value") or ""
            self.types[a.get("type") or "text"] = a["name"]


async def _sign_in(user: str, password: str) -> dict:
    """用台大帳密登入，回傳 session cookie。被拒絕丟 Rejected；還沒送密碼就不對勁的丟 CoolError。"""
    base = settings.ntu_cool_url.rstrip("/")
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(base + "/login/saml")
        page = r.headers.get("location", "")
        if not page.startswith(_ADFS + "/"):
            raise CoolError("NTU COOL 的登入流程跟以前不一樣了，先不送密碼")
        r = await c.get(page)
        f = _Form(r.text)
        to = r.url.join(f.action or "")
        if r.status_code != 200 or "password" not in f.types or "text" not in f.types or not str(to).startswith(_ADFS + "/"):
            raise CoolError("台大的登入頁跟以前不一樣了，先不送密碼")
        r = await c.post(to, data={**f.fields, f.types["text"]: user, f.types["password"]: password})
        for _ in range(5):  # 登入成功可能先轉址：自己用 GET 跟，密碼不會再送一次，也不會跟到別的網站
            if not r.is_redirect:
                break
            to = r.url.join(r.headers["location"])
            if not str(to).startswith(_ADFS + "/"):
                raise CoolError("台大的登入頁轉去別的網站，停下來了")
            r = await c.get(to)
        if r.status_code >= 400:
            raise CoolError(f"台大的登入頁暫時有問題（{r.status_code}）")
        f = _Form(r.text)
        if "SAMLResponse" not in f.fields:
            raise Rejected("台大沒有讓這組帳號密碼登入")
        if not (f.action or "").startswith(base + "/"):
            raise CoolError("登入後要回去的不是 NTU COOL，停下來了")
        r = await c.post(f.action, data=f.fields)
        got = {k.name: k.value for k in c.cookies.jar if k.name in _NAMES}
    if not got:
        raise CoolError(f"台大登入成功，但 NTU COOL 沒有給登入狀態（{r.status_code}）")
    return got


async def login_password(user: str, password: str) -> str:
    """主人輸入的台大帳密：登入得了才存。回傳帳號的名字。"""
    me = await _fetch("/users/self", None, 1, await _sign_in(user, password))
    write_json(_LOGIN, {"user": user, "password": password})
    return str(me.get("name") or "（沒有名字）")


async def _relogin() -> None:
    d = read_json(_LOGIN, {})
    if not d or d.get("stop"):
        raise Expired(("台大不接受之前存的帳號密碼（可能改過密碼），已經停止自動登入。" if d else "NTU COOL 的登入過期了。") + SETUP)
    try:
        await _fetch("/users/self", None, 1, await _sign_in(d["user"], d["password"]))
    except Rejected:
        write_json(_LOGIN, {**d, "stop": True})
        log.warning("NTU COOL 自動登入被拒絕，停止自動登入，等主人重新輸入")
        raise Expired("台大不接受存的帳號密碼（可能改過密碼），已經停止自動登入，免得帳號被鎖。" + SETUP) from None
    log.info("NTU COOL 自動登入成功")


async def _get(path: str, params: list[tuple[str, str]] | None = None, pages: int = 3) -> list | dict:
    used = read_json(_FILE, {})
    if used:
        try:
            return await _fetch(path, params, pages, used)
        except Expired:
            pass
    async with _lock:
        if read_json(_FILE, {}) == used:  # 好幾個同時過期：只登入一次
            await _relogin()
    return await _fetch(path, params, pages, read_json(_FILE, {}))


async def _fetch(path: str, params: list[tuple[str, str]] | None, pages: int, cookie: dict) -> list | dict:
    url = settings.ntu_cool_url.rstrip("/") + "/api/v1" + path
    out: list = []
    jar = httpx.Cookies()  # 綁網域：下一頁的網址就算指到別的網站，cookie 也不會跟過去
    for k, v in cookie.items():
        jar.set(k, v, domain=httpx.URL(url).host)
    async with httpx.AsyncClient(timeout=20, cookies=jar, headers={"Accept": "application/json"}) as c:
        for _ in range(pages):
            r = await c.get(url, params=params)
            # 沒登入時 /users/self 回的是 404，其他的回 401 或轉去登入頁
            if r.status_code == 401 or r.is_redirect or r.status_code == 404 and path.startswith("/users/self"):
                raise Expired("NTU COOL 的登入過期了。" + SETUP)
            if r.status_code >= 400:
                raise CoolError(f"NTU COOL 回 {r.status_code}：{r.text[:200]}")
            data = json.loads(r.text.removeprefix("while(1);"))  # 用 cookie 登入時 Canvas 可能在前面加這段
            now = {k.name: k.value for k in c.cookies.jar if k.name in _NAMES}
            if now and now != read_json(_FILE, {}):
                write_json(_FILE, now)  # 新的登入，或 NTU COOL 換了新的 cookie（write_json 存的檔只有主人能讀）
            if not isinstance(data, list):
                return data
            out += data
            nxt = r.links.get("next", {}).get("url")
            if not nxt:
                break
            url, params = nxt, None
    return out


async def login(raw: str) -> str:
    """主人貼的 cookie（只有值，或整串 Cookie 標頭都可以）：試得通才存。回傳帳號的名字。"""
    raw = raw.strip().strip("\"'")
    got = dict(re.findall(rf"\b({'|'.join(_NAMES)})=([^;\s\"']+)", raw))
    if not got and not re.fullmatch(r"[\w%+/=.~-]{20,}", raw):
        raise CoolError("這看起來不像 NTU COOL 的 cookie，什麼都沒改")
    for c in [got] if got else [{n: raw} for n in _NAMES]:
        try:
            return str((await _fetch("/users/self", None, 1, c)).get("name") or "（沒有名字）")
        except Expired:
            pass
    raise CoolError("NTU COOL 不接受這個 cookie（複製不完整，或已經過期），什麼都沒改")


async def keep() -> None:
    while True:
        if cookie := read_json(_FILE, {}):
            try:
                await _fetch("/users/self", None, 1, cookie)
            except Expired:
                log.info("NTU COOL 的登入過期了，下次要查時再登入")
            except Exception as e:  # noqa: BLE001 — 斷線之類的，下次再看
                log.info("NTU COOL 這次沒連上：%s", type(e).__name__)
        await asyncio.sleep(4 * 3600)


def _text(html: str | None, limit: int = 1500) -> str:
    return _html_to_text(html or "")[:limit]


async def courses() -> list[dict]:
    data = await _get("/courses", [("enrollment_state", "active"), ("per_page", "50"), ("include[]", "term")])
    return [{"id": c["id"], "name": c.get("name"), "code": c.get("course_code"), "term": (c.get("term") or {}).get("name")}
            for c in data if c.get("name")]


async def todo() -> list[dict]:
    """還沒交、快到期的作業和測驗。"""
    data = await _get("/users/self/todo", [("per_page", "50")])
    out = []
    for t in data:
        a = t.get("assignment") or t.get("quiz") or {}
        out.append({"type": t.get("type"), "course": t.get("context_name"), "title": a.get("name") or a.get("title"),
                    "due_at": a.get("due_at"), "points": a.get("points_possible"), "url": a.get("html_url") or t.get("html_url")})
    return out


async def upcoming(days: int = 14) -> list[dict]:
    """接下來幾天的行事曆項目：作業期限、測驗、活動。"""
    now = datetime.now(timezone.utc)
    data = await _get("/planner/items", [("start_date", now.strftime("%Y-%m-%dT%H:%M:%SZ")),
                                         ("end_date", (now + timedelta(days=max(1, min(days, 60)))).strftime("%Y-%m-%dT%H:%M:%SZ")),
                                         ("per_page", "50")])
    out = []
    for p in data:
        pl = p.get("plannable") or {}
        sub = p.get("submissions") if isinstance(p.get("submissions"), dict) else {}
        out.append({"type": p.get("plannable_type"), "course": p.get("context_name"), "title": pl.get("title") or pl.get("name"),
                    "date": p.get("plannable_date"), "submitted": sub.get("submitted"), "graded": sub.get("graded"),
                    "url": settings.ntu_cool_url.rstrip("/") + p["html_url"] if p.get("html_url", "").startswith("/") else p.get("html_url")})
    return out


async def announcements(course_id: int | None = None, days: int = 14) -> list[dict]:
    ids = [course_id] if course_id else [c["id"] for c in await courses()]
    if not ids:
        return []
    params = [("context_codes[]", f"course_{i}") for i in ids[:30]]
    params += [("start_date", (datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 120)))).strftime("%Y-%m-%d")),
               ("per_page", "30")]
    data = await _get("/announcements", params, pages=1)
    return [{"course_id": int(str(a.get("context_code", "course_0")).split("_")[-1]), "title": a.get("title"),
             "posted_at": a.get("posted_at"), "author": (a.get("author") or {}).get("display_name"),
             "message": _text(a.get("message")), "url": a.get("html_url")} for a in data]


async def assignments(course_id: int) -> list[dict]:
    data = await _get(f"/courses/{int(course_id)}/assignments",
                      [("per_page", "50"), ("order_by", "due_at"), ("include[]", "submission")])
    out = []
    for a in data:
        sub = a.get("submission") or {}
        out.append({"id": a["id"], "name": a.get("name"), "due_at": a.get("due_at"), "points": a.get("points_possible"),
                    "submitted": bool(sub.get("submitted_at")), "score": sub.get("score"), "grade": sub.get("grade"),
                    "description": _text(a.get("description"), 800), "url": a.get("html_url")})
    return out


def _ask() -> str:
    """貼上時不顯示。不用 getpass：終端機一行最多收 4095 字，整串 cookie 可能更長。"""
    if not sys.stdin.isatty():
        return sys.stdin.readline()
    import termios
    import tty

    print("貼上 cookie 後按 Enter（畫面不會顯示）: ", end="", flush=True)
    fd, out = sys.stdin.fileno(), ""
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        while (ch := sys.stdin.read(1)) not in ("\n", "\r", ""):
            out += ch
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, old)
        print()
    return out


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["login"]:
            if not sys.stdin.isatty():
                sys.exit("要在終端機裡自己輸入")
            user = input("台大帳號（例如 b12345678）: ").strip()
            who = login_password(user, getpass.getpass("密碼（畫面不會顯示）: "))
        else:
            who = login(_ask())
        print(f"✅ 登入成功：{asyncio.run(who)}。JARVIS 現在可以看你的 NTU COOL（只讀）。")
    except (CoolError, httpx.HTTPError) as e:
        sys.exit(f"❌ {e or type(e).__name__}")
    except KeyboardInterrupt:
        sys.exit("取消了，什麼都沒改")
