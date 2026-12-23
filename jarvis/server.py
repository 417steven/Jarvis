"""FastAPI：接 Retell 的 webhook 與通話中的 custom function。

兩個 app：
- app（127.0.0.1:SERVER_PORT，只有本機／SSH 通道進得來）：下面全部 + 操作介面 /ui、/api/*
- public_app（127.0.0.1:PUBLIC_PORT，Cloudflare 通道對外公開的就是它）：只有 /retell/* 和 /health，
  操作介面不會被公開

- POST /retell/webhook               通話事件（call_ended 時把逐字稿交給大腦收尾）
- POST /retell/function/{name}       通話中電話 agent 呼叫的工具
- GET  /health
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
from typing import Awaitable, Callable

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response

from .agent import OWNER_KEY, brain
from .approvals import broker
from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)
retell_router = APIRouter()

# 由 main.py 注入：把文字送到你的 Telegram
notify: Callable[[str], Awaitable[None]] | None = None
# 存檔：重開機後 Retell 重送同一通的 webhook 也不會處理兩次
HANDLED_FILE = settings.data_dir / "handled_calls.json"
_handled_calls: set[str] = set(read_json(HANDLED_FILE, []))
_bg: set[asyncio.Task] = set()


async def _verified_json(req: Request) -> dict:
    # 簽章是對 Retell 送來的「原始」內容算的；重新 json.dumps 會因空白／順序不同而對不上
    raw = (await req.body()).decode("utf-8")
    body = json.loads(raw)
    if settings.retell_skip_signature:
        return body
    if not settings.retell_api_key:  # 空金鑰算出來的簽章誰都能偽造：沒設定就一律拒絕
        raise HTTPException(status_code=401, detail="bad signature")
    sig = req.headers.get("x-retell-signature", "")
    try:
        from retell import Retell

        valid = Retell(api_key=settings.retell_api_key).verify(
            raw,
            api_key=settings.retell_api_key,
            signature=sig,
        )
    except Exception:  # noqa: BLE001
        log.exception("signature verify error")
        valid = False
    if not valid:
        raise HTTPException(status_code=401, detail="bad signature")
    return body


def _spawn(coro) -> None:
    t = asyncio.create_task(coro)
    _bg.add(t)
    t.add_done_callback(_bg.discard)


@retell_router.get("/health")
async def health() -> dict:
    from pathlib import Path
    try:  # 介面版本：網頁發現跟自己載入時不同，就在閒置時自動重新載入
        ui = int((Path(__file__).parent / "ui" / "index.html").stat().st_mtime)
    except OSError:
        ui = 0
    return {"ok": True, "ui": ui}


@retell_router.post("/retell/webhook")
async def retell_webhook(req: Request) -> Response:
    body = await _verified_json(req)
    event, call = body.get("event"), body.get("call", {})
    call_id = call.get("call_id", "")
    log.info("retell event %s %s", event, call_id)

    if event == "call_started":
        from .events import bus

        meta = call.get("metadata") or {}
        bus.publish("call", phase="started", call_id=call_id, business_name=meta.get("business_name", ""))
    if (call.get("metadata") or {}).get("kind") == "voice":
        return Response(status_code=204)  # 語音對話：內容已經在對話紀錄裡，不用收尾
    if event == "call_ended" and call_id not in _handled_calls:
        _handled_calls.add(call_id)
        write_json(HANDLED_FILE, sorted(_handled_calls)[-500:])
        _spawn(_finish_call(call))
    return Response(status_code=204)


async def _finish_call(call: dict) -> None:
    meta = call.get("metadata") or {}
    prompt = (
        "[通話結果]\n"
        f"店家：{meta.get('business_name', '?')}\n"
        f"任務：{meta.get('task', '?')}\n"
        f"結束原因：{call.get('disconnection_reason', '?')}\n"
        f"通話長度（秒）：{round((call.get('duration_ms') or 0) / 1000)}\n\n"
        f"逐字稿：\n{call.get('transcript') or '（無）'}"
    )
    try:
        reply = await brain.ask(OWNER_KEY, prompt, role="event")
    except Exception as e:  # noqa: BLE001
        log.exception("finish_call failed")
        reply = f"⚠️ 處理通話結果時出錯：{e}"
    if notify:
        await notify(reply)


# ---------- 通話中的 custom functions ----------
# Retell 送來的 body：{"name": ..., "call": {...}, "args": {...}}


@retell_router.post("/retell/function/request_approval")
async def fn_request_approval(req: Request) -> dict:
    body = await _verified_json(req)
    args = body.get("args", {})
    meta = (body.get("call") or {}).get("metadata") or {}
    question = f"☎️ {meta.get('business_name', '店家')} 通話中：\n{args.get('question', '?')}"
    options = args.get("options") or ["同意", "不同意"]
    # 要比 Retell 後台設定的 function timeout 短（建議後台設 120 秒）
    from .approvals import default_spoken

    ans = await broker.ask(question, options, timeout=100, spoken=default_spoken(str(args.get("question", "")), options))
    if ans is None:
        return {"result": "主人沒有及時回覆。請告訴對方稍後會再回電確認，並禮貌結束通話。"}
    return {"result": f"主人的回答：{ans}"}


@retell_router.post("/retell/function/ask_jarvis")
async def fn_ask_jarvis(req: Request) -> dict:
    """語音對話：把主人說的話交給大腦，回覆給語音 agent 念出來。"""
    body = await _verified_json(req)
    text = str(body.get("args", {}).get("request", "")).strip()
    if not text:
        return {"result": "沒有聽到要求，請主人再說一次。"}
    prompt = f"{text}\n\n（主人正在用語音跟你對話：回覆要口語，一句話講完，最多兩句；直接講答案或結果，不要開場白、不要交代過程、結尾不要問還需要什麼；不要用 markdown、表格或網址。需要確認的事一樣會跳卡片。）"
    try:
        # Retell 這邊最多等 120 秒
        reply = await asyncio.wait_for(brain.ask(OWNER_KEY, prompt, role="voice"), timeout=110)
    except asyncio.TimeoutError:
        return {"result": "這件事還在處理，處理完會出現在操作介面上。"}
    except Exception as e:  # noqa: BLE001
        log.exception("ask_jarvis failed")
        return {"result": f"處理時出錯了：{e}"}
    return {"result": reply}


@retell_router.post("/retell/function/verify_pin")
async def fn_verify_pin(req: Request) -> dict:
    body = await _verified_json(req)
    pin = str(body.get("args", {}).get("pin", "")).strip()
    ok = bool(settings.owner_pin) and hmac.compare_digest(pin, settings.owner_pin)
    return {"result": "verified" if ok else "invalid"}


def _make_app(public: bool) -> FastAPI:
    a = FastAPI(title="JARVIS", docs_url=None, redoc_url=None, openapi_url=None)
    a.include_router(retell_router)
    if not public and settings.litellm_chat_models:
        from .gwproxy import router as gw_router

        a.include_router(gw_router)  # 每次啟動換一組通行碼，只有 JARVIS 自己開的子程序進得來
    if not public:
        from .ui_routes import router as ui_router

        a.include_router(ui_router)
    return a


app = _make_app(public=False)
public_app = _make_app(public=True)
