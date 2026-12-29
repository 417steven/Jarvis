"""先把回覆的第一句合成好：大腦還在寫後面的時候就開始，介面來要的時候已經在快取裡。

切句規則要跟介面（index.html／mobile.html 的 speakable → sentences → paced）一樣，切出來的字一模一樣才用得到；
不一樣也沒關係，只是沒有省到時間。
"""
from __future__ import annotations

import asyncio
import logging
import re

log = logging.getLogger(__name__)
_CJK = re.compile(r"[\u3400-\u9fff]")
_SPLIT = re.compile(r"(?<=[。！？!?；;\n])|(?<=\.)(?=\s)")
_ABBR = re.compile(r"\b(?:Dr|Mr|Ms|Mrs|St|vs|No|e\.g|i\.e)\.$")
_bg: set[asyncio.Task] = set()


def _speakable(t: str) -> str:
    for rx, to, fl in ((r"```[\s\S]*?```", "（程式碼略）", 0), (r"`([^`]*)`", r"\1", 0), (r"!?\[([^\]]*)\]\([^)]*\)", r"\1", 0),
                       (r"https?://\S+", "（連結）", 0), (r"^\s*\|?[-:| ]+\|[-:| ]*$", "", re.M),
                       (r"^[ \t]*\|[ \t]*|[ \t]*\|[ \t]*$", "", re.M), (r"\|", "，", 0), (r"^#+\s*", "", re.M),
                       (r"^\s*\d{1,2}[.)]\s+", "", re.M), (r"^\s*[-*>]\s+", "", re.M), (r"[*_~]", "", 0), (r"\n{2,}", "。\n", 0)):
        t = re.sub(rx, to, t, flags=fl)
    return t


def _en(t: str) -> bool:
    return not _CJK.search(t) and len(re.findall(r"[A-Za-z]", t)) >= 3


_CLAUSE = re.compile(r"(?<=[，、：；])\s*|(?<=[,:;])\s+")
_JOIN = re.compile(r"^.{18,}(?=\s(?:and|or|but|that|which|because|with|from|for|to|in|on|at|so|while|when|if|is|are|was|were|has|have)\s)")
AHEAD = 3  # 預先合成前幾段


def _cut160(s: str) -> list[str]:
    """太長的句子切成 160 字以內：切在空白上，不把英文單字切成兩半（以前照字數硬切，半個字會被逐字母念）。介面的 cut160 是同一套。"""
    out = []
    while len(s) > 160:
        i = s.rfind(" ", 0, 161)
        n = i if i > 96 else 160
        out.append(s[:n])
        s = s[n:].lstrip()
    return out + [s] if s else out


def chunks(text: str, done: bool = True) -> list[str]:
    """整則回覆切成要念的段落。done=False：文字還在寫，最後一段可能還會變。"""
    raw, buf = [], ""
    for p in _SPLIT.split(_speakable(text)):
        buf += p
        if not _ABBR.search(buf):
            raw.append(buf)
            buf = ""
    if not done and not buf and raw and len(raw[-1].strip()) < 4:  # 最後一小截還在寫：現在算進去會暫時併到前一句
        raw.pop()
    sents: list[str] = []
    for p in (x.strip() for x in [*raw, buf]):
        if not p:
            continue
        if sents and _en(sents[-1]) == _en(p) and (len(sents[-1]) < (6 if len(sents) == 1 else 14) or len(p) < 4) and len(sents[-1]) + len(p) < 120:
            sents[-1] += (" " if _en(p) else "") + p
        else:
            sents.append(p)
    sents = [c for s in sents for c in _cut160(s)]

    out: list[str] = []
    prev = 0

    def lim() -> int:
        return max(16 if not out and _CJK.search(sents[0]) else 28, int(prev * 2.5 + 0.5))

    def push(x: str) -> None:
        nonlocal prev
        if len(out) == 1 and prev < 30 and len(x) > 60 and not _CJK.search(x) and (m := _JOIN.match(x[:50])):
            out.append(m[0])
            x = x[len(m[0]):].strip()
        out.append(x)
        prev = len(x)

    for p in sents:
        if len(p) <= lim():
            push(p)
            continue
        buf = ""
        for c in filter(None, _CLAUSE.split(p)):
            sep = " " if buf and not _CJK.search(c) else ""
            if buf and len(buf + sep + c) > lim():
                push(buf)
                buf = c
            else:
                buf += sep + c
        if buf:
            push(buf)
    return out


class Warmer:
    """一則回覆一個：段落確定了就照順序合成，最多前 AHEAD 段。"""

    def __init__(self, who: str = "jarvis") -> None:
        self.who, self.todo, self.n, self.task = who, [], 0, None

    def feed(self, text: str, done: bool = False) -> None:
        from . import en_text, localvoice, sipcall, speech

        if self.n >= AHEAD or sipcall.in_call() or not localvoice.available():
            return
        parts = chunks(text, done)
        if not done:  # 最後一段還在長；倒數第二段要等後面夠長才確定
            parts = parts[:-1] if parts and len(parts[-1]) >= 4 else parts[:-2]
        new = parts[self.n:AHEAD]
        if not new or (speech.speech_lang() == "en" and _CJK.search(text) and not en_text.is_english_matrix(text)):
            return  # 英文模式的中文回覆，介面會先翻成英文才念：現在合成用不到
        self.n += len(new)
        self.todo += new
        if self.task is None or self.task.done():
            self.task = asyncio.get_running_loop().create_task(self._go())
            _bg.add(self.task)
            self.task.add_done_callback(_bg.discard)

    async def _go(self) -> None:
        from . import localvoice

        while self.todo:
            try:
                await localvoice.tts(localvoice.clip(localvoice.speakable(self.todo.pop(0)), 400), self.who)
            except Exception as e:  # noqa: BLE001  只是提早做，失敗就照平常的流程
                log.info("預先合成失敗：%s", e)
