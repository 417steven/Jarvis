"""每個專案自己選：兩個 session 同時改的時候怎麼分開（主人 2026-12-23 定的）。

project tree＝共用資料夾，撞到同一個檔案才分開，做完自動合併；git worktree＝各改各的，合併由主人決定；沒選＝不檢查。
真正檢查和合併的是 scripts/jarvis-tree（裝在各台的 ~/.local/bin，由 Claude Code 的 hook 呼叫）。這裡只有：
找出專案的資料夾、讓面板切換、把自動合併的結果告訴主人。
裝到新的一台：把 scripts/jarvis-tree 複製過去，跑一次 jarvis-tree install。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shlex
import time

from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)
MODES = ("off", "tree", "wt")
TOOL = "~/.local/bin/jarvis-tree"
SEEN = settings.data_dir / "treemode.json"  # 每一組看到哪個時間了
_found: dict[str, tuple[float, dict]] = {}


def groups() -> dict[str, list[str]]:
    """支援的電腦：{名稱: 哪幾台}。共用家目錄的算一組，裝一次、問一台就好。"""
    shared = [h for h in settings.session_hosts if h in settings.shared_home_hosts]
    return {"local": ["local"], **({"、".join(shared): shared} if shared else {})}


async def _run(hosts: list[str], args: str, timeout: float = 40) -> str:
    """在這一組裡第一台連得上的執行。"""
    from . import sessions

    err = ""
    for h in hosts:
        try:
            code, out, e = await sessions.run(h, f"{TOOL} {args}", timeout)
        except (sessions.SessionError, OSError) as x:
            err = str(x)
            continue
        if code == 0:
            return out
        err = "還沒裝 jarvis-tree" if code == 127 else (e.strip() or out.strip())[-300:]
        if code != 255:  # 255 是 ssh 連不上：換一台；其他是真的有問題
            break
    raise sessions.SessionError(err or "連不上")


async def look(pid: str) -> dict:
    """這個專案的 session 都在改哪些資料夾、各選了什麼。"""
    from . import projects

    if pid in _found and time.time() - _found[pid][0] < 60:
        return _found[pid][1]
    hosts = projects.session_hosts(pid)
    rows, notes = [], []

    async def one(name: str, group: list[str]) -> None:
        ids = [s for s, h in hosts.items() if h in group and re.fullmatch(r"[0-9a-fA-F-]{8,64}", s)]
        if not ids:
            return
        try:
            found, now = await asyncio.gather(_run(group, "find " + " ".join(ids)), _run(group, "json"))
            roots = json.loads(now)["roots"]
            top = json.loads(found)
            rows.extend({"group": name, "root": x["root"], "mode": roots.get(x["root"], {}).get("mode", "off")}
                        for x in top if x["root"] in roots or x["n"] >= max(5, top[0]["n"] / 20))  # 偶爾看一眼的不算
        except Exception as e:  # noqa: BLE001
            notes.append(f"{name} 讀不到：{str(e)[:120]}")

    await asyncio.gather(*(one(n, g) for n, g in groups().items()))
    if no := sorted({h for h in hosts.values() if not any(h in g for g in groups().values())}):
        notes.append("、".join(h for h in no) + " 尚未支援")
    out = {"rows": sorted(rows, key=lambda r: r["group"] != "local"), "notes": notes}
    _found[pid] = (time.time(), out)
    return out


async def choose(pid: str, group: str, root: str, mode: str) -> str:
    """切換一個資料夾；只收 look() 找到的，不能指定任意路徑。"""
    if mode not in MODES or not any(r["group"] == group and r["root"] == root for r in (await look(pid))["rows"]):
        raise ValueError("找不到這個資料夾，重新打開面板再試一次")
    out = await _run(groups()[group], f"{mode} {shlex.quote(root)}")
    _found.clear()
    return out.strip()


def _tell(e: dict) -> str:
    where, files = e["root"].rstrip("/").rsplit("/", 1)[-1], "、".join(e.get("files", [])[:4])
    if e["kind"] == "merged":
        return f"🔀 {where}：「{e['name']}」分開改的已經自動合併（{e['text'][:200]}）"
    return f"⚠️ {where}：「{e['name']}」的改動沒有自動合併，還在分支 {e.get('branch') or '（主要資料夾）'}（{files}）。{e['text'][:200]}\n到那個 session 說「處理合併」就好。"


async def watch(notify) -> None:
    while True:
        seen = read_json(SEEN, {}) or {}
        for name, group in groups().items():
            try:
                events = json.loads(await _run(group, "json", 20))["events"]
            except Exception as e:  # noqa: BLE001
                log.debug("讀不到 %s 的合併紀錄：%s", name, e)
                continue
            last = max((e["t"] for e in events), default=0)
            for e in events if name in seen else []:  # 第一次看：以前的不補報
                if e["t"] > seen[name] and not e.get("asked"):
                    await notify(_tell(e))
            if seen.get(name) != max(last, seen.get(name, 0)):
                seen[name] = max(last, seen.get(name, 0))
                write_json(SEEN, seen)
        await asyncio.sleep(60)
