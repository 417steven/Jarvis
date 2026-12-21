"""Telegram 語音訊息（.oga / opus）轉文字，用本機 faster-whisper。"""
from __future__ import annotations

import asyncio
from functools import lru_cache

from .config import settings


@lru_cache(maxsize=1)
def _model():
    from faster_whisper import WhisperModel

    compute = "float16" if settings.whisper_device == "cuda" else "int8"
    return WhisperModel(settings.whisper_model, device=settings.whisper_device, compute_type=compute)


def _transcribe_sync(path: str) -> str:
    # initial_prompt 引導輸出繁體中文
    segments, _ = _model().transcribe(path, language="zh", initial_prompt="以下是繁體中文的語音內容。")
    return "".join(s.text for s in segments).strip()


async def transcribe(path: str) -> str:
    return await asyncio.to_thread(_transcribe_sync, path)
