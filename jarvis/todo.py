"""主人的待辦清單：存在 data/todos.json，操作介面右下角顯示，可以打勾；大腦用工具管理。"""
from __future__ import annotations

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from .config import settings
from .events import bus
from .storage import read_json, write_json

FILE = settings.data_dir / "todos.json"
MAX_ITEMS = 200
MAX_TEXT = 300


def _now() -> str:
    return datetime.now(ZoneInfo(settings.timezone)).isoformat(timespec="seconds")


def _load() -> list[dict]:
    data = read_json(FILE, [])
    return data if isinstance(data, list) else []


def _save(items: list[dict]) -> None:
    write_json(FILE, items)
    bus.publish("todos_changed", open=sum(1 for i in items if not i.get("done")))


def _due(value) -> str:
    """到期日：YYYY-MM-DD 或帶時間的 ISO 8601；空字串＝沒有。格式不對丟 ValueError。"""
    v = str(value or "").strip()
    if not v:
        return ""
    datetime.fromisoformat(v)
    return v


def items() -> list[dict]:
    """沒做完的在前，做完的在後（剛做完的先）。

    沒做完的：主人在介面上拖過順序的照那個順序（order）；還沒排過的新項目放最上面，
    彼此之間有期限的先、期限近的先。
    """
    data = _load()
    todo = sorted((i for i in data if not i.get("done")),
                  key=lambda i: (i["order"] if isinstance(i.get("order"), int) else -1, not i.get("due"), i.get("due") or "", i.get("created", "")))
    done = sorted((i for i in data if i.get("done")), key=lambda i: i.get("done_at", ""), reverse=True)
    return todo + done


def reorder(ids: list[str]) -> None:
    """照 ids 的順序排沒做完的項目；沒列到的維持原本的相對順序，接在後面。"""
    data = _load()
    current = [i for i in items() if not i.get("done")]
    by_id = {i["id"]: i for i in current}
    seen: list[str] = []
    for x in ids:
        x = str(x)
        if x in by_id and x not in seen:
            seen.append(x)
    final = seen + [i["id"] for i in current if i["id"] not in seen]
    pos = {x: n for n, x in enumerate(final)}
    for i in data:
        if i["id"] in pos:
            i["order"] = pos[i["id"]]
    _save(data)


def add(text: str, due: str = "") -> dict:
    text = " ".join(str(text or "").split())[:MAX_TEXT]
    if not text:
        raise ValueError("待辦事項是空的")
    data = _load()
    if len(data) >= MAX_ITEMS:
        raise ValueError(f"待辦清單已經有 {MAX_ITEMS} 項，請先清掉做完的")
    item = {"id": uuid.uuid4().hex[:6], "text": text, "done": False, "due": _due(due), "created": _now(), "done_at": ""}
    data.append(item)
    _save(data)
    return item


def _find(data: list[dict], ident: str) -> dict:
    ident = str(ident or "").strip()
    hit = [i for i in data if i["id"] == ident]
    if not hit:  # 大腦或主人用文字指：只對到一項才算
        key = ident.lower()
        hit = [i for i in data if key and key in i["text"].lower()]
        open_hit = [i for i in hit if not i.get("done")]
        hit = open_hit if len(open_hit) == 1 else hit
    if len(hit) != 1:
        raise ValueError(f"找不到「{ident}」這一項" if not hit else f"「{ident}」對到 {len(hit)} 項，請用 id 指定")
    return hit[0]


def update(ident: str, text: str | None = None, done: bool | None = None, due: str | None = None) -> dict:
    data = _load()
    item = _find(data, ident)
    if text is not None:
        t = " ".join(str(text).split())[:MAX_TEXT]
        if not t:
            raise ValueError("待辦事項是空的")
        item["text"] = t
    if due is not None:
        item["due"] = _due(due)
    if done is not None:
        item["done"] = bool(done)
        item["done_at"] = _now() if done else ""
    _save(data)
    return item


def remove(ident: str) -> dict:
    data = _load()
    item = _find(data, ident)
    data.remove(item)
    _save(data)
    return item


def clear_done() -> int:
    data = _load()
    keep = [i for i in data if not i.get("done")]
    if len(keep) != len(data):
        _save(keep)
    return len(data) - len(keep)
