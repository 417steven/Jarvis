"""語音搬到別台的顯示卡上跑（2026-12-28 主人：本機的留著，要能一鍵切換 server／本機）。

- 在哪裡跑存在 data/voice.json 的 place（local｜server）和 host。切到 server 只是「優先用那台」：
  那台還沒開好、斷線、太久沒回，這一句就照舊用本機念、用本機聽，本機的模型一直留著。
- 那台跑的是 voice_server.py：每次用 ssh 傳過去再執行，從 stdin/stdout 一問一答。不開 port、不放金鑰。
  JARVIS 關了或 ssh 斷了，那邊就自己結束；30 分鐘沒用到也先關掉把顯示卡讓出來，下次用到再開（開好之前用本機）。
- 現在搬過去的：語音合成（Kokoro，兩個聲音），和本機顯示卡跑不動的 Whisper／Breeze 辨識。
  SenseVoice、Parakeet、喚醒偵測留在本機（CPU 上一句 0.1 秒，搬過去不會更快）。
- 那台要先裝好（一次，都在 ~/jarvis-voice 裡，要移除就刪掉那個資料夾）：
    mkdir -p ~/jarvis-voice/models && cd ~/jarvis-voice && uv venv venv --python 3.12
    uv pip install --python venv/bin/python --no-deps "sherpa-onnx==2.0.4+cuda12.cudnn9.onnxruntime1.32.0" \
        -f https://k2-fsa.github.io/sherpa/onnx/cuda.html
    uv pip install --python venv/bin/python numpy faster-whisper nvidia-cublas-cu12 nvidia-cudnn-cu12 \
        nvidia-cuda-runtime-cu12 nvidia-curand-cu12 nvidia-cufft-cu12
  模型放 ~/jarvis-voice/models/：kokoro-multi-lang-v1_0（跟這台 models/ 裡的同一份）；要用 Breeze 再放 breeze-asr-25-ct2。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import select
import struct
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)
FILE = settings.data_dir / "voice.json"  # speech.py 的語言設定也在這個檔：只改自己的欄位
IDLE = 30 * 60        # 這麼久沒用到就關掉那邊（顯示卡讓出來）
RETRY = 300           # 出問題後隔這麼久再試
TICK = 30             # 多久看一次有沒有閒置太久
SLOW = 1.0            # 那台試念一句 5 秒的話超過這麼久：沒跑在顯示卡上，或顯示卡正被別人佔滿，不如用本機
_lock = threading.Lock()   # 那條線一次只能問一題
_slock = threading.Lock()  # 開、關
_p: subprocess.Popen | None = None
_st = {"s": "off", "why": "", "gpu": "", "used": 0.0, "retry": 0.0, "stt": ()}  # stt：那邊載好了哪些辨識模型


def _cfg() -> dict:
    return read_json(FILE, {}) or {}


def place() -> str:
    return "server" if _cfg().get("place") == "server" and host() else "local"


def host() -> str:
    h = str(_cfg().get("host") or "")
    return h if h in settings.session_hosts and h not in settings.windows_hosts and h != "local" else ""


def hosts() -> list[str]:
    return [h for h in settings.session_hosts if h != "local" and h not in settings.windows_hosts]


def status() -> dict:
    return {"place": place(), "host": host(), "hosts": hosts(), "state": _st["s"] if place() == "server" else "off",
            "gpu": _st["gpu"], "why": _st["why"]}


def set_place(where: str, on: str = "") -> dict:
    """切換（下一句就生效）。where：local｜server；on：哪一台（不給就用上次那台）。"""
    if where not in ("local", "server"):
        raise ValueError("只能是 local 或 server")
    on = on or host() or (hosts() or [""])[0]
    if where == "server" and on not in hosts():
        raise ValueError("沒有可以跑語音的主機" if not on else f"沒有這台主機：{on}")
    changed = on != host()
    write_json(FILE, {**_cfg(), "place": where, **({"host": on} if on else {})})
    if where == "local" or changed:
        stop()
    if where == "server":
        _st["retry"] = 0.0  # 主人剛切過來：馬上試，不等上次失敗的冷卻
        ensure()
    return status()


# ---------- 那條線 ----------
def _write(p: subprocess.Popen, data: bytes) -> None:
    fd, mv = p.stdin.fileno(), memoryview(data)
    while mv:  # 沒有緩衝的管線一次不一定寫得完
        mv = mv[os.write(fd, mv):]


def _ask(h: dict, body: bytes = b"", timeout: float = 10.0) -> tuple[dict, bytes]:
    """問一題（呼叫時拿著 _lock）。逾時、斷線都丟例外：線上可能還有回到一半的東西，呼叫的人要整條關掉。"""
    p = _p
    if p is None or p.poll() is not None:
        raise EOFError("那邊的程式已經結束")
    j = json.dumps({**h, "n": len(body)}, ensure_ascii=False).encode()
    _write(p, struct.pack("<I", len(j)) + j + body)
    fd, end = p.stdout.fileno(), time.monotonic() + timeout

    def read(n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            left = end - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                raise TimeoutError(f"{timeout:.0f} 秒沒回")
            b = os.read(fd, min(n - len(buf), 1 << 20))
            if not b:
                raise EOFError("那邊的程式結束了")
            buf += b
        return buf

    r = json.loads(read(struct.unpack("<I", read(4))[0]))
    return r, read(int(r.get("n") or 0))


def _call(h: dict, body: bytes = b"", timeout: float = 10.0) -> tuple[dict, bytes] | None:
    """正常使用時問一題。那條線正忙超過 1 秒、或出了問題：回 None，這一句用本機。"""
    if not _lock.acquire(timeout=1):
        return None
    try:
        r = _ask(h, body, timeout)
        _st["used"] = time.monotonic()
        return r
    except Exception as e:  # noqa: BLE001
        _down(f"{type(e).__name__}: {e}")
        return None
    finally:
        _lock.release()


def _kill() -> None:
    global _p
    p, _p = _p, None
    if p:
        for f in (p.stdin, p.stdout):
            try:
                f.close()
            except OSError:
                pass
        p.terminate()
        threading.Thread(target=p.wait, daemon=True).start()


def _down(why: str) -> None:
    """出問題：關掉，過一陣子再試。這段時間都用本機。"""
    _kill()
    _st.update(s="down", why=why[:200], retry=time.monotonic() + RETRY)
    log.warning("語音 server（%s）不能用，先用本機：%s", host(), why[:200])


def stop() -> None:
    with _slock:
        if _st["s"] != "off":
            log.info("語音 server（%s）關掉", host())
        _kill()
        _st.update(s="off", why="", gpu="", retry=0.0)


def ensure() -> bool:
    """那台現在能不能用。還沒開就在背景開（開好之前回 False，照舊用本機）。"""
    if _st["s"] == "ready":
        return True
    with _slock:
        if _st["s"] in ("off", "down") and time.monotonic() >= _st["retry"] and place() == "server":
            _st.update(s="starting", why="")
            threading.Thread(target=_start, daemon=True, name="voicefar").start()
    return False


def _files() -> dict[str, Path]:
    from . import localvoice

    return {"lexicon-en-extra.txt": localvoice.EXTRA_LEX, "lexicon-en-guessed.txt": localvoice.OOV_LEX,
            "voices-mix.bin": localvoice.TTS_MIX_DIR / "voices.bin"}


def _sync() -> dict:
    """字典、混合聲音跟這台不一樣的傳過去，再叫那邊（重新）載入。呼叫時拿著 _lock。"""
    from . import localvoice

    have = _ask({"cmd": "have"}, timeout=40)[0]
    lex = []
    for name, path in _files().items():
        data = path.read_bytes() if path.exists() else b""
        if not data:
            continue
        if name.startswith("lexicon"):
            lex.append(name)
        if (have.get("files") or {}).get(name) != [len(data), hashlib.sha256(data).hexdigest()]:
            if not _ask({"cmd": "put", "name": name}, data, 180)[0].get("ok"):
                raise RuntimeError(f"{name} 傳不過去")
    want = (read_json(localvoice.STT_FILE, {}) or {}).get("engine") or settings.stt_engine  # 主人選的辨識引擎（本機跑不動的也算）
    r = _ask({"cmd": "load", "lex": lex, "zh_sid": localvoice.MIX_SID, "name": settings.whisper_model,
              "stt": [want] if want in ("whisper", "breeze") else []}, timeout=300)[0]
    if not r.get("ok"):
        raise RuntimeError(r.get("err") or "載入失敗")
    if r.get("check", 9) > SLOW:
        raise RuntimeError(f"那台念一句要 {r.get('check')} 秒，比本機還慢（沒跑在顯示卡上，或顯示卡正忙）")
    _st.update(gpu=have.get("gpu") or "", stt=tuple(r.get("stt") or ()))
    return r


def _start() -> None:
    global _p
    h = host()
    try:
        script = (Path(__file__).parent / "voice_server.py").read_bytes()
        # head -c 剛好讀走程式本身，後面的資料留給程式當問題讀
        cmd = f"cd ~/jarvis-voice && head -c {len(script)} > voice_server.py && exec venv/bin/python -u voice_server.py"
        logf = settings.data_dir / "logs" / "voice-server.log"
        logf.parent.mkdir(parents=True, exist_ok=True)
        with _lock:
            _kill()
            with open(logf, "ab" if logf.exists() and logf.stat().st_size < 1 << 20 else "wb") as err:
                _p = subprocess.Popen(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "ServerAliveInterval=15",
                                       "-o", "ServerAliveCountMax=3", h, cmd], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, bufsize=0)
            _write(_p, script)
            r = _sync()
        _st.update(s="ready", why="", used=time.monotonic())
        log.info("語音 server（%s，%s）開好了：載入 %s 秒，試念 %s 秒的話花 %s 秒", h, _st["gpu"] or "?", r.get("sec"), r.get("audio"), r.get("check"))
        threading.Thread(target=_idle_watch, daemon=True, name="voicefar-idle").start()
    except Exception as e:  # noqa: BLE001
        _down(f"{type(e).__name__}: {e}" if str(e) else "開不起來（那台裝了嗎？見 voicefar.py 開頭）")


def _idle_watch() -> None:
    p = _p
    while _p is p and _st["s"] == "ready":
        time.sleep(TICK)
        if _p is p and _st["s"] == "ready" and time.monotonic() - _st["used"] > IDLE:
            stop()


def resync() -> None:
    """本機學了新字的發音、或主人換了辨識引擎：那邊也要跟著（重新）載入，不然新字在那邊會被跳過。"""
    if _st["s"] != "ready":
        return

    def run() -> None:
        try:
            with _lock:
                _sync()
        except Exception as e:  # noqa: BLE001
            _down(f"同步失敗：{e}")

    threading.Thread(target=run, daemon=True, name="voicefar-sync").start()


# ---------- 給 localvoice 用 ----------
class _Audio:
    __slots__ = ("samples", "sample_rate")


def tts(which: str, text: str, sid: int, speed: float):
    """在那台念一句。回傳跟 sherpa 一樣有 samples、sample_rate 的東西；不能用就回 None（呼叫的人用本機念）。"""
    if place() != "server" or not ensure():
        return None
    r = _call({"cmd": "tts", "which": which, "sid": sid, "speed": speed, "text": text}, timeout=4 + len(text) / 40)
    if not r or not r[0].get("ok") or not r[1]:
        return None
    a = _Audio()
    a.samples, a.sample_rate = np.frombuffer(r[1], dtype="<i2").astype(np.float32) / 32768.0, int(r[0]["sr"])
    return a


class _Obj:
    def __init__(self, d: dict) -> None:
        self.__dict__.update(d)


class Whisper:
    """給 localvoice._whisper_sync 當模型用：transcribe 改成送去那台跑。"""

    def __init__(self, name: str) -> None:
        self.name = name

    def transcribe(self, samples, language=None, **kw):
        pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
        r = _call({"cmd": "stt", "model": self.name, "name": settings.whisper_model, "language": language, "kw": kw}, pcm, timeout=25)
        if not r or not r[0].get("ok"):
            raise RuntimeError((r[0].get("err") if r else "") or "語音 server 沒回")
        segs = [_Obj({**s, "tokens": [0] * int(s["tokens"])}) for s in r[0]["segs"]]
        return segs, _Obj(r[0]["info"])


def whisper(engine: str) -> Whisper | None:
    """engine：whisper｜breeze。那台現在能跑就回傳代理；不能就 None（照舊用本機的）。"""
    if place() != "server" or not ensure() or engine not in _st["stt"]:
        return None
    return Whisper(engine)
