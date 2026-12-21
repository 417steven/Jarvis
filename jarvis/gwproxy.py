"""把 Claude 格式（/v1/messages）轉成 OpenAI 的 Chat Completions，給 LiteLLM 閘道上只支援後者的模型用（例如 mistral-5-nano）。

大腦的迴圈（Claude Code）只會講 Claude 格式：它連到 JARVIS 自己的 /gw，這裡轉成閘道要的格式，再把回答轉回去。
- 只給 JARVIS 自己開的子程序用：每次啟動產生一組隨機通行碼，閘道的金鑰留在這裡，不交給子程序。
- 只轉送到 .env 設定的那個閘道、只收設定過的模型。
"""
from __future__ import annotations

import hmac
import logging
import secrets

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .config import settings
from .gwconv import Stream, from_chat, to_chat

log = logging.getLogger(__name__)
router = APIRouter()
TOKEN = secrets.token_urlsafe(32)
MAX_ROUNDS = 8  # 主人說一句話，最多連續用幾輪工具；到了就要它用手上的資料回答（小模型會停不下來）
def base_url() -> str:
    return f"http://127.0.0.1:{settings.server_port}/gw"


def _guard(req: Request) -> None:
    given = (req.headers.get("authorization") or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(given.encode(), TOKEN.encode()):
        raise HTTPException(status_code=404)


def _fail(status: int, text: str) -> JSONResponse:
    log.warning("閘道回 %s：%s", status, text[:300])
    return JSONResponse({"type": "error", "error": {"type": "api_error", "message": text[:300]}}, status_code=status)


@router.post("/gw/v1/messages")
async def messages(req: Request):
    _guard(req)
    body = await req.json()
    model = str(body.get("model") or "")
    if model not in settings.litellm_chat_models.values():
        return _fail(404, f"沒有設定這個模型：{model[:60]}")
    chat = to_chat(body, MAX_ROUNDS)
    url, head = settings.litellm_url + "/v1/chat/completions", {"Authorization": f"Bearer {settings.litellm_key}"}
    client = httpx.AsyncClient(timeout=httpx.Timeout(90, connect=10))
    try:
        if not body.get("stream"):
            async with client:
                r = await client.post(url, headers=head, json=chat)
            return _fail(r.status_code, r.text) if r.status_code != 200 else JSONResponse(from_chat(r.json(), model))
        r = await client.send(client.build_request("POST", url, headers=head, json={**chat, "stream": True, "stream_options": {"include_usage": True}}), stream=True)
        if r.status_code != 200:
            text = (await r.aread()).decode(errors="replace")
            await client.aclose()
            return _fail(r.status_code, text)
    except httpx.HTTPError as e:
        await client.aclose()
        return _fail(502, f"連不到閘道：{type(e).__name__}")

    async def pump():
        st = Stream(model)
        try:
            yield st.start()
            async for line in r.aiter_lines():
                if ev := st.feed(line):
                    yield ev
            yield st.finish()
        except httpx.HTTPError as e:
            yield st.error(f"閘道斷線：{type(e).__name__}")
        finally:
            await r.aclose()
            await client.aclose()

    return StreamingResponse(pump(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@router.post("/gw/v1/messages/count_tokens")
async def count_tokens(req: Request):
    _guard(req)
    return {"input_tokens": len(await req.body()) // 3}  # 粗估就好：只用來決定要不要整理對話
