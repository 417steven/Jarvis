"""主人家用電腦（開著 JARVIS UI 的那台）上的操控小程式的用戶端。小程式自己來登記位址和 token。"""
from __future__ import annotations

import json
import os
import re
import time

import httpx

from .config import settings

PATH = settings.data_dir / "home_helper.json"
MAX_STEPS, IDLE_RESET = 50, 120
_steps = {"n": 0, "t": 0.0}


def register(body: dict) -> None:
    if body.get("off"):
        PATH.unlink(missing_ok=True)
        return
    url, tok = str(body.get("url") or ""), str(body.get("token") or "")
    if not re.fullmatch(r"http://100\.\d{1,3}\.\d{1,3}\.\d{1,3}:\d{2,5}", url) or len(tok) < 20:
        raise ValueError("bad registration")
    PATH.write_text(json.dumps({"url": url, "token": tok, "at": time.time()}), "utf-8")
    os.chmod(PATH, 0o600)


def reset() -> None:
    _steps["n"] = 0


def step() -> str:
    now = time.time()
    if now - _steps["t"] > IDLE_RESET:
        _steps["n"] = 0
    _steps["t"] = now
    if _steps["n"] < MAX_STEPS:
        _steps["n"] += 1
        return ""
    return f"這個任務已經做了 {MAX_STEPS} 步，先停下來向主人回報進度，問要不要繼續。"


async def call(req: dict) -> dict:
    try:
        cfg = json.loads(PATH.read_text("utf-8"))
    except Exception:  # noqa: BLE001
        return {"error": "家用電腦還沒開放操控（主人要在那台的 JARVIS 按齒輪 → 操控這台電腦）"}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(70, connect=5)) as c:
            r = await c.post(cfg["url"], json=req, headers={"authorization": "Bearer " + cfg["token"]})
        return r.json()
    except (httpx.ConnectTimeout, httpx.ConnectError):
        return {"error": "連不到家用電腦：電腦沒開，或還沒開放操控（在那台的 JARVIS 按齒輪 → 操控這台電腦）。先跟主人說，不要重試"}
    except Exception as e:  # noqa: BLE001
        return {"error": f"連不到家用電腦的小程式：{type(e).__name__}"}
