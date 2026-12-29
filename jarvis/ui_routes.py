"""即時操作介面：/ui

- GET  /ui?token=…     第一次帶 token 進來會設 cookie，之後直接開 /ui
- GET  /api/graph      圖的全貌（記憶、server、行事曆）
- GET  /api/state      HUD 狀態、最近事件、等待確認的事
- GET  /api/events     即時事件（Server-Sent Events）
- POST /api/command    從介面對 JARVIS 下指令（跟 Telegram 共用同一段對話與記憶）
- POST /api/approve    在介面上按核准按鈕

UI_TOKEN 沒設就整個關閉。這個 server 可能經由 Cloudflare Tunnel 對外（Retell 要用），
所以介面一定要有 token；只在自己電腦用的話，建議走 SSH tunnel：ssh -L 8787:127.0.0.1:8787 <主機>
"""
from __future__ import annotations

import asyncio
import hmac
import html
import json
import logging
import re
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, StreamingResponse

from . import google_auth, graph, lifecycle, localvoice, mercury, restart, spotify, voiceprint, webcall
from . import router as brain_router
from .approvals import SAID, broker
from .config import settings
from .events import bus

log = logging.getLogger("jarvis.ui")

UI_DIR = Path(__file__).parent / "ui"
COOKIE = "jarvis_ui"
VENDOR = {"deskapp.js", "force-graph.min.js", "eventemitter3.umd.min.js", "retell-client-js-sdk.umd.js", "orbitron.woff2",
          "silero_vad.onnx", "ort.wasm.min.js", "ort-wasm-simd-threaded.wasm", "ort-wasm-simd-threaded.mjs",
          # MediaPipe 手勢（本機跑，不連外）
          "vision_bundle.mjs", "vision_wasm_internal.js", "vision_wasm_internal.wasm", "hand_landmarker.task", "gesture.js", "entity.js", "sesslist.js", "song.js", "worktrees.js", "projects.js", "skills.js", "newsess.js", "sesschat.js", "winpick.js", "web.js", "mercury.js", "mercury.css", "mcp.js", "autook.js",
          # 按鈕和視窗的質感、mercury 模式用的字（Geist，OFL 授權）
          "polish.css", "geist.woff2", "geist-mono.woff2"}
router = APIRouter()


def _authorized(req: Request) -> bool:
    if not settings.ui_token:
        return False
    # 複製貼上常會多帶空白或換行：去掉再比
    given = (req.query_params.get("token") or req.cookies.get(COOKIE) or "").strip()
    return hmac.compare_digest(given.encode(), settings.ui_token.encode())


def _guard(req: Request) -> None:
    if not _authorized(req):
        raise HTTPException(status_code=404)  # 不透露介面存在


@router.get("/ui")
async def ui(req: Request):
    _guard(req)
    if "token" in req.query_params:  # 換成 cookie，網址列不留 token
        # 不用 303 轉址：macOS 的內嵌視窗（WebKit）在「外部發起的導覽」的轉址上不會帶 SameSite=Strict 的 cookie，
        # 會變成沒登入。改成回一頁很小的網頁，由它自己換網址（同站發起，cookie 會帶）。
        resp = HTMLResponse('<!doctype html><meta charset="utf-8"><title>JARVIS</title>'
                            '<body style="background:#05080d"><script>location.replace("/ui")</script>',
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
        resp.set_cookie(COOKIE, settings.ui_token, httponly=True, samesite="strict", max_age=30 * 86400)
        return resp
    resp = FileResponse(UI_DIR / "index.html", headers={"Cache-Control": "no-store"})
    if not _dev(req):  # 這台裝置的代號：版面等設定存在 server 上，用它來認
        import secrets

        resp.set_cookie(DEV_COOKIE, "d" + secrets.token_hex(10), httponly=True, samesite="lax", max_age=400 * 86400)
    return resp


# ---------- 每台裝置的介面設定（版面、開關） ----------
# 桌面 App 走 SSH 通道時，本機的 port 每次開都不一樣，瀏覽器會當成不同網站，localStorage 每次都是空的。
# cookie 不分 port，所以用一個 cookie 認裝置，設定存在 server（data/ui_prefs.json）。
DEV_COOKIE = "jarvis_dev"
PREF_KEYS = {"jarvis_layout", "jarvis_layout_v2", "jarvis_wake", "jarvis_tts", "jarvis_music_vol", "jarvis_client_id",
             "jarvis_echo_g2", "jarvis_vad_debug", "jarvis_cmd_history", "jarvis_silero", "jarvis_news_cat",
             "jarvis_hidden", "jarvis_mercury", "jarvis_layout_mercury", "jarvis_layout_mercury3"}   # 要跟 index.html 的 KEYS 一樣
PREF_MAX = 40_000
PREF_DEVICES = 50   # 最多記幾台「有設定」的裝置


def _pref_blank(dev: str, prefs: dict) -> bool:
    """這台什麼都還沒設定：只有自己的代號和一份空的版面（每個新的瀏覽器一開頁面就會送來這樣一筆）。"""
    return (set(prefs) <= {"jarvis_client_id", "jarvis_layout", "jarvis_layout_v2"}
            and prefs.get("jarvis_layout", "{}") in ("", "{}") and prefs.get("jarvis_client_id", dev) == dev)


def _dev(req: Request) -> str:
    v = req.cookies.get(DEV_COOKIE) or ""
    return v if re.fullmatch(r"d[0-9a-f]{20}", v) else ""


def _prefs_file() -> Path:
    return settings.data_dir / "ui_prefs.json"


@router.get("/api/prefs")
async def api_prefs(req: Request):
    _guard(req)
    from .storage import read_json

    dev = _dev(req)
    return {"dev": dev, "prefs": ((read_json(_prefs_file(), {}) or {}).get(dev) or {}) if dev else {}}


@router.post("/api/prefs")
async def api_prefs_set(req: Request):
    _guard(req)
    from .storage import read_json, write_json

    dev = _dev(req)
    if not dev:
        raise HTTPException(status_code=400, detail="沒有裝置代號")
    new = (await req.json()).get("set")
    if not isinstance(new, dict):
        raise HTTPException(status_code=400, detail="set 要是物件")
    data = read_json(_prefs_file(), {}) or {}
    mine = dict(data.get(dev) or {})
    for k, v in new.items():
        if k in PREF_KEYS and isinstance(v, str) and len(v) <= PREF_MAX:
            mine[k] = v
    if dev not in data and _pref_blank(dev, mine):
        return {"ok": True}   # 沒有東西好記：不佔一個位子
    data[dev] = mine
    # 空的不算數：以前它們把 50 個位子佔滿，新的裝置（主人的 Mac）版面就存不進來
    if sum(1 for k, v in data.items() if not (isinstance(v, dict) and _pref_blank(k, v))) > PREF_DEVICES:
        raise HTTPException(status_code=400, detail="裝置太多")
    write_json(_prefs_file(), data)
    return {"ok": True}


_uilog_at: list[float] = []


@router.post("/api/uilog")
async def api_uilog(req: Request):
    """介面回報的量測結果（例如 Mac 上拖曳光球慢了多久），寫進 log 給開發的人看。一分鐘最多 30 筆、一筆 400 字。"""
    _guard(req)
    now = time.time()
    _uilog_at[:] = [t for t in _uilog_at if now - t < 60]
    if len(_uilog_at) >= 30:
        return {"ok": False}
    _uilog_at.append(now)
    try:
        body = await req.json()
    except Exception:
        body = None
    text = str(body.get("text", "") if isinstance(body, dict) else "")[:400]
    log.info("介面回報 [%s] %s", _dev(req)[:7] or "-", re.sub(r"[\x00-\x1f\x7f]+", " ", text))
    return {"ok": True}


# ---------- 手機版（/m）----------
def mobile_url() -> str:
    """手機要開的網址：.env 的 MOBILE_URL（例如經 JupyterHub 轉接）優先，沒設才用電腦中繼的。"""
    from . import mobile_relay

    return settings.mobile_url or mobile_relay.url()


async def app_message() -> str:
    """/app 的回覆（Telegram 和操作介面共用）：手機版網址 + 一次性登入碼。"""
    from . import mobile_relay

    if settings.mobile_url.startswith("https://") and ".ts.net" in settings.mobile_url:  # Tailscale 的正式憑證：麥克風可用、不用裝憑證
        return (f"📱 手機版（手機要開 Tailscale）：{settings.mobile_url}\n登入碼：{new_login_code()}（5 分鐘內有效，只能用一次）\n"
                "iPhone：用 Safari 開 → 分享 → 加入主畫面，之後從主畫面開就是全螢幕。主畫面的 App 第一次開要再登入一次。")
    ips = mobile_relay.ips()
    if not ips and not settings.mobile_url:
        return "手機版還沒設定位址。"
    code = new_login_code()
    tail = f"\n登入碼：{code}（5 分鐘內有效，只能用一次）"
    if not ips:
        return f"📱 手機版：{settings.mobile_url}" + tail
    ip = ips[-1]
    https_ok = False
    if settings.mobile_https_port:
        import httpx

        try:
            async with httpx.AsyncClient(verify=False, timeout=2) as c:
                https_ok = (await c.get(f"https://{ip}:{settings.mobile_https_port}/health")).status_code < 500
        except Exception:  # noqa: BLE001
            pass
    lines = ["📱 手機版（手機要開 Tailscale）："]
    if https_ok:
        u = f"https://{ip}:{settings.mobile_https_port}/m"
        lines.append(f"・{u}（可以用麥克風；第一次先開 {u}/ca.crt 安裝並信任憑證）")
    lines.append(f"・http://{ip}:8787/m" + ("（備用，不能用麥克風）" if https_ok else "（不能用麥克風：HTTPS 的轉發還沒設好）"))
    return "\n".join(lines) + tail


MOBILE_COOKIE_AGE = 180 * 86400
_login_code: dict = {}  # {"code": "123456", "until": t, "tries": n}
_login_fails: list[float] = []

LOGIN_HTML = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="JARVIS"><link rel="apple-touch-icon" href="m/icon.png"><link rel="manifest" href="m/manifest.webmanifest">
<title>JARVIS</title><style>
body{margin:0;min-height:100dvh;display:flex;align-items:center;justify-content:center;background:#050b12;color:#cfe;font:16px -apple-system,system-ui,sans-serif}
form{width:min(320px,84vw);text-align:center}h1{font:600 22px ui-monospace,Menlo,monospace;letter-spacing:.3em;color:#7df9ff;margin:0 0 6px}
p{color:#7a8b99;font-size:13px;margin:0 0 22px;line-height:1.6}
input{width:100%;box-sizing:border-box;padding:14px;border-radius:12px;border:1px solid #1d3a4a;background:#0a1620;color:#e8f6ff;font-size:20px;text-align:center;letter-spacing:.2em}
button{margin-top:14px;width:100%;padding:14px;border-radius:12px;border:0;background:#2ee59d;color:#04130c;font-weight:700;font-size:16px}
.err{color:#ff8a8a;min-height:20px;margin-top:12px;font-size:13px}</style></head><body>
<form method="post" action="m/login">__TO__<h1>JARVIS</h1><p>在 Telegram 對 JARVIS 傳 /app 取得登入碼</p>
<input name="code" inputmode="numeric" autocomplete="one-time-code" placeholder="登入碼" autofocus required>
<button>登入</button><div class="err">__ERR__</div></form></body></html>"""


def new_login_code() -> str:
    """給 Telegram 的 /app：6 位數登入碼，5 分鐘內有效、只能用一次、錯 5 次作廢。"""
    import secrets
    import time

    _login_code.update(code=f"{secrets.randbelow(10**6):06d}", until=time.time() + 300, tries=0)
    return _login_code["code"]


def _check_login(given: str) -> bool:
    import time

    now = time.time()
    _login_fails[:] = [t for t in _login_fails if now - t < 600]
    if len(_login_fails) >= 10:
        raise HTTPException(status_code=429, detail="試太多次了，10 分鐘後再試")
    given = given.strip()
    ok = False
    if given and settings.ui_token and hmac.compare_digest(given.encode(), settings.ui_token.encode()):
        ok = True  # 也可以直接貼 UI_TOKEN
    elif _login_code.get("code") and now < _login_code["until"]:
        if hmac.compare_digest(given.encode(), _login_code["code"].encode()):
            ok = True
            _login_code.clear()
        else:
            _login_code["tries"] += 1
            if _login_code["tries"] >= 5:
                _login_code.clear()
    if not ok:
        _login_fails.append(now)
    return ok


def _proxy_prefix(req: Request) -> str:
    """經由 JupyterHub 轉接進來時的路徑前綴（例：/jupyter/hub/user/<帳號>/proxy/8787）。"""
    p = req.headers.get("x-forwarded-context") or req.headers.get("x-proxycontextpath") or ""
    return p.rstrip("/") if re.fullmatch(r"/[A-Za-z0-9._~/@-]{1,200}", p) else ""


def _login_cookie(req: Request, resp: Response) -> Response:
    # 經由 JupyterHub 進來時，那個網域上還有別人的 Jupyter：cookie 只能送到 JARVIS 自己的路徑底下
    prefix = _proxy_prefix(req)
    secure = bool(prefix) or req.url.scheme == "https"
    resp.set_cookie(COOKIE, settings.ui_token, httponly=True, samesite="strict", max_age=MOBILE_COOKIE_AGE,
                    secure=secure, path=prefix + "/" if prefix else "/")
    return resp


def _login_page(err: str = "", to: str = "", status: int = 200) -> HTMLResponse:
    """登入頁。to="ui"：登入完直接進電腦版的操作介面（只認這一個值，不是任意網址）。"""
    hidden = '<input type="hidden" name="to" value="ui">' if to == "ui" else ""
    return HTMLResponse(LOGIN_HTML.replace("__ERR__", err).replace("__TO__", hidden), status_code=status,
                        headers={"Cache-Control": "no-store"})


@router.get("/")
async def root(req: Request):
    """根網址（例如 https://….ts.net）：登入過的，電腦去操作介面、手機去手機版；沒登入的去登入頁，電腦登入完直接進操作介面。
    登入頁在 /m 本來就看得到，這裡沒有多透露什麼。2026-12-26：主人在 Mac 的 Chrome 開根網址只看到 {"detail":"Not Found"}。"""
    if not settings.ui_token:
        raise HTTPException(status_code=404)
    phone = bool(re.search(r"Mobi|Android|iPhone|iPad", req.headers.get("user-agent", "")))
    if req.cookies.get(COOKIE) and _authorized(req):
        return RedirectResponse("m" if phone else "ui")  # 相對路徑：前面可能有轉接的前綴
    return RedirectResponse("m" if phone else "m?to=ui")


@router.get("/m")
async def mobile(req: Request):
    if not settings.ui_token:
        raise HTTPException(status_code=404)
    if not _authorized(req):
        return _login_page(to=req.query_params.get("to", ""))
    if "token" in req.query_params:
        return _login_cookie(req, RedirectResponse("m", status_code=303))  # 相對路徑：前面可能有轉接的前綴
    resp = FileResponse(UI_DIR / "mobile.html", headers={"Cache-Control": "no-store"})
    if not _dev(req):  # 裝置代號：認歌時才知道要用哪一台的麥克風
        import secrets

        resp.set_cookie(DEV_COOKIE, "d" + secrets.token_hex(10), httponly=True, samesite="lax", max_age=400 * 86400)
    return resp


@router.post("/m/login")
async def mobile_login(req: Request):
    if not settings.ui_token:
        raise HTTPException(status_code=404)
    from urllib.parse import parse_qs

    form = parse_qs((await req.body()).decode(errors="ignore")[:500])
    code, to = (form.get("code") or [""])[0], (form.get("to") or [""])[0]
    if not _check_login(code):
        return _login_page("登入碼不對或已過期", to, 401)
    if to == "ui":  # 從根網址來的電腦：登入完進操作介面
        bus.publish("notice", text="有一台裝置用登入碼登入了操作介面。")
        return _login_cookie(req, RedirectResponse("../ui", status_code=303))
    bus.publish("notice", text="有一台裝置登入了手機版介面。")
    return _login_cookie(req, RedirectResponse("../m", status_code=303))


@router.post("/api/mobile/relay")
async def api_mobile_relay(req: Request):
    """主人電腦上的 JARVIS Desktop 開好手機中繼後，把自己的 NetBird IP 報上來（憑證要簽給它）。"""
    _guard(req)
    from . import mobile_relay

    try:
        return await mobile_relay.report(str((await req.json()).get("ip", "")))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/m/manifest.webmanifest")
async def mobile_manifest():
    return Response(json.dumps({
        "name": "JARVIS", "short_name": "JARVIS", "start_url": "../m", "scope": "../", "display": "standalone",
        "background_color": "#050b12", "theme_color": "#050b12",
        "icons": [{"src": "icon.png", "sizes": "180x180", "type": "image/png"},
                  {"src": "icon-512.png", "sizes": "512x512", "type": "image/png"}],
    }), media_type="application/manifest+json")


@router.get("/m/icon.png")
async def mobile_icon():
    return FileResponse(UI_DIR / "icon-180.png", media_type="image/png")


@router.get("/m/icon-512.png")
async def mobile_icon_big():
    return FileResponse(UI_DIR / "icon-512.png", media_type="image/png")


@router.get("/m/ca.crt")
async def mobile_ca():
    """根憑證本身是公開資訊（不含私鑰）；手機第一次要先裝它才信任這個 HTTPS。"""
    from . import tls

    if not tls.CA.exists():
        raise HTTPException(status_code=404)
    return FileResponse(tls.CA, media_type="application/x-x509-ca-cert", filename="jarvis-ca.crt")


@router.get("/api/graph")
async def api_graph(req: Request):
    _guard(req)
    return await graph.build()


def _timing_last() -> dict | None:
    from . import timing

    return timing.last  # 上一個任務的時間分佈（mercury 的 Last task 框）


@router.get("/api/state")
async def api_state(req: Request):
    _guard(req)
    return {
        "state": bus.state,
        "timing": _timing_last(),
        "history": list(bus.history)[-100:],
        "pending": broker.pending(),
        "calls": webcall.pending(),
        "local_voice": localvoice.available(),
        "speech_lang": speech_lang(),
        "google": google_auth.status(),
        "call_mode": settings.call_mode,
        "spotify": spotify.authorized(),
        "host": lifecycle.ME["host"],
        "model": settings.claude_model,
        "brain_mode": brain_router.mode(),
        "brain_modes": {m: (brain_router.label(brain_router.MODELS[m]) if m != "auto" else "AUTO") for m in brain_router.MODES},
    }


@router.get("/api/gpus")
async def api_gpus(req: Request):
    """介面的 GPU 面板：各台 server 每張卡的使用率、記憶體、溫度。"""
    _guard(req)
    from . import gpu

    return await gpu.status()


@router.get("/api/todos")
async def api_todos(req: Request):
    _guard(req)
    from . import todo

    return {"items": todo.items()}


@router.post("/api/todos")
async def api_todos_edit(req: Request):
    """介面上直接操作待辦：add／toggle／edit／remove／clear_done。"""
    _guard(req)
    from . import todo

    body = await req.json()
    action = body.get("action")
    try:
        if action == "add":
            todo.add(body.get("text", ""), body.get("due", ""))
        elif action == "toggle":
            todo.update(str(body.get("id", "")), done=bool(body.get("done")))
        elif action == "edit":
            todo.update(str(body.get("id", "")), text=body.get("text"), due=body.get("due"))
        elif action == "remove":
            todo.remove(str(body.get("id", "")))
        elif action == "clear_done":
            todo.clear_done()
        elif action == "reorder":
            ids = body.get("ids")
            if not isinstance(ids, list) or len(ids) > 500:
                raise ValueError("ids 要是清單")
            todo.reorder([str(x) for x in ids])
        else:
            raise ValueError("不認得的 action")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return {"items": todo.items()}


_day_cache: dict[str, dict] = {}  # 日期 → {t, data}


@router.get("/api/calendar/today")
async def api_calendar_today(req: Request):
    """介面右上角的行事曆：直接讀主人的 Google 行事曆。?date=YYYY-MM-DD 看別天（面板的左右箭頭），沒給就是今天。"""
    _guard(req)
    import time
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from . import google_auth
    from . import google_calendar as gcal

    tz = ZoneInfo(settings.timezone)
    now = datetime.now(tz)
    day = now.strftime("%Y-%m-%d")
    want = req.query_params.get("date", "")
    if want:
        try:
            start = datetime.strptime(want, "%Y-%m-%d").replace(tzinfo=tz)
        except ValueError:
            raise HTTPException(status_code=400, detail="date 要是 YYYY-MM-DD") from None
        day = want
    else:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    c = _day_cache.get(day)
    if c and time.time() - c["t"] < 60 and "fresh" not in req.query_params:
        return c["data"]
    if google_auth.status() != "ok":
        return {"ok": False, "reason": "auth", "date": day, "events": []}
    try:
        events = await gcal.list_events(start.isoformat(), (start + timedelta(days=1)).isoformat(), 30)
    except Exception as e:  # noqa: BLE001
        log.warning("讀 %s 的行事曆失敗：%s", day, e)
        return {"ok": False, "reason": "error", "date": day, "events": c["data"]["events"] if c else []}
    data = {"ok": True, "date": day, "timezone": settings.timezone,
            "events": [{k: e.get(k) for k in ("id", "summary", "start", "end", "location", "all_day")} for e in events]}
    if len(_day_cache) > 40:
        _day_cache.clear()
    _day_cache[day] = {"t": time.time(), "data": data}
    return data


@router.get("/api/weather")
async def api_weather(req: Request):
    """介面上的時鐘／天氣小卡用：台北、台中的即時天氣。"""
    _guard(req)
    from . import weather

    return await weather.current()


@router.post("/api/brain/model")
async def api_brain_model(req: Request):
    """切換大腦模型：auto（依問題分流）或指定 haiku / sonnet / opus / 閘道的模型。下一則訊息就生效。"""
    _guard(req)
    body = await req.json()
    try:
        m = brain_router.set_mode(str(body.get("mode", "")))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    bus.publish("notice", text=f"大腦模型：{'自動分流' if m == 'auto' else brain_router.label(brain_router.MODELS[m])}")
    return {"mode": m}


@router.post("/api/mercury")
async def api_mercury(req: Request):
    """網頁切換 mercury 模式：伺服器這邊也跟著切（mercury.py）。"""
    _guard(req)
    v = (await req.json()).get("on")
    if not isinstance(v, bool):
        raise HTTPException(status_code=400, detail="on 要是 true 或 false")
    mercury.set_on(v)
    return {"on": v}


@router.get("/api/events")
async def api_events(req: Request):
    _guard(req)
    q = bus.subscribe()

    async def stream():
        try:
            yield "retry: 3000\n\n"
            while True:
                if await req.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"  # 保持連線（proxy 會切掉太久沒資料的連線）
        finally:
            bus.unsubscribe(q)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@router.get("/api/spotify/token")
async def api_spotify_token(req: Request):
    """介面裡的 Spotify 播放器要用的 access token（一小時內有效，快到期會自動換新）。"""
    _guard(req)
    try:
        return {"token": await spotify.access_token()}
    except spotify.SpotifyError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e


@router.get("/api/spotify/now")
async def api_spotify_now(req: Request):
    """現在在播什麼（音樂在別台裝置播的時候，介面用這個顯示歌名和封面）。"""
    _guard(req)
    try:
        return await spotify.now_playing()
    except Exception:  # noqa: BLE001
        return {"playing": False}


@router.post("/api/spotify/toggle")
async def api_spotify_toggle(req: Request):
    _guard(req)
    body = await req.json()
    try:
        await spotify.control("pause" if body.get("pause") else "resume")
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=str(e)) from e
    return {"ok": True}


@router.post("/api/spotify/control")
async def api_spotify_control(req: Request):
    """介面上 CD 底下的按鈕：上一首、下一首、單曲循環。"""
    _guard(req)
    j = await req.json()
    action = str(j.get("action", ""))
    if action not in ("next", "previous", "repeat_one", "repeat_all", "repeat_off", "seek"):
        raise HTTPException(status_code=400)
    try:
        return {"ok": True, "result": await spotify.control(action, j.get("value"))}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=str(e)) from e


@router.post("/api/spotify/volume")
async def api_spotify_volume(req: Request):
    """音樂在別台裝置播的時候，介面的音量滑桿用這個調那台的音量。"""
    _guard(req)
    body = await req.json()
    try:
        await spotify.control("volume", int(body.get("volume", 50)))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=str(e)) from e
    return {"ok": True}


@router.post("/api/spotify/status")
async def api_spotify_status(req: Request):
    """介面回報播放器的狀態（ready／錯誤），寫進 log 方便查「為什麼沒在這台播」。"""
    _guard(req)
    body = await req.json()
    spotify.note_ui_status(str(body.get("label", "")), str(body.get("event", "")), str(body.get("detail", "")))
    return {"ok": True}


@router.post("/api/spotify/device")
async def api_spotify_device(req: Request):
    """介面回報自己的播放器 device_id（每分鐘一次）；gone=true 代表播放器斷線了。"""
    _guard(req)
    body = await req.json()
    dev = str(body.get("device_id", ""))[:80]
    if not re.fullmatch(r"[A-Za-z0-9]{10,80}", dev):
        raise HTTPException(status_code=400)
    if body.get("gone"):
        spotify.drop_ui_device(dev)
    else:
        client = str(body.get("client", ""))[:40]
        idle = body.get("idle")
        spotify.note_ui_device(dev, str(body.get("label", "")), client if re.fullmatch(r"[A-Za-z0-9]{8,40}", client) else "",
                               req.client.host if req.client else "", float(idle) if isinstance(idle, (int, float)) else None)
    return {"ok": True}


@router.get("/api/spotify/whoami")
async def api_spotify_whoami(req: Request):
    """介面問：主人幫這台取了什麼名字（拿來當 Spotify 裝置名稱的一部分）。"""
    _guard(req)
    return {"name": spotify.ui_name(str(req.query_params.get("client", ""))[:40])}


_bg: set[asyncio.Task] = set()


from .speech import speech_lang, voice_hint  # noqa: E402


@router.post("/api/voice/spoken")
async def api_voice_spoken(req: Request):
    """把要念的回覆轉成目前的語音語言（英文模式：含中文的先翻成口語英文）。"""
    _guard(req)
    from . import speech

    body = await req.json()
    text = localvoice.speakable(str(body.get("text", "")))[:3000]
    return {"text": await speech.to_spoken(text), "lang": speech.speech_lang()}


@router.post("/api/voice/stt")
async def api_voice_stt(req: Request):
    """本地語音辨識：body 是 16 kHz、單聲道、16-bit 的 PCM。"""
    _guard(req)
    from . import sipcall

    if sipcall.owner_talking():  # 主人正在跟 JARVIS 講電話：介面的麥克風聽到的是同一段話，不另外處理
        return {"text": "", "in_call": True}  # （2026-12-21：介面把電話裡的話當成新指令，兩邊搶著回答）
    if not localvoice.available():
        raise HTTPException(status_code=503, detail="本地語音模型還沒下載")
    pcm = await req.body()
    if len(pcm) < 3200 or len(pcm) > 16000 * 2 * 150:  # 0.1 秒到 150 秒（介面一句最長約 2 分鐘）
        return {"text": ""}
    rate = int(req.query_params.get("rate", "16000"))
    import time as _tt

    t_start = _tt.time()
    wake = req.query_params.get("wake") == "1"
    # 一般句子：聲紋比對和辨識同時跑（省掉聲紋那段等待）；不是主人的話結果直接丟掉
    stt_task = None if wake else asyncio.create_task(localvoice.stt(pcm, rate))
    ok, sim = await voiceprint.check(pcm, rate)
    if sim is not None:
        log.info("聲紋 sim=%.3f %s（%.1f 秒）", sim, "接受" if ok else "不是主人，忽略", len(pcm) / 2 / rate)
    if not ok:
        return {"text": "", "voiceprint": "rejected", "sim": round(sim, 3)}
    if not wake:
        text = await stt_task
        log.info("語音辨識 %.1f 秒音訊，花 %d ms", len(pcm) / 2 / rate, (_tt.time() - t_start) * 1000)
        if text:
            from . import timing

            timing.stt(_tt.time() - t_start)  # 接下來那個任務的第一段
        return {"text": text, "sim": None if sim is None else round(sim, 3)}
    if wake:  # 待命中：只看是不是在叫 Jarvis（先用快的 SenseVoice）
        import time as _t

        import numpy as _np

        t0 = _t.time()
        text, eng = await localvoice.wake_stt(pcm, rate)
        a = _np.frombuffer(pcm, dtype="<i2").astype(_np.float32) / 32768.0
        log.info("喚醒偵測 %.1f 秒 peak=%.3f rms=%.4f 音樂=%s → %r（%s，%d ms）", len(a) / rate, float(_np.abs(a).max()),
                 float(_np.sqrt(_np.mean(a * a))), "播放中" if req.query_params.get("music") == "1" else "無",
                 text[:40], eng, (_t.time() - t0) * 1000)
        return {"text": text, "engine": eng, "sim": None if sim is None else round(sim, 3)}
    return {"text": await localvoice.stt(pcm, rate), "sim": None if sim is None else round(sim, 3)}


@router.post("/api/voice/song")
async def api_voice_song(req: Request, id: str = "", err: str = ""):
    """認歌用的錄音（瀏覽器錄的 webm／mp4）；只收 server 剛剛要求的那一次，不存檔。"""
    _guard(req)
    from . import songid

    data = b"" if err else await req.body()
    if len(data) > 3_000_000:
        raise HTTPException(status_code=413, detail="too large")
    return {"ok": songid.deliver(id, data, err)}


@router.post("/api/ui/glow_demo")
async def api_ui_glow_demo(req: Request):
    """發光測試：叫所有開著的操作介面把節點圖的連線亮幾秒。"""
    _guard(req)
    try:
        sec = int((await req.json()).get("sec", 12))
    except Exception:
        sec = 12
    from .events import bus

    bus.publish("glow_demo", sec=max(3, min(60, sec)))
    return {"ok": True}


@router.get("/api/claude_usage")
async def api_claude_usage(req: Request):
    _guard(req)
    from . import usage

    return await usage.status()


@router.post("/api/ui/bye")
async def api_ui_bye(req: Request):
    """操作介面關閉時送來（sendBeacon）：2 分鐘內沒有新的對話就自動整理對話。"""
    _guard(req)
    from . import autocompact

    autocompact.ui_closed()
    return {"ok": True}


@router.get("/api/news")
async def api_news(req: Request, cat: str = "tw"):
    """NEWS 框：台灣（tw）或國際（world）新聞，來自各家 RSS，5 分鐘更新一次。"""
    _guard(req)
    from . import news

    try:
        return await news.get(cat)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.get("/api/gem/model")
async def api_gem_model(req: Request):
    """Gemini（ask_gem）目前用的模型和可選清單。"""
    _guard(req)
    from . import gem
    return {"model": gem.current(), "models": await gem.models()}


@router.post("/api/gem/model")
async def api_gem_model_set(req: Request):
    """換 Gemini 模型（下一次 ask_gem 就生效，重開也記得）。body：{model}"""
    _guard(req)
    from . import gem
    b = await req.json()
    try:
        m = gem.set_model(str((b or {}).get("model", "")))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    bus.publish("notice", text=f"Gemini 改用 {m}")
    return {"model": m}


@router.get("/api/gem/usage")
async def api_gem_usage(req: Request):
    """Gemini 目前模型的用量（圓環在 Rebekah 模式時用）。"""
    _guard(req)
    from . import gem, gemusage
    return gemusage.status(gem.current())


@router.post("/api/gem/usage")
async def api_gem_usage_set(req: Request):
    """主人照 AI Studio 填上限。body：{rpd, rpm}"""
    _guard(req)
    from . import gem, gemusage
    b = await req.json()
    try:
        gemusage.set_limit(gem.current(), int(b.get("rpd") or 0), int(b.get("rpm") or 0))
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    return gemusage.status(gem.current())


@router.get("/api/voice/engine")
async def api_voice_engine(req: Request):
    """語音辨識引擎：目前用哪個、有哪些可以選。"""
    _guard(req)
    return localvoice.stt_status()


@router.post("/api/voice/engine")
async def api_voice_engine_set(req: Request):
    """換語音辨識引擎（下一句就生效，不用重啟）。body：{engine}"""
    _guard(req)
    b = await req.json()
    try:
        r = localvoice.set_stt_engine(str((b or {}).get("engine", "")))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    bus.publish("notice", text=f"語音辨識改用 {localvoice.ENGINES[r['engine']]}")
    return r


@router.get("/api/voice/place")
async def api_voice_place(req: Request):
    """語音在哪裡跑：本機，或別台的顯示卡（voicefar）。"""
    _guard(req)
    from . import voicefar

    return voicefar.status()


@router.post("/api/voice/place")
async def api_voice_place_set(req: Request):
    """切換語音在哪裡跑（下一句就生效，不用重啟）。body：{place: local|server, host?}"""
    _guard(req)
    from . import voicefar

    b = await req.json()
    try:
        r = voicefar.set_place(str((b or {}).get("place", "")), str((b or {}).get("host") or ""))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    bus.publish("notice", text=f"語音改在 {r['host']} 的顯示卡跑（開好之前、連不上的時候用本機）" if r["place"] == "server" else "語音改回本機跑")
    return r


@router.get("/api/voiceprint")
async def api_voiceprint_status(req: Request):
    """聲紋過濾的狀態（有沒有建立、開關、門檻）。"""
    _guard(req)
    return voiceprint.status()


@router.post("/api/voiceprint")
async def api_voiceprint_set(req: Request):
    """開關聲紋過濾、調門檻、刪除聲紋。body：{enabled?, threshold?, delete?}"""
    _guard(req)
    b = await req.json()
    if not isinstance(b, dict):
        raise HTTPException(status_code=400, detail="bad json")
    thr = b.get("threshold")
    return voiceprint.set_options(
        enabled=None if b.get("enabled") is None else bool(b["enabled"]),
        threshold=None if thr is None else float(thr),
        delete=bool(b.get("delete")),
    )


@router.get("/api/wakerec")
async def api_wakerec_info(req: Request):
    _guard(req)
    from . import wakerec

    return wakerec.summary()


@router.delete("/api/wakerec")
async def api_wakerec_delete(req: Request):
    _guard(req)
    from . import wakerec

    wakerec.delete_all()
    log.info("喚醒詞錄音已全部刪除")
    return {"ok": True}


@router.post("/api/wakerec")
async def api_wakerec(req: Request):
    """喚醒詞錄音：存一段 PCM（16-bit 單聲道）到 data/wake_samples/，順便跑一次喚醒偵測，回傳有沒有聽到 Jarvis。"""
    _guard(req)
    import numpy as _np

    from . import wakerec

    q = req.query_params
    rate = int(q.get("rate", "16000"))
    pcm = await req.body()
    if len(pcm) < 3200 or len(pcm) > rate * 2 * wakerec.MAX_SECONDS:
        raise HTTPException(status_code=413, detail="錄音長度不對")
    kind = q.get("kind", "wake")
    a = _np.frombuffer(pcm, dtype="<i2").astype(_np.float32) / 32768.0
    res = {"peak": round(float(_np.abs(a).max()), 4), "rms": round(float(_np.sqrt(_np.mean(a * a))), 5)}
    if localvoice.available():
        text, eng = await localvoice.wake_stt(pcm, rate)
        if q.get("name") == "rebekah":  # 錄的是喊 Rebekah
            from . import gem
            res.update(text=text, engine=eng, name="rebekah", hit=bool(gem.R_NAME.search(text or "")))
        else:
            res.update(text=text, engine=eng, hit=localvoice._wake_rest(text) is not None)
    try:
        wakerec.save(q.get("session", ""), int(q.get("i", "0")), kind, int(q.get("aec", "1") == "1"),
                     int(q.get("music", "0") == "1"), rate, pcm, res)
    except ValueError:
        raise HTTPException(status_code=400, detail="參數不對") from None
    log.info("喚醒詞錄音 #%s %s aec=%s 音樂=%s peak=%.3f → %r", q.get("i"), kind, q.get("aec"), q.get("music"),
             res["peak"], res.get("text", "")[:40])
    return res


@router.post("/api/voiceprint/enroll")
async def api_voiceprint_enroll(req: Request):
    """建立聲紋：body 是約 30 秒、單聲道、16-bit 的 PCM。只存聲紋向量，不存錄音。"""
    _guard(req)
    if not voiceprint.available():
        raise HTTPException(status_code=503, detail="聲紋模型還沒下載（models/speaker/）")
    pcm = await req.body()
    rate = int(req.query_params.get("rate", "16000"))
    if len(pcm) > rate * 2 * 90:
        raise HTTPException(status_code=413, detail="錄音太長（最多 90 秒）")
    try:
        return await voiceprint.enroll(pcm, rate)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None


@router.post("/api/voice/diag")
async def api_voice_diag(req: Request):
    """介面回報語音打斷的數值（只有數字，沒有聲音和文字內容），記到 log 方便調門檻。"""
    _guard(req)
    try:
        d = await req.json()
    except Exception:
        raise HTTPException(status_code=400, detail="bad json")
    if not isinstance(d, dict):
        raise HTTPException(status_code=400, detail="bad json")
    items = [f"{str(k)[:12]}={str(v)[:16]}" for k, v in list(d.items())[:14] if isinstance(v, (int, float, str, bool))]
    log.info("語音打斷 %s", " ".join(items).replace("\n", " "))
    return {"ok": True}


@router.get("/api/voice/tts")
async def api_voice_tts(req: Request, text: str = "", who: str = "", en: int = -1, zh: int = -1, edge: str | None = None):
    """本地語音合成：回傳 WAV。前端一句一句要，邊合成邊播。"""
    _guard(req)
    if not localvoice.available():
        raise HTTPException(status_code=503, detail="本地語音模型還沒下載")
    text = localvoice.clip(localvoice.speakable(text), 400)
    if not text:
        raise HTTPException(status_code=400, detail="empty")
    data = await localvoice.tts(text, who or "jarvis", en if en >= 0 else None, zh if zh >= 0 else None, edge)
    return Response(data, media_type="audio/wav" if data[:4] == b"RIFF" else "audio/mpeg", headers={"Cache-Control": "no-store"})


@router.get("/api/voice/voices")
async def api_voice_voices(req: Request):
    """可選的聲音和 Jarvis／Rebekah 目前用的。"""
    _guard(req)
    return localvoice.voice_options()


@router.post("/api/voice/voices")
async def api_voice_voices_set(req: Request):
    """設定聲音。body：{who: jarvis|rebekah, en: sid, zh: sid}"""
    _guard(req)
    b = await req.json() or {}
    try:
        return localvoice.set_voice(str(b.get("who", "")), int(b.get("en", -1)), int(b.get("zh", -1)), str(b.get("edge", "")))
    except (ValueError, TypeError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


async def _music_first(text: str, voice: bool) -> bool:
    """切歌、暫停這類不進大腦的排隊；大腦正在忙時，放音樂也直接做。其他的要排隊就先講一聲，主人才知道不是卡住。"""
    from . import gem, quickmusic, skills
    from .agent import OWNER_KEY, brain
    from .memory import log_turn

    who = {"who": "rebekah"} if text.startswith(gem.MARK) else {}
    said = text[len(gem.MARK):] if who else text
    busy = brain.busy(OWNER_KEY)
    _t0 = time.monotonic()
    r = None if skills.slash(said)[0] else await quickmusic.handle(said, busy > 0)  # 「/music …」是手動叫 skill
    role = "voice" if voice else "user"
    if r:
        from . import timing

        timing.quick(said, role, "music", time.monotonic() - _t0)
        log_turn(OWNER_KEY, role, said)
        log_turn(OWNER_KEY, "assistant", r[0])
        bus.publish("message", role=role, text=said[:2000], **who)
        bus.publish("message", role="assistant", text=r[0], **who)
        return True
    if busy > 4:
        if voice:
            bus.publish("message", role="assistant", text="I'm still on the last task, sir. That one is next." if speech_lang() == "en" else "上一件事還在做，做完就處理這個。", **who)
        else:
            bus.publish("notice", text="上一件事還在處理，這則排在後面（/cancel 可以取消）。")
    return False


@router.post("/api/command")
async def api_command(req: Request):
    _guard(req)
    body = await req.json()
    text = str(body.get("text", "")).strip()
    from . import attachments
    from .agent import OWNER_KEY, brain

    from . import devreport, filepaths, gem, updater

    plain = text.removeprefix(gem.MARK)
    if (issue := devreport.parse(plain)) is not None:  # 直接交給開發 session，不經過大腦；附的截圖存在這台
        try:
            got = attachments.from_json(body["files"]) if body.get("files") else []
        except attachments.AttachmentError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        if not issue and not got:
            bus.publish("notice", text=devreport.USAGE)
            return {"accepted": True}
        bus.publish("notice", text="正在把問題傳給開發 JARVIS 的 session…")
        devreport.start(issue, got)
        return {"accepted": True}
    if (q := filepaths.parse(plain)) is not None:
        bus.publish("notice", text=await asyncio.to_thread(filepaths.text, q))
        return {"accepted": True}
    if (go := updater.parse(plain)) is not None:
        updater.start(go)
        return {"accepted": True}
    if (when := restart.command(plain)) is not None:
        from . import server

        await restart.request(when, server.notify, f"輸入列或語音說了 {plain[:80]!r}（{req.headers.get('user-agent', '')[:50]}）")
        return {"accepted": True}
    if text == plain and not body.get("files") and body.get("card") is not False and (ans := await broker.reply_heard(plain)):  # card: False＝這句是在看到卡片之前講的
        log.info("直接回答確認卡片：%r → %s", plain[:60], ans)
        return {"accepted": True, "answer": ans}

    files = None
    if body.get("files"):  # [{name, data(base64)}]：什麼檔案都收
        try:
            files = attachments.from_json(body["files"])
            await attachments.stash(files)  # 讀不了的存到伺服器；太大、存不進去的馬上回報原因
        except attachments.AttachmentError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
        text = text or ("Please take a look at this." if speech_lang() == "en" else "請看這個檔案。")
    if not text:
        raise HTTPException(status_code=400, detail="empty")

    if text == "/compact":  # 跟 Telegram 的 /compact 一樣：整理對話成摘要，換新 session
        async def run_compact():
            try:
                r = await brain.compact(OWNER_KEY)
                msg = f"已整理 {r['folded']} 則對話成摘要。" if r["folded"] else "沒有需要整理的新對話。"
                if r["remembered"]:
                    msg += f" 新記住 {len(r['remembered'])} 條。"
            except Exception as e:  # noqa: BLE001
                msg = f"整理失敗：{e}"
            bus.publish("notice", text=msg)

        asyncio.get_running_loop().create_task(run_compact())
        bus.publish("notice", text="整理對話中…")
        return {"accepted": True}

    if text.split()[:1] == ["/usage"]:  # 用量：/usage（JARVIS 自己）、/usage development（開發 JARVIS 的 Claude Code session）
        from . import usage

        arg = text.split(None, 1)[1].strip().lower() if " " in text else ""
        if arg in ("development", "dev"):
            bus.publish("notice", text="查詢開發 session 的用量中…")
            msg = await usage.dev_report()
        elif not arg:
            msg = usage.jarvis_report()
        else:
            msg = "用法：/usage（JARVIS 自己）或 /usage development（開發 JARVIS 的 Claude Code session）"
        bus.publish("notice", text=msg)
        return {"accepted": True}

    # 跟 Telegram 一樣的斜線指令：直接處理，不交給大腦（不耗 token）
    cmd, _, arg = text.partition(" ")
    if cmd == "/app":
        bus.publish("notice", text=await app_message())
        return {"accepted": True}
    if cmd == "/memory":
        from .memory import memory

        bus.publish("notice", text="長期記憶\n" + memory.render())
        return {"accepted": True}
    if cmd == "/cancel":
        n = brain.cancel(OWNER_KEY)
        bus.publish("notice", text="已取消。已經做完的動作（寄出的信、撥出的電話）收不回來。" if n else "現在沒有正在處理的訊息。")
        return {"accepted": True}
    if cmd == "/model":
        if arg.strip():
            try:
                brain_router.set_mode(arg.strip())
            except ValueError as e:
                bus.publish("notice", text=str(e))
                return {"accepted": True}
        m = brain_router.mode()
        now = ("自動分流（簡短問答用 Haiku，其餘用 " + brain_router.label(brain_router.default_model()) + "）") if m == "auto" \
            else brain_router.label(brain_router.MODELS[m])
        bus.publish("notice", text=f"大腦模型：{now}\n切換：/model {'｜'.join(brain_router.MODES)}")
        bus.publish("model", model=brain_router.default_model(), mode=m)  # 介面右上角的模型標籤跟著更新
        return {"accepted": True}

    if text == "/reset":  # 跟 Telegram 的 /reset 一樣：清掉短期上下文，長期記憶保留
        brain.reset(OWNER_KEY)
        bus.publish("notice", text="已清除這段對話的上下文（長期記憶還在）。")
        return {"accepted": True}

    from . import skills

    if plain.lower() in DESKTOP_CMDS:  # 桌面版在介面上就攔下來了；會走到這裡的是手機版
        bus.publish("notice", text=DESKTOP_HINT)
        return {"accepted": True}
    if plain in ("/", "/skills"):
        bus.publish("notice", text=skills.menu())
        return {"accepted": True}
    if re.match(r"/[\u3400-\u9fff][^\s/]*", plain) and not skills.slash(plain)[0]:  # 中文的斜線指令對不到：不要花 token 去問大腦
        bus.publish("notice", text=f"沒有「{plain.split()[0]}」這個 skill（或對到好幾個）。打 /skills 看全部。")
        return {"accepted": True}

    voice = bool(body.get("voice"))
    spotify.note_ui_used(str(body.get("client", ""))[:40])  # 主人在這台下指令：放音樂優先在這台
    prompt = text + voice_hint() if voice else text

    async def run():
        try:
            if not files and await _music_first(text, voice):
                return
            await brain.ask(OWNER_KEY, prompt, role="voice" if voice else "user", files=files)
        except Exception:  # noqa: BLE001
            pass  # 錯誤已經由 brain 發成 error 事件

    t = asyncio.create_task(run())
    _bg.add(t)
    t.add_done_callback(_bg.discard)
    return {"accepted": True}


@router.get("/api/skills")
async def api_skills(req: Request):
    """輸入框「/」選單用：每個 skill 的指令、名稱、說明。"""
    _guard(req)
    from . import skills

    from . import ponytail, skillsync

    p, on = skills.panel(), skillsync.chosen()
    for x in p["items"]:
        x["session"] = x["name"] in on
    return {**p, "pony": ponytail.level(), "ponyLevels": ponytail.LEVELS, "sync": skillsync.status()}


@router.post("/api/skills")
async def api_skills_edit(req: Request):
    """SKILLS 面板：改什麼時候啟用（name＋mode）、要不要同步給 session（name＋session），或寫程式 session 的精簡等級（pony）。"""
    _guard(req)
    from . import ponytail, skills, skillsync

    b = await req.json()
    try:
        if "session" in b:
            return skillsync.set_session(str(b.get("name") or ""), bool(b["session"]))
        if b.get("pony"):
            v = ponytail.set_level(str(b["pony"])); skillsync.kick()  # session 版的精簡開發照等級寫規則
            return {"pony": v}
        return skills.set_mode(str(b.get("name") or ""), str(b.get("mode") or ""))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@router.get("/api/mcp")
async def api_mcp(req: Request):
    """MCP 面板：設定好的外部 MCP、有沒有接上；orb＝桌面程式要不要顯示右下角的光球。"""
    _guard(req)
    from . import mcpext

    items = await asyncio.to_thread(mcpext.listing)
    return {"items": items, "orb": any(x["orb"] and x["up"] for x in items)}


@router.post("/api/mcp")
async def api_mcp_edit(req: Request):
    """MCP 面板：add（name、url、type）、edit（name＋enabled／orb／approve）、remove（name）。下一則訊息就生效，不用重啟。"""
    _guard(req)
    from . import mcpext

    b = await req.json()
    act, name = b.get("action"), str(b.get("name") or "")
    try:
        if act == "add":
            await asyncio.to_thread(mcpext.add, name, str(b.get("url") or ""), str(b.get("type") or "http"))
        elif act == "edit":
            mcpext.edit(name, enabled=b.get("enabled"), orb=b.get("orb"), approve=b.get("approve"))
        elif act == "remove":
            mcpext.remove(name)
        else:
            raise ValueError("不認得的動作")
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    return await api_mcp(req)


# 只在桌面版介面上有用的指令（介面自己處理，不經過大腦）
DESKTOP_CMDS = {"/mcp", "/windows", "/window", "/settings", "/connect", "/3d", "/particles", "/neural", "/mercury", "/grid", "/fullscreen", "/glow", "/labels", "/center", "/layout", "/check", "/reload"}
DESKTOP_HINT = "這是桌面版介面的指令（例如 /windows、/settings、/3d、/fullscreen），請在桌面版的輸入框打，或按右下角的齒輪。"


@router.post("/api/cancel")
async def api_cancel(req: Request):
    """取消主人剛送出、還沒處理完的訊息（介面按 Esc）。"""
    _guard(req)
    from .agent import OWNER_KEY, brain

    return {"cancelled": brain.cancel(OWNER_KEY)}


@router.post("/api/webcall/{rid}/answer")
async def api_webcall_answer(rid: str, req: Request):
    """主人在介面按「接聽」：這時才向 Retell 建立網頁通話，回傳瀏覽器 SDK 要的連線資訊。"""
    _guard(req)
    from . import retell_setup

    p = webcall.take(rid)
    if not p:
        raise HTTPException(status_code=410, detail="這通已經結束或逾時")
    try:
        conn = await retell_setup.create_web_call(p["vars"], p["meta"])
    except Exception as e:  # noqa: BLE001
        bus.publish("error", text=f"建立網頁通話失敗：{e}")
        raise HTTPException(status_code=502, detail=str(e)[:300]) from e
    bus.publish("call", phase="answered", id=rid, call_id=conn.get("call_id"), business_name=p["meta"].get("business_name", ""))
    return conn


@router.post("/api/voice/start")
async def api_voice_start(req: Request):
    """跟 Jarvis 本人語音對話。"""
    _guard(req)
    from . import retell_setup

    if not settings.retell_api_key:
        raise HTTPException(status_code=503, detail="還沒設定 RETELL_API_KEY")
    try:
        return await retell_setup.create_web_call({}, {"kind": "voice"}, voice=True)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(e)[:300]) from e


@router.post("/api/google/auth")
async def api_google_auth(req: Request):
    """開始 Google 授權：回傳要用系統瀏覽器打開的網址。"""
    _guard(req)
    if not settings.google_client_secret.exists():
        raise HTTPException(status_code=409, detail="server 上還沒有 data/client_secret.json")
    origin = str((await req.json()).get("origin", "")).rstrip("/")
    if not re.fullmatch(r"http://(127\.0\.0\.1|localhost):\d{2,5}", origin):
        raise HTTPException(status_code=400, detail="只能從本機（SSH 通道）的介面授權")
    return {"url": google_auth.start_web_auth(origin)}


@router.get("/oauth/google/callback")
async def oauth_google_callback(state: str = "", code: str = "", error: str = ""):
    """Google 同意後導回這裡。這是系統瀏覽器開的，沒有介面的 cookie：靠一次性的 state 驗證。"""
    def page(msg: str, ok: bool) -> HTMLResponse:
        color = "#2ee59d" if ok else "#ff6b6b"
        return HTMLResponse(
            f"<!doctype html><meta charset=utf-8><title>JARVIS</title>"
            f"<body style='background:#05070d;color:#d7e3f4;font-family:sans-serif;display:grid;place-items:center;height:90vh'>"
            f"<div style='text-align:center'><h2 style='color:{color}'>{html.escape(msg)}</h2>"
            f"<p>可以關掉這個分頁，回到 JARVIS。</p></div>", status_code=200 if ok else 400)

    if error:
        return page(f"授權沒有完成：{error}", False)
    try:
        await asyncio.to_thread(google_auth.finish_web_auth, state, code)
    except Exception as e:  # noqa: BLE001
        return page(f"授權失敗：{e}", False)
    bus.publish("notice", text="✅ Google 授權完成：行事曆、Gmail 可以用了")
    return page("✅ Google 授權完成", True)


@router.post("/api/webcall/{rid}/decline")
async def api_webcall_decline(rid: str, req: Request):
    _guard(req)
    p = webcall.take(rid)
    bus.publish("call", phase="declined", id=rid)
    if p:
        from .agent import OWNER_KEY, brain

        async def tell():
            try:
                await brain.ask(OWNER_KEY, f"[通話結果]\n店家：{p['meta'].get('business_name')}\n結果：主人在測試介面拒接，沒有通話。", role="event")
            except Exception:  # noqa: BLE001
                pass

        t = asyncio.create_task(tell())
        _bg.add(t)
        t.add_done_callback(_bg.discard)
    return {"ok": True}


@router.get("/api/system_check")
async def api_system_check(req: Request):
    """系統檢查：各台主機、Google、語音、額度、session…（介面的粒子動畫和清單用）。"""
    _guard(req)
    from . import syscheck

    return await syscheck.run()


@router.get("/api/sessions/board")
async def api_sessions_board(req: Request):
    """各台 Claude session 的狀態（session_alerts 每 30 秒掃一次的結果）：working／waiting／asking／finished／idle／stuck／gone。"""
    _guard(req)
    from . import session_alerts

    from . import claudelogin

    items = [x for x in session_alerts.board() if not x.get("old")]
    for x in items:  # 每列一個帳號顏色的點（不等：還沒查到就先不標）
        a = claudelogin.of_session(x["host"], x["id"], 900)
        x["ah"] = a.get("hue") if a and a.get("in") else None
    return {"items": items, "archived": session_alerts.board(archived=True), "custom": bool(session_alerts._prefs()["order"])}


@router.post("/api/sessions/board")
async def api_sessions_board_edit(req: Request):
    """面板上直接操作：reorder（ids）／remove（id，對話紀錄保留）／hide（id，封存：從清單收起來）／restore（id，放回清單）／rename（id、name）。"""
    _guard(req)
    from . import session_alerts, sessions

    body = await req.json()
    action, sid = body.get("action"), str(body.get("id") or "")
    if action == "reorder":
        ids = body.get("ids")
        if not isinstance(ids, list) or len(ids) > 500:
            raise HTTPException(status_code=400, detail="ids 要是清單")
        session_alerts.reorder([str(x)[:64] for x in ids])
        return {"ok": True}
    if action == "rename" and sid:
        from . import live

        try:
            return {"ok": True, "result": await session_alerts.rename(sid[:64], str(body.get("name") or "").strip()[:60])}
        except (sessions.SessionError, live.LiveError) as e:
            raise HTTPException(status_code=409, detail=str(e)[:400]) from None
    if action not in ("remove", "hide", "restore") or not sid:
        raise HTTPException(status_code=400, detail="不認得的 action")
    if action in ("hide", "restore"):
        (session_alerts.hide if action == "hide" else session_alerts.restore)(sid[:64])
        return {"ok": True}
    try:
        return {"ok": True, "result": await session_alerts.remove(sid)}
    except (sessions.SessionError, RuntimeError) as e:
        raise HTTPException(status_code=409, detail=str(e)[:400]) from None


@router.get("/api/sessions/new")
async def api_session_new_options(req: Request):
    """「＋」表單：可以選的專案、裝置、模型、資料夾。"""
    _guard(req)
    from . import newsession

    return await newsession.options()


@router.post("/api/sessions/new")
async def api_session_new(req: Request):
    """action=name 只取名；其他＝開 session（主人按「開始」就是同意，不再跳卡片）。"""
    _guard(req)
    from . import newsession, sessions

    b = await req.json()
    try:
        if b.get("action") == "name":
            return {"name": await newsession.suggest(*(str(b.get(k) or "")[:600] for k in ("project", "task", "host", "cwd")))}
        r = await newsession.start(b)
    except (sessions.SessionError, ValueError) as e:
        raise HTTPException(status_code=409, detail=str(e)[:500]) from None
    bus.publish("notice", text=f"開好了：{r['host']} 的「{r['name']}」" + ("，先待命，之後可以叫 Jarvis 傳任務給它。" if r["idle"] else "，已經開始做。"))
    return r


@router.get("/api/sessions/chat")
async def api_session_chat(req: Request, id: str, off: int = -1, n: int = 60):
    """一個 session 的對話（off 之後的新內容）和狀態：對話視窗每幾秒問一次。"""
    _guard(req)
    from . import live, sesschat, sessions

    try:
        return await sesschat.view(id[:64], off, n)
    except (live.LiveError, sessions.SessionError) as e:
        raise HTTPException(status_code=409, detail=str(e)[:400]) from None


@router.post("/api/sessions/chat")
async def api_session_say(req: Request):
    """主人在對話視窗直接跟它說話。按送出就是主人同意，不跳確認卡片。"""
    _guard(req)
    from . import live, sesschat, sessions

    b = await req.json()
    if re.match(r"[/／]login\b", str(b.get("text") or "").strip(), re.I):  # 不要把 /login 打進它的畫面：會卡在登入視窗。登入走 /api/sessions/login
        raise HTTPException(status_code=409, detail="這個視窗是舊版，還不認得 /login：重新整理頁面再打一次。")
    try:
        m = sesschat.CMD.match(str(b.get("text") or "").strip())
        if m:  # /model、/effort、/progress：視窗上的選單和按鈕也走這裡
            return {"ok": True, **await sesschat.command(str(b.get("id") or "")[:64], m)}
        return {"ok": True, "how": await sesschat.say(str(b.get("id") or "")[:64], str(b.get("text") or ""), bool(b.get("voice")), owner=True)}
    except (live.LiveError, sessions.SessionError) as e:
        raise HTTPException(status_code=409, detail=str(e)[:400]) from None


@router.post("/api/sessions/login")
async def api_session_login(req: Request):
    """session 視窗的 /login：登入、換、加 Claude 帳號。acct＝哪個帳號資料夾（沒給＝這個 session 自己用的那個）。
    list＝這台有哪些帳號；start＝要登入連結；code＝主人貼回登入頁給的代碼；cancel＝不登了；
    add＝加一個帳號資料夾；trust＝把主人信任過的資料夾帶到那個帳號。連結和代碼不記 log、不發事件。"""
    _guard(req)
    from . import claudelogin, live, sesschat, sessions

    b = await req.json()
    act = str(b.get("action") or "start")
    try:
        sid = str(b.get("id") or "")[:64]
        host = sesschat._find(sid)["host"]
        mine = sessions.acct_of(sid)
        acct = mine if b.get("acct") is None else str(b.get("acct"))[:64]
        if acct and not sessions.ACCT_RE.match(acct):
            raise HTTPException(status_code=400, detail="帳號名稱格式不對")
        if act == "list":
            return {"ok": True, "accounts": await claudelogin.accounts(host), "mine": mine,
                    "hosts": claudelogin.hosts_of(claudelogin.place(host)), "windows": host in settings.windows_hosts}
        if act == "start":
            return {"ok": True, **await claudelogin.start(host, acct)}
        if act == "code":
            return {"ok": True, **await claudelogin.code(host, str(b.get("code") or ""), acct)}
        if act == "cancel":
            await claudelogin.cancel(host, acct)
            return {"ok": True}
        if act == "add":
            return {"ok": True, "accounts": await claudelogin.add(host, str(b.get("name") or "")[:40], b.get("trust") is True)}
        if act == "trust":
            return {"ok": True, "n": await claudelogin.trust(host, acct)}
    except (live.LiveError, sessions.SessionError) as e:
        raise HTTPException(status_code=409, detail=str(e)[:400]) from None
    raise HTTPException(status_code=400, detail="不認得的動作")


@router.post("/api/sessions/files")
async def api_session_files(req: Request):
    """session 視窗附的檔案：存到那個 session 所在的主機，回傳路徑；介面再把路徑寫進要說的話。"""
    _guard(req)
    from . import attachments, live, sesschat, sessions

    b = await req.json()
    try:
        files = attachments.from_json(b.get("files"))
        return {"ok": True, "paths": await attachments.save_on(sesschat._find(str(b.get("id") or "")[:64])["host"], files)}
    except attachments.AttachmentError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except (live.LiveError, sessions.SessionError) as e:
        raise HTTPException(status_code=409, detail=str(e)[:400]) from None


@router.get("/api/sessions/skills")
async def api_session_skills(req: Request, id: str):
    """session 視窗的 Skill 按鈕：那台裝了哪些 skill、哪些在這個 session 開過。"""
    _guard(req)
    from . import live, sesschat, sessions

    try:
        return await sesschat.host_skills(id[:64])
    except (live.LiveError, sessions.SessionError) as e:
        raise HTTPException(status_code=409, detail=str(e)[:400]) from None


@router.get("/api/sessions/ask")
async def api_session_ask(req: Request, id: str):
    """這個 session 停在哪、有哪些選項（專案頁裡直接回覆用）。"""
    _guard(req)
    from . import live, session_alerts, sessions

    try:
        return await session_alerts.ask(id[:64])
    except (live.LiveError, sessions.SessionError) as e:
        raise HTTPException(status_code=409, detail=str(e)[:400]) from None


@router.post("/api/sessions/answer")
async def api_session_answer(req: Request):
    """主人在專案頁直接回答：pick（index、stamp）／reply（text）／ignore。按下去就是主人同意，不再跳確認卡片。"""
    _guard(req)
    from . import live, session_alerts, sessions

    b = await req.json()
    if b.get("action") not in ("pick", "reply", "ignore"):
        raise HTTPException(status_code=400, detail="不認得的 action")
    try:
        return {"ok": True, "result": await session_alerts.answer(str(b.get("id") or "")[:64], b["action"], str(b.get("text") or "")[:live.MAX_TEXT],
                                                                  int(b.get("index", -1)), str(b.get("stamp") or ""))}
    except (live.LiveError, sessions.SessionError) as e:
        raise HTTPException(status_code=409, detail=str(e)[:400]) from None


@router.get("/api/projects")
async def api_projects(req: Request):
    """PROJECTS 面板：每個專案的摘要、session（開著的和以前的）、worktree。"""
    _guard(req)
    from . import projects, session_alerts, worktrees

    return projects.panel(session_alerts.board(), worktrees.latest(), session_alerts.board(archived=True))


@router.post("/api/projects")
async def api_projects_edit(req: Request):
    """reorder（ids，拖曳排序；空的＝自動）／assign（把 session 歸到某個專案）／rename（project、name）／new（name、goal）。"""
    _guard(req)
    from . import projects

    b = await req.json()
    if b.get("action") == "reorder" and isinstance(b.get("ids"), list) and len(b["ids"]) <= 100:
        projects.reorder([str(x)[:40] for x in b["ids"]])
        return {"ok": True}
    if b.get("action") == "assign" and re.fullmatch(r"[0-9a-fA-F-]{8,64}", str(b.get("session") or "")):
        try:
            projects.assign(b["session"], str(b.get("project") or "")[:40], str(b.get("host") or "")[:40], str(b.get("name") or "")[:80])
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from None
        return {"ok": True}
    if b.get("action") == "new":
        try:
            return {"ok": True, "id": projects.create(str(b.get("name") or ""), str(b.get("goal") or ""))["id"]}
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from None
    if b.get("action") == "rename":
        try:
            return {"ok": True, **projects.rename(str(b.get("project") or "")[:40], str(b.get("name") or ""))}
        except ValueError as e:
            raise HTTPException(status_code=409, detail=str(e)) from None
    raise HTTPException(status_code=400, detail="不認得的 action")


@router.get("/api/takeover")
async def api_takeover(req: Request, project: str, places: int = 0):
    """專案視窗的「Jarvis, take over」：現在的狀態、計畫、各角色做到哪、今天的用量。places=1：順便找這個專案的資料夾在哪（打開開關時才查）。"""
    _guard(req)
    from . import takeover

    if places:
        await takeover.places(project[:40])
    return await takeover.status(project[:40])


@router.post("/api/takeover")
async def api_takeover_edit(req: Request):
    """draft（project、goal、host、root：擬計畫）／save（project、roles：主人改計畫）／start（project：主人同意，開工）／off（project：關掉）／
    account（host、label、plan、week_usd：這台電腦用哪個帳號）。按下去就是主人同意，不再跳確認卡片。"""
    _guard(req)
    from . import live, sessions, takeover

    b = await req.json()
    pid, act = str(b.get("project") or "")[:40], b.get("action")
    try:
        if act == "draft":
            return await takeover.draft(pid, str(b.get("goal") or ""), str(b.get("host") or "")[:40], str(b.get("root") or ""))
        if act == "save":
            return await takeover.save(pid, b.get("roles"))
        if act == "start":
            log.info("主人同意分工計畫，開工：%s", pid)
            return await takeover.start(pid)
        if act == "off":
            return await takeover.off(pid)
        if act == "account":
            usd = b.get("week_usd")
            takeover.set_account(str(b.get("host") or "")[:40], str(b.get("label") or ""), str(b.get("plan") or ""),
                                 float(usd) if isinstance(usd, (int, float)) and 0 < usd < 100000 else None)
            return {"ok": True, "accounts": takeover.accounts()}
    except (ValueError, live.LiveError, sessions.SessionError) as e:
        raise HTTPException(status_code=409, detail=str(e)[:400]) from None
    raise HTTPException(status_code=400, detail="不認得的 action")


@router.get("/api/worktrees")
async def api_worktrees(req: Request):
    """Claude session 用的 git worktree：各改了多少、哪個 session 在用（面板用）。"""
    _guard(req)
    from . import worktrees

    return {"items": [{k: v for k, v in w.items() if k not in ("inode", "locked")} for w in await worktrees.scan(fresh=req.query_params.get("fresh") == "1")]}


@router.get("/api/worktrees/diff")
async def api_worktree_diff(req: Request):
    _guard(req)
    from . import sessions, worktrees

    q = req.query_params
    w = next((w for w in await worktrees.scan() if w["path"] == q.get("path") and w["host"] == q.get("host")), None)
    if not w:
        raise HTTPException(status_code=404, detail="這個 worktree 已經不在了")
    try:
        text = await worktrees.diff(w)
    except sessions.SessionError as e:
        raise HTTPException(status_code=409, detail=str(e)[:400]) from None
    return {"text": text, "truncated": len(text.encode()) >= worktrees.MAX_DIFF}


@router.post("/api/worktrees")
async def api_worktree_edit(req: Request):
    """面板上直接按的：merge／remove（會失去東西時先回 needs_confirm，主人再確認一次才帶 force）／notes（傳修改意見）。"""
    _guard(req)
    from . import live, sessions, worktrees

    b = await req.json()
    action, path = b.get("action"), str(b.get("path") or "")
    if action not in ("merge", "remove", "notes") or not path.startswith("/"):
        raise HTTPException(status_code=400, detail="不認得的 action")
    try:
        w = await worktrees.find(path, str(b.get("host") or ""))
        if w["path"] != path:
            raise sessions.SessionError("這個 worktree 已經不在了")
        if action == "merge":
            return await worktrees.merge(w)
        if action == "remove":
            return await worktrees.remove(w, force=b.get("force") is True)
        return {"result": await worktrees.send_notes(w, worktrees.clean_notes(b.get("notes")))}
    except (sessions.SessionError, live.LiveError) as e:
        raise HTTPException(status_code=409, detail=str(e)[:600]) from None


@router.get("/ui/vendor/{name}")
async def vendor_file(name: str):
    if name not in VENDOR:
        raise HTTPException(status_code=404)
    mt = {".wasm": "application/wasm", ".mjs": "text/javascript", ".onnx": "application/octet-stream", ".task": "application/octet-stream", ".js": "text/javascript", ".css": "text/css"}.get(Path(name).suffix)
    return FileResponse(UI_DIR / "vendor" / name, media_type=mt, headers={"Cache-Control": "max-age=86400"} if mt else None)


@router.get("/api/approvals/auto")
async def api_auto_list(req: Request):
    """主人選過「這一類以後不用再問」的動作。"""
    _guard(req)
    from . import approvals

    return {"items": approvals.auto_items()}


@router.post("/api/approvals/auto")
async def api_auto_remove(req: Request):
    """收回一類（之後又會問）。這裡只能收回，不能新增：新增只有主人在卡片上選。"""
    _guard(req)
    from . import approvals

    approvals.auto_remove(str((await req.json()).get("remove") or "")[:300])
    return {"ok": True, "items": approvals.auto_items()}


@router.post("/api/approve")
async def api_approve(req: Request):
    _guard(req)
    body = await req.json()
    if body.get("keep"):  # 主人正在卡片上改內容：不要讓它逾時
        return {"ok": broker.keep(str(body.get("req_id", "")))}
    draft = body.get("text") if isinstance(body.get("text"), str) else None  # 主人在卡片上改過的內容
    if draft is not None and len(draft) > 6000:
        raise HTTPException(status_code=400, detail="太長了（上限 6000 字）")
    card = next((p for p in broker.pending() if p["req_id"] == str(body.get("req_id", ""))), {})
    if "say" not in body and str(body.get("index", "")) == str((card.get("edit") or {}).get("when", "-")) and restart.parse_when(draft or "") is None:
        raise HTTPException(status_code=400, detail="看不懂這個時間，可以打「10 分鐘」「半小時」或「23:00」")
    if "say" in body:  # 語音對話中主人口頭回答：聽得出是哪個選項才算
        answer, alive = await broker.hear(str(body.get("req_id", "")), str(body.get("say", "")), draft)
        if answer is None and alive:
            raise HTTPException(status_code=422, detail="聽不出是同意還是取消")
        if answer is not None:
            log.info("口頭回答確認卡片：%r → %s", str(body.get("say", ""))[:60], answer)
            return {"answer": answer, **({"said": True} if answer == SAID else {})}  # said：講的是別的話，大腦會直接回他，頁面不用先應「好的」
        raise HTTPException(status_code=410, detail="已逾時或已回答")
    answer = broker.resolve(str(body.get("req_id", "")), str(body.get("index", "")), draft)
    if answer is None:
        raise HTTPException(status_code=410, detail="已逾時或已回答")
    log.info("按了確認卡片：%s（填的內容 %r，%s）", answer, (draft or "")[:60], req.headers.get("user-agent", "")[:50])
    return {"answer": answer}


# ---------- 檔案預覽框（show_file） ----------
_INLINE_KINDS = {"image", "video", "audio", "pdf"}


@router.post("/api/ui/active")
async def api_ui_active(req: Request):
    """主人在這台裝置上有操作：之後檔案預覽框優先跳在這台。回傳這台的裝置代號。"""
    _guard(req)
    from . import showfile

    dev = _dev(req)
    showfile.touch(dev)
    return {"dev": dev}


@router.get("/api/shown")
async def api_shown(req: Request):
    _guard(req)
    from . import showfile

    return {"files": showfile.recent(), "dev": _dev(req)}


@router.get("/api/shown/{fid}")
async def api_shown_file(req: Request, fid: str, dl: int = 0):
    """預覽框裡的檔案；dl=1 用下載方式（存到主人正在用的這台電腦）。"""
    _guard(req)
    from . import showfile

    got = showfile.get(fid)
    if not got:
        raise HTTPException(status_code=404)
    m, f = got
    inline = not dl and m.get("kind") in _INLINE_KINDS
    return FileResponse(
        f, media_type=m.get("mime") if inline else "application/octet-stream", filename=m["name"],
        content_disposition_type="inline" if inline else "attachment",
        # sandbox：檔案在新分頁打開時不能跑程式；PDF 例外（Chrome 的 PDF 檢視器在 sandbox 下會被擋）
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=86400",
                 **({} if inline and m.get("kind") == "pdf" else {"Content-Security-Policy": "sandbox"})})


@router.get("/api/shown/{fid}/view")
async def api_shown_view(req: Request, fid: str):
    """Word／PowerPoint／Excel／文字檔的預覽（轉成 HTML）。內容是外部檔案：sandbox＋不准載入任何東西。"""
    _guard(req)
    from . import docview, showfile

    got = showfile.get(fid)
    if not got or not docview.can(got[0]["name"]):
        raise HTTPException(status_code=404)
    try:
        page = await asyncio.to_thread(docview.render, got[1])
    except ValueError as e:
        page = docview.error_page(str(e))
    return Response(page, media_type="text/html; charset=utf-8", headers={
        "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"})


def _dl_sig(fid: str, exp: int) -> str:
    return hmac.new(settings.ui_token.encode(), f"dl:{fid}:{exp}".encode(), "sha256").hexdigest()[:32]


@router.get("/api/shown/{fid}/link")
async def api_shown_link(req: Request, fid: str):
    """桌面 app（pywebview）不能直接下載：給一個 10 分鐘有效、只能下載這個檔案的網址，交給系統瀏覽器去下載。"""
    _guard(req)
    import time

    exp = int(time.time()) + 600
    return {"url": f"/api/dl/{fid}?e={exp}&k={_dl_sig(fid, exp)}"}


@router.get("/api/dl/{fid}")
async def api_dl(fid: str, e: int = 0, k: str = ""):
    import time

    from . import showfile

    if e < time.time() or not hmac.compare_digest(k, _dl_sig(fid, e)):
        raise HTTPException(status_code=404)
    got = showfile.get(fid)
    if not got:
        raise HTTPException(status_code=404)
    m, f = got
    return FileResponse(f, media_type="application/octet-stream", filename=m["name"], content_disposition_type="attachment",
                        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox", "Cache-Control": "no-store"})


# ---------- 家用電腦操控小程式：自己來登記位址和 token（用 UI token 認證） ----------
@router.post("/api/home_helper")
async def api_home_helper(req: Request):
    _guard(req)
    from . import home_pc

    try:
        home_pc.register(await req.json())
    except ValueError:
        raise HTTPException(status_code=400)
    return {"ok": True}


# ---------- 股市框 ----------
@router.post("/api/yt/state")
async def api_yt_state(req: Request):
    """桌面程式的介面回報：這台能放 YouTube、現在在播什麼。"""
    _guard(req)
    from . import youtube

    now = (await req.json()).get("now")
    if dev := _dev(req):
        youtube.note(dev, now if isinstance(now, dict) else None)
    return {"dev": dev}


@router.get("/api/yt/search")
async def api_yt_search(req: Request, q: str = ""):
    _guard(req)
    from . import youtube

    if not q.strip():
        raise HTTPException(status_code=400, detail="沒有要找的字")
    try:
        return {"items": await youtube.search(q.strip()[:100])}
    except youtube.YtError as e:
        raise HTTPException(status_code=502, detail=str(e)) from None


@router.get("/api/stocks")
async def api_stocks(req: Request):
    """台股（證交所 MIS 即時）＋美股（Yahoo）報價、近 60 日收盤，和 Chronos 的短期預測區間（僅供參考）。"""
    _guard(req)
    from . import stocks

    return await stocks.snapshot()


@router.post("/api/stocks")
async def api_stocks_edit(req: Request):
    """自訂清單：{"action": "add"|"remove"|"reset", "sym": "2330"}。"""
    _guard(req)
    from . import stocks

    body = await req.json()
    action, sym = str(body.get("action", "")), str(body.get("sym", ""))
    try:
        if action == "add":
            stocks.add(sym)
        elif action == "remove":
            stocks.remove(sym)
        elif action == "reset":
            stocks.reset()
        else:
            raise ValueError("action 要是 add、remove 或 reset")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return await stocks.snapshot()
