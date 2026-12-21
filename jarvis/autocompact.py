"""自動整理對話（主人要求，2026-12-16：每次把 JARVIS 關掉都要 compact）。

JARVIS 被關掉（tmux kill、關機、當掉）的那一刻，程式不一定有機會、也來不及跑一次要 10–60 秒的 Claude 呼叫，
所以改成三個時機，效果等同「關掉就整理」：
1. 啟動時：上次關掉前還有沒整理的對話 → 啟動 1 分鐘後整理（晚一點做，但下一段對話一樣從摘要開始）。
2. 關掉操作介面時：介面關閉前送一個通知（/api/ui/bye），2 分鐘內沒有新的對話就整理。
3. 閒置：最後一則對話超過 IDLE_MIN 分鐘、還有沒整理的對話 → 整理。
整理方式跟 /compact 一樣（brain.compact：收進摘要、換新 session）。至少要有 MIN_ROWS 則新對話才整理，免得白跑。
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime

from .events import bus

log = logging.getLogger(__name__)

IDLE_MIN = 30
MIN_ROWS = 2
BYE_DELAY = 120
STARTUP_DELAY = 60
ACTIVE_MIN = 10
_running = False
_bg: set[asyncio.Task] = set()


def _pending() -> list[dict]:
    from . import compact
    from .agent import OWNER_KEY

    return compact.pending_rows(OWNER_KEY)


def _last_ts(rows: list[dict]) -> float:
    try:
        return datetime.fromisoformat(str(rows[-1].get("t"))).timestamp() if rows else 0.0
    except ValueError:
        return 0.0


async def run_once(reason: str) -> None:
    global _running
    if _running:
        return
    rows = _pending()
    if len(rows) < MIN_ROWS:
        return
    _running = True
    try:
        from .agent import OWNER_KEY, brain

        r = await brain.compact(OWNER_KEY, note=f"（自動整理對話：{reason}，收進摘要")
        log.info("自動整理對話（%s）：收進摘要 %s 則", reason, r["folded"])
        if r["folded"]:
            bus.publish("notice", text=f"已自動整理對話（{reason}）：收進摘要 {r['folded']} 則")
    except Exception:  # noqa: BLE001  整理失敗不影響其他功能，下次時機再試
        log.exception("自動整理對話失敗（%s）", reason)
    finally:
        _running = False


async def watch() -> None:
    await asyncio.sleep(STARTUP_DELAY)
    # 只是重啟一下、主人還在用（最後一句不到 ACTIVE_MIN 分鐘前）：先不整理，免得事情做到一半忘了細節
    # （2026-12-21 連續重啟後忘了 server5 要跑哪個指令）。之後閒置 IDLE_MIN 分鐘一樣會整理。
    if time.time() - _last_ts(_pending()) > ACTIVE_MIN * 60:
        await run_once("上次關掉 JARVIS 前的對話")
    else:
        log.info("主人還在對話中，這次重啟先不整理對話")
    while True:
        await asyncio.sleep(60)
        rows = _pending()
        if len(rows) >= MIN_ROWS and time.time() - _last_ts(rows) > IDLE_MIN * 60:
            await run_once(f"閒置超過 {IDLE_MIN} 分鐘")


def ui_closed() -> None:
    """操作介面關掉了：2 分鐘內沒有新的對話就整理。"""
    async def later(mark: float) -> None:
        await asyncio.sleep(BYE_DELAY)
        if _last_ts(_pending()) <= mark:
            await run_once("關掉操作介面")

    t = asyncio.get_running_loop().create_task(later(_last_ts(_pending())))
    _bg.add(t)
    t.add_done_callback(_bg.discard)
