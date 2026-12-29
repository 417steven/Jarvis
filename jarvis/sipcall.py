"""JARVIS 用網路電話（SIP，免費 Linphone 帳號）打給主人手機上的 Linphone，接起來就能對話。

- 每通電話起一個 baresip（裝在 ~/.local/baresip，沒用 sudo），用 ctrl_tcp（netstring JSON）控制。
- 講話：Kokoro 合成 WAV → /ausrc aufile,<wav>；講完換成一段長靜音。
- 聽：對方的聲音由 aufile 寫進 rec.wav，這裡一直讀新增的部分，用音量判斷一句話講完，交給 Whisper。
- 對話走 brain.ask(OWNER_KEY)，跟平常的對話同一條。
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import time
import wave
from pathlib import Path

import numpy as np

from .config import settings

log = logging.getLogger(__name__)

BARESIP = Path.home() / ".local/baresip/root"
DIR = settings.data_dir / "sipcall"
CTRL_PORT = 4456
RING_TIMEOUT = 45  # 秒，沒接就掛
MAX_CALL = 15 * 60
BARGE_RMS = 500.0  # JARVIS 講話時主人聲音超過這個才算插話（實測：回音 <10，主人講話 900–2400）
BYE = re.compile(r"(掛了|掛掉|再見|拜拜|沒事了|先這樣|good\s*bye|bye|hang up)[\s。.!！~]*$", re.I)  # 句尾是道別才算

_busy = asyncio.Lock()
_SENT = re.compile(r"(?<=[。！？；\n])|(?<=[.!?;])\s+")


def _en() -> bool:
    from .speech import speech_lang

    return speech_lang() == "en"


def _p(en: str, zh: str) -> str:
    return en if _en() else zh


_announce: list[list] = []  # [要講的話, 講了沒]：通話中要順便告訴主人的事


async def say_in_call(text: str) -> bool:
    """主人正在跟 JARVIS 通話：排進去，等 JARVIS 這一輪講完就接著說。講了回 True；電話先掛了（或不是在通話）回 False。"""
    if not _busy.locked():
        return False
    item = [text, False]
    _announce.append(item)
    while _busy.locked() and not item[1] and item in _announce:
        await asyncio.sleep(0.3)
    if item in _announce:
        _announce.remove(item)
    return item[1]


async def _say_pending(c: "Call") -> None:
    while _announce and not c.closed.is_set():
        item = _announce.pop(0)
        log.info("sip: 通話中順便告訴主人：%s", item[0][:60])
        await c.say_long(item[0])
        item[1] = True


_talking = False  # 主人本人正在電話上講話（響鈴中、別人打來都不算）


def owner_talking() -> bool:
    return _talking


def in_call() -> bool:
    """通話中：大腦的回答不要在電腦介面念出來（也免得跟電話搶語音合成）。"""
    return _busy.locked()


_COMMA = re.compile(r"(?<=[，、])(?=.{6})|(?<=,)\s+(?=.{14})")  # 逗號後面只剩一點點（「, sir?」）就不切；1,000 也不切


def _sentences(text: str) -> list[str]:
    """切成一句一句（長句再從逗號切開）：第一句短，合成快，開口就快。"""
    out = []
    parts = []
    for p in _SENT.split(text or ""):
        if p and len(p) > 24:
            parts += [q for q in _COMMA.split(p) if q]
        else:
            parts.append(p)
    first = next((i for i, p in enumerate(parts) if p.strip()), -1)
    if first >= 0 and len(parts[first]) > 60 and (m := _JOIN.match(parts[first][:50])):  # 第一句太長又沒逗號：在連接詞前切開，早點出聲
        parts[first:first + 1] = [m[0], parts[first][len(m[0]):]]
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if out and len(out[-1]) < 6:  # 太短的併到前一句，少一次切換
            out[-1] += (" " if out[-1][-1:].isascii() and p[:1].isascii() else "") + p
        else:
            out.append(p)
    return out


_JOIN = re.compile(r"^.{18,}(?=\s(?:and|or|but|that|which|because|with|from|for|to|in|on|at|so|while|when|if|is|are|was|were|has|have)\s)")


class SipError(Exception):
    pass


def enabled() -> bool:
    return bool(settings.sip_user and settings.sip_pass and settings.sip_owner and (BARESIP / "usr/bin/baresip").exists())


def _uri(name: str) -> str:
    name = name.strip()
    if name.startswith("sip:"):
        return name
    return f"sip:{name}" if "@" in name else f"sip:{name}@{settings.sip_domain}"


SR, CH = 48000, 2  # 通話用 Opus 48 kHz 立體聲；這版 baresip 不會自己轉取樣率，播的檔案要一樣


def _wav_bytes(pcm: np.ndarray, sr: int = SR, ch: int = CH) -> bytes:
    if ch > 1:
        pcm = np.repeat(pcm.reshape(-1, 1), ch, axis=1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(ch), w.setsampwidth(2), w.setframerate(sr)
        w.writeframes(pcm.astype("<i2").tobytes())
    return buf.getvalue()


def _to_call_wav(data: bytes) -> tuple[bytes, float]:
    """TTS 的 WAV（24 kHz 之類）轉成通話用的格式，回傳 (wav, 秒數)。"""
    with wave.open(io.BytesIO(data)) as w:
        sr, ch, raw = w.getframerate(), w.getnchannels(), w.readframes(w.getnframes())
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32)
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if sr != SR and len(x):
        n = int(len(x) * SR / sr)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    x = np.concatenate([x, np.zeros(SR, dtype=np.float32)])  # 尾巴留 1 秒靜音：檔案播完 baresip 會掛電話，要在那之前換掉
    return _wav_bytes(x), len(x) / SR - 1.0


_VAD_SESS = None


class _Vad:
    """Silero 語音偵測（跟介面同一個模型）：吵雜的地方只看音量會把背景聲當成主人在講話。"""

    def __init__(self):
        global _VAD_SESS
        if _VAD_SESS is None:
            import onnxruntime as ort

            o = ort.SessionOptions()
            o.intra_op_num_threads = o.inter_op_num_threads = 1
            _VAD_SESS = ort.InferenceSession(str(Path(__file__).parent / "ui/vendor/silero_vad.onnx"), o,
                                             providers=["CPUExecutionProvider"])
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.ctx = np.zeros(64, dtype=np.float32)
        self.buf = np.zeros(0, dtype=np.float32)
        self.p = 0.0

    def frame(self, x: np.ndarray, sr: int, ch: int) -> float:
        """x：int16 交錯的一小段（float32）。回傳目前是人聲的機率。"""
        if ch > 1:
            x = x[: len(x) // ch * ch].reshape(-1, ch).mean(axis=1)
        x = x / 32768.0
        if sr != 16000 and len(x):
            k = sr / 16000
            x = x[::int(k)] if k == int(k) else np.interp(np.arange(0, len(x), k), np.arange(len(x)), x)
        self.buf = np.concatenate([self.buf, x.astype(np.float32)])
        while len(self.buf) >= 512:
            c, self.buf = self.buf[:512], self.buf[512:]
            out, self.state = _VAD_SESS.run(None, {"input": np.concatenate([self.ctx, c])[None, :],
                                                   "state": self.state, "sr": np.array(16000, dtype=np.int64)})
            self.ctx = c[-64:]
            self.p = float(out[0][0])
        return self.p


class _Ctrl:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.r, self.w = reader, writer
        self.events: asyncio.Queue = asyncio.Queue()
        self.task = asyncio.create_task(self._loop())

    async def _loop(self):
        try:
            while True:
                n = int((await self.r.readuntil(b":"))[:-1])
                msg = json.loads((await self.r.readexactly(n + 1))[:-1])
                if msg.get("event"):
                    await self.events.put(msg)
        except Exception:  # noqa: BLE001 — baresip 結束
            await self.events.put({"type": "EXIT"})

    async def cmd(self, command: str, params: str = ""):
        m = json.dumps({"command": command, "params": params, "token": "j"}).encode()
        self.w.write(b"%d:%s," % (len(m), m))
        await self.w.drain()


class _Phone:
    """常駐的 baresip：一直保持登入，撥出、接聽都用它。掛掉就自己重開。"""

    def __init__(self):
        self.proc: asyncio.subprocess.Process | None = None
        self.ctrl: _Ctrl | None = None
        self.ready = asyncio.Event()  # 已登入 SIP
        self.call: Call | None = None

    def _write_config(self):
        DIR.mkdir(parents=True, exist_ok=True)
        mods = BARESIP / "usr/lib/baresip/modules"
        (DIR / "config").write_text("\n".join([
            f"module_path {mods}",
            "module menu.so", "module ctrl_tcp.so",
            "module opus.so", "module g722.so", "module g711.so",
            "module aufile.so", "module dtls_srtp.so", "module stun.so", "module turn.so", "module ice.so", "module srtp.so",
            "module account.so",  # 要在加密模組之後載入，帳號裡的 mediaenc 才找得到
            f"audio_player aufile,{REC}",
            f"audio_source aufile,{SILENCE}",
            f"ctrl_tcp_listen 127.0.0.1:{CTRL_PORT}",
            "sip_cafile /etc/ssl/certs/ca-certificates.crt",
            "call_max_calls 1",  # 通話中又有人打來：baresip 直接回忙線
            "", ""]))
        acc = (f"<sip:{settings.sip_user}@{settings.sip_domain};transport={settings.sip_transport}>"
               f";auth_pass={settings.sip_pass};regint=120;answermode=manual")  # 不用 ICE：Linphone 伺服器有媒體中繼
        if settings.sip_srtp:
            acc += f";mediaenc={settings.sip_srtp}"
        (DIR / "accounts").write_text(acc + "\n")
        (DIR / "contacts").write_text("")
        if not SILENCE.exists():  # 90 秒（aufile 整個讀進記憶體，不要太長；listen 會定時重放）
            SILENCE.write_bytes(_wav_bytes(np.zeros(SR * 90, dtype=np.int16)))

    async def _start(self):
        self._write_config()
        env = dict(os.environ, LD_LIBRARY_PATH=str(BARESIP / "usr/lib/x86_64-linux-gnu"))
        self.proc = await asyncio.create_subprocess_exec(
            str(BARESIP / "usr/bin/baresip"), "-s", "-f", str(DIR), cwd=str(DIR), env=env,
            stdin=asyncio.subprocess.DEVNULL, stdout=open(DIR / "baresip.log", "wb"), stderr=asyncio.subprocess.STDOUT)
        for _ in range(50):
            try:
                self.ctrl = _Ctrl(*await asyncio.open_connection("127.0.0.1", CTRL_PORT))
                return
            except OSError:
                await asyncio.sleep(0.1)
        raise SipError("baresip 啟動失敗（看 data/sipcall/baresip.log）")

    async def _stop(self):
        self.ready.clear()
        if self.ctrl:
            try:
                await self.ctrl.cmd("quit")
            except Exception:  # noqa: BLE001
                pass
            self.ctrl.task.cancel()
            self.ctrl = None
        if self.proc and self.proc.returncode is None:
            try:
                await asyncio.wait_for(self.proc.wait(), 3)
            except asyncio.TimeoutError:
                self.proc.kill()
        self.proc = None

    async def run(self):
        backoff = 5
        while True:
            try:
                await self._start()
                await self._pump()
            except asyncio.CancelledError:
                await self._stop()
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("sip: baresip 出錯：%s", e)
            if self.call:
                await self.call.events.put({"type": "EXIT"})
            await self._stop()
            log.info("sip: %s 秒後重開 baresip", backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 300)

    async def _pump(self):
        while True:
            ev = await self.ctrl.events.get()
            t = ev.get("type", "")
            if t != "CALL_RTCP":
                # 「註冊成功」每兩分鐘一次：只記第一次，中間有別的事件才再記，其餘降成 debug
                again = t == "REGISTER_OK" and getattr(self, "_last_ev", "") == "REGISTER_OK"
                (log.debug if again else log.info)("sip event %s %s %s", t, ev.get("peeruri", ""), ev.get("param", ""))
                self._last_ev = t
            if t == "REGISTER_OK":
                if not self.ready.is_set():
                    log.info("sip: 已登入 %s，可以撥出和接聽", settings.sip_user)
                self.ready.set()
            elif t == "REGISTER_FAIL":
                self.ready.clear()
                log.warning("sip: 登入失敗 %s", ev.get("param", ""))
            elif t == "EXIT":
                return
            elif t == "CALL_INCOMING" and not self.call:
                asyncio.create_task(_answer(ev.get("peeruri", "")))
                continue
            if t.startswith("CALL_") and self.call:
                await self.call.events.put(ev)


_phone = _Phone()
_bg: set = set()
REC = DIR / "rec.wav"
SILENCE = DIR / "silence48s.wav"


async def serve() -> None:
    """JARVIS 啟動時跑：讓 baresip 常駐登入，主人隨時打得進來。"""
    if not enabled():
        log.info("sip: 網路電話沒設定，不啟動")
        return
    asyncio.get_running_loop().call_later(60, lambda: _bg.add(asyncio.ensure_future(_warm_phrases())))  # 等語音模型載入完
    await _phone.run()


# ---------- 固定會說的短句：合成一次存檔，之後每通電話直接播 ----------
_PHRASES = {
    "ack0": ("Let me check, sir.", "我看一下。"), "ack1": ("On it, sir.", "馬上好。"), "yes": ("Very good, sir.", "好的，老闆。"),
    "hello": ("Yes, sir?", "在，老闆。"), "again": ("Sorry sir, I didn't catch that.", "抱歉，我沒聽清楚。"),
    "there": ("Are you still there, sir?", "老闆，還在嗎？"), "bye": ("Very good, sir. Goodbye.", "好的，老闆，先掛了。"),
    "lost": ("I can't hear you, sir. I'll hang up for now.", "沒聽到您的聲音，我先掛了，老闆。"),
    "rbk": ("Rebekah here, sir.", "我是 Rebekah，請說。"), "jvs": ("Jarvis here, sir.", "我是 Jarvis，請說。"),
}
# 電話上換人：「換 Rebekah」「叫 Rebekah 聽電話」「switch to Jarvis」這種短句，直接換，不經過大腦
_RBK = r"r[eu][bp]e[ck]{1,2}ah?|rebeca|[瑞蕾麗雷莉睿芮日][貝蓓北倍背][卡嘉佳]"
_JVS = r"jarvis|charvis|darvis|[加佳嘉假甲家查賈贾價][維为维微威衛為偉伟][斯絲丝司思死士]"
_SW = (r"^(?:(?:你|幫我|請你?|那|好|ok|okay|please|can you|could you|i want to|let me)[\s,，]*)*"
       r"(?:(?:換回?成?|切換?回?[到成]?|轉給|叫|請|找|讓|給我|我要(?:跟|找)?|跟|switch(?: over| back)? to|talk to|speak (?:to|with)|put|get|give me|change (?:back )?to)\s*)?"
       r"(?:%s)\s*(?:來|出來|回來)?(?:聽|停|接|講|說|回答)?(?:一下)?(?:電話|on the phone|on the line|on)?\s*(?:好了|吧|好嗎|please)?[\s。.!！?？,，]*$")
SWITCH = {"rebekah": re.compile(_SW % _RBK, re.I), "jarvis": re.compile(_SW % _JVS, re.I)}


def switch_to(heard: str) -> str:
    """這句話是不是只是要換人講：回 rebekah／jarvis，不是就回空字串。"""
    t = heard.strip()
    if len(t) > 45:
        return ""
    return next((who for who, rx in SWITCH.items() if rx.match(t)), "")


async def _phrase(name: str, who: str = "jarvis") -> tuple[Path, float, str]:
    """回傳 (檔案, 秒數, 文字)。換了聲音或語言會重新合成。"""
    import hashlib

    from . import localvoice

    text = _p(*_PHRASES[name])
    sig = hashlib.sha1(f"{text}|{who}|{localvoice.voice_prefs()[who]}|{settings.voice_speed}|{settings.voice_zh_blend}".encode()).hexdigest()[:12]
    p = DIR / f"ph_{name}_{sig}.wav"
    if not p.exists():
        wav, _ = _to_call_wav(await localvoice.tts(text, who=who, edge=""))
        for old in DIR.glob(f"ph_{name}_*.wav"):
            if time.time() - old.stat().st_mtime > 30 * 86400:
                old.unlink(missing_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(wav)
        tmp.replace(p)
    return p, (p.stat().st_size - 44) / (SR * CH * 2) - 1.0, text


async def _warm_phrases() -> None:
    for n in _PHRASES:
        try:
            await _phrase(n)
        except Exception as e:  # noqa: BLE001  只是先準備，用到時會再合成
            log.info("sip: 短句先合成失敗：%s", e)


class _Speaker:
    """大腦邊寫、電話邊講：寫完一句就合成、講出來，不用等整則寫完。"""

    def __init__(self, c: "Call", t0: float, before=None, ready=None):
        self.c, self.t0, self.before = c, t0, before  # before：第一句要講之前先等的事（收掉「我看一下」）
        self.ready = ready  # 有東西可以講了就呼叫（不用再念「我看一下」）
        self.jobs: list[asyncio.Task] = []
        self.texts: list[str] = []
        self.n = 0          # 目前這一段文字已經排了幾句
        self.played = 0
        self.cut = False    # 主人插話：後面的不講了
        self.task: asyncio.Task | None = None
        self.gate = asyncio.Event()  # 清掉＝先不要開口（主人好像還在講）
        self.gate.set()

    def feed(self, text: str, done: bool) -> None:
        if self.cut or "[[" in text:  # [[…]] 是給系統看的標記
            return
        self.c.voice = "jarvis"  # 邊寫邊講的只有 Jarvis（Rebekah 把事情轉給他時，聲音也要換回來）
        parts = _sentences(text)
        for p in (parts if done else parts[:-1])[self.n:]:
            self.n += 1
            self.texts.append(p)
        if self.texts and self.ready:
            self.ready()
            self.ready = None
        if done:
            self.n = 0  # 下一段文字（用完工具之後）重新算
        self._more()
        if self.texts and (self.task is None or self.task.done()) and self.played < len(self.texts):
            self.task = asyncio.create_task(self._run())

    def _more(self) -> None:  # 只先合成後面兩句（講話的檔案名稱是輪流用的）
        while len(self.jobs) < min(len(self.texts), self.played + 3):
            self.jobs.append(asyncio.create_task(self.c.prepare(self.texts[len(self.jobs)])))

    async def _run(self) -> None:
        while self.played < len(self.texts) and not self.cut and not self.c.closed.is_set():
            self._more()
            pre = await self.jobs[self.played]
            if self.before:
                before, self.before = self.before, None
                await before()
                log.info("sip: 開口 %.1f 秒", time.monotonic() - self.t0)
            await self.gate.wait()
            if self.cut:
                break
            self.played += 1
            if await self.c.say(pre=pre):
                self.cut = True
        if self.cut:
            for j in self.jobs[self.played:]:
                j.cancel()

    async def idle(self) -> None:
        while self.task and not self.task.done():
            await asyncio.wait({self.task})


class Call:
    def __init__(self):
        DIR.mkdir(parents=True, exist_ok=True)
        self.rec = REC
        self.silence = SILENCE
        self.events: asyncio.Queue = asyncio.Queue()
        self.closed = asyncio.Event()
        self.lines: list[str] = []
        self._n = 0
        self.vad = _Vad()
        self._playing = False   # 正在對主人放聲音（這時由 _play 自己聽插話）
        self._resume = False    # 「我看一下」被主人的聲音打斷：他還沒講完
        self._g: dict | None = None

    def peek(self) -> int | None:
        """大腦還在想、JARVIS 還沒開口時偷聽：主人又接著講（連續 0.3 秒人聲）就回傳他開口的位置。"""
        if self._playing or not self.rec.exists():
            return None
        g = self._g
        if g is None:
            g = self._g = {"pos": max(getattr(self, "_pos", 44), 44), "run": 0.0, "start": 0, "noise": 200.0}
        sr, ch = self._fmt()
        frame = int(sr * 0.02) * 2 * ch
        size = self.rec.stat().st_size
        if size - g["pos"] < frame:
            return None
        with open(self.rec, "rb") as f:
            f.seek(g["pos"])
            chunk = f.read((size - g["pos"]) // frame * frame)
        for i in range(0, len(chunk), frame):
            x = np.frombuffer(chunk[i:i + frame], dtype="<i2").astype(np.float32)
            rms = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
            loud = self.vad.frame(x, sr, ch) >= 0.5 and rms > max(250.0, g["noise"] * 2)
            if not loud and not g["run"]:
                g["noise"] = g["noise"] * 0.95 + rms * 0.05
            if loud and not g["run"]:
                g["start"] = g["pos"] + i
            g["run"] = g["run"] + 0.02 if loud else max(0.0, g["run"] - 0.02)
            if g["run"] >= 0.3:
                self._g = None
                return max(44, g["start"] - int(sr * 0.2) * 2 * ch)
        g["pos"] += len(chunk)
        return None

    @property
    def ctrl(self) -> _Ctrl:
        if not _phone.ctrl:
            raise SipError("baresip 沒在跑")
        return _phone.ctrl

    async def wait_event(self, types: set[str], timeout: float) -> dict:
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise asyncio.TimeoutError
            ev = await asyncio.wait_for(self.events.get(), left)
            if ev.get("type") in ("CALL_CLOSED", "EXIT"):
                self.closed.set()
            if ev.get("type") in types or ev.get("type") in ("CALL_CLOSED", "EXIT"):
                return ev

    # ---------- 講與聽 ----------
    async def prepare(self, text: str) -> tuple[Path, float, str] | None:
        """先合成好（撥號前就可以做，接通馬上講）。"""
        from . import localvoice

        text = localvoice.speakable(text)
        if not text.strip():
            return None
        t0 = time.monotonic()
        wav, sec = _to_call_wav(await localvoice.tts(text, who=getattr(self, "voice", "jarvis"), edge=""))
        log.info("sip: 合成 %.1f 秒（%d 字）", time.monotonic() - t0, len(text))
        self._n += 1
        p = DIR / f"say{self._n % 8}.wav"
        p.write_bytes(wav)
        return p, sec, text

    async def say(self, text: str = "", pre: tuple[Path, float, str] | None = None):
        pre = pre or await self.prepare(text)
        if not pre or self.closed.is_set():
            return False
        p, sec, text = pre
        self.lines.append(f"JARVIS：{text}")
        try:
            return await self._play(p, sec)
        except asyncio.CancelledError:
            if not self.closed.is_set():
                await self._quiet()
            raise

    async def _play(self, p: Path, sec: float) -> bool:
        self._playing = True
        try:
            return await self._play1(p, sec)
        finally:
            self._playing, self._g = False, None

    async def _play1(self, p: Path, sec: float) -> bool:
        await self.ctrl.cmd("ausrc", f"aufile,{p}")
        t_end = time.monotonic() + sec + 0.2
        pos = self.rec.stat().st_size if self.rec.exists() else 44
        loud_run, start = 0.0, pos
        while not self.closed.is_set() and time.monotonic() < t_end:
            # 邊講邊聽：主人一開口（連續 0.3 秒夠大聲）就閉嘴，把他的話交給 listen()。
            # 手機的 Linphone 有回音消除，收到的大多是主人的聲音；門檻比平常高一點擋殘留回音。
            await asyncio.sleep(0.05)
            if not self.rec.exists():
                continue
            sr, ch = self._fmt()
            frame = int(sr * 0.02) * 2 * ch
            size = self.rec.stat().st_size
            if size - pos < frame:
                continue
            with open(self.rec, "rb") as f:
                f.seek(pos)
                chunk = f.read((size - pos) // frame * frame)
            for i in range(0, len(chunk), frame):
                x = np.frombuffer(chunk[i:i + frame], dtype="<i2").astype(np.float32)
                p = self.vad.frame(x, sr, ch)
                loud = float(np.sqrt(np.mean(x * x))) > BARGE_RMS and p >= 0.6  # 夠大聲而且像人聲
                if loud and not loud_run:
                    start = pos + i
                loud_run = loud_run + 0.02 if loud else max(0.0, loud_run - 0.02)
                if loud_run >= 0.3:
                    break
            pos += len(chunk)
            if loud_run >= 0.3:
                await self._quiet()
                self.lines[-1] += "（被主人打斷）"
                self._pos = max(44, start - int(sr * 0.2) * 2 * ch)  # 從主人開口前一點點開始聽
                log.info("sip: 主人插話，停止講話")
                return True
        if not self.closed.is_set():
            await self._quiet()
        self._pos = self.rec.stat().st_size if self.rec.exists() else 0
        return False

    async def say_long(self, text: str) -> bool:
        """一句一句合成：第一句好了就開始講，講的同時合成下一句。被打斷就不講剩下的。"""
        parts = _sentences(text)
        if not parts:
            return False
        cut, nxt = False, None
        nxt = asyncio.create_task(self.prepare(parts[0]))
        for i in range(len(parts)):
            pre = await nxt
            nxt = asyncio.create_task(self.prepare(parts[i + 1])) if i + 1 < len(parts) else None
            cut = await self.say(pre=pre)
            if cut or self.closed.is_set():
                break
        if nxt:
            nxt.cancel()
        return cut

    def _fmt(self) -> tuple[int, int]:
        with open(self.rec, "rb") as f:
            hdr = f.read(44)
        return (int.from_bytes(hdr[24:28], "little") or 8000), (int.from_bytes(hdr[22:24], "little") or 1)

    async def _quiet(self):
        await self.ctrl.cmd("ausrc", f"aufile,{self.silence}")
        self._quiet_at = time.monotonic()

    async def listen(self, timeout: float = 20.0) -> str:
        """等主人講一句話（講完停 1 秒），回傳辨識文字；沒講話回傳 ""。"""
        from . import localvoice

        if not self.rec.exists():
            return ""
        with open(self.rec, "rb") as f:
            hdr = f.read(44)
        sr = int.from_bytes(hdr[24:28], "little") or 8000
        ch = int.from_bytes(hdr[22:24], "little") or 1
        pos = max(getattr(self, "_pos", 44), 44)
        frame = int(sr * 0.02) * 2 * ch  # 20ms
        noise, speech, quiet, buf = 200.0, False, 0.0, bytearray()
        early: asyncio.Task | None = None  # 停 0.4 秒就先辨識；真的講完了就直接用，又接著講就不算
        t0 = t_in = time.monotonic()
        while not self.closed.is_set():
            if time.monotonic() - getattr(self, "_quiet_at", 0) > 80:  # 靜音檔快播完了，重放
                await self._quiet()
            size = self.rec.stat().st_size
            if size - pos < frame:
                if not speech and time.monotonic() - t0 > timeout:
                    return ""
                if speech and len(buf) > sr * 2 * ch * 25:
                    break
                await asyncio.sleep(0.05)
                continue
            with open(self.rec, "rb") as f:
                f.seek(pos)
                chunk = f.read((size - pos) // frame * frame)
            pos += len(chunk)
            for i in range(0, len(chunk), frame):
                x = np.frombuffer(chunk[i:i + frame], dtype="<i2").astype(np.float32)
                rms = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
                p = self.vad.frame(x, sr, ch)
                # 開口：比背景大聲而且 Silero 說是人聲；講話中：還像人聲就算沒停（背景再吵也不會一直不結束）
                loud = (p >= 0.35 and rms > noise * 1.2) if speech else (rms > max(250.0, noise * 2) and p >= 0.5)
                if not speech:
                    noise = noise * 0.95 + rms * 0.05 if not loud else noise
                    if loud:
                        speech, quiet = True, 0.0
                        buf += chunk[max(0, i - frame * 10):i]  # 往前多拿 0.2 秒
                if speech:
                    buf += chunk[i:i + frame]
                    quiet = 0.0 if loud else quiet + 0.02
                    if loud:
                        early = None
            if speech and quiet >= 1.0:  # 以前 0.8 秒：主人想一下就被當成講完
                break
            if speech and early is None and 0.4 <= quiet < 0.7 and len(buf) >= sr * 2 * ch * 0.3:
                early = asyncio.create_task(localvoice.stt(_mono(buf, ch), sr))
                early.add_done_callback(lambda t: t.cancelled() or t.exception())
        self._pos = pos
        if len(buf) < sr * 2 * ch * 0.3:
            return ""
        t0 = time.monotonic()
        try:
            text = (await early).strip() if early else ""
        except Exception:  # noqa: BLE001
            text, early = "", None
        if not early:
            text = (await localvoice.stt(_mono(buf, ch), sr)).strip()
        log.info("sip: 辨識 %.1f 秒 → %s", time.monotonic() - t0, text[:40])
        if _NOISE_WORD.fullmatch(text):  # 雜音：不算主人講話，也不算一次沒回應，接著聽
            log.info("sip: 當成雜音，不理")
            left = timeout - (time.monotonic() - t_in)
            return await self.listen(left) if left > 1 and not self.closed.is_set() else ""
        if text:
            self.lines.append(f"主人：{text}")
        return text


# SenseVoice 把雜音、咳嗽聽成一兩個日文假名（2026-12-28 通話中的「て。」「う。」被當成主人講話，還回了話）。主人只講中文和英文
_NOISE_WORD = re.compile(r"[\s。、，,.!?！？…~〜]*[\u3041-\u3096\u30a1-\u30fa][\u3041-\u3096\u30a1-\u30faー]{0,2}[\s。、，,.!?！？…~〜]*")

# 句尾是這些：多半只是在想下一句（2026-12-21 主人：講到一半停一下就被當成講完，回答蓋在他的話上）
_UNFIN = re.compile(r"(?:那個|然後|就是|還有|因為|所以|如果|或是|或者|以及|而且|但是|可是|跟|和|把|以|在|嗯|呃|"
                    r"\b(?:and|or|but|so|because|if|the|a|to|that|then|with|for|um|uh))[\s，,、。.…]*$", re.I)


class _Resumed(Exception):
    """JARVIS 還沒開口，主人又接著講了：more 是他後來講的。"""

    def __init__(self, more: str):
        self.more = more


def _mono(buf: bytearray, ch: int) -> bytes:
    return np.frombuffer(bytes(buf), dtype="<i2").reshape(-1, ch).mean(axis=1).astype("<i2").tobytes()


def _is_owner(uri: str) -> bool:
    want = _uri(settings.sip_owner)[4:].lower()  # owner@sip.linphone.org
    m = re.search(r"sips?:([^;>]+)", uri or "")
    return bool(m) and m.group(1).lower() == want


async def _rest(c: Call, heard: str) -> str:
    """辨識完、問大腦之前：主人已經又接著講了（辨識要零點幾秒），或句尾像還沒講完（多等 0.8 秒），就把後面的也聽完再一起問。"""
    for _ in range(4):
        c._g = None
        t, wait = time.monotonic(), 0.8 if _UNFIN.search(heard) else 0.0
        start = c.peek()
        while start is None and time.monotonic() - t < wait and not c.closed.is_set():
            await asyncio.sleep(0.05)
            start = c.peek()
        if start is None:
            break
        c._pos = start
        log.info("sip: 主人還沒講完，繼續聽")
        more = await c.listen(1.5)
        if not more:
            break
        heard = f"{heard} {more}"
    return heard


async def _filler(c: Call, t0: float) -> None:
    await asyncio.sleep(1.3)
    if not c.closed.is_set():
        c._ack_i = getattr(c, "_ack_i", -1) + 1
        pre = await _phrase(f"ack{c._ack_i % 2}", getattr(c, "voice", "jarvis"))
        c._filling = True
        try:
            if await c.say(pre=pre):
                c._resume = True
            c.lines.pop()  # 不記進通話內容
        finally:
            c._filling = False


async def _settle(c: Call, filler: asyncio.Task) -> None:
    """要講正事了：「我看一下」正在念就等它念完，還沒念就不念了。"""
    if getattr(c, "_filling", False):
        await filler
    else:
        filler.cancel()


async def _wait_brain(c: Call, job: asyncio.Task, filler: asyncio.Task, sp: _Speaker) -> str:
    """等大腦回答；中間跳出要主人確認的卡片（例如改行事曆）就在電話上問，聽主人回答再按。"""
    from .approvals import SAID, broker

    seen = set(broker.spoken)
    c._resume, c._g = False, None
    while not (job.done() and (sp.played or not sp.texts or sp.task is None or sp.task.done())):  # 還沒開口前都要聽
        await asyncio.wait({job}, timeout=0.1) if not job.done() else await asyncio.sleep(0.1)
        if not sp.played and not sp.cut and not c.closed.is_set():  # 還沒開口：主人又接著講就先不講，聽他講完
            start = c._pos if c._resume else c.peek()
            if c._resume or start is not None:
                sp.gate.clear()
                if getattr(c, "_filling", False):
                    await asyncio.wait({filler})
                else:
                    filler.cancel()
                if not c._resume:
                    c._pos = start
                c._resume = False
                log.info("sip: 還沒開口主人又講話，先聽他講完")
                more = await c.listen(1.5)
                if more:
                    raise _Resumed(more)
                sp.gate.set()  # 只是雜音：照常回答
        for rid in [r for r in list(broker.spoken) if r not in seen]:
            seen.add(rid)
            await _settle(c, filler)
            await sp.idle()
            for attempt in range(3):
                if c.closed.is_set():
                    break
                if attempt == 0:
                    c.voice = "jarvis"  # 確認卡片都是 Jarvis 在問
                    await c.say_long(broker.spoken.get(rid, ""))  # 一句一句合成：選項多的卡片整段合成要等十幾秒
                else:
                    await c.say(pre=await _phrase("again"))
                heard = await c.listen(15)
                if not heard:
                    continue
                opt, alive = await broker.hear(rid, heard)
                if opt or not alive:
                    log.info("sip: 電話上回答卡片 → %s", opt)
                    if opt and opt != SAID:  # 先應一聲，主人才知道有聽到；結果等一下再講（他講的是別的話：大腦會直接回他）
                        await c.say(pre=await _phrase("yes"))
                    break
            # 三次都聽不出來：卡片留著，主人可以在介面或 Telegram 按
    return job.result()


async def _converse(c: Call, first) -> str:
    """接通後：先講 first，然後一來一回直到掛斷。"""
    from .agent import OWNER_KEY, brain, stream_to

    global _talking
    _talking = True
    brain.phone_open(OWNER_KEY)
    watcher = asyncio.create_task(c.wait_event({"__never__"}, MAX_CALL))
    try:
        await asyncio.sleep(0.4)
        await c.say(pre=first)
        misses, t_end = 0, time.monotonic() + MAX_CALL
        again = ""  # 主人分兩段講完的話：合起來重問，不用再聽一次
        partner = c.voice = "jarvis"  # 現在跟誰講：說「換 Rebekah」「叫 Jarvis 聽」就換，聲音跟著換
        from . import gem
        while not c.closed.is_set() and time.monotonic() < t_end:
            heard, again = again or await c.listen(), ""
            if c.closed.is_set():
                break
            if heard:
                heard = await _rest(c, heard)
            if not heard:
                misses += 1
                if misses >= 2:
                    await c.say(pre=await _phrase("lost", c.voice))
                    break
                await c.say(pre=await _phrase("there", c.voice))
                continue
            misses = 0
            if BYE.search(heard) and len(heard) <= 80:  # 句尾是道別：直接掛，不經過大腦
                await c.say(pre=await _phrase("bye", c.voice))
                c.said_bye = True
                break
            who = switch_to(heard.split("（主人分兩段")[0])
            if who:  # 只是要換人：直接換，用那個人的聲音應一聲
                partner = c.voice = who
                log.info("sip: 換成 %s", who)
                await c.say(pre=await _phrase("rbk" if who == "rebekah" else "jvs", who))
                continue
            c.voice = partner
            t0 = time.monotonic()
            filler = asyncio.create_task(_filler(c, t0))  # 大腦想太久：先「嗯」一聲，主人才知道有聽到
            # 說明放在「\n\n（主人正在用語音」後面：router 不把它算進句子（不會因為「電話」兩字就換大模型）
            from .speech import voice_hint

            # 跟介面的語音對話用同一段提示（英文模式就用英文、稱呼 sir）；前面加「網路電話」的標記給 router 認
            sp = _Speaker(c, t0, before=lambda f=filler: _settle(c, f),
                          ready=lambda f=filler: None if getattr(c, "_filling", False) else f.cancel())
            mark = stream_to.set(sp.feed)  # 只有這一輪的 task 看得到
            job = asyncio.create_task(brain.ask(OWNER_KEY, (gem.MARK if partner == "rebekah" else "") + f"{heard}\n\n（主人正在用語音通話跟你講話：這是網路電話。）" + voice_hint(), role="voice"))
            stream_to.reset(mark)
            try:
                reply = await _wait_brain(c, job, filler, sp)
            except _Resumed as e:  # 他其實還沒講完：這次的回答不講，兩段合起來重新問
                sp.cut = True
                sp.gate.set()
                answered = job.done()
                if not answered:
                    brain.cancel(OWNER_KEY)
                await asyncio.gather(job, return_exceptions=True)
                for j in [*sp.jobs, sp.task]:  # 準備到一半的語音也不用了，不等它
                    if j and not j.done():
                        j.cancel()
                again = f"{heard.split('（主人分兩段')[0].strip()} {e.more}"
                if switch_to(e.more):  # 後半句是「換 Rebekah」：前半句不重問了
                    again = e.more
                elif answered:
                    again += "（主人分兩段講，這才是完整的一句。你剛才只聽到前半就回答了，那段回答他沒聽到：照完整的話重新處理，做錯的要改回來。）"
                log.info("sip: 合併成一句重問 → %s", again[:60])
                continue
            log.info("sip: 大腦 %.1f 秒", time.monotonic() - t0)
            partner = brain.last_who.get(OWNER_KEY, "jarvis")  # 誰回答的，下一句就接著跟誰講
            await sp.idle()
            if not sp.texts:
                c.voice = partner  # 沒有邊寫邊講（Rebekah 回答的、或沒有串流）：照舊整則念
                await _settle(c, filler)
                await c.say_long(reply)
            if not sp.cut:  # 主人沒在講話：這段期間發生的事（工作做完…）接著說
                await _say_pending(c)
        return "通話結束。\n" + "\n".join(c.lines[-30:])
    finally:
        _talking = False
        watcher.cancel()
        brain.phone_close()


def _after_bye(c: Call) -> None:
    """主人說再見掛掉的：先掛電話，掛完才整理對話（主人 2026-12-19 要求，不要讓他等 compact）。"""
    if not getattr(c, "said_bye", False):
        return
    from .agent import OWNER_KEY, brain

    async def run():
        try:
            await brain.compact(OWNER_KEY)
        except Exception as e:  # noqa: BLE001
            log.info("sip: 掛電話後整理對話失敗：%s", e)

    asyncio.get_running_loop().create_task(run())


async def _hangup(c: Call):
    if not c.closed.is_set():
        try:
            await c.ctrl.cmd("hangup")
            await c.wait_event({"CALL_CLOSED"}, 3)
        except Exception:  # noqa: BLE001
            pass


async def _ready(timeout: float = 15) -> None:
    try:
        await asyncio.wait_for(_phone.ready.wait(), timeout)
    except asyncio.TimeoutError:
        raise SipError("網路電話還沒登入（看 data/sipcall/baresip.log）") from None


async def call_owner(message: str, talk=None) -> str:
    """撥給主人；回傳結果摘要（沒接、通話內容）。talk：接通後自己講的流程，沒給就是一般對話。"""
    from .events import bus

    if not enabled():
        raise SipError("網路電話還沒設定好（SIP_USER/SIP_PASS/SIP_OWNER 或 baresip）")
    if _busy.locked():
        raise SipError("已經在通話中")
    async with _busy:
        c = Call()
        first = await c.prepare(message)
        await _ready()
        REC.unlink(missing_ok=True)
        _phone.call = c
        try:
            await c.ctrl.cmd("dial", _uri(settings.sip_owner))
            bus.publish("notice", text="📞 正在打給主人的 Linphone…")
            try:
                ev = await c.wait_event({"CALL_ESTABLISHED"}, RING_TIMEOUT)
            except asyncio.TimeoutError:
                return "主人沒接（響了 45 秒）"
            if ev.get("type") != "CALL_ESTABLISHED":
                return f"沒接通（{ev.get('param') or ev.get('type')}）"
            return await (talk or _converse)(c, first)
        finally:
            await _hangup(c)
            _phone.call = None
            _after_bye(c)


async def _guest(c: Call, peer: str) -> str:
    """別人打來：自我介紹、問來意、記下留言。不經過大腦（對方不能叫 JARVIS 做任何事，也問不到主人的資料）。"""
    from . import localvoice

    await asyncio.sleep(0.4)
    await c.say("您好，我是 JARVIS，這支電話主人的 AI 助理。請問您是哪位，有什麼事嗎？")
    await c.say("Hello, this is Jarvis, an AI assistant. May I ask who's calling, and what it's about?")
    said = []
    for turn in range(3):
        heard = await c.listen(15)
        if c.closed.is_set():
            break
        if not heard:
            if turn == 0:
                await c.say("不好意思，沒聽清楚，請再說一次您是哪位、有什麼事？")
                continue
            break
        said.append(heard)
        en = localvoice.is_english(heard)
        if turn == 0:
            await c.say("Got it. Anything else you'd like me to pass on?" if en else "好的，還有其他要補充的嗎？")
            continue
        if BYE.search(heard) or re.search(r"^(沒有|沒了|就這樣|不用|no|nope|that's all|nothing)", heard.strip(), re.I):
            break
    en = bool(said) and localvoice.is_english(said[0])
    if not c.closed.is_set():
        await c.say("Thank you. I'll pass your message on. Goodbye." if en else "好的，我會轉告主人，謝謝您，再見。")
    return "\n".join(said)


async def _guest_call(peer: str) -> None:
    from . import server
    from .agent import OWNER_KEY
    from .memory import log_turn

    async with _busy:
        c = Call()
        REC.unlink(missing_ok=True)
        _phone.call = c
        msg = ""
        try:
            await c.ctrl.cmd("accept")
            ev = await c.wait_event({"CALL_ESTABLISHED"}, 10)
            if ev.get("type") != "CALL_ESTABLISHED":
                return
            msg = await _guest(c, peer)
        except Exception as e:  # noqa: BLE001
            log.warning("sip: 陌生來電處理失敗：%s", e)
        finally:
            await _hangup(c)
            _phone.call = None
        who = re.sub(r"^<?sips?:|[;>].*$", "", peer or "") or "不明號碼"
        text = f"📞 有人打網路電話來（{who}）\n" + (f"留言：{msg}" if msg else "（對方沒有留言）")
        try:
            log_turn(OWNER_KEY, "event", text)
            await server.notify(text, speak=("有人打電話來留言：" + msg[:80]) if msg else "剛剛有人打電話來，但沒有留言。")
        except Exception as e:  # noqa: BLE001
            log.warning("sip: 留言通知失敗：%s", e)


async def _answer(peer: str) -> None:
    """有人打來：主人的照常對話；別人的由 JARVIS 自我介紹、問來意、記留言。"""
    from .events import bus

    if not _is_owner(peer) and not _busy.locked():
        log.info("sip: 陌生來電 %s，接起來問來意", peer)
        await _guest_call(peer)
        return
    if not _is_owner(peer) or _busy.locked():
        log.info("sip: 拒接 %s", peer)
        try:
            await _phone.ctrl.cmd("hangup")
        except Exception:  # noqa: BLE001
            pass
        return
    async with _busy:
        c = Call()
        REC.unlink(missing_ok=True)
        _phone.call = c
        try:
            first = await _phrase("hello")
            await c.ctrl.cmd("accept")
            ev = await c.wait_event({"CALL_ESTABLISHED"}, 10)
            if ev.get("type") != "CALL_ESTABLISHED":
                return
            bus.publish("notice", text="📞 主人從 Linphone 打來，通話中…")
            res = await _converse(c, first)
            bus.publish("notice", text="📞 " + res.splitlines()[0])
        except Exception as e:  # noqa: BLE001
            log.warning("sip: 接聽失敗：%s", e)
        finally:
            await _hangup(c)
            _phone.call = None
            _after_bye(c)


def start_call(message: str) -> None:
    """給工具用：背景撥號（工具不能等通話結束，大腦這時還被鎖著）。"""
    from .events import bus

    async def run():
        try:
            res = await call_owner(message)
        except Exception as e:  # noqa: BLE001
            res = f"打電話失敗：{e}"
            log.warning(res)
        bus.publish("notice", text="📞 " + res.splitlines()[0])

    asyncio.get_running_loop().create_task(run())
