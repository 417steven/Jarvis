"""管理各台 server 上的工作：tmux session、Claude Code session（互動／背景／雲端）、pipeline 程式。

安全設計：
- 大腦拿不到 shell。這裡每個操作都是寫死的指令範本，參數一律 shlex.quote。
- 腳本經由 stdin 送給遠端的 `bash -s`，所以參數不會出現在 process 的命令列上。
- 主機只能是 SESSION_HOSTS 裡列的；會改變狀態的操作由 tools.py 先跟主人確認。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import shutil
import re
import time
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import ponytail
from .config import settings

SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]
CLAUDE = '"$HOME/.local/bin/claude"'

# 一個 Claude 帳號一個設定資料夾（主人 2026-12-27：同一台的 session 要能用不同帳號）。
# ""＝預設的 ~/.claude；其他在 ~/.claude-acct/<名稱>，對話紀錄、skill、設定都連回 ~/.claude，
# 只有登入和 session 清單是自己的（claudelogin.add 建的）。
ACCT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,23}$")
ACCT: dict[str, str] = {}  # session id → 帳號名稱（清單掃到的；用預設帳號的不記）


def acct_dir(acct: str) -> str:
    if not ACCT_RE.match(acct or ""):
        raise SessionError("帳號名稱格式不對")
    return f'"$HOME/.claude-acct/{acct}"'


def acct_env(acct: str) -> str:
    """腳本開頭用：接下來的 claude 指令用哪個帳號（預設帳號＝空字串）。"""
    return f"export CLAUDE_CONFIG_DIR={acct_dir(acct)}\n" if acct else ""


def acct_of(sid: str) -> str:
    """這個 session 用哪個帳號：完整 id，或 claude 印的前 8 碼。"""
    sid = str(sid or "")
    if sid in ACCT:
        return ACCT[sid]
    return next((v for k, v in ACCT.items() if k.startswith(sid)), "") if len(sid) >= 8 else ""


def attach_cmd(sid: str, job: str) -> str:
    """接上背景 session 的指令（給 tmux 跑的那一串）：要用開它的那個帳號資料夾才找得到。"""
    a = acct_of(sid)
    return (f"env CLAUDE_CONFIG_DIR={acct_dir(a)}" if a else "env -u CLAUDE_CONFIG_DIR") + f" {CLAUDE} attach {shlex.quote(job)}"


def ssh_opts() -> list[str]:
    """mercury 模式：連線開著不關，下一個指令直接用同一條（10 分鐘沒用才關；對方斷線約 10 秒內會發現）。"""
    from . import mercury

    if not mercury.on():
        return SSH_OPTS
    d = settings.data_dir / "ssh"
    d.mkdir(mode=0o700, exist_ok=True)
    return [*SSH_OPTS, "-o", "ControlMaster=auto", "-o", f"ControlPath={d}/%C", "-o", "ControlPersist=600",
            "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2"]


def is_courier(a: dict) -> bool:
    """JARVIS 自己待命的信差（courier.py），不是主人的 session。"""
    return re.split(r"[\\/]", str(a.get("cwd") or "").rstrip("\\/"))[-1] == "jarvis-courier"


NAME_RE = re.compile(r"^[\w.\-]{1,64}$")


class SessionError(RuntimeError):
    pass


class NotStarted(SessionError):
    """視窗開了，但要主人先處理一件事才會開始做。"""


@dataclass
class Snapshot:
    host: str
    ok: bool
    error: str = ""
    tmux: list[dict] = field(default_factory=list)
    agents: list[dict] = field(default_factory=list)
    procs: list[dict] = field(default_factory=list)
    finished: list[dict] = field(default_factory=list)  # 最近結束的背景 session（不畫在介面上，只用來回報）
    asleep: list[dict] = field(default_factory=list)  # 做完一輪的背景 session（done）：程式可能已經被收掉，見 _asleep


def _check_host(host: str) -> str:
    if host not in settings.session_hosts:
        raise SessionError(f"主機 {host!r} 不在 SESSION_HOSTS（{', '.join(settings.session_hosts)}）")
    return host


def _check_name(name: str) -> str:
    if not NAME_RE.match(name):
        raise SessionError(f"名稱 {name!r} 只能用英數字、底線、點、減號")
    return name


# JARVIS 是 systemd 的服務時，重啟會把服務底下所有程式一起砍掉（KillMode=control-group）。Claude Code 的背景 daemon 是第一個用到它的
# claude 指令順手開的、tmux 的 server 也是第一個 tmux 指令開的，所以它們和裡面所有 session 都算 JARVIS 的子程式，每次重啟都被砍：
# 2026-12-26 主人按「現在重啟」，正在做事的背景 session 當場不見，面板顯示 failed。
# 會用到 claude 或 tmux 的本機指令改成另開一個 scope 跑（systemd-run --user --scope），開出來的 daemon 就不在 JARVIS 的服務底下。
_scope: list[str] | None = None
log = logging.getLogger(__name__)


async def _scope_cmd() -> list[str]:
    global _scope
    if _scope is None:
        _scope = []
        if os.environ.get("INVOCATION_ID") and shutil.which("systemd-run"):  # 不是 systemd 開的（手動跑、Mac）就不用
            how = ["systemd-run", "--user", "--scope", "--quiet", "--collect", "--"]
            try:
                p = await asyncio.create_subprocess_exec(*how, "true", stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                if await asyncio.wait_for(p.wait(), 10) == 0:
                    _scope = how
            except (OSError, asyncio.TimeoutError):
                pass
            log.info("本機的 Claude／tmux 指令%s", "另開 scope 跑：重啟 JARVIS 不會砍到背景 session" if _scope else "沒辦法另開 scope（systemd-run 不能用）：重啟 JARVIS 會連背景 session 一起關掉")
    return _scope


async def run(host: str, script: str, timeout: float = 30) -> tuple[int, str, str]:
    """在主機上跑一段 bash 腳本（local = Jarvis 所在的機器）。"""
    _check_host(host)
    if host in settings.windows_hosts:
        raise SessionError(f"{host} 是 Windows 主機，不支援這個操作（沒有 bash／tmux；開 session 只能用 background，"
                           "對 session 下指令用 send_to_claude_session）")
    if host == "local":
        cmd = [*(await _scope_cmd() if CLAUDE in script or "tmux " in script else []), "bash", "-s"]
    else:
        cmd = ["ssh", *ssh_opts(), host, "bash -s"]
    # Jarvis 的大腦用自己的 CLAUDE_CONFIG_DIR；在本機操作主人的 Claude session 時要拿掉，才會看到主人的
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(script.encode()), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise SessionError(f"{host}：逾時（{timeout:.0f} 秒）") from None
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


# ---------- 讀取 ----------

_SNAPSHOT_SCRIPT = f"""
echo '##TMUX'
tmux ls -F '#{{session_name}}\t#{{session_created}}\t#{{session_attached}}' 2>/dev/null
echo '##AGENTS'
{CLAUDE} agents --json --all 2>/dev/null
for d in "$HOME"/.claude-acct/*/; do
  [ -d "$d" ] || continue
  echo "##AGENTS@$(basename "$d")"
  CLAUDE_CONFIG_DIR="${{d%/}}" {CLAUDE} agents --json --all 2>/dev/null
done
echo '##PROCS'
ps -u "$USER" -o pid=,etimes=,pcpu=,rss=,args= 2>/dev/null
"""


# 指令列含 pattern 但只是在看它的程式，不算 pipeline
_VIEWERS = {"tmux", "grep", "pgrep", "tail", "less", "more", "vim", "vi", "nano", "ps", "watch", "htop", "top", "ssh"}


def _sections(out: str) -> dict[str, str]:
    parts: dict[str, list[str]] = {}
    cur = None
    for line in out.splitlines():
        if line.startswith("##") and (line[2:] in {"TMUX", "AGENTS", "PROCS"} or line.startswith("##AGENTS@")):
            cur = line[2:]
            parts[cur] = []
        elif cur:
            parts[cur].append(line)
    return {k: "\n".join(v) for k, v in parts.items()}


async def snapshot(host: str) -> Snapshot:
    if host in settings.windows_hosts:
        from . import win_host

        try:
            return Snapshot(host, ok=True, agents=[a for a in await win_host.claude_sessions(host) if not is_courier(a)])
        except Exception as e:  # noqa: BLE001
            return Snapshot(host, ok=False, error=str(e)[:300])
    try:
        code, out, err = await run(host, _SNAPSHOT_SCRIPT)
    except SessionError as e:
        return Snapshot(host, ok=False, error=str(e))
    if "##TMUX" not in out:
        return Snapshot(host, ok=False, error=(err or f"exit {code}").strip()[:300])
    sec = _sections(out)
    snap = Snapshot(host, ok=True)

    for line in sec.get("TMUX", "").splitlines():
        name, created, attached = (line.split("\t") + ["", "", ""])[:3]
        if name:
            snap.tmux.append({"name": name, "created": int(created or 0), "attached": attached == "1"})

    procs = []
    for line in sec.get("PROCS", "").splitlines():
        f = line.split(None, 4)
        if len(f) == 5:
            procs.append(
                {"pid": int(f[0]), "elapsed_s": int(f[1]), "cpu_pct": float(f[2]), "rss_mb": int(f[3]) // 1024, "cmd": f[4]}
            )
    pids = {p["pid"]: p for p in procs}

    agents = []
    for k, v in sec.items():
        if k != "AGENTS" and not k.startswith("AGENTS@"):
            continue
        try:
            got = json.loads(v or "[]")
        except json.JSONDecodeError:
            got = []
        ac = k.partition("@")[2]
        for a in got if isinstance(got, list) else []:
            if ac and ACCT_RE.match(ac) and isinstance(a, dict):
                a["acct"] = ac
                if key := str(a.get("sessionId") or a.get("id") or ""):
                    ACCT[key] = ac
            agents.append(a)
    own = str(settings.data_dir)
    recent = (time.time() - 7 * 86400) * 1000
    for a in agents:
        # JARVIS 自己大腦的 Claude 程式（cwd = data 目錄）不算你的工作
        if str(a.get("cwd", "")).rstrip("/") == own.rstrip("/") or is_courier(a):
            continue
        # 家目錄是共用的 NFS，每台都看得到同一份清單；互動 session 以 pid 判斷在哪台
        if a.get("kind") == "interactive":
            p = pids.get(a.get("pid"))
            if not p or "claude" not in p["cmd"]:
                continue
        elif a.get("state") in FINISHED:
            if a["state"] == "done":
                snap.asleep.append(a)
            if (a.get("startedAt") or 0) >= recent:
                snap.finished.append(a)
            continue
        snap.agents.append(a)

    pats = settings.pipeline_patterns
    snap.procs = [
        p
        for p in procs
        if any(pat in p["cmd"] for pat in pats)
        and p["cmd"].split()[0].rsplit("/", 1)[-1] not in _VIEWERS
        and "shell-snapshots/" not in p["cmd"]  # Claude Code 自己的 Bash 工具
    ]
    return snap


async def snapshot_all() -> list[Snapshot]:
    snaps = await asyncio.gather(*(snapshot(h) for h in settings.session_hosts))
    # 家目錄共用 → 背景 session 的清單每台都一樣，看不出在哪台跑；只留第一份，標成 host 未知
    # （claude_logs / claude_stop 會逐台嘗試找到它）
    seen: set[str] = set()
    seen_done: set[str] = set()
    for s in snaps:
        s.finished = [a for a in s.finished if not ((k := a.get("sessionId") or a.get("id")) in seen_done or seen_done.add(k))]
        keep = []
        for a in s.agents:
            key = a.get("sessionId") or a.get("id")
            if a.get("kind") != "interactive":
                if key in seen:
                    continue
                seen.add(key)
                a = {**a, "host": "（自動尋找）"}
            keep.append(a)
        s.agents = keep
    # 面板用：所有背景 session（含失敗的）；同一個 session 有一份還活著，就不算失敗
    alive = [{**a, "host": s.host} for s in snaps for a in s.agents if a.get("kind") != "interactive"]
    ids = {a.get("sessionId") for s in snaps for a in s.agents}
    dead = {a.get("sessionId"): {**a, "host": s.host} for s in snaps for a in s.finished
            if a.get("state") in ("failed", "error") and a.get("sessionId") not in ids}
    global LATEST, BACKGROUND
    BACKGROUND = alive + list(dead.values()) + _asleep(snaps, ids)
    LATEST = [snapshot_to_dict(s) for s in snaps]
    from .events import bus

    bus.publish("work", hosts=LATEST)
    return list(snaps)


def _asleep(snaps: list[Snapshot], ids: set) -> list[dict]:
    """做完一輪、閒置太久被 Claude Code 收掉程式的背景 session（done）：送話給它就會接著做，不是關掉了。

    共用家目錄的那幾台看到的是同一份清單，要有紀錄知道它在哪一台跑的才算，免得在別台叫醒它。"""
    from . import projects

    was, out, week = projects.last_seen(), {}, (time.time() - 7 * 86400) * 1000
    for s in snaps:
        for a in s.asleep:
            sid = a.get("sessionId")
            r = was.get(sid) or {}
            host = r.get("host") or ("" if s.host in settings.shared_home_hosts else s.host)
            t = (r.get("t") or 0) * 1000 or a.get("startedAt") or 0
            if sid and host and sid not in ids and t >= week:
                out[sid] = {**a, "host": host, "since": t}
    return list(out.values())


# 最近一次掃描結果（給操作介面畫圖用）
LATEST: list[dict] = []
BACKGROUND: list[dict] = []


def snapshot_to_dict(s: Snapshot) -> dict:
    if not s.ok:
        return {"host": s.host, "error": s.error}
    return {
        "host": s.host,
        "tmux": s.tmux,
        "claude_sessions": [
            {k: a.get(k) for k in ("id", "kind", "name", "state", "status", "pid", "cwd", "host") if a.get(k) is not None}
            for a in s.agents
        ],
        "pipelines": s.procs,
    }


async def tmux_capture(host: str, name: str, lines: int = 60) -> str:
    _check_name(name)
    lines = max(10, min(int(lines), 300))
    code, out, err = await run(host, f"tmux capture-pane -p -J -t {shlex.quote(name)} -S -{lines}")
    if code:
        raise SessionError(err.strip() or f"tmux 讀取失敗（exit {code}）")
    return out.rstrip()[-6000:]


async def _on_owning_host(host: str, script: str) -> tuple[str, str]:
    """背景 session 只能在開它的那台操作：先試指定的主機，連不到 daemon 就換下一台。"""
    linux = [h for h in settings.session_hosts if h not in settings.windows_hosts]
    order = [host] + [h for h in linux if h != host] if host in linux else linux
    first = ""
    for h in order:
        try:
            code, out, err = await run(h, script)
        except SessionError as e:
            first = first or f"{h}：{e}"
            continue
        msg = (out + err).strip()
        # 失敗的樣子是一兩行短訊息；長的輸出就是 session 的畫面，裡面出現這些字不算失敗
        bad = len(msg) < 400 and any(x in msg for x in ("No session matching", "ENOENT", "Couldn't"))
        if code == 0 and not bad:
            return h, out
        first = first or f"{h}：{msg or f'exit {code}'}"
    raise SessionError(f"找不到這個背景 session（{'、'.join(order)} 都試過）。{first[:300]}")


_CSI = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\\\)|\x1b[()][A-Za-z0-9]|\x1b[=>78]")


def _plain(screen: str) -> str:
    """終端機畫面 → 純文字：游標往右跳當成空白、往下跳當成換行，其餘控制碼拿掉。"""
    def sub(m: re.Match) -> str:
        k = m.group(2)
        if k in ("G", "C"):
            return " "
        if k in ("B", "E", "H"):
            return "\n"
        return ""

    text = _CSI.sub(sub, screen).replace("\r", "")
    return re.sub(r"\n{3,}", "\n\n", "\n".join(line.rstrip() for line in text.split("\n")))


async def claude_logs(host: str, session_id: str) -> str:
    if host in settings.windows_hosts:  # Windows：直接讀那台的對話紀錄檔尾；target 可以是 id 或名稱
        from . import win_host

        try:
            return await win_host.session_output(_check_host(host), session_id)
        except win_host.WinError as e:
            raise SessionError(str(e)) from None
    _check_name(session_id)
    h, out = await _on_owning_host(host, acct_env(acct_of(session_id)) + f"{CLAUDE} logs {shlex.quote(session_id)} 2>&1")
    head = f"[在 {h}]"
    try:  # 它停在批准視窗時，把它在等什麼放在最前面
        from . import live

        w = await live.waiting_note(h, session_id)
        if w:
            head += f"\n⏸ {w}"
    except Exception:  # noqa: BLE001
        pass
    return head + "\n" + _plain(out).rstrip()[-6000:]


async def process_info(host: str, pid: int) -> str:
    code, out, _ = await run(host, f"ps -u \"$USER\" -o pid=,etimes=,pcpu=,rss=,args= -p {int(pid)}")
    if code or not out.strip():
        raise SessionError(f"{host} 上找不到你的 process {pid}（可能已結束）")
    return out.strip()


async def tail_file(host: str, path: str, lines: int = 80) -> str:
    if ".." in path.split("/") or not any(path.startswith(p) for p in settings.log_dirs):
        raise SessionError(f"只能讀 LOG_DIRS 底下的檔案：{', '.join(settings.log_dirs)}")
    from .files import _SENSITIVE  # 這裡才 import：files 會 import sessions

    if _SENSITIVE.search(path):
        raise SessionError(f"{path} 看起來是金鑰、密碼或設定檔，不能讀")
    lines = max(10, min(int(lines), 400))
    code, out, err = await run(host, f"tail -n {lines} -- {shlex.quote(path)}")
    if code:
        raise SessionError(err.strip() or f"讀取失敗（exit {code}）")
    return out.rstrip()[-8000:]


# ---------- 會改變狀態的操作（tools.py 先取得核准） ----------


WORK = "jarvis-work"  # 沒有現成專案資料夾的新任務放 ~/jarvis-work/名稱。主人在那台信任 ~/jarvis-work 一次，底下的都算信任過
_WORK_DIR = re.compile(rf"(?:~|/home/[\w.-]+)/{WORK}/\w[\w.-]{{0,59}}")


def _cd(cwd: str) -> str:
    if _WORK_DIR.fullmatch(cwd) and ".." not in cwd:  # 工作區：沒有就建
        d = '"$HOME"' + cwd[1:] if cwd.startswith("~") else shlex.quote(cwd)
        return f"mkdir -p {d} && cd {d} || exit 3"
    if not cwd.startswith("/") or ".." in cwd.split("/"):
        raise SessionError("cwd 必須是絕對路徑")
    return f"cd {shlex.quote(cwd)} || exit 3"


QWEN_FILE = '"$HOME/.config/jarvis/qwen.json"'  # 主人用 scripts/lab_key.py 放的；金鑰只在這個檔裡，不會出現在指令列


def session_models() -> dict[str, str]:
    """開 session 時可以選的閘道模型：{選單名稱: 模型名稱}。"""
    return {"qwen": settings.litellm_model, **settings.litellm_chat_models} if settings.litellm_url else {}


CLAUDE_MODELS = {"opus": "Opus", "sonnet": "Sonnet", "haiku": "Haiku", "fable": "Fable"}
_latest = {"opus": (5, 6), "sonnet": (5, 6), "haiku": (5, 5), "fable": (5, 2)}  # 每一家現在最新的版本；看到更新的會自己往上調（note_model）
_VER_RE = re.compile(r"(opus|sonnet|haiku|fable)[\s-]*(\d+)(?:[.\s-](\d{1,2})(?!\d))?", re.I)


def note_model(text: str) -> None:
    """看到一個模型名稱（claude-sonnet-5-6、Sonnet 5.6…）：版本比記得的新就記下來。"""
    m = _VER_RE.search(str(text or ""))
    if m:
        v = (int(m[2]), int(m[3] or 0))
        if v[0] < 50 and v > _latest[m[1].lower()]:  # 舊式名稱後面接的是日期，不是版本
            _latest[m[1].lower()] = v


def claude_versions() -> dict[str, str]:
    """介面上顯示模型要帶版本（主人 2026-12-26：「Sonnet 5.6」不是「Sonnet」）：{"sonnet": "5.6", …}。"""
    return {k: f"{a}.{b}" if b else str(a) for k, (a, b) in _latest.items()}


for _m in (settings.claude_model, settings.speech_model):
    note_model(_m)
_lab: dict[str, tuple[float, bool]] = {}  # 主機 → (查的時間, 能不能用閘道的模型)


async def model_choices(host: str) -> dict[str, str]:
    """這台開 session 可以選哪些模型：{按鈕文字: 模型}。閘道的要那台裝過金鑰才列。"""
    out = {CLAUDE_MODELS[k]: k for k in ("opus", "sonnet", "haiku")}
    lab = session_models()
    if not lab or host in settings.windows_hosts:
        return out
    t, ok = _lab.get(host, (0.0, False))
    if time.time() - t > (600 if ok else 30):
        try:
            ok = (await run(host, f"[ -r {QWEN_FILE} ] && echo yes", timeout=8))[1].strip() == "yes"
        except SessionError:
            ok = False
        _lab[host] = (time.time(), ok)
    return {**out, **({k.capitalize(): k for k in lab} if ok else {})}


def _put_gw() -> str:
    """閘道不支援 Claude 格式的模型：把轉換程式放到那台（內容有變才寫），再產生它的設定檔。裡面沒有金鑰。"""
    here, out = Path(__file__).parent, 'd="$HOME/.config/jarvis"; umask 077\n'
    for f in ("gwconv.py", "host_gw.py"):
        b = base64.b64encode((here / f).read_bytes()).decode()
        out += f't="$d/.{f}.$$"; base64 -d <<< {b} > "$t" && {{ if cmp -s "$t" "$d/{f}"; then rm -f "$t"; else mv -f "$t" "$d/{f}"; fi; }} || exit 8\n'
    return out


def _effort(effort: str) -> str:
    return f"--effort {shlex.quote(effort)} " if effort else ""


def _model(host: str, model: str) -> tuple[str, str]:
    """(先檢查的腳本, claude 的參數)。qwen、mistral：用 LiteLLM 閘道的模型跑，不吃 Claude 額度。"""
    if model in ("", "claude"):
        return "", ""
    if model in CLAUDE_MODELS:
        return "", f"--model {model} "
    have = session_models()
    if model not in have:
        raise SessionError(f"不能用 {model} 開 session，只有 {'、'.join([*CLAUDE_MODELS, *have])}")
    if host in settings.windows_hosts:
        raise SessionError(f"{host} 是 Windows，只能用 Claude 開 session")
    pre, name = f"[ -r {QWEN_FILE} ] || exit 9\n", shlex.quote(have[model])
    if model == "qwen":
        return pre, f"--settings {QWEN_FILE} --model {name} "
    return (pre + _put_gw() + f'python3 "$d/host_gw.py" setup {name} && python3 "$d/host_gw.py" key >/dev/null || exit 8\n',
            f'--settings "$HOME/.config/jarvis/mistral.json" --model {name} ')


def _no_key(host: str) -> SessionError:
    return SessionError(f"{host} 還沒有 LiteLLM 閘道的設定。要主人自己在 JARVIS 這台執行一次：{sys.executable} "
                        f"{settings.data_dir.parent}/scripts/lab_key.py {settings.shared_home_hosts[0] if host in settings.shared_home_hosts else host}")


async def start_claude_bg(host: str, cwd: str, prompt: str, name: str, worktree: bool = False, model: str = "", effort: str = "", acct: str = "") -> str:
    """在主機上開一個背景 Claude Code session（claude --bg）。prompt 空的＝先開著待命。worktree：一開始就在 .claude/worktrees/<name> 裡工作。

    acct：用哪個帳號資料夾（空的＝預設）。開了之後它就一直用那個帳號。
    """
    _check_name(name)
    pre, flags = _model(host, model)
    if acct and host in settings.windows_hosts:
        raise SessionError(f"{host} 是 Windows 主機，還不能選帳號：只能用那台預設登入的帳號")
    if host in settings.windows_hosts:
        from . import win_host

        try:
            out = await win_host.start_bg(_check_host(host), cwd, prompt + (f"\n\n{ponytail.rules()}" if prompt and ponytail.rules() else ""), name, model if model in CLAUDE_MODELS else "", effort)
        except win_host.WinError as e:
            raise SessionError(str(e)) from None
        mark_delegated(host, name)
        return out
    script = f"{acct_env(acct)}{pre}{_cd(cwd)}\n{CLAUDE} --bg {flags}{_effort(effort)}{ponytail.flags()}{f'--worktree {shlex.quote(name)} ' if worktree else ''}-n {shlex.quote(name)}" + (f" {shlex.quote(prompt)}" if prompt else "")
    code, out, err = await run(host, script, timeout=60)
    if pre and code == 9:
        raise _no_key(host)
    if pre and code == 8:
        raise SessionError(f"{host} 上的格式轉換程式沒有開起來：{err.strip()[-300:]}")
    if code:
        raise SessionError(err.strip() or out.strip() or f"exit {code}")
    mark_delegated(host, name)
    return out.strip()


# 打字前先看畫面（$1 = tmux 目標）。信任畫面預設選「No, exit」：送文字加 Enter 等於把它關掉；清單畫面會變成另開一個新 session
SCREEN_SH = r"""
jv_screen() {
  s=$(tmux capture-pane -p -t "$1" 2>/dev/null) || { echo '##NOPANE'; return; }
  if grep -qiE 'Trust this folder|Do you trust the files' <<<"$s"; then echo '##TRUST'
  elif grep -qi 'describe a task for a new session' <<<"$s"; then echo '##LIST'
  elif grep -v '^[[:space:]]*$' <<<"$s" | tail -4 | grep -qi 'enter to confirm'; then echo '##MENU'
  elif [ -n "$(tr -d '[:space:]' <<<"$s")" ]; then echo '##OK'
  else echo '##BLANK'; fi
}
"""
TRUST_NOTE = ("Claude 停在「要不要信任這個資料夾」的畫面，要主人自己決定：呼叫 answer_session_prompt（host={host}、session={name}）跳卡片問他，"
              "他同意才會按；或他自己在 {host} 執行 tmux attach -t {name}，選 Yes")


async def start_claude_tmux(host: str, cwd: str, name: str, prompt: str = "", cloud: bool = False, model: str = "", acct: str = "") -> str:
    """在 tmux 裡開互動式 Claude Code；cloud=True 時改成開一個雲端 session 並接上。"""
    _check_name(name)
    if host in settings.windows_hosts:
        raise SessionError(f"{host} 是 Windows 主機，沒有 tmux：開 session 只能用 mode=background")
    pre, flags = _model(host, model)
    if cloud and flags:
        raise SessionError("雲端 session 跑在 Anthropic 那邊，只能用 Claude")
    if cloud:
        inner = f"{CLAUDE} --cloud {shlex.quote(prompt or name)} -n {shlex.quote(name)}"
    else:
        inner = f"{CLAUDE} {flags}{ponytail.flags()}-n {shlex.quote(name)}" + (f" {shlex.quote(prompt)}" if prompt else "")
    if acct:  # tmux 的環境是 tmux 伺服器的，不是這段腳本的：帳號要寫在它跑的那一串指令裡
        inner = f"CLAUDE_CONFIG_DIR={acct_dir(acct)} {inner}"
    script = (
        f"{pre}{_cd(cwd)}\n"
        f"tmux has-session -t {shlex.quote('=' + name)} 2>/dev/null && {{ echo 'tmux session 已存在' >&2; exit 4; }}\n"
        f"tmux new-session -d -s {shlex.quote(name)} -x 160 -y 45 -c \"$PWD\" {shlex.quote(inner)} \\; set-option remain-on-exit on || exit 5\n"
        # tmux 說開好了不代表 Claude 有起來：看到畫面、而且撐過 3 秒才算
        + SCREEN_SH + f"t={shlex.quote('=' + name + ':')}\n" + r"""
ok=0; m=0
for i in $(seq 30); do
  sleep 0.5
  if [ "$(tmux display-message -p -t "$t" '#{pane_dead}' 2>/dev/null)" != 0 ]; then
    tmux capture-pane -p -S - -t "$t" 2>/dev/null | grep -av '^[[:space:]]*$' | head -12 >&2; tmux kill-session -t "$t" 2>/dev/null; exit 6
  fi
  st=$(jv_screen "$t")
  [ "$st" = '##TRUST' ] && break
  [ "$st" = '##MENU' ] && m=$((m+1)) || m=0
  [ $m -ge 4 ] && break
  [ "$st" = '##OK' ] && ok=$((ok+1)) || ok=0
  [ $ok -ge 6 ] && break
done
tmux set-option -t "$t" remain-on-exit off 2>/dev/null
echo "$st"
"""
    )
    code, out, err = await run(host, script, timeout=45)
    if pre and code == 9:
        raise _no_key(host)
    if pre and code == 8:
        raise SessionError(f"{host} 上的格式轉換程式沒有開起來：{err.strip()[-300:]}")
    if code == 6:
        raise SessionError(f"Claude 一開就結束了，session 沒有留下來。它最後的畫面：{err.strip()[:600] or '（空白）'}")
    if code:
        raise SessionError(err.strip() or f"exit {code}")
    if "##TRUST" in out:
        raise NotStarted(f"視窗開了，但任務還沒開始：{TRUST_NOTE.format(host=host, name=name)}，任務就會自己開始。在那之前不要對它打字，也不要再開一個。")
    if "##MENU" in out:
        raise NotStarted(f"視窗開了，但 Claude 停在一個要選的畫面，任務可能還沒開始：請主人在 {host} 執行 tmux attach -t {name} 選一下。在那之前不要對它打字，也不要再開一個。")
    mark_delegated(host, name)
    if "##OK" not in out:
        return f"{host} 的 tmux session {name} 開著，但 15 秒內還沒看到 Claude 的畫面，先用 get_work_output 確認再說成功"
    return f"已在 {host} 的 tmux session {name} 啟動（確認過 Claude 有在跑）"


async def tmux_send(host: str, name: str, text: str, enter: bool = True) -> None:
    _check_name(name)
    script = SCREEN_SH + f"t={shlex.quote('=' + name + ':')}\n" + r"""
st=$(jv_screen "$t")
case "$st" in '##NOPANE'|'##TRUST'|'##LIST') echo "$st"; exit 0;; esac
""" + ("[ \"$st\" = '##MENU' ] && { echo \"$st\"; exit 0; }\n" if len(text.strip()) > 2 else "") + f'tmux send-keys -t "$t" -l -- {shlex.quote(text)} || exit 5\n'
    if enter:
        script += 'sleep 0.3\ntmux send-keys -t "$t" Enter || exit 5\n'
    script += 'sleep 1\ntmux has-session -t "$t" 2>/dev/null && echo "##SENT" || echo "##GONE"\n'
    code, out, err = await run(host, script)
    if code:
        raise SessionError(err.strip() or f"exit {code}")
    if "##SENT" in out:
        return
    raise SessionError(
        f"{host} 上沒有叫「{name}」的 tmux session，什麼都沒送" if "##NOPANE" in out else
        f"還沒送：{TRUST_NOTE.format(host=host, name=name)}" if "##TRUST" in out else
        "還沒送：那個視窗停在 Claude 的 session 清單，打字會變成另開一個新 session。改用 send_to_claude_session 指定要找的 session" if "##LIST" in out else
        "還沒送：它停在一個要選的畫面，打字會誤按預設選項。先用 get_work_output 看選項問主人" if "##MENU" in out else
        f"字打進去了，但「{name}」跟著就結束了，當作沒送到")


async def claude_send(host: str, target: str, text: str) -> str:
    """對 Windows 主機上的 Claude session 接著下指令。"""
    if host not in settings.windows_hosts:
        raise SessionError(f"{host} 不是 Windows 主機：那台的 session 在 tmux 裡，用 send_to_tmux")
    from . import win_host

    try:
        return await win_host.send_to_session(_check_host(host), target, text)
    except win_host.WinError as e:
        raise SessionError(str(e)) from None


async def claude_stop(host: str, session_id: str) -> str:
    if host in settings.windows_hosts:
        from . import win_host

        try:
            return f"{host}：{await win_host.stop_bg(_check_host(host), session_id)}"
        except win_host.WinError as e:
            raise SessionError(str(e)) from None
    _check_name(session_id)
    h, out = await _on_owning_host(host, acct_env(acct_of(session_id)) + f"{CLAUDE} stop {shlex.quote(session_id)} 2>&1")
    return f"{h}：{out.strip() or '已停止'}"


REMOVED: dict[str, float] = {}  # 主人剛刪掉的 session id → 時間：不要再通知「不見了／結束了」


def removed(sid: str, within: float = 900) -> bool:
    return bool(sid) and time.time() - REMOVED.get(sid, 0) < within


async def remove_session(host: str, sid: str, background: bool) -> str:
    """主人在面板上按刪除。對話紀錄一律保留。

    背景：claude rm（停止並移出清單；工作區有沒推送的東西時它會拒絕，這裡不強制）。互動：關掉那個 Claude 程式。
    """
    from . import live, win_host

    _check_host(host)
    if not win_host.UUID_RE.match(sid):
        raise SessionError("session id 格式不對")
    win = host in settings.windows_hosts
    REMOVED[sid] = time.time()  # 先記：停止的瞬間監看可能剛好掃到
    try:
        if not background:
            a = next((x for x in await live.list_sessions(host) if x["id"] == sid), None)  # 重新對一次 pid
            if not a or not a.get("pid"):
                raise SessionError("這個 session 已經不在了")
            if not win:
                return await kill_pid(host, a["pid"])
            code, _, err = await win_host.ps(host, f"Stop-Process -Id {int(a['pid'])} -ErrorAction Stop", timeout=30)
            if code:
                raise SessionError(err.strip()[:300] or f"exit {code}")
            return "已關閉"
        short = sid[:8]
        if win:
            code, out, err = await win_host.ps(
                host, f"$o = (& claude rm {short} 2>&1 | ForEach-Object {{ \"$_\" }} | Out-String); $c = $LASTEXITCODE; $o; exit $c", timeout=60)
            msg = (out.decode(errors="replace").strip() or err.strip())[:400]
            if code:
                raise SessionError(msg or f"exit {code}")
            return msg
        linux = [h for h in settings.session_hosts if h not in settings.windows_hosts]
        first = ""
        for h in [host] + [x for x in linux if x != host]:  # 家目錄共用：不一定是在顯示的那台開的
            try:
                code, out, err = await run(h, acct_env(acct_of(sid)) + f"{CLAUDE} rm {short} 2>&1", timeout=60)
            except SessionError as e:
                first = first or f"{h}：{e}"
                continue
            msg = (out + err).strip()[:400]
            if code == 0:
                return msg
            first = first or f"{h}：{msg or f'exit {code}'}"
            if "No session matching" not in msg and "ENOENT" not in msg:
                raise SessionError(f"{h}：{msg}")  # 找到了但它拒絕（例如有沒推送的 commit）
        raise SessionError(first)
    except win_host.WinError as e:
        REMOVED.pop(sid, None)
        raise SessionError(str(e)) from None
    except Exception:
        REMOVED.pop(sid, None)
        raise


async def kill_pid(host: str, pid: int, force: bool = False) -> str:
    """用 PID 停掉自己的 process（先確認 process 屬於你）。"""
    pid = int(pid)
    sig = "KILL" if force else "TERM"
    script = (
        f"ps -u \"$USER\" -o pid= -p {pid} >/dev/null || {{ echo '找不到你的 process {pid}' >&2; exit 2; }}\n"
        f"kill -{sig} {pid}"
    )
    code, _, err = await run(host, script)
    if code:
        raise SessionError(err.strip() or f"exit {code}")
    return f"已送 SIG{sig} 給 {host}:{pid}"


# ---------- 背景監看：狀態有變就通知 ----------


FINISHED = {"done", "completed", "stopped", "failed", "error"}
# 這些狀態要附上 session 最後講的話一起回報
REPORT_STATES = FINISHED | {"blocked"}
_INFO: dict[str, dict] = {}  # state key → claude agents 的原始資料（找對話紀錄用）
DELEGATED_FILE = settings.data_dir / "delegated.json"


def mark_delegated(host: str, name: str) -> None:
    """記下 Jarvis 幫主人開的 session：互動式的也會在每回合做完時回報。"""
    from .storage import read_json, write_json

    d = read_json(DELEGATED_FILE, {}) or {}
    d[name] = {"host": host, "t": int(time.time())}
    cutoff = time.time() - 14 * 86400
    write_json(DELEGATED_FILE, {k: v for k, v in d.items() if v.get("t", 0) >= cutoff})


def _delegated() -> set[str]:
    from .storage import read_json

    return set((read_json(DELEGATED_FILE, {}) or {}).keys())


def _state_map(snaps: list[Snapshot]) -> dict[str, str]:
    m: dict[str, str] = {}
    mine = _delegated()
    for s in snaps:
        if not s.ok:
            m[f"host:{s.host}"] = "unreachable"
            continue
        for t in s.tmux:
            m[f"tmux:{s.host}:{t['name']}"] = "running"
        for a in [*s.agents, *s.finished]:
            label = a.get("name") or a.get("id")
            # 互動 session 的 busy/idle 一直在切換，只看出現／消失；背景 session 看 state
            state = "running" if a.get("kind") == "interactive" else (a.get("state") or "?")
            key = f"claude:{s.host}:{a.get('id') or a.get('pid')}:{label}"
            m[key] = state
            _INFO[key] = a
            # Jarvis 幫你開的互動 session：另外追 busy/idle，做完一回合就回報
            if a.get("kind") == "interactive" and a.get("name") in mine and a.get("status") in ("busy", "idle"):
                tkey = f"turn:{s.host}:{a.get('pid')}:{label}"
                m[tkey] = a["status"]
                _INFO[tkey] = a
        for p in s.procs:
            m[f"proc:{s.host}:{p['pid']}:{p['cmd'][:60]}"] = "running"
    return m


def completion_events(old: dict[str, str], new: dict[str, str], since_ms: float) -> list[tuple[str, str]]:
    """要附上結果回報的轉移：背景 session 完成／失敗／停止／等你回覆，Jarvis 開的互動 session 做完一回合。"""
    ev = []
    for k, v in new.items():
        kind = k.split(":", 1)[0]
        if kind == "turn":
            if old.get(k) == "busy" and v == "idle":
                ev.append((k, "turn_done"))
        elif kind == "claude" and v in REPORT_STATES and old.get(k) != v:
            if k in old or (v in FINISHED and (_INFO.get(k, {}).get("startedAt") or 0) >= since_ms):
                ev.append((k, v))  # 新出現就已經結束的：只算上次掃描之後才開的
    return ev


def diff_states(old: dict[str, str], new: dict[str, str]) -> list[str]:
    msgs = []
    for k, v in new.items():
        kind, host, *rest = k.split(":", 3)
        what = rest[-1] if rest else host
        if kind == "turn":
            continue
        if k not in old:
            if kind == "claude" and v not in FINISHED and v != "blocked":
                msgs.append(f"🆕 {host} 新的 Claude session「{what}」（{v}）")
        elif old[k] != v:
            if kind == "host" or (kind == "claude" and v in REPORT_STATES):
                continue
            icon = {"blocked": "⏸️", "failed": "❌", "done": "✅", "completed": "✅"}.get(v, "🔄")
            msgs.append(f"{icon} {host}「{what}」：{old[k]} → {v}")
    for k, v in old.items():
        if k in new:
            continue
        kind, host, *rest = k.split(":", 3)
        what = rest[-1] if rest else host
        if removed(_INFO.get(k, {}).get("sessionId", "")):  # 主人自己刪的
            continue
        if kind in ("host", "turn") or v in FINISHED:  # 已經回報過結束的，從清單消失不用再講
            continue
        if f"host:{host}" in new:  # 那台連不上，不代表東西停了
            continue
        label = {"tmux": "tmux session", "claude": "Claude session", "proc": "程式"}[kind]
        msgs.append(f"⏹️ {host} 的{label}「{what}」結束了")
    for k, v in new.items():
        if k.startswith("host:") and k not in old:
            msgs.append(f"⚠️ 連不上 {k[5:]}")
    return msgs


def _session_mtime(session_id: str) -> float:
    """session 對話紀錄最後修改時間（找不到 = 0）。"""
    if not session_id or not NAME_RE.match(session_id):
        return 0.0
    files = list((Path.home() / ".claude" / "projects").glob(f"*/{session_id}.jsonl"))
    return max((f.stat().st_mtime for f in files), default=0.0)


def last_reply(session_id: str, max_chars: int = 6000) -> str:
    """從本機家目錄的對話紀錄讀出 session 最後一段回覆（JARVIS 這台看不到 server 的 ~/.claude 時回傳空字串）。"""
    if not session_id or not NAME_RE.match(session_id):
        return ""
    files = sorted((Path.home() / ".claude" / "projects").glob(f"*/{session_id}.jsonl"), key=lambda f: f.stat().st_mtime)
    if not files:
        return ""
    with open(files[-1], encoding="utf-8", errors="replace") as fh:
        return _last_text(fh, max_chars)


async def remote_last_reply(host: str, session_id: str, max_chars: int = 6000) -> str:
    """本機讀不到就到那台 server 讀對話紀錄的最後一段（最多 2 MB）。"""
    reply = await asyncio.to_thread(last_reply, session_id, max_chars)
    if reply or not host:
        return reply
    from . import live

    try:
        size, _ = await live._read(host, session_id, -1)
        _, data = await live._read(host, session_id, max(0, size - 2_000_000))
    except Exception:  # noqa: BLE001
        return ""
    return _last_text(data.decode("utf-8", "replace").splitlines(), max_chars)


def _last_text(lines, max_chars: int) -> str:
    last = ""
    if True:
        for line in lines:
            if '"assistant"' not in line:
                continue
            try:
                m = json.loads(line)
            except json.JSONDecodeError:
                continue
            if m.get("type") != "assistant":
                continue
            c = (m.get("message") or {}).get("content")
            if isinstance(c, list):
                t = "".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text").strip()
                if t:
                    last = t
    return last[-max_chars:]


SUMMARY_PROMPT = (
    "你在幫 JARVIS（個人助理）回報一個交辦工作的結果給主人。下面是那個 Claude Code session 最後的回覆。"
    "用繁體中文寫 2 到 5 行重點：做完了什麼、結果或數字、還需要主人做什麼。不要用 markdown 標題，不要寒暄。"
)


async def _summarize(text: str) -> str:
    if len(text) <= 700:
        return text
    try:
        from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query

        opts = ClaudeAgentOptions(
            model=settings.speech_model, system_prompt=SUMMARY_PROMPT, tools=[], allowed_tools=[],
            setting_sources=[], max_turns=1, cwd=str(settings.data_dir),
        )
        out, texts = "", []
        async for msg in query(prompt=text, options=opts):
            if isinstance(msg, AssistantMessage):
                texts += [b.text for b in msg.content if isinstance(b, TextBlock)]
            elif isinstance(msg, ResultMessage):
                out = msg.result or ""
        out = (out or "".join(texts)).strip()
        if out:
            return out
    except Exception:  # noqa: BLE001
        import logging

        logging.getLogger(__name__).exception("回報摘要失敗，改用截斷")
    return text[:700].rstrip() + "…"


_HEAD = {
    "done": "✅ 完成", "completed": "✅ 完成", "failed": "❌ 失敗", "error": "❌ 出錯",
    "stopped": "⏹️ 已停止", "blocked": "⏸️ 在等你回覆", "turn_done": "✅ 這一輪做完了",
}


async def build_report(key: str, event: str) -> str:
    kind, host, _id, label = (key.split(":", 3) + ["", "", "", ""])[:4]
    a = _INFO.get(key, {})
    where = "" if a.get("kind") == "background" else f"（{host}）"
    head = f"{_HEAD.get(event, event)}：「{label}」{where}"
    reply = await remote_last_reply(host, a.get("sessionId", ""))
    if not reply:
        return head
    _REPORT_FILES[key] = [] if event in ("failed", "error") else _files_in(reply)
    short = await _summarize(reply)
    _REPORT_FULL[key] = reply if short != reply else ""
    return head + "\n" + short


_REPORT_FULL: dict[str, str] = {}  # 摘要過的：原文給介面展開看
_REPORT_FILES: dict[str, list[str]] = {}  # build_report 找到的「FILE: 路徑」，watch 送完報告後傳檔


def _files_in(reply: str) -> list[str]:
    from . import live

    return live.paths_in_reply(reply)


async def watch(notify, interval: int) -> None:
    """每 interval 秒掃一次所有主機，有變化就呼叫 notify(text)。

    上一次的狀態存在 data/watch_state.json：JARVIS 重開後第一次掃描，就會回報關機期間的變化。
    """
    from .storage import read_json, write_json

    state_file = settings.data_dir / "watch_state.json"
    saved = read_json(state_file, None)
    old: dict[str, str] | None = saved.get("states") if saved else None
    # 上次掃描的時間；舊版狀態檔沒有 → 用現在，避免把以前結束的 session 全部回報一次
    since_ms = (saved or {}).get("t_ms") or time.time() * 1000
    first = True
    pending_fail: dict[str, float] = {}  # key → 第一次看到失敗的時間
    while True:
        try:
            scan_ms = time.time() * 1000
            new = _state_map(await snapshot_all())
            if old is not None:
                msgs = diff_states(old, new)
                if msgs:
                    title = "🛰️ JARVIS 沒在跑的期間，工作狀態有變化" if first else "🛰️ 工作狀態更新"
                    await notify(title + "\n" + "\n".join(msgs))
                from . import session_alerts

                # 「失敗」先不報：Claude 背景 session 開頭 worktree 出錯會先標 failed，之後照樣把事情做完。
                # 等狀態穩定（2 分鐘後還是失敗、對話紀錄也 2 分鐘沒動）才報；變回工作中就當沒事。
                now = time.time()
                ready = []
                for key, t0 in list(pending_fail.items()):
                    if new.get(key) not in ("failed", "error"):
                        pending_fail.pop(key)
                        continue
                    if now - t0 >= 120 and now - _session_mtime(_INFO.get(key, {}).get("sessionId", "")) >= 120:
                        pending_fail.pop(key)
                        ready.append((key, new[key]))
                    elif now - t0 > 1800:  # 半小時都還在動：不管了，照實報
                        pending_fail.pop(key)
                        ready.append((key, new[key]))
                events = []
                for key, event in completion_events(old, new, since_ms):
                    if event in ("failed", "error"):
                        pending_fail.setdefault(key, now)
                    else:
                        events.append((key, event))
                for key, event in events + ready:
                    sid = _INFO.get(key, {}).get("sessionId", "")
                    if session_alerts.recent(sid):  # 剛剛 session_alerts 已經回報過同一個 session
                        continue
                    session_alerts.mark(sid)
                    try:
                        report = await build_report(key, event)
                        await notify(report, full=_REPORT_FULL.pop(key, ""))
                        if key.startswith("claude:") or sid:
                            from . import callrules

                            callrules.on_session(key.split(":", 3)[1], _INFO.get(key, {}).get("name") or key.split(":", 3)[-1], sid,
                                                 "failed" if event in ("failed", "error") else "asks" if event == "blocked" else "done", 1e9, bool(_REPORT_FILES.get(key)))
                        from . import live

                        if event == "blocked" and live.on_ask:  # 背景 session 在等主人回答：交給 Jarvis 跳卡片
                            await live.on_ask(key.split(":", 3)[1], _INFO.get(key, {}).get("name") or key.split(":", 3)[-1],
                                              "\n".join(report.splitlines()[1:]) or report)
                        paths = _REPORT_FILES.pop(key, [])
                        if paths:  # session 在回覆最後寫了 FILE: 路徑 → 直接傳給主人（介面預覽框、Telegram）
                            from . import live

                            host = key.split(":", 3)[1]
                            name = _INFO.get(key, {}).get("name") or key.split(":", 3)[-1]
                            sent, probs = await live.send_files(host, name, paths)
                            if probs:
                                await notify(f"📎 「{name}」的檔案有些拿不到：" + "；".join(probs)[:400])
                    except Exception:  # noqa: BLE001
                        import logging

                        logging.getLogger(__name__).exception("完成回報失敗：%s", key)
            old = new
            first = False
            since_ms = scan_ms
            write_json(state_file, {"states": new, "t_ms": scan_ms})
        except Exception:  # noqa: BLE001
            import logging

            logging.getLogger(__name__).exception("session watch failed")
        await asyncio.sleep(interval)
