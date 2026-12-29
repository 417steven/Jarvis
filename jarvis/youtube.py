"""YouTube：在主人的 Windows 桌面程式裡播（介面在 ui/vendor/deskapp.js）。
搜尋讀公開的搜尋頁，不用金鑰，也不帶主人的帳號。播放、切成 CD 這些動作用事件請那台的介面做，介面再回報現在在播什麼。"""
from __future__ import annotations

import asyncio
import json
import re
import time

import httpx

from . import showfile
from .events import bus

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"


class YtError(RuntimeError):
    pass


def _walk(o, key: str):
    if isinstance(o, dict):
        if key in o:
            yield o[key]
        for v in o.values():
            yield from _walk(v, key)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v, key)


def _text(o) -> str:
    o = o or {}
    return str(o.get("simpleText") or "".join(str(r.get("text", "")) for r in o.get("runs", [])))


def parse(html: str) -> list[dict]:
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", html, re.S)
    if not m:
        raise YtError("YouTube 的搜尋頁跟以前不一樣了")
    out = {}
    for v in _walk(json.loads(m[1]), "videoRenderer"):
        if re.fullmatch(r"[\w-]{11}", str(v.get("videoId"))):
            out.setdefault(v["videoId"], {"id": v["videoId"], "title": _text(v.get("title")), "by": _text(v.get("ownerText")),
                                          "len": _text(v.get("lengthText")) or "直播", "views": _text(v.get("shortViewCountText")), "age": _text(v.get("publishedTimeText"))})
    return list(out.values())


async def search(q: str) -> list[dict]:
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as c:
            r = await c.get("https://www.youtube.com/results", params={"search_query": q, "hl": "zh-TW", "gl": "TW"}, headers={"User-Agent": UA})
            r.raise_for_status()
    except httpx.HTTPError as e:
        raise YtError(f"連不到 YouTube（{type(e).__name__}）") from None
    return parse(r.text)


ACTIONS = ("pause", "resume", "next", "previous", "volume", "repeat_one", "repeat_off", "cd", "video", "home", "stop")
_apps: dict[str, dict] = {}  # 裝置代號 → {"t": 最後回報, "now": 在播什麼（沒有就是 None）}；介面每 45 秒回報一次


def note(dev: str, now: dict | None) -> None:
    keep = {k: str(now.get(k) or "")[:200] for k in ("id", "title", "by")} | {k: bool(now.get(k)) for k in ("playing", "cd")} if now else None
    _apps[dev] = {"t": time.time(), "now": keep}


def _live() -> dict[str, dict]:
    return {d: a for d, a in _apps.items() if time.time() - a["t"] < 100}


def now() -> dict | None:
    """桌面程式裡的 YouTube 現在載入的影片。Spotify 接手之後介面會回報成沒有。"""
    got = [a["now"] for a in _live().values() if a["now"]]
    return max(got, key=lambda n: n["playing"], default=None)


def _dev(need_now: bool = False) -> str:
    live = {d: a for d, a in _live().items() if a["now"] or not need_now}
    if not live:
        raise YtError("現在沒有在播 YouTube。" if need_now else "YouTube 要在 Windows 的 JARVIS 桌面程式裡播，現在沒有一台開著。")
    here = showfile.target()  # 主人最後在用的那台；不是桌面程式（例如手機）就挑正在播的
    return here if here in live else max(live, key=lambda d: (bool(live[d]["now"] and live[d]["now"]["playing"]), live[d]["t"]))


async def control(action: str, value: int | None = None) -> None:
    if action not in ACTIONS:
        raise YtError(f"不認得的動作：{action}")
    bus.send("youtube", target=_dev(action != "home"), action=action, value=value)


async def play(query: str) -> dict:
    """找到第一支就播。回傳影片，started＝介面回報真的開始播了。"""
    dev = _dev()
    items = await search(query[:100])
    if not items:
        raise YtError(f"YouTube 上找不到「{query[:60]}」。")
    v = items[0]
    bus.send("youtube", target=dev, action="play", items=items)
    for _ in range(20):
        await asyncio.sleep(0.4)
        n = (_apps.get(dev) or {}).get("now")
        if n and n["id"] == v["id"] and n["playing"]:
            return {**v, "started": True}
    return {**v, "started": False}
