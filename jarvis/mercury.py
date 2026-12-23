"""mercury 模式在伺服器這一側：多用一點硬體，換叫 session 的速度。一般的 Jarvis 模式不做這些。

開著時：
- 傳話給 session 用待命的信差（courier.py），內容由程式直接填進去：約 6 秒 → 約 2 秒；每台多用約 170 MB 記憶體
- 到各主機的 SSH 連線開著不關（sessions.ssh_opts）：每個指令約 0.25 秒 → 0.02 秒
- 每 10 秒掃一次所有 session（原本 30 秒）；話送到就回來，不多等它回答
網頁切換模式時會通知（/api/mercury）。主人用好幾個頁面時，最後一次切換的算數。
"""
from __future__ import annotations

from .config import settings
from .storage import read_json, write_json

FILE = settings.data_dir / "mercury.json"
SCAN_SEC = 10
_on = (read_json(FILE, {}) or {}).get("on") is True


def on() -> bool:
    return _on


def set_on(v: bool) -> None:
    global _on
    if v == _on:
        return
    _on = v
    write_json(FILE, {"on": v})
    if not v:
        from . import courier

        courier.close_all()
