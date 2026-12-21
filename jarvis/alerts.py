"""主動找主人：緊急通知、定時提醒、行程前提醒（免費版：Telegram 🚨 訊息 + 語音訊息）。

- alert(text)：馬上送出。Telegram 傳 🚨 文字 + 一段語音；操作介面活動欄也會出現。
- 定時提醒存在 data/reminders.json，JARVIS 重開也不會丟；關機期間錯過的，開機後補發（標註延遲）。
- 行程前提醒：每分鐘看一次 Google 行事曆，非整天的行程在開始前 EVENT_REMINDER_MINUTES 分鐘提醒一次。
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta
from typing import Awaitable, Callable

from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)

# main.py 設定：send(text) 會送到操作介面 + Telegram 文字 + Telegram 語音
sender: Callable[[str], Awaitable[None]] | None = None

REMINDERS = settings.data_dir / "reminders.json"
REMINDED = settings.data_dir / "event_reminded.json"
MISSED_LIMIT = timedelta(hours=12)  # 關機太久錯過的提醒就不補了


def _tz():
    from .google_calendar import TZ

    return TZ


def _now() -> datetime:
    return datetime.now(_tz())


def _parse(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=_tz())


async def alert(text: str) -> bool:
    """送出 🚨 通知；回傳是否有送出去。"""
    if not sender:
        log.warning("alert 沒有 sender：%s", text)
        return False
    await sender("🚨 " + text.strip())
    return True


# ---------- 定時提醒 ----------
def _load() -> list[dict]:
    return read_json(REMINDERS, []) or []


def add_reminder(when: str, message: str) -> dict:
    at = _parse(when)
    if at <= _now() - timedelta(minutes=1):
        raise ValueError(f"時間 {at:%Y-%m-%d %H:%M} 已經過了")
    r = {"id": uuid.uuid4().hex[:6], "at": at.isoformat(), "message": message.strip(), "created": _now().isoformat()}
    items = _load()
    items.append(r)
    items.sort(key=lambda x: x["at"])
    write_json(REMINDERS, items)
    return r


def list_reminders() -> list[dict]:
    return _load()


def cancel_reminder(rid: str) -> dict | None:
    items = _load()
    hit = next((r for r in items if r["id"] == rid), None)
    if hit:
        write_json(REMINDERS, [r for r in items if r["id"] != rid])
    return hit


async def _fire_due() -> None:
    items = _load()
    now = _now()
    due = [r for r in items if _parse(r["at"]) <= now]
    if not due:
        return
    for r in due:
        late = now - _parse(r["at"])
        if late > MISSED_LIMIT:
            log.info("提醒 %s 已過期太久，不補發", r["id"])
            continue
        note = f"（JARVIS 剛重開，晚了 {int(late.total_seconds() // 60)} 分鐘）" if late > timedelta(minutes=2) else ""
        await alert(f"老闆，提醒你：{r['message']}{note}")
    # 送完才刪：送到一半當機的話，重開後會再送一次，不會漏
    left = {r["id"] for r in due}
    write_json(REMINDERS, [r for r in _load() if r["id"] not in left])


# ---------- 行程前提醒 ----------
async def _event_reminders() -> None:
    lead = settings.event_reminder_minutes
    if lead <= 0:
        return
    from . import google_auth
    from . import google_calendar as gcal

    if google_auth.status() != "ok":
        return
    now = _now()
    events = await gcal.list_events(now.isoformat(), (now + timedelta(minutes=lead + 1)).isoformat())
    done: dict[str, str] = read_json(REMINDED, {}) or {}
    changed = False
    for e in events:
        if e.get("all_day"):
            continue
        start = _parse(e["start"])
        key = f"{e['id']}@{e['start']}"
        if key in done or start < now - timedelta(minutes=1):
            continue
        mins = max(0, round((start - now).total_seconds() / 60))
        where = f"，地點：{e['location']}" if e.get("location") else ""
        when = "現在開始" if mins == 0 else f"{mins} 分鐘後（{start:%H:%M}）開始"
        await alert(f"老闆，「{e['summary']}」{when}{where}。")
        done[key] = now.isoformat()
        changed = True
    # 只留最近兩天的紀錄
    cutoff = now - timedelta(days=2)
    pruned = {k: v for k, v in done.items() if _parse(v) > cutoff}
    if changed or len(pruned) != len(done):
        write_json(REMINDED, pruned)


# ---------- 出門提醒：行程有地點時，依交通時間提醒該出門了 ----------
LEAVE_PLAN = settings.data_dir / "leave_plan.json"
_VIRTUAL = ("http", "meet.google", "zoom", "teams", "webex", "線上", "online", "視訊")


async def _leave_reminders() -> None:
    from . import google_auth
    from . import google_calendar as gcal
    from . import maps

    if not (maps.configured() and settings.maps_home) or google_auth.status() != "ok":
        return
    now = _now()
    events = await gcal.list_events(now.isoformat(), (now + timedelta(hours=4)).isoformat())
    plan: dict[str, dict] = read_json(LEAVE_PLAN, {}) or {}
    changed = False
    for e in events:
        loc = (e.get("location") or "").strip()
        if e.get("all_day") or not loc or any(v in loc.lower() for v in _VIRTUAL):
            continue
        start = _parse(e["start"])
        if start <= now:
            continue
        key = f"{e['id']}@{e['start']}"
        p = plan.get(key)
        # 第一次看到就算一次；還沒提醒的話每小時重算（路況會變），每個行程最多查幾次
        stale = p and not p.get("alerted") and now - _parse(p["computed_at"]) > timedelta(minutes=60)
        if not p or stale:
            try:
                r = await maps.route(settings.maps_home, loc, settings.maps_default_mode, arrive_by=start)
            except Exception as ex:  # noqa: BLE001
                log.warning("出門提醒：算不出到「%s」的路線：%s", loc, ex)
                plan[key] = {"computed_at": now.isoformat(), "alerted": True, "error": str(ex)[:200]}  # 不再重試
                changed = True
                continue
            first = next((s for s in r.get("steps", []) if s.get("line")), None)
            how = f"，先搭{first['line']}（{first['from']}上車）" if first else ""
            plan[key] = {
                "computed_at": now.isoformat(), "alerted": bool(p and p.get("alerted")),
                "minutes": r["minutes"], "how": how, "link": r["link"],
                "leave_at": (start - timedelta(minutes=r["minutes"] + settings.maps_leave_buffer)).isoformat(),
            }
            changed = True
            p = plan[key]
        if p.get("alerted") or p.get("minutes", 0) <= 5:  # 走路 5 分鐘內的不用提醒
            continue
        if now >= _parse(p["leave_at"]):
            mode = {"transit": "搭大眾運輸", "drive": "開車", "walk": "走路", "bicycle": "騎腳踏車", "scooter": "騎車"}.get(
                settings.maps_default_mode, "")
            late = "，現在出發可能會有點趕" if now > _parse(p["leave_at"]) + timedelta(minutes=5) else ""
            await alert(
                f"老闆，該出門了：「{e['summary']}」{start:%H:%M} 在 {loc}，{mode}約 {p['minutes']} 分鐘{p['how']}{late}。\n"
                f"路線：{p['link']}"
            )
            p["alerted"] = True
            changed = True
    cutoff = now - timedelta(days=1)
    pruned = {k: v for k, v in plan.items() if _parse(v["computed_at"]) > cutoff}
    if changed or len(pruned) != len(plan):
        write_json(LEAVE_PLAN, pruned)


async def run(interval: int = 20) -> None:
    """背景迴圈：定時提醒每 interval 秒看一次，行程每 60 秒看一次。"""
    tick = 0
    while True:
        try:
            await _fire_due()
        except Exception:  # noqa: BLE001
            log.exception("提醒送出失敗")
        if tick % max(1, 60 // interval) == 0:
            try:
                await _event_reminders()
            except Exception:  # noqa: BLE001
                log.exception("行程提醒失敗")
            try:
                await _leave_reminders()
            except Exception:  # noqa: BLE001
                log.exception("出門提醒失敗")
        tick += 1
        await asyncio.sleep(interval)
