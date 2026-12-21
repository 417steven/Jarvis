"""用量（操作介面的 /usage、/usage development 指令）。

- /usage：JARVIS 自己（Claude Agent SDK）的用量。
  - context：最近一次呼叫模型時送進去的 token 數（input + cache read + cache write），代表目前這段對話佔了多少 context。
  - 今天／本週：每回合 ResultMessage 的 token 和「等值 API 價」累加，存在 data/usage.json。
  - 額度：CLI 在額度狀態改變時會送 RateLimitEvent（5 小時、7 天…的使用比例和重置時間），收到就記下來。
    沒收到過就是「還不知道」：只有狀態改變（例如接近上限）時才會送，不能主動查。
- /usage development：開發 JARVIS 的那個 Claude Code session（.env 的 DEV_SESSION）。
  讀它的對話紀錄檔尾，找最後一次回覆的 usage 算出目前 context；它的帳號額度在本機查不到。
"""
from __future__ import annotations

import base64
import json
import logging
import time
from datetime import datetime, timedelta

from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)

FILE = settings.data_dir / "usage.json"
KEEP_DAYS = 40
_now_ctx: dict = {}   # 這次啟動後最近一次的 context 用量（重啟後要等下一回合才有）
_session_cost: dict = {}


def _ctx_tokens(u: dict | None) -> int:
    u = u or {}
    return int(u.get("input_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0)


def _ctx_max(model: str, tokens: int) -> int:
    return 1_000_000 if ("[1m]" in (model or "") or tokens > 200_000) else 200_000


def _fmt(n: float) -> str:
    n = float(n or 0)
    return f"{n / 1e6:.2f}M" if n >= 1e6 else f"{n / 1e3:.1f}k" if n >= 1e3 else f"{n:.0f}"


# ---------- 由 agent.py 在每則訊息時呼叫 ----------

def on_assistant(msg) -> None:
    if getattr(msg, "parent_tool_use_id", None) is None and getattr(msg, "usage", None):
        t = _ctx_tokens(msg.usage)
        if t:
            _now_ctx.update(tokens=t, model=getattr(msg, "model", "") or "", at=time.time())


def on_result(msg) -> None:
    try:
        u = msg.usage or {}
        d = read_json(FILE, {}) or {}
        days = d.setdefault("days", {})
        k = datetime.now().strftime("%Y-%m-%d")
        day = days.setdefault(k, {"turns": 0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "cost": 0.0})
        day["turns"] += 1
        day["input"] += int(u.get("input_tokens") or 0)
        day["output"] += int(u.get("output_tokens") or 0)
        day["cache_read"] += int(u.get("cache_read_input_tokens") or 0)
        day["cache_write"] += int(u.get("cache_creation_input_tokens") or 0)
        # total_cost_usd 是「這個 session 累計」：只加這回合多出來的部分
        sid, total = msg.session_id, float(msg.total_cost_usd or 0)
        prev = _session_cost.get(sid)
        day["cost"] = round(day["cost"] + (total - prev if prev is not None and total >= prev else total), 6)
        _session_cost[sid] = total
        cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
        d["days"] = {kk: v for kk, v in days.items() if kk >= cutoff}
        write_json(FILE, d)
    except Exception:  # noqa: BLE001  記用量失敗不能影響回覆
        log.exception("記錄用量失敗")


def on_rate_limit(ev) -> None:
    try:
        i = ev.rate_limit_info
        d = read_json(FILE, {}) or {}
        d.setdefault("rate", {})[i.rate_limit_type or "unknown"] = {
            "status": i.status, "utilization": i.utilization, "resets_at": i.resets_at, "seen": time.time()}
        write_json(FILE, d)
        from .events import bus

        bus.publish("claude_usage", **account_status())
    except Exception:  # noqa: BLE001
        log.exception("記錄額度狀態失敗")


# ---------- 報告 ----------

_RL_NAME = {"five_hour": "5 小時", "seven_day": "7 天", "seven_day_opus": "7 天（Opus）", "seven_day_sonnet": "7 天（Sonnet）", "overage": "超額"}
_RL_STATUS = {"allowed": "正常", "allowed_warning": "接近上限", "rejected": "已達上限"}


def jarvis_report() -> str:
    d = read_json(FILE, {}) or {}
    lines = ["📊 JARVIS（Claude Agent SDK）用量"]
    if _now_ctx:
        t, m = _now_ctx["tokens"], _now_ctx.get("model", "")
        mx = _ctx_max(m, t)
        lines.append(f"• 目前對話的 context：{_fmt(t)} / 約 {_fmt(mx)}（{100 * t / mx:.0f}%）　模型 {m or '—'}")
    else:
        lines.append("• 目前對話的 context：JARVIS 重啟後還沒回覆過，下一次回覆後才知道")
    days = d.get("days", {})
    today = datetime.now().strftime("%Y-%m-%d")
    week = [(datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]

    def summ(keys):
        a = {"turns": 0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "cost": 0.0}
        for k in keys:
            for f in a:
                a[f] += (days.get(k) or {}).get(f, 0)
        return a

    for label, keys in (("今天", [today]), ("最近 7 天", week)):
        a = summ(keys)
        lines.append(f"• {label}：{a['turns']} 回合，輸入 {_fmt(a['input'] + a['cache_read'] + a['cache_write'])}"
                     f"（其中快取讀取 {_fmt(a['cache_read'])}），輸出 {_fmt(a['output'])}，等值 API 價 ${a['cost']:.2f}")
    rate = d.get("rate") or {}
    if rate:
        for k, v in rate.items():
            util = "" if v.get("utilization") is None else f"已用 {100 * float(v['utilization']):.0f}%，"
            reset = "" if not v.get("resets_at") else "，" + datetime.fromtimestamp(int(v["resets_at"])).strftime("%m/%d %H:%M") + " 重置"
            seen = datetime.fromtimestamp(v.get("seen", 0)).strftime("%m/%d %H:%M")
            lines.append(f"• 額度（{_RL_NAME.get(k, k)}）：{util}{_RL_STATUS.get(v.get('status'), v.get('status'))}{reset}（{seen} 更新）")
    else:
        lines.append("• 剩餘額度：還不知道。Claude 只在額度狀態改變（例如接近上限）時才通知，沒辦法主動查；收到過就會顯示在這裡")
    lines.append("（「等值 API 價」是照 API 價格換算的參考值；用訂閱帳號登入時不會真的收這筆錢）")
    return "\n".join(lines)


_DEV_PS = r"""
$f = Get-ChildItem "$env:USERPROFILE\.claude\projects\*\__ID__.jsonl" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $f) { "##NOTFOUND"; exit 0 }
$fs = [IO.File]::Open($f.FullName, 'Open', 'Read', 'ReadWrite')
$len = $fs.Length; $n = [Math]::Min($len, 3MB); [void]$fs.Seek($len - $n, 'Begin')
$buf = New-Object byte[] $n; [void]$fs.Read($buf, 0, $n); $fs.Close()
"##SIZE $len"; "##DATA"; [Convert]::ToBase64String($buf)
"""


async def dev_report() -> str:
    target, host = settings.dev_session, settings.dev_session_host
    if not target:
        return "沒有設定開發 session（.env 的 DEV_SESSION 是空的）。"
    from . import live, win_host

    if not win_host.is_windows(host):
        return f"開發 session 在 {host}（不是 Windows 主機）：目前 /usage development 只支援 Windows 上的 session。"
    try:
        a = await live.resolve(host, target)
    except Exception as e:  # noqa: BLE001
        return f"找不到開發 session：{e}"
    sid = a["id"]
    if not win_host.UUID_RE.match(sid):
        return f"開發 session 的 id 格式不對：{sid}"
    try:
        _, out, err = await win_host.ps(host, _DEV_PS.replace("__ID__", sid), timeout=40)
    except Exception as e:  # noqa: BLE001
        return f"讀不到開發 session 的紀錄：{e}"
    text = out.decode(errors="replace")
    if "##NOTFOUND" in text or "##DATA" not in text:
        return f"找不到開發 session 的對話紀錄檔（{sid[:8]}）。{err[:200]}"
    size = int(text.split("##SIZE", 1)[1].split()[0])
    raw = base64.b64decode(text.split("##DATA", 1)[1].strip()).decode("utf-8", errors="replace")
    rows = raw.splitlines()[1:] if size > 3 * 1024 * 1024 else raw.splitlines()  # 第一行可能被切一半
    last, seen, out_tok, turns = None, set(), 0, 0
    today = datetime.now().astimezone().date()
    for ln in rows:
        try:
            e = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if e.get("type") != "assistant" or e.get("isSidechain"):
            continue
        m = e.get("message") or {}
        u = m.get("usage")
        if not u:
            continue
        last = (u, m.get("model", ""), e.get("timestamp", ""))
        mid = m.get("id")
        if mid in seen:
            continue
        seen.add(mid)
        try:
            ts = datetime.fromisoformat(str(e.get("timestamp", "")).replace("Z", "+00:00")).astimezone()
        except ValueError:
            continue
        if ts.date() == today:
            out_tok += int(u.get("output_tokens") or 0)
            turns += 1
    name = a.get("name") or sid[:8]
    lines = [f"🛠️ 開發 session「{name}」（{host}，{sid[:8]}）用量"]
    if last:
        u, model, ts = last
        t = _ctx_tokens(u)
        mx = _ctx_max(model, t)
        lines.append(f"• 目前 context：{_fmt(t)} / 約 {_fmt(mx)}（{100 * t / mx:.0f}%）　模型 {model or '—'}")
        lines.append(f"• 今天（只算紀錄檔最後 3 MB 內）：{turns} 次模型呼叫，輸出 {_fmt(out_tok)} token")
        lines.append(f"• 狀態：{a.get('status') or '—'}；對話紀錄檔 {size / 1e6:.1f} MB")
    else:
        lines.append("• 紀錄檔裡還找不到用量資料")
    lines.append("• 剩餘額度：查不到。Claude Code 的帳號額度只顯示在它自己的 /usage 畫面，沒有寫進檔案。"
                 "如果它跟 JARVIS 登入的是同一個 Claude 帳號，額度是共用的，可以參考 /usage 裡 JARVIS 的額度。")
    lines.append("• context 快滿時它會自動壓縮舊對話，不會因此停下來")
    return "\n".join(lines)


# ---------- 帳號額度（操作介面的 CLAUDE USAGE 框、claude_usage 工具共用同一份） ----------

# 即時用量：用 JARVIS 的 Claude 登入（data/claude-config/.credentials.json）查 Anthropic 的帳號用量（跟 Claude Code /usage 同一份）。
# 主人 2026-12-16 同意。只讀、不更新 token（token 由 Claude CLI 自己續期；過期就先用上一次的結果）。
LIVE_TTL = 180          # 3 分鐘內不重查
LIVE_VALID = 15 * 60    # 超過 15 分鐘沒查到新的就改回額度通知
_LIVE_URL = "https://api.anthropic.com/api/oauth/usage"
_live_err = ""
_live_lock = None


def _live_sync() -> dict:
    import urllib.request

    cred = settings.data_dir / "claude-config" / ".credentials.json"
    o = (json.loads(cred.read_text(encoding="utf-8")).get("claudeAiOauth") or {})
    if not o.get("accessToken"):
        raise RuntimeError("找不到 Claude 登入資料")
    if o.get("expiresAt") and o["expiresAt"] / 1000 < time.time():
        raise RuntimeError("Claude 登入 token 過期了，等 JARVIS 下一次用 Claude 時會自動續期")
    req = urllib.request.Request(_LIVE_URL, headers={
        "Authorization": "Bearer " + o["accessToken"], "anthropic-beta": "oauth-2025-04-20",
        "User-Agent": "jarvis-usage/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())


def _iso_ts(v) -> int | None:
    if not v:
        return None
    try:
        return int(datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


async def refresh_live(force: bool = False) -> None:
    global _live_err, _live_lock
    import asyncio

    if _live_lock is None:
        _live_lock = asyncio.Lock()
    async with _live_lock:
        d = read_json(FILE, {}) or {}
        if not force and time.time() - float((d.get("live") or {}).get("tried", 0)) < LIVE_TTL:
            return
        live = d.get("live") or {}
        live["tried"] = time.time()
        try:
            raw = await asyncio.to_thread(_live_sync)
            ws = {}
            for k in ("seven_day", "seven_day_opus", "seven_day_sonnet", "five_hour"):
                v = raw.get(k)
                if isinstance(v, dict) and v.get("utilization") is not None:
                    u = v.get("utilization_precise", v.get("utilization"))
                    ws[k] = {"utilization": float(u) / 100.0, "resets_at": _iso_ts(v.get("resets_at"))}
            live.update(at=time.time(), windows=ws)
            _live_err = ""
        except Exception as e:  # noqa: BLE001
            _live_err = str(e)[:200]
            log.warning("查 Claude 帳號用量失敗：%s", _live_err)
        d = read_json(FILE, {}) or {}
        d["live"] = live
        write_json(FILE, d)


async def status() -> dict:
    await refresh_live()
    d = account_status()
    try:
        d["dev"] = dev_status(d)
    except Exception as e:  # noqa: BLE001
        d["dev"] = {"ok": False, "error": str(e)[:200]}
    return d


# ---------- 開發 session（DEV_SESSION）的 token 用量：直接讀本機 Windows 上它的對話紀錄檔（只讀 usage 數字） ----------
# 只在 JARVIS 跟開發 session 在同一台（WINDOWS_LOCAL，例如 mypc 的 WSL）時能用：/mnt/c/Users/*/.claude/projects/*/<id>.jsonl
_dev = {"files": {}, "seen": set(), "rows": [], "last": None, "peak": 0, "sid": None}


def _dev_files(sid: str) -> list:
    import glob
    out = glob.glob(f"/mnt/c/Users/*/.claude/projects/*/{sid}.jsonl")
    out += glob.glob(f"/mnt/c/Users/*/.claude/projects/*/{sid}/subagents/*.jsonl")
    return out


def _dev_scan(sid: str) -> None:
    if _dev["sid"] != sid:
        _dev.update(files={}, seen=set(), rows=[], last=None, peak=0, sid=sid)
    for fn in _dev_files(sid):
        main = fn.endswith(f"{sid}.jsonl")
        off = _dev["files"].get(fn, 0)
        try:
            with open(fn, "rb") as fh:
                fh.seek(off)
                data = fh.read()
        except OSError:
            continue
        cut = data.rfind(b"\n") + 1  # 最後一行可能還沒寫完
        _dev["files"][fn] = off + cut
        for ln in data[:cut].splitlines():
            if b'"usage"' not in ln:
                continue
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if e.get("type") != "assistant":
                continue
            m = e.get("message") or {}
            u = m.get("usage")
            if not u:
                continue
            ctx = _ctx_tokens(u)
            if main and not e.get("isSidechain"):
                _dev["last"] = (ctx, m.get("model", ""), e.get("timestamp", ""))
                _dev["peak"] = max(_dev["peak"], ctx)
            mid = m.get("id")
            if mid in _dev["seen"]:
                continue
            _dev["seen"].add(mid)
            try:
                ts = datetime.fromisoformat(str(e.get("timestamp", "")).replace("Z", "+00:00")).timestamp()
            except ValueError:
                continue
            _dev["rows"].append((ts, ctx + int(u.get("output_tokens") or 0), int(u.get("output_tokens") or 0)))


def dev_status(acct: dict | None = None) -> dict:
    """開發 session 的 token：目前 context（剩多少才會自動壓縮）、今天／這個週額度週期／5 小時週期用了多少。
    數字全部來自紀錄檔裡 Anthropic 回傳的 usage，不估算。同一個帳號但開發 session 是儲值計費（prepaid），跟 JARVIS 的訂閱額度分開。"""
    from zoneinfo import ZoneInfo

    from . import win_host

    sid, host = settings.dev_session, settings.dev_session_host
    if not sid:
        return {"ok": False, "error": "沒有設定開發 session（.env 的 DEV_SESSION）"}
    if not (win_host.UUID_RE.match(sid) and win_host.is_local(host)):
        return {"ok": False, "error": f"開發 session 不在這台（{host}），讀不到它的紀錄檔"}
    _dev_scan(sid)
    if not _dev["last"]:
        return {"ok": False, "error": "找不到開發 session 的紀錄檔或用量資料"}
    tz = ZoneInfo("Asia/Taipei")
    now = time.time()
    ctx, model, ts = _dev["last"]
    mx = 1_000_000 if ("[1m]" in (model or "") or _dev["peak"] > 200_000) else 200_000
    win = {w["key"]: w for w in (acct or {}).get("windows", [])}

    def since(key, span):
        r = (win.get(key) or {}).get("resets_at")
        return (r - span) if r and r > now else now - span

    def agg(t0):
        rs = [r for r in _dev["rows"] if r[0] >= t0]
        return {"calls": len(rs), "tokens": sum(r[1] for r in rs), "output": sum(r[2] for r in rs)}

    day0 = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    try:
        last_local = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(tz).strftime("%m/%d %H:%M")
    except ValueError:
        last_local = ""
    return {
        "ok": True, "session": sid[:8], "host": host, "model": model,
        "ctx_tokens": ctx, "ctx_max": mx, "ctx_left": max(0, mx - ctx), "ctx_left_pct": round(100 * max(0, mx - ctx) / mx, 1),
        "today": agg(day0), "week": agg(since("seven_day", 7 * 86400)), "five_hour": agg(since("five_hour", 5 * 3600)),
        "last_local": last_local,
        "billing": "prepaid",
        "note": "開發 session 跟 JARVIS 是同一個 Claude 帳號，但計費不同：JARVIS 用訂閱（上面的每週／5 小時額度），"
                "開發 session 用儲值 token（本機紀錄 billingType=prepaid），不算在上面的訂閱額度裡。儲值餘額本機查不到，要看 Claude 帳號的帳單頁。"
                "context 剩餘＝這個 session 還能放多少 token 才會自動壓縮舊對話（壓縮後不會停）。"
                "token 數＝每次模型呼叫的輸入（含快取）＋輸出，來自紀錄檔裡 Anthropic 回傳的 usage。",
    }


def account_status() -> dict:
    """回傳 Claude 帳號額度的「真實紀錄」：只用 Claude 自己送來的 RateLimitEvent，不估算。
    每個額度：已用比例（Claude 有給才有）、狀態、重置時間；重置時間已過的紀錄標成 stale（目前用量未知）。"""
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Taipei")
    now = time.time()
    data = read_json(FILE, {}) or {}
    rate = data.get("rate") or {}
    live = data.get("live") or {}
    use_live = bool(live.get("windows")) and now - float(live.get("at", 0)) < LIVE_VALID
    if use_live:
        rate = {k: {"utilization": v["utilization"], "resets_at": v["resets_at"], "seen": live["at"],
                    "status": "allowed_warning" if v["utilization"] >= 0.75 else "allowed"} for k, v in live["windows"].items()}
    out = []
    for k, v in rate.items():
        util = v.get("utilization")
        resets = int(v["resets_at"]) if v.get("resets_at") else None
        stale = bool(resets and resets <= now)
        out.append({
            "key": k, "name": _RL_NAME.get(k, k),
            "status": v.get("status"), "status_text": _RL_STATUS.get(v.get("status"), v.get("status") or ""),
            "used_pct": None if util is None or stale else round(100 * float(util), 1),
            "left_pct": None if util is None or stale else round(100 - 100 * float(util), 1),
            "resets_at": resets,
            "resets_local": datetime.fromtimestamp(resets, tz).strftime("%m/%d（%a）%H:%M").replace("Mon", "一").replace("Tue", "二").replace("Wed", "三").replace("Thu", "四").replace("Fri", "五").replace("Sat", "六").replace("Sun", "日") if resets else None,
            "seen_local": datetime.fromtimestamp(v.get("seen", 0), tz).strftime("%m/%d %H:%M"),
            "stale": stale,
        })
    order = {"seven_day": 0, "seven_day_opus": 1, "seven_day_sonnet": 2, "five_hour": 3}
    out.sort(key=lambda x: order.get(x["key"], 9))
    if use_live:
        return {
            "windows": out, "live": True,
            "source": "Anthropic 帳號用量（跟 Claude Code /usage 同一份，每 3 分鐘更新）",
            "note": "即時查詢主人 Claude 帳號的用量；數字是 Anthropic 回傳的，不是估算。",
            "updated_local": datetime.fromtimestamp(float(live["at"]), tz).strftime("%m/%d %H:%M"),
            "now_local": datetime.fromtimestamp(now, tz).strftime("%m/%d %H:%M"),
        }
    return {
        "windows": out, "live": False,
        "source": "Claude 送給 JARVIS 的額度通知（RateLimitEvent）",
        "note": ("即時查詢失敗：" + _live_err + "。" if _live_err else "") +
                "Claude 只在額度狀態改變（例如接近上限、重置）時才通知 JARVIS；"
                "這裡是最後一次通知的內容。重置時間已過的紀錄代表目前用量未知。",
        "now_local": datetime.fromtimestamp(now, tz).strftime("%m/%d %H:%M"),
    }
