"""Google Maps（Routes API + Places API (New)）：查路線／交通時間、找地點，並依行程地點提醒出門。

- 金鑰放 .env 的 GOOGLE_MAPS_API_KEY（用 scripts/set_secret.sh 填）。
- MAPS_HOME：預設出發地（例如實驗室地址）。出門提醒用它當起點；沒設就不做出門提醒。
- 每次查詢都附上 Google Maps 連結，點了會開手機的地圖 App。
"""
from __future__ import annotations

import logging
from datetime import datetime
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx

from .config import settings

log = logging.getLogger(__name__)
ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
MODES = {"transit": "TRANSIT", "drive": "DRIVE", "walk": "WALK", "bicycle": "BICYCLE", "scooter": "TWO_WHEELER"}
_URL_MODE = {"TRANSIT": "transit", "DRIVE": "driving", "WALK": "walking", "BICYCLE": "bicycling", "TWO_WHEELER": "driving"}


def configured() -> bool:
    return bool(settings.google_maps_api_key)


def directions_link(origin: str, destination: str, mode: str = "TRANSIT") -> str:
    q = {"api": "1", "origin": origin, "destination": destination, "travelmode": _URL_MODE.get(mode, "transit")}
    return "https://www.google.com/maps/dir/?" + urlencode(q)


def _secs(d: str | None) -> int:
    return int(float((d or "0s").rstrip("s")))


async def _post(url: str, body: dict, field_mask: str) -> dict:
    headers = {"X-Goog-Api-Key": settings.google_maps_api_key, "X-Goog-FieldMask": field_mask}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(url, json=body, headers=headers)
    if r.status_code != 200:
        try:
            msg = r.json().get("error", {}).get("message", r.text)
        except Exception:  # noqa: BLE001
            msg = r.text
        raise RuntimeError(f"Google Maps API 錯誤 {r.status_code}：{msg[:300]}")
    return r.json()


async def route(
    origin: str, destination: str, mode: str = "transit",
    depart_at: datetime | None = None, arrive_by: datetime | None = None,
) -> dict:
    """查一條路線。回傳分鐘數、距離、（大眾運輸）每一段怎麼搭，以及地圖連結。"""
    if not configured():
        raise RuntimeError("還沒設定 GOOGLE_MAPS_API_KEY")
    tm = MODES.get(mode.lower(), mode.upper())
    body: dict = {
        "origin": {"address": origin},
        "destination": {"address": destination},
        "travelMode": tm,
        "languageCode": "zh-TW",
        "regionCode": "TW",
        "units": "METRIC",
    }
    if tm in ("DRIVE", "TWO_WHEELER"):
        body["routingPreference"] = "TRAFFIC_AWARE"
    if arrive_by and tm == "TRANSIT":  # 只有大眾運輸支援「幾點前抵達」
        body["arrivalTime"] = arrive_by.isoformat()
    elif depart_at:
        body["departureTime"] = depart_at.isoformat()
    mask = ",".join([
        "routes.duration", "routes.distanceMeters", "routes.localizedValues",
        "routes.legs.steps.travelMode", "routes.legs.steps.staticDuration",
        "routes.legs.steps.transitDetails",
    ])
    data = await _post(ROUTES_URL, body, mask)
    routes = data.get("routes") or []
    if not routes:
        raise RuntimeError("找不到路線（地點可能太模糊，或這種交通方式到不了）")
    r = routes[0]
    out: dict = {
        "mode": tm,
        "minutes": round(_secs(r.get("duration")) / 60),
        "distance_km": round((r.get("distanceMeters") or 0) / 1000, 1),
        "link": directions_link(origin, destination, tm),
    }
    if tm == "TRANSIT":
        steps = []
        for leg in r.get("legs", []):
            for s in leg.get("steps", []):
                td = s.get("transitDetails")
                if td:
                    stops = td.get("stopDetails", {})
                    line = td.get("transitLine", {})
                    steps.append({
                        "line": line.get("nameShort") or line.get("name"),
                        "vehicle": (line.get("vehicle") or {}).get("name", {}).get("text"),
                        "from": (stops.get("departureStop") or {}).get("name"),
                        "to": (stops.get("arrivalStop") or {}).get("name"),
                        "depart": (td.get("localizedValues") or {}).get("departureTime", {}).get("time", {}).get("text"),
                        "arrive": (td.get("localizedValues") or {}).get("arrivalTime", {}).get("time", {}).get("text"),
                        "stops": td.get("stopCount"),
                        "headsign": td.get("headsign"),
                    })
                elif s.get("travelMode") == "WALK":
                    mins = round(_secs(s.get("staticDuration")) / 60)
                    if steps and steps[-1].get("walk_min") is not None:
                        steps[-1]["walk_min"] += mins
                    elif mins:
                        steps.append({"walk_min": mins})
        out["steps"] = steps
    return out


async def search_places(query: str, open_now: bool = False, min_rating: float | None = None, limit: int = 5) -> list[dict]:
    """用文字找地點（例如「台大附近的拉麵」）。"""
    if not configured():
        raise RuntimeError("還沒設定 GOOGLE_MAPS_API_KEY")
    body: dict = {"textQuery": query, "languageCode": "zh-TW", "regionCode": "TW", "pageSize": max(1, min(limit, 10))}
    if open_now:
        body["openNow"] = True
    if min_rating:
        body["minRating"] = float(min_rating)
    mask = ",".join([
        "places.displayName", "places.formattedAddress", "places.rating", "places.userRatingCount",
        "places.currentOpeningHours.openNow", "places.currentOpeningHours.weekdayDescriptions",
        "places.regularOpeningHours.weekdayDescriptions", "places.priceLevel", "places.googleMapsUri",
    ])
    data = await _post(PLACES_URL, body, mask)
    out = []
    places = data.get("places", [])
    wd = datetime.now(ZoneInfo(settings.timezone)).weekday()  # Places 的 weekdayDescriptions 從星期一開始
    for p in places:
        days = (p.get("currentOpeningHours") or {}).get("weekdayDescriptions") or \
            (p.get("regularOpeningHours") or {}).get("weekdayDescriptions") or []
        hours = {"hours_today": days[wd] if len(days) == 7 else None}
        if len(places) <= 2 and days:  # 只找一兩間時才給整週（省 token）
            hours["hours_week"] = days
        out.append({**hours,
            "name": (p.get("displayName") or {}).get("text"),
            "address": p.get("formattedAddress"),
            "rating": p.get("rating"),
            "reviews": p.get("userRatingCount"),
            "open_now": (p.get("currentOpeningHours") or {}).get("openNow"),
            "price": p.get("priceLevel"),
            "link": p.get("googleMapsUri"),
        })
    return out
