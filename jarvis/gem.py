"""Gemini 模型選擇：介面切換，記在 data/gem_model.txt（優先於 .env 的 GEMINI_MODEL），不用重啟。"""
from __future__ import annotations

import os
import re
import time

import httpx

from . import gemusage
from .config import settings

FILE = settings.data_dir / "gem_model.txt"
DEFAULT = "gemini-flash-latest"
_cache: dict = {"t": 0.0, "list": []}
_SKIP = re.compile(r"tts|image|embed|transcribe|banana|customtools|live|audio|aqa|robotics|computer|learnlm|gemma", re.I)


def current() -> str:
    try:
        m = FILE.read_text(encoding="utf-8").strip()
        if m:
            return m
    except OSError:
        pass
    return os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT


async def models() -> list[str]:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key and time.time() - _cache["t"] > 3600:
        try:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.get("https://generativelanguage.googleapis.com/v1beta/models",
                                headers={"x-goog-api-key": key}, params={"pageSize": 200})
            r.raise_for_status()
            names = [m["name"].split("/", 1)[1] for m in r.json().get("models", [])
                     if "generateContent" in m.get("supportedGenerationMethods", [])]
            _cache.update(t=time.time(), list=sorted(n for n in names if n.startswith("gemini") and not _SKIP.search(n)))
        except Exception:  # noqa: BLE001
            pass
    out = list(_cache["list"])
    for m in (current(), DEFAULT):
        if m not in out:
            out.insert(0, m)
    return out


def set_model(m: str) -> str:
    m = m.strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{3,80}", m):
        raise ValueError("模型名稱不對")
    FILE.write_text(m, encoding="utf-8")
    return m


# ---------- 直接問 Rebekah（主人喊她的名字）：Gemini 回答，記得最近幾輪讓追問接得上 ----------
_hist: list[dict] = []
_hist_t = 0.0
PERSONA = ("你的名字是 Rebekah（蕾貝卡），是主人的私人助理之一（另一位是 Jarvis）。"
           "口語、簡短地回答，第一句要很短（英文六個字、中文十個字以內，先回應或先講結論），你的回答會被念出來，不要用 Markdown、表格或表情符號。"
           "你不能操作任何東西（播放或控制音樂／Spotify、行程、提醒、信件、電話、裝置、電腦、伺服器、系統設定、記住或修改記憶等）。"
           "主人要你做任何需要實際動作的事，絕對不要假裝做到或說你正在做，只回覆 [[TO_JARVIS]] 這一串、不加其他字，系統會轉給 Jarvis。")
NAME_RE = re.compile(r"^\s*(?:hey|hi|ok)?[\s,，]*(?:jarvis|賈維斯|嘉維斯)?[\s,，、。!！]*(?:幫我|請|跟)?(?:問一下|問問|問|叫|ask)?\s*"
                     r"(rebekah|rebecca|rebeca|rebekka|[瑞蕾麗雷莉睿芮][貝蓓北倍][卡嘉佳])[\s,，、:：。!！?？]*(.*)$", re.I | re.S)


def addressed(text: str) -> str | None:
    """主人是在叫 Rebekah：回傳要問她的話（只叫名字就回空字串）；不是就回 None。"""
    m = NAME_RE.match(text or "")
    return m.group(2).strip() if m else None


BACKUPS = ("gemini-3.1-flash-lite", "gemini-flash-lite-latest")


async def _race(body: dict, key: str) -> httpx.Response:
    """先問目前的模型；2.5 秒還沒回或失敗，就同時問備用模型，誰先回成功用誰。"""
    import asyncio

    models = list(dict.fromkeys([current(), *BACKUPS]))
    async with httpx.AsyncClient(timeout=20) as c:
        async def go(m: str) -> httpx.Response:
            gemusage.sent(m)
            r = await c.post(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                             headers={"x-goog-api-key": key}, json=body)
            gemusage.got(m, r)
            if r.status_code != 200:
                raise RuntimeError(f"{m} HTTP {r.status_code}")
            return r
        tasks: set = set()
        started, err = 0, "沒有可用的模型"
        while True:
            if not tasks and started < len(models):  # 一開始，或前面的都失敗了：問下一個
                tasks.add(asyncio.create_task(go(models[started])))
                started += 1
            done, _ = await asyncio.wait(tasks, timeout=2.5 if started < len(models) else None,
                                         return_when=asyncio.FIRST_COMPLETED)
            if not done:  # 太慢：加開下一個模型一起等
                tasks.add(asyncio.create_task(go(models[started])))
                started += 1
                continue
            for d in done:
                tasks.discard(d)
                if d.exception() is None:
                    for t in tasks:
                        t.cancel()
                    return d.result()
                err = str(d.exception())
            if not tasks and started >= len(models):
                raise RuntimeError(err)


async def ask(q: str, chat: bool = False, context: str = "", unsure: str = "", skill: str = "") -> tuple[str, str]:
    """回傳 (回答, 錯誤)。chat=True：帶 Rebekah 的身分和最近的對話。"""
    global _hist_t
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return "", "還沒設定 Gemini API key（~/jarvis/.env 的 GEMINI_API_KEY）"
    gp = settings.data_dir / "gem_prompt.txt"
    sysp = gp.read_text(encoding="utf-8").strip() if gp.exists() else ""
    if chat:
        from .speech import speech_lang
        lang = ("主人設定的語言是英文：一律用英文回答，稱呼主人 sir；除非主人這次明確要你講中文。" if speech_lang() == "en"
                else "主人設定的語言是中文：用繁體中文回答；主人講英文就用英文。")
        sysp = PERSONA + lang + time.strftime("現在時間：%Y-%m-%d %H:%M（%a），台灣時間。") + ("\n\n" + sysp if sysp else "")
        lm = long_memory()
        if lm:  # 跟 Jarvis 共用的長期記憶
            sysp += "\n\n主人的長期記憶（你和 Jarvis 共用）：\n" + lm
        from . import projects, skills
        pj = projects.hint(q, {})[0] or (f"（Jarvis 記著這些專案的摘要：{projects.index()}。主人問其中一個的細節就轉給他。）" if projects.index() else "")
        if pj:
            sysp += "\n\n" + pj.replace("，要更新用 project_status；主人要你叫某個 session 做事或轉達，還是照樣用 send_to_claude_session",
                                             "；要最新的、或要叫 session 做事就轉給 Jarvis")
        sk, used = skills.for_rebekah(q, skill or (skills.REHEAR if unsure else ""))
        if sk:  # 跟 Jarvis 共用的 skill
            sysp += "\n\n" + sk
        if unsure:
            sysp += "\n\n" + unsure
        sysp += skills.always_rules()
        if context:  # 跟 Jarvis 共用記憶：主人最近跟 Jarvis（和你）的對話
            sysp += "\n\n以下是主人最近跟 Jarvis 和你（標 [Rebekah] 的是你說的）的對話，當作你們共用的記憶，需要時接著聊：\n" + context
        if time.time() - _hist_t > 600:
            _hist.clear()
    contents = (list(_hist) if chat and not context else []) + [{"role": "user", "parts": [{"text": q[:2000]}]}]
    body: dict = {"contents": list(contents)}
    if os.environ.get("GEMINI_SEARCH") == "1":
        body["tools"] = [{"google_search": {}}]
    elif chat:  # 免費版 Gemini 不能用內建 Google 搜尋：給她 JARVIS 的搜尋（Google 官方 API → Yahoo）
        body["tools"] = [{"functionDeclarations": [{"name": "web_search",
            "description": "上網搜尋最新資訊（活動、時間、新聞、價格、營業時間…）。不確定或需要即時資訊時一定要先搜，不要猜。",
            "parameters": {"type": "OBJECT", "properties": {"query": {"type": "STRING"}}, "required": ["query"]}}]}]
    if sysp:
        body["system_instruction"] = {"parts": [{"text": sysp}]}
    if chat:  # 先判斷要不要實際動手（結構化輸出，比單純提示可靠）
        body["generationConfig"] = {"responseMimeType": "application/json", "responseSchema": {
            "type": "OBJECT", "propertyOrdering": ["needs_action", "answer"],
            "properties": {"needs_action": {"type": "BOOLEAN", "description": "主人這句話是不是要求實際去做某件事（播放／控制音樂、設定提醒或行程、寄信、打電話、操作裝置或電腦、記住或修改記憶、新增／修改／刪除／還原 skill…）。只是問問題、聊天、問意見＝false"},
                           "answer": {"type": "STRING", "description": "needs_action 為 false 時給主人的回答；true 時留空"}},
            "required": ["needs_action", "answer"]}}
    try:
        for rnd in range(3):  # 她要搜尋：幫她搜，把結果交回去再問一次
            if rnd == 2 and "tools" in body:  # 最後一輪：不准再搜，用手上的結果回答
                body["toolConfig"] = {"functionCallingConfig": {"mode": "NONE"}}
            r = await _race(body, key)
            msg = r.json().get("candidates", [{}])[0].get("content", {})
            parts = msg.get("parts", [])
            calls = [x["functionCall"] for x in parts if "functionCall" in x]
            if not calls:
                break
            from . import browser
            outs = []
            for fc in calls:
                q2 = str((fc.get("args") or {}).get("query", ""))[:200]
                try:
                    res = await browser.open_page(query=q2)
                except Exception as e:  # noqa: BLE001
                    res = {"error": str(e)[:200]}
                outs.append({"functionResponse": {"name": fc.get("name", "web_search"), "response": res}})
            body["contents"] = body["contents"] + [msg, {"role": "user", "parts": outs}]
        ans = "".join(x.get("text", "") for x in parts).strip()
        if chat:
            import json as _json
            try:
                j = _json.loads(ans)
                ans = TO_JARVIS if j.get("needs_action") else str(j.get("answer") or "").strip()
            except ValueError:
                pass
    except Exception as e:  # noqa: BLE001
        return "", str(e)[:120] or type(e).__name__
    if chat and ans:
        skills.rebekah_did(used, TO_JARVIS in ans)
    if chat and ans:
        _hist.extend([contents[-1], {"role": "model", "parts": [{"text": ans}]}])
        del _hist[:-12]
        _hist_t = time.time()
    return ans, ("" if ans else "Gemini 沒有回答")


# ---------- 這句話要誰回答：用 Gemini（輕量模型，約 0.5 秒）理解文意 ----------
MARK = "〔Rebekah對話中〕"  # 介面加在語音前面：主人目前正在跟 Rebekah 講
R_NAME = re.compile(r"r[eu][bp]e[ck]{1,2}ah?|rebeca|[瑞蕾麗雷莉睿芮][貝蓓北倍][卡嘉佳]", re.I)
J_NAME = re.compile(r"jarvis|charvis|darvis|[加佳嘉假甲家查賈贾價][維为维微威衛為偉伟][斯絲丝司思死士]", re.I)
ROUTE_PROMPT = """主人有兩位語音助理：Jarvis（主要助理，負責工作、系統、行程、設定等）和 Rebekah（另一位助理）。
主人目前正在跟 {partner} 對話。判斷主人這句話要由誰來回應：
- 主人直接對 Rebekah 說話（叫她的名字跟她講話、問她問題），或要別人去問 Rebekah（例如「幫我問一下 Rebekah …」）→ rebekah
- 主人直接叫 Jarvis 跟他講話 → jarvis
- 主人只是提到某位助理（例如「Rebekah 剛剛說的對嗎」「把 Rebekah 的聲音改一下」「Rebekah 的回答太慢」）→ 由目前的對話對象 {partner} 回應；但如果是要調整或設定 Rebekah 的功能，交給 jarvis
只回 JSON：{{"to": "rebekah" 或 "jarvis", "question": "如果交給 rebekah：要給她的話（去掉稱呼和「幫我問一下」這類轉述的部分）；否則空字串"}}
主人這句話：{text}"""


async def route(text: str, partner: str) -> tuple[str, str]:
    """回傳 (rebekah|jarvis, 給 Rebekah 的話)。沒提到任何名字：維持目前的對話對象。"""
    import json as _json

    if not R_NAME.search(text) and not J_NAME.search(text):
        return partner, text
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key:
        body = {"contents": [{"role": "user", "parts": [{"text": ROUTE_PROMPT.format(partner=partner, text=text[:600])}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
        try:
            gemusage.sent("gemini-3.1-flash-lite")
            async with httpx.AsyncClient(timeout=4) as c:
                r = await c.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent",
                                 headers={"x-goog-api-key": key}, json=body)
            gemusage.got("gemini-3.1-flash-lite", r)
            j = _json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
            to = "rebekah" if j.get("to") == "rebekah" else "jarvis"
            return to, (str(j.get("question") or "").strip() or text) if to == "rebekah" else text
        except Exception:  # noqa: BLE001  判斷失敗：退回「開頭叫名字」的規則
            pass
    q = addressed(text)
    return ("rebekah", q or text) if q is not None else (partner, text)


def long_memory(limit: int = 24000) -> str:
    """Jarvis 的長期記憶（共用）。"""
    from .memory import memory

    out, n = [], 0
    for m in memory.all():
        line = f"- [{m.get('category', '')}] {m['text']}"
        n += len(line)
        if n > limit:
            break
        out.append(line)
    return "\n".join(out)


# ---------- Jarvis 轉問 Rebekah：Jarvis 先說一聲，Rebekah 自己回答主人 ----------
RELAYED = "[[REBEKAH_ANSWERED]]"
TO_JARVIS = "[[TO_JARVIS]]"
_relay: list[str] = []


def pop_relay() -> str:
    return _relay.pop() if _relay else ""


async def relay(q: str) -> tuple[str, str]:
    """Jarvis（Claude）用 ask_gem 時：介面先念 Jarvis 的一句，再由 Rebekah 用她的聲音回答。回傳 (回答, 錯誤)。"""
    from .events import bus
    from .memory import log_turn, recent_history
    from .speech import speech_lang

    line = "I'm asking Rebekah on this one, sir." if speech_lang() == "en" else "這題我問一下 Rebekah。"
    bus.publish("message", role="assistant", text=line, who="jarvis")
    ans, err = await ask(q, chat=True, context=recent_history("owner", 10, 4000))
    if TO_JARVIS in ans:  # 她判斷要實際動手：Jarvis 自己處理
        return "", "這件事需要實際操作，Rebekah 不能做，請你自己處理"
    if ans:
        log_turn("owner", "assistant", "[Rebekah] " + ans)
        bus.publish("message", role="assistant", text=ans[:4000], who="rebekah")
        _relay.append(f"Rebekah：{ans}")
    return ans, err
