"""新聞（操作介面的 NEWS 框）：讀各家新聞網站的 RSS，不用 API key、不用錢，幾分鐘內就有新文章。

- 台灣：中央社（政治、財經）、自由時報（即時）
- 國際：中央社（國際）、自由時報（國際）、BBC 中文、BBC World（英文）
- 每 5 分鐘最多抓一次（有人在看介面才抓）；某個來源抓不到就沿用它上一次的內容。
- 只回傳標題、來源、時間、原文網址（只接受 http／https 網址）。
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import time
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

import httpx

log = logging.getLogger(__name__)

FEEDS = {
    "tw": [
        ("中央社", "https://feeds.feedburner.com/rsscna/politics"),
        ("中央社", "https://feeds.feedburner.com/rsscna/finance"),
        ("自由時報", "https://news.ltn.com.tw/rss/all.xml"),
    ],
    "world": [
        ("中央社", "https://feeds.feedburner.com/rsscna/intworld"),
        ("自由時報", "https://news.ltn.com.tw/rss/world.xml"),
        ("BBC中文", "https://feeds.bbci.co.uk/zhongwen/trad/rss.xml"),
        ("BBC", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ],
}
TTL = 300          # 秒
MAX_ITEMS = 40
PER_SOURCE = 14   # 自由時報幾分鐘就一篇：每個來源最多佔這麼多則，其他家才看得到
_cache: dict[str, dict] = {}          # cat -> {"t": 抓的時間, "items": [...]}
_per_feed: dict[str, list[dict]] = {}  # url -> 上一次成功的內容
_locks: dict[str, asyncio.Lock] = {}
_TAGS = re.compile(r"<[^>]+>")


def _text(el, name: str) -> str:
    x = el.find(name)
    return (x.text or "").strip() if x is not None and x.text else ""


def _parse(source: str, raw: bytes) -> list[dict]:
    root = ET.fromstring(raw)
    out = []
    for it in root.iter("item"):
        title = html.unescape(_TAGS.sub("", _text(it, "title"))).strip()
        link = _text(it, "link")
        if not title or not link.startswith(("http://", "https://")):
            continue
        t = 0.0
        pub = _text(it, "pubDate")
        if pub:
            try:
                t = parsedate_to_datetime(pub).timestamp()
            except (TypeError, ValueError):
                t = 0.0
        out.append({"title": title[:200], "link": link[:600], "source": source, "t": t})
    return out


async def _fetch(client: httpx.AsyncClient, source: str, url: str) -> list[dict]:
    try:
        r = await client.get(url)
        r.raise_for_status()
        items = _parse(source, r.content)
        _per_feed[url] = items
        return items
    except Exception as e:  # noqa: BLE001  一個來源壞掉不影響其他來源
        log.info("新聞來源 %s 抓不到（%s），沿用上次的內容", url, str(e)[:120])
        return _per_feed.get(url, [])


async def get(cat: str) -> dict:
    if cat not in FEEDS:
        raise ValueError("cat 只能是 tw 或 world")
    c = _cache.get(cat)
    if c and time.time() - c["t"] < TTL:
        return {"cat": cat, "items": c["items"], "updated": c["t"]}
    lock = _locks.setdefault(cat, asyncio.Lock())
    async with lock:
        c = _cache.get(cat)
        if c and time.time() - c["t"] < TTL:  # 排隊時別人已經抓好了
            return {"cat": cat, "items": c["items"], "updated": c["t"]}
        async with httpx.AsyncClient(timeout=12, follow_redirects=True,
                                     headers={"User-Agent": "Mozilla/5.0 (JARVIS news reader)"}) as client:
            lists = await asyncio.gather(*(_fetch(client, s, u) for s, u in FEEDS[cat]))
        seen, items, per = set(), [], {}
        for it in sorted((x for lst in lists for x in lst), key=lambda x: x["t"], reverse=True):
            key = re.sub(r"\W+", "", it["title"]).lower()[:60]
            if key in seen or per.get(it["source"], 0) >= PER_SOURCE:
                continue
            seen.add(key)
            per[it["source"]] = per.get(it["source"], 0) + 1
            items.append(it)
            if len(items) >= MAX_ITEMS:
                break
        _cache[cat] = {"t": time.time(), "items": items}
        return {"cat": cat, "items": items, "updated": _cache[cat]["t"]}
