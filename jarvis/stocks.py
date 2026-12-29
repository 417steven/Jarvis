"""股市框：台股、美股報價 + Chronos 短期走勢預測（僅供參考）。

資料來源（免費、免金鑰）：
- 台股即時：證交所 MIS（mis.twse.com.tw，盤中約 5 秒更新；上市 tse、上櫃 otc）
- 美股報價、所有歷史日線：Yahoo Finance chart API（美股大致即時；台股在 Yahoo 約延遲 20 分鐘，所以台股報價改用 MIS）
- 預測：scripts/chronos_forecast.py 用獨立的 .venv-chronos 跑 Chronos-2（CPU），
  拿最近一年的日收盤價預測之後 HORIZON 個交易日的 10%／50%／90% 分位數。每天每檔只算一次。
清單存在 data/stocks.json，介面上可以新增、刪除。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)

LIST_FILE = settings.data_dir / "stocks.json"
FC_FILE = settings.data_dir / "stocks_forecast.json"
ROOT = Path(__file__).resolve().parent.parent
CHRONOS_PY = ROOT / ".venv-chronos" / "bin" / "python"
CHRONOS_SCRIPT = ROOT / "scripts" / "chronos_forecast.py"
HORIZON = 10
HIST_SHOW = 60
MAX_SYMBOLS = 20
QUOTE_TTL = 12
HIST_TTL = 1800
UA = {"User-Agent": "Mozilla/5.0"}  # Yahoo 對完整的瀏覽器 UA 反而比較容易回 429

DEFAULT = [
    {"sym": "^TWII", "name": "加權指數"},
    {"sym": "2330.TW", "name": "台積電"},
    {"sym": "2317.TW", "name": "鴻海"},
    {"sym": "2454.TW", "name": "聯發科"},
    {"sym": "0050.TW", "name": "元大台灣50"},
    {"sym": "^GSPC", "name": "S&P 500"},
    {"sym": "^IXIC", "name": "Nasdaq"},
    {"sym": "^DJI", "name": "道瓊"},
    {"sym": "^SOX", "name": "費城半導體"},
    {"sym": "NVDA", "name": "NVIDIA"},
    {"sym": "TSM", "name": "台積電 ADR"},
]
TPE, NYC = ZoneInfo("Asia/Taipei"), ZoneInfo("America/New_York")
_SYM_OK = re.compile(r"^\^?[A-Z0-9.\-=]{1,15}$")

_quotes: dict[str, tuple[float, dict]] = {}
_tw_down = [0.0, 0]  # 證交所連不上：幾點再試、連續失敗幾次
_hist: dict[str, tuple[float, list[float], str]] = {}  # sym -> (抓的時間, 收盤價, 最後一天日期)
_fc_running = False


def is_tw(sym: str) -> bool:
    return sym == "^TWII" or sym.endswith((".TW", ".TWO"))


def market_open(sym: str, now: float | None = None) -> bool:
    """只看星期和時間（不含國定假日；假日時報價時間會停在前一天，介面照樣看得出來）。"""
    if is_tw(sym):
        t = datetime.fromtimestamp(now or time.time(), TPE)
        return t.weekday() < 5 and (9, 0) <= (t.hour, t.minute) < (13, 30)
    t = datetime.fromtimestamp(now or time.time(), NYC)
    return t.weekday() < 5 and (9, 30) <= (t.hour, t.minute) < (16, 0)


def normalize(sym: str) -> str:
    s = str(sym or "").strip().upper().replace(" ", "")
    if re.fullmatch(r"\d{4,6}[A-Z]?", s):  # 只打數字：當上市股票
        s += ".TW"
    if not _SYM_OK.match(s):
        raise ValueError("代號格式不對（台股打數字如 2330 或 6488.TWO，美股打代號如 AAPL、^GSPC）")
    return s


def get_list() -> list[dict]:
    d = read_json(LIST_FILE, None)
    return d["symbols"] if isinstance(d, dict) and isinstance(d.get("symbols"), list) else [dict(x) for x in DEFAULT]


def _save(lst: list[dict]) -> None:
    write_json(LIST_FILE, {"symbols": lst})


def add(sym: str) -> list[dict]:
    s = normalize(sym)
    lst = get_list()
    if any(x["sym"] == s for x in lst):
        return lst
    if len(lst) >= MAX_SYMBOLS:
        raise ValueError(f"最多 {MAX_SYMBOLS} 檔")
    lst.append({"sym": s, "name": ""})
    _save(lst)
    return lst


def remove(sym: str) -> list[dict]:
    lst = [x for x in get_list() if x["sym"] != str(sym).strip().upper()]
    _save(lst)
    return lst


def reset() -> list[dict]:
    _save([dict(x) for x in DEFAULT])
    return get_list()


def _mis_key(sym: str, ex: str) -> str:
    return "tse_t00.tw" if sym == "^TWII" else f"{ex}_{sym.split('.')[0].lower()}.tw"


def _num(v) -> float | None:
    try:
        f = float(str(v).split("_")[0])
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None


async def _tw_quotes(c: httpx.AsyncClient, syms: list[str]) -> dict[str, dict]:
    if not syms:
        return {}
    keys = [_mis_key(s, "otc" if s.endswith(".TWO") else "tse") for s in syms]
    # 證交所會把 httpx 的連線直接 reset（TLS 指紋），改用標準函式庫的 urllib（在 thread 裡跑）
    url = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch=" + "|".join(keys) + "&json=1&delay=0"

    def _get() -> dict:
        import urllib.request

        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8", "replace"))

    data = await asyncio.to_thread(_get)
    out: dict[str, dict] = {}
    for m in data.get("msgArray", []):
        code = m.get("c", "")
        sym = "^TWII" if code == "t00" else next((s for s in syms if s.split(".")[0] == code), None)
        if not sym:
            continue
        prev = _num(m.get("y"))
        # z 是最新成交價；剛好沒成交時是 "-"，用買一、賣一的中間，再不行用開盤價或昨收
        price = _num(m.get("z")) or (lambda b, a: (b + a) / 2 if b and a else (b or a))(_num(m.get("b")), _num(m.get("a"))) \
            or _num(m.get("o")) or prev
        ts = int(m.get("tlong") or 0) / 1000 or time.time()
        out[sym] = {"name": m.get("n", ""), "price": price, "prev": prev, "time": ts, "src": "TWSE"}
    return out


async def _spark(c: httpx.AsyncClient, syms: list[str], rng: str, interval: str) -> dict[str, dict]:
    """Yahoo spark：一次查多檔（避免一檔一個請求被 429）。回傳 {代號: {"meta":…, "ts":[…], "close":[…]}}。"""
    out: dict[str, dict] = {}
    for i in range(0, len(syms), 20):
        part = syms[i:i + 20]
        r = await c.get("https://query1.finance.yahoo.com/v7/finance/spark",
                        params={"symbols": ",".join(part), "range": rng, "interval": interval}, headers=UA)
        r.raise_for_status()
        for res in (r.json().get("spark") or {}).get("result") or []:
            try:
                x = res["response"][0]
                out[res["symbol"]] = {"meta": x.get("meta", {}), "ts": x.get("timestamp") or [],
                                      "close": (x.get("indicators", {}).get("quote") or [{}])[0].get("close") or []}
            except (KeyError, IndexError, TypeError):
                pass
    return out


async def _histories(c: httpx.AsyncClient, syms: list[str]) -> dict[str, tuple[list[float], str]]:
    now = time.time()
    need = [s for s in syms if not (s in _hist and now - _hist[s][0] < HIST_TTL)]
    if need:
        try:
            for s, x in (await _spark(c, need, "1y", "1d")).items():
                pairs = [(t, v) for t, v in zip(x["ts"], x["close"]) if v is not None]
                if pairs:
                    last = datetime.fromtimestamp(pairs[-1][0], TPE if is_tw(s) else NYC).strftime("%Y-%m-%d")
                    _hist[s] = (now, [round(float(v), 4) for _, v in pairs], last)
        except Exception as e:  # noqa: BLE001
            log.warning("Yahoo 歷史資料失敗：%s", e)
    return {s: (_hist[s][1], _hist[s][2]) for s in syms if s in _hist}


async def _quote_all(c: httpx.AsyncClient, syms: list[str]) -> dict[str, dict]:
    now = time.time()
    need = [s for s in syms if not (s in _quotes and now - _quotes[s][0] < QUOTE_TTL)]
    tw = [s for s in need if is_tw(s)]
    us = [s for s in need if not is_tw(s)]
    if tw and now >= _tw_down[0]:
        try:
            for s, q in (await _tw_quotes(c, tw)).items():
                _quotes[s] = (now, q)
            if _tw_down[1]:
                log.info("證交所報價恢復了（之前連續失敗 %d 次）", _tw_down[1])
            _tw_down[:] = [0.0, 0]
        except Exception as e:  # noqa: BLE001
            _tw_down[1] += 1
            _tw_down[0] = now + min(600, 15 * 2 ** min(_tw_down[1], 6))  # 30 秒、1、2、4、8 分鐘…最多 10 分鐘後再試
            if _tw_down[1] == 3:  # 開盤時偶爾逾時一次很常見，不算事（只記 INFO）；連續 3 次才記一行警告。以前每次都記，一早上幾十行
                log.warning("證交所報價連續 3 次沒拿到，隔久一點再試：%r", e)
            elif _tw_down[1] == 1:
                log.info("證交所報價這次沒拿到：%r", e)
    if us:
        try:
            for s, x in (await _spark(c, us, "1d", "5m")).items():
                m = x["meta"]
                _quotes[s] = (now, {"name": m.get("shortName") or m.get("longName") or s, "price": m.get("regularMarketPrice"),
                                    "prev": m.get("previousClose") or m.get("chartPreviousClose"),
                                    "time": m.get("regularMarketTime") or now, "src": "Yahoo"})
        except Exception as e:  # noqa: BLE001
            log.warning("Yahoo 報價失敗：%s", e)
    return {s: _quotes[s][1] for s in syms if s in _quotes}


def _fc_cache() -> dict:
    return read_json(FC_FILE, {}) or {}


async def _run_forecast(series: dict[str, list[float]], days: dict[str, str]) -> None:
    """背景跑 Chronos（一次只跑一個）。結果依「代號 + 最後一天日期」存起來，同一天不重算。"""
    global _fc_running
    if _fc_running or not series or not CHRONOS_PY.exists():
        return
    _fc_running = True
    try:
        proc = await asyncio.create_subprocess_exec(
            str(CHRONOS_PY), str(CHRONOS_SCRIPT), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, cwd=str(ROOT))
        out, err = await asyncio.wait_for(proc.communicate(json.dumps({"series": series, "horizon": HORIZON}).encode()), 600)
        res = json.loads(out.decode() or "{}")
        if res.get("error") or "forecast" not in res:
            log.warning("Chronos 預測失敗：%s %s", res.get("error"), err.decode()[-300:])
            return
        cache = _fc_cache()
        for s, f in res["forecast"].items():
            cache[s] = {"day": days[s], "model": res.get("model", ""), "t": time.time(),
                        **{k: [round(x, 4) for x in v] for k, v in f.items()}}
        write_json(FC_FILE, cache)
        log.info("Chronos 預測 %d 檔，%ss", len(res["forecast"]), res.get("sec"))
    except Exception:  # noqa: BLE001
        log.exception("Chronos 預測失敗")
    finally:
        _fc_running = False


async def snapshot() -> dict:
    lst = get_list()
    syms = [x["sym"] for x in lst]
    async with httpx.AsyncClient(timeout=12, follow_redirects=True) as c:
        quotes = await _quote_all(c, syms)
        hmap = await _histories(c, syms)
    hists = [hmap.get(s, ([], "")) for s in syms]
    cache = _fc_cache()
    items, todo, days = [], {}, {}
    for x, h in zip(lst, hists):
        s = x["sym"]
        closes, day = h
        q = quotes.get(s, {})
        price, prev = q.get("price"), q.get("prev")
        if price is None and closes:
            price = closes[-1]
        fc = cache.get(s)
        if closes and len(closes) >= 30 and (not fc or fc.get("day") != day):
            todo[s], days[s] = closes, day
        if not x.get("name") and q.get("name"):
            x["name"] = q["name"]
        items.append({
            "sym": s, "name": x.get("name") or q.get("name") or s, "tw": is_tw(s),
            "price": price, "prev": prev,
            "chg": (price - prev) if price is not None and prev else None,
            "pct": ((price - prev) / prev * 100) if price is not None and prev else None,
            "time": q.get("time"), "src": q.get("src", "Yahoo"), "open": market_open(s),
            "hist": closes[-HIST_SHOW:],
            "fc": {k: fc[k] for k in ("q10", "q50", "q90")} if fc else None,  # 新的一天還沒算好時先給舊的
            "fc_day": (fc or {}).get("day", ""),
        })
    if todo:
        asyncio.create_task(_run_forecast(todo, days))
    model = next((v.get("model") for v in cache.values() if v.get("model")), "chronos-2")
    return {"items": items, "model": model, "horizon": HORIZON, "forecasting": _fc_running or bool(todo),
            "any_open": any(i["open"] for i in items), "t": time.time()}
