"""網頁測試通話（CALL_MODE=web）：Jarvis「撥號」= 在操作介面響鈴，主人按接聽後扮演店家。

Retell 的 access_token 30 秒內要用掉，所以按「接聽」時才真的建立通話。
"""
from __future__ import annotations

import time
import uuid

from .events import bus

EXPIRE_S = 15 * 60
_pending: dict[str, dict] = {}


def ring(dynamic_vars: dict[str, str], metadata: dict) -> str:
    _expire()
    rid = uuid.uuid4().hex[:8]
    _pending[rid] = {"id": rid, "vars": dynamic_vars, "meta": metadata, "t": time.time()}
    bus.publish("incoming_call", id=rid, business_name=metadata.get("business_name", ""),
                task=metadata.get("task", ""), available_slots=dynamic_vars.get("available_slots", ""))
    return rid


def take(rid: str) -> dict | None:
    _expire()
    return _pending.pop(rid, None)


def pending() -> list[dict]:
    _expire()
    return [{"id": p["id"], "business_name": p["meta"].get("business_name", ""), "task": p["meta"].get("task", ""),
             "available_slots": p["vars"].get("available_slots", "")} for p in _pending.values()]


def _expire() -> None:
    now = time.time()
    for rid in [k for k, v in _pending.items() if now - v["t"] > EXPIRE_S]:
        _pending.pop(rid, None)
        bus.publish("call", phase="expired", id=rid)
