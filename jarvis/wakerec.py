"""喚醒詞錄音：主人在播音樂時喊「Jarvis」的錄音，存在 mypc 的 data/wake_samples/，拿來測試、調整喚醒偵測。
只存在本機，30 天後自動刪除，也可以在介面上一鍵刪除。"""

from __future__ import annotations

import json
import re
import shutil
import time
import wave
from pathlib import Path

from .config import settings

KEEP_DAYS = 30
MAX_SECONDS = 15
_SID = re.compile(r"^[0-9]{8}-[0-9]{6}$")


def root() -> Path:
    p = settings.data_dir / "wake_samples"
    p.mkdir(parents=True, exist_ok=True)
    return p


def cleanup() -> None:
    cut = time.time() - KEEP_DAYS * 86400
    for d in root().iterdir():
        if d.is_dir() and d.stat().st_mtime < cut:
            shutil.rmtree(d, ignore_errors=True)


def save(sid: str, i: int, kind: str, aec: int, music: int, rate: int, pcm: bytes, result: dict) -> str:
    if not _SID.match(sid) or kind not in ("wake", "bg") or not (0 <= i < 100):
        raise ValueError("bad params")
    d = root() / sid
    d.mkdir(exist_ok=True)
    name = f"{i:02d}_{kind}_aec{aec}.wav"
    with wave.open(str(d / name), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    rec = {"file": name, "i": i, "kind": kind, "aec": aec, "music": music, "rate": rate, "t": time.time(), **result}
    with open(d / "results.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return name


def summary() -> dict:
    cleanup()
    sessions, files = 0, 0
    for d in root().iterdir():
        if d.is_dir():
            sessions += 1
            files += len(list(d.glob("*.wav")))
    return {"sessions": sessions, "files": files, "keep_days": KEEP_DAYS}


def delete_all() -> None:
    shutil.rmtree(root(), ignore_errors=True)
