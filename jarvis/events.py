"""即時事件匯流排：大腦、工具、核准、監看的動態都從這裡推到操作介面（SSE）。

只存在記憶體裡（最近 300 筆）；重開後介面從 /api/graph 重新載入全貌。
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from typing import Any

HISTORY = 300


class EventBus:
    def __init__(self) -> None:
        self._subs: set[asyncio.Queue] = set()
        self.history: deque[dict] = deque(maxlen=HISTORY)
        # 給 HUD 用的目前狀態
        self.state: dict[str, Any] = {"status": "idle", "detail": "", "since": time.time()}

    def publish(self, type_: str, **data: Any) -> None:
        ev = {"type": type_, "t": time.time(), **data}
        self.history.append(ev)
        self._out(ev)

    def send(self, type_: str, **data: Any) -> None:
        """只送給現在開著的頁面，不進歷史：給「只看最新一筆」的資料用（頁面重開時自己從 /api/state 拿），免得把歷史擠掉。"""
        self._out({"type": type_, "t": time.time(), **data})

    def _out(self, ev: dict) -> None:
        for q in list(self._subs):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                pass  # 太慢的瀏覽器就讓它掉幾筆

    def set_status(self, status: str, detail: str = "") -> None:
        self.state = {"status": status, "detail": detail, "since": time.time()}
        self.publish("status", **self.state)

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)


bus = EventBus()
