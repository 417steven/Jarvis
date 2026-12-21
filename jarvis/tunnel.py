"""Cloudflare 免費通道（trycloudflare.com）：讓 Retell 能把通話事件和工具呼叫送進來。

- 不需要 sudo、Cloudflare 帳號或網域；只對外公開 public_app（/retell/* 和 /health），操作介面不會被公開
- cloudflared 第一次會自動下載到 bin/
- 網址每次重開都會變：拿到新網址就呼叫 on_url(url)，由 retell_setup 同步到 Retell
- cloudflared 掛掉會自動重開
"""
from __future__ import annotations

import asyncio
import logging
import os
import platform
import re
import urllib.request
from pathlib import Path

from .config import ROOT, settings

log = logging.getLogger(__name__)

BIN = ROOT / "bin" / "cloudflared"
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
current_url = ""


def _ensure_binary() -> Path:
    if BIN.exists():
        return BIN
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine(), "amd64")
    url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-{arch}"
    BIN.parent.mkdir(parents=True, exist_ok=True)
    tmp = BIN.with_suffix(".part")
    log.info("下載 cloudflared：%s", url)
    urllib.request.urlretrieve(url, tmp)
    os.chmod(tmp, 0o755)
    os.replace(tmp, BIN)
    return BIN


async def run(on_url) -> None:
    """一直跑：開 cloudflared、讀出網址、掛掉就重開。"""
    global current_url
    binary = await asyncio.to_thread(_ensure_binary)
    backoff = 5
    while True:
        proc = await asyncio.create_subprocess_exec(
            str(binary), "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{settings.public_port}",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        try:
            async for raw in proc.stderr:
                line = raw.decode(errors="replace")
                if " ERR " in line or "Registered tunnel connection" in line:
                    log.info("cloudflared: %s", line.strip()[:200])
                m = URL_RE.search(line)
                if m and m.group(0) != current_url:
                    current_url = m.group(0)
                    log.info("Cloudflare 通道：%s", current_url)
                    try:
                        await on_url(current_url)
                        backoff = 5
                    except Exception:  # noqa: BLE001
                        log.exception("同步公開網址到 Retell 失敗")
            await proc.wait()
        except asyncio.CancelledError:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 5)
                except asyncio.TimeoutError:
                    proc.kill()
            raise
        log.warning("cloudflared 結束（代碼 %s），%s 秒後重開", proc.returncode, backoff)
        current_url = ""
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 120)
