"""上一個任務的時間分佈（主人 2026-12-23）：主人說一句話到 Jarvis 回答完，中間每一段各花多久。

一個任務 = 主人的一則訊息（打字或語音）。照時間順序切成一段一段，每一段是下面其中一種：
stt 語音辨識、skill 挑 skill（或讀某個 skill 的步驟）、prep 準備（組上下文、選模型、收尾）、think 思考（模型在想、在決定用哪個工具）、
tool 用工具（每個工具分開算）、wait 等主人按核准、answer 回答（模型在寫回覆）。
語音合成另外記（speech）：它跟寫回覆同時進行，回覆出來後還在做，所以不算在總時間裡。
只留在記憶體：正在跑的和上一個做完的。做完時送一個 timing 事件給開著的頁面（mercury 的 Last task 框）；不進事件歷史，頁面重開時從 /api/state 拿。
"""
from __future__ import annotations

import time

from .events import bus

_stt = {"s": 0.0, "t": 0.0}   # 最近一次語音辨識：花了幾秒、什麼時候做完
_cur: dict[str, "Turn"] = {}  # 正在跑的任務（每個對話一個）
last: dict | None = None      # 上一個做完的任務（/api/state 和 timing 事件送的就是這個）


class Turn:
    def __init__(self, text: str, role: str) -> None:
        self.text, self.role, self.who, self.model = text, role, "jarvis", ""
        self.segs: list[list] = []  # [種類, 名稱, 秒, 算不算一次]，照時間順序
        self.skills: list[str] = []
        self.calls: dict[str, int] = {}  # 每個工具叫了幾次
        self.speech, self.held = 0.0, None
        if role == "voice" and _stt["s"] and time.time() - _stt["t"] < 15:  # 這句話是剛剛辨識出來的
            self.segs.append(["stt", "", _stt["s"], 1])
            _stt["s"] = 0.0
        self.kind, self.name, self.new, self.t = "prep", "", 1, time.monotonic()

    def mark(self, kind: str, name: str = "", new: int = 1) -> None:
        """現在開始換下一段。new=0：接著剛才被打斷的那一段（等完核准回來），次數不多算一次。"""
        if (kind, name) == (self.kind, self.name):
            return
        now = time.monotonic()
        self.segs.append([self.kind, self.name, now - self.t, self.new])
        self.kind, self.name, self.new, self.t = kind, name, new, now


def stt(sec: float) -> None:
    _stt.update(s=sec, t=time.time())


def begin(key: str, text: str, role: str) -> None:
    _cur.pop(key, None)
    if role in ("user", "voice"):  # 只記主人交代的事；系統事件（session 回報、通話結果）不算
        _cur[key] = Turn(text, role)


def cur(key: str) -> Turn | None:
    return _cur.get(key)


def mark(key: str, kind: str, name: str = "") -> None:
    if t := _cur.get(key):
        t.mark(kind, name)


def note(key: str, **kw) -> None:
    """補上這個任務用了哪些 skill、哪個模型、誰回答。"""
    if t := _cur.get(key):
        t.__dict__.update(kw)


def hold(on: bool) -> None:
    """跳核准卡片等主人按：等的那段另外算，不算在工具頭上。"""
    for t in _cur.values():
        if on and t.held is None:
            t.held = (t.kind, t.name)
            t.mark("wait")
        elif not on and t.held is not None:
            t.mark(*t.held, new=0)
            t.held = None


def speech(sec: float) -> None:
    """合成了一句語音：算在正在跑的任務上；沒有正在跑的，就算在剛做完的那個（一分鐘內）。"""
    if _cur:
        for t in _cur.values():
            t.speech += sec
    elif last and time.time() - last["at"] < 60:
        last["speech"] = round(last["speech"] + sec, 3)
        bus.send("timing", **last)


def drop(key: str) -> None:
    _cur.pop(key, None)


def end(key: str) -> None:
    if t := _cur.pop(key, None):
        _finish(t)


def quick(text: str, role: str, name: str, sec: float) -> None:
    """不經過大腦就做完的事（切歌、暫停）。"""
    if role in ("user", "voice"):
        t = Turn(text, role)
        t.segs.append(["tool", name, sec, 1])
        _finish(t)


def _finish(t: Turn) -> None:
    global last
    t.mark("end")
    names, rows = "、".join(t.skills), {}
    for kind, name, sec, new in t.segs:
        if kind == "skill" and not name:  # 挑 skill 那一段：有挑到就寫名字，沒有就併進準備
            kind, name = ("skill", names) if names else ("prep", "")
        r = rows.setdefault((kind, name), {"k": kind, "name": name, "s": 0.0, "n": 0})
        r["s"] += sec
        r["n"] += new
    for (kind, name), r in rows.items():
        if kind == "tool" and name in t.calls:
            r["n"] = t.calls[name]
    out = [{**r, "s": round(r["s"], 4)} for r in rows.values() if r["s"] >= 0.0005 or r["k"] == "skill"]
    last = {"at": time.time(), "text": t.text[:120], "role": t.role, "who": t.who, "model": t.model,
            "total": round(sum(r["s"] for r in out), 3), "rows": out, "speech": round(t.speech, 3)}
    bus.send("timing", **last)
