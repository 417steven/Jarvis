"""天氣預報工具：Open-Meteo（免費、不用金鑰）＋ OpenStreetMap Nominatim 查地名座標。

（介面上的天氣小卡是 weather.py，跟這個分開。）
WEATHER_HOME：主人家的預設地點（只到區，例如「台北市大安區」），沒指定地點時用它。
送出去的只有地名／經緯度。
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime

import httpx

from .config import settings

UA = {"User-Agent": "jarvis-weather/1.0"}
_geo_cache: dict[str, tuple[float, float, str]] = {}
_last_nominatim = 0.0

# WMO weather code → 中文
_WMO = {
    0: "晴", 1: "大致晴", 2: "多雲", 3: "陰", 45: "霧", 48: "霧",
    51: "毛毛雨", 53: "毛毛雨", 55: "較強毛毛雨", 56: "凍毛毛雨", 57: "凍毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "凍雨", 67: "凍雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "霰", 80: "陣雨", 81: "較強陣雨", 82: "豪大陣雨",
    85: "陣雪", 86: "大陣雪", 95: "雷雨", 96: "雷雨夾冰雹", 99: "強雷雨夾冰雹",
}


class WeatherError(Exception):
    pass


def _wx(code) -> str:
    return _WMO.get(int(code or 0), f"代碼{code}")


def _t(v) -> str:
    return f"{v:.0f}" if v is not None else "?"


async def geocode(place: str) -> tuple[float, float, str]:
    """地名 → (緯度, 經度, 顯示名稱)。先找台灣，找不到再找全世界。"""
    global _last_nominatim
    key = place.strip()
    if key in _geo_cache:
        return _geo_cache[key]
    async with httpx.AsyncClient(timeout=15, headers=UA) as c:
        for extra in ({"countrycodes": "tw"}, {}):
            wait = 1.1 - (time.monotonic() - _last_nominatim)  # Nominatim 規定每秒最多 1 次
            if wait > 0:
                await asyncio.sleep(wait)
            _last_nominatim = time.monotonic()
            r = await c.get("https://nominatim.openstreetmap.org/search",
                            params={"q": key, "format": "jsonv2", "limit": 1, "accept-language": "zh-TW", **extra})
            r.raise_for_status()
            js = r.json()
            if js:
                res = (float(js[0]["lat"]), float(js[0]["lon"]), ",".join(js[0]["display_name"].split(",")[:3]))
                _geo_cache[key] = res
                return res
    raise WeatherError(f"找不到地點「{place}」，換個寫法（例如加上縣市）再試")


def _hm(t: str) -> str:
    d = datetime.fromisoformat(t)
    return d.strftime("%H:%M") if d.date() == datetime.now().date() else d.strftime("%m/%d %H:%M")


def _rainy(prob, mm) -> bool:
    return (mm or 0) >= 0.1 or (prob or 0) >= 50


async def forecast(place: str = "", hours: int = 12, lat: float | None = None, lon: float | None = None) -> str:
    if lat is None or lon is None:
        place = (place or settings.weather_home).strip()
        if not place:
            raise WeatherError("沒有指定地點，也沒設 WEATHER_HOME")
        lat, lon, name = await geocode(place)
    else:
        name = place or f"{lat:.3f},{lon:.3f}"
    hours = max(3, min(int(hours or 12), 48))
    params = {
        "latitude": lat, "longitude": lon, "timezone": settings.timezone, "forecast_hours": 48, "forecast_days": 3,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,weather_code,wind_speed_10m",
        "hourly": "temperature_2m,precipitation_probability,precipitation,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum",
        "minutely_15": "precipitation", "forecast_minutely_15": 16,
    }
    async with httpx.AsyncClient(timeout=20, headers=UA) as c:
        r = await c.get("https://api.open-meteo.com/v1/forecast", params=params)
    if r.status_code != 200:
        raise WeatherError(f"Open-Meteo 回應 {r.status_code}：{r.text[:150]}")
    d = r.json()
    cur, h, dy = d["current"], d["hourly"], d["daily"]

    lines = [f"📍{name}（Open-Meteo 數值模式預報，{_hm(cur['time'])}）",
             f"現在：{_wx(cur['weather_code'])} {_t(cur['temperature_2m'])}°C（體感 {_t(cur['apparent_temperature'])}°C）"
             f" 濕度 {cur['relative_humidity_2m']}% 風 {_t(cur['wind_speed_10m'])} km/h，近 15 分鐘雨量 {cur['precipitation']} mm"]

    m = d.get("minutely_15") or {}
    mt, mp = m.get("time") or [], m.get("precipitation") or []
    times, prob, mm, code = h["time"], h["precipitation_probability"], h["precipitation"], h["weather_code"]
    rainy = [_rainy(p, x) for p, x in zip(prob, mm)]
    raining_now = (cur.get("precipitation") or 0) >= 0.1 or bool(mp and (mp[0] or 0) >= 0.1)
    if raining_now:
        # 先看未來 4 小時每 15 分鐘（較細），再看逐時；「停」= 之後連續一小時沒雨
        stop = next((mt[i] for i in range(len(mt) - 3) if all((x or 0) < 0.1 for x in mp[i:i + 4])), None)
        if not stop:
            stop = next((times[i] for i in range(len(times) - 1) if not rainy[i] and not rainy[i + 1]), None)
        lines.append(f"判斷：正在下雨，預計 {_hm(stop)} 左右停" if stop
                     else f"判斷：正在下雨，未來 48 小時內看不到停的時候")
    else:
        start = next((times[i] for i in range(len(times)) if rainy[i]), None)
        lines.append(f"判斷：現在沒下雨，預計 {_hm(start)} 起可能下雨" if start
                     else f"判斷：未來 48 小時大致不會下雨")

    lines.append("逐時（時間 天氣 溫度 降雨機率 雨量）：")
    lines += [f"{_hm(times[i])} {_wx(code[i])} {_t(h['temperature_2m'][i])}°C {prob[i] if prob[i] is not None else '?'}% {mm[i]}mm"
              for i in range(min(hours, len(times)))]
    lines.append("未來三天：" + "；".join(
        f"{dy['time'][i][5:]} {_wx(dy['weather_code'][i])} {_t(dy['temperature_2m_min'][i])}–{_t(dy['temperature_2m_max'][i])}°C "
        f"降雨 {dy['precipitation_probability_max'][i]}% {dy['precipitation_sum'][i]}mm" for i in range(len(dy["time"]))))
    return "\n".join(lines)
