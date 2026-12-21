"""音樂的指令不排隊：「下一首」「暫停音樂」這類直接送給 Spotify，不經過大腦（不用等、不花 token）。
大腦正在忙別的事時，「放點輕鬆的歌」也不等它：用小模型挑一次就播。聽不懂的一律回 None，照原本的路走。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

from .config import settings

log = logging.getLogger(__name__)
_LEAD = re.compile(r"^(?:hey|ok(?:ay)?|jarvis|rebe[ck]{1,2}ah?|please|can you|could you|幫我|請|麻煩|可以|可不可以|你|直接|那|先|給我|[,，.。!！\s])+", re.I)
_TAIL = re.compile(r"(?:please|sir|now|for me|thanks?|thank you|謝謝|好嗎|好不好|可以嗎|一下|吧|啦|喔|哦|了|嗎|[,，.。!！?？\s])+$", re.I)
_SONG = r"(?:首|手|曲|首歌|手歌|首曲子)"
# 整句剛好是這個意思才算（「換一首輕鬆的」「下一首是什麼」不算，交給大腦）
_RULES = [(a, re.compile(p, re.I)) for a, p in (
    ("next", rf"(?:切|換|跳|跳到|切到|換到|播|播放|放|聽|我要聽|我想聽)?[下夏]一?{_SONG}|切歌|換歌|[換切]一?首(?:歌)?|[換切]別首(?:歌)?|跳過這一?首(?:歌)?|我?(?:不想|不要)聽這一?首(?:歌)?"
             r"|(?:play |skip to |go to )?(?:the )?next (?:song|track)|skip (?:this|the|that) (?:song|track|one)|skip (?:song|track)|change (?:the |this )?(?:song|track)|play (?:another|a different) (?:song|one)"),
    ("previous", rf"(?:切|換|跳|跳到|切到|回|回到|播|播放|放|聽|我要聽|我想聽)?上一?{_SONG}|(?:play |go back to |go to )?(?:the )?(?:previous|last) (?:song|track)"),
    ("pause", r"(?:暫停|停止|停掉|停|關掉|關)(?:播放)?(?:音樂|歌|歌曲|放歌)|(?:音樂|歌)(?:先)?(?:暫停|停|停掉|關掉|關)|不要(?:再)?(?:放|播)(?:歌|音樂)"
              r"|(?:pause|stop|turn off|mute) (?:the |this )?(?:music|song)|stop playing(?: music)?"),
    ("resume", r"(?:繼續|恢復)(?:播放|播|放)?(?:音樂|歌|歌曲)|繼續(?:播放|播|放歌)|(?:resume|continue|unpause) (?:the )?(?:music|song)|(?:resume|continue) playing"),
)]
_MAYBE = [(a, re.compile(p, re.I)) for a, p in (("next", "切割|切個"), ("pause", "暫停|停止播放|pause"))]  # 正在放音樂才算
_PLAY = re.compile(r"(?:[播放聽換來].{0,30}(?:歌|音樂|曲|首|專輯|歌單|playlist))|\b(?:play|put on|listen to)\b.{0,60}\b(?:songs?|music|tracks?|playlist|album|something)\b", re.I)
_NOTPLAY = re.compile(r"提醒|行事曆|分鐘後|點的時候|完成後|的時候|報告|session|remind|when ", re.I)
SAY = {"next": ("Next track, sir.", "好，下一首。"), "previous": ("Previous track, sir.", "好，上一首。"),
       "pause": ("Music paused, sir.", "音樂停了。"), "resume": ("Music's back on, sir.", "繼續播。")}


def _core(text: str) -> str:
    return _TAIL.sub("", _LEAD.sub("", text.strip())).strip()


def parse(text: str) -> tuple[str, bool] | None:
    """(動作, 是不是要先確認正在放音樂)。"""
    t = _core(text)
    if not t or len(t) > 40:
        return None
    for rules, check in ((_RULES, False), (_MAYBE, True)):
        for a, p in rules:
            if p.fullmatch(t):
                return a, check
    return None


def wants_play(text: str) -> bool:
    return len(text) <= 80 and bool(_PLAY.search(text)) and not _NOTPLAY.search(text)


_PICK = """主人用語音要 Spotify 放音樂（句子可能有聽錯的字）。只輸出一行 JSON，不要其他字：
{"query": "Spotify 搜尋字", "kind": "playlist|track|artist|album", "say": "用%s講一句話說你要放什麼，10 個字左右"}
- 說情境或風格（輕鬆、工作、睡前）→ kind=playlist，query 寫 2～5 個字，參考主人的喜好；主人說不要什麼就避開。
- 說了歌名 → track，歌手 → artist。
- 這句其實不是要放音樂，或還要你做別的事 → 只輸出 {}"""


async def _pick(text: str) -> dict:
    from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

    from .memory import memory
    from .speech import speech_lang

    likes = [m["text"][:120] for m in memory.all() if re.search(r"歌|音樂|music|spotify", m["text"], re.I)][:6]
    opts = ClaudeAgentOptions(model=settings.speech_model, system_prompt=_PICK % ("英文（稱呼 sir）" if speech_lang() == "en" else "中文"),
                              tools=[], allowed_tools=[], setting_sources=[], max_turns=1, cwd=str(settings.data_dir))
    out = ""
    async for msg in query(prompt=("喜好：" + "；".join(likes) + "\n" if likes else "") + "主人說：" + text, options=opts):
        if isinstance(msg, ResultMessage):
            out = msg.result or ""
    m = re.search(r"\{.*\}", out, re.S)
    return json.loads(m[0]) if m else {}


async def handle(text: str, busy: bool) -> tuple[str, bool] | None:
    """做完了回 (要跟主人說的話, 成功與否)；不是音樂指令回 None。"""
    from . import spotify
    from .speech import speech_lang

    if not spotify.authorized():
        return None
    en = speech_lang() == "en"
    try:
        hit = parse(text)
        if hit:
            if hit[1] and not (await asyncio.wait_for(spotify.now_playing(), 4)).get("playing"):
                return None
            await asyncio.wait_for(spotify.control(hit[0]), 10)
            return SAY[hit[0]][0 if en else 1], True
        if busy and wants_play(text):
            p = await asyncio.wait_for(_pick(text), 15)
            if not p.get("query"):
                return None
            kind = p.get("kind") if p.get("kind") in ("playlist", "track", "artist", "album") else "playlist"
            await asyncio.wait_for(spotify.play(str(p["query"])[:80], kind), 15)
            return str(p.get("say") or ("Music's on, sir." if en else "放了。"))[:120], True
    except Exception as e:  # noqa: BLE001
        log.warning("音樂指令直接處理失敗：%s", str(e)[:200] or type(e).__name__)
        if hit:
            return ("Spotify didn't respond to that, sir." if en else "Spotify 沒有反應，這次沒有成功。"), False
    return None
