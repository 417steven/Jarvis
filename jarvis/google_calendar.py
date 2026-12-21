"""Google Calendar 包裝：列事件、找空檔、建立、修改、刪除事件。

google-api-python-client 是同步的，所以對外都包成 asyncio.to_thread。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from googleapiclient.discovery import build

from .config import settings
from .google_auth import get_credentials

TZ = ZoneInfo(settings.timezone)


def _service():
    return build("calendar", "v3", credentials=get_credentials(), cache_discovery=False)


def _parse(dt: str) -> datetime:
    """接受 ISO 8601；沒帶時區就當作本地時區。"""
    d = datetime.fromisoformat(dt)
    return d if d.tzinfo else d.replace(tzinfo=TZ)


def _list_events_sync(start: str, end: str, max_results: int = 50) -> list[dict]:
    res = (
        _service()
        .events()
        .list(
            calendarId=settings.calendar_id,
            timeMin=_parse(start).isoformat(),
            timeMax=_parse(end).isoformat(),
            singleEvents=True,
            orderBy="startTime",
            maxResults=max_results,
        )
        .execute()
    )
    out = []
    for e in res.get("items", []):
        out.append(
            {
                "id": e["id"],
                "summary": e.get("summary", "(無標題)"),
                "start": e["start"].get("dateTime", e["start"].get("date")),
                "end": e["end"].get("dateTime", e["end"].get("date")),
                "location": e.get("location", ""),
                "description": (e.get("description") or "")[:300],
                "all_day": "date" in e["start"],
                "recurring": bool(e.get("recurringEventId")),
            }
        )
    return out


def _free_slots_sync(
    start: str, end: str, duration_min: int, day_start: str = "09:00", day_end: str = "18:00"
) -> list[dict]:
    s, e = _parse(start), _parse(end)
    body = {"timeMin": s.isoformat(), "timeMax": e.isoformat(), "items": [{"id": settings.calendar_id}]}
    fb = _service().freebusy().query(body=body).execute()
    busy = [
        (_parse(b["start"]).astimezone(TZ), _parse(b["end"]).astimezone(TZ))
        for b in fb["calendars"][settings.calendar_id]["busy"]
    ]
    ds, de = time.fromisoformat(day_start), time.fromisoformat(day_end)
    dur = timedelta(minutes=duration_min)
    slots: list[dict] = []
    day = s.astimezone(TZ).date()
    while day <= e.astimezone(TZ).date():
        cur = max(datetime.combine(day, ds, TZ), s.astimezone(TZ))
        stop = min(datetime.combine(day, de, TZ), e.astimezone(TZ))
        for bs, be in sorted(busy):
            if be <= cur or bs >= stop:
                continue
            if bs - cur >= dur:
                slots.append({"start": cur.isoformat(), "end": bs.isoformat()})
            cur = max(cur, be)
        if stop - cur >= dur:
            slots.append({"start": cur.isoformat(), "end": stop.isoformat()})
        day += timedelta(days=1)
    return slots


def _when(dt: str) -> dict:
    """'2026-12-20' → 整天事件；有時間 → dateTime。"""
    dt = dt.strip()
    if len(dt) == 10:
        return {"date": dt}
    return {"dateTime": _parse(dt).isoformat(), "timeZone": settings.timezone}


def _create_event_sync(summary: str, start: str, end: str, location: str = "", description: str = "") -> dict:
    body = {
        "summary": summary,
        "location": location,
        "description": description,
        "start": _when(start),
        "end": _when(end),
    }
    e = _service().events().insert(calendarId=settings.calendar_id, body=body).execute()
    return {"id": e["id"], "link": e.get("htmlLink", "")}


def _brief(e: dict) -> dict:
    return {
        "id": e["id"],
        "summary": e.get("summary", "(無標題)"),
        "start": e.get("start", {}).get("dateTime", e.get("start", {}).get("date")),
        "end": e.get("end", {}).get("dateTime", e.get("end", {}).get("date")),
        "location": e.get("location", ""),
        "description": (e.get("description") or "")[:300],
    }


def _get_event_sync(event_id: str) -> dict:
    return _brief(_service().events().get(calendarId=settings.calendar_id, eventId=event_id).execute())


def _update_event_sync(event_id: str, changes: dict) -> dict:
    """只改有給的欄位（patch）。重複事件的 id 是「那一次」的 id，只會改那一次。"""
    body: dict = {}
    for k in ("summary", "location", "description"):
        if k in changes and changes[k] is not None:
            body[k] = changes[k]
    for k in ("start", "end"):
        if changes.get(k):
            body[k] = _when(changes[k])
    e = _service().events().patch(calendarId=settings.calendar_id, eventId=event_id, body=body).execute()
    return _brief(e) | {"link": e.get("htmlLink", "")}


def _delete_event_sync(event_id: str) -> None:
    _service().events().delete(calendarId=settings.calendar_id, eventId=event_id).execute()


async def get_event(*a, **kw):
    return await asyncio.to_thread(_get_event_sync, *a, **kw)


async def update_event(*a, **kw):
    return await asyncio.to_thread(_update_event_sync, *a, **kw)


async def delete_event(*a, **kw):
    return await asyncio.to_thread(_delete_event_sync, *a, **kw)


async def list_events(*a, **kw):
    return await asyncio.to_thread(_list_events_sync, *a, **kw)


async def free_slots(*a, **kw):
    return await asyncio.to_thread(_free_slots_sync, *a, **kw)


async def create_event(*a, **kw):
    return await asyncio.to_thread(_create_event_sync, *a, **kw)
