"""Windows 主機（例如 mypc）：沒有 bash／tmux，能做的事比 Linux 主機少。

- 連線：ssh 進去跑 PowerShell（用 -EncodedCommand 送腳本，避開 cmd 的引號規則）。
- 看得到的東西：Claude 桌面 App／Claude Code 在那台開著的 session（~/.claude/sessions/<pid>.json 有名稱和狀態），
  以及它的對話紀錄（~/.claude/projects/*/<session id>.jsonl，只讀檔尾）。
- 能做的動作（每次都先請主人確認）：
  - 開新的背景 session（claude --bg）。目錄要是那台上已經信任過的專案目錄。
  - 對某個 session 接著下指令（claude --bg --resume）。那個 session 還開著的話，Claude 會另開一份
    「帶著同樣對話紀錄的副本」在背景執行，不會出現在原本的視窗裡。
  - 停掉 Jarvis 開的背景 session（claude stop）。
- 做不到：在主人開著的視窗裡打字（Windows 沒有 tmux）、砍程式、tmux。
- 前提：那台的 Claude Code CLI 要登入過（在那台開終端機跑 claude，再 /login）。只登入桌面 App 不算。
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re

from .config import settings

SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]
POWERSHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
TAIL_BYTES = 2_000_000  # 對話紀錄可能有幾百 MB，只搬檔尾回來


# JARVIS 跑在同一台的 WSL 裡時（WINDOWS_LOCAL）：不走 ssh，直接用 WSL interop 執行 Windows 程式
WSL_POWERSHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
WSL_CMD = "/mnt/c/Windows/System32/cmd.exe"
LOCAL_CWD = "/mnt/c/"  # 在 WSL 的家目錄（UNC 路徑）跑 cmd.exe 會跳警告，改在 C:\\ 底下跑


def is_local(host: str) -> bool:
    return host in settings.windows_local


def exec_argv(host: str, cmd: str) -> list[str]:
    """把「交給 ssh 的指令字串」變成實際要執行的 argv。本機 Windows 走 WSL interop。"""
    if not is_local(host):
        return ["ssh", *SSH_OPTS, host, cmd]
    if cmd.startswith(POWERSHELL + " "):
        return [WSL_POWERSHELL, *cmd[len(POWERSHELL) + 1:].split(" ")]
    return [WSL_CMD, "/d", "/s", "/c", cmd]


def exec_cwd(host: str) -> str | None:
    return LOCAL_CWD if is_local(host) else None


class WinError(RuntimeError):
    pass


def is_windows(host: str) -> bool:
    return host in settings.windows_hosts


def ps_command(script: str) -> str:
    """要交給 ssh 的指令字串：輸出固定 UTF-8，不顯示進度條。"""
    full = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; " + script
    return f"{POWERSHELL} -NoProfile -NonInteractive -EncodedCommand {base64.b64encode(full.encode('utf-16-le')).decode()}"


CMD_SAFE = 6000  # Windows 的命令列上限約 8191 字元；超過就改從 stdin 送腳本
# 只讀一行：Windows 的 sshd 不一定會把「輸入結束」傳進來，ReadToEnd 會一直等
_BOOT = ("$b=[Console]::In.ReadLine(); "
         "Invoke-Expression ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b.Trim())))")


def text_of(raw: bytes) -> str:
    """Windows 回來的文字：先當 UTF-8，不行就當 Big5（cmd 自己的錯誤訊息是系統編碼）。"""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("cp950")
        except UnicodeDecodeError:
            return raw.decode(errors="replace")


async def ps(host: str, script: str, timeout: float = 30) -> tuple[int, bytes, str]:
    if not is_windows(host):
        raise WinError(f"{host} 不是 Windows 主機")
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
    cmd, feed = ps_command(script), None
    if len(cmd) > CMD_SAFE:
        # 腳本太長（例如要轉達一大段話）：命令列只放一小段開機程式，真正的腳本用 base64 從 stdin 送
        full = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; " + script
        cmd, feed = ps_command(_BOOT), base64.b64encode(full.encode()) + b"\n"
    proc = await asyncio.create_subprocess_exec(
        *exec_argv(host, cmd), env=env, cwd=exec_cwd(host),
        stdin=asyncio.subprocess.PIPE if feed is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(feed), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise WinError(f"{host}：逾時（{timeout:.0f} 秒）") from None
    err_text = "\n".join(x for x in text_of(err).splitlines() if not x.startswith("#< CLIXML"))
    return proc.returncode or 0, out, err_text


_SESSIONS_PS = r"""
$out = @()
Get-ChildItem "$env:USERPROFILE\.claude\sessions\*.json" -ErrorAction SilentlyContinue | ForEach-Object {
  try { $d = Get-Content $_.FullName -Raw -Encoding UTF8 | ConvertFrom-Json } catch { return }
  if (-not (Get-Process -Id $d.pid -ErrorAction SilentlyContinue)) { return }
  $out += [pscustomobject]@{ id=$d.sessionId; sessionId=$d.sessionId; kind=$d.kind; name=$d.name; status=$d.status;
    pid=$d.pid; cwd=$d.cwd; startedAt=$d.startedAt; entrypoint=$d.entrypoint; statusUpdatedAt=$d.statusUpdatedAt; waitingFor=$d.waitingFor }
}
"##JSON"; ConvertTo-Json -InputObject @($out) -Compress
"""


async def claude_sessions(host: str) -> list[dict]:
    """那台上正在跑的 Claude session。連不上就丟 WinError。"""
    code, out, err = await ps(host, _SESSIONS_PS)
    text = out.decode(errors="replace")
    if "##JSON" not in text:
        raise WinError((err or f"exit {code}").strip()[:300])
    try:
        got = json.loads(text.split("##JSON", 1)[1].strip() or "[]")
    except json.JSONDecodeError as e:
        raise WinError(f"讀不懂 {host} 回的 session 清單：{e}") from None
    return [a for a in (got if isinstance(got, list) else [got]) if isinstance(a, dict) and a.get("id")]


_TAIL_PS = r"""
$f = Get-ChildItem "$env:USERPROFILE\.claude\projects\*\__ID__.jsonl" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
$o = [Console]::OpenStandardOutput()
function Say($s) { $b = [Text.Encoding]::UTF8.GetBytes($s + "`n"); $o.Write($b, 0, $b.Length) }
if (-not $f) { Say "##NOTFOUND"; exit 0 }
Say ("##META " + $f.Length + " " + $f.LastWriteTimeUtc.ToString("o"))
$fs = [IO.File]::Open($f.FullName, 'Open', 'Read', 'ReadWrite')
$n = [Math]::Min(__N__, $fs.Length); $null = $fs.Seek(-$n, 'End')
$buf = New-Object byte[] $n; $got = 0
while ($got -lt $n) { $r = $fs.Read($buf, $got, $n - $got); if ($r -le 0) { break }; $got += $r }
$fs.Close(); Say "##DATA"; $o.Write($buf, 0, $got); $o.Flush()
"""


def _entries(raw: bytes, whole: bool) -> list[tuple[str, str]]:
    """把 jsonl 檔尾轉成 [(誰, 文字)]。只留主人的話、Claude 的文字和它用了哪些工具。"""
    lines = raw.split(b"\n")
    if not whole:
        lines = lines[1:]  # 第一行多半從中間切開
    out: list[tuple[str, str]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        kind = d.get("type")
        if kind not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta"):
            continue
        content = (d.get("message") or {}).get("content")
        if isinstance(content, str):
            blocks = [{"type": "text", "text": content}]
        elif isinstance(content, list):
            blocks = [b for b in content if isinstance(b, dict)]
        else:
            continue
        texts = [b.get("text", "").strip() for b in blocks if b.get("type") == "text" and b.get("text", "").strip()]
        tools = [str(b.get("name")) for b in blocks if b.get("type") == "tool_use"]
        if kind == "user":
            if texts:
                out.append(("主人", "\n".join(texts)))
        else:
            if texts:
                out.append(("Claude", "\n".join(texts)))
            if tools:
                if out and out[-1][0] == "工具":
                    out[-1] = ("工具", out[-1][1] + "、" + "、".join(tools))
                else:
                    out.append(("工具", "、".join(tools)))
    return out


async def resolve(host: str, target: str) -> dict:
    """target 可以是 session id，也可以是名稱（或名稱的一部分）。"""
    target = target.strip()
    sess = await claude_sessions(host)
    if UUID_RE.match(target):
        return next((a for a in sess if a["id"] == target), {"id": target})
    hit = [a for a in sess if target and (target in str(a.get("name") or "") or str(a.get("name") or "") in target)]
    if len(hit) == 1:
        return hit[0]
    names = "、".join(f"「{a.get('name') or a['id']}」" for a in sess) or "（沒有）"
    raise WinError(f"{host} 上找不到名稱符合「{target}」的 Claude session。目前開著的：{names}")


async def session_output(host: str, target: str, max_chars: int = 6000) -> str:
    a = await resolve(host, target)
    sid = a["id"]
    if not UUID_RE.match(sid):
        raise WinError("session id 格式不對")
    code, out, err = await ps(host, _TAIL_PS.replace("__ID__", sid).replace("__N__", str(TAIL_BYTES)), timeout=60)
    if out.startswith(b"##NOTFOUND"):
        raise WinError(f"{host} 上找不到 session {sid} 的對話紀錄")
    if b"##DATA\n" not in out:
        raise WinError((err or f"exit {code}").strip()[:300] or "讀不到對話紀錄")
    head, raw = out.split(b"##DATA\n", 1)
    meta = head.decode(errors="replace").replace("##META", "").split()
    size = int(meta[0]) if meta and meta[0].isdigit() else 0
    entries = _entries(raw, whole=size <= len(raw))
    parts: list[str] = []
    total = 0
    for who, text in reversed(entries):  # 從最新的往回收，收到字數上限為止
        if who != "工具" and len(text) > 1800:
            text = text[:1800] + "…（略）"
        piece = f"[{who}] {text}"
        if total + len(piece) > max_chars and parts:
            break
        parts.append(piece)
        total += len(piece)
    title = f"{host} 的 Claude session「{a.get('name') or sid}」"
    if a.get("status"):
        title += f"（狀態：{a['status']}）"
    if len(meta) > 1:
        title += f"，紀錄最後更新 {meta[1][:19]}Z"
    if not parts:
        return title + "\n（檔尾沒有可讀的對話內容）"
    return title + "\n（以下是最近的對話，舊的在上）\n\n" + "\n\n".join(reversed(parts))


# ---------- run_command：Windows 版的唯讀指令 ----------
_ARG_OK = re.compile(r"^[A-Za-z0-9_.:\\/=,\-]+$")  # 不收空白、引號和 cmd 的特殊字元（& | < > ^ % ! ( )）
ALLOWED = ["arp", "df", "hostname", "ipconfig", "netstat", "nslookup", "nvidia-smi", "ping", "route", "systeminfo", "tasklist", "whoami"]
_DF_PS = ("Get-PSDrive -PSProvider FileSystem | Where-Object { $_.Used -ne $null } | ForEach-Object { "
          "'{0}:  used {1:N1} GB  free {2:N1} GB  {3}' -f $_.Name, ($_.Used/1GB), ($_.Free/1GB), $_.DisplayRoot }")


def parse_command(argv: list[str]) -> list[str]:
    """argv 已經用 shlex 拆好。回傳要執行的參數列；不合規丟 ValueError。"""
    prog, args = argv[0].lower(), argv[1:]
    if prog not in ALLOWED:
        raise ValueError(f"Windows 主機只能用這些唯讀指令：{', '.join(ALLOWED)}（df 會列出各磁碟的用量）")
    for a in args:
        if not _ARG_OK.match(a):
            raise ValueError(f"參數 {a!r} 含有不允許的字元")
    low = [a.lower() for a in args]

    def only(allowed: set[str]) -> None:
        for a in low:
            if a not in allowed:
                raise ValueError(f"{prog} 只能用這些參數：{' '.join(sorted(allowed)) or '（不帶參數）'}")

    if prog in ("hostname", "whoami", "systeminfo", "df"):
        only(set())
    elif prog == "ipconfig":
        only({"/all"})
    elif prog == "tasklist":
        only({"/v", "/svc"})
    elif prog == "netstat":
        for a in low:
            if not re.fullmatch(r"-[anorse]+", a):
                raise ValueError("netstat 只能用 -a -n -o -r -s -e 的組合")
    elif prog == "route":
        only({"print", "-4", "-6"})
        if "print" not in low:
            raise ValueError("route 只能用 route print")
    elif prog == "arp":
        only({"-a"})
    elif prog == "nslookup":
        if len(args) != 1 or args[0].startswith(("-", "/")):
            raise ValueError("nslookup 只能接一個名稱")
    elif prog == "nvidia-smi":
        for a in args:
            if not (a in ("-L", "--list-gpus", "-q", "--query") or a.startswith(("--query-gpu=", "--query-compute-apps=", "--format="))):
                raise ValueError("nvidia-smi 只能不帶參數，或用 -L、-q、--query-gpu=、--query-compute-apps=、--format=")
    elif prog == "ping":
        count, target = 4, None
        it = iter(args)
        for a in it:
            if a.lower() in ("-n", "-c"):
                v = next(it, "")
                if not v.isdigit():
                    raise ValueError(f"ping {a} 後面要接數字")
                count = max(1, min(int(v), 10))
            elif a in ("-4", "-6"):
                continue
            elif a.startswith(("-", "/")):
                raise ValueError("ping 只能用 -n 次數（最多 10）和一個目標")
            elif target is None:
                target = a
            else:
                raise ValueError("ping 一次只能給一個目標")
        if not target:
            raise ValueError("ping 要給目標")
        args = ["-n", str(count), "-w", "2000", target]
    return [prog, *args]


def ssh_command(argv: list[str]) -> str:
    """parse_command() 通過後，交給 ssh 的指令字串（那邊的預設 shell 是 cmd）。"""
    if argv[0] == "df":
        return ps_command(_DF_PS)
    return "chcp 65001>nul & " + " ".join(argv)  # 讓 ipconfig 等程式用 UTF-8 輸出，中文才不會變亂碼


# ---------- 開 session、對 session 下指令 ----------
_WIN_PATH = re.compile(r"^[A-Za-z]:[\\/]")
_SHORT_ID = re.compile(r"^[0-9a-f]{8}$")


def _ps_str(text: str) -> str:
    """把任意字串變成 PowerShell 運算式（base64 帶過去再解開，不必處理引號）。"""
    return f"([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{base64.b64encode(text.encode()).decode()}')))"


def _native_arg(text: str) -> str:
    """Windows PowerShell 5.1 把參數交給 exe 時不會跳脫雙引號：先照 Windows 的規則跳脫好。"""
    text = re.sub(r'(\\*)"', lambda m: m.group(1) * 2 + '\\"', text)
    return re.sub(r"(\\+)$", lambda m: m.group(1) * 2, text)


def _check_cwd(cwd: str) -> str:
    if not _WIN_PATH.match(cwd) or ".." in re.split(r"[\\/]", cwd):
        raise WinError(r"Windows 主機的 cwd 要是絕對路徑，例如 C:\Users\名字\Documents\專案")
    return cwd


_BG_PS = r"""
$ErrorActionPreference = 'Continue'
$st = (& claude auth status 2>$null | Out-String)
if ($st -notmatch '"loggedIn":\s*true') { "##NOLOGIN"; exit 0 }
$d = __CWD__
if (-not (Test-Path -LiteralPath $d -PathType Container)) { "##NODIR"; exit 0 }
Set-Location -LiteralPath $d
$o = (& claude --bg __ARGS__ 2>&1 | ForEach-Object { "$_" } | Out-String)
"##EXIT $LASTEXITCODE"; $o
"""


async def _bg(host: str, cwd: str, args: list[str]) -> str:
    script = _BG_PS.replace("__CWD__", _ps_str(_check_cwd(cwd))).replace("__ARGS__", " ".join(_ps_str(_native_arg(a)) for a in args))
    code, out, err = await ps(host, script, timeout=90)
    text = out.decode(errors="replace").strip()
    if text.startswith("##NOLOGIN"):
        raise WinError(f"{host} 的 Claude Code 還沒登入：請主人在那台開終端機跑 claude，輸入 /login 登入一次（只登入桌面 App 不算）")
    if text.startswith("##NODIR"):
        raise WinError(f"{host} 上沒有這個目錄：{cwd}")
    m = re.match(r"##EXIT (-?\d+)\s*", text)
    if not m:
        raise WinError((err or text or f"exit {code}").strip()[:400])
    body = text[m.end():].strip()
    if m.group(1) != "0":
        if "not trusted" in body:
            raise WinError(f"{host} 還沒信任這個目錄（{cwd}）：請主人在那台的這個目錄開一次 claude 並按信任，之後 Jarvis 才能在這裡開 session")
        raise WinError(body[:400] or f"exit {m.group(1)}")
    return body


async def start_bg(host: str, cwd: str, prompt: str, name: str, model: str = "", effort: str = "") -> str:
    """開一個背景 Claude Code session。回傳 CLI 印的訊息（含短 id）。"""
    return await _bg(host, cwd, [*(["--model", model] if model else []), *(["--effort", effort] if effort else []), "-n", name, *([prompt] if prompt else [])])


async def send_to_session(host: str, target: str, text: str) -> str:
    """對某個 session 接著下指令（target = id 或名稱）。回傳 CLI 印的訊息：會說是接著原本的跑，還是另開了副本。"""
    a = await resolve(host, target)
    sid = a["id"]
    if not UUID_RE.match(sid):
        raise WinError("session id 格式不對")
    cwd = str(a.get("cwd") or "")
    if not cwd:
        raise WinError(f"{host} 上沒有正在跑的 session {sid}，不知道它的工作目錄")
    return await _bg(host, cwd, ["--resume", sid, text])


async def stop_bg(host: str, target: str) -> str:
    """停掉背景 session（對話會保留）。只收 claude --bg 印的 8 碼短 id，或完整 id 的前 8 碼。"""
    short = target.strip().lower()[:8]
    if not _SHORT_ID.match(short):
        raise WinError("要給背景 session 的 id")
    sess = await claude_sessions(host)
    hit = next((a for a in sess if str(a["id"]).startswith(short)), None)
    if not hit:
        raise WinError(f"{host} 上找不到背景 session {short}")
    if hit.get("kind") != "background":
        raise WinError(f"「{hit.get('name') or short}」是主人自己開著的 session，不是背景 session，Jarvis 不能停它")
    code, out, err = await ps(host, f"(& claude stop {short} 2>&1 | ForEach-Object {{ \"$_\" }} | Out-String)", timeout=60)
    return (out.decode(errors="replace").strip() or err.strip() or f"exit {code}")[:300]
