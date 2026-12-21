"""把 JARVIS 知道的東西組成一張圖，給操作介面畫：

JARVIS ─┬─ 記憶 ── 分類 ── 每條記憶
        ├─ Servers ── 主機 ── tmux / Claude session / pipeline
        ├─ 行事曆 ── 未來 7 天的事件
        ├─ Email
        └─ 電話
記憶裡提到某台主機、某個 session、某個行程時，額外連一條線。
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta

from . import sessions
from .config import settings
from .memory import CATEGORIES, memory

log = logging.getLogger(__name__)

_cal_cache: dict = {"t": 0.0, "events": []}
CAL_TTL = 600


async def _calendar_events() -> list[dict]:
    if time.time() - _cal_cache["t"] < CAL_TTL:
        return _cal_cache["events"]
    try:
        from . import google_calendar as gcal

        now = datetime.now(gcal.TZ)
        events = await gcal.list_events(now.isoformat(), (now + timedelta(days=7)).isoformat())
    except Exception as e:  # noqa: BLE001
        log.warning("行事曆讀取失敗（介面先不顯示）：%s", e)
        events = []
    _cal_cache.update(t=time.time(), events=events)
    return events


async def build() -> dict:
    nodes: list[dict] = []
    links: list[dict] = []

    def node(id_: str, label: str, type_: str, /, **info) -> None:
        nodes.append({"id": id_, "label": label, "type": type_, "info": info})

    def link(a: str, b: str, kind: str = "tree") -> None:
        links.append({"source": a, "target": b, "kind": kind})

    node("jarvis", "JARVIS", "core")
    for hid, label in [("hub:memory", "記憶"), ("hub:servers", "Servers"), ("hub:calendar", "行事曆"),
                       ("hub:email", "Email"), ("hub:phone", "電話")]:
        node(hid, label, "hub")
        link("jarvis", hid)

    # 記憶
    items = memory.all()
    for cat in CATEGORIES:
        in_cat = [m for m in items if m["category"] == cat]
        if not in_cat:
            continue
        cid = f"cat:{cat}"
        node(cid, cat, "category", count=len(in_cat))
        link("hub:memory", cid)
        for m in in_cat:
            node(f"mem:{m['id']}", m["text"][:28], "memory", text=m["text"], updated=m.get("updated", ""), id=m["id"])
            link(cid, f"mem:{m['id']}")

    # Servers（最近一次掃描）
    named: dict[str, str] = {}  # 名稱 → node id，給記憶交叉連線用
    for h in sessions.LATEST:
        host = h["host"]
        hid = f"host:{host}"
        if "error" in h:
            node(hid, host, "host", error=h["error"])
            link("hub:servers", hid)
            continue
        node(hid, host, "host")
        link("hub:servers", hid)
        named[host] = hid
        for t in h.get("tmux", []):
            tid = f"tmux:{host}:{t['name']}"
            node(tid, t["name"], "tmux", **{"host": host, **t})
            link(hid, tid)
            named[t["name"]] = tid
        for a in h.get("claude_sessions", []):
            key = a.get("id") or a.get("pid")
            cid = f"claude:{host}:{key}"
            node(cid, a.get("name") or str(key), "claude", **{"host": host, **a})
            # 背景 session 不知道在哪台 → 掛在 Servers 底下
            link(hid if a.get("kind") == "interactive" else "hub:servers", cid)
            if a.get("name"):
                named[a["name"]] = cid
        for p in h.get("pipelines", []):
            pid = f"proc:{host}:{p['pid']}"
            node(pid, p["cmd"].split()[-1][-30:] if p["cmd"] else str(p["pid"]), "pipeline", **{"host": host, **p})
            link(hid, pid)

    # 行事曆
    for e in await _calendar_events():
        eid = f"cal:{e['id']}"
        node(eid, e["summary"][:24], "event", **{k: v for k, v in e.items() if k != "id"})
        link("hub:calendar", eid)
        named[e["summary"]] = eid

    # Email：重要／有期限的信（mailboard 清單，過期自動拿掉）
    from . import mailboard

    for it in mailboard.items():
        due = it.get("due") or ""
        label = (f"{due[5:].replace('-', '/')} " if due else "") + it["title"]
        node(f"mail:{it['id']}", label[:24], "mail", text=it["title"] + (f"（期限 {due}）" if due else ""),
             due=due or "無", source=it.get("source") or "", note=it.get("note") or "")
        link("hub:email", f"mail:{it['id']}")

    # Rebekah（Gemini）：自己的核心和對話，長期記憶跟 Jarvis 共用（連到同一個「記憶」hub）
    from . import gem

    node("rebekah", "REBEKAH", "rcore", model=gem.current())
    link("rebekah", "hub:memory", "shared")
    node("rhub:gemini", "Gemini", "rhub", model=gem.current())
    node("rhub:chat", "Rebekah 對話", "rhub")
    link("rebekah", "rhub:gemini")
    link("rebekah", "rhub:chat")
    try:
        import json as _json

        lines = (settings.data_dir / "conversation.jsonl").read_text(encoding="utf-8").splitlines()[-400:]
        said = [_json.loads(x) for x in lines if '"[Rebekah] ' in x]
    except (OSError, ValueError):
        said = []
    for i, t in enumerate(said[-8:]):
        txt = t.get("text", "").removeprefix("[Rebekah] ")
        node(f"rchat:{i}", txt[:24], "rchat", text=txt, time=t.get("t", ""))
        link("rhub:chat", f"rchat:{i}")

    # 記憶提到的東西 → 交叉連線
    for m in items:
        text = m["text"].lower()
        for name, nid in named.items():
            if len(name) >= 3 and name.lower() in text:
                link(f"mem:{m['id']}", nid, "relates")

    return {"nodes": nodes, "links": links}
