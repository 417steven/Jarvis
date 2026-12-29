"""改了程式要重啟時，跳小卡讓主人選什麼時候（主人 2026-12-23 定的規則）：

- 選「現在」，或在卡片上打「10 分鐘」「半小時」「23:00」。不選就一直留著；說「先不要」就等下次有新改動再問。
- 30 分鐘沒回就打電話問；沒接、掛掉或接了不講話，就直接重啟。05:00–10:00 和勿擾時間不打，結束才打。
- 等的時候又有新改動：併進同一張卡片。只改介面（ui/）不用重啟，不會問。
- 自動重啟前，先等通話和正在做的事。
- 重啟前先試載入新程式，載不進來就不重啟。重啟後起不來，scripts/run_forever.sh 退回上一個能用的版本，新版留在分支。

「現在重啟」「10 分鐘後重啟」在介面和 Telegram 直接有效。終端機：python -m jarvis.restart now
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
TRIAL, FAILED = DATA / "restart-trial", DATA / "restart-failed"  # 跟 run_forever.sh 約好的兩個檔案
CODE = "jarvis/*.py"  # git 的 * 會跨資料夾
GOOD = "refs/jarvis/good"
ASK_AFTER, SLEEP = timedelta(minutes=30), (5, 10)  # 幾點到幾點不打電話
OPTIONS = ["現在重啟", "10 分鐘後", "1 小時後", "照填的時間重啟"]


class S:  # 只在記憶體裡：重啟完就是新的了
    boot = snap = head = skip = shown = ""
    edit: dict = {}
    files: list[str] = []
    what: list[str] = []
    card: asyncio.Task | None = None
    call: asyncio.Task | None = None
    talking = heard = False
    call_at: datetime | None = None
    due: datetime | None = None
    auto = False


_wake = asyncio.Event()


def _now() -> datetime:
    from .callrules import _now as n

    return n()


async def _git(*args: str, index: str = "") -> tuple[int, str]:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", **({"GIT_INDEX_FILE": index} if index else {})}
    p = await asyncio.create_subprocess_exec("git", "-c", "core.quotePath=false", *args, cwd=ROOT, env=env, stdin=asyncio.subprocess.DEVNULL,
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await p.communicate()
    return p.returncode or 0, out.decode(errors="replace").strip()


async def _snapshot() -> str:
    """現在資料夾裡的程式（還沒 commit 的也算）存成一個 commit，不動任何分支和暫存區。"""
    idx = str(DATA / "restart.index")
    try:
        for a in (("read-tree", "HEAD"), ("add", "-A", "--", CODE), ("write-tree",)):
            code, out = await _git(*a, index=idx)
            if code:
                raise RuntimeError(out[-300:])
        code, out = await _git("commit-tree", out, "-p", "HEAD", "-m", "JARVIS 啟動時的程式")
        if code:
            raise RuntimeError(out[-300:])
        return out
    finally:
        Path(idx).unlink(missing_ok=True)


# ---------- 時間 ----------
_CN = {"零": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_N = r"(\d+(?:\.\d+)?|[零一二兩三四五六七八九十]+|an?(?=h(?:ou)?r|min|sec))"
_NOW = re.compile(r"(?:(?:就)?(?:現在|馬上|立刻|now|rightnow|rightaway)(?:吧|啊|了|please|sir)*)+", re.I)
_EN = {w: i for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)} | {"fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60}
_EN_NUM = re.compile(rf"\b(?:(twenty|thirty|forty|fifty)[\s-]+)?({'|'.join(_EN)})[\s-]+(?=hours?\b|hrs?\b|min|sec)", re.I)  # 電話上說的「ten minutes」
_HOLD = re.compile(r"不要|不用|先別|別重|不行|取消|先不|不重啟|dont|donot|cancel|notnow|^no$|^nope$", re.I)


def _num(s: str) -> float:
    if s.lower() in ("a", "an"):
        return 1
    if re.fullmatch(r"[\d.]+", s):
        return float(s)
    if "十" in s:
        a, _, b = s.partition("十")
        return (_CN.get(a, 1) if a else 1) * 10 + (_CN.get(b, 0) if b else 0)
    return _CN.get(s, 0)


def parse_when(text: str, now: datetime | None = None) -> datetime | str | None:
    """「10 分鐘」「半小時後」「一個半小時」「23:00」「明天早上 9 點半」「現在」→ 時間；「先不要」→ "hold"；看不懂 → None。"""
    from .approvals import _LATER, yes_no

    now = now or _now()
    said = _EN_NUM.sub(lambda m: str(_EN.get((m[1] or "").lower(), 0) + _EN[m[2].lower()]), str(text or ""))
    t = re.sub(r"[\s,，。.!！?？、]+(?!\d)", "", said).replace("：", ":").replace("’", "").replace("'", "").replace("鍾", "鐘").lower()
    if re.fullmatch(r"\d{1,3}", t):  # 只打數字：當成分鐘
        t += "分鐘"
    t = re.sub(r"點五(?=個?小時)", "個半", t).replace("anhourandahalf", "1.5小時").replace("halfanhour", "半小時").replace("halfhour", "半小時")
    clock = re.search(r"\d:\d\d|點", t)
    secs, hit = 0.0, False
    for rx, unit in ((_N + r"個?(半)?(?:小時|鐘頭|hours?|hrs?|h(?![a-z]))(半)?", 3600), (_N + r"(半)?(?:分鐘?|minutes?|mins?|m(?![a-z]))(半)?", 60), (_N + r"()(?:秒鐘?|seconds?|secs?)()", 1)):
        if not clock and (m := re.search(rx, t)):
            secs, hit = secs + (_num(m[1]) + (0.5 if m[2] or m[3] else 0)) * unit, True
    if not hit and not clock and re.search(r"半個?(?:小時|鐘頭)", t):
        secs, hit = 1800, True
    if hit:
        return now + timedelta(seconds=secs) if 0 < secs <= 7 * 86400 else None
    if m := re.search(r"(明天)?(凌晨|早上|上午|中午|下午|傍晚|晚上|今晚)?(\d{1,2}|[一二兩三四五六七八九十]+)(?::(\d\d)|點(?:(半)|(\d{1,2}|[一二三四五十]+)分?)?)(am|pm)?|(?<!\d)(\d{1,2})(am|pm)", t):
        h = int(_num(m[3] or m[8]))
        mi = int(m[4]) if m[4] else 30 if m[5] else int(_num(m[6])) if m[6] else 0
        part = m[2] or m[7] or m[9] or ""
        if part in ("下午", "傍晚", "晚上", "今晚", "pm") and h < 12 or part == "中午" and h < 3:
            h += 12
        elif part in ("凌晨", "am") and h == 12:
            h = 0
        if h == 24:
            h = 0
        if h > 23 or mi > 59:
            return None
        d = now.replace(hour=h, minute=mi, second=0, microsecond=0) + timedelta(days=1 if m[1] else 0)
        if d <= now and not part and ":" not in t and h < 12 and d + timedelta(hours=12) > now:
            return d + timedelta(hours=12)  # 下午 3 點說「5 點」：當天的 17:00
        return d + timedelta(days=1) if d <= now else d
    v = yes_no(said, "restart")
    if v is False:  # 只說「晚點」「等一下」：還要問多久
        return "hold" if _HOLD.search(t) or not _LATER.search(said) else None
    return now if v and t != "嗯" or _NOW.fullmatch(t) else None  # 問的是「現在，還是多久以後」，只「嗯」一聲不算回答


def command(text: str) -> datetime | str | None:
    """主人直接說「現在重啟」「10 分鐘後重啟 JARVIS」「先不要重啟」；不是在講這個回 None。"""
    m = re.fullmatch(r"\s*(?:jarvis[,，\s]*)?(?:請|麻煩|幫我)?(.{0,14}?)(?:重啟|重新啟動|restart)\s*(?:jarvis|你自己|自己|yourself)?(.{0,14}?)[。.!！\s]*", text, re.I)
    done = re.search(r"(?:重啟|重新啟動)了", text)  # 「重啟了」是在講已經發生的事
    if m and (when := parse_when(text)) is not None and (when == "hold" or not done):
        return when
    from .approvals import yes_no

    return _now() if re.search(r"\brestart\b|重啟|重新啟動", text, re.I) and not done and yes_no(text, "restart") else None


def _quiet(t: datetime) -> datetime:
    """t 在不打電話的時間裡：回傳那段時間的結束。"""
    from .callrules import quiet_until

    q = quiet_until()
    if q and q > t:
        t = q
    return t.replace(hour=SLEEP[1], minute=0, second=0, microsecond=0) if SLEEP[0] <= t.hour < SLEEP[1] else t


def _say(en: str, zh: str) -> str:
    from .tools import _say as s

    return s(en, zh)


def _clock(t: datetime) -> str:
    return f"{'' if t.date() == _now().date() else f'{t:%m/%d} '}{t:%H:%M}"


# ---------- 有沒有要重啟的改動 ----------
async def _look() -> None:
    """HEAD 動了就重算：哪些程式跟現在跑的不一樣、改了什麼。"""
    code, head = await _git("rev-parse", "HEAD")
    if code or head == S.head:
        return
    _, a = await _git("diff", "--name-only", S.snap, head, "--", CODE)  # 跟載入的不同
    _, b = await _git("diff", "--name-only", S.boot, head, "--", CODE)  # 啟動後 commit 的
    files = sorted(set(a.splitlines()) & set(b.splitlines()))
    what: list[str] = []
    if files:
        _, out = await _git("log", "--no-merges", "--format=%s", f"{S.boot}..{head}", "--", *files)
        what = list(dict.fromkeys(out.splitlines()))
    S.files, S.what, S.head = files, what, head


def _card() -> dict:
    lines = [f"• {w}" for w in S.what[:5]] + ([f"• 還有 {len(S.what) - 5} 個"] if len(S.what) > 5 else [])
    head = "🔄 JARVIS 要重新啟動，新改動才會生效\n" + "\n".join(lines or [f"• 改了 {'、'.join(S.files[:4])}"])
    call = _clock(S.call_at) if S.call_at else ""
    return {"head": head, "text": "", "tail": f"大約 1 分鐘不能用。{call} 前沒回答，我會打電話問你；沒接就直接重啟。", "when": len(OPTIONS) - 1, "hide": [1, 2]}


async def _busy_with() -> str:
    """自動重啟前要等的事。"""
    from . import sipcall
    from .approvals import broker
    from .events import bus

    if sipcall.in_call():
        return "通話中"
    if bus.state.get("status", "idle") != "idle" or broker.pending():
        return "JARVIS 正在做事"
    return ""


# ---------- 重啟 ----------
async def check() -> str:
    """新程式載得進來嗎：載不進來回傳錯誤的最後一行。"""
    p = await asyncio.create_subprocess_exec(sys.executable, "-c", "import jarvis.main", cwd=ROOT, stdin=asyncio.subprocess.DEVNULL,
                                             stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    try:
        _, err = await asyncio.wait_for(p.communicate(), 90)
    except asyncio.TimeoutError:
        p.kill()
        return "載入超過 90 秒"
    return "" if p.returncode == 0 else (err.decode(errors="replace").strip().splitlines() or ["不明錯誤"])[-1][:300]


async def go(notify) -> bool:
    from . import updater

    async def tell(text: str) -> None:  # 通知送不出去不能擋住重啟（2026-12-28：Telegram 連不上，主人選了現在重啟卻沒重啟）
        try:
            await notify(text)
        except Exception:  # noqa: BLE001
            log.warning("重啟的通知沒送出去", exc_info=True)

    if err := await check():
        await tell(f"⚠️ 新改的程式有錯，先不重啟，現在的版本照常用：{err}")
        return False
    if (await _git("rev-parse", "-q", "--verify", GOOD))[0] == 0:
        TRIAL.write_text("0\n")
    await tell("🔄 JARVIS 現在重新啟動，大約 1 分鐘。")
    await asyncio.sleep(2)  # 讓上面那句先送出去
    code, out = await updater._sh("--restart", 30)
    if code:
        TRIAL.unlink(missing_ok=True)
        await tell(f"⚠️ 重新啟動沒有成功：{out[-300:]}")
    return code == 0


async def request(when: datetime | str, notify, src: str = "") -> None:
    """主人決定了什麼時候。src：這個決定從哪裡來的（寫進 log，之後查得到是誰叫它重啟的）。"""
    log.info("重啟的決定：%s，來源：%s", when, src or "沒有記")
    if when == "hold":
        S.skip, S.due = S.head, None
        await notify("好，先不重啟。要的時候說「現在重啟」，或等下次有新改動我再問。")
    else:
        S.due, S.auto = when, when > _now() + timedelta(seconds=20)
        if S.auto:
            await notify(f"好，{_clock(when)} 重新啟動。")
    _wake.set()


# ---------- 打電話問 ----------
async def _talk(c, first) -> str:
    """接通後：問要什麼時候重啟，答案直接按到卡片上。"""
    from .approvals import broker

    S.talking = True
    watcher = asyncio.create_task(c.wait_event({"__never__"}, 180))
    try:
        await asyncio.sleep(0.4)
        await c.say(pre=first)
        for _ in range(3):
            said = await c.listen(12)
            if c.closed.is_set():
                break
            if said:
                S.heard = True
                rid = next((p["req_id"] for p in broker.pending() if "when" in (p.get("edit") or {})), "")
                w = parse_when(said)
                if w is not None and broker.resolve_spoken(rid, said)[0]:
                    await c.say(_say("Very good, sir. I'll hold off.", "好，先不重啟。") if w == "hold" else _say("Very good, sir.", "好的，老闆。"))
                    return said
            await c.say(_say("Sorry sir. Shall I restart now, or in how many minutes?", "抱歉，要現在重啟，還是幾分鐘以後？"))
        if S.heard and not c.closed.is_set():
            await c.say(_say("I'll leave it for now and ask again in half an hour, sir.", "我先不重啟，半小時後再問您。"))
        return ""
    finally:
        watcher.cancel()


async def _call(notify) -> None:
    """問完卡片還沒有答案時：聽不懂就半小時後再問，其他（沒接、掛掉、沒講話、打不出去）直接重啟。"""
    from . import sipcall

    S.talking = S.heard = False
    what = "、".join(S.what[:2]) or "程式有新改動"
    msg = _say("Sir, JARVIS has an update that needs a restart, about one minute. Shall I restart now, or later? Just tell me how long.",
               f"老闆，JARVIS 要重新啟動，新改動才會生效，大約一分鐘。改的是：{what[:80]}。要現在重啟，還是多久以後？")
    try:
        how = await sipcall.call_owner(msg, talk=_talk)
    except Exception as e:  # noqa: BLE001
        log.warning("重啟前打電話失敗：%s", e)
        how = f"電話打不出去：{str(e)[:80]}"
    if S.card is None or S.card.done():
        return
    if S.heard:
        S.call_at = _quiet(_now() + ASK_AFTER)
        return
    from .approvals import broker

    broker.drop("restart")
    S.due, S.auto = _now(), True
    log.info("重啟的決定：現在，來源：打電話問了沒有回答（%s）", how)
    await notify(f"{how if not S.talking else '電話掛了，沒有聽到回答'}，照之前說好的直接重啟 JARVIS。")
    _wake.set()


# ---------- 一直看著 ----------
async def _tick(notify) -> None:
    from . import sipcall
    from .approvals import broker

    await _look()
    if S.card and S.card.done():  # 卡片回答了
        card, S.card = S.card, None
        if S.call and not S.call.done() and not S.talking:
            S.call.cancel()  # 電話還在響：不用打了
        if (ans := card.result()) is not None:
            i = OPTIONS.index(ans)
            w = parse_when(["現在", "10 分鐘", "1 小時", S.edit.get("new", "")][i])
            await request(w if w is not None else _now() + timedelta(minutes=10), notify, f"卡片選了「{ans}」，填的時間 {S.edit.get('new', '')!r}")
    if S.due:
        if S.card:
            broker.drop("restart")
        if _now() < S.due or (S.call and not S.call.done()):
            return
        if S.auto and (why := await _busy_with()):
            log.info("要重啟，先等：%s", why)
            return
        S.due = None
        S.skip = S.head  # 正在關、或新版載不進來：有新的改動才再問
        log.info("開始重啟（改了 %s）", "、".join(S.files[:6]))
        await go(notify)
        return
    if not S.files or S.head == S.skip:
        if S.card:
            broker.drop("restart")
        return
    if S.card is None:
        S.call_at, S.shown = _quiet(_now() + ASK_AFTER), S.head
        S.edit = _card()
        S.card = asyncio.create_task(broker.ask(
            f"{S.edit['head']}\n\n{S.edit['tail']}", OPTIONS, timeout=30 * 86400, tag="restart", edit=S.edit, passive=True,
            spoken=_say("JARVIS needs a restart, sir. Now, or in how long?", "JARVIS 要重新啟動，現在還是多久以後？")))
        S.card.add_done_callback(lambda _: _wake.set())
        return
    if S.shown != S.head:
        S.shown = S.head
        broker.update("restart", _card())
    if _now() >= S.call_at and (S.call is None or S.call.done()):
        t = _quiet(_now())
        if t > _now():
            S.call_at = t
            broker.update("restart", _card())
        elif not sipcall.in_call():
            S.call = asyncio.create_task(_call(notify))


async def watch(notify, started) -> None:
    """started()：API 開好了沒。"""
    if not (ROOT / ".git").exists():
        return
    try:
        S.boot, S.snap = (await _git("rev-parse", "HEAD"))[1], await _snapshot()
    except RuntimeError as e:
        log.warning("沒辦法記下現在的程式版本，不會自動問重啟：%s", e)
        return
    while not started():
        await asyncio.sleep(1)
    await asyncio.sleep(15)  # 開好之後還活著：這版能用
    asked = TRIAL.exists()  # 是主人（或到時間）要重啟的，不是當掉或電腦重開
    err, new = await _git("log", "--no-merges", "--format=%s", f"{GOOD}..HEAD", "--", CODE)  # 上一個能用的版本之後改了什麼
    await _git("update-ref", GOOD, S.snap)
    TRIAL.unlink(missing_ok=True)
    if asked and not FAILED.exists():
        what = [] if err else list(dict.fromkeys(new.splitlines()))
        await notify("✅ JARVIS 重新啟動好了。" + ("現在是新版：\n" + "\n".join(f"• {w}" for w in what[:5]) + (f"\n• 還有 {len(what) - 5} 個" if len(what) > 5 else "") if what else ""))
    if FAILED.exists():
        note = FAILED.read_text("utf-8", errors="replace").strip()
        FAILED.unlink(missing_ok=True)
        await notify(f"⚠️ 新版啟動失敗，已經自動退回上一個能用的版本。{note}")
    while True:
        _wake.clear()
        try:
            await _tick(notify)
        except Exception:  # noqa: BLE001
            log.exception("檢查要不要重啟時出錯")
        try:
            await asyncio.wait_for(_wake.wait(), 10)
        except asyncio.TimeoutError:
            pass


if __name__ == "__main__":
    if sys.argv[1:] != ["now"]:
        sys.exit("用法：python -m jarvis.restart now")

    async def _print(t: str) -> None:
        print(t, flush=True)

    sys.exit(0 if asyncio.run(go(_print)) else 1)
