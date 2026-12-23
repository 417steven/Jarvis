"""待命的信差（mercury 模式）：把話送進某台主機上正在跑的 Claude session。

一般的信差（live._courier）每次都開一個 claude、找人、再請小模型把整段話重打一遍，約 6 秒。
這裡的信差開著不關，模型只負責按「寄出」，收件人和內容由程式用 hook 填進去：快，也不會抄錯。
沒送成就回 FAILED，由 live.talk 改用一般的信差。
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, HookMatcher, ResultMessage, ToolResultBlock, UserMessage

from .config import ROOT, settings

log = logging.getLogger(__name__)
CLI = ROOT / "scripts" / "courier-cli"
IDLE_SEC = 600  # 這麼久沒用就關掉
MAX_SENDS = 20  # 送過這麼多則就換一個新的：對話越長越慢
SEND_SEC = 20
START_SEC = 25

_c: dict[str, "_Courier"] = {}


class _Courier:
    """SDK 的連線只能在同一個 task 裡開關，所以自己跑一個 task，用佇列收發。"""

    def __init__(self, host: str) -> None:
        self.host, self.sent = host, 0
        self._now: tuple[str, str] | None = None  # 正在送的 (收件人, 內容)；沒有就不准寄
        self._q: asyncio.Queue = asyncio.Queue()
        self.task = asyncio.create_task(self._serve())
        self.task.add_done_callback(self._ended)

    def _ended(self, t: asyncio.Task) -> None:
        if _c.get(self.host) is self:
            _c.pop(self.host)
        if not t.cancelled() and t.exception():
            log.info("%s 的信差停了：%s", self.host, str(t.exception())[:200])
        while not self._q.empty():
            f = self._q.get_nowait()[2]
            if not f.done():
                f.set_result("FAILED: courier stopped")

    async def _fill(self, data, _id, _ctx) -> dict:
        out = {"permissionDecision": "deny", "permissionDecisionReason": "nothing to send"}
        if self._now and data.get("tool_name") == "SendMessage":
            to, body = self._now
            self._now = None  # 一則只准寄一次
            out = {"permissionDecision": "allow", "updatedInput": {**(data.get("tool_input") or {}), "to": to, "message": body}}
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", **out}}

    async def _serve(self) -> None:
        from . import win_host
        from .sessions import SSH_OPTS

        kind = "local" if self.host == "local" else "win" if win_host.is_windows(self.host) else "ssh"
        opts = ClaudeAgentOptions(
            cli_path=str(CLI), env={"JV_KIND": kind, "JV_HOST": self.host, "JV_SSH": " ".join(SSH_OPTS)},
            model="haiku", tools=["SendMessage"], allowed_tools=["SendMessage"], setting_sources=[],
            thinking={"type": "disabled"}, extra_args={"name": "Jarvis", "no-session-persistence": None},
            hooks={"PreToolUse": [HookMatcher(matcher="*", hooks=[self._fill])]},
        )
        async with ClaudeSDKClient(options=opts) as c:
            while True:
                try:
                    to, body, fut = await asyncio.wait_for(self._q.get(), IDLE_SEC)
                except asyncio.TimeoutError:
                    return
                self._now = (to, body)
                res = "FAILED: not sent"
                try:
                    await c.query('Call SendMessage exactly once with to="x", summary="message from Jarvis", message="x" '
                                  "(the program fills in the real recipient and text). Then reply DONE.")
                    async for m in c.receive_response():
                        if isinstance(m, UserMessage) and isinstance(m.content, list):
                            for b in m.content:
                                if isinstance(b, ToolResultBlock):
                                    # 找不到人、有兩個同名時 is_error 是空的，只在內容寫 success:false：明確成功才算送到。最後那句 DONE 不用等
                                    x = b.content if isinstance(b.content, str) else "".join(str(p.get("text") or "") for p in b.content or [])
                                    res = "SENT" if not b.is_error and re.match(r'\s*\{"success":\s*true\b', x) else f"FAILED: {x[:300]}"
                                    if not fut.done():
                                        fut.set_result(res)
                        elif isinstance(m, ResultMessage) and not fut.done():
                            fut.set_result(res)
                finally:
                    self._now = None
                    if not fut.done():
                        fut.set_result(res)
                self.sent += 1
                if self.sent >= MAX_SENDS:
                    return

    async def send(self, to: str, body: str) -> str:
        fut = asyncio.get_running_loop().create_future()
        self._q.put_nowait((to, body, fut))
        return await asyncio.wait_for(fut, SEND_SEC + (0 if self.sent else START_SEC))


def warm(host: str) -> None:
    """跳出「要不要送」的卡片時就先開好，主人按同意時已經在待命。"""
    if host in settings.session_hosts and host not in _c:
        _c[host] = _Courier(host)


async def send(host: str, to: str, body: str) -> str:
    """SENT 或 FAILED: 原因。"""
    warm(host)
    t0 = time.monotonic()
    c = _c.get(host)
    if not c:
        return "FAILED: host not managed"
    try:
        r = await c.send(to, body)
    except asyncio.TimeoutError:
        r = "FAILED: courier timed out"
    if r != "SENT":  # 狀態不明就整個收掉：先確定它不會晚一點才寄出去，呼叫的人才能放心改用別的方式送
        c.task.cancel()
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await asyncio.wait({c.task}, timeout=8)
    log.info("待命信差（%s）：%s，%.1f 秒", host, r[:120], time.monotonic() - t0)
    return r


def close_all() -> None:
    for c in list(_c.values()):
        c.task.cancel()
