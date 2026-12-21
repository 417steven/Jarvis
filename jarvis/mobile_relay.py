"""手機版經由「實驗室電腦中繼」連進來。

server 在 NetBird 裡只開 22 埠，手機連不到這裡的其他埠。所以：
  手機 ──NetBird──▶ 電腦（JARVIS Desktop）的 8443 ──ssh -L──▶ 這裡的 127.0.0.1:8443（HTTPS）
- 這個 HTTPS 只開在 127.0.0.1，NetBird 上的其他人連不到；只有能 ssh 進來的人（主人的電腦）轉得進來。
- 加密從手機直通到這裡，中繼的電腦只是轉送。
- 憑證要簽給「手機實際連的位址」，也就是電腦的 NetBird IP：電腦上的 JARVIS Desktop 啟動中繼時會把自己的 IP 報上來。
"""
from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging

import uvicorn

from . import tls
from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)
FILE = settings.data_dir / "mobile_relay.json"
MAX_IPS = 3
_NETBIRD = ipaddress.ip_network("100.64.0.0/10")  # NetBird／CGNAT 位址範圍
_server: uvicorn.Server | None = None
_task: asyncio.Task | None = None
_lock = asyncio.Lock()


class _Quiet(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):  # 訊號由 main() 處理
        yield


def ips() -> list[str]:
    return list((read_json(FILE, {}) or {}).get("ips", []))


def url() -> str:
    """手機要開的網址（最近一次報上來的那台電腦）。"""
    got = ips()
    return f"https://{got[-1]}:{settings.mobile_https_port}/m" if got and settings.mobile_https_port else ""


async def _restart() -> None:
    global _server, _task
    from . import server

    if _server:
        _server.should_exit = True
        if _task:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(_task, timeout=6)
    crt, key, _ = await asyncio.to_thread(tls.ensure, ips())
    _server = _Quiet(uvicorn.Config(server.app, host="127.0.0.1", port=settings.mobile_https_port, log_level="warning",
                                    timeout_graceful_shutdown=3, ssl_certfile=str(crt), ssl_keyfile=str(key)))
    _task = asyncio.create_task(_server.serve())
    log.info("手機版 HTTPS 在 127.0.0.1:%s（經電腦中繼；手機網址 %s）", settings.mobile_https_port, url())


async def start() -> None:
    """JARVIS 啟動時：之前有電腦報過位址就直接開起來。"""
    if settings.mobile_https_port and settings.ui_token and ips():
        async with _lock:
            try:
                await _restart()
            except Exception:  # noqa: BLE001
                log.exception("手機版 HTTPS 開不起來")


async def report(ip: str) -> dict:
    """電腦上的 JARVIS Desktop 報上自己的 NetBird IP。回傳手機網址，以及憑證是不是重做了（手機要重裝）。"""
    if not settings.mobile_https_port:
        raise ValueError("server 的 .env 沒有設 MOBILE_HTTPS_PORT")
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError as e:
        raise ValueError("不是 IP 位址") from e
    if addr.version != 4 or addr not in _NETBIRD:
        raise ValueError("只接受 NetBird 位址（100.64.0.0/10）")
    ip = str(addr)
    async with _lock:
        got = ips()
        new = ip not in got
        if new or got[-1] != ip:
            got = ([x for x in got if x != ip] + [ip])[-MAX_IPS:]
            write_json(FILE, {"ips": got})
        if new or _server is None:
            await _restart()
    if new:
        from .events import bus

        bus.publish("notice", text=f"手機中繼：新的電腦位址 {ip}，憑證已重做，手機要重新安裝憑證。")
    return {"url": url(), "port": settings.mobile_https_port, "new_cert": new}
