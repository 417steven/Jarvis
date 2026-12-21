"""網路圖 Email 節點底下的小清單：最近重要或有期限的信（Gmail、台大信箱）。

存在 data/mail_board.json。期限過了自動拿掉；沒有期限的放 14 天後拿掉。JARVIS 看信時用 email_board 工具增刪。
"""
from __future__ import annotations

import time
import uuid
from datetime import date, datetime

from .config import settings
from .storage import read_json, write_json

FILE = settings.data_dir / "mail_board.json"
NO_DUE_DAYS = 14
MAX_ITEMS = 20


def _today() -> date:
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo(settings.timezone)).date()


def items() -> list[dict]:
    """還有效的項目（順便把過期的寫回刪掉），依期限排序。"""
    raw = read_json(FILE, []) or []
    today, now = _today(), time.time()
    keep = []
    for it in raw:
        due = it.get("due")
        if due:
            try:
                if date.fromisoformat(due) < today:
                    continue
            except ValueError:
                pass
        elif now - float(it.get("added", now)) > NO_DUE_DAYS * 86400:
            continue
        keep.append(it)
    if len(keep) != len(raw):
        write_json(FILE, keep)
    return sorted(keep, key=lambda x: (x.get("due") or "9999", x.get("added", 0)))


def add(title: str, due: str = "", source: str = "", note: str = "") -> dict:
    if due:
        date.fromisoformat(due)  # 格式不對會丟 ValueError
    cur = items()
    it = {"id": uuid.uuid4().hex[:6], "title": title.strip()[:80], "due": due or None,
          "source": source.strip()[:20], "note": note.strip()[:300], "added": time.time()}
    cur.append(it)
    write_json(FILE, cur[-MAX_ITEMS:])
    return it


def remove(key: str) -> list[dict]:
    cur = items()
    gone = [x for x in cur if x["id"] == key or (len(key) >= 2 and key in x["title"])]
    if gone:
        write_json(FILE, [x for x in cur if x not in gone])
    return gone
