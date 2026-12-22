"""把 JARVIS 的 skill 同步給各台主機的 Claude Code session（不管用 Claude、Qwen 還是 Mistral 開，都是 Claude Code，讀同一個資料夾）。

- 哪些要同步：SKILLS 面板的「Session 也用」，存在 data/skills/.session.json。
- 寫到每台的 ~/.claude/skills/jarvis-<指令>/SKILL.md（Windows：%USERPROFILE%\\.claude\\skills）。共用家目錄的幾台只寫一台。
- 只動 jarvis- 開頭、裡面有 .jarvis-sync 記號的資料夾：主人自己的 skill、Claude 內建的都不碰。
- 每 10 分鐘看一次內容有沒有變；面板一改就馬上同步。連不上的主機下一輪再試。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import time

from . import ponytail, skills
from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)

FILE = skills.DIR / ".session.json"
DEFAULT = ["精簡開發", "讀論文", "相關研究整理", "去AI味", "追問清楚"]
MARK = ".jarvis-sync"
_CMD = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_state: dict = {"hosts": {}, "at": 0.0, "hash": ""}   # 主機 → {"ok", "hash", "error", "n"}
_kick = asyncio.Event()


def chosen() -> set[str]:
    v = read_json(FILE, None)
    return set(v) if isinstance(v, list) else set(DEFAULT)


def set_session(name: str, on: bool) -> dict:
    s = next((x for x in skills.all_skills() if x["name"] == name), None)
    if not s:
        raise ValueError(f"沒有叫「{name}」的 skill")
    if on and not _CMD.match(s["cmd"] or ""):
        raise ValueError("這個 skill 沒有英文指令，session 叫不到它")
    c = chosen()
    c.add(name) if on else c.discard(name)
    write_json(FILE, sorted(c))
    kick()
    return {"name": name, "session": on}


def _ponytail() -> tuple[str, str]:
    """精簡開發在 JARVIS 那邊是叫工具；給 session 的版本直接放規則和三個固定檢查。"""
    a = ponytail.ASK
    return ("寫或改程式時只寫必要的程式（像資深又懶的工程師）；也用來檢查改動、找能刪的程式、列出 shortcut。使用者提到 ponytail、精簡、少寫程式、程式太肥、review、audit 時使用",
            "寫或改程式時照這些規則：\n" + ponytail.RULES.get(ponytail.level(), ponytail.RULES["full"])
            + f"\n\n使用者打 /ponytail 後面接：\n- review：{a['review']}\n- audit：{a['audit']}\n- debt：{a['debt']}\n- 沒接：照上面的規則重新看剛剛改的程式，能刪的刪，最後列出刪了什麼。")


CUSTOM = {"ponytail": _ponytail}


def _clean(t: str) -> str:
    return t.replace("主人", "使用者").replace("browse_page", "WebFetch")


def render(s: dict) -> str:
    """JARVIS 的 skill → Claude Code 的 SKILL.md。"""
    if s["cmd"] in CUSTOM:
        desc, body = CUSTOM[s["cmd"]]()
    else:
        kws = "、".join(k.rstrip("!！") for k in s["keywords"])
        desc, body = _clean(s["description"]) + (f"。使用者提到這些時使用：{kws}" if kws else ""), _clean(s["steps"])
    fm = [f"name: {s['cmd']}", "description: " + json.dumps(desc[:1000], ensure_ascii=False)]
    if s["mode"] != "auto":  # 手動的、還有 JARVIS 每句都套用的（對話習慣，在背景做事的 session 自己跳出來會卡住）：只有打指令才用
        fm.append("disable-model-invocation: true")
    return ("---\n# 由 JARVIS 同步（SKILLS 面板的「Session 也用」）。要改請改 JARVIS 的 skill，這裡改了會被蓋掉。\n"
            + "\n".join(fm) + f"\n---\n# {s['name']}\n\n{body}\n")


def wanted() -> dict[str, str]:
    """{資料夾名稱: SKILL.md 內容}"""
    c = chosen()
    return {f"jarvis-{s['cmd']}": render(s) for s in skills.all_skills() if s["name"] in c and _CMD.match(s["cmd"] or "")}


def _bash(files: dict[str, str]) -> str:
    keep = " ".join(files)
    out = [f'd="$HOME/.claude/skills"; mkdir -p "$d" || exit 3; keep=" {keep} "',
           f'for f in "$d"/jarvis-*/; do [ -e "$f{MARK}" ] || continue; n=$(basename "$f"); case "$keep" in *" $n "*) ;; *) rm -rf -- "$f";; esac; done']
    for n, text in files.items():
        b = base64.b64encode(text.encode()).decode()
        out.append(f'p="$d/{n}"; if [ -d "$p" ] && [ ! -e "$p/{MARK}" ]; then echo "skip {n}"; else mkdir -p "$p" && touch "$p/{MARK}" && t="$p/.SKILL.md.$$" '
                   f'&& base64 -d <<< {b} > "$t" && {{ if cmp -s "$t" "$p/SKILL.md"; then rm -f "$t"; else mv -f "$t" "$p/SKILL.md"; fi; }} || exit 4; fi')
    return "\n".join(out) + "\necho ok\n"


def _ps(files: dict[str, str]) -> str:
    keep = ",".join(f"'{n}'" for n in files) or "''"
    out = ["$d = Join-Path $env:USERPROFILE '.claude\\skills'; New-Item -ItemType Directory -Force $d | Out-Null", f"$keep = @({keep})",
           f"Get-ChildItem $d -Directory -Filter 'jarvis-*' | Where-Object {{ (Test-Path (Join-Path $_.FullName '{MARK}')) -and ($keep -notcontains $_.Name) }} | Remove-Item -Recurse -Force"]
    for n, text in files.items():
        b = base64.b64encode(text.encode()).decode()
        out.append(f"$p = Join-Path $d '{n}'; if ((Test-Path $p) -and -not (Test-Path (Join-Path $p '{MARK}'))) {{ 'skip {n}' }} else {{ "
                   f"New-Item -ItemType Directory -Force $p | Out-Null; New-Item -ItemType File -Force (Join-Path $p '{MARK}') | Out-Null; "
                   f"$b = [Convert]::FromBase64String('{b}'); $f = Join-Path $p 'SKILL.md'; "
                   f"if (-not (Test-Path $f) -or ([Convert]::ToBase64String([IO.File]::ReadAllBytes($f)) -ne '{b}')) {{ [IO.File]::WriteAllBytes($f, $b) }} }}")
    return "\n".join(out) + "\n'ok'"


async def _push(host: str, files: dict[str, str]) -> str:
    """回傳空字串＝成功，否則是錯誤。"""
    from . import sessions, win_host

    try:
        if host in settings.windows_hosts:
            code, out, err = await win_host.ps(host, _ps(files), timeout=40)
            out = win_host.text_of(out)
        else:
            code, out, err = await sessions.run(host, _bash(files), timeout=40)
    except Exception as e:  # noqa: BLE001
        return str(e)[:200]
    skipped = [x[5:] for x in out.splitlines() if x.startswith("skip ")]
    if skipped:
        log.info("skill 同步 %s：%s 是主人自己的資料夾，沒有覆蓋", host, "、".join(skipped))
    return "" if code == 0 and "ok" in out.split() else (err.strip() or out.strip() or f"代碼 {code}")[-200:]


def _groups() -> list[list[str]]:
    """每一組只要寫成功一台：共用家目錄的幾台算同一組。"""
    shared = [h for h in settings.session_hosts if h in settings.shared_home_hosts]
    return ([shared] if shared else []) + [[h] for h in settings.session_hosts if h not in shared]


async def sync(force: bool = False) -> dict:
    files = wanted()
    h = hashlib.sha1(json.dumps(files, sort_keys=True).encode()).hexdigest()[:10]

    async def one(group: list[str]) -> None:
        if not force and all(_state["hosts"].get(x, {}).get("hash") == h for x in group):
            return
        err = ""
        for host in group:
            err = await _push(host, files)
            if not err:
                for x in group:
                    _state["hosts"][x] = {"ok": True, "hash": h, "error": "", "n": len(files), "via": host}
                return
        for x in group:
            _state["hosts"][x] = {"ok": False, "hash": "", "error": err, "n": 0}
        log.info("skill 同步到 %s 失敗：%s", "、".join(group), err)

    await asyncio.gather(*(one(g) for g in _groups()))
    _state.update(at=time.time(), hash=h)
    return status()


def status() -> dict:
    hosts = _state["hosts"]
    return {"at": _state["at"], "ok": sorted(k for k, v in hosts.items() if v["ok"]),
            "failed": {k: v["error"] for k, v in hosts.items() if not v["ok"]}, "names": sorted(chosen())}


def kick() -> None:
    _kick.set()


async def watch(interval: float = 600) -> None:
    await asyncio.sleep(30)  # 開機先讓其他東西跑起來
    while True:
        try:
            await sync()
        except Exception:  # noqa: BLE001
            log.exception("skill 同步出錯")
        try:
            await asyncio.wait_for(_kick.wait(), interval)
            await asyncio.sleep(2)  # 連續改好幾個，一次送
        except asyncio.TimeoutError:
            pass
        _kick.clear()
