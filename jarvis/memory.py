"""JARVIS 的長期記憶 + 對話紀錄，全部存在 data/（放在 NAS 上，換機器也帶得走）。

- memory.json：長期記憶（主人的偏好、人、地點、習慣、進行中的事）。每次對話都放進 system prompt。
- conversation.jsonl：每一輪對話的逐字紀錄。Claude 的 session 檔不見（換機器、重灌）
  或 session 太長被輪替時，用最後幾輪接續上下文。
"""
from __future__ import annotations

import uuid
from datetime import datetime

from .config import settings
from .storage import append_jsonl, read_json, tail_jsonl, write_json

MEMORY_FILE = settings.data_dir / "memory.json"
CONVO_FILE = settings.data_dir / "conversation.jsonl"
MAX_MEMORIES = 300
CATEGORIES = ("偏好", "人", "地點", "習慣", "進行中", "其他")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class MemoryStore:
    def __init__(self) -> None:
        self._items: list[dict] = read_json(MEMORY_FILE, [])

    def _save(self) -> None:
        from .events import bus

        write_json(MEMORY_FILE, self._items)
        bus.publish("memory_changed", count=len(self._items))

    def all(self) -> list[dict]:
        return list(self._items)

    def add(self, text: str, category: str = "其他") -> dict:
        if len(self._items) >= MAX_MEMORIES:
            raise ValueError(f"記憶已滿（{MAX_MEMORIES} 條），請先合併或刪掉過時的")
        item = {
            "id": uuid.uuid4().hex[:6],
            "category": category if category in CATEGORIES else "其他",
            "text": text.strip(),
            "created": _now(),
            "updated": _now(),
        }
        self._items.append(item)
        self._save()
        return item

    def update(self, mem_id: str, text: str) -> dict:
        for it in self._items:
            if it["id"] == mem_id:
                it["text"], it["updated"] = text.strip(), _now()
                self._save()
                return it
        raise KeyError(f"找不到記憶 {mem_id}")

    def delete(self, mem_id: str) -> dict:
        for i, it in enumerate(self._items):
            if it["id"] == mem_id:
                self._items.pop(i)
                self._save()
                return it
        raise KeyError(f"找不到記憶 {mem_id}")

    def render(self) -> str:
        if not self._items:
            return "（目前沒有長期記憶）"
        lines = []
        for cat in CATEGORIES:
            items = [it for it in self._items if it["category"] == cat]
            if items:
                lines.append(f"[{cat}]")
                lines += [f"- ({it['id']}) {it['text']}" for it in items]
        return "\n".join(lines)


def log_turn(key: str, role: str, text: str) -> None:
    append_jsonl(CONVO_FILE, {"t": _now(), "key": key, "role": role, "text": text})


def recent_history(key: str, n_turns: int = 20, max_chars: int = 8000) -> str:
    from . import compact  # 已經整理進摘要的不再帶原文

    u = compact.until(key)
    rows = [r for r in tail_jsonl(CONVO_FILE, n_turns * 4) if r.get("key") == key and str(r.get("t", "")) > u][-n_turns * 2 :]
    label = {"user": "主人", "voice": "主人（語音）", "assistant": "JARVIS", "event": "事件"}
    out: list[str] = []
    total = 0
    for r in reversed(rows):
        text = r.get("text", "")
        if len(text) > 800:
            text = text[:800] + "…"
        line = f"[{r.get('t', '')[:16]}] {label.get(r.get('role'), r.get('role'))}：{text}"
        total += len(line)
        if total > max_chars:
            break
        out.append(line)
    return "\n".join(reversed(out))


memory = MemoryStore()
