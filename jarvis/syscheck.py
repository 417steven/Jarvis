"""系統檢查（「system check」／「系統檢查」）：一次看 JARVIS 各部分是不是正常，給介面的粒子動畫和清單用。
每一項都有時間上限，彼此同時跑；不呼叫模型、不花錢。status：ok／warn／fail／skip。
"""
from __future__ import annotations

import asyncio
import shutil
import time

from .config import settings


def _item(name: str, status: str, detail: str = "") -> dict:
    return {"name": name, "status": status, "detail": detail[:120]}


async def _host(host: str) -> dict:
    from . import sessions, win_host

    t0 = time.time()
    try:
        if win_host.is_windows(host):
            await win_host.ps(host, "Write-Output ok", timeout=10)
        else:
            await sessions.run(host, "echo ok", timeout=8)
        return _item(f"Host {host}", "ok", f"{(time.time() - t0) * 1000:.0f} ms")
    except Exception as e:  # noqa: BLE001
        return _item(f"Host {host}", "fail", str(e))


async def _calendar() -> dict:
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from . import google_auth
    from . import google_calendar as gcal

    if google_auth.status() != "ok":
        return _item("Calendar token", "fail", "Google 未授權或已過期")
    now = datetime.now(ZoneInfo(settings.timezone)).replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        ev = await gcal.list_events(now.isoformat(), (now + timedelta(days=1)).isoformat(), 5)
        return _item("Calendar token", "ok", f"今天 {len(ev)} 個行程")
    except Exception as e:  # noqa: BLE001
        return _item("Calendar token", "fail", str(e))


async def _usage() -> dict:
    from . import usage

    try:
        d = await usage.status()
    except Exception as e:  # noqa: BLE001
        return _item("Claude quota", "warn", str(e))
    ws = {w.get("key"): w for w in d.get("windows", [])}
    parts, worst = [], 0.0
    for k, nm in (("five_hour", "5h"), ("seven_day", "week")):
        w = ws.get(k)
        if w and not w.get("stale") and w.get("used_pct") is not None:
            parts.append(f"{nm} {round(w['used_pct'])}%")
            worst = max(worst, float(w["used_pct"]))
    if not parts:
        return _item("Claude quota", "skip", "沒有額度資料")
    return _item("Claude quota", "fail" if worst >= 95 else "warn" if worst >= 80 else "ok", " · ".join(parts))


def _local() -> list[dict]:
    from . import discord, google_auth, localvoice, own_mail, spotify, tunnel

    out = []
    out.append(_item("Google auth", "ok" if google_auth.status() == "ok" else "fail", google_auth.status()))
    out.append(_item("Voice models", "ok" if localvoice.available() else "fail", "Kokoro／STT" if localvoice.available() else "本地語音模型不在"))
    out.append(_item("Jarvis mail", "ok" if own_mail.configured() else "skip", settings.jarvis_email if own_mail.configured() else "沒設定"))
    out.append(_item("Telegram", "ok" if settings.telegram_enabled else "skip", "" if settings.telegram_enabled else "沒設定"))
    out.append(_item("Discord", "ok" if discord.configured() else "skip", "" if discord.configured() else "沒設定"))
    out.append(_item("Spotify", "ok" if spotify.configured() else "skip", "" if spotify.configured() else "沒設定"))
    if settings.tunnel == "cloudflared" and settings.retell_api_key:
        out.append(_item("Retell tunnel", "ok" if tunnel.current_url else "fail", tunnel.current_url.split("//")[-1][:60] or "通道沒有網址"))
    try:
        free = shutil.disk_usage(settings.data_dir).free / 1e9
        out.append(_item("Disk", "ok" if free > 5 else "warn" if free > 1 else "fail", f"剩 {free:.0f} GB"))
    except OSError as e:
        out.append(_item("Disk", "warn", str(e)))
    try:
        from .approvals import broker

        n = len(broker.pending())
        out.append(_item("Approvals", "warn" if n else "ok", f"{n} 個在等你" if n else "沒有在等的"))
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import session_alerts

        b = [x for x in session_alerts.board() if x["state"] not in ("shelved", "failed", "offline")]  # 早就停著的背景 session 不算異常
        bad = [x["name"] for x in b if x["state"] in ("stuck", "gone")]
        wait = [x["name"] for x in b if x["state"] in ("waiting", "asking", "blocked")]
        st = "fail" if bad else "warn" if wait else "ok"
        det = ("卡住／不見：" + "、".join(bad)) if bad else ("等你：" + "、".join(wait)) if wait else f"{len(b)} 個 session 正常"
        out.append(_item("Sessions", st, det))
    except Exception:  # noqa: BLE001
        pass
    return out


async def run() -> dict:
    t0 = time.time()
    tasks = [asyncio.wait_for(_host(h), 14) for h in settings.session_hosts] + [asyncio.wait_for(_calendar(), 12), asyncio.wait_for(_usage(), 10)]
    got = await asyncio.gather(*tasks, return_exceptions=True)
    names = [f"Host {h}" for h in settings.session_hosts] + ["Calendar token", "Claude quota"]
    items = _local()
    for nm, g in zip(names, got):
        items.append(g if isinstance(g, dict) else _item(nm, "fail", "逾時" if isinstance(g, asyncio.TimeoutError) else str(g)))
    bad = [x for x in items if x["status"] in ("fail", "warn")]
    return {"items": items, "issues": len(bad), "ms": round((time.time() - t0) * 1000)}
