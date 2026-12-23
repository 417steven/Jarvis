"""聲紋過濾：語音對話時只接受主人的聲音，旁邊的人講話不會被當成指令。

- 模型：3D-Speaker CAM++（中英文，sherpa-onnx 的 speaker embedding，CPU），放在 models/speaker/。
- 建立聲紋：主人在操作介面錄約 30 秒（POST /api/voiceprint/enroll），切成 3 秒一段，
  每段算一個 192 維的聲紋向量，取平均存到 data/voiceprint.json（只有數字，沒有錄音）。
- 過濾：/api/voice/stt 收到一句話，先算它的聲紋跟主人的相似度（cosine），低於門檻就當沒聽到。
  太短的句子（預設不到 1 秒，例如只喊「Jarvis」）聲紋不準，直接放行。
- 只影響操作介面的語音對話；Telegram 語音訊息本來就只有主人傳得進來，不過濾。
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from pathlib import Path

import numpy as np

from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)

MODEL = Path(__file__).resolve().parent.parent / "models" / "speaker" / "3dspeaker_campplus_zh_en.onnx"
FILE = settings.data_dir / "voiceprint.json"
SEG_SEC = 3.0          # 建立聲紋時每段長度
MIN_ENROLL_SEGS = 5    # 至少要 5 段有聲音（約 15 秒）
DEFAULT_THRESHOLD = 0.45
DEFAULT_MIN_SEC = 1.0

_lock = threading.Lock()
_ex = None


def available() -> bool:
    return MODEL.exists()


def _extractor():
    global _ex
    if _ex is None:
        from . import gpuvoice

        gpuvoice.setup()  # 整個程序只能載一種 sherpa_onnx：要用 GPU 版就得在第一次 import 前排好
        import sherpa_onnx as so

        cfg = so.SpeakerEmbeddingExtractorConfig(model=str(MODEL), num_threads=2)
        if not cfg.validate():
            raise RuntimeError(f"聲紋模型設定有誤：{MODEL}")
        _ex = so.SpeakerEmbeddingExtractor(cfg)
    return _ex


def _samples(pcm16: bytes) -> np.ndarray:
    return np.frombuffer(pcm16[: len(pcm16) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0


def _embed(x: np.ndarray, rate: int) -> np.ndarray:
    ex = _extractor()
    st = ex.create_stream()
    st.accept_waveform(rate, x)
    st.input_finished()
    if not ex.is_ready(st):
        raise ValueError("聲音太短，算不出聲紋")
    v = np.array(ex.compute(st), dtype=np.float32)
    return v / (np.linalg.norm(v) + 1e-9)


def _load() -> dict:
    d = read_json(FILE, {}) or {}
    return d if isinstance(d, dict) else {}


def status() -> dict:
    d = _load()
    return {
        "available": available(),
        "enrolled": bool(d.get("embedding")),
        "enabled": bool(d.get("enabled")) and bool(d.get("embedding")),
        "threshold": float(d.get("threshold", DEFAULT_THRESHOLD)),
        "min_sec": float(d.get("min_sec", DEFAULT_MIN_SEC)),
        "created": d.get("created"),
        "segments": d.get("segments", 0),
        "self_sim": d.get("self_sim"),
    }


def _enroll_sync(pcm16: bytes, rate: int) -> dict:
    x = _samples(pcm16)
    seg = int(SEG_SEC * rate)
    rms_all = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
    vecs = []
    with _lock:
        for o in range(0, len(x) - seg + 1, seg):
            part = x[o : o + seg]
            # 跳過幾乎沒聲音的段落（停頓、還沒開始念）
            if float(np.sqrt(np.mean(part * part))) < max(0.004, rms_all * 0.35):
                continue
            try:
                vecs.append(_embed(part, rate))
            except ValueError:
                continue
    if len(vecs) < MIN_ENROLL_SEGS:
        raise ValueError(f"有效的說話只有 {len(vecs) * SEG_SEC:.0f} 秒，至少要 {MIN_ENROLL_SEGS * SEG_SEC:.0f} 秒。"
                         "請在安靜的地方、靠近麥克風，連續念完整段文字再試一次。")
    m = np.mean(vecs, axis=0)
    m = m / (np.linalg.norm(m) + 1e-9)
    sims = [float(np.dot(v, m)) for v in vecs]
    d = _load()
    d.update(
        embedding=[round(float(v), 6) for v in m],
        segments=len(vecs),
        self_sim={"min": round(min(sims), 3), "mean": round(float(np.mean(sims)), 3)},
        created=time.strftime("%Y-%m-%d %H:%M"),
        enabled=True,
    )
    d.setdefault("threshold", DEFAULT_THRESHOLD)
    d.setdefault("min_sec", DEFAULT_MIN_SEC)
    write_json(FILE, d)
    try:
        FILE.chmod(0o600)
    except OSError:
        pass
    log.info("聲紋已建立：%d 段，與平均的相似度 min=%.3f mean=%.3f", len(vecs), min(sims), float(np.mean(sims)))
    return status()


async def enroll(pcm16: bytes, rate: int) -> dict:
    return await asyncio.to_thread(_enroll_sync, pcm16, rate)


def set_options(enabled: bool | None = None, threshold: float | None = None, delete: bool = False) -> dict:
    d = _load()
    if delete:
        d.pop("embedding", None)
        d.update(enabled=False, segments=0, self_sim=None, created=None)
    if enabled is not None:
        d["enabled"] = bool(enabled)
    if threshold is not None:
        d["threshold"] = round(max(0.1, min(0.9, float(threshold))), 3)
    write_json(FILE, d)
    return status()


def _check_sync(pcm16: bytes, rate: int) -> tuple[bool, float | None]:
    d = _load()
    emb = d.get("embedding")
    if not (d.get("enabled") and emb and available()):
        return True, None
    x = _samples(pcm16)
    if len(x) < float(d.get("min_sec", DEFAULT_MIN_SEC)) * rate:
        return True, None
    try:
        with _lock:
            v = _embed(x, rate)
    except Exception:  # noqa: BLE001  聲紋算失敗就放行，不要讓語音對話壞掉
        log.exception("聲紋比對失敗，這句直接放行")
        return True, None
    sim = float(np.dot(v, np.array(emb, dtype=np.float32)))
    return sim >= float(d.get("threshold", DEFAULT_THRESHOLD)), sim


async def check(pcm16: bytes, rate: int) -> tuple[bool, float | None]:
    """這句話是不是主人說的。回傳 (接受與否, 相似度；沒比對時是 None)。"""
    return await asyncio.to_thread(_check_sync, pcm16, rate)
