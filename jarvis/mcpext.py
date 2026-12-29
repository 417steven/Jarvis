"""外部 MCP server：主人自己接進來的工具（JARVIS 自己的工具在 tools.py）。

設定檔 data/mcp.json，格式跟 Claude Code 的 .mcp.json 一樣，別處的設定可以直接貼：
    {"mcpServers": {"名字": {"type": "http", "url": "http://127.0.0.1:8765/mcp"}}}

- 只接 http 和 sse。不接 stdio：那等於讓一個設定檔在這台機器上跑任意程式。
- 對方沒開也沒關係：每一輪開始前看一下那個 port 有沒有人在聽（最多等 0.3 秒，結果記 20 秒），
  沒有就這一輪不帶它，JARVIS 照常運作；之後對方開了，下一輪自動接上。
- 外部工具不在 JARVIS 自己的核准流程裡，所以預設每次執行前都跳核准卡片給主人。
  信得過的 server 可以在它的設定裡加 "approve": false（整台免核准），或 "auto": ["工具名", ...]（只放行這幾個）。
  暫時不用可以加 "enabled": false。
- 省 token：接上的 server 會把它所有工具的說明帶進每一輪的提示裡，用不到的不要開著。
- 跑在 Windows 上、只聽 Windows 自己 127.0.0.1 的 server：WSL 連不到那個 127.0.0.1，在設定裡加 "windows": true，
  JARVIS 會在 WSL 這邊開一個本機轉接口，每條連線叫 Windows 的 node.exe 幫忙接過去。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from claude_agent_sdk.types import PermissionResultAllow, PermissionResultDeny
import claude_agent_sdk.types as _sdkt
import warnings

# JARVIS 自己的工具本來就在 allowed_tools 裡、不用再問：SDK 每輪都會為此警告一次，關掉免得洗版
if hasattr(_sdkt, "CanUseToolShadowedWarning"):
    warnings.filterwarnings("ignore", category=_sdkt.CanUseToolShadowedWarning)

from .config import settings

log = logging.getLogger("jarvis.mcpext")
_cache: tuple[float, dict] = (-1.0, {})   # (設定檔的修改時間, 解析好的設定)
_alive: dict[str, tuple[float, bool]] = {}   # 網址 → (什麼時候看的, 有沒有開)
_warned: set[str] = set()
_bridges: dict[int, int] = {}   # Windows 那邊的 port → WSL 這邊的轉接 port
_lock = threading.Lock()
NODE = Path("/mnt/c/Program Files/nodejs/node.exe")
LOOP = ("127.0.0.1", "localhost")
# 在 Windows 那邊接到 127.0.0.1:port，stdin/stdout 當成那條連線（字串裡不能有雙引號：要經過 Windows 的命令列）
_PIPE_JS = ("const s=require('net').connect(+process.argv[1],'127.0.0.1');process.stdin.pipe(s).pipe(process.stdout);"
            "s.on('error',()=>process.exit(1));s.on('close',()=>process.stdout.write('',()=>process.exit(0)))")
_PROBE_JS = "const s=require('net').connect(+process.argv[1],'127.0.0.1',()=>process.exit(0));s.on('error',()=>process.exit(1))"


def _file():
    return settings.data_dir / "mcp.json"


def _load() -> dict[str, dict]:
    """讀設定檔（改過才重讀）。格式不對的項目跳過並記一次 log，不會讓 JARVIS 起不來。"""
    global _cache
    f = _file()
    try:
        mt = f.stat().st_mtime
    except OSError:
        return {}
    if mt == _cache[0]:
        return _cache[1]
    out: dict[str, dict] = {}
    try:
        raw = json.loads(f.read_text(encoding="utf-8")).get("mcpServers") or {}
        for name, c in raw.items():
            ok = (isinstance(c, dict) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(name)) and name != "jarvis"
                  and c.get("type") in ("http", "sse") and urlparse(str(c.get("url", ""))).scheme in ("http", "https"))
            if not ok:
                log.warning("mcp.json：「%s」的設定不能用（只接 type 是 http／sse、有網址的；名字只能用英數、-、_），跳過", name)
                continue
            if c.get("enabled") is False:
                continue
            if c.get("windows") and (urlparse(c["url"]).hostname not in LOOP or not NODE.exists()):
                log.warning("mcp.json：「%s」設了 windows，但網址不是 127.0.0.1／localhost 或找不到 Windows 的 node.exe，當一般 server 接", name)
                c = {k: v for k, v in c.items() if k != "windows"}
            out[name] = c
    except Exception as e:  # 設定檔壞了：當作沒有外部工具
        log.warning("mcp.json 讀不了，這次不接外部 MCP：%s", e)
    _cache = (mt, out)
    return out


def _port(u) -> int:
    return u.port or (443 if u.scheme == "https" else 80)


def _up(c: dict) -> bool:
    """那個 server 的 port 有沒有人在聽（開著的記 30 秒、沒開的記 5 秒）。"""
    url, now = c["url"], time.monotonic()
    hit = _alive.get(url)
    if hit and now - hit[0] < (30 if hit[1] else 5):
        return hit[1]
    if hit and c.get("windows"):  # 要叫 Windows 的 node.exe 來看（約 0.1 秒）：這輪先用上次的結果，背景更新
        _alive[url] = (now, hit[1])
        threading.Thread(target=_check, args=(c,), daemon=True).start()
        return hit[1]
    return _check(c)


def _check(c: dict) -> bool:
    url, u = c["url"], urlparse(c["url"])
    try:
        if c.get("windows"):
            ok = subprocess.run([str(NODE), "-e", _PROBE_JS, str(_port(u))], cwd="/mnt/c/", timeout=5,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        else:
            socket.create_connection((u.hostname, _port(u)), timeout=0.3).close()
            ok = True
    except (OSError, subprocess.SubprocessError):
        ok = False
    _alive[url] = (time.monotonic(), ok)
    if ok:
        _warned.discard(url)
    elif url not in _warned:
        _warned.add(url)
        log.info("外部 MCP %s 沒有在聽，先不接（它開了之後會自動接上）", url)
    return ok


def _bridge(wport: int) -> int:
    """WSL 這邊的轉接口（只聽本機），接到 Windows 的 127.0.0.1:wport。第一次用到才開，之後一直留著。"""
    with _lock:
        if wport not in _bridges:
            srv = socket.create_server(("127.0.0.1", 0))
            _bridges[wport] = srv.getsockname()[1]
            threading.Thread(target=_accept, args=(srv, wport), daemon=True).start()
            log.info("外部 MCP：Windows 127.0.0.1:%s 轉接到 WSL 127.0.0.1:%s", wport, _bridges[wport])
        return _bridges[wport]


def _accept(srv: socket.socket, wport: int) -> None:
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=_relay, args=(conn, wport), daemon=True).start()


def _relay(conn: socket.socket, wport: int) -> None:
    try:
        p = subprocess.Popen([str(NODE), "-e", _PIPE_JS, str(wport)], cwd="/mnt/c/",
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        conn.close()
        return

    def up() -> None:  # 這邊收到的 → 送進 node.exe
        try:
            while b := conn.recv(65536):
                p.stdin.write(b)
                p.stdin.flush()
        except (OSError, ValueError):
            pass
        finally:
            try:
                p.stdin.close()
            except OSError:
                pass

    threading.Thread(target=up, daemon=True).start()
    try:  # node.exe 收到的 → 送回這邊
        while b := p.stdout.read1(65536):
            conn.sendall(b)
    except OSError:
        pass
    finally:
        conn.close()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()


def servers() -> dict[str, dict]:
    """現在連得到的外部 MCP server，直接給 ClaudeAgentOptions.mcp_servers 用。"""
    out = {}
    for name, c in _load().items():
        if _up(c):
            url = c["url"]
            if c.get("windows"):
                url = urlparse(url)._replace(netloc=f"127.0.0.1:{_bridge(_port(urlparse(url)))}").geturl()
            s = {"type": c["type"], "url": url}
            if isinstance(c.get("headers"), dict):
                s["headers"] = {str(k): str(v) for k, v in c["headers"].items()}
            out[name] = s
    return out


def key() -> str:
    """現在接了哪些（常駐連線用：有變就要重連）。"""
    s = servers()
    return hashlib.sha1(json.dumps(s, sort_keys=True).encode()).hexdigest()[:6] if s else ""


def status() -> list[dict]:
    """給「看狀態」用：每個設定好的 server 現在有沒有接上、要不要核准。"""
    return [{"name": n, "url": c["url"], "up": _up(c), "approve": c.get("approve") is not False, "auto": list(c.get("auto") or [])}
            for n, c in _load().items()]


async def can_use(tool: str, args: dict, ctx) -> PermissionResultAllow | PermissionResultDeny:
    """有外部 MCP 時掛在 can_use_tool：外部工具先問主人，其他沒放行的工具一律不准（跟沒有外部 MCP 時一樣）。"""
    m = re.fullmatch(r"mcp__(.+?)__(.+)", tool)
    cfg = _load().get(m.group(1)) if m else None
    if not cfg:
        return PermissionResultDeny(message="這個工具沒有開放。")
    name = m.group(2)
    if cfg.get("approve") is False or name in (cfg.get("auto") or []):
        return PermissionResultAllow()
    from .approvals import broker

    detail = json.dumps(args, ensure_ascii=False, indent=1)
    q = f"要讓 Jarvis 用外部工具嗎？\n{m.group(1)} → {name}\n\n{detail[:1500]}" + ("\n…（內容太長，只顯示前面）" if len(detail) > 1500 else "")
    if await broker.confirm(q, spoken=f"Should I run {name.replace('_', ' ')} on {m.group(1).replace('-', ' ')}?",
                            kind=f"mcp:{m.group(1)}:{name}", label=f"外部工具 {m.group(1)} → {name}", loose=True):  # 跟設定檔的 "auto" 一樣：一個工具同意一次
        return PermissionResultAllow()
    return PermissionResultDeny(message="主人沒有同意執行這個外部工具。不要重試，先告訴主人。")


# ---------------- MCP 面板（齒輪 → MCP，或打 /mcp）----------------

def _raw() -> dict:
    try:
        return json.loads(_file().read_text(encoding="utf-8")).get("mcpServers") or {}
    except FileNotFoundError:
        return {}


def _write(raw: dict) -> None:
    from .storage import write_json

    write_json(_file(), {"mcpServers": raw})


def listing() -> list[dict]:
    """面板用：設定檔裡每一個（包括關掉的），和現在有沒有接上。"""
    live = _load()
    return [{"name": n, "url": str(c.get("url", "")), "type": str(c.get("type", "")), "enabled": c.get("enabled") is not False,
             "ok": n in live or c.get("enabled") is False, "up": n in live and _up(live[n]), "windows": bool(c.get("windows")),
             "orb": bool(c.get("orb")), "approve": c.get("approve") is not False}
            for n, c in _raw().items() if isinstance(c, dict)]


def orb_on() -> bool:
    """有開「光球」的 server 接上了：桌面程式在螢幕右下角顯示光球。"""
    return any(x["orb"] and x["up"] for x in listing())


def add(name: str, url: str, kind: str = "http") -> dict:
    name, url, kind = name.strip(), url.strip(), (kind or "http").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) or name == "jarvis":
        raise ValueError("名字只能用英文、數字、- 和 _（不能叫 jarvis）")
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("網址要是 http:// 或 https:// 開頭，例如 http://127.0.0.1:8765/mcp")
    if kind not in ("http", "sse"):
        raise ValueError("只支援 http 和 sse（不支援在本機執行程式的 stdio）")
    raw = _raw()
    c = {**(raw.get(name) or {}), "type": kind, "url": url, "orb": (raw.get(name) or {}).get("orb", True)}
    c.pop("windows", None)
    c.pop("enabled", None)
    # 127.0.0.1 但 WSL 這邊連不到、Windows 那邊有人在聽：是跑在 Windows 上的，自動走轉接
    if u.hostname in LOOP and NODE.exists() and not _check({"url": url}) and _check({"url": url, "windows": True}):
        c["windows"] = True
    raw[name] = c
    _write(raw)
    _alive.pop(url, None)
    return c


def edit(name: str, **flags) -> None:
    """開關：enabled（啟用）、orb（光球）、approve（每次執行前核准）。"""
    raw = _raw()
    if name not in raw:
        raise ValueError(f"沒有叫「{name}」的 MCP")
    for k, v in flags.items():
        if k in ("enabled", "orb", "approve") and v is not None:
            raw[name][k] = bool(v)
    _write(raw)


def remove(name: str) -> None:
    raw = _raw()
    if raw.pop(name, None) is None:
        raise ValueError(f"沒有叫「{name}」的 MCP")
    _write(raw)
