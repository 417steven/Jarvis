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
