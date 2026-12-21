"""「那個 session 做完打給我」：登記下來，由監看程式觸發，不靠大腦記得（大腦在對話結束後不會自己醒來）。

完成的判斷（不用模型）：交了檔案的那一輪結束，或連續兩次掃描都完全停下來（沒有背景程式在跑），或 session 結束了。
存在 data/when_done.json，JARVIS 重啟也不會忘；要打還沒打通的，重啟後接著打。
"""
from __future__ import annotations

import asyncio
import logging
import time

from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)
TRIES = 2            # 沒接：隔 RETRY_SECS 再打一次
RETRY_SECS = 180
GAP_SECS = 30        # 剛掛斷不要馬上又打
_items: list[dict] | None = None
_calling: set[str] = set()
_bg: set[asyncio.Task] = set()


def _file():
    return settings.data_dir / "when_done.json"


def items() -> list[dict]:
    global _items
    if _items is None:
        _items = list(read_json(_file(), []) or [])
    return _items


def _save() -> None:
    write_json(_file(), items())


def get(sid: str) -> dict | None:
    return next((p for p in items() if p["sid"] == sid and not p.get("due")), None)


def add(host: str, a: dict) -> dict:
    p = get(a["id"])
    if not p:
        p = {"sid": a["id"], "host": host, "name": str(a.get("name") or a["id"][:8]), "t": time.time(), "idle": 0, "gone": 0, "due": ""}
        items().append(p)
        _save()
    return p


def cancel(sid: str) -> bool:
    n = len(items())
    items()[:] = [p for p in items() if p["sid"] != sid]
    _save()
    return len(items()) < n


def _message(p: dict, why: str, files: bool) -> str:
    from .tools import _say

    n = p["name"]
    if why == "gone":
        return _say(f"Sir, the {n} session has ended.", f"老闆，{n} 這個 session 已經結束了。")
    en, zh = f"Sir, {n} has finished.", f"老闆，{n} 做完了。"
    if files:
        en, zh = en + " The file is in your preview box.", zh + "檔案已經放到預覽框。"
    if why == "ask":
        en, zh = en + " It also has a question for you.", zh + "它還有問題要問你。"
    return _say(en, zh)


def fire(p: dict, why: str, deliver, files: bool = False) -> None:
    """完成了：先存成「要打」再打，這樣中途重啟也不會漏。"""
    if p.get("due"):
        return
    p["due"] = _message(p, why, files)
    _save()
    log.info("session「%s」完成（%s）：打給主人", p["name"], why)
    _start(p, deliver)


def _start(p: dict, deliver) -> None:
    if p["sid"] in _calling:
        return
    _calling.add(p["sid"])
    t = asyncio.create_task(_call(p, deliver))
    _bg.add(t)

    def done(x: asyncio.Task) -> None:
        _bg.discard(x)
        _calling.discard(p["sid"])
        if not x.cancelled() and x.exception():
            log.error("完成後打電話失敗", exc_info=x.exception())

    t.add_done_callback(done)


_line = asyncio.Lock()  # 自動撥出的一通一通來
_NOT = ("主人沒接", "沒接通", "打電話失敗")


async def dial(msg: str, force: bool = False) -> tuple[bool, str]:
    """打給主人：正在講電話就等講完，沒接隔幾分鐘再打一次。回傳 (有沒有打通, 結果)。電話規則也用這個。"""
    from . import callrules, sipcall

    q = None if force else callrules.quiet_until()
    if q:
        return False, f"主人說 {q:%H:%M} 前不要打電話，沒有打"

    res = ""
    for i in range(TRIES):
        if i:
            await asyncio.sleep(RETRY_SECS)
        async with _line:
            if sipcall._busy.locked():  # 主人正在跟 JARVIS 通話：在那通電話裡直接講，不要掛斷後馬上再打一通
                if await sipcall.say_in_call(msg):
                    return True, "通話中直接告訴你了"
                await asyncio.sleep(GAP_SECS)  # 沒講到電話就掛了：隔一下再打
            for _ in range(180):  # 最多等 15 分鐘
                if not sipcall._busy.locked():
                    break
                await asyncio.sleep(5)
            try:
                res = await sipcall.call_owner(msg)
            except Exception as e:  # noqa: BLE001
                res = f"打電話失敗：{e}"
                log.warning("自動打電話：%s", e)
        if not res.startswith(_NOT):
            return True, res
    return False, res


async def _call(p: dict, deliver) -> None:
    ok, res = await dial(p["due"])
    items()[:] = [x for x in items() if x is not p]
    _save()
    await deliver(f"📞 「{p['name']}」做完了，{'已經打給你' if ok else f'打了 {TRIES} 次都沒打通'}：{res.splitlines()[0] if res else ''}",
                  "" if ok else p["due"], [])


def on_turn(sid: str, ended: bool, files: bool, ask: bool, deliver) -> None:
    """一輪回報完（檔案已經推到介面）：交了檔案就算完成。"""
    p = get(sid)
    if p and ended and files:
        fire(p, "ask" if ask else "done", deliver, True)


def scan(cur: dict[str, dict], seen_hosts: set[str], deliver) -> None:
    """每次掃描：完全停下來兩次、或不見兩次 → 完成。"""
    changed = False
    for p in [p for p in items() if not p.get("due")]:
        e = cur.get(f"{p['host']}:{p['sid']}")
        was = (p["idle"], p["gone"])
        if e is None:
            if p["host"] not in seen_hosts:
                continue  # 那台連不到：不能當成結束
            same = [x for x in cur.values() if x["host"] == p["host"] and x["a"].get("name") == p["name"] and x["status"] != "idle"]
            if len(same) == 1:  # 視窗移到背景後 id 會換
                p.update(sid=same[0]["a"]["id"], idle=0, gone=0)
                changed = True
                continue
            p["gone"] += 1
        else:
            p["gone"] = 0
            p["idle"] = p["idle"] + 1 if e["status"] == "idle" else 0
        if p["gone"] >= 2:
            fire(p, "gone", deliver)
        elif p["idle"] >= 2:
            fire(p, "done", deliver)
        elif (p["idle"], p["gone"]) != was:
            changed = True
    if changed:
        _save()


def resume(deliver) -> None:
    for p in items():
        if p.get("due"):
            _start(p, deliver)
