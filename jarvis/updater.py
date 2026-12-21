"""/update：看 GitHub 上有沒有新版；/update now：更新並重啟。真正做事的是 scripts/update.sh（在終端機也能直接跑）。"""
from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path

from .events import bus

ROOT = Path(__file__).resolve().parent.parent
SH = ROOT / "scripts" / "update.sh"
NEWEST = 3  # update.sh 的結束代碼：已經是最新版
_bg: set[asyncio.Task] = set()
_lock = asyncio.Lock()


def parse(text: str) -> bool | None:
    """「/update」→ False（只看）；「/update now」→ True（動手）；不是這個指令回 None。"""
    m = re.fullmatch(r"[/／]update(?:\s+(now|go|yes|更新|現在))?", text.strip(), re.I)
    return bool(m[1]) if m else None


async def _sh(arg: str, timeout: int) -> tuple[int, str]:
    # 不能跳出來問帳號密碼：沒有終端機，會一直卡住
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes"}
    p = await asyncio.create_subprocess_exec("bash", str(SH), arg, cwd=ROOT, env=env, stdin=asyncio.subprocess.DEVNULL,
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(p.communicate(), timeout)
    except asyncio.TimeoutError:
        p.kill()
        return 1, "等太久了，先停下來。可以在終端機自己跑 scripts/update.sh"
    return p.returncode or 0, out.decode(errors="replace").strip()[-1800:]


async def run(go: bool, say) -> None:
    """say(文字)：把進度告訴主人（介面通知或 Telegram）。"""
    if _lock.locked():
        await say("已經在更新了，等一下。")
        return
    async with _lock:
        if not go:
            code, out = await _sh("--check", 60)
            await say(out + ("\n\n要更新就輸入 /update now，更新完會自動重啟。" if code == 0 else ""))
            return
        await say("開始更新，要裝新套件時會久一點…")
        code, out = await _sh("--no-restart", 900)
        if code:
            await say(out if code == NEWEST else f"更新沒有完成：\n{out}")
            return
        await say(out + "\n\n現在重新啟動，介面等一下重新整理就好。")
        await asyncio.sleep(2)  # 讓上面那句先送出去
        code, out = await _sh("--restart", 30)
        if code:
            await say(out)


def start(go: bool) -> None:
    async def say(t: str) -> None:
        bus.publish("notice", text=t)

    async def safe() -> None:
        try:
            await run(go, say)
        except Exception as e:  # noqa: BLE001
            bus.publish("error", text=f"更新出錯：{str(e)[:300]}")

    t = asyncio.get_running_loop().create_task(safe())
    _bg.add(t)
    t.add_done_callback(_bg.discard)
