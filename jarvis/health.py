"""主人的健康資料（手錶 → Mi Fitness → Apple 健康 → iPhone 捷徑 → 寄信到 JARVIS 信箱）。

捷徑寄來的信：
  主旨：HEALTH <通關碼>          （通關碼 = .env 的 HEALTH_MAIL_KEY，用 scripts/set_secret.sh 設定）
  內文：一段一個項目，「名稱:」後面接數值；可以直接把一串健康樣本貼在後面（一行一筆），這裡會自己加總或平均。
      date: 2026-12-14
      steps:
      312
      1045
      sleep:
      1:32:00
      5 hr 10 min
      heart_rate:
      62
      75

信是從外面寄來的，寄件人可以偽造：只認通關碼，而且只取數字，任何文字都不存、不交給大腦。
"""
from __future__ import annotations

import hmac
import logging
import re
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)
FILE = settings.data_dir / "health.json"
KEEP_DAYS = 400
_SUBJECT = re.compile(r"^\s*health\s+(\S+)\s*$", re.I)

# 名稱（捷徑裡怎麼寫都行）→ (存檔的名稱, 怎麼彙總)
_ALIASES: dict[str, tuple[str, str]] = {}
for _canon, _how, _names in [
    ("steps", "sum", "steps step 步數 步数"),
    ("distance_km", "sum", "distance_km distance km 距離 距离"),
    ("active_kcal", "sum", "active_kcal active_energy kcal calories 活動熱量 活动热量 熱量"),
    ("exercise_min", "sum", "exercise_min exercise_minutes exercise 運動分鐘 運動時間"),
    ("sleep_hours", "sleep", "sleep sleep_hours sleep_minutes sleep_seconds 睡眠"),
    ("heart_rate", "stats", "heart_rate hr heartrate 心率"),
    ("resting_hr", "avg", "resting_hr resting_heart_rate rhr 靜止心率 静息心率"),
    ("hrv_ms", "avg", "hrv hrv_ms 心率變異"),
    ("spo2", "avg", "spo2 blood_oxygen oxygen 血氧"),
    ("weight_kg", "last", "weight weight_kg 體重 体重"),
]:
    for _n in _names.split():
        _ALIASES[_n] = (_canon, _how)

_KEEP_MAX = {"steps", "sleep_hours", "distance_km", "active_kcal", "exercise_min"}
_KEY_LINE = re.compile(r"^\s*([A-Za-z_㐀-鿿][\w 㐀-鿿]{0,30}?)\s*[:：]\s*(.*)$")
_NUM = re.compile(r"-?\d+(?:\.\d+)?")
_HMS = re.compile(r"^\s*(\d{1,3}):(\d{2})(?::(\d{2}))?\s*$")
_UNITS = re.compile(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|小時|小时|時|minutes?|mins?|m|分鐘|分钟|分|seconds?|secs?|s|秒)(?![a-z])", re.I)


def is_report(subject: str) -> bool:
    """主旨是健康資料、而且通關碼對。沒設定通關碼就一律不收。"""
    key = settings.health_mail_key
    m = _SUBJECT.match(subject or "")
    return bool(key and m and hmac.compare_digest(m.group(1).encode(), key.encode()))


def _seconds(text: str) -> float | None:
    """一筆時間長度：1:32:00、92:10、5 hr 10 min、5小時10分。不是時間長度回傳 None。"""
    m = _HMS.match(text)
    if m:
        a, b, c = int(m.group(1)), int(m.group(2)), m.group(3)
        return a * 3600 + b * 60 + int(c) if c is not None else a * 3600 + b * 60
    parts = _UNITS.findall(text)
    if not parts:
        return None
    total = 0.0
    for num, unit in parts:
        u = unit.lower()
        total += float(num) * (3600 if u[0] in "h小時" else 60 if u[0] in "m分" else 1)
    return total


def _number(text: str) -> float | None:
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)  # 8,421 → 8421
    m = _NUM.search(t)
    return float(m.group()) if m else None


def parse(body: str) -> tuple[str, dict[str, float]]:
    """回傳（date 那行的原文, {項目: 數值}）。看不懂的行直接跳過。"""
    groups: dict[str, list[str]] = {}
    cur, date = None, ""
    for line in (body or "")[:40000].splitlines():
        line = line.strip()
        if not line:
            continue
        m = _KEY_LINE.match(line)
        if m and not _HMS.match(line):
            name, rest = re.sub(r"\s+", "_", m.group(1).strip().lower()), m.group(2).strip()
            if name in ("date", "日期"):
                date, cur = rest, None
                continue
            cur = name
            groups.setdefault(cur, [])
            if rest:
                groups[cur].append(rest)
        elif cur is not None and len(groups[cur]) < 5000:
            groups[cur].append(line)
    out: dict[str, float] = {}
    for name, lines in groups.items():
        canon, how = _ALIASES.get(name, (re.sub(r"[^\w]", "", name)[:24], "raw"))
        if not canon:
            continue
        if how == "sleep":
            secs = 0.0
            for ln in lines:
                s = _seconds(ln)
                if s is None:
                    v = _number(ln)
                    if v is None:
                        continue
                    # 只有數字：照名稱決定單位；名稱沒寫就用大小猜（≤24 當小時、≤1440 當分鐘、其他當秒）
                    s = v * (3600 if "hour" in name else 60 if "minute" in name else 1 if "second" in name
                             else 3600 if v <= 24 else 60 if v <= 1440 else 1)
                secs += s
            if 0 < secs <= 24 * 3600:
                out[canon] = round(secs / 3600, 2)
            continue
        vals = [v for v in (_number(ln) for ln in lines) if v is not None and abs(v) < 1e7]
        if not vals:
            continue
        if how == "sum":
            out[canon] = round(sum(vals), 2)
        elif how == "avg":
            out[canon] = round(sum(vals) / len(vals), 1)
        elif how == "last":
            out[canon] = round(vals[-1], 2)
        elif how == "stats":
            out[canon + "_avg"] = round(sum(vals) / len(vals), 1)
            out[canon + "_min"], out[canon + "_max"] = min(vals), max(vals)
        else:  # 不認得的項目：一筆就照存，多筆存總和和平均
            if len(vals) == 1:
                out[canon] = round(vals[0], 2)
            else:
                out[canon + "_sum"], out[canon + "_avg"] = round(sum(vals), 2), round(sum(vals) / len(vals), 2)
    return date, dict(list(out.items())[:40])


def _day(date_line: str, mail_date: str) -> str:
    """這份資料是哪一天的：內文的 date 行（今天／昨天／各種日期寫法），沒有就用信的寄出時間。"""
    tz = ZoneInfo(settings.timezone)
    try:
        sent = parsedate_to_datetime(mail_date).astimezone(tz)
    except Exception:  # noqa: BLE001
        sent = datetime.now(tz)
    d = (date_line or "").strip().lower()
    if d in ("yesterday", "昨天"):
        return (sent - timedelta(days=1)).strftime("%Y-%m-%d")
    m = re.search(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})", d)
    if m:
        try:
            got = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if abs((got.date() - sent.date()).days) <= 31:  # 離寄信日太遠的不信
                return got.strftime("%Y-%m-%d")
        except ValueError:
            pass
    return sent.strftime("%Y-%m-%d")


def ingest(mail: dict) -> dict:
    """收一封健康資料信。回傳 {"date", "saved": {…}, "first": 是不是第一筆}；沒有任何數字時 saved 是空的。"""
    date_line, values = parse(mail.get("body", ""))
    day = _day(date_line, mail.get("date", ""))
    if not values:
        return {"date": day, "saved": {}, "first": False}
    data = read_json(FILE, {})
    if not isinstance(data, dict):
        data = {}
    first = not data
    row = data.get(day, {})
    # 同一天寄好幾次：累計型的項目（步數、睡眠…）留比較大的那個，免得晚上那次只抓到半段睡眠把中午的蓋掉；其他用新的
    for k, v in values.items():
        row[k] = max(v, row[k]) if k in _KEEP_MAX and isinstance(row.get(k), (int, float)) else v
    row["updated"] = datetime.now(ZoneInfo(settings.timezone)).isoformat(timespec="seconds")
    data[day] = row
    cutoff = (datetime.now(ZoneInfo(settings.timezone)) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    data = {k: v for k, v in sorted(data.items()) if k >= cutoff}
    write_json(FILE, data)
    log.info("健康資料：%s 存了 %d 項", day, len(values))
    return {"date": day, "saved": values, "first": first}


def query(days: int = 7) -> dict:
    days = max(1, min(int(days or 7), 120))
    data = read_json(FILE, {})
    today = datetime.now(ZoneInfo(settings.timezone)).date()
    rows = []
    for i in range(days):
        d = (today - timedelta(days=i)).strftime("%Y-%m-%d")
        if d in data:
            rows.append({"date": d, **{k: v for k, v in data[d].items() if k != "updated"}})
    if not rows:
        last = max(data) if data else None
        return {"days": [], "note": f"最近 {days} 天沒有資料。" + (f"最後一筆是 {last}。" if last else "還沒有收到過任何健康資料（捷徑可能還沒設定好）。")}
    keys = sorted({k for r in rows for k in r if k != "date"})
    avg = {k: round(sum(r[k] for r in rows if k in r) / sum(1 for r in rows if k in r), 2) for k in keys}
    return {"days": rows, "average": avg, "days_with_data": len(rows), "last_update": data[rows[0]["date"]].get("updated")}
