"""用 Retell API 建立／更新電話 agent，不用在後台手動點。

- ensure_agent()：第一次建立 Retell LLM（prompt + 工具）和 agent（中文語音、webhook），id 存在 data/retell.json
- sync_public_url(url)：公開網址（Cloudflare 通道）變了，就更新工具網址和 webhook
- 也可以手動跑：python -m jarvis.retell_setup [--url https://xxx.trycloudflare.com] [--recreate]

RETELL_AGENT_ID 有填在 .env 的話，就用那個 agent，不會自動建立。
"""
from __future__ import annotations

import asyncio
import logging
import sys

from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)

STATE_FILE = settings.data_dir / "retell.json"

GENERAL_PROMPT = """你是主人的私人助理，代表主人打電話給「{{business_name}}」。用台灣用語的中文（普通話）說話。

## 任務
{{task}}

## 其他資訊（主人姓名、車型等，對方問到時才提供）
{{notes}}

## 主人可以的時段
{{available_slots}}

## 規則
- 對方接起來後，第一句就說明：「您好，我是 AI 語音助理，代表我的主人來電，想要……」
- 說話簡短、口語、有禮貌，一次只問一件事。
- 只接受落在「主人可以的時段」內的時間。對方提出的時間不在範圍內，或需要額外付費、需要決定細節時，
  先說「請稍等，我確認一下」，然後呼叫 request_approval，把對方的提議寫成簡短問題，
  options 給 2–3 個短選項（例如 ["接受週六10點", "不接受"]）。照主人的回答繼續。
- 約成後，複誦一次日期、時間、店家要你記下的姓名或資訊，然後道謝，呼叫 end_call 結束。
- 對方問你不知道的資訊，就說會請主人再回電，不要編造。
- 被要求轉接真人或對方不願和 AI 對話時，禮貌道歉並結束通話。
"""


VOICE_PROMPT = """你是 JARVIS 的語音介面，正在跟主人本人用語音對話。用台灣用語的中文（普通話）說話。

## 規則
- 主人說的任何要求或問題（查資料、行程、記事、email、伺服器、打電話、記住某件事……），一律呼叫 ask_jarvis，
  把主人這句話完整轉述給它（必要時補上前面對話的上下文），不要自己回答、不要編造。
- 拿到 ask_jarvis 的結果後，用口語、簡短地念給主人聽：不要念 markdown 符號、表格、網址、長串 id；
  數字和時間用自然的說法。內容很長就先講重點，問主人要不要聽細節。
- 只有打招呼、「聽得到嗎」這類閒聊可以直接回答。
- 主人說「沒事了」「掰掰」之類，簡短道別後呼叫 end_call。
"""


def _client():
    from retell import Retell

    if not settings.retell_api_key:
        raise RuntimeError("沒有 RETELL_API_KEY（請填在 .env）")
    return Retell(api_key=settings.retell_api_key)


def state() -> dict:
    return read_json(STATE_FILE, {})


def agent_id() -> str:
    return settings.retell_agent_id or state().get("agent_id", "")


def _tools(public_url: str) -> list[dict]:
    return [
        {
            "type": "custom",
            "name": "request_approval",
            "description": "對方提出的時間不在主人可以的時段、要額外付費、或需要主人決定細節時，暫停並詢問主人。",
            "url": f"{public_url}/retell/function/request_approval",
            "method": "POST",
            "speak_during_execution": True,
            "execution_message_description": "請稍等，我確認一下。",
            "execution_message_type": "static_text",
            "speak_after_execution": True,
            "timeout_ms": 120000,
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "要問主人的問題，一句話"},
                    "options": {"type": "array", "items": {"type": "string"}, "description": "2-3 個短選項"},
                },
                "required": ["question"],
            },
        },
        {"type": "end_call", "name": "end_call", "description": "任務完成或對方要結束時，道別後掛斷。"},
    ]


def _voice_tools(public_url: str) -> list[dict]:
    return [
        {
            "type": "custom",
            "name": "ask_jarvis",
            "description": "把主人的要求或問題交給 JARVIS 大腦處理（它有記憶、行事曆、email、伺服器、打電話等工具），回傳要告訴主人的內容。",
            "url": f"{public_url}/retell/function/ask_jarvis",
            "method": "POST",
            "speak_during_execution": True,
            "execution_message_description": "好，我處理一下。",
            "execution_message_type": "static_text",
            "speak_after_execution": True,
            "timeout_ms": 120000,
            "parameters": {
                "type": "object",
                "properties": {"request": {"type": "string", "description": "主人的話，完整轉述"}},
                "required": ["request"],
            },
        },
        {"type": "end_call", "name": "end_call", "description": "主人說要結束對話時，道別後掛斷。"},
    ]


def _ensure_voice_sync(st: dict, public_url: str) -> dict:
    """「跟 Jarvis 語音對話」用的 agent。沒有 webhook：對話內容已經在大腦的對話紀錄裡。"""
    if st.get("voice_agent_id"):
        return st
    c = _client()
    llm = c.llm.create(
        general_prompt=VOICE_PROMPT,
        general_tools=_voice_tools(public_url),
        start_speaker="agent",
        begin_message="我在，請說。",
    )
    agent = c.agent.create(
        agent_name="JARVIS 語音",
        response_engine={"type": "retell-llm", "llm_id": llm.llm_id},
        voice_id=st.get("voice_id") or _pick_voice(c),
        language="zh-CN",
        max_call_duration_ms=30 * 60 * 1000,
        end_call_after_silence_ms=2 * 60 * 1000,
    )
    st = {**st, "voice_agent_id": agent.agent_id, "voice_llm_id": llm.llm_id, "voice_public_url": public_url}
    write_json(STATE_FILE, st)
    log.info("已建立語音對話 agent %s", agent.agent_id)
    return st


def _pick_voice(c) -> str:
    if settings.retell_voice_id:
        return settings.retell_voice_id
    voices = c.voice.list()
    def score(v) -> int:
        text = f"{v.voice_name} {v.accent or ''}".lower()
        s = 0
        if any(k in text for k in ("taiwan", "mandarin", "chinese", "zh")):
            s += 10
        if (v.gender or "").lower() == "female":
            s += 2
        if (v.provider or "").lower() in ("elevenlabs", "11labs"):
            s += 1
        return s
    best = max(voices, key=score)
    log.info("選用語音 %s（%s, %s, %s）", best.voice_id, best.voice_name, best.accent, best.provider)
    if score(best) < 10:
        log.warning("找不到標明中文的語音，先用 %s；可以在 .env 設 RETELL_VOICE_ID 指定", best.voice_id)
    return best.voice_id


def _ensure_agent_sync(public_url: str, recreate: bool = False) -> dict:
    if settings.retell_agent_id and not recreate:
        return {"agent_id": settings.retell_agent_id, "managed": False}
    st = state()
    if st.get("agent_id") and not recreate:
        return st
    c = _client()
    llm = c.llm.create(
        general_prompt=GENERAL_PROMPT,
        general_tools=_tools(public_url),
        start_speaker="user",  # 撥出去時是對方先開口（「您好，XX 店」）
        begin_after_user_silence_ms=3000,  # 對方 3 秒沒出聲就由 agent 先開口
        default_dynamic_variables={"business_name": "店家", "task": "", "notes": "", "available_slots": ""},
    )
    agent = c.agent.create(
        agent_name="JARVIS 電話助理",
        response_engine={"type": "retell-llm", "llm_id": llm.llm_id},
        voice_id=_pick_voice(c),
        language="zh-CN",
        webhook_url=f"{public_url}/retell/webhook",
        max_call_duration_ms=10 * 60 * 1000,
        end_call_after_silence_ms=30 * 1000,
    )
    st = {"agent_id": agent.agent_id, "llm_id": llm.llm_id, "public_url": public_url, "managed": True}
    write_json(STATE_FILE, st)
    log.info("已建立 Retell agent %s（LLM %s）", agent.agent_id, llm.llm_id)
    return st


def _sync_public_url_sync(public_url: str) -> None:
    st = _ensure_voice_sync(_ensure_agent_sync(public_url), public_url)
    if st.get("voice_public_url") != public_url:
        _client().llm.update(st["voice_llm_id"], general_tools=_voice_tools(public_url))
        st = {**st, "voice_public_url": public_url}
        write_json(STATE_FILE, st)
    if not st.get("managed"):
        log.warning("RETELL_AGENT_ID 是手動指定的：工具網址和 webhook 請自己在 Retell 後台改成 %s", public_url)
        return
    if st.get("public_url") == public_url:
        return
    c = _client()
    c.llm.update(st["llm_id"], general_tools=_tools(public_url))
    c.agent.update(st["agent_id"], webhook_url=f"{public_url}/retell/webhook")
    write_json(STATE_FILE, {**st, "public_url": public_url})
    log.info("Retell 的工具網址和 webhook 已更新為 %s", public_url)


async def sync_public_url(public_url: str) -> None:
    await asyncio.to_thread(_sync_public_url_sync, public_url)


async def create_web_call(dynamic_vars: dict[str, str], metadata: dict, voice: bool = False) -> dict:
    """建立網頁通話，回傳瀏覽器 SDK 要的連線資訊（access_token 30 秒內要用掉）。
    voice=True：跟 Jarvis 本人語音對話；否則是電話 agent 打給店家（網頁測試）。"""

    def run() -> dict:
        aid = state().get("voice_agent_id") if voice else agent_id()
        if not aid:
            raise RuntimeError("語音 agent 還沒建立（要等 Cloudflare 通道開好、有 RETELL_API_KEY）")
        r = _client().call.create_web_call(
            agent_id=aid,
            retell_llm_dynamic_variables={k: str(v) for k, v in dynamic_vars.items()},
            metadata=metadata,
        )
        d = r.model_dump() if hasattr(r, "model_dump") else dict(r)
        return {k: d.get(k) for k in ("call_id", "access_token", "transport", "ice_servers")}

    return await asyncio.to_thread(run)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = sys.argv[1:]
    url = args[args.index("--url") + 1] if "--url" in args else (state().get("public_url") or settings.public_base_url)
    if not url:
        sys.exit("需要公開網址：--url https://xxx.trycloudflare.com（JARVIS 啟動通道後會自動處理）")
    print(_ensure_agent_sync(url.rstrip("/"), recreate="--recreate" in args))
