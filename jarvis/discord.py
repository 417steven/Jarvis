"""把通知和檔案送到主人的 Discord（webhook）。只送不收。

內容可能來自外部（Claude session 的輸出）：關掉所有 @ 提及，避免裡面的文字去 tag 別人。
"""
from __future__ import annotations

import json
import logging
import re

import httpx

from .config import settings

log = logging.getLogger(__name__)
MAX_TEXT = 1900
MAX_FILE = 10 * 1024 * 1024  # Discord webhook 的單檔上限
_URL_OK = re.compile(r"^https://(discord|discordapp)\.com/api/webhooks/\d+/[\w-]+$")


def configured() -> bool:
    return bool(_URL_OK.match(settings.discord_webhook_url))


async def send(text: str, files: list[tuple[str, bytes]] | None = None) -> list[str]:
    """回傳送不出去的檔名（太大）。webhook 沒設定或格式不對就什麼都不做。"""
    if not configured():
        return []
    files = files or []
    ok = [(n, b) for n, b in files if len(b) <= MAX_FILE]
    skipped = [n for n, b in files if len(b) > MAX_FILE]
    if skipped:
        text += "\n⚠️ 太大沒附上（Discord 上限 10 MB）：" + "、".join(skipped)
    chunks = [text[i:i + MAX_TEXT] for i in range(0, len(text), MAX_TEXT)] or [""]
    async with httpx.AsyncClient(timeout=120) as c:
        for i, chunk in enumerate(chunks):
            payload = {"content": chunk, "username": "JARVIS", "allowed_mentions": {"parse": []}}
            last = i == len(chunks) - 1
            if last and ok:
                parts = {f"files[{k}]": (n, b) for k, (n, b) in enumerate(ok[:10])}
                r = await c.post(settings.discord_webhook_url, data={"payload_json": json.dumps(payload)}, files=parts)
            else:
                r = await c.post(settings.discord_webhook_url, json=payload)
            if r.status_code >= 300:
                raise RuntimeError(f"Discord 回 {r.status_code}：{r.text[:200]}")
    return skipped
