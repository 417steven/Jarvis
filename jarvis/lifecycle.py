"""啟動／關機管理：同時只允許一個 JARVIS 在跑，並記錄心跳。

- data/instance.json：誰在跑（主機、PID）、最後心跳時間。放在 NAS 上，所以每台機器都看得到。
- 心跳超過 STALE_AFTER 秒沒更新 → 視為那台已經關機，其他機器可以接手。
- 跑到一半發現鎖被別台搶走（例如網路斷了一陣子被判定死亡）→ 自己退出，避免兩個 bot 同時回話。
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import time
from datetime import datetime

from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)

LOCK_FILE = settings.data_dir / "instance.json"
HEARTBEAT_EVERY = 30
STALE_AFTER = 120

ME = {"host": socket.gethostname(), "pid": os.getpid()}
stopping = False  # 收到關閉的訊號之後是 True：這之後子程序跟著被關掉是預期中的事，不用記成錯誤


class AlreadyRunning(RuntimeError):
    pass


def _fmt(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().strftime("%m/%d %H:%M")


def _is_me(info: dict) -> bool:
    return info.get("host") == ME["host"] and info.get("pid") == ME["pid"]


def _dead_here(info: dict) -> bool:
    """上一個 instance 在這台機器上，而且那個 PID 已經不在了（當機或被砍）→ 不用等心跳過期。"""
    if info.get("host") != ME["host"]:
        return False
    try:
        os.kill(int(info.get("pid", 0)), 0)
    except ProcessLookupError:
        return True
    except (PermissionError, ValueError, OSError):
        return False
    return False


def acquire() -> dict:
    """取得執行權；回傳上一個 instance 的資訊（給啟動通知用）。"""
    prev = read_json(LOCK_FILE, {})
    age = time.time() - prev.get("heartbeat", 0)
    if prev and not prev.get("stopped") and age < STALE_AFTER and not _is_me(prev) and not _dead_here(prev):
        raise AlreadyRunning(
            f"JARVIS 已經在 {prev.get('host')}（PID {prev.get('pid')}）執行中，{age:.0f} 秒前還有心跳"
        )
    now = time.time()
    write_json(LOCK_FILE, {**ME, "started": now, "heartbeat": now})
    time.sleep(2)  # 兩台同時啟動時，後寫的贏；先寫的這裡會發現被蓋掉
    if not _is_me(read_json(LOCK_FILE, {})):
        raise AlreadyRunning("另一台同時啟動並搶到執行權")
    return prev


def startup_message(prev: dict) -> str:
    msg = f"🟢 JARVIS 已在 {ME['host']} 啟動，記憶已載入。"
    if not prev:
        return msg
    last = prev.get("heartbeat", 0)
    where = prev.get("host", "?")
    if prev.get("stopped"):
        return msg + f"\n上次在 {where} 於 {_fmt(last)} 正常關閉。"
    down_min = (time.time() - last) / 60
    return msg + f"\n⚠️ 上次在 {where} 沒有正常關閉（最後心跳 {_fmt(last)}，約停了 {down_min:.0f} 分鐘）。"


async def heartbeat(on_lost) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_EVERY)
        cur = read_json(LOCK_FILE, {})
        if cur and not _is_me(cur):
            log.error("執行權被 %s 拿走，這個 instance 退出", cur.get("host"))
            await on_lost()
            return
        try:
            write_json(LOCK_FILE, {**cur, **ME, "heartbeat": time.time()})
        except OSError:
            log.exception("寫心跳失敗（NAS 斷線？）")


def release() -> None:
    cur = read_json(LOCK_FILE, {})
    if _is_me(cur):
        write_json(LOCK_FILE, {**cur, "heartbeat": time.time(), "stopped": True})
