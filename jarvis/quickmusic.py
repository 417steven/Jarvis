"""音樂的指令不排隊：「下一首」「暫停音樂」這類直接送給 Spotify（正在播 YouTube 就送給它），不經過大腦（不用等、不花 token）。
「用 YouTube 放…」、/yt play …、/spotify play … 也在這裡。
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


_YT = r"(?:you ?tube|yt)"
_YT_ON = rf"(?:在|用|到|去|打開|開)?\s*{_YT}\s*(?:上面|上|裡面|裡|的)?"
_YT_PLAY = [re.compile(p, re.I) for p in (
    r"/(?:yt|youtube)\s+play\s+(?P<q>.+)",
    rf"{_YT_ON}\s*(?:幫我|搜尋)?\s*(?:播放|播|放|聽|看|play)\s*(?P<q>.+)",
    rf"(?:播放|播|放|聽|看)\s*(?P<q>.+?)\s*{_YT_ON}(?:影片)?",
    rf"(?:play|put on|watch|listen to)\s+(?P<q>.+?)\s+(?:on|in|with|from|using|via)\s+(?:the )?{_YT}")]
_YT_DO = [(a, re.compile(p, re.I)) for a, p in (
    ("home", rf"/(?:yt|youtube)(?:\s+home)?|(?:打開|開|開啟|回到|回|返回|切回|去)(?:我的?)?\s*{_YT}\s*(?:的)?(?:首頁|主頁|home ?page|home)?|(?:我的?)?\s*{_YT}\s*(?:的)?(?:首頁|主頁|home ?page|home)"
             rf"|(?:open|go to|back to|go back to|show)(?: me)? (?:the |my )?{_YT}(?: home(?: ?page)?)?"),
    ("cd", r"/(?:yt|youtube)\s+cd|(?:切成|切換成|切到|變成|換成|改成|轉成)\s*cd(?:模式)?|cd\s*模式|(?:switch|change|turn)(?: it| this| the video)?(?: back)? (?:to|into) (?:a |the )?cd(?: mode)?|cd mode"),
    ("video", r"/(?:yt|youtube)\s+video|(?:切回|換回|變回|回到|切成|換成|變成)\s*(?:影片|視頻|mv)|(?:switch |go |change )?back to (?:the )?video|(?:switch|change) to (?:the )?video|show (?:me )?the video"))]
_SP_PLAY = re.compile(r"/spo?tify\s+play(?:\s+(?P<q>.+))?", re.I)
_VAGUE = re.compile(r"一下|(?:一?[首支個部點些]|a |some |the )?(?:歌|音樂|影片|東西|song|music|videos?|something)|.*(?:這|那|剛剛|剛才|隨便|推薦|\bthis\b|\bthat\b|\bit\b|\bmy\b).*", re.I)  # 要會挑、會看前後文的交給大腦
_SAY_YT = {"home": ("Your YouTube home page, sir.", "打開 YouTube 首頁了。"), "cd": ("It's a CD now, sir.", "變成 CD 了。"), "video": ("Back to the video, sir.", "切回影片了。")}


def parse_yt(text: str) -> tuple[str, str] | None:
    """(動作, 要找的字)；不是在講 YouTube 回 None。"""
    raw = text.strip().replace("／", "/", 1) if text.strip().startswith("／") else text.strip()
    t = raw if raw.startswith("/") else _core(raw)
    if not t or len(t) > 90 or _NOTPLAY.search(t) and not t.startswith("/"):
        return None
    for a, p in _YT_DO:
        if p.fullmatch(t):
            return a, ""
    for p in _YT_PLAY:
        if m := p.fullmatch(t):
            q = m["q"].strip(" 的「」\"'")
            return ("play", q) if q and (t.startswith("/") or not _VAGUE.fullmatch(q)) else None
    return None


async def _youtube(text: str, en: bool) -> tuple[str, bool] | None:
    from . import youtube

    hit = parse_yt(text)
    try:
        if not hit:
            c = parse(text)
            if not c or not youtube.now():
                return None
            await youtube.control(c[0])
            return SAY[c[0]][0 if en else 1], True
        if hit[0] != "play":
            if hit[0] != "home" and not youtube.now() and not text.strip().startswith(("/", "／")):
                return None  # 沒在播 YouTube 時說「切回影片」，可能在講別的
            await youtube.control(hit[0])
            return _SAY_YT[hit[0]][0 if en else 1], True
        v = await youtube.play(hit[1])
        name = re.sub(r"official (?:music |lyrics? |audio )?(?:video|mv|audio)|官方\S*?(?:mv|版)|[【】\[\]（）()]", " ", v["title"], flags=re.I)
        name = re.sub(r"\s+", " ", name).strip(" -–|")[:60] or v["title"][:60]
        if v["started"]:
            return (f"Playing {name} on YouTube, sir." if en else f"用 YouTube 放「{name}」。"), True
        return (f"I found {name}, sir, but it hasn't started. You may need to click the video once." if en else f"找到「{name}」，但還沒開始播，可能要點一下影片。"), False
    except youtube.YtError as e:
        return str(e), False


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

    en = speech_lang() == "en"
    if r := await _youtube(text, en):
        return r
    if not spotify.authorized():
        return None
    try:
        if sp := _SP_PLAY.fullmatch(text.strip().replace("／", "/", 1)):
            hit = True
            r = await asyncio.wait_for(spotify.play(sp["q"] and sp["q"][:80]), 15)
            p = r["playing"] if isinstance(r["playing"], dict) else {}
            name = p.get("name") or ""
            return (f"Playing {name} on Spotify, sir." if en else f"用 Spotify 放「{name}」。") if name else SAY["resume"][0 if en else 1], True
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
