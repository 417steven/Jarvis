"""在主機上跑「唯讀查詢」指令（run_command 工具的後端）。

安全設計：
- 主機只能是 SESSION_HOSTS 裡的（local / server3 / server5 / server7 / cock）。
- 只收白名單裡的程式（ip、ping、df、ss…），而且不經過 shell：指令先用 shlex 拆成參數，
  本機直接 exec；遠端用 ssh 送出「每個參數都加好引號」的字串。所以 ; | && > $( ) ` 這些都不會被執行。
- 會改東西的參數（ip … add/del/set、ss -K、hostname <新名字>…）一律拒絕。
- 有逾時（預設 20 秒、最多 60 秒）和輸出長度上限。
- 要不要執行由 tools.run_command 先跳確認卡片問主人；這裡只負責檢查和執行。
"""
from __future__ import annotations

import asyncio
import os
import re
import shlex

from .config import settings
from .sessions import ssh_opts

MAX_OUTPUT = 6000  # 回給大腦的字數上限（stdout＋stderr）
MAX_BYTES = 200_000  # 最多讀這麼多位元組，超過就砍掉程式
DEFAULT_TIMEOUT, MAX_TIMEOUT = 20, 60
MAX_COMMAND_LEN = 400

# 沒有額外限制的唯讀程式
_PLAIN = {
    "df", "free", "uptime", "uname", "whoami", "id", "nproc", "lscpu", "lsblk", "findmnt", "ps", "ls", "du",
    "getent", "nslookup", "dig", "host", "netstat", "traceroute", "tracepath", "showmount",
}
# 有參數限制的程式
_RESTRICTED = {"ip", "ss", "ping", "hostname", "date", "route", "arp", "nvidia-smi"}
ALLOWED = sorted(_PLAIN | _RESTRICTED)

_IP_WRITE = {"add", "a", "del", "delete", "d", "set", "s", "flush", "f", "change", "chg", "replace", "append", "prepend",
             "exec", "e", "save", "restore", "up", "down", "attach", "detach", "identify", "pids", "monitor", "mon"}
_IP_BAD_OPT = {"-b", "-batch", "-force", "-n", "-netns", "-a", "-all"}


class CommandError(ValueError):
    pass


def _check_ip(args: list[str]) -> None:
    for a in args:
        low = a.lower()
        if low in _IP_BAD_OPT or low.startswith(("-ba", "-fo", "-net")):  # -batch、-force、-netns 的縮寫
            raise CommandError(f"ip 不能用選項 {a}")
        if low in _IP_WRITE:
            raise CommandError(f"ip 只能查詢（show／list／get），不能用 {a}")
    words = [a.lower() for a in args if not a.startswith("-")]
    if words and words[0] in ("netns", "tuntap", "xfrm", "tcp_metrics", "l2tp", "macsec", "vrf", "fou", "ila", "sr"):
        raise CommandError(f"ip {words[0]} 不在允許範圍")


def _check_ss(args: list[str]) -> None:
    for a in args:
        if a in ("--kill", "-D", "--diag", "-F", "--filter") or a.startswith(("--kill", "--diag=", "--filter=")):
            raise CommandError(f"ss 不能用 {a}")
        if re.fullmatch(r"-[A-Za-z]+", a) and any(c in a for c in "KDF"):
            raise CommandError(f"ss 不能用 {a}")


def _check_ping(args: list[str]) -> list[str]:
    """只收 -c N（最多 10）、-W 秒、-4／-6 和一個目標；一律補上 -c 和 -W，避免跑不停。"""
    count, wait, fam, target = 4, 2, [], None
    it = iter(args)
    for a in it:
        if a in ("-4", "-6"):
            fam = [a]
        elif a in ("-c", "-W"):
            v = next(it, "")
            if not v.isdigit():
                raise CommandError(f"ping {a} 後面要接數字")
            if a == "-c":
                count = max(1, min(int(v), 10))
            else:
                wait = max(1, min(int(v), 5))
        elif re.fullmatch(r"-c\d+", a):
            count = max(1, min(int(a[2:]), 10))
        elif a.startswith("-"):
            raise CommandError(f"ping 只能用 -c、-W、-4、-6（不能用 {a}）")
        elif target is None:
            target = a
        else:
            raise CommandError("ping 一次只能給一個目標")
    if not target:
        raise CommandError("ping 要給目標")
    return [*fam, "-c", str(count), "-W", str(wait), target]


def _check_flags_only(name: str, args: list[str], allowed: set[str]) -> None:
    for a in args:
        if a not in allowed:
            raise CommandError(f"{name} 只能用這些參數：{' '.join(sorted(allowed)) or '（不帶參數）'}")


def _check_nvidia(args: list[str]) -> None:
    for a in args:
        if not (a in ("-L", "--list-gpus", "-q", "--query") or a.startswith(("--query-gpu=", "--query-compute-apps=", "--format="))):
            raise CommandError("nvidia-smi 只能不帶參數，或用 -L、-q、--query-gpu=、--query-compute-apps=、--format=")


def parse(command: str, host: str = "") -> list[str]:
    """檢查指令，回傳要執行的參數列；不合規就丟 CommandError（訊息會回給大腦）。host 是 Windows 主機時用 Windows 版的白名單。"""
    command = command.strip()
    if not command:
        raise CommandError("指令是空的")
    if len(command) > MAX_COMMAND_LEN:
        raise CommandError(f"指令太長（上限 {MAX_COMMAND_LEN} 字）")
    if re.search(r"[\x00-\x1f\x7f]", command):
        raise CommandError("指令裡不能有換行或控制字元")
    try:
        argv = shlex.split(command)
    except ValueError as e:
        raise CommandError(f"指令的引號沒有成對（{e}）") from None
    if host in settings.windows_hosts:
        from . import win_host

        try:
            return win_host.parse_command(argv)
        except ValueError as e:
            raise CommandError(str(e)) from None
    prog, args = argv[0], argv[1:]
    if "/" in prog or prog not in _PLAIN | _RESTRICTED:
        raise CommandError(f"「{prog}」不在允許的唯讀指令裡。可以用的：{', '.join(ALLOWED)}")
    for a in args:
        if a in ("|", "||", "&", "&&", ";", ">", ">>", "<", "2>", "2>&1") or re.search(r"\$\(|`|\$\{", a):
            raise CommandError("不支援管線、串接、重新導向或 $( )：一次只能跑一個指令")
    if prog == "ip":
        _check_ip(args)
    elif prog == "ss":
        _check_ss(args)
    elif prog == "ping":
        args = _check_ping(args)
    elif prog == "hostname":
        _check_flags_only("hostname", args, {"-I", "-i", "-f", "-s", "-d", "-A", "--fqdn", "--all-ip-addresses", "--ip-address"})
    elif prog == "date":
        for a in args:
            if not (a.startswith("+") or a in ("-u", "--utc", "-R", "-I", "--iso-8601", "--rfc-3339=seconds")):
                raise CommandError("date 只能看時間（-u、-R、-I 或 +格式），不能設定時間")
    elif prog == "route":
        _check_flags_only("route", args, {"-n", "-e", "-ee", "-4", "-6"})
    elif prog == "arp":
        _check_flags_only("arp", args, {"-a", "-n", "-e", "-an", "-na"})
    elif prog == "nvidia-smi":
        _check_nvidia(args)
    return [prog, *args]


def check_host(host: str) -> None:
    if host not in settings.session_hosts:
        raise CommandError(f"主機 {host!r} 不在允許清單（{', '.join(settings.session_hosts)}）")


async def run(host: str, argv: list[str], timeout: float = DEFAULT_TIMEOUT) -> dict:
    """執行已經通過 parse() 的指令。回傳 exit_code、output（已截斷）、truncated、timed_out。"""
    check_host(host)
    timeout = max(1, min(float(timeout or DEFAULT_TIMEOUT), MAX_TIMEOUT))
    if host in settings.windows_hosts:
        from . import win_host

        cmd = win_host.exec_argv(host, win_host.ssh_command(argv))
        if not win_host.is_local(host):
            cmd = [*cmd[:-1], "--", cmd[-1]]
    else:
        cmd = argv if host == "local" else ["ssh", *ssh_opts(), host, "--", shlex.join(argv)]
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"} | {"LC_ALL": "C"}
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, env=env, stdin=asyncio.subprocess.DEVNULL,
            cwd=(win_host.exec_cwd(host) if host in settings.windows_hosts else None),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
    except FileNotFoundError:
        raise CommandError(f"{host} 上沒有安裝 {argv[0]}") from None
    buf, timed_out, too_big = bytearray(), False, False

    async def pump() -> None:
        nonlocal too_big
        assert proc.stdout
        while chunk := await proc.stdout.read(8192):
            buf.extend(chunk)
            if len(buf) > MAX_BYTES:
                too_big = True
                return

    try:
        await asyncio.wait_for(pump(), timeout)
    except asyncio.TimeoutError:
        timed_out = True
    if timed_out or too_big:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(proc.wait(), 5)
    except asyncio.TimeoutError:
        pass
    text = bytes(buf).decode(errors="replace").replace("\r\n", "\n")
    truncated = too_big or len(text) > MAX_OUTPUT
    return {
        "host": host, "command": shlex.join(argv), "exit_code": proc.returncode,
        "timed_out": timed_out, "truncated": truncated, "output": text[:MAX_OUTPUT],
    }
