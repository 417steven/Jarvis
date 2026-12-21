"""電話規則：主人自訂「什麼時候、什麼事發生就打給我」，或改成自動放音樂（music）。由程式監看觸發，不用模型判斷、不花 token。

觸發種類（trigger）：time 時間、session Claude session、mail Gmail 新信、calendar 行程開始前、
gpu 顯卡空出來、host 主機上線／離線、notice JARVIS 的任何通知含某些字。
規則和待撥清單存在 data/call_rules.json，重啟不會忘。沒有某種規則就不會去查那種東西。
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from datetime import datetime, timedelta

from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)
MAX_RULES, MAX_PER_HOUR = 30, 6   # 一小時最多自動打幾通：規則寫太寬時不會被電話轟炸，超過的只顯示通知
LATE = timedelta(minutes=30)      # 關機錯過的時間規則，晚這麼久以內才補打；待撥的也只留這麼久
DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
EVENTS = ("done", "asks", "waiting", "failed")
_db: dict | None = None
_deliver = None
_bg: set[asyncio.Task] = set()
_dialing = False
_fails: dict[str, int] = {}


def _file():
    return settings.data_dir / "call_rules.json"


def db() -> dict:
    global _db
    if _db is None:
        _db = {"rules": [], "queue": [], "rang": [], **(read_json(_file(), {}) or {})}
    return _db


def save() -> None:
    write_json(_file(), db())


def rules(trigger: str = "") -> list[dict]:
    return [r for r in db()["rules"] if not trigger or (r["trigger"] == trigger and r["on"])]


def _now() -> datetime:
    from .alerts import _now as n

    return n()


def quiet_until() -> datetime | None:
    """主人說「幾點前不要打給我」：還沒到就回傳那個時間。"""
    try:
        d = datetime.fromisoformat(str(db().get("quiet_until") or ""))
    except ValueError:
        return None
    return d if d > _now() else None


def set_quiet(at: str) -> str:
    """at：HH:MM（下一次到這個時間）、完整時間、或 off。這段時間自動電話都不打，只留通知；主人自己設的鬧鐘（time 規則）照打。"""
    at = str(at or "").strip()
    if at.lower() in ("", "off", "none", "cancel"):
        db().pop("quiet_until", None)
        save()
        return "勿擾取消了"
    now = _now()
    try:
        d = datetime.fromisoformat(at)
        d = d if d.tzinfo else d.replace(tzinfo=now.tzinfo)
    except ValueError:
        h, m = map(int, _clock(at).split(":"))
        d = now.replace(hour=h, minute=m, second=0, microsecond=0)
        d += timedelta(days=1) if d <= now else timedelta()
    if not now < d <= now + timedelta(days=7):
        raise ValueError("勿擾的結束時間要在現在之後、一週以內")
    db()["quiet_until"] = d.isoformat()
    save()
    return f"{d:%m/%d %H:%M} 前不自動打電話（只留通知）；你自己設的定時電話照打"


def _say(en: str, zh: str) -> str:
    from .tools import _say as s

    return s(en, zh)


# ---------- 新增、說明 ----------
def _next(clock: str, days: list[int], after: datetime) -> str:
    h, m = map(int, clock.split(":"))
    for i in range(8):
        d = (after + timedelta(days=i)).replace(hour=h, minute=m, second=0, microsecond=0)
        if d > after and d.weekday() in days:
            return d.isoformat()
    raise ValueError("算不出下一次的時間")


def _clock(s: str) -> str:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s.strip())
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        raise ValueError(f"時間「{s}」看不懂，用 HH:MM（24 小時制）")
    return f"{int(m[1]):02d}:{m[2]}"


def _split(s) -> list[str]:
    return [x.strip().lower() for x in re.split(r"[,，、|]", str(s or "")) if x.strip()]


async def _hosts() -> dict[str, dict]:
    from . import gpu

    return {h["host"].lower(): h for h in (await gpu.status())["hosts"]}


def _free(h: dict) -> int:
    """空著的卡：使用率和記憶體都在 8% 以下（跟裝置面板同一個標準）。"""
    return sum(1 for g in h.get("gpus") or [] if (g.get("util") or 0) <= 8 and (g.get("mem_used") or 0) <= 0.08 * (g.get("mem_total") or 1))


async def add(a: dict) -> dict:
    """檢查參數並存起來；有問題丟 ValueError（訊息會給大腦看）。"""
    from . import alerts

    if len(db()["rules"]) >= MAX_RULES:
        raise ValueError(f"已經有 {MAX_RULES} 條規則，先刪掉用不到的")
    trig, match = str(a.get("trigger") or ""), str(a.get("match") or "").strip()
    r = {"id": uuid.uuid4().hex[:5], "trigger": trig, "match": match, "on": True, "repeat": bool(a.get("repeat")),
         "say": " ".join(str(a.get("say") or "").split())[:300], "cooldown": max(1, int(a.get("cooldown") or 10)), "last": 0, "count": 0}
    if a.get("hours"):
        p = str(a["hours"]).split("-")
        if len(p) != 2:
            raise ValueError("hours 要像 09:00-23:00")
        r["hours"] = [_clock(p[0]), _clock(p[1])]
    if a.get("music"):
        r.update(music=str(a["music"]).strip()[:100], music_kind=str(a.get("music_kind") or "playlist"))
        if r["music_kind"] not in ("track", "album", "artist", "playlist", "my_playlist"):
            raise ValueError("music_kind 用 playlist、my_playlist、track、album、artist")
        if a.get("volume") is not None:
            r["volume"] = max(5, min(100, int(a["volume"])))
    if trig == "time":
        at, now = str(a.get("at") or "").strip(), _now()
        if re.fullmatch(r"\d{1,2}:\d{2}", at):
            want = _split(a.get("days"))
            if {"daily", "everyday"} & set(want):
                days = list(range(7))
            elif "weekdays" in want:
                days = [0, 1, 2, 3, 4]
            elif "weekend" in want:
                days = [5, 6]
            elif any(d[:3] not in DAYS for d in want):
                raise ValueError("days 用 daily／weekdays／weekend 或 mon,tue,…")
            else:
                days = sorted({DAYS[d[:3]] for d in want}) or list(range(7))
            r.update(clock=_clock(at), days=days, repeat=bool(want) and a.get("repeat") is not False)
            r["next"] = _next(r["clock"], days, now)
        else:
            try:
                t = alerts._parse(at)
            except ValueError:
                raise ValueError("at 用 HH:MM，或 2026-12-21T15:00 這種時間") from None
            if t <= now:
                raise ValueError(f"{t:%m/%d %H:%M} 已經過了")
            r.update(next=t.isoformat(), repeat=False)
    elif trig == "session":
        ev = _split(a.get("events")) or ["done"]
        if set(ev) - set(EVENTS):
            raise ValueError("events 只能是 " + "、".join(EVENTS))
        r.update(match=match or "*", host=str(a.get("host") or "").lower(), events=ev, minutes=int(5 if a.get("minutes") is None else a["minutes"]))
    elif trig == "mail":
        if not match:
            raise ValueError("match 要填 Gmail 搜尋語法，例如 from:教授名字 或 subject:錄取")
        from . import gmail

        try:
            r["seen"] = [m["id"] for m in await gmail.search(f"({match}) newer_than:2d", 25)]  # 現在已經有的信不算
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"查不了 Gmail：{str(e)[:150]}") from None
    elif trig == "calendar":
        r.update(match=match or "*", minutes=max(1, min(600, int(a.get("minutes") or 10))), seen=[])
    elif trig in ("gpu", "host"):
        have, h = await _hosts(), str(a.get("host") or match).lower()
        if h not in have:
            raise ValueError("host 要是其中一台：" + "、".join(have))
        r.update(host=h, hits=0)
        if trig == "gpu":
            n = r["gpus"] = max(1, int(a.get("gpus") or 1))
            if len(have[h].get("gpus") or []) < n and have[h]["ok"]:
                raise ValueError(f"{h} 沒有 {n} 張顯卡")
            met = have[h]["ok"] and _free(have[h]) >= n
        else:
            r["state"] = st = str(a.get("state") or "offline").lower()
            if st not in ("offline", "online"):
                raise ValueError("state 用 offline 或 online")
            met = have[h]["ok"] == (st == "online")
        if met and not r["repeat"]:
            raise ValueError("現在就已經是這個狀態了，所以沒有建立規則。直接告訴主人；要「下一次再發生時」才打，用 repeat=true")
        r["met"] = met
    elif trig == "notice":
        if not _split(match) or any(len(w) < 2 for w in _split(match)):
            raise ValueError("match 要填通知裡會出現的字（至少兩個字，可用逗號分開寫好幾個）")
    else:
        raise ValueError("trigger 要是 time、session、mail、calendar、gpu、host、notice 其中之一")
    if any(all(x.get(k) == r.get(k) for k in ("trigger", "match", "host", "events", "clock", "days", "next", "gpus", "state", "minutes", "music")) for x in db()["rules"]):
        raise ValueError("已經有一模一樣的規則了")
    db()["rules"].append(r)
    save()
    return r


def describe(r: dict) -> str:
    m, t = r["match"], r["trigger"]
    if t == "time":
        d = r.get("days")
        day = "" if not d or not r["repeat"] else "每天" if len(d) == 7 else "平日" if d == [0, 1, 2, 3, 4] else "每週" + "、".join("一二三四五六日"[i] for i in d)
        s = f"{day} {r['clock']}" if day else f"{datetime.fromisoformat(r['next']):%m/%d %H:%M}"
    elif t == "session":
        ev = "或".join({"done": "做完", "asks": "問你問題", "waiting": "等你確認", "failed": "失敗或中斷"}[e] for e in r["events"])
        s = ("任何 session" if m == "*" else f"名稱含「{m}」的 session") + (f"（{r['host']}）" if r["host"] else "") + ev
        s += f"（做了 {r['minutes']} 分鐘以上）" if "done" in r["events"] and r["minutes"] else ""
    else:
        s = {"mail": lambda: f"Gmail 有新信符合「{m}」", "calendar": lambda: f"{'任何行程' if m == '*' else f'行程含「{m}」'}開始前 {r['minutes']} 分鐘",
             "gpu": lambda: f"{r['host']} 空出 {r['gpus']} 張顯卡", "host": lambda: f"{r['host']} {'上線' if r['state'] == 'online' else '離線'}",
             "notice": lambda: f"JARVIS 的通知出現「{m}」"}[t]()
    s = f"{s.strip()} → " + (f"放音樂「{r['music']}」" if r.get("music") else "打給你")
    if not r["repeat"]:
        s += "（一次）"
    return s + (f"，只在 {'-'.join(r['hours'])}" if r.get("hours") else "") + ("" if r["on"] else "［暫停中］")


def change(rid: str, action: str) -> dict:
    r = next((x for x in db()["rules"] if x["id"] == rid), None)
    if not r:
        raise ValueError("找不到這條規則，先用 action=list 看 id")
    if action == "remove":
        db()["rules"].remove(r)
    else:
        r["on"] = action == "resume"
        if r["on"] and r.get("clock"):
            r["next"] = _next(r["clock"], r["days"], _now())
    save()
    return r


# ---------- 觸發 ----------
def _spawn(coro) -> None:
    t = asyncio.get_running_loop().create_task(coro)
    _bg.add(t)

    def done(x: asyncio.Task) -> None:
        _bg.discard(x)
        if not x.cancelled() and x.exception():
            log.error("電話規則執行失敗", exc_info=x.exception())

    t.add_done_callback(done)


async def _note(text: str, speak: str = "") -> None:
    if _deliver:
        await _deliver(text, speak, [])


def fire(r: dict, msg: str, hint: str = "") -> bool:
    """條件成立。msg：電話接通要說的；hint：給大腦的背景（不放外人寫的內容）。"""
    now, t = _now(), time.time()
    if not r["on"] or t - r["last"] < r["cooldown"] * 60:
        return False
    text = r["say"] or msg
    q = quiet_until()
    if q and r["trigger"] != "time" and not r.get("music"):  # 主人說這段時間不要打（2026-12-21：他要睡覺）
        _spawn(_note(f"🔕 你說 {q:%H:%M} 前不要打電話，這次只通知：{describe(r)}\n{msg}"))
        return False
    if r.get("hours"):
        a, b, c = *r["hours"], f"{now:%H:%M}"
        if not (a <= c < b if a <= b else c >= a or c < b):
            if r.get("music"):
                return False
            _spawn(_note(f"🔕 電話規則成立，但不在你設定的時段（{a}-{b}），所以沒打：{describe(r)}\n{msg}"))
            return False
    r.update(last=t, count=r["count"] + 1)
    if not r["repeat"]:
        db()["rules"].remove(r)
    if r.get("music"):
        save()
        _spawn(_play(r))
        return True
    d = db()
    d["rang"] = [x for x in d["rang"] if t - x < 3600]
    if len(d["rang"]) >= MAX_PER_HOUR:
        save()
        _spawn(_note(f"🔕 這一小時已經自動打了 {MAX_PER_HOUR} 通，這次只通知：{text}", text))
        return False
    d["rang"].append(t)
    d["queue"].append({"msg": text, "label": describe(r), "t": t})
    save()
    from . import live

    live._notes.append(f"- 剛依主人的電話規則打給他（{describe(r)}）{'：' + hint if hint else ''}")
    _spawn(_drain())
    return True


async def _play(r: dict) -> None:
    """放音樂的規則：通話中不放；放不出來要說。"""
    from . import sipcall, spotify

    if sipcall.in_call():
        await _note(f"🎵 正在通話，這次沒有放音樂：{describe(r)}")
        return
    try:
        res = await spotify.play(r["music"], r["music_kind"])
        if r.get("volume"):
            try:
                await spotify.control("volume", r["volume"])
            except Exception:  # noqa: BLE001  有些裝置不能調音量
                pass
    except Exception as e:  # noqa: BLE001
        await _note(f"🎵 音樂規則成立但放不出來（{str(e)[:120]}）：{describe(r)}")
        return
    p = res["playing"]
    await _note(f"🎵 {describe(r)}\n正在播：{p.get('name', r['music']) if isinstance(p, dict) else r['music']}（{res['device']}）", r["say"])


async def _drain() -> None:
    """一通一通打；打完才從清單拿掉，中途重啟會接著打。"""
    global _dialing
    if _dialing:
        return
    _dialing = True
    from . import whendone

    try:
        while db()["queue"]:
            q = db()["queue"][0]
            if time.time() - q["t"] > LATE.total_seconds():
                ok, res = False, "隔太久，不打了"
            else:
                ok, res = await whendone.dial(q["msg"], force=True)  # 勿擾在 fire() 就擋過了
            db()["queue"].remove(q)
            save()
            await _note(f"📞 {q['label']}：{'已經打給你' if ok else '沒打通'}（{res.splitlines()[0] if res else ''}）\n{q['msg']}", "" if ok else q["msg"])
    finally:
        _dialing = False


# ---------- 事件來源 ----------
def on_session(host: str, name: str, sid: str, event: str, secs: float = 0, files: bool = False) -> None:
    """session 有事（done／asks／waiting／failed）。已經用 call_when_done 登記的由它打，不重複。"""
    from . import session_alerts, whendone

    called = any(p["sid"] == sid for p in whendone.items())
    rang = db().setdefault("sess", {})
    for k in [k for k, v in rang.items() if time.time() - v > 86400]:
        rang.pop(k)
    for r in rules("session"):
        if called and not r.get("music"):
            continue
        if not r.get("music") and time.time() - rang.get(sid, 0) < r["cooldown"] * 60:
            continue  # 這個 session 剛因為別條規則打過：規則重疊（專案名稱＋「任何 session」）時不要輪流打
        done = "done" in r["events"] and (event == "done" or (event == "asks" and "asks" not in r["events"]))  # 停下來問你，也算做完一段
        if not (done or event in r["events"]) or (r["match"] != "*" and r["match"].lower() not in name.lower()) or (r["host"] and r["host"] != host.lower()):
            continue
        if done:
            st = (session_alerts._board_cur.get(f"{host}:{sid}") or {}).get("status")
            if secs < r["minutes"] * 60 or (st == "shell" and not files):  # 背景還有程式在跑：只是中途回報
                continue
        msg = {"done": _say(f"Sir, {name} has finished." + (" The file is in your preview box." if files else ""), f"老闆，{name} 做完了。" + ("檔案已經放到預覽框。" if files else "")),
               "asks": _say(f"Sir, {name} has a question for you.", f"老闆，{name} 有問題要問你。"),
               "waiting": _say(f"Sir, {name} is waiting for your approval.", f"老闆，{name} 在等你確認。"),
               "failed": _say(f"Sir, {name} has stopped unexpectedly.", f"老闆，{name} 中途停掉了。")}[event]
        if fire(r, msg) and not r.get("music"):
            called = True  # 同一件事只打一通；放音樂的規則照樣算
            rang[sid] = time.time()
            save()


def on_notice(text: str) -> None:
    if not text or text[0] in "📞🔕🎵":  # 電話自己的通知不能再觸發電話
        return
    called = False
    for r in rules("notice"):
        if called and not r.get("music"):
            continue
        if any(w in text.lower() for w in _split(r["match"])):
            line = re.sub(r"https?://\S+", "", text.splitlines()[0]).strip(" 🚨✅❌⚠️🛰️📎❓⏸️⏹️🔐")[:120]
            if fire(r, _say(f"Sir, you asked me to call about this: {line}", f"老闆，你要我打給你的事：{line}")) and not r.get("music"):
                called = True


def _due_time() -> None:
    now = _now()
    for r in rules("time"):
        at = datetime.fromisoformat(r["next"])
        if at > now:
            continue
        if r["repeat"]:
            r["next"] = _next(r["clock"], r["days"], now)
        if now - at <= LATE:
            r["last"] = 0  # 時間規則不受間隔限制
            fire(r, _say(f"Sir, it's {at:%H:%M}. This is the call you asked for.", f"老闆，現在 {at:%H:%M}，你要我這時候打給你。"))
        elif not r["repeat"]:
            db()["rules"].remove(r)
        save()


async def _mail() -> None:
    from . import gmail

    for r in rules("mail"):
        new = [m for m in await gmail.search(f"({r['match']}) newer_than:2d", 25) if m["id"] not in r["seen"]]
        if not new:
            continue
        who = re.sub(r"\s*<.*?>|\"", "", new[0]["from"]).strip()[:40]
        subj = new[0]["subject"][:80]
        if time.time() - r["last"] < r["cooldown"] * 60:
            continue  # 間隔內：先不記成看過，等一下再一起打
        r["seen"] = ([m["id"] for m in new] + r["seen"])[:100]
        more = len(new) - 1
        fire(r, _say(f"Sir, new mail from {who}: {subj}." + (f" And {more} more." if more else ""), f"老闆，{who} 寄來新信：{subj}。" + (f"另外還有 {more} 封。" if more else "")),
             "有新信，主人要問內容就用 Gmail 工具查：" + r["match"])
        save()


async def _calendar() -> None:
    from . import google_calendar as gcal
    from .alerts import _parse

    rs = rules("calendar")
    now = _now()
    evs = await gcal.list_events(now.isoformat(), (now + timedelta(minutes=max(r["minutes"] for r in rs) + 1)).isoformat())
    for r in rs:
        for e in evs:
            if e.get("all_day"):
                continue
            start, key = _parse(e["start"]), f"{e['id']}@{e['start']}"
            if key in r["seen"] or start < now or start > now + timedelta(minutes=r["minutes"]) or (r["match"] != "*" and r["match"].lower() not in e["summary"].lower()):
                continue
            mins = max(0, round((start - now).total_seconds() / 60))
            r["seen"], r["last"] = [key, *r["seen"]][:50], 0
            fire(r, _say(f"Sir, {e['summary']} starts in {mins} minutes.", f"老闆，「{e['summary']}」{mins} 分鐘後開始。"))
            save()
            if not r["repeat"]:
                break


async def _machines() -> None:
    have = await _hosts()
    for r in rules("gpu") + rules("host"):
        h = have.get(r["host"])
        if not h:
            continue
        if r["trigger"] == "gpu":
            if not h["ok"]:
                continue  # 連不到：不知道，不算也不重置
            met, need = _free(h) >= r["gpus"], 2
        else:
            met, need = h["ok"] == (r["state"] == "online"), 3  # 網路閃一下不算
        r["hits"] = r["hits"] + 1 if met != r["met"] else 0
        if r["hits"] < need:
            continue
        r.update(met=met, hits=0)
        if met:
            n, on = r["host"], r.get("state") == "online"
            fire(r, _say(f"Sir, {n} now has {_free(h)} free GPUs.", f"老闆，{n} 現在有 {_free(h)} 張顯卡空著。") if r["trigger"] == "gpu"
                 else _say(f"Sir, {n} is {'back online' if on else 'offline'}.", f"老闆，{n} {'上線了' if on else '離線了'}。"))
        save()


async def _poll(name: str, kinds: tuple[str, ...], fn) -> None:
    if not any(rules(k) for k in kinds):
        return
    try:
        await fn()
        _fails[name] = 0
    except Exception as e:  # noqa: BLE001
        _fails[name] = _fails.get(name, 0) + 1
        log.warning("電話規則：檢查%s失敗（第 %d 次）：%s", name, _fails[name], str(e)[:200])
        if _fails[name] == 5:  # 一直失敗要讓主人知道，不能默默不打
            await _note(f"⚠️ 電話規則查不到{name}，已經連續 5 次失敗，相關的電話暫時不會打：{str(e)[:150]}", _say(f"Sir, my call rules can't check your {name}.", f"老闆，電話規則現在查不到{name}。"))


async def _notices() -> None:
    from .events import bus

    q = bus.subscribe()
    try:
        while True:
            ev = await q.get()
            if ev.get("type") == "notice":
                try:
                    on_notice(str(ev.get("text") or ""))
                except Exception:  # noqa: BLE001
                    log.exception("電話規則：處理通知失敗")
    finally:
        bus.unsubscribe(q)


async def run(deliver, interval: int = 15) -> None:
    global _deliver
    _deliver = deliver
    _spawn(_notices())
    if db()["queue"]:
        _spawn(_drain())
    tick = 0
    while True:
        try:
            _due_time()
        except Exception:  # noqa: BLE001
            log.exception("電話規則：時間檢查失敗")
        if tick % 4 == 0:
            await _poll("行事曆", ("calendar",), _calendar)
            await _poll("主機狀態", ("gpu", "host"), _machines)
        if tick % 8 == 0:
            await _poll("Gmail", ("mail",), _mail)
        tick += 1
        await asyncio.sleep(interval)
