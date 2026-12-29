"""JARVIS 的語音在別台的顯示卡上跑：那一台執行的就是這支（voicefar.py 每次用 ssh 把它傳過去再執行）。

不開 port：從 stdin 收問題、往 stdout 回答，一問一答。stdin 關了（JARVIS 關了、ssh 斷了）或 45 分鐘沒人問就結束，顯示卡不會被佔著。
只能用標準函式庫、numpy、sherpa_onnx、faster_whisper（那台的 ~/jarvis-voice/venv），不能 import jarvis 的其他檔案。

一則訊息 = 4 位元組長度 + JSON + JSON 裡 n 個位元組的內容。指令：
  have                          → 那台現有的字典檔（大小、sha256），一樣的就不用再傳
  put  name + 內容              → 存一個字典檔（只收 FILES 裡的名字）
  load lex=[字典檔名…]          → 載入（或重新載入）語音合成的兩個聲音
  tts  which, sid, speed, text  → 16 位元的聲音
  stt  model, language, kw + 16 kHz 的 16 位元聲音 → Whisper／Breeze 的辨識結果
"""
import ctypes
import glob
import hashlib
import json
import os
import select
import site
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
KOKORO = HERE / "models" / "kokoro-multi-lang-v1_0"
FILES = ("lexicon-en-extra.txt", "lexicon-en-guessed.txt", "voices-mix.bin")
IDLE = 45 * 60
OUT = os.fdopen(os.dup(1), "wb")  # 回答走原本的 stdout
os.dup2(2, 1)  # 之後任何 print、函式庫自己印的東西都去 stderr，不會混進回答
_tts: dict = {}
_stt: dict = {}


def _read(n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        if not select.select([0], [], [], IDLE)[0]:
            sys.exit(0)  # 太久沒人問
        b = os.read(0, min(n - len(buf), 1 << 20))
        if not b:
            sys.exit(0)  # 對面關了
        buf += b
    return buf


def _send(h: dict, body: bytes = b"") -> None:
    j = json.dumps({**h, "n": len(body)}, ensure_ascii=False).encode()
    OUT.write(struct.pack("<I", len(j)) + j + body)
    OUT.flush()


def _gpu() -> str:
    """挑現在最空的那張卡（要在載入任何 CUDA 函式庫之前）。"""
    try:
        rows = subprocess.run(["nvidia-smi", "--query-gpu=index,memory.free,name", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=15).stdout.strip().splitlines()
        i, _free, name = max((r.split(", ") for r in rows), key=lambda r: int(r[1]))
        os.environ["CUDA_VISIBLE_DEVICES"] = i
        return f"{name} #{i}"
    except Exception:  # noqa: BLE001
        return ""


def _cuda_libs() -> None:
    """pip 裝的 CUDA 12 函式庫先載進來，onnxruntime 和 ctranslate2 才找得到。"""
    for pat in ("nvidia/cublas/lib/libcublasLt.so.*", "nvidia/cublas/lib/libcublas.so.*", "nvidia/cuda_runtime/lib/libcudart.so.*",
                "nvidia/curand/lib/libcurand.so.*", "nvidia/cufft/lib/libcufft.so.*", "nvidia/cudnn/lib/libcudnn*.so.*"):
        for f in [f for r in site.getsitepackages() for f in sorted(glob.glob(os.path.join(r, pat)))]:
            ctypes.CDLL(f, mode=ctypes.RTLD_GLOBAL)


def _kokoro(voices: Path, lexicons: list, fsts: tuple = ()):
    import sherpa_onnx as so

    d = KOKORO
    return so.OfflineTts(so.OfflineTtsConfig(
        model=so.OfflineTtsModelConfig(
            kokoro=so.OfflineTtsKokoroModelConfig(
                model=str(d / "model.onnx"), voices=str(voices), tokens=str(d / "tokens.txt"),
                lexicon=",".join(str(x) for x in lexicons), data_dir=str(d / "espeak-ng-data"),
                dict_dir=str(d / "dict") if (d / "dict").exists() else ""),
            num_threads=2, provider="cuda"),
        rule_fsts=",".join(str(d / f) for f in fsts if (d / f).exists()),
        max_num_sentences=1))


def load(h: dict) -> dict:
    """跟 localvoice._load 一樣的兩個聲音：en = 英式字典＋補充字典＋猜的字；mix = 中文規則＋混合聲音。"""
    t0 = time.time()
    lex = [KOKORO / "lexicon-gb-en.txt", *(HERE / n for n in h.get("lex", []) if n in FILES and (HERE / n).stat().st_size)]
    en = _kokoro(KOKORO / "voices.bin", lex)
    mix = _tts.get("mix") or _kokoro(HERE / "voices-mix.bin", [KOKORO / "lexicon-gb-en.txt", KOKORO / "lexicon-zh.txt"],
                                     ("date-zh.fst", "phone-zh.fst", "number-zh.fst"))
    for e, text, sid in ((en, "Hello.", 27), (mix, "你好。", h.get("zh_sid", 53))):
        e.generate(text, sid=sid, speed=1.0)  # 第一次要配置記憶體，不算
    t1 = time.time()
    n = len(en.generate("Good evening, sir. All systems are running and nothing needs your attention right now.", sid=27, speed=1.0).samples)
    _tts.update(en=en, mix=mix)
    check = time.time() - t1
    for name in h.get("stt") or []:  # 主人選的 Whisper／Breeze：現在就載好，第一句才不用等
        try:
            _load_stt(name, str(h.get("name") or "large-v3-turbo"))
        except Exception as e:  # noqa: BLE001  這個載不起來：不影響語音合成，辨識照舊用本機
            print(f"{name} 載不起來：{e}", file=sys.stderr)
    return {"ok": True, "sec": round(time.time() - t0, 1), "check": round(check, 3), "audio": round(n / 24000, 1), "stt": sorted(_stt)}


def tts(h: dict) -> tuple[dict, bytes]:
    import numpy as np

    a = _tts[h["which"]].generate(h["text"], sid=int(h["sid"]), speed=float(h["speed"]))
    pcm = (np.clip(np.asarray(a.samples, dtype=np.float32), -1, 1) * 32767).astype("<i2").tobytes()
    return {"ok": True, "sr": a.sample_rate}, pcm


def _load_stt(name: str, model: str) -> None:
    if name in _stt:
        return
    from faster_whisper import WhisperModel

    t0 = time.time()
    if name == "breeze":
        src = str(HERE / "models" / "breeze-asr-25-ct2")
        if not os.path.exists(src + "/model.bin"):
            return
        _stt[name] = WhisperModel(src, device="cuda", compute_type="int8_float16")
    else:  # 這裡不下載：模型要先放在 models/whisper
        _stt[name] = WhisperModel(model, device="cuda", compute_type="int8_float16", download_root=str(HERE / "models" / "whisper"), local_files_only=True)
    print(f"{name} 載入 {time.time() - t0:.1f} 秒", file=sys.stderr)


def stt(h: dict, body: bytes) -> dict:
    import numpy as np

    name = h["model"]
    if name not in _stt:
        return {"ok": False, "err": f"{name} 沒有載入"}
    kw = h.get("kw") or {}
    if isinstance(kw.get("temperature"), list):
        kw["temperature"] = tuple(kw["temperature"])
    segs, info = _stt[name].transcribe(np.frombuffer(body, dtype="<i2").astype(np.float32) / 32768.0, language=h.get("language"), **kw)
    return {"ok": True,
            "segs": [{"text": g.text, "no_speech_prob": g.no_speech_prob, "avg_logprob": g.avg_logprob,
                      "compression_ratio": g.compression_ratio, "tokens": len(g.tokens)} for g in segs],
            "info": {"language": info.language, "language_probability": info.language_probability,
                     "all_language_probs": info.all_language_probs}}


def main() -> None:
    gpu = _gpu()
    _cuda_libs()
    while True:
        h = json.loads(_read(struct.unpack("<I", _read(4))[0]))
        body = _read(int(h.get("n") or 0))
        try:
            cmd = h.get("cmd")
            if cmd == "tts":
                _send(*tts(h))
            elif cmd == "stt":
                _send(stt(h, body))
            elif cmd == "have":
                _send({"ok": True, "gpu": gpu,
                       "files": {n: [len(b), hashlib.sha256(b).hexdigest()] for n in FILES if (HERE / n).exists() for b in [(HERE / n).read_bytes()]}})
            elif cmd == "put" and h.get("name") in FILES:
                tmp = HERE / (h["name"] + ".tmp")
                tmp.write_bytes(body)
                tmp.replace(HERE / h["name"])
                if h["name"] == "voices-mix.bin":  # 聲音換了：下次 load 重建
                    _tts.pop("mix", None)
                _send({"ok": True})
            elif cmd == "load":
                _send({**load(h), "gpu": gpu})
            else:
                _send({"ok": False, "err": f"不認得的指令：{cmd}"})
        except Exception as e:  # noqa: BLE001  這一題答不出來：回錯誤，下一題照常
            _send({"ok": False, "err": f"{type(e).__name__}: {e}"[:300]})


if __name__ == "__main__":
    main()
