"""認歌：請主人正在用的介面錄幾秒環境聲音，在本機算出聲音指紋，用 Shazam 的公開服務比對（免費、不用金鑰）。

只送出指紋，不送錄音；錄音只在記憶體裡，比對完就丟。哼唱認不出來（Shazam 只認得原曲錄音）。
"""
from __future__ import annotations

import asyncio
import io
import logging
import uuid
import wave

import numpy as np

from . import showfile
from .events import bus

log = logging.getLogger(__name__)
_wait: dict[str, asyncio.Future] = {}


class SongError(Exception):
    pass


async def _match(wav: bytes) -> dict | None:
    from shazamio import Shazam

    async with Shazam(language="zh-TW", endpoint_country="TW") as z:
        r = await asyncio.wait_for(z.recognize(wav, max_skew=5e-3), 15)  # 偏差太大的多半是認錯，寧可說認不出來
    t = r.get("track") or {}
    if not t.get("title"):
        return None
    meta = {m.get("title"): m.get("text") for s in t.get("sections") or [] for m in s.get("metadata") or []}
    return {"title": t["title"], "artist": t.get("subtitle", ""), "genre": (t.get("genres") or {}).get("primary", ""),
            "album": meta.get("專輯") or meta.get("Album") or "", "year": meta.get("已發行") or meta.get("Released") or ""}


async def _record(sec: int) -> bytes:
    dev = showfile.target()
    if not dev:
        raise SongError("沒有開著的 JARVIS 介面可以錄音，請主人打開介面再試。")
    rid = uuid.uuid4().hex[:12]
    fut = _wait[rid] = asyncio.get_running_loop().create_future()
    bus.publish("song_listen", id=rid, sec=sec, target=dev)
    try:
        return await asyncio.wait_for(fut, sec + 15)
    except asyncio.TimeoutError:
        raise SongError("介面沒有回傳錄音（頁面可能要重新整理，或手機螢幕關了）。") from None
    finally:
        _wait.pop(rid, None)


async def _wav(data: bytes) -> bytes:
    """瀏覽器錄的 webm／mp4 → 16 kHz 單聲道 WAV；沒開自動音量，太小聲就放大。"""
    proc = await asyncio.create_subprocess_exec("ffmpeg", "-v", "quiet", "-i", "pipe:0", "-f", "s16le", "-ac", "1", "-ar", "16000", "pipe:1",
                                                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    try:
        raw, _ = await asyncio.wait_for(proc.communicate(data), 15)
    except asyncio.TimeoutError:
        proc.kill()
        raise SongError("錄音解不開。") from None
    x = np.frombuffer(raw[: len(raw) // 2 * 2], dtype="<i2").astype(np.float32)
    peak = float(np.abs(x).max()) if len(x) else 0.0
    if len(x) < 16000 * 3:
        raise SongError("錄音太短或解不開。")
    if peak < 20:
        raise SongError("麥克風沒有收到聲音，請主人檢查麥克風。")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((x * min(12.0, 26000 / peak)).astype("<i2").tobytes())
    return buf.getvalue()


def deliver(rid: str, data: bytes, err: str = "") -> bool:
    fut = _wait.get(rid)
    if not fut or fut.done():
        return False
    if err or not data:
        fut.set_exception(SongError("錄不到聲音：" + (err[:120] or "空的錄音")))
    else:
        fut.set_result(data)
    return True


async def identify() -> dict | None:
    """錄 8 秒比對；認不出來再錄一次 11 秒。"""
    for sec in (8, 11):
        wav = await _wav(await _record(sec))
        try:
            hit = await _match(wav)
        except Exception as e:  # noqa: BLE001
            log.info("認歌服務失敗：%s", str(e)[:200] or type(e).__name__)
            raise SongError("認歌服務暫時沒有回應，等一下再試。") from None
        if hit:
            return hit
    return None
