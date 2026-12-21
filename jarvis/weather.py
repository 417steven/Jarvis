"""操作介面上的天氣小卡：台北、台中的即時天氣（Open-Meteo，免金鑰）。

送出去的只有城市的經緯度，沒有主人的任何資料。結果快取 10 分鐘；抓不到就回上一次的。
"""
from __future__ import annotations

import time

import httpx

from .config import settings

CITIES = [("台北", 25.04, 121.56), ("台中", 24.15, 120.67)]
TTL = 600
_cache: dict = {"t": 0.0, "data": None}


async def current() -> dict:
    if _cache["data"] and time.time() - _cache["t"] < TTL:
        return _cache["data"]
    params = {
        "latitude": ",".join(str(c[1]) for c in CITIES),
        "longitude": ",".join(str(c[2]) for c in CITIES),
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,is_day",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "timezone": settings.timezone,
        "forecast_days": 1,
    }
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get("https://api.open-meteo.com/v1/forecast", params=params)
            r.raise_for_status()
            rows = r.json()
        rows = rows if isinstance(rows, list) else [rows]
        cities = []
        for (name, _, _), row in zip(CITIES, rows):
            cur, day = row["current"], row["daily"]
            cities.append({
                "name": name, "temp": cur["temperature_2m"], "feels": cur["apparent_temperature"],
                "humidity": cur["relative_humidity_2m"], "code": cur["weather_code"], "day": bool(cur["is_day"]),
                "max": day["temperature_2m_max"][0], "min": day["temperature_2m_min"][0],
                "rain": day["precipitation_probability_max"][0],
            })
        _cache.update(t=time.time(), data={"cities": cities, "updated": time.time(), "timezone": settings.timezone})
    except Exception:  # noqa: BLE001 — 網路問題：用舊的，沒有舊的就回空的
        _cache["t"] = time.time() - TTL + 60  # 一分鐘後再試
        if not _cache["data"]:
            return {"cities": [], "updated": 0, "timezone": settings.timezone}
    return _cache["data"]
