"""Gemini 免費額度的用量：Google 沒有查詢剩餘額度的 API，所以自己數。

額度是每個模型分開算：每天幾次（太平洋時間午夜歸零）、每分鐘幾次。上限官方只在 AI Studio 顯示，
這裡先用估計值；撞到上限時 Google 的 429 會附上真正的數字，就改用那個。存在 data/gemini_usage.json。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .config import settings
from .storage import read_json, write_json

PT = ZoneInfo("America/Los_Angeles")
_db: dict | None = None
_recent: dict[str, list[float]] = {}


def _file():
    return settings.data_dir / "gemini_usage.json"


def _guess(m: str) -> dict:
    return {"rpd": 500, "rpm": 15} if "flash-lite" in m else {"rpd": 20, "rpm": 5}


def _now() -> datetime:
    return datetime.now(PT)


def _d() -> dict:
    global _db
    if _db is None:
        _db = {"day": "", "n": {}, "tokens": {}, "limits": {}, **(read_json(_file(), {}) or {})}
    day = f"{_now():%Y-%m-%d}"
    if _db["day"] != day:
        _db.update(day=day, n={}, tokens={})
    return _db


def sent(m: str) -> None:
    d = _d()
    d["n"][m] = d["n"].get(m, 0) + 1
    t = time.time()
    _recent[m] = [x for x in _recent.get(m, []) if t - x < 60] + [t]
    write_json(_file(), d)


def got(m: str, r) -> None:
    """看回應：記 token；429 就學真正的上限。任何格式問題都不能影響回答。"""
    try:
        d, j = _d(), r.json()
        if r.status_code == 200:
            d["tokens"][m] = d["tokens"].get(m, 0) + int((j.get("usageMetadata") or {}).get("totalTokenCount") or 0)
        elif r.status_code == 429:
            d["n"][m] = max(0, d["n"].get(m, 0) - 1)  # 被擋下來的不算用掉
            if _recent.get(m):
                _recent[m].pop()
            for det in (j.get("error") or {}).get("details") or []:
                for v in det.get("violations") or []:
                    qid, val = str(v.get("quotaId", "")), int(v.get("quotaValue") or 0)
                    if "Requests" not in qid or "quotaValue" not in v:
                        continue
                    lim = d["limits"].setdefault(m, {})
                    if "PerDay" in qid:
                        lim["rpd"] = val
                        d["n"][m] = max(d["n"][m], val)  # 今天真的用完了（別的地方也用同一把 key）
                    elif "PerMinute" in qid:
                        lim["rpm"] = val
        write_json(_file(), d)
    except Exception:  # noqa: BLE001
        pass


def set_limit(m: str, rpd: int, rpm: int = 0) -> None:
    if not 0 < rpd <= 1_000_000 or not 0 <= rpm <= 100_000:
        raise ValueError("上限要是正整數")
    d = _d()
    lim = d["limits"].setdefault(m, {})
    lim["rpd"] = rpd
    if rpm:
        lim["rpm"] = rpm
    write_json(_file(), d)


def status(m: str) -> dict:
    d, t = _d(), time.time()
    lim, g = d["limits"].get(m, {}), _guess(m)
    reset = (_now() + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(ZoneInfo(settings.timezone))

    def win(key: str, k: str, used: int, note: str) -> dict:
        top = lim.get(k, g[k])
        return {"key": key, "used": used, "limit": top, "sure": k in lim, "used_pct": min(100, 100 * used / top) if top else 100, "note": note}

    today = datetime.now(reset.tzinfo).date()
    return {"model": m, "tokens": d["tokens"].get(m, 0), "windows": [
        win("day", "rpd", d["n"].get(m, 0), f"{'今天' if reset.date() == today else '明天'} {reset:%H:%M} 重新計算"),
        win("minute", "rpm", sum(t - x < 60 for x in _recent.get(m, [])), "最近 60 秒")]}
