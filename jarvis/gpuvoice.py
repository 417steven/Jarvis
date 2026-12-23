"""語音合成用顯示卡跑（2026-12-23）。

GPU 版的 sherpa-onnx 裝在 venv 裡的 gpuvoice 資料夾（<venv>/gpuvoice），不動 venv 原本的 CPU 版：
setup() 在第一次 import sherpa_onnx 之前把那個資料夾排到最前面、先載入它要的 CUDA 函式庫。
資料夾不在、設了 VOICE_TTS_GPU=false、或函式庫載不進來，就什麼都不做，照舊用 CPU 版。

安裝（約 760 MB）：
  pip install --no-deps --target <venv>/gpuvoice "sherpa-onnx==2.0.4+cuda12.cudnn9.onnxruntime1.32.0" \
      -f https://k2-fsa.github.io/sherpa/onnx/cuda.html
  pip install --no-deps --target <venv>/gpuvoice nvidia-curand-cu12 nvidia-cuda-runtime-cu12
"""
from __future__ import annotations

import ctypes
import glob
import logging
import os
import site
import sys
from pathlib import Path

from .config import settings

log = logging.getLogger(__name__)
DIR = Path(sys.prefix) / "gpuvoice"
# GPU 版 onnxruntime 要的函式庫：cublas、cudnn 是 Whisper 本來就裝的；cudart、curand 跟著 GPU 版一起裝在 DIR
_LIBS = ("nvidia/cublas/lib/libcublasLt.so.*", "nvidia/cublas/lib/libcublas.so.*", "nvidia/cuda_runtime/lib/libcudart.so.*",
         "nvidia/curand/lib/libcurand.so.*", "nvidia/cudnn/lib/libcudnn*.so.*")
_on: bool | None = None  # None：還沒試過


def setup() -> bool:
    """要在 import sherpa_onnx 之前叫（叫幾次都可以）。回傳這個程序是不是會用 GPU 版。"""
    global _on
    if _on is not None:
        return _on
    _on = False
    if not settings.voice_tts_gpu or not (DIR / "sherpa_onnx").is_dir():
        return False
    if "sherpa_onnx" in sys.modules:  # 已經載了 CPU 版：這個程序換不了
        log.warning("sherpa_onnx 已經先載入了，語音合成這次用 CPU")
        return False
    roots = [str(DIR), *site.getsitepackages()]
    for pat in _LIBS:
        files = [f for r in roots for f in sorted(glob.glob(os.path.join(r, pat)))]
        if not files:
            log.warning("找不到 %s，語音合成用 CPU", pat)
            return False
        for f in files:
            try:
                ctypes.CDLL(f, mode=ctypes.RTLD_GLOBAL)
            except OSError as e:
                log.warning("載不進 %s（%s），語音合成用 CPU", os.path.basename(f), str(e)[:120])
                return False
    sys.path.insert(0, str(DIR))
    _on = True
    return True


def ready(so) -> bool:
    """載進來的 sherpa_onnx 真的是 GPU 版（版本字串帶 cuda）。"""
    return bool(_on) and "cuda" in str(getattr(so, "__version__", ""))
