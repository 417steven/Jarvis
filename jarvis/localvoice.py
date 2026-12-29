"""本地語音（不用 Retell、不花錢）：在 server 上用 CPU 跑

- 聽：SenseVoice（sherpa-onnx）語音辨識，輸出轉成繁體
- 聽：SenseVoice 判斷是英文的句子，改用 Parakeet（英文專用，準很多）重新辨識；中文、中英夾雜維持 SenseVoice
- 聽（可切換，不用重啟）：辨識引擎存在 data/stt.json，操作介面圓環下方的「ASR」按鈕可以換：
  auto（SenseVoice＋Parakeet，上面那套）、sensevoice、parakeet（只懂英文）、
  whisper（faster-whisper large-v3-turbo，跑在 GPU，約 1.5 GB 顯存）。Whisper 失敗會自動退回 auto。
- 說：Kokoro v1.0（sherpa-onnx）語音合成，只有兩個聲音，不能挑：
  - 英文：bm_lewis（英式男聲，27 號）
  - 中文（整句中文，或英文句子裡夾的路名、地名、人名）：Lewis＋中文男聲的混合聲音（VOICE_ZH_BLEND），
    中文先轉簡體再念（詞典是簡體，發音比較準）

模型放在 models/（scripts/download_voice_models.sh 會下載）。第一次用到時才載入（約幾秒）。
"""
from __future__ import annotations

import asyncio
import difflib
import io
import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict
import time
import wave

import numpy as np

from . import en_text
from .config import ROOT, settings

log = logging.getLogger(__name__)

MODELS = ROOT / "models"
ASR_DIR = MODELS / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
TTS_EN_DIR = MODELS / "kokoro-multi-lang-v1_0"
ASR_EN_DIR = MODELS / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
TTS_MIX_DIR = settings.data_dir / "kokoro-v1_0-jarvis"  # v1.0 的副本，voices.bin 多一個混合聲音
MIX_SID = 53  # 混合聲音放在用不到的 53 號（原本是西班牙語的 em_santa）

VOICE_FILE = settings.data_dir / "voice.json"
_lock = threading.Lock()      # 載入模型、SenseVoice／Parakeet 辨識
_pool2 = ThreadPoolExecutor(1, thread_name_prefix="stt2")
_tl = threading.local()       # 這次辨識的信心
_tts_lock = threading.Lock()  # 語音合成：跟辨識分開，念長句時辨識不用排隊
# 語音合成固定在同一條執行緒上跑：顯示卡的 onnxruntime 每條執行緒各有一份 CUDA 環境，第一次用要多花幾百毫秒。
# 原本丟給共用的執行緒池（20 條），重啟後前幾十句都在「第一次」（2026-12-23 實測 0.7～1.8 秒，暖了之後 0.2～0.5 秒）
_tts_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tts")
_asr = None
_tts_en = None
_tts_mix = None  # 念「英文句子裡的中文名字」
_asr_en = None
_cc_s2t = None
_cc_t2s = None


def available() -> bool:
    return (ASR_DIR / "model.int8.onnx").exists() and (TTS_EN_DIR / "model.onnx").exists()


_EN_WORDS: set[str] = set()
_LEWIS_WORDS: set[str] = set()  # Lewis 用的英式字典 + 補充字典
EXTRA_LEX = settings.data_dir / "lexicon-en-extra.txt"
OOV_LEX = settings.data_dir / "lexicon-en-guessed.txt"  # 字典沒有的字（人名等）猜出來的發音，遇到新的就加一行


def _kokoro(d, so, threads: int, lexicons: tuple, zh_rules: bool = True):
    lex = ",".join(str(d / f) for f in lexicons if (d / f).exists())
    dict_dir = str(d / "dict") if (d / "dict").exists() else ""
    # 中文模型的數字／日期／電話念法規則（英文模型不用：數字由 en_text 轉成英文字）
    fsts = ",".join(str(d / f) for f in ("date-zh.fst", "phone-zh.fst", "number-zh.fst") if zh_rules and (d / f).exists())
    cfg = so.OfflineTtsConfig(
        model=so.OfflineTtsModelConfig(
            kokoro=so.OfflineTtsKokoroModelConfig(
                model=str(d / "model.onnx"), voices=str(d / "voices.bin"), tokens=str(d / "tokens.txt"),
                lexicon=lex, data_dir=str(d / "espeak-ng-data"), dict_dir=dict_dir,
            ),
            # 顯示卡上跑：一句 4 秒的話 0.25 秒念完（CPU 8 條執行緒要 1.0～1.3 秒）。CPU 這邊只剩文字處理，2 條就夠
            **({"num_threads": 2, "provider": "cuda"} if _tts_gpu else {"num_threads": threads}),
        ),
        rule_fsts=fsts,
        max_num_sentences=1,
    )
    return so.OfflineTts(cfg)


_tts_gpu = False  # 語音合成現在是不是用顯示卡（gpuvoice.py）


def _kokoro_any(d, so, threads: int, lexicons: tuple, zh_rules: bool = True):
    """顯示卡上連模型都開不起來（2026-12-24 換成 GTX 970：cuDNN 在這張舊卡上跑不動）：改用 CPU，重啟才會再試顯示卡。
    以前這裡直接丟錯，整個 _load 跟著失敗，連 CPU 的語音辨識（SenseVoice）也不能用。"""
    global _tts_gpu
    try:
        return _kokoro(d, so, threads, lexicons, zh_rules)
    except Exception as e:  # noqa: BLE001
        if not _tts_gpu:
            raise
        log.warning("語音合成在顯示卡上開不起來（%s），改用 CPU", str(e)[:160])
        _tts_gpu = False
        return _kokoro(d, so, threads, lexicons, zh_rules)


def _gen(which: str, text: str, sid: int):
    """念一句（which：en = Lewis、mix = 中文混合聲音）。呼叫時已經拿著 _tts_lock。
    顯示卡上出錯（多半是記憶體不夠）：整組換回 CPU 再念一次，之後都用 CPU，重啟才會再試顯示卡。"""
    global _tts_gpu, _tts_en, _tts_mix
    from . import voicefar

    far = voicefar.tts(which, text, sid, settings.voice_speed)  # 切到 server 而且那台開好了：在那邊的顯示卡念；不行就照舊本機
    if far is not None:
        return far
    try:
        a = (_tts_en if which == "en" else _tts_mix).generate(text, sid=sid, speed=settings.voice_speed)
        if len(a.samples) or not _tts_gpu:
            return a
        raise RuntimeError("沒有產生聲音")
    except Exception as e:  # noqa: BLE001
        if not _tts_gpu:
            raise
        log.warning("顯示卡語音合成失敗（%s），換回 CPU", str(e)[:200])
        import sherpa_onnx as so

        _tts_gpu = False
        _tts_en = _kokoro(TTS_EN_DIR, so, settings.voice_threads, _en_lexicons(), zh_rules=False)
        _tts_mix = _kokoro(_build_mix_dir(), so, settings.voice_threads, ("lexicon-gb-en.txt", "lexicon-zh.txt"))
        return (_tts_en if which == "en" else _tts_mix).generate(text, sid=sid, speed=settings.voice_speed)


_WARM_EN = ("You have two unread emails, one from the department office about the seminar and one from Alex about the robot arm calibration "
            "results, which he says look much better than last week and should be ready for the demo on Friday if nothing else breaks before then.")
_WARM_ZH = "你有两封未读的信，一封是系办公室寄来的研讨会通知，另一封是机器手臂校正结果，他说比上礼拜好很多，如果没有其他东西坏掉的话，礼拜五的展示应该来得及，另外他想问你下礼拜二下午有没有空一起看一下资料。"


def _gpu_check() -> None:
    """載好之後念一句短的量時間：太慢表示其實沒跑在顯示卡上（少函式庫時 onnxruntime 會自己退回 CPU，而且只有 2 條執行緒），換回 CPU 版設定。"""
    global _tts_gpu, _tts_en, _tts_mix
    import time

    import sherpa_onnx as so

    with _tts_lock:
        if _tts_gpu:
            _gpu_check_locked(time, so)


def _gpu_check_locked(time, so) -> None:
    global _tts_gpu, _tts_en, _tts_mix
    try:
        ms = []
        for eng, txt, sid in ((_tts_en, "Yes, sir.", settings.voice_en_sid), (_tts_mix, "好的。", MIX_SID)):
            eng.generate(txt, sid=sid, speed=1.0)  # 第一次要配置記憶體，不算
            best = 9999.0
            for _ in range(3):  # 取最快的一次：啟動時其他模型也在載入，單次會被拖慢（實測 44～223 ms；退回 CPU 2 條執行緒要 600 ms 以上）
                t0 = time.perf_counter()
                if len(eng.generate(txt, sid=sid, speed=1.0).samples) > 0:
                    best = min(best, (time.perf_counter() - t0) * 1000)
            ms.append(best)
        if max(ms) < 300:
            # 先念幾句長短不同的：顯示卡記憶體一次要到位（之後每句不用再配置，平均快約 0.1 秒）；記憶體不夠也在這裡就知道，不會講到一半才換 CPU
            for eng, txt, sid in ((_tts_en, _WARM_EN, settings.voice_en_sid), (_tts_mix, _WARM_ZH, MIX_SID)):
                for n in (len(txt), len(txt) // 2, len(txt) // 4, len(txt) // 8):
                    if not len(eng.generate(txt[:n], sid=sid, speed=settings.voice_speed).samples):
                        raise RuntimeError("預熱時沒有產生聲音")
            log.info("語音合成用顯示卡（測試句 %d／%d ms）", *ms)
            return
        log.warning("顯示卡語音合成比預期慢（測試句 %d／%d ms），換回 CPU", *ms)
    except Exception as e:  # noqa: BLE001
        log.warning("顯示卡語音合成不能用（%s），換回 CPU", str(e)[:200])
    _tts_gpu = False
    _tts_en = _kokoro(TTS_EN_DIR, so, settings.voice_threads, _en_lexicons(), zh_rules=False)
    _tts_mix = _kokoro(_build_mix_dir(), so, settings.voice_threads, ("lexicon-gb-en.txt", "lexicon-zh.txt"))


def _load_en_words() -> None:
    f = TTS_EN_DIR / "lexicon-gb-en.txt"
    if f.exists() and not _EN_WORDS:
        with open(f, encoding="utf-8") as fh:
            _EN_WORDS.update(line.split(" ", 1)[0].lower() for line in fh if line.strip())


def _fix_english_for_zh(text: str) -> str:
    """中文模型會直接跳過字典裡沒有的英文字：拆開字母和數字（server2 → server 2），
    不認識的字改成逐字母念（tmux → t m u x）。"""
    text = re.sub(r"(\d+(?:\.\d+)?)\s*[%％]", r"百分之\1", text)  # 85% → 百分之85（% 不在字典裡，會被跳過）
    text = re.sub(r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])", " ", text)

    def word(m: re.Match) -> str:
        w = m.group(0)
        if w.lower() in _EN_WORDS:
            return w
        parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", w) or [w]  # camelCase / ABCWord
        return " ".join(p if len(p) > 1 and p.lower() in _EN_WORDS else " ".join(p.upper()) for p in parts)

    return re.sub(r"[A-Za-z]+", word, text)


def _blend() -> float:
    return max(0.0, min(1.0, settings.voice_zh_blend))


def _build_mix_dir():
    """做一份 v1.0 模型的副本（其他檔案用連結），voices.bin 的 MIX_SID 換成 Lewis＋中文男聲的混合。"""
    import json
    import os

    src = TTS_EN_DIR / "voices.bin"
    meta = {"blend": _blend(), "base": settings.voice_zh_base_sid, "lewis": settings.voice_en_sid,
            "mtime": src.stat().st_mtime, "sid": MIX_SID}
    stamp = TTS_MIX_DIR / "blend.json"
    if stamp.exists() and (TTS_MIX_DIR / "voices.bin").exists():
        try:
            if json.loads(stamp.read_text()) == meta:
                return TTS_MIX_DIR
        except ValueError:
            pass
    TTS_MIX_DIR.mkdir(parents=True, exist_ok=True)
    for f in TTS_EN_DIR.iterdir():
        link = TTS_MIX_DIR / f.name
        if f.name == "voices.bin":
            continue
        if link.is_symlink() or link.exists():
            if link.is_symlink() and os.readlink(link) == str(f):
                continue
            link.unlink()
        link.symlink_to(f)
    n = MIX_SID + 1  # v1.0 有 54 個聲音（0–53）
    v = np.fromfile(src, dtype="<f4")
    v = v.reshape(n, -1).copy()
    w = _blend()
    v[MIX_SID] = w * v[settings.voice_en_sid] + (1 - w) * v[settings.voice_zh_base_sid]
    tmp = TTS_MIX_DIR / "voices.tmp"
    v.astype("<f4").tofile(tmp)
    tmp.replace(TTS_MIX_DIR / "voices.bin")
    stamp.write_text(json.dumps(meta))
    return TTS_MIX_DIR


def _load() -> None:
    global _asr, _tts_en, _tts_mix, _asr_en, _cc_s2t, _cc_t2s, _tts_gpu
    if _asr and _tts_en and _tts_mix and _cc_s2t:
        return
    import opencc

    from . import gpuvoice

    gpuvoice.setup()  # 要在 import sherpa_onnx 之前
    import sherpa_onnx as so

    threads = settings.voice_threads
    fresh_tts = _tts_en is None and _tts_mix is None
    if fresh_tts:
        _tts_gpu = gpuvoice.ready(so)
    if _asr is None:
        _asr = so.OfflineRecognizer.from_sense_voice(
            model=str(ASR_DIR / "model.int8.onnx"), tokens=str(ASR_DIR / "tokens.txt"),
            num_threads=threads, language="auto", use_itn=True,
        )
    if _tts_en is None:
        gb = TTS_EN_DIR / "lexicon-gb-en.txt"
        extra = en_text.build_extra_lexicon(gb, EXTRA_LEX)
        en_text.prune_guessed(OOV_LEX, gb, extra)
        _tts_en = _kokoro_any(TTS_EN_DIR, so, threads, _en_lexicons(), zh_rules=False)
        _LEWIS_WORDS.update(en_text.load_words(*_en_lexicons()))
    if _asr_en is None and (ASR_EN_DIR / "encoder.int8.onnx").exists():
        try:
            _asr_en = so.OfflineRecognizer.from_transducer(
                encoder=str(ASR_EN_DIR / "encoder.int8.onnx"), decoder=str(ASR_EN_DIR / "decoder.int8.onnx"),
                joiner=str(ASR_EN_DIR / "joiner.int8.onnx"), tokens=str(ASR_EN_DIR / "tokens.txt"),
                num_threads=threads, model_type="nemo_transducer",
            )
        except Exception:  # noqa: BLE001
            log.exception("英文辨識模型（Parakeet）載入失敗，英文也用 SenseVoice")
    if _tts_mix is None:
        _tts_mix = _kokoro_any(_build_mix_dir(), so, threads, ("lexicon-gb-en.txt", "lexicon-zh.txt"))
        _load_en_words()
    if fresh_tts and _tts_gpu:
        _tts_pool.submit(_gpu_check)  # 在合成用的那條執行緒上測速、預熱；不等它（這裡拿著 _lock，等的話會跟排隊中的合成互卡）
    _cc_s2t = _cc_s2t or opencc.OpenCC("s2twp")
    _cc_t2s = _cc_t2s or opencc.OpenCC("t2s")
    _free_ram()
    log.info("本地語音模型已載入（英文 Lewis、中文 Lewis %.0f%% 混合聲音；英文辨識 %s）",
             100 * _blend(), "Parakeet" if _asr_en else "SenseVoice")


# ---------- 語音辨識引擎（可在操作介面切換，不用重啟） ----------
STT_FILE = settings.data_dir / "stt.json"
ENGINES = {
    "auto": "SenseVoice＋Parakeet（CPU；英文句子改用 Parakeet）",
    "sensevoice": "SenseVoice（CPU；中英日韓粵）",
    "parakeet": "Parakeet（CPU；只懂英文）",
    "whisper": "Whisper large-v3-turbo（GPU；中英夾雜）",
    "breeze": "Breeze-ASR-25（GPU；台灣華語、中英夾雜，比 turbo 慢）",
}
WHISPER_DIR = MODELS / "whisper"
BREEZE_DIR = MODELS / "breeze-asr-25-ct2"   # MediaTek Breeze-ASR-25（Whisper large-v2 微調），自己從官方權重轉成 CTranslate2
_breeze = None
_wlock = threading.Lock()
_whisper = None
_whisper_err = ""
_whisper_loading = False


_card: str | None = None  # 這張顯示卡為什麼跑不動 Whisper／Breeze（跑得動是空字串；None：還沒查）


def _card_err() -> str:
    """設定是用顯示卡跑 Whisper，但這張卡不行：回傳原因。只查一次，換了卡要重啟。
    GTX 970 這種舊卡不支援半精度，只剩 float32：large 模型 4 GB 放不下；改在 CPU 跑一句 6 秒的話要 10 秒（2026-12-25 實測），不能用來對話。"""
    global _card
    if _card is None:
        _card = ""
        if settings.whisper_device == "cuda":
            try:
                _preload_cuda_libs()
                import ctranslate2

                if "int8_float16" not in ctranslate2.get_supported_compute_types("cuda"):
                    _card = "這張顯示卡不支援半精度運算，跑不動"
            except Exception as e:  # noqa: BLE001  沒有顯示卡、驅動或函式庫有問題
                _card = f"顯示卡不能用（{str(e)[:120]}）"
            if _card:
                log.warning("Whisper／Breeze：%s，語音辨識改用 SenseVoice＋Parakeet（CPU）", _card)
    return _card


def stt_engine() -> str:
    from .storage import read_json

    e = (read_json(STT_FILE, {}) or {}).get("engine") or settings.stt_engine
    if e in ("whisper", "breeze") and _card_err() and not _far(e):
        return "auto"  # 選的引擎留著不改：換回跑得動的顯示卡、或切到 server 的顯示卡，就照原本選的
    return e if e in ENGINES else "auto"


def _far(e: str):
    """Whisper／Breeze 現在能不能在別台的顯示卡上跑（voicefar）：能就回傳代理的模型，不能回 None。"""
    from . import voicefar

    return voicefar.whisper(e)


def _engine_ok(e: str) -> tuple[bool, str]:
    if e in ("whisper", "breeze") and _far(e):
        return True, ""
    if e in ("auto", "sensevoice"):
        return (ASR_DIR / "model.int8.onnx").exists(), "SenseVoice 模型不在 models/"
    if e == "parakeet":
        return (ASR_EN_DIR / "encoder.int8.onnx").exists(), "Parakeet 模型不在 models/"
    if e == "whisper":
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            return False, "沒有安裝 faster-whisper"
        return not (_whisper_err or _card_err()), _card_err() or _whisper_err
    if e == "breeze":
        return (BREEZE_DIR / "model.bin").exists() and not (_whisper_err or _card_err()), _card_err() or _whisper_err or "Breeze 模型不在 models/breeze-asr-25-ct2"
    return False, "尚未安裝"


def stt_status() -> dict:
    cur = stt_engine()
    out = []
    for k, label in ENGINES.items():
        ok, why = _engine_ok(k)
        loaded = {"whisper": _whisper is not None, "breeze": _breeze is not None, "parakeet": _asr_en is not None}.get(k, _asr is not None)
        out.append({"id": k, "label": label, "available": ok, "why": "" if ok else why, "loaded": loaded,
                    "loading": k == "whisper" and _whisper_loading})
    return {"engine": cur, "engines": out}


def set_stt_engine(e: str) -> dict:
    """換辨識引擎（下一句就生效）。Whisper 第一次選會在背景載入（約 10–60 秒，第一次要下載約 1.6 GB）。"""
    global _whisper_err
    from .storage import write_json

    if e not in ENGINES:
        raise ValueError(f"沒有這個引擎：{e}")
    if e in ("whisper", "breeze"):
        _whisper_err = ""  # 重新選就再試一次
    ok, why = _engine_ok(e)
    if not ok:
        raise ValueError(f"{ENGINES[e]} 不能用：{why}")
    write_json(STT_FILE, {"engine": e})
    log.info("語音辨識引擎換成 %s", e)
    local = not _card_err()  # 本機的卡跑不動（這時是 server 的顯示卡在跑）：不要載本機的，載了只會失敗
    if e in ("whisper", "breeze") and _whisper is None and local:
        threading.Thread(target=_load_whisper_safe, name="whisper-load", daemon=True).start()
    global _breeze
    if e == "breeze" and _breeze is None and local:
        threading.Thread(target=_load_breeze, name="breeze-load", daemon=True).start()
    elif e != "breeze":
        _breeze = None  # 不用了就放掉 GPU 記憶體
    from . import voicefar

    voicefar.resync()  # 語音 server 開著的話，那邊也換成這個引擎
    return stt_status()


def _preload_cuda_libs() -> None:
    """pip 裝的 CUDA 函式庫（nvidia-cublas-cu12、nvidia-cudnn-cu12）不在系統路徑：先用 ctypes 載入，CTranslate2 才找得到。"""
    import ctypes
    import glob
    import os
    import site

    for sp in site.getsitepackages():
        for pat in ("nvidia/cublas/lib/libcublasLt.so.*", "nvidia/cublas/lib/libcublas.so.*", "nvidia/cudnn/lib/libcudnn*.so.*"):
            for f in sorted(glob.glob(os.path.join(sp, pat))):
                try:
                    ctypes.CDLL(f, mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    pass


def _free_ram() -> None:
    """模型載入時的暫存用完了，glibc 不會自己還給系統：載一個 Whisper turbo 就多佔 1.4 GB（2026-12-24 實測）。叫它還。"""
    import ctypes

    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):  # 不是 glibc（macOS、musl）
        pass


def _load_whisper():
    global _whisper
    with _wlock:
        if _whisper is None:
            from faster_whisper import WhisperModel

            dev = settings.whisper_device
            if dev == "cuda":
                _preload_cuda_libs()
            t0 = time.monotonic()
            _whisper = WhisperModel(settings.whisper_model, device=dev,
                                    compute_type="int8_float16" if dev == "cuda" else "int8",
                                    download_root=str(WHISPER_DIR))
            _free_ram()
            log.info("Whisper（%s，%s）已載入，%.1f 秒", settings.whisper_model, dev, time.monotonic() - t0)
    return _whisper


def _load_breeze():
    global _breeze
    with _wlock:
        if _breeze is None:
            from faster_whisper import WhisperModel

            dev = settings.whisper_device
            if dev == "cuda":
                _preload_cuda_libs()
            t0 = time.monotonic()
            _breeze = WhisperModel(str(BREEZE_DIR), device=dev, compute_type="int8_float16" if dev == "cuda" else "int8")
            _free_ram()
            log.info("Breeze-ASR-25（%s）已載入，%.1f 秒", dev, time.monotonic() - t0)
    return _breeze


def _load_whisper_safe() -> None:
    global _whisper_err, _whisper_loading
    _whisper_loading = True
    try:
        _load_whisper()
    except Exception as e:  # noqa: BLE001
        _whisper_err = str(e)[:300]
        log.exception("Whisper 載入失敗，語音辨識改用 SenseVoice")
    finally:
        _whisper_loading = False


# Whisper 在沒人講話、只有雜音時會「幻覺」出訓練資料裡常見的字幕句（作詞作曲、謝謝觀看…）：看到就丟掉
# 只認整句就是字幕腔的短句：主人自己講「訂閱制」「字幕」這類詞的正常長句不能丟（2026-12-16 曾把整句問題丟掉）
_HALLUC = re.compile(
    r"作詞|作曲|編曲|字幕(由|提供|製作|組)|(請|歡迎)?(點贊|點讚|訂閱|關注|轉發|打賞).{0,6}(頻道|點贊|點讚|訂閱|轉發|打賞|支持)|"
    r"謝謝(大家)?(收看|觀看)|感謝(收看|觀看)|請不吝|明鏡|獨播劇場|"
    r"thank(s| you) for watching|subscribe|amara\.org|subtitles? by", re.I)
_HALLUC_MAXLEN = 24  # 比這長的片段就算有關鍵字也當成真的在講話


def _looks_hallucinated(g) -> bool:
    t = g.text.strip()
    if _HALLUC.search(t) and len(t) <= _HALLUC_MAXLEN:
        return True
    # 壓縮率高＝一直重複；但要真的看得到重複（同一段 4 字以上出現 3 次），免得把長句誤殺
    if g.compression_ratio > 2.4 and re.search(r"(.{4,}?)(?:.*?\1){2,}", t):
        return True
    return False


def _whisper_sync(samples: np.ndarray, fast: bool = False, wake: bool = False, model=None) -> str:
    m = model or _load_whisper()
    with _wlock:  # 同一個模型不要同時跑兩句
        kw = dict(
            beam_size=3, condition_on_previous_text=False,
            # fast（喚醒偵測）：聽不清楚也不換溫度重算；一般句子最多重算一次（原本最多 6 次，偶爾一句要等好幾秒）
            temperature=0.0 if fast else (0.0, 0.4),
            # 內建的 Silero VAD 先把沒人講話的部分切掉：整段都是雜音就不會送進模型，也就不會幻覺
            vad_filter=True, vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 300},
            initial_prompt=("Jarvis. " if wake else "") + "以下是繁體中文的對話，中間可能夾雜 English，例如 GPU、server、meeting。",
            # wake（待命中）：提示 Whisper 這裡很可能是「Jarvis」。用主人有音樂時的 48 段錄音測，31→46 段聽得出來；只有音樂的段落仍是 0 誤判
            **({"hotwords": "Jarvis"} if wake else {}),
        )
        # 語言由辨識的那一次編碼順便判斷（原本先另外判斷一次，同一段音訊多編碼一次，實測每句多約 0.1 秒）
        segs, info = m.transcribe(samples, language=None, **kw)
        if not wake:  # 主人只講中文或英文：只在這兩種裡選，免得被判成越南文／俄文而聽成亂碼。判的跟規則不一樣才重跑（少見）
            p = dict(info.all_language_probs or [])
            lang = "en" if p.get("en", 0) > p.get("zh", 0) + p.get("yue", 0) else "zh"
            if p and info.language != lang:
                segs, info = m.transcribe(samples, language=lang, **kw)
        parts, lp, nt = [], 0.0, 0
        for g in segs:
            if g.no_speech_prob > 0.5 and g.avg_logprob < -0.7:  # 模型自己也覺得這段不像有人講話
                continue
            if _looks_hallucinated(g):  # 一直重複同一句，或典型的字幕幻覺短句
                log.info("Whisper 丟掉疑似幻覺的片段：%r", g.text[:60])
                continue
            parts.append(g.text)
            lp += g.avg_logprob * max(1, len(g.tokens))
            nt += max(1, len(g.tokens))
    text = "".join(parts).strip()
    _tl.conf = lp / nt if nt else None
    if info.language not in ("zh", "en", "ja", "ko", "yue"):
        log.info("Whisper 判斷語言 %s（%.2f）：%r", info.language, info.language_probability, text[:60])
    return text


# SenseVoice 會輸出 <|zh|><|NEUTRAL|> 這類標籤
_TAG = re.compile(r"<\|[^|]*\|>")


def _stt_sync(pcm16: bytes, sample_rate: int, fast: bool = False, wake: bool = False) -> str:
    global _whisper_err
    eng = stt_engine()
    far = _far(eng) if eng in ("whisper", "breeze") and not wake else None  # 喚醒偵測一直在聽，不送去 server
    # Breeze 比較慢：喚醒偵測仍用 SenseVoice。本機的卡跑不動、server 又剛好不能用：這句也用 SenseVoice
    if far or (eng == "whisper" or eng == "breeze" and not wake) and not (_whisper_err or _card_err()):
        samples = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
        if sample_rate != 16000:  # Whisper 要 16 kHz
            n = int(len(samples) * 16000 / sample_rate)
            samples = np.interp(np.linspace(0, len(samples) - 1, n), np.arange(len(samples)), samples).astype(np.float32)
        try:
            text = _whisper_sync(samples, fast, wake, far or (_load_breeze() if eng == "breeze" else None))
            if not _cc_s2t:  # 已載入就不要拿 _lock：不然辨識結果要排在語音合成後面（念長句時會卡好幾秒）
                with _lock:
                    _load()
            return _cc_s2t.convert(text)
        except Exception as e:  # noqa: BLE001  GPU 出問題：這句改用 SenseVoice，之後也先不用 Whisper（重新選一次會再試）
            if far:  # 是 server 那邊的問題：只有這句用 SenseVoice，那台好了就接回去
                log.warning("語音 server 的辨識沒成功（%s），這句用本機的 SenseVoice", str(e)[:120])
            else:
                _whisper_err = str(e)[:300]
                log.exception("Whisper 辨識失敗，改用 SenseVoice")
    with _lock:
        _load()
        samples = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
        if eng == "parakeet" and _asr_en is not None:
            st = _asr_en.create_stream()
            st.accept_waveform(sample_rate, samples)
            _asr_en.decode_stream(st)
            return st.result.text.strip()
        st = _asr.create_stream()
        st.accept_waveform(sample_rate, samples)
        _asr.decode_stream(st)
        text = _TAG.sub("", st.result.text).strip()
        # SenseVoice 聽出是英文 → 用英文專用的 Parakeet 再辨識一次（SenseVoice 的英文常掉字、聽錯）
        if eng != "sensevoice" and _asr_en is not None and "en" in (getattr(st.result, "lang", "") or "") and len(samples) >= sample_rate * 0.3:
            try:
                st2 = _asr_en.create_stream()
                st2.accept_waveform(sample_rate, samples)
                _asr_en.decode_stream(st2)
                en = st2.result.text.strip()
                if re.search(r"[A-Za-z]", en):
                    return en
            except Exception:  # noqa: BLE001
                log.exception("Parakeet 辨識失敗，用 SenseVoice 的結果")
    return _cc_s2t.convert(text)


def speakable(md: str) -> str:
    """把 markdown 回覆整理成適合念的文字。"""
    t = re.sub(r"```.*?```", "（程式碼略）", md, flags=re.S)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"https?://\S+", "（連結）", t)
    t = re.sub(r"^\s*\|?[-:| ]+\|[-:| ]*$", "", t, flags=re.M)
    t = re.sub(r"^[ \t]*\|[ \t]*|[ \t]*\|[ \t]*$", "", t, flags=re.M)
    t = t.replace("|", "，")
    t = re.sub(r"^#+\s*", "", t, flags=re.M)
    t = re.sub(r"^\s*\d{1,2}[.)]\s+", "", t, flags=re.M)  # 編號清單的「1.」不念
    t = re.sub(r"^\s*[-*>]\s+", "", t, flags=re.M)
    t = re.sub(r"(?<=[A-Za-z0-9])_(?=[A-Za-z0-9])", " ", t)  # eval_policy → eval policy（以前黏成一個字）
    t = re.sub(r"[*_~]", "", t)
    t = ID_RE.sub("", t)  # session 代號不念
    return re.sub(r"\n{2,}", "。\n", t).strip()


ID_RE = re.compile(r"\b(?:[0-9a-f]{8}-[0-9a-f-]{20,}|(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,})\b", re.I)


def clip(t: str, n: int) -> str:
    """最多 n 個字，英文不從字中間切。"""
    if len(t) <= n:
        return t
    m = re.search(r"\s\S*$", t[:n + 1])
    return t[:m.start()] if m and m.start() > n * 0.6 else t[:n]


def _pieces(s: str, n: int = 160) -> list[str]:
    out = []
    while len(s) > n:
        head = clip(s, n)
        out.append(head)
        s = s[len(head):].lstrip()
    return out + [s] if s else out


_CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


def is_english(text: str) -> bool:
    """整句沒有中文字、而且有英文單字 → 用英文聲音。夾幾個英文字的中文句子還是用中文聲音，不在句中換人。"""
    return not _CJK.search(text) and len(re.findall(r"[A-Za-z]", text)) >= 3


_SPEAKABLE = re.compile(r"[A-Za-z0-9\u3400-\u9fff]")


def _en_lexicons() -> tuple:
    """Lewis 用的字典。注意：空的字典檔會讓 sherpa 整套字典失效（每個字都被跳過），所以空檔不能放進來。"""
    files = [TTS_EN_DIR / "lexicon-gb-en.txt", EXTRA_LEX]
    if OOV_LEX.exists() and OOV_LEX.stat().st_size > 0:
        files.append(OOV_LEX)
    return tuple(f for f in files if f.exists() and f.stat().st_size > 0)


_learning = threading.Lock()


def _learn_later(new: dict[str, str]) -> None:
    """背景把新字加進字典、載好新的 Lewis 再換上去（載入要 5～9 秒，通話中不能讓主人等）。"""
    def run() -> None:
        global _tts_en
        with _learning:
            add = {w: ph for w, ph in new.items() if w not in _LEWIS_WORDS}
            if not add:
                return
            try:
                import sherpa_onnx as so

                with open(OOV_LEX, "a", encoding="utf-8") as fh:
                    fh.writelines(f"{w} {ph}\n" for w, ph in add.items())
                eng = _kokoro(TTS_EN_DIR, so, settings.voice_threads, _en_lexicons(), zh_rules=False)
                with _tts_lock:
                    _tts_en = eng
                    _LEWIS_WORDS.update(add)
                from . import voicefar

                voicefar.resync()  # 那台的字典也要有這些字
                log.info("背景新增 %d 個字的發音：%s", len(add), ", ".join(add))
            except Exception:  # noqa: BLE001
                log.exception("背景加入新字發音失敗")
    threading.Thread(target=run, daemon=True, name="lexicon").start()


def _lewis_text(text: str) -> str:
    """整理成 Lewis 念得出來的英文。遇到字典沒有的字（人名、外來語）：這次逐字母念，背景猜發音、加進字典（每個新字一次）。"""
    guessed: dict[str, str] = {}
    en = en_text.normalize(text, _LEWIS_WORDS, guessed)
    new = {w: ph for w, ph in guessed.items() if w not in _LEWIS_WORDS}
    if new:  # 這次先逐字母念，背景再學：重新載入要 5～9 秒，期間所有語音都會卡住（2026-12-21 一句 10 個字等了 8 秒）
        _learn_later(new)
        return en_text.normalize(text, _LEWIS_WORDS)
    return en


def _use_lewis(text: str) -> bool:
    """沒有中文字的片段：英文模式一律給 Lewis（數字、符號也是）；中文模式要有英文單字才給 Lewis。"""
    if _CJK.search(text):
        return False
    from .speech import speech_lang

    return is_english(text) or speech_lang() == "en"


def _silence(sr: int = 24000, sec: float = 0.15) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"\0\0" * int(sr * sec))
    return buf.getvalue()


def _tts_sync(text: str, en_sid: int | None = None, zh_sid: int | None = None) -> bytes:
    en_sid = settings.voice_en_sid if en_sid is None else en_sid
    zh_sid = MIX_SID if zh_sid is None else zh_sid
    if not _SPEAKABLE.search(text or ""):  # 只有標點符號：不念
        return _silence()
    if not (_tts_en and _tts_mix and _cc_t2s):
        with _lock:
            _load()
    with _tts_lock:
        if en_text.is_english_matrix(text):
            return _wav(_mixed_samples(text, en_sid, zh_sid), 24000)
        if _use_lewis(text):
            en = _lewis_text(text)
            if not _SPEAKABLE.search(en):
                return _silence()
            audio = _gen("en", en, en_sid)
        else:
            zh = _fix_english_for_zh(_cc_t2s.convert(text))
            audio = _gen("mix", zh, zh_sid)
    return _wav(np.asarray(audio.samples, dtype=np.float32), audio.sample_rate)


def _wav(samples: np.ndarray, sr: int) -> bytes:
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm)
    return buf.getvalue()


def _trim(x: np.ndarray, sr: int, keep: float = 0.03) -> np.ndarray:
    """去掉片段頭尾的空白（各留 30ms），接起來才不會一頓一頓。"""
    loud = np.flatnonzero(np.abs(x) > 0.01)
    if not len(loud):
        return x[:0]
    k = int(sr * keep)
    return x[max(0, loud[0] - k): loud[-1] + k]


def _mixed_samples(text: str, en_sid: int, zh_sid: int) -> np.ndarray:
    """英文句子夾中文名字：英文給 Lewis，中文名字用混合聲音以中文發音念，再接起來。呼叫時已經拿著 _lock。"""
    sr, out = 24000, []
    for kind, seg in en_text.split_mixed(text):
        if kind == "zh":
            a = _gen("mix", _cc_t2s.convert(seg), zh_sid)
        else:
            en = _lewis_text(seg)
            if not _SPEAKABLE.search(en):
                continue
            a = _gen("en", en, en_sid)
        x = _trim(np.asarray(a.samples, dtype=np.float32), a.sample_rate)
        if len(x):
            sr = a.sample_rate
            fade = min(int(sr * 0.008), len(x) // 2)  # 8ms 淡入淡出，避免接縫有喀聲
            if fade:
                ramp = np.linspace(0, 1, fade, dtype=np.float32)
                x = x.copy()
                x[:fade] *= ramp
                x[-fade:] *= ramp[::-1]
            out += [x, np.zeros(int(sr * 0.06), dtype=np.float32)]
    return np.concatenate(out) if out else np.zeros(int(sr * 0.15), dtype=np.float32)


async def stt(pcm16: bytes, sample_rate: int = 16000) -> str:
    return await asyncio.to_thread(_stt_checked, pcm16, sample_rate)


# ---------- 聽得準不準：同時用 SenseVoice 再聽一次，信心低或兩邊聽的差太多就算沒把握，兩個版本一起給大腦判斷 ----------
# 2026-12-20 用 40 段合成語音加雜音測：聽錯的 17 段抓到 11 段，聽對的 23 段誤報 6 段
UNSURE, DIFFER = -0.5, 0.25
_heard: list[tuple[float, str, float, str]] = []  # (時間, 聽到的, 信心, 另一個引擎聽到的)；只留沒把握的


def _plain(s: str) -> str:
    return re.sub(r"[\W_]+", "", s or "").lower()


def _differ(a: str, b: str) -> float:
    if not b:
        return 0.0
    f = lambda s: _plain(_cc_t2s.convert(s) if _cc_t2s else s)  # noqa: E731  繁簡不同不算
    d = 1 - difflib.SequenceMatcher(None, f(a), f(b)).ratio()
    return d if _CJK.search(a) else d / 2  # SenseVoice 的英文本來就比較差


def _second(pcm16: bytes, sample_rate: int) -> str:
    try:
        return _sense_sync(pcm16, sample_rate)
    except Exception:  # noqa: BLE001
        log.exception("SenseVoice 重聽失敗")
        return ""


def _stt_checked(pcm16: bytes, sample_rate: int) -> str:
    _tl.conf = None
    other = _pool2.submit(_second, pcm16, sample_rate) if stt_engine() in ("whisper", "breeze") and _asr else None
    text = _stt_sync(pcm16, sample_rate)
    conf = _tl.conf
    if text and conf is not None and other:
        try:
            alt = other.result(timeout=0.5)  # 跟 Whisper 同時開始，這時多半早就好了；沒好就不等
        except Exception:  # noqa: BLE001
            alt = ""
        d = _differ(text, alt)
        bad = conf < UNSURE or d > DIFFER
        if bad:
            _heard.append((time.time(), text, conf, alt))
            del _heard[:-8]
        log.info("辨識信心 %.2f，兩個引擎差異 %.2f%s", conf, d, "（沒把握）" if bad else "")
    return text


def unsure(said: str) -> str:
    """主人這句話如果是剛才沒把握的辨識結果，回傳要附給大腦的說明；不是就回空字串。"""
    p = _plain(said)
    for t, text, _, alt in reversed(_heard):
        q = _plain(text)
        if p and time.time() - t < 180 and q and (p in q or q in p):
            other = f"另一個辨識引擎聽成：「{alt[:200]}」。" if alt and _plain(alt) != q else ""
            return f"（語音辨識對這句沒把握，可能有字聽錯。{other}）\n"
    return ""


# ---------- 喚醒詞偵測（待命中，只看是不是在叫 Jarvis） ----------
# 跟介面上的 WAKE 一致（多收了 SenseVoice／Whisper 常見的錯聽：贾威斯、價為死…）
WAKE_RE = re.compile(
    # 主人實際錄音（有音樂）常被聽成 Darvis、Dvis、Tvis、Cvis、Chavis、Charvis、Sharvis：一起收
    r"(?:^|[^a-z])(?:hey|ok(?:ay)?|hi)?[\s,，.]*((?:[jgdtc]|ch|sh|zh)[aeo]?[rl]{0,2}[vb]i[sc]e?)(?![a-z])"
    r"|[加佳嘉假甲家查渣賈贾價价][維为维微威衛為偉伟][斯絲丝司思死士]", re.I)


def _sense_sync(pcm16: bytes, sample_rate: int) -> str:
    with _lock:
        _load()
        st = _asr.create_stream()
        st.accept_waveform(sample_rate, np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0)
        _asr.decode_stream(st)
        return _cc_s2t.convert(_TAG.sub("", st.result.text).strip())


def _wake_rest(text: str) -> str | None:
    m = WAKE_RE.search(text[:28])
    return None if not m else re.sub(r"^[\s,，.。!！?？:：]+", "", text[m.end():])


_PROMPT_ECHO = re.compile(r"繁體|中文字|夾雜|English|GPU|server|meeting|對話", re.I)


def _wake_main(pcm16: bytes, sample_rate: int) -> tuple[str, str]:
    """選 Breeze 時，喚醒偵測照樣用 Whisper turbo：主人有音樂時的 48 段錄音，沒有它只聽得出 39 段，有它 46 段。"""
    if stt_engine() == "breeze":
        if _whisper is not None:
            try:
                samples = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
                if sample_rate != 16000:
                    n = int(len(samples) * 16000 / sample_rate)
                    samples = np.interp(np.linspace(0, len(samples) - 1, n), np.arange(len(samples)), samples).astype(np.float32)
                return _cc_s2t.convert(_whisper_sync(samples, True, True, _whisper)), "whisper"
            except Exception:  # noqa: BLE001
                log.exception("Whisper 喚醒偵測失敗，這次用 SenseVoice")
        return _stt_sync(pcm16, sample_rate, fast=True, wake=True), "sensevoice"
    return _stt_sync(pcm16, sample_rate, fast=True, wake=True), stt_engine()


def _wake_sync(pcm16: bytes, sample_rate: int) -> tuple[str, str]:
    """先用 SenseVoice（CPU 約 50 ms）：只喊了名字就馬上回；後面還有話、或沒聽到名字，再用目前選的引擎聽一次。
    兩個任一個聽到名字就算（小聲、遠一點時兩個常常只有一個聽得出來）。回傳 (文字, 用了哪個)。"""
    try:
        sv = _sense_sync(pcm16, sample_rate)
    except Exception:  # noqa: BLE001
        log.exception("SenseVoice 喚醒偵測失敗")
        sv = ""
    rest = _wake_rest(sv)
    if rest is not None and len(re.sub(r"[\W_]+", "", rest)) < 2:
        return sv, "sensevoice"
    if stt_engine() in ("sensevoice", "auto") and rest is None:
        return sv, "sensevoice"
    main, used = _wake_main(pcm16, sample_rate)
    r = _wake_rest(main)
    if r is not None:
        if _PROMPT_ECHO.search(r):  # 提示詞被當成內容唸出來（例如「Jarvis 或是繁體中文字」）：只留名字
            main = main[: len(main) - len(r)].rstrip(" ,，")
        return main, used
    if rest is not None:  # 主引擎沒聽出名字，但 SenseVoice 有
        return sv, "sensevoice"
    return main, used


async def wake_stt(pcm16: bytes, sample_rate: int = 16000) -> tuple[str, str]:
    return await asyncio.to_thread(_wake_sync, pcm16, sample_rate)


# ---------- 聲音選擇：Jarvis（Claude 回答）和 Rebekah（Gemini 回答）各自一組英文／中文聲音，存在 data/voice_prefs.json ----------
VOICE_NAMES = ("af_alloy af_aoede af_bella af_heart af_jessica af_kore af_nicole af_nova af_river af_sarah af_sky "
               "am_adam am_echo am_eric am_fenrir am_liam am_michael am_onyx am_puck am_santa "
               "bf_alice bf_emma bf_isabella bf_lily bm_daniel bm_fable bm_george bm_lewis").split()
ZH_VOICES = {45: "zf_xiaobei", 46: "zf_xiaoni", 47: "zf_xiaoxiao", 48: "zf_xiaoyi",
             49: "zm_yunjian", 50: "zm_yunxi", 51: "zm_yunxia", 52: "zm_yunyang", MIX_SID: "jarvis_mix"}
VOICE_PREFS = settings.data_dir / "voice_prefs.json"
EDGE_VOICES = {"": "Kokoro（本地）", "zh-CN-XiaoxiaoNeural": "Edge 曉曉（大陸女）", "zh-TW-HsiaoChenNeural": "Edge 曉臻（台灣女）", "zh-TW-HsiaoYuNeural": "Edge 曉雨（台灣女）",
               "zh-TW-YunJheNeural": "Edge 雲哲（台灣男，偶爾不穩）", "zh-CN-YunxiNeural": "Edge 雲希（大陸男）",
               "zh-CN-YunjianNeural": "Edge 雲健（大陸男）"}


async def _edge(text: str, voice: str) -> bytes:
    """微軟 Edge 線上語音（mp3）。4 秒內沒拿到就丟例外，呼叫的人改用 Kokoro。"""
    import edge_tts

    async def run() -> bytes:
        b = bytearray()
        async for c in edge_tts.Communicate(text, voice).stream():
            if c["type"] == "audio":
                b += c["data"]
        if not b:
            raise RuntimeError("edge 沒有聲音")
        return bytes(b)
    return await asyncio.wait_for(run(), timeout=4)


def voice_prefs() -> dict:
    d = {"jarvis": {"en": settings.voice_en_sid, "zh": MIX_SID, "edge": ""},
         "rebekah": {"en": 21, "zh": 47, "edge": "zh-TW-HsiaoChenNeural"}}
    try:
        for k, v in json.loads(VOICE_PREFS.read_text(encoding="utf-8")).items():
            if k in d:
                d[k].update({x: int(v[x]) for x in ("en", "zh") if x in v})
                if v.get("edge", None) in EDGE_VOICES:
                    d[k]["edge"] = v["edge"]
    except (OSError, ValueError, TypeError):
        pass
    return d


def voice_options() -> dict:
    return {"prefs": voice_prefs(), "en": [{"sid": i, "name": n} for i, n in enumerate(VOICE_NAMES)],
            "zh": [{"sid": i, "name": n} for i, n in ZH_VOICES.items()],
            "edge": [{"id": k, "name": n} for k, n in EDGE_VOICES.items()]}


def set_voice(who: str, en: int, zh: int, edge: str = "") -> dict:
    if who not in ("jarvis", "rebekah") or not 0 <= en < len(VOICE_NAMES) or zh not in ZH_VOICES or edge not in EDGE_VOICES:
        raise ValueError("聲音設定不對")
    d = voice_prefs()
    d[who] = {"en": en, "zh": zh, "edge": edge}
    VOICE_PREFS.write_text(json.dumps(d), encoding="utf-8")
    return d


LOUD_TARGET = 0.085  # 講話部分的 RMS（實測 Jarvis Kokoro ≈ 0.075–0.086；Edge／Rebekah ≈ 0.12–0.14，會被調小）


def _level(data: bytes) -> bytes:
    """不同聲音、不同引擎的音量拉到一樣大。MP3 先用 ffmpeg 解成 WAV。失敗就原樣回傳。"""
    try:
        if data[:4] == b"RIFF":
            with wave.open(io.BytesIO(data)) as w:
                sr, ch, raw = w.getframerate(), w.getnchannels(), w.readframes(w.getnframes())
        else:
            import subprocess

            raw = subprocess.run(["ffmpeg", "-v", "quiet", "-i", "-", "-f", "s16le", "-ac", "1", "-ar", "24000", "-"],
                                 input=data, capture_output=True, timeout=20).stdout
            sr, ch = 24000, 1
            if not raw:
                return data
        x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        voiced = x[np.abs(x) > 0.01]
        if len(voiced) < 100:
            return data
        g = float(np.clip(LOUD_TARGET / np.sqrt(np.mean(voiced ** 2)), 0.4, 2.0))
        peak = float(np.max(np.abs(x))) or 1.0
        g = min(g, 0.97 / peak)  # 不要破音
        if abs(g - 1) < 0.05 and data[:4] == b"RIFF":
            return data
        y = (np.clip(x * g, -1, 1) * 32767).astype("<i2")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(ch)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(y.tobytes())
        return buf.getvalue()
    except Exception as e:  # noqa: BLE001
        log.info("音量調整失敗，用原音：%s", e)
        return data


_done: OrderedDict[tuple, bytes] = OrderedDict()  # 最近合成過的句子
_doing: dict[tuple, asyncio.Task] = {}


async def tts(text: str, who: str = "", en: int | None = None, zh: int | None = None, edge: str | None = None) -> bytes:
    """回傳 WAV（音量已統一）。edge=None：照 who 的設定；""：強制 Kokoro。"""
    if who in ("jarvis", "rebekah"):
        p = voice_prefs()[who]
        en, zh, edge = p["en"] if en is None else en, p["zh"] if zh is None else zh, p.get("edge", "") if edge is None else edge
    key = (text, en, zh, edge)
    if key in _done:
        _done.move_to_end(key)
        return _done[key]
    t = _doing.get(key)
    if t is None:  # 同一句正在合成（預先合成的）就等它，不重做；呼叫的人斷線也會做完
        async def make() -> bytes:
            t0 = time.perf_counter()
            try:
                data = await asyncio.to_thread(_level, await _tts_raw(text, "", en, zh, edge))
                _done[key] = data
                while len(_done) > 80:
                    _done.popitem(last=False)
                log.info("合成 %.2f 秒（%d 字）", time.perf_counter() - t0, len(text))
                from . import timing

                timing.speech(time.perf_counter() - t0)
                return data
            finally:
                _doing.pop(key, None)
        t = _doing[key] = asyncio.create_task(make())
    return await asyncio.shield(t)


async def _tts_raw(text: str, who: str = "", en: int | None = None, zh: int | None = None, edge: str | None = None) -> bytes:
    """回傳 WAV（Kokoro）或 MP3（Edge）。edge=None：照 who 的設定；""：強制 Kokoro。"""
    if who in ("jarvis", "rebekah"):
        p = voice_prefs()[who]
        en = p["en"] if en is None else en
        zh = p["zh"] if zh is None else zh
        edge = p.get("edge", "") if edge is None else edge
    if edge and edge in EDGE_VOICES and _CJK.search(text or ""):  # Edge 只念有中文的句子；純英文照舊用 Kokoro 的英文聲音
        try:
            return await _edge(text, edge)
        except Exception as e:  # noqa: BLE001
            log.info("Edge 語音失敗，改用 Kokoro：%s", type(e).__name__)
    if en is not None and not 0 <= en < len(VOICE_NAMES):
        en = None
    if zh is not None and zh not in ZH_VOICES:
        zh = None
    return await asyncio.get_running_loop().run_in_executor(_tts_pool, _tts_sync, text, en, zh)


def _warmup_sync() -> None:
    with _lock:
        _load()


async def warmup() -> None:
    from . import voicefar

    voicefar.ensure()  # 主人選了在 server 跑：現在就在背景開，開好之前用本機
    if available():
        try:
            await asyncio.to_thread(_warmup_sync)
        except Exception:  # noqa: BLE001
            log.exception("本地語音模型載入失敗")
    if stt_engine() == "breeze":
        try:
            await asyncio.to_thread(_load_breeze)  # 先載好，重啟後第一句不用等
        except Exception:  # noqa: BLE001
            log.exception("Breeze 載入失敗")
    if stt_engine() in ("whisper", "breeze"):  # breeze 也要：喚醒偵測用
        await asyncio.to_thread(_load_whisper_safe)


# ---------- Telegram 語音訊息：解碼、整段合成成 OGG/Opus ----------
# 句子結尾切開；英文句點後面要接空白，而且不是 Dr. Mr. e.g. 這類縮寫
_SPLIT = re.compile(
    r"(?<=[。！？!?；;\n])|(?<=\.)(?<!\bDr\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bMrs\.)(?<!\bSt\.)(?<!\bvs\.)(?<!\bNo\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?=\s)"
)


def _split_sentences(text: str) -> list[str]:
    """跟介面一樣：中英文句子分開，英文句交給 Lewis。"""
    parts = [p.strip() for p in re.split(_SPLIT, speakable(text)) if p.strip()]
    out: list[str] = []
    for p in parts:
        if out and is_english(out[-1]) == is_english(p) and (len(out[-1]) < 14 or len(p) < 4) and len(out[-1]) + len(p) < 120:
            out[-1] += (" " if is_english(p) else "") + p
        else:
            out.append(p)
    return [c for s in out for c in _pieces(s)]


def _decode_sync(path: str) -> bytes:
    import av

    pcm = bytearray()
    with av.open(path) as f:
        rs = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in f.decode(audio=0):
            for out in rs.resample(frame):
                pcm += out.to_ndarray().tobytes()
        for out in rs.resample(None):
            pcm += out.to_ndarray().tobytes()
    return bytes(pcm)


def _speech_ogg_sync(text: str, max_chars: int = 1200) -> bytes | None:
    import av

    chunks, total = [], 0
    for s in _split_sentences(text):
        if total + len(s) > max_chars:
            break
        total += len(s)
        w = wave.open(io.BytesIO(_tts_sync(s)))
        sr = w.getframerate()
        chunks.append(np.frombuffer(w.readframes(w.getnframes()), dtype="<i2"))
        chunks.append(np.zeros(int(sr * 0.25), dtype="<i2"))  # 句子之間停一下
    if not chunks:
        return None
    pcm = np.concatenate(chunks)
    buf = io.BytesIO()
    with av.open(buf, "w", format="ogg") as out:
        st = out.add_stream("libopus", rate=48000)
        st.layout = "mono"
        frame = av.AudioFrame.from_ndarray(pcm.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = sr
        for packet in st.encode(frame):
            out.mux(packet)
        for packet in st.encode(None):
            out.mux(packet)
    return buf.getvalue()


async def transcribe_file(path: str) -> str:
    pcm = await asyncio.to_thread(_decode_sync, path)
    return await stt(pcm, 16000)


async def speech_ogg(text: str) -> bytes | None:
    return await asyncio.to_thread(_speech_ogg_sync, text)
