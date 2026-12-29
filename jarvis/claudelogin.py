"""Claude Code 的登入：session 視窗顯示它用哪個帳號，打 /login 換帳號、加帳號（主人 2026-12-27）。

登入是照「設定資料夾」分的，不是照 session。一個登入的地方（takeover.acct：共用家目錄的幾台是同一份）可以有好幾個：
預設的 ~/.claude，加上 add() 建的 ~/.claude-acct/<名稱>（對話紀錄、skill、設定都連回 ~/.claude，只有登入和 session 清單是自己的）。
開 session 時選用哪一個（sessions.start_claude_bg 的 acct），之後它就一直用那個帳號；
在某個資料夾重新登入，用它的 session 都會跟著換。
- accounts()：這台有哪些帳號。add()：加一個帳號資料夾。trust()：把主人在預設帳號信任過的資料夾帶過去（主人按了才做）。
- status()／cached()：在那台跑 `claude auth status --json`，10 分鐘內用上次的結果。
- of_session()：某個 session 實際在用的帳號，看它自己的對話紀錄（不是資料夾現在登入誰）；session 視窗標的是這個。
- start()／code()／cancel()：在那台用 pty 跑 `claude auth login`，把它給的登入連結交給介面；
  主人在瀏覽器登入後把代碼貼回來，寫進它的輸入。成不成功看它的結束碼，再問一次登入狀態確認。
登入連結和代碼不寫 log、不發事件、不經過大腦；只有登入過的操作介面叫得到（ui_routes 的 _guard），沒有做成大腦的工具。
Windows 主機只看得到帳號，不能從這裡登入。Jarvis 大腦自己的登入（另一個 CLAUDE_CONFIG_DIR）不歸這裡管。
"""
from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import logging
import os
import pty
import re
import signal
import struct
import termios
import time

from . import sessions, win_host
from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)

TTL = 600  # 登入狀態記多久
RETRY = 60  # 問不到：多久後再試
FLOW_MAX = 600  # 一次登入流程最多開著幾秒
URL_WAIT = 30
DONE_WAIT = 90
PLANS = {"max": "Max", "pro": "Pro", "team": "Team", "enterprise": "Enterprise", "free": "Free"}
# 只認官方登入頁的網址：指令換了輸出格式就當成拿不到，不把別的連結交給介面
URL = re.compile(rb"https://(?:claude\.ai|claude\.com|platform\.claude\.com|console\.anthropic\.com)/[A-Za-z0-9_\-./]*oauth/authorize\?[A-Za-z0-9_\-.~%=&+]+")
_ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[A-Za-z]|\x1b[=>]")
_DROP = ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")  # 要看、要換的是主人的登入

_st: dict[str, tuple[float, dict | None]] = {}  # 「登入的地方/帳號名稱」→ (時間, 狀態)
_asking: dict[str, asyncio.Task] = {}
_flows: dict[str, "_Flow"] = {}
_names: dict[str, tuple[float, list[str]]] = {}  # 登入的地方 → (時間, 另外加的帳號名稱)


class LoginError(sessions.SessionError):
    pass


def place(host: str) -> str:
    from . import takeover

    return takeover.acct(host)


def _key(host: str, acct: str = "") -> str:
    if acct and not sessions.ACCT_RE.match(acct):
        raise LoginError("帳號名稱格式不對")
    return f"{place(host)}/{acct}"


def hosts_of(key: str) -> list[str]:
    key = key.partition("/")[0]
    return [h for h in settings.session_hosts if place(h) == key] or [key]


def _env() -> dict:
    return {k: v for k, v in os.environ.items() if k not in _DROP}


def mask(email: str) -> str:
    a, at, b = str(email or "").partition("@")
    return (a[:1] + "***" + at + b) if at else ("***" if a else "")


HUE_FILE = settings.data_dir / "acct_colors.json"
_hues: dict[str, int] | None = None


def hue(email: str) -> int | None:
    """這個帳號在介面上用第幾個顏色（主人 2026-12-28：帳號用不同顏色標）。照第一次看到的順序排，記下來之後不變：顏色跟著帳號走。"""
    global _hues
    e = (email or "").strip().lower()
    if not e:
        return None
    if _hues is None:
        got = read_json(HUE_FILE, {})
        _hues = {str(k): int(v) for k, v in got.items() if isinstance(v, int)} if isinstance(got, dict) else {}
    if e not in _hues:
        _hues[e] = len(_hues)
        write_json(HUE_FILE, _hues)
    return _hues[e]


def parse(out: str) -> dict:
    """`claude auth status --json` 的輸出 → 介面要的幾個欄位。"""
    m = re.search(r"\{.*\}", out or "", re.S)
    try:
        d = json.loads(m[0]) if m else None
    except ValueError:
        d = None
    if not isinstance(d, dict) or "loggedIn" not in d:
        raise LoginError("讀不到登入狀態")
    sub = str(d.get("subscriptionType") or "")
    plan = PLANS.get(sub.lower(), sub.capitalize())
    x = re.search(r"(\d+)x", str(d.get("planTier") or ""))
    if x and plan:
        plan += f" {x[1]}x"
    email = str(d.get("email") or "")[:120]
    return {"in": bool(d.get("loggedIn")), "email": email, "plan": plan[:40], "method": str(d.get("authMethod") or "")[:40], "hue": hue(email)}


async def _status_out(host: str, acct: str = "") -> str:
    if win_host.is_windows(host):
        if acct:
            raise LoginError("Windows 主機只有預設帳號")
        _, raw, _ = await win_host.ps(host, "& claude auth status --json 2>$null | Out-String", timeout=25)
        return win_host.text_of(raw)
    _, out, _ = await sessions.run(host, f"{sessions.acct_env(acct)}{sessions.CLAUDE} auth status --json 2>/dev/null", timeout=25)
    return out


async def status(host: str, fresh: bool = False, acct: str = "") -> dict | None:
    """這台這個帳號資料夾登入的帳號：{in, email, plan, method, name}；問不到回上次知道的（可能是 None）。"""
    sessions._check_host(host)
    k = _key(host, acct)
    t, d = _st.get(k, (0.0, None))
    if not fresh and time.time() - t < TTL:
        return d
    try:
        d = parse(await _status_out(host, acct)) | {"name": acct}
        _st[k] = (time.time(), d)
    except Exception as e:  # noqa: BLE001  連不上、沒裝 claude：留著上次的，晚一點再問
        log.info("問不到 %s 的 Claude 登入狀態：%s", k, str(e)[:200])
        _st[k] = (time.time() - TTL + RETRY, d)
    return d


def cached(host: str, acct: str = "") -> dict | None:
    """現在知道的帳號，不等：沒有或太舊就在背景問一次，下次就有。"""
    try:
        k = _key(host, acct)
    except Exception:  # noqa: BLE001
        return None
    t, d = _st.get(k, (0.0, None))
    if time.time() - t >= TTL and k not in _asking:
        task = _asking[k] = asyncio.ensure_future(status(host, fresh=True, acct=acct))
        task.add_done_callback(lambda _t: _asking.pop(k, None))
    return d


# ---------- 這個 session 實際在用的帳號 ----------
# 主人 2026-12-28：桌面程式開的 session 被標成資料夾登入的帳號，標錯了。
# 資料夾現在登入誰，不等於每個 session 用誰：桌面程式開的 session 用桌面程式自己的登入，資料夾換登入之前開的也可能還是舊帳號。
# Claude Code 每次起來都在對話紀錄裡記一筆 credential_org（這次用的登入屬於哪個組織）：拿最後一筆，去對 .claude.json 的 knownAccounts。
WHO_TTL = 120
_who: dict[str, dict] = {}  # session id → {t, off 對話紀錄掃到哪, org, oname 組織名稱, emails 那個組織裡這台登入過的帳號}
_who_asking: set[str] = set()
_brain: list = [0.0, None]  # 大腦自己那個設定資料夾登入的帳號：只拿來查某個帳號是什麼方案

_WHO_SH = r"""
command -v python3 >/dev/null || { echo '##NOPY'; exit 0; }
python3 - __ID__ __OFF__ <<'PY'
import glob, json, os, re, sys
home = os.path.expanduser("~")
fs = sorted(glob.glob(home + "/.claude/projects/*/" + sys.argv[1] + ".jsonl"), key=os.path.getmtime)
size, org, pat = 0, "-", b'"type":"credential_org"'
if fs:
    size = end = os.path.getsize(fs[-1])
    off = max(0, int(sys.argv[2]) - 100)
    with open(fs[-1], "rb") as f:
        while end > off and org == "-":  # 從檔尾往回找，一次 8 MB：最後一筆通常離檔尾不遠
            start = max(off, end - (8 << 20))
            f.seek(start)
            buf = f.read(end - start + 100)
            i = buf.rfind(pat)
            if i >= 0:
                m = re.match(rb',"organizationUuid":"([0-9a-f-]{36})"', buf[i + len(pat):i + len(pat) + 70])
                org = m.group(1).decode() if m else "?"
            end = start
emails, name = set(), ""
if len(org) == 36:
    for p in [home + "/.claude.json"] + glob.glob(home + "/.claude-acct/*/.claude.json"):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        o = d.get("oauthAccount") or {}
        accs = list((d.get("knownAccounts") or {}).values())
        accs.append({"emailAddress": o.get("emailAddress"), "organizations": {o.get("organizationUuid"): o.get("organizationName")}})
        for a in accs:
            orgs = a.get("organizations") if isinstance(a, dict) else None
            if isinstance(orgs, dict) and org in orgs:
                emails.add(str(a.get("emailAddress") or ""))
                name = name or str(orgs[org] or "")
clean = lambda x: re.sub(r"\s+", " ", x).strip()
print("\t".join(["##WHO %d %s" % (size, org), clean(name)] + sorted(clean(e) for e in emails if e)))
PY
"""

_WHO_PS = r"""
$o = [Console]::OpenStandardOutput()
function Say($s) { $b = [Text.Encoding]::UTF8.GetBytes($s + "`n"); $o.Write($b, 0, $b.Length) }
$f = Get-ChildItem "$env:USERPROFILE\.claude\projects\*\__ID__.jsonl" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
$size = 0; $org = '-'; $pat = '"type":"credential_org"'
if ($f) {
  $enc = [Text.Encoding]::GetEncoding(28591)
  $fs = [IO.File]::Open($f.FullName, 'Open', 'Read', 'ReadWrite'); $size = $fs.Length; $end = $size; $off = [Math]::Max(0, __OFF__ - 100)
  while ($end -gt $off -and $org -eq '-') {
    $start = [Math]::Max($off, $end - 8MB); $n = [int][Math]::Min($size - $start, $end - $start + 100)
    $null = $fs.Seek($start, 'Begin'); $buf = New-Object byte[] $n; $got = 0
    while ($got -lt $n) { $r = $fs.Read($buf, $got, $n - $got); if ($r -le 0) { break }; $got += $r }
    $s = $enc.GetString($buf, 0, $got); $i = $s.LastIndexOf($pat, [StringComparison]::Ordinal)
    if ($i -ge 0) {
      $m = [regex]::Match($s.Substring($i + $pat.Length, [Math]::Min(70, $s.Length - $i - $pat.Length)), '^,"organizationUuid":"([0-9a-f-]{36})"')
      $org = if ($m.Success) { $m.Groups[1].Value } else { '?' }
    }
    $end = $start
  }
  $fs.Close()
}
$emails = @(); $name = ''
if ($org.Length -eq 36) {
  try {
    Add-Type -AssemblyName System.Web.Extensions
    $js = New-Object Web.Script.Serialization.JavaScriptSerializer; $js.MaxJsonLength = [int]::MaxValue
    $d = $js.DeserializeObject([IO.File]::ReadAllText("$env:USERPROFILE\.claude.json", [Text.Encoding]::UTF8))
    $accs = @(); if ($d['knownAccounts']) { $accs += $d['knownAccounts'].Values }
    $oa = $d['oauthAccount']; if ($oa) { $accs += @{ emailAddress = $oa['emailAddress']; organizations = @{ [string]$oa['organizationUuid'] = $oa['organizationName'] } } }
    foreach ($a in $accs) {
      $g = $a['organizations']
      if ($g -and $g.ContainsKey($org)) { if ($a['emailAddress']) { $emails += [string]$a['emailAddress'] }; if (-not $name) { $name = [string]$g[$org] } }
    }
  } catch {}
}
$clean = { param($x) ([string]$x -replace '\s+', ' ').Trim() }
Say ((@("##WHO $size $org", (& $clean $name)) + @($emails | Sort-Object -Unique | ForEach-Object { & $clean $_ })) -join "`t")
"""


async def _who_ask(host: str, sid: str) -> None:
    w = _who.get(sid) or {"off": 0, "org": "", "oname": "", "emails": []}
    fill = lambda s: s.replace("__ID__", sid).replace("__OFF__", str(int(w["off"])))  # noqa: E731
    try:
        if win_host.is_windows(host):
            _, raw, _ = await win_host.ps(host, fill(_WHO_PS), timeout=90)
            out = raw.decode("utf-8", "replace")
        else:
            _, out, _ = await sessions.run(host, fill(_WHO_SH), timeout=90)
        m = re.search(r"##WHO (\d+) (\S+)\t([^\t\r\n]*)((?:\t[^\t\r\n]+)*)", out)
        if not m:
            raise LoginError("那台沒有 python3" if "##NOPY" in out else "那台沒有回答")
        if m[2] != "-":  # "-"＝新長出來的這一段裡沒有：沿用之前查到的
            w = w | {"org": m[2], "oname": m[3][:80], "emails": [e[:120] for e in m[4].split("\t") if e]}
        _who[sid] = w | {"off": int(m[1]), "t": time.time()}
    except Exception as e:  # noqa: BLE001  連不上：留著上次的，晚一點再問
        log.info("查不到 session %s 用的帳號：%s", sid[:8], str(e)[:200])
        _who[sid] = w | {"t": time.time() - WHO_TTL + RETRY}


async def _brain_ask() -> None:
    try:  # Jarvis 自己的環境變數原樣帶著（CLAUDE_CONFIG_DIR 指向大腦的資料夾）
        p = await asyncio.create_subprocess_exec(os.path.expanduser("~/.local/bin/claude"), "auth", "status", "--json",
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            out, _ = await asyncio.wait_for(p.communicate(), 25)
        finally:
            with contextlib.suppress(ProcessLookupError):
                p.kill()
        _brain[:] = [time.time(), parse(out.decode("utf-8", "replace"))]
    except Exception:  # noqa: BLE001
        _brain[0] = time.time() - TTL + RETRY


def _plan_of(email: str) -> str:
    """這個帳號是什麼方案：只要它是哪個資料夾（任何一台，或大腦的）現在登入的帳號就知道。"""
    for _, d in [*_st.values(), _brain]:
        if d and d.get("plan") and str(d.get("email") or "").lower() == email.lower():
            return d["plan"]
    return ""


def of_session(host: str, sid: str, ttl: float = WHO_TTL) -> dict | None:
    """這個 session 實際在用的帳號，不等。還沒查到回 None（先不標，免得先標錯）；對話紀錄裡沒寫（剛開、還沒講過話）回資料夾登入的。
    name 一律是它的帳號資料夾（/login 卡片靠它認「這個 session 的」）；other＝跟資料夾現在登入的不是同一個帳號。"""
    folder = cached(host, sessions.acct_of(sid))
    if not win_host.UUID_RE.match(sid or ""):
        return folder
    w = _who.get(sid)
    if (not w or time.time() - w["t"] >= ttl) and sid not in _who_asking:  # ttl：SESSIONS 清單只要顏色，隔久一點才重查
        _who_asking.add(sid)
        asyncio.ensure_future(_who_ask(host, sid)).add_done_callback(lambda _t: _who_asking.discard(sid))
    if os.environ.get("CLAUDE_CONFIG_DIR") and time.time() - _brain[0] >= TTL:
        _brain[0] = time.time()
        asyncio.ensure_future(_brain_ask())
    if not w:
        return None
    if len(w["org"]) != 36:
        return None if w["org"] else folder  # "?"：這次的登入不屬於哪個組織（API key 之類），不亂標
    emails = [e.lower() for e in w["emails"]]
    if folder and str(folder.get("email") or "").lower() in emails:
        return folder
    email = w["emails"][0] if len(emails) == 1 else ""  # 同一個組織有好幾個帳號登入過這台：分不出是誰，標組織名稱
    return {"in": True, "email": email, "plan": _plan_of(email) if email else "", "method": "" if email else (w["oname"] or "別的帳號"),
            "name": sessions.acct_of(sid), "other": folder is not None, "hue": hue(email)}


# ---------- 帳號資料夾 ----------
async def names(host: str, fresh: bool = False) -> list[str]:
    """這個登入的地方另外加的帳號名稱（不含預設）。"""
    sessions._check_host(host)
    if win_host.is_windows(host):
        return []
    k = place(host)
    t, got = _names.get(k, (0.0, []))
    if fresh or time.time() - t >= TTL:
        try:
            _, out, _ = await sessions.run(host, 'for d in "$HOME"/.claude-acct/*/; do [ -d "$d" ] && basename "$d"; done; echo "##END"', timeout=8)
            if "##END" not in out:
                raise sessions.SessionError("沒有回應")
            got = [x for x in out.split("##END")[0].split() if sessions.ACCT_RE.match(x)]
            _names[k] = (time.time(), got)
        except sessions.SessionError as e:
            log.info("讀不到 %s 的帳號資料夾：%s", k, str(e)[:200])
            _names[k] = (time.time() - TTL + RETRY, got)
    return list(got)


async def accounts(host: str, fresh: bool = False) -> list[dict]:
    """這台開 session 能選的帳號，第一個是預設：{name, in, email, plan, method}。問不到狀態的 in 是 None。"""
    ns = ["", *await names(host, fresh)]
    sts = await asyncio.gather(*(status(host, fresh, n) for n in ns))
    return [(d or {"in": None, "email": "", "plan": "", "method": ""}) | {"name": n} for n, d in zip(ns, sts)]


# 新帳號資料夾：主人的對話紀錄、skill、設定（含 hook）都用連結指回 ~/.claude，換帳號開的 session 才有一樣的規則和記憶。
# 登入（.credentials.json）、.claude.json、sessions、jobs 不連：那些是每個帳號自己的。
_ADD_SH = r"""
n=__N__; src="$HOME/.claude"; d="$HOME/.claude-acct/$n"
[ -d "$src" ] || { echo '##NOSRC'; exit 0; }
[ -e "$d" ] && { echo '##EXISTS'; exit 0; }
mkdir -p "$HOME/.claude-acct" && chmod 700 "$HOME/.claude-acct" && mkdir -m 700 "$d" || exit 3
mkdir -p "$src/projects" "$src/skills"
for x in projects skills agents commands rules output-styles workflows plugins settings.json CLAUDE.md keybindings.json; do
  [ -e "$src/$x" ] && ln -s "../../.claude/$x" "$d/$x"
done
echo '##MADE'
"""
# 只帶兩種東西過去：第一次啟動的介面設定（不然互動 session 會停在選主題的畫面），
# 和（__T__ 是 1 才帶）主人已經在預設帳號按過「信任」的資料夾。其他都不抄，尤其是帳號資料。
_SEED_SH = r"""
command -v python3 >/dev/null || { echo '##NOPY'; exit 0; }
[ -d "$HOME/.claude-acct/"__N__ ] || { echo '##NODIR'; exit 0; }
python3 - __N__ __T__ <<'PY'
import json, os, sys, tempfile
d = os.path.join(os.path.expanduser("~"), ".claude-acct", sys.argv[1])
try:
    a = json.load(open(os.path.expanduser("~/.claude.json"), encoding="utf-8"))
except Exception:
    print("##NOJSON"); sys.exit(0)
dst = os.path.join(d, ".claude.json")
try:
    b = json.load(open(dst, encoding="utf-8"))
except Exception:
    b = {}
for k in ("hasCompletedOnboarding", "lastOnboardingVersion", "theme"):
    if k in a:
        b.setdefault(k, a[k])
n = 0
if sys.argv[2] == "1":
    pj = b.setdefault("projects", {})
    for p, v in (a.get("projects") or {}).items():
        if isinstance(v, dict) and v.get("hasTrustDialogAccepted") and not (pj.get(p) or {}).get("hasTrustDialogAccepted"):
            pj.setdefault(p, {})["hasTrustDialogAccepted"] = True
            n += 1
fd, t = tempfile.mkstemp(dir=d, prefix=".claude.json.")
with os.fdopen(fd, "w", encoding="utf-8") as f:
    json.dump(b, f)
os.replace(t, dst)
print("##SEED", n)
PY
"""


async def _seed(host: str, name: str, trust: bool) -> int:
    _, out, err = await sessions.run(host, _SEED_SH.replace("__N__", name).replace("__T__", "1" if trust else "0"), timeout=20)
    m = re.search(r"##SEED (\d+)", out)
    if m:
        return int(m[1])
    if trust:
        raise LoginError("那台沒有 python3，沒辦法把信任過的資料夾帶過去" if "##NOPY" in out else
                         "沒有這個帳號資料夾" if "##NODIR" in out else
                         "那台的預設帳號還沒有信任過任何資料夾" if "##NOJSON" in out else f"沒有成功：{(err or out).strip()[:200]}")
    return 0


async def add(host: str, name: str, trust: bool = False) -> list[dict]:
    """在這台加一個帳號資料夾（還沒登入）：回 accounts()。trust＝主人勾了「沿用已信任的資料夾」。"""
    sessions._check_host(host)
    if win_host.is_windows(host):
        raise LoginError("Windows 主機還不能加帳號：只能用那台預設登入的帳號。")
    name = str(name or "").strip().lower()
    if not sessions.ACCT_RE.match(name) or name == "default":
        raise LoginError("名稱只能用小寫英文、數字和 -，24 個字以內（例：work、lab2）。")
    _, out, err = await sessions.run(host, _ADD_SH.replace("__N__", name), timeout=20)
    if "##EXISTS" in out:
        raise LoginError(f"已經有叫「{name}」的帳號了。")
    if "##NOSRC" in out:
        raise LoginError(f"{host} 上還沒用過 Claude Code（沒有 ~/.claude），先在那台登入預設帳號。")
    if "##MADE" not in out:
        raise LoginError(f"沒辦法在 {host} 建立帳號資料夾：{(err or out).strip()[:200]}")
    n = await _seed(host, name, bool(trust))
    log.info("Claude 帳號：%s 加了「%s」%s", place(host), name, f"（帶了 {n} 個信任過的資料夾）" if trust else "")
    return await accounts(host, fresh=True)


async def trust(host: str, name: str) -> int:
    """把主人在預設帳號信任過的資料夾帶到這個帳號：回帶了幾個。只有主人在卡片上按了才叫。"""
    sessions._check_host(host)
    if win_host.is_windows(host) or not sessions.ACCT_RE.match(name or ""):
        raise LoginError("只有另外加的帳號需要這個。")
    n = await _seed(host, name, True)
    log.info("Claude 帳號：%s 的「%s」帶了 %d 個信任過的資料夾", place(host), name, n)
    return n


class _Flow:
    def __init__(self, key: str, host: str):
        self.key, self.host = key, host
        self.buf = b""
        self.url = ""
        self.fd = -1
        self.proc: asyncio.subprocess.Process | None = None
        self.ready = asyncio.Event()
        self.timer: asyncio.TimerHandle | None = None
        self.busy = False

    def read(self) -> None:
        try:
            d = os.read(self.fd, 65536)
        except BlockingIOError:
            return
        except OSError:
            d = b""
        if not d:
            self.unwatch()
            self.ready.set()
            return
        if len(self.buf) < 400_000:
            self.buf += d
        if not self.url:
            m = URL.search(self.buf)
            if m and b"\n" in self.buf[m.end():]:  # 整行都到了才算
                self.url = m[0].decode()
                self.ready.set()

    def unwatch(self) -> None:
        if self.fd >= 0:
            with contextlib.suppress(Exception):
                asyncio.get_running_loop().remove_reader(self.fd)

    def said(self, start: int, secret: str = "") -> str:
        """它從 start 之後講的話（去掉顏色碼和貼進去的代碼）。"""
        s = _ANSI.sub("", self.buf[start:].decode("utf-8", "replace"))
        if secret:
            s = s.replace(secret, "")
        if "Finishing sign-in" in s:
            s = s.split("Finishing sign-in", 1)[1].lstrip("….. ")
        return re.sub(r"\s+", " ", s).strip()[:300]


async def _end(f: _Flow) -> None:
    if f.timer:
        f.timer.cancel()
        f.timer = None
    f.unwatch()
    p = f.proc
    if p and p.returncode is None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(p.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(p.wait(), 3)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(p.pid, signal.SIGKILL)
    if f.fd >= 0:
        with contextlib.suppress(OSError):
            os.close(f.fd)
        f.fd = -1
    if _flows.get(f.key) is f:
        _flows.pop(f.key)


def _argv(host: str, acct: str = "") -> tuple[list[str], dict]:
    # BROWSER=true：不要在那台自己開瀏覽器（主人可能在別台裝置上），一律走「連結＋代碼」
    if host == "local":
        cfg = {"CLAUDE_CONFIG_DIR": os.path.expanduser(f"~/.claude-acct/{acct}")} if acct else {}
        return [os.path.expanduser("~/.local/bin/claude"), "auth", "login", "--claudeai"], _env() | {"BROWSER": "true", "TERM": "xterm"} | cfg
    cfg = f"CLAUDE_CONFIG_DIR={sessions.acct_dir(acct)} " if acct else ""
    return ["ssh", "-tt", *sessions.ssh_opts(), host, f"{cfg}BROWSER=true TERM=xterm {sessions.CLAUDE} auth login --claudeai"], dict(os.environ)


async def start(host: str, acct: str = "") -> dict:
    """開始登入這個帳號資料夾：回 {url, hosts, now, name}。同一個資料夾一次只有一個流程，重新開始會取消上一個。"""
    sessions._check_host(host)
    if win_host.is_windows(host):
        raise LoginError("Windows 主機還不能從這裡登入：請在那台的終端機打 claude auth login。")
    k = _key(host, acct)
    if acct and acct not in await names(host, fresh=True):  # 不存在的話 claude 會自己建一個空的，裡面沒有主人的規則
        raise LoginError(f"沒有叫「{acct}」的帳號，先加一個。")
    old = _flows.get(k)
    if old:
        if old.busy:
            raise LoginError("這台正在登入中，請等它完成。")
        await _end(old)
    f = _Flow(k, host)
    argv, env = _argv(host, acct)
    master, slave = pty.openpty()
    try:
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 1000, 0, 0))  # 夠寬，連結才不會被折行
        f.proc = await asyncio.create_subprocess_exec(*argv, stdin=slave, stdout=slave, stderr=slave, env=env, start_new_session=True)
    except Exception as e:  # noqa: BLE001
        os.close(master)
        raise LoginError(f"沒辦法在 {host} 開始登入：{str(e)[:200]}") from None
    finally:
        os.close(slave)
    f.fd = master
    os.set_blocking(master, False)
    loop = asyncio.get_running_loop()
    loop.add_reader(master, f.read)
    _flows[k] = f
    f.timer = loop.call_later(FLOW_MAX, lambda: asyncio.ensure_future(_end(f)))
    try:
        await asyncio.wait_for(f.ready.wait(), URL_WAIT)
    except asyncio.TimeoutError:
        pass
    if not f.url:
        why = f.said(0)
        await _end(f)
        raise LoginError(f"{host} 沒有給登入連結" + (f"：{why}" if why else "（等了 30 秒）"))
    log.info("Claude 登入：%s 開始（等主人貼回代碼）", k)
    return {"url": f.url, "hosts": hosts_of(k), "now": await status(host, acct=acct), "name": acct}


async def code(host: str, text: str, acct: str = "") -> dict:
    """把主人貼回來的代碼交給那台的登入指令：回 {acct, hosts}。"""
    k = _key(host, acct)
    f = _flows.get(k)
    if not f or not f.proc or f.proc.returncode is not None:
        raise LoginError("登入流程已經結束（超過 10 分鐘，或已取消），請再打一次 /login。")
    c = (text or "").strip()
    if not c or len(c) > 800 or re.search(r"[\s\x00-\x1f\x7f]", c):
        raise LoginError("代碼的格式不對：請把登入頁給的那一整串貼上來（中間沒有空白）。")
    if f.busy:
        raise LoginError("正在登入，請等一下。")
    f.busy = True
    try:
        at = len(f.buf)
        try:
            os.write(f.fd, c.encode() + b"\r")
            rc = await asyncio.wait_for(f.proc.wait(), DONE_WAIT)
        except asyncio.TimeoutError:
            raise LoginError("等了一分半那台還沒登入完成，已取消，請再打一次 /login。") from None
        except OSError:
            raise LoginError("登入流程中斷了，請再打一次 /login。") from None
        await asyncio.sleep(0.1)
        f.read()  # 結束前講的最後幾句
        why = f.said(at, c)
    finally:
        f.busy = False
        await _end(f)
    if rc != 0:
        log.info("Claude 登入：%s 沒有成功（結束碼 %s）", k, rc)
        why = why.rstrip(" .。")
        raise LoginError("登入沒有成功" + (f"：{why}" if why else "") + "。要再試一次請重新打 /login。")
    st = await status(host, fresh=True, acct=acct)
    if not st or not st.get("in"):
        raise LoginError("那台說登入完成了，但查不到登入狀態，請到那台確認。")
    log.info("Claude 登入：%s 現在是 %s（%s）", k, mask(st["email"]) or st["method"], st["plan"])
    return {"acct": st, "hosts": hosts_of(k)}


async def cancel(host: str, acct: str = "") -> None:
    f = _flows.get(_key(host, acct))
    if f and not f.busy:
        await _end(f)
