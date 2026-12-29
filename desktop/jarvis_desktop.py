"""JARVIS Desktop：在你的電腦（Windows / macOS / Linux）上開一個視窗遙控 server 上的 JARVIS。

連線方式：
- 直接網址（預設，給 NetBird 用）：電腦開著 NetBird（Keycloak 登入）時，就和 server 在同一個加密的私人網路，
  直接連 server 的 NetBird 位址。可以填好幾個（逗號分隔），JARVIS 換到別台跑時會自動找到它。
- SSH：電腦連不到 JARVIS 的 port 時，在背景用系統內建的 ssh 建加密通道（要能用金鑰登入）。

執行：  pip install pywebview  →  pythonw jarvis_desktop.py
打包成 exe：見 build_windows.bat
"""
from __future__ import annotations

import atexit
import base64
import ctypes
import hmac
import importlib.util
import io
import json
import logging
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# 手勢控制的桌面模式：JARVIS 視窗在背景（被別的視窗蓋住）時，鏡頭和計時器照樣跑
if sys.platform == "win32":
    os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
                          "--disable-background-timer-throttling --disable-renderer-backgrounding --disable-backgrounding-occluded-windows")

import webview

try:  # 讓內嵌視窗也能下載檔案（pywebview 5 以上）
    webview.settings["ALLOW_DOWNLOADS"] = True
except Exception:  # noqa: BLE001
    pass

APP = "JARVIS"
DEFAULT_REMOTE_PORT = 8787
log = logging.getLogger("jarvis_desktop")


# ---------------- 設定檔 ----------------

def config_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home()))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "JarvisDesktop" / "config.json"


DEFAULTS = {
    "mode": "direct",       # direct | ssh
    "ssh_target": "",       # 例如 user@140.112.x.x，或 ~/.ssh/config 裡的 Host 名稱
    "ssh_jump": "",         # 要先經過的跳板機（ProxyJump），沒有就留空
    "ssh_port": "",         # server 的 ssh port，預設 22
    "remote_port": DEFAULT_REMOTE_PORT,
    "direct_url": "",       # 直接模式：例如 http://100.x.x.x:8787，可逗號分隔多個
    "token": "",            # JARVIS .env 裡的 UI_TOKEN
    # 中繼（反向通道）：讓 server 經由這台電腦連到 server 自己連不到的機器（例如 NUC）
    "relays": "",           # 例如 2222:100.y.y.y:22 → server 上的 localhost:2222 接到 NUC 的 22；逗號分隔多個
    "relay_target": "",     # 中繼要 ssh 到哪台 server，例如 user@100.x.x.x；空白 = 用上面的 SSH 目標
    # 手機中繼：讓手機經由這台電腦連到 server 上的 JARVIS 手機版（server 在 NetBird 只開 22 埠）
    "mobile_port": "",      # 例如 8443（要跟 server .env 的 MOBILE_HTTPS_PORT 一樣）；空白 = 不開
}


def load_config() -> dict:
    p = config_path()
    try:
        return {**DEFAULTS, **json.loads(p.read_text(encoding="utf-8"))}
    except (OSError, json.JSONDecodeError):
        return dict(DEFAULTS)


def save_config(cfg: dict) -> None:
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)
    if sys.platform != "win32":
        os.chmod(p, 0o600)  # 裡面有 token


def config_ready(cfg: dict) -> bool:
    if not cfg.get("token"):
        return False
    return bool(cfg.get("direct_url")) if cfg.get("mode") == "direct" else bool(cfg.get("ssh_target"))


# ---------------- SSH 通道 ----------------

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


MAC_MEDIA_KEYS = (("NSCameraUsageDescription", "JARVIS 的手勢控制要用相機"),
                  ("NSMicrophoneUsageDescription", "JARVIS 的語音要用麥克風"))


def mac_media() -> bool:
    """macOS：這次執行能不能讓內嵌視窗（WKWebView）裡的網頁用相機和麥克風。要在開視窗之前叫；回傳 True 才去叫 mac_media_pref。

    WebKit 和系統都看「用途說明」（Info.plist 的 NSCameraUsageDescription、NSMicrophoneUsageDescription），但看的地方不一樣：
    - WebKit 看這個程式記憶體裡的 Info.plist：沒有說明，網頁就沒有 navigator.mediaDevices（功能不能用，但沒事）。
    - 系統（TCC）看「要負責的那個程式」硬碟上的 Info.plist：沒有說明還去要麥克風，系統直接把程式關掉。
    2026-12-26 第一版不分情況都在記憶體裡補說明，包成 .app 的那份一載入頁面就被系統關掉（當機紀錄：
    Termination Reason: Namespace TCC … must contain an NSMicrophoneUsageDescription key）。所以分三種：
    - 包成 .app（PyInstaller）：要負責的是 .app 自己。它的 Info.plist 兩個說明都有才開；沒有就什麼都不動
      （跟以前一樣不能用相機，但不會閃退）。說明怎麼加，看 desktop/README.md 的 macOS 那一段。
    - 用「終端機」或 iTerm 跑 .py：要負責的是終端機，它有說明。這時才在記憶體裡補說明，讓 WebKit 放行。
    - 其他啟動方式：不知道誰負責，不開。"""
    if sys.platform != "darwin":
        return False
    try:
        from Foundation import NSBundle

        info = NSBundle.mainBundle().infoDictionary()
        has = info is not None and all(info.objectForKey_(k) for k, _ in MAC_MEDIA_KEYS)
        if getattr(sys, "frozen", False):
            on, why = has, ".app 的 Info.plist " + ("有" if has else "沒有") + "相機／麥克風說明"
        else:
            term = os.environ.get("TERM_PROGRAM", "")
            on, why = term in ("Apple_Terminal", "iTerm.app") and info is not None, f"啟動它的是 {term or '不明的程式'}"
            if on and not has:
                for k, text in MAC_MEDIA_KEYS:
                    if not info.objectForKey_(k):
                        info[k] = text
        log.info("mac media: %s（%s）", "開" if on else "不開", why)
        return bool(on)
    except Exception:  # noqa: BLE001
        log.exception("mac media")
        return False


def mac_media_pref(window) -> None:
    """mac_media() 說可以之後：把內嵌視窗「網頁可以用相機／麥克風」的開關打開（WebKit 的私有設定；沒有這個設定的版本就略過）。
    要在載入 JARVIS 的頁面之前叫：開關是頁面載入時讀的。"""
    try:
        from PyObjCTools import AppHelper
        from webview.platforms.cocoa import BrowserView

        wk = BrowserView.instances[window.uid].webview

        def on() -> None:
            try:
                wk.configuration().preferences().setValue_forKey_(True, "mediaDevicesEnabled")
            except Exception as e:  # noqa: BLE001
                log.info("mac media: 沒有 mediaDevicesEnabled 這個設定（%s）", e)

        AppHelper.callAfter(on)  # 視窗的東西只能在主執行緒動；排在下面 load_url 的前面
    except Exception:  # noqa: BLE001
        log.exception("mac media: preference")


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


class Tunnel:
    """背景的 ssh -N -L；斷了會自動重連，本機 port 固定不變，所以介面的即時連線會自己接回來。"""

    def __init__(self, cfg: dict, on_state) -> None:
        self.cfg = cfg
        self.on_state = on_state  # on_state(state: str, detail: str)
        self.local_port = free_port()
        self.proc: subprocess.Popen | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def command(self) -> list[str]:
        ssh = shutil.which("ssh")
        if not ssh:
            raise RuntimeError("找不到 ssh。Windows：設定 → 應用程式 → 選用功能 → 安裝「OpenSSH 用戶端」")
        cmd = [
            ssh, "-N",
            "-L", f"127.0.0.1:{self.local_port}:127.0.0.1:{int(self.cfg.get('remote_port') or DEFAULT_REMOTE_PORT)}",
            "-o", "BatchMode=yes",            # 不跳密碼視窗：要用金鑰登入
            "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=20",
            "-o", "ServerAliveCountMax=3",
            "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=accept-new",
        ]
        if self.cfg.get("ssh_jump"):
            cmd += ["-J", self.cfg["ssh_jump"]]
        if self.cfg.get("ssh_port"):
            cmd += ["-p", str(self.cfg["ssh_port"])]
        return cmd + [self.cfg["ssh_target"]]

    def _spawn(self) -> subprocess.Popen:
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW：不要跳出黑色視窗
        return subprocess.Popen(
            self.command(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, creationflags=flags,
        )

    def start(self, timeout: float = 25) -> None:
        """建立通道，等到本機 port 可以連；失敗就丟出含 ssh 錯誤訊息的例外。"""
        with self._lock:
            self.proc = self._spawn()
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                err = (self.proc.stderr.read() or b"").decode(errors="replace").strip()
                raise RuntimeError(explain_ssh_error(err) or f"ssh 結束了（代碼 {self.proc.returncode}）")
            if port_open(self.local_port):
                threading.Thread(target=self._watch, daemon=True).start()
                return
            time.sleep(0.3)
        self.stop()
        raise RuntimeError("連線逾時：ssh 一直沒建好通道。確認網路、VPN、跳板機設定。")

    def _watch(self) -> None:
        backoff = 2
        while not self._stop.is_set():
            proc = self.proc
            if proc and proc.poll() is None:
                time.sleep(2)
                continue
            if self._stop.is_set():
                return
            self.on_state("reconnecting", "連線中斷，重新連線中…")
            time.sleep(backoff)
            try:
                with self._lock:
                    if self._stop.is_set():
                        return
                    self.proc = self._spawn()
                for _ in range(60):
                    if port_open(self.local_port) or self.proc.poll() is not None:
                        break
                    time.sleep(0.3)
                if self.proc.poll() is None and port_open(self.local_port):
                    backoff = 2
                    self.on_state("connected", "")
                else:
                    backoff = min(backoff * 2, 30)
            except Exception as e:  # noqa: BLE001
                self.on_state("reconnecting", str(e))
                backoff = min(backoff * 2, 30)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(3)
                except subprocess.TimeoutExpired:
                    self.proc.kill()


class Relay(threading.Thread):
    """背景的 ssh -N -R：一直維持，斷了就重連。失敗不影響 JARVIS 介面，只記在 log。"""

    def __init__(self, cfg: dict) -> None:
        super().__init__(daemon=True)
        self.cfg = cfg
        self.proc: subprocess.Popen | None = None
        self._stop = threading.Event()

    @staticmethod
    def specs(cfg: dict) -> list[str]:
        out = []
        for r in (cfg.get("relays") or "").split(","):
            r = r.strip()
            parts = r.split(":")
            if len(parts) == 3 and parts[0].isdigit() and parts[2].isdigit():
                out.append(r)
        return out

    @staticmethod
    def target(cfg: dict) -> str:
        return (cfg.get("relay_target") or cfg.get("ssh_target") or "").strip()

    def command(self) -> list[str]:
        ssh = shutil.which("ssh")
        if not ssh:
            raise RuntimeError("找不到 ssh")
        cmd = [ssh, "-N"]
        for r in self.specs(self.cfg):
            cmd += ["-R", f"127.0.0.1:{r}"]  # 只開在 server 的 localhost，別人連不到
        cmd += [
            "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3",
            "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=accept-new",
        ]
        if not self.cfg.get("relay_target"):  # 用 SSH 目標時，沿用它的跳板機和 port
            if self.cfg.get("ssh_jump"):
                cmd += ["-J", self.cfg["ssh_jump"]]
            if self.cfg.get("ssh_port"):
                cmd += ["-p", str(self.cfg["ssh_port"])]
        return cmd + [self.target(self.cfg)]

    def run(self) -> None:
        flags = 0x08000000 if sys.platform == "win32" else 0
        backoff = 5
        while not self._stop.is_set():
            started = time.time()
            try:
                self.proc = subprocess.Popen(
                    self.command(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE, creationflags=flags,
                )
                log.info("中繼啟動：%s", ", ".join(self.specs(self.cfg)))
                err = (self.proc.communicate()[1] or b"").decode(errors="replace").strip()
                if not self._stop.is_set():
                    log.warning("中繼中斷（代碼 %s）：%s", self.proc.returncode, err[-300:])
            except Exception:  # noqa: BLE001
                log.exception("中繼啟動失敗")
            if time.time() - started > 60:
                backoff = 5
            self._stop.wait(backoff)
            backoff = min(backoff * 2, 60)

    def stop(self) -> None:
        self._stop.set()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def explain_ssh_error(err: str) -> str:
    low = err.lower()
    if "permission denied" in low:
        return ("SSH 登入被拒：這個 app 只能用金鑰登入（不能輸入密碼）。\n"
                "在 PowerShell 跑 ssh-keygen，再把公鑰加到 server 的 ~/.ssh/authorized_keys。\n\n" + err)
    if "could not resolve" in low:
        return "找不到這台主機，檢查「SSH 目標」的位址或名稱。\n\n" + err
    if "connection refused" in low or "timed out" in low or "no route" in low:
        return "連不到 server（網路、VPN 或跳板機？）。\n\n" + err
    if "forwarding" in low:
        return "通道建立失敗（本機 port 被佔用？）。\n\n" + err
    return err


# ---------------- 視窗 ----------------

PAGE_CSS = """
body{margin:0;height:100vh;display:grid;place-items:center;background:#04060c;color:#f0e4d6;
font:14px/1.5 "Segoe UI","Noto Sans TC","Microsoft JhengHei",system-ui,sans-serif}
.box{position:relative;width:min(520px,92vw);max-height:92vh;overflow:auto;box-sizing:border-box;background:rgba(18,12,6,.92);
border:1px solid rgba(255,155,66,.35);border-radius:12px;padding:26px 28px;box-shadow:0 0 40px rgba(255,155,66,.12)}
h1{margin:0 0 4px;font:700 16px ui-monospace,Consolas,monospace;letter-spacing:.2em;color:#ff9b42}
.sub{color:#b09a84;font-size:12px;margin-bottom:18px}
label{display:block;margin:12px 0 4px;font-size:12px;color:#c9b39c}
input,select{width:100%;box-sizing:border-box;padding:9px 10px;border-radius:7px;border:1px solid rgba(255,155,66,.25);
background:#0c0804;color:#f0e4d6;font:13px Consolas,ui-monospace,monospace;outline:none}
input:focus,select:focus{border-color:rgba(255,155,66,.7)}
.hint{color:#8f7b67;font-size:11px;margin-top:3px}
button{margin-top:20px;width:100%;padding:11px;border-radius:8px;border:1px solid rgba(255,155,66,.5);
background:rgba(255,155,66,.14);color:#ff9b42;font:600 13px ui-monospace,Consolas,monospace;letter-spacing:.1em;cursor:pointer}
button:hover{background:rgba(255,155,66,.24)}
.x{position:absolute;top:16px;right:18px;width:auto;margin:0;padding:4px 12px;font:12px "Segoe UI",system-ui,sans-serif;letter-spacing:0}
.err{white-space:pre-wrap;background:rgba(255,92,92,.08);border:1px solid rgba(255,92,92,.35);color:#ffb4b4;
border-radius:8px;padding:12px;font:12px Consolas,monospace;margin-top:14px;max-height:220px;overflow:auto}
.ring{width:64px;height:64px;border-radius:50%;border:3px solid rgba(255,155,66,.15);border-top-color:#ff9b42;
animation:s 1s linear infinite;margin:0 auto 16px}@keyframes s{to{transform:rotate(360deg)}}
.c{text-align:center}
"""


def netbird_ip(server_host: str) -> str:
    """這台電腦在 NetBird 上的位址：看「連到 server 會從哪個位址出去」。"""
    host = server_host.rsplit("@", 1)[-1].strip()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((socket.gethostbyname(host), 22))  # UDP connect 不會真的送封包，只是查路由
        ip = s.getsockname()[0]
    first, second = (int(x) for x in ip.split(".")[:2])
    if first != 100 or not 64 <= second <= 127:
        raise RuntimeError(f"連到 {host} 走的不是 NetBird（本機位址 {ip}）。請先開 NetBird，並把中繼要連的 server 填成 NetBird 位址")
    return ip


class MobileRelay(Relay):
    """手機中繼：ssh -N -L <這台的 NetBird IP>:port:127.0.0.1:port。
    手機（開著 NetBird）連這台電腦的 port，就會經由 ssh 接到 server 上只開在 127.0.0.1 的 JARVIS 手機版。
    另外把這台的 NetBird IP 報給 JARVIS：憑證要簽給手機實際連的位址。"""

    def __init__(self, cfg: dict, base: str) -> None:
        super().__init__(cfg)
        self.base = base
        self.ip = ""

    @staticmethod
    def port(cfg: dict) -> int:
        p = str(cfg.get("mobile_port") or "").strip()
        return int(p) if p.isdigit() and 1024 <= int(p) <= 65535 else 0

    def specs(self, cfg: dict | None = None) -> list[str]:  # 給 log 用
        return [f"{self.ip}:{self.port(self.cfg)} → server 127.0.0.1:{self.port(self.cfg)}"]

    def command(self) -> list[str]:
        ssh = shutil.which("ssh")
        if not ssh:
            raise RuntimeError("找不到 ssh")
        self.ip = netbird_ip(self.target(self.cfg))
        port = self.port(self.cfg)
        cmd = [
            ssh, "-N", "-L", f"{self.ip}:{port}:127.0.0.1:{port}",
            "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=20", "-o", "ServerAliveCountMax=3",
            "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=accept-new",
        ]
        if not self.cfg.get("relay_target"):
            if self.cfg.get("ssh_jump"):
                cmd += ["-J", self.cfg["ssh_jump"]]
            if self.cfg.get("ssh_port"):
                cmd += ["-p", str(self.cfg["ssh_port"])]
        threading.Thread(target=self._report, daemon=True).start()
        return cmd + [self.target(self.cfg)]

    def _report(self) -> None:
        import urllib.parse
        import urllib.request

        url = f"{self.base}/api/mobile/relay?token={urllib.parse.quote(self.cfg['token'])}"
        req = urllib.request.Request(url, data=json.dumps({"ip": self.ip}).encode(),
                                     headers={"content-type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                got = json.loads(r.read().decode())
            log.info("手機中繼：手機網址 %s%s", got.get("url"), "（憑證重做了，手機要重新安裝）" if got.get("new_cert") else "")
        except Exception as e:  # noqa: BLE001
            log.warning("手機中繼：回報位址給 JARVIS 失敗：%s", e)


def settings_html(cfg: dict, error: str = "") -> str:
    e = lambda s: (str(s or "")).replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")  # noqa: E731
    err = f'<div class="err">{e(error)}</div>' if error else ""
    back = '<button class="x" onclick="back()" title="不改設定，回到 JARVIS（Esc）">close</button>' if config_ready(cfg) else ""
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>{PAGE_CSS}</style></head><body>
<div class="box">{back}<h1>J.A.R.V.I.S.</h1><div class="sub">連線到 server 上的 JARVIS</div>
<label>連線方式</label>
<select id="mode" onchange="sw()"><option value="direct">直接連線（NetBird，建議）</option>
<option value="ssh">SSH 通道（連不到時用，要金鑰登入）</option></select>
<div id="sshf">
<label>SSH 目標</label><input id="ssh_target" value="{e(cfg['ssh_target'])}" placeholder="user@140.112.x.x 或 ssh config 裡的名稱">
<div class="hint">就是你平常 ssh 到 server2 打的那串。必須能用金鑰登入（不能輸入密碼）。</div>
<label>跳板機（選填）</label><input id="ssh_jump" value="{e(cfg['ssh_jump'])}" placeholder="例如 user@gateway.lab.edu">
<label>SSH port（選填，預設 22）</label><input id="ssh_port" value="{e(cfg['ssh_port'])}" placeholder="22">
<label>JARVIS 在 server 上的 port</label><input id="remote_port" value="{e(cfg['remote_port'])}">
</div>
<div id="dirf" style="display:none">
<label>JARVIS 網址</label><input id="direct_url" value="{e(cfg['direct_url'])}" placeholder="http://100.x.x.x:8787">
<div class="hint">先開 NetBird 並登入。server 的 NetBird 位址在 NetBird 視窗的 Peers 裡，也可以在 server 上跑 ip addr show wt0。
JARVIS 可能在好幾台跑的話，用逗號分隔全部填上，會自動找到正在跑的那台。</div>
</div>
<label>中繼（選填）</label><input id="relays" value="{e(cfg.get('relays'))}" placeholder="2222:100.y.y.y:22">
<div class="hint">讓 server 經由這台電腦連到它自己連不到的機器（例如 NUC）。格式：server 上的 port:目標位址:目標 port，逗號分隔。</div>
<label>中繼要連的 server（選填）</label><input id="relay_target" value="{e(cfg.get('relay_target'))}" placeholder="user@100.x.x.x（空白 = 用 SSH 目標）">
<label>手機中繼 port（選填）</label><input id="mobile_port" value="{e(cfg.get('mobile_port'))}" placeholder="8443">
<div class="hint">讓手機（開著 NetBird）經由這台電腦連到 JARVIS 手機版。填 server .env 裡的 MOBILE_HTTPS_PORT；空白 = 不開。
第一次要讓 Windows 防火牆放行這個 port。網址和登入碼：在 Telegram 對 JARVIS 傳 /app。</div>
<label>UI token</label><input id="token" type="password" value="{e(cfg['token'])}" placeholder="JARVIS .env 裡的 UI_TOKEN">
{err}
<button onclick="go()">CONNECT</button></div>
<script>
document.getElementById('mode').value={json.dumps(cfg['mode'])};
function sw(){{const d=document.getElementById('mode').value==='direct';
document.getElementById('sshf').style.display=d?'none':'';document.getElementById('dirf').style.display=d?'':'none';}}
sw();
function go(){{const v=id=>document.getElementById(id).value.trim();
window.pywebview.api.connect({{mode:v('mode'),ssh_target:v('ssh_target'),ssh_jump:v('ssh_jump'),ssh_port:v('ssh_port'),
remote_port:parseInt(v('remote_port'))||{DEFAULT_REMOTE_PORT},direct_url:v('direct_url'),token:v('token'),
relays:v('relays'),relay_target:v('relay_target'),mobile_port:v('mobile_port')}});}}
function back(){{window.pywebview.api.reconnect();}}
document.addEventListener('keydown',ev=>{{if(ev.key==='Escape'&&document.querySelector('.x'))back();}});
</script></body></html>"""


def error_html(text: str) -> str:
    e = text.replace("&", "&amp;").replace("<", "&lt;")
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>{PAGE_CSS}</style></head><body>
<div class="box"><h1>J.A.R.V.I.S.</h1><div class="sub">出錯了（完整紀錄：{config_path().parent / "app.log"}）</div>
<div class="err">{e}</div><button onclick="window.pywebview.api.open_settings()">回到設定</button></div></body></html>"""


def status_html(text: str) -> str:
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>{PAGE_CSS}</style></head><body>
<div class="c"><div class="ring"></div><div>{text}</div></div></body></html>"""


# 載入介面後注入：左下角的齒輪（回到設定）＋斷線時的提示條
INJECT_JS = r"""
(function(){
  if (document.getElementById('__jd')) return;
  const b=document.createElement('div'); b.id='__jd'; b.textContent='⚙'; b.title='連線設定';
  b.style.cssText='position:fixed;left:14px;bottom:14px;z-index:99;width:34px;height:34px;display:grid;place-items:center;'+
    'border-radius:50%;background:rgba(18,12,6,.85);border:1px solid rgba(255,155,66,.3);color:#ff9b42;cursor:pointer;font-size:16px';
  b.onclick=()=>window.pywebview.api.open_settings();
  document.body.appendChild(b);
  const bar=document.createElement('div'); bar.id='__jdbar';
  bar.style.cssText='position:fixed;top:0;left:0;right:0;z-index:100;padding:6px;text-align:center;font:12px monospace;'+
    'background:rgba(245,184,61,.15);color:#f5b83d;border-bottom:1px solid rgba(245,184,61,.4);display:none';
  document.body.appendChild(bar);
  window.__jdState=(s,d)=>{bar.style.display=s==='connected'?'none':'block';bar.textContent=d||'';};
})();
"""


# ---- YouTube ----
# JARVIS 的網址是 IP，YouTube 不讓 IP 的網頁嵌入音樂影片（無法播放這部影片），localhost 可以：中間隔這一頁。
# 介面 <-> 這一頁 <-> YouTube：訊息原封不動轉送（播放、暫停、進度），所以介面以後改版不用再更新桌面程式。
YT_LOGIN = "https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fwww.youtube.com%2F"
YT_HTML = """<!doctype html><meta charset="utf-8"><style>body{margin:0;background:#000}iframe{border:0;width:100vw;height:100vh;display:block}</style>
<iframe id="f" allow="autoplay; encrypted-media; fullscreen; picture-in-picture" allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>
<script>const Y='https://www.youtube.com',q=new URLSearchParams(location.search),f=document.getElementById('f'),e=encodeURIComponent,l=q.get('list');
addEventListener('message',m=>{if(m.source===f.contentWindow&&m.origin===Y)parent.postMessage(m.data,'*');else if(m.source===parent)f.contentWindow.postMessage(m.data,Y)});
f.src=Y+'/embed/'+e(q.get('v')||'videoseries')+'?autoplay=1&enablejsapi=1&hl=zh-TW&origin='+e(location.origin)+(l?'&list='+e(l):'');</script>"""


class YtPage(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(YT_HTML.encode())

    def log_message(self, *args) -> None:
        pass


def icon_path() -> str | None:
    """視窗圖示（橘色粒子球）；打包成 exe 時在解壓出來的資料夾裡。"""
    p = Path(getattr(sys, "_MEIPASS", "") or Path(__file__).resolve().parent) / "jarvis.ico"
    return str(p) if p.is_file() else None


class Api:
    """開放給網頁 JavaScript 的方法（pywebview 會公開 js_api 物件上所有的公開方法）。"""

    def __init__(self, app: "App") -> None:
        self._app = app

    def connect(self, cfg: dict) -> None:
        self._app.connect(cfg)

    def open_settings(self) -> None:
        self._app.open_settings()

    def fullscreen(self, toggle: bool = True) -> bool:
        """介面左下角的全螢幕按鈕、F11：切換整個視窗的全螢幕，回傳現在是不是全螢幕。toggle=False 只問狀態。"""
        if toggle:
            self._app.full = not self._app.full
            self._app.window.toggle_fullscreen()
        return self._app.full

    def control(self) -> dict:
        """介面齒輪的「操控這台電腦」：開／關。預設關，每次開 JARVIS 都要主人自己按。"""
        return self._app.control()

    def control_on(self) -> bool:
        return bool(self._app.ctl and self._app.ctl.enabled)

    def youtube(self) -> int:
        """介面的 YouTube 視窗：回傳 localhost 播放頁的 port。"""
        return self._app.yt_port()

    def youtube_login(self) -> None:
        self._app.yt_login()

    def youtube_home(self) -> str:
        """主人自己的 YouTube 首頁上的資料（ytInitialData，JSON 文字），由介面挑出影片。"""
        return self._app.yt_home()

    def reconnect(self) -> None:
        """UI 的「重新整理」在連不到 JARVIS 時呼叫：用存好的設定重新連線（等於到設定頁按連線）。"""
        self._app.connect({})

    def mouse(self, nx: float, ny: float, action: str = "", amount: int = 0) -> None:
        """手勢控制（桌面模式）：把 Windows 滑鼠移到主螢幕的 (nx, ny)（0～1）。
        action：click／rclick／down／up／rdown／rup（右鍵按住／放開）／scroll（amount = 滾輪量，120 = 一格，正 = 往上）／
        zoom（amount = 滾輪量，120 = 一格，正 = 放大；第一次會按住 Ctrl）／zoomend（放開 Ctrl）"""
        if sys.platform != "win32":
            return
        import ctypes

        u = ctypes.windll.user32
        try:
            x = int(min(1.0, max(0.0, float(nx))) * (u.GetSystemMetrics(0) - 1))
            y = int(min(1.0, max(0.0, float(ny))) * (u.GetSystemMetrics(1) - 1))
            n = int(amount)
        except (TypeError, ValueError):
            return
        u.SetCursorPos(x, y)
        ev = u.mouse_event
        if action == "click":
            ev(0x0002, 0, 0, 0, 0)
            ev(0x0004, 0, 0, 0, 0)
        elif action == "rclick":
            ev(0x0008, 0, 0, 0, 0)
            ev(0x0010, 0, 0, 0, 0)
        elif action == "down":
            ev(0x0002, 0, 0, 0, 0)
        elif action == "up":
            ev(0x0004, 0, 0, 0, 0)
        elif action == "rdown":
            ev(0x0008, 0, 0, 0, 0)
        elif action == "rup":
            ev(0x0010, 0, 0, 0, 0)
        elif action == "scroll" and n:
            n = max(-600, min(600, n))
            ev(0x0800, 0, 0, ctypes.c_ulong(n & 0xFFFFFFFF).value, 0)
        elif action == "zoom" and n:
            if not getattr(self, "_ctrl", False):
                u.keybd_event(0x11, 0, 0, 0)  # Ctrl 按住，縮放結束才放開：中途一直按放會一頓一頓
                self._ctrl = True
            n = max(-600, min(600, n))
            ev(0x0800, 0, 0, ctypes.c_ulong(n & 0xFFFFFFFF).value, 0)
        elif action == "zoomend" and getattr(self, "_ctrl", False):
            u.keybd_event(0x11, 0, 0x0002, 0)  # Ctrl 放開
            self._ctrl = False
        if action not in ("zoom", "zoomend") and getattr(self, "_ctrl", False):   # 保險：做別的動作前一定把 Ctrl 放開
            u.keybd_event(0x11, 0, 0x0002, 0)
            self._ctrl = False

    def nav(self, nx: float, ny: float, direction: str) -> str:
        """手勢控制（桌面模式）：在 (nx, ny) 底下的視窗按滑鼠側鍵的「上一頁／下一頁」（瀏覽器、檔案總管都認得）。
        游標在 JARVIS 自己的視窗上時不按（會離開介面），回傳 "self" 讓介面自己處理。"""
        if sys.platform != "win32" or direction not in ("back", "forward"):
            return ""
        import ctypes
        from ctypes import wintypes as w

        self.mouse(nx, ny)  # 移到位置，順便保險放開 Ctrl
        u = ctypes.WinDLL("user32")
        u.WindowFromPoint.argtypes, u.WindowFromPoint.restype = [w.POINT], w.HWND
        u.GetAncestor.argtypes, u.GetAncestor.restype = [w.HWND, w.UINT], w.HWND
        u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        pt, pid = w.POINT(), w.DWORD()
        u.GetCursorPos(ctypes.byref(pt))
        u.GetWindowThreadProcessId(u.GetAncestor(u.WindowFromPoint(pt), 2), ctypes.byref(pid))
        if pid.value == os.getpid():
            return "self"
        x = 1 if direction == "back" else 2  # XBUTTON1／XBUTTON2
        u.mouse_event(0x0080, 0, 0, x, 0)
        u.mouse_event(0x0100, 0, 0, x, 0)
        return "ok"

    def mcp_orb(self, on: bool, theme: str = "") -> None:
        """介面通知：有開「光球」的 MCP 接上了（on）或斷了。"""
        self._app.mcp_on, self._app.orb_theme = bool(on), theme
        self._app.orb_sync()

    def orb_state(self, state: str) -> None:
        o = self._app.orb
        if isinstance(o, WinOrb):
            o.state = str(state)[:10]
        elif o:
            try:
                o.evaluate_js(f"window.setState && setState({json.dumps(str(state)[:10])})")
            except Exception:  # noqa: BLE001
                pass


ORB, RING = 96, 132  # 右下角光球、操控中圓環的大小（邏輯像素）
ORB_HTML = r"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
html,body{margin:0;width:100%;height:100%;background:transparent;overflow:hidden;user-select:none;cursor:pointer}
canvas{position:absolute;inset:0;margin:auto}</style></head><body><canvas id="c"></canvas><script>
// JARVIS 光球：按住說話（跟 Alt+J 一樣），拖曳移動位置，點兩下或右鍵叫出 JARVIS 主視窗
const C=document.getElementById("c"),X=C.getContext("2d");let W=0,st="idle",th="__THEME__",amp=0;
function fit(){const d=devicePixelRatio||1;W=Math.min(innerWidth,innerHeight);C.style.width=C.style.height=W+"px";C.width=W*d;C.height=W*d;X.setTransform(d,0,0,d,0,0)}fit();addEventListener("resize",fit);
window.setState=(s)=>{st=s};window.setTheme=(t)=>{th=t};
const col=()=>st==="think"?[255,225,74]:th==="rbk"?[178,128,255]:[255,150,40];
function draw(t){t/=1000;const r=W/2,[R,G,B]=col();X.clearRect(0,0,W,W);
 const hold=st==="hold",want=hold?1:st==="speak"?.55+.35*Math.abs(Math.sin(t*9)):st==="listen"?.45:st==="think"?.4:.18+.08*Math.sin(t*1.6);amp+=(want-amp)*.15;
 const core=r*(.3+.07*amp),g=X.createRadialGradient(r,r,0,r,r,r*.98);
 g.addColorStop(0,"rgba(255,250,235,.95)");g.addColorStop(.18+.05*amp,`rgba(${R},${G},${B},.95)`);g.addColorStop(.42,`rgba(${R},${G},${B},${.28+.3*amp})`);g.addColorStop(1,`rgba(${R},${G},${B},0)`);
 X.fillStyle=g;X.beginPath();X.arc(r,r,r*.98,0,7);X.fill();
 X.strokeStyle=`rgba(${R},${G},${B},${.55+.4*amp})`;X.lineWidth=1.6;X.beginPath();X.arc(r,r,core+r*.2,0,7);X.stroke();
 if(st==="think"){X.lineWidth=2.4;X.strokeStyle=`rgba(${R},${G},${B},.95)`;X.beginPath();X.arc(r,r,core+r*.28,t*4,t*4+1.6);X.stroke()}
 if(hold){X.lineWidth=2;X.strokeStyle=`rgba(255,255,255,${.5+.4*Math.sin(t*10)})`;X.beginPath();X.arc(r,r,r*.86,0,7);X.stroke()}
 requestAnimationFrame(draw)}requestAnimationFrame(draw);
let down=null,drag=false;const api=()=>window.pywebview&&window.pywebview.api;
C.addEventListener("pointerdown",e=>{if(e.button!==0)return;C.setPointerCapture(e.pointerId);down=[e.screenX,e.screenY];drag=false;api()&&api().hold("down")});
C.addEventListener("pointermove",e=>{if(!down)return;const dx=e.screenX-down[0],dy=e.screenY-down[1];
 if(!drag&&dx*dx+dy*dy>64){drag=true;api()&&api().hold("cancel")}if(drag&&api())api().drag(dx,dy)});
C.addEventListener("pointerup",e=>{if(!down)return;down=null;if(api())drag?api().drag_end():api().hold("up")});
C.addEventListener("dblclick",()=>api()&&api().show_main());
C.addEventListener("contextmenu",e=>{e.preventDefault();api()&&api().show_main()});
</script></body></html>"""


class WinOrb:
    """Windows 的光球：原生的分層視窗，每個像素有自己的透明度（WebView2 在 Windows 上做不出真的透明，也剪不成圓形）。
    按住＝按住說話（跟 Alt+J 一樣），拖曳＝移動，點兩下或右鍵＝叫出 JARVIS 主視窗。畫面用 System.Drawing 畫，每秒約 30 張。
    操控這台電腦時（ring）畫成主畫面的圓環：離開主視窗時從那裡縮小飛過來，滑鼠移到中心變成「停止操控」按鈕。"""

    def __init__(self, app: "App", pos: list, theme: str) -> None:
        self.app, self.theme, self.state, self.amp = app, theme, "idle", 0.0
        self.form = self.timer = None
        self._down = self._drag = None
        self.ring = bool(app.ctl and app.ctl.enabled)
        self.hover = self._stop = self._shown = False
        self._t0 = 0.0  # 圓環從主視窗飛出來的時間
        try:
            sc = webview.screens[0]
            self.k = float(getattr(sc, "scale", 1) or 1)
        except Exception:  # noqa: BLE001
            self.k = 1.0
        self.S = int((RING if self.ring else ORB) * self.k)
        self.off = (RING - ORB) // 2 if self.ring else 0  # 存的位置是光球的左上角；圓環比較大，中心對齊
        self.x, self.y = int((pos[0] - self.off) * self.k), int((pos[1] - self.off) * self.k)
        self._ui(self._make)

    def _ui(self, fn) -> None:
        from System import Action

        self.app.window.native.Invoke(Action(fn))

    def _make(self) -> None:
        import ctypes

        import System.Windows.Forms as F
        from System.Drawing import Point, Size

        f = F.Form()
        f.FormBorderStyle = getattr(F.FormBorderStyle, "None")
        f.ShowInTaskbar, f.TopMost, f.StartPosition = False, True, F.FormStartPosition.Manual
        f.Location, f.Size = Point(self.x, self.y), Size(self.S, self.S)
        f.MouseDown += self._mdown
        f.MouseMove += self._mmove
        f.MouseUp += self._mup
        f.MouseDoubleClick += lambda s, e: None if self._stop else self._main()
        u = ctypes.windll.user32
        h = f.Handle.ToInt64()
        u.SetWindowLongW(h, -20, u.GetWindowLongW(h, -20) | 0x80000 | 0x80 | 0x08000000 | 0x8)  # LAYERED、TOOLWINDOW、NOACTIVATE、TOPMOST
        self.main = self.app.window.native.Handle.ToInt64()  # JARVIS 主視窗在最前面時光球先藏起來（主畫面已經看得到 JARVIS）
        self.form = f
        self._paint()
        u.ShowWindow(h, 4)  # 顯示但不搶焦點
        u.SetWindowPos(h, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # 放到最上層
        self.timer = F.Timer()
        self.timer.Interval = 33
        self.timer.Tick += lambda s, e: self._paint()
        self.timer.Start()

    # --- 滑鼠 ---
    def _bg(self, fn, *a) -> None:  # 叫主視窗做事要在別的執行緒：UI 執行緒等 evaluate_js 會卡住
        threading.Thread(target=fn, args=a, daemon=True).start()

    def _mdown(self, s, e) -> None:
        import System.Windows.Forms as F

        if e.Button == F.MouseButtons.Right:
            self._main()
            return
        p = F.Cursor.Position
        self._down, self._drag, self._stop = (p.X, p.Y, self.x, self.y), False, self.hover
        if self.app.ui_ready and not self._stop:
            self._bg(self.app._hotkey, "jarvis", "down")

    def _mmove(self, s, e) -> None:
        import System.Windows.Forms as F

        if not self._down:
            return
        p = F.Cursor.Position
        dx, dy = p.X - self._down[0], p.Y - self._down[1]
        if not self._drag and dx * dx + dy * dy > 64 * self.k * self.k:
            self._drag = True
            if self.app.ui_ready and not self._stop:
                self._bg(self.app._hotkey, "jarvis", "cancel")
        if self._drag:
            self.x, self.y = self._down[2] + dx, self._down[3] + dy

    def _mup(self, s, e) -> None:
        if not self._down:
            return
        self._down = None
        if self._drag:
            self.app.cfg["orb_pos"] = [int(self.x / self.k) + self.off, int(self.y / self.k) + self.off]
            save_config(self.app.cfg)
        elif self._stop:
            if self.hover:  # 在中心按下、也在中心放開才算
                self._bg(self.app.ctl.stop)
        elif self.app.ui_ready:
            self._bg(self.app._hotkey, "jarvis", "up")

    def _main(self) -> None:
        def go() -> None:
            w = self.app.window
            try:
                w.restore()
                w.show()
                w.on_top = True  # 拉到最前面再放開
                w.on_top = False
            except Exception:  # noqa: BLE001
                log.exception("show main failed")

        self._bg(go)

    # --- 畫 ---
    def _paint(self) -> None:
        import ctypes
        import math
        from ctypes import wintypes as w

        from System import Array, Single
        from System.Drawing import Bitmap, Color, Graphics, Pen
        from System.Drawing.Drawing2D import ColorBlend, GraphicsPath, PathGradientBrush, SmoothingMode
        from System.Drawing.Imaging import PixelFormat

        if not self.form:
            return
        u, gd = ctypes.windll.user32, ctypes.windll.gdi32
        u.GetForegroundWindow.restype = ctypes.c_void_p
        show = self._down is not None or (u.GetForegroundWindow() or 0) != self.main
        if not (show or self._shown):  # 藏著的時候不用畫
            return
        t, S, st = time.time(), self.S, self.state
        x, y = self.x, self.y
        if self.ring:
            if show and not self._shown:
                self._t0 = t
            x, y, S = self._fly(t, x, y, S)
        self._shown = show
        R, G, B = (255, 225, 74) if st == "think" else (178, 128, 255) if self.theme == "rbk" else (255, 150, 40)
        want = (1 if st == "hold" else .55 + .35 * abs(math.sin(t * 9)) if st == "speak" else .45 if st == "listen"
                else .4 if st == "think" else .18 + .08 * math.sin(t * 1.6))
        self.amp += (want - self.amp) * .15
        a, r = self.amp, S / 2
        bmp = Bitmap(S, S, PixelFormat.Format32bppArgb)
        g = Graphics.FromImage(bmp)
        g.SmoothingMode = SmoothingMode.AntiAlias
        g.Clear(Color.Transparent)
        if self.ring:
            self._paint_ring(g, S, t, (R, G, B))
        else:
            p = GraphicsPath()
            p.AddEllipse(0, 0, S, S)
            br = PathGradientBrush(p)
            cb = ColorBlend(4)  # 位置：0 是外圈、1 是中心
            cb.Colors = Array[Color]([Color.FromArgb(0, R, G, B), Color.FromArgb(int(255 * (.28 + .3 * a)), R, G, B),
                                      Color.FromArgb(242, R, G, B), Color.FromArgb(242, 255, 250, 235)])
            cb.Positions = Array[Single]([0.0, .58, .82 - .05 * a, 1.0])
            br.InterpolationColors = cb
            g.FillEllipse(br, 0, 0, S, S)
            core = r * (.3 + .07 * a)
            rr = core + r * .2
            g.DrawEllipse(Pen(Color.FromArgb(int(255 * min(1, .55 + .4 * a)), R, G, B), 1.6 * self.k), r - rr, r - rr, 2 * rr, 2 * rr)
            if st == "think":
                rr = core + r * .28
                g.DrawArc(Pen(Color.FromArgb(242, R, G, B), 2.4 * self.k), r - rr, r - rr, 2 * rr, 2 * rr, (t * 229) % 360, 92)
            if st == "hold":
                rr = r * .86
                g.DrawEllipse(Pen(Color.FromArgb(int(255 * (.5 + .4 * math.sin(t * 10))), 255, 255, 255), 2 * self.k), r - rr, r - rr, 2 * rr, 2 * rr)
        g.Dispose()
        gd.CreateCompatibleDC.restype = gd.SelectObject.restype = u.GetDC.restype = ctypes.c_void_p
        gd.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        gd.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gd.DeleteObject.argtypes = gd.DeleteDC.argtypes = [ctypes.c_void_p]
        u.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]

        class BF(ctypes.Structure):
            _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte), ("fmt", ctypes.c_ubyte)]

        u.UpdateLayeredWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(w.POINT), ctypes.POINTER(w.SIZE),
                                          ctypes.c_void_p, ctypes.POINTER(w.POINT), w.DWORD, ctypes.POINTER(BF), w.DWORD]
        hb = bmp.GetHbitmap(Color.FromArgb(0)).ToInt64()
        sdc = u.GetDC(None)
        mdc = gd.CreateCompatibleDC(sdc)
        old = gd.SelectObject(mdc, hb)
        u.UpdateLayeredWindow(self.form.Handle.ToInt64(), sdc, ctypes.byref(w.POINT(x, y)), ctypes.byref(w.SIZE(S, S)),
                              mdc, ctypes.byref(w.POINT(0, 0)), 0, ctypes.byref(BF(0, 0, 255 if show else 0, 1)), 2)
        gd.SelectObject(mdc, old)
        gd.DeleteObject(hb)
        gd.DeleteDC(mdc)
        u.ReleaseDC(None, sdc)
        bmp.Dispose()

    def _fly(self, t: float, x: int, y: int, S: int) -> tuple[int, int, int]:
        """圓環剛出現的半秒：從主視窗中間、主畫面圓環的大小，縮到右下角。"""
        m, p = self.app.window.native.Bounds, 1 - (1 - min(1.0, (t - self._t0) / .5)) ** 3
        if p >= 1 or m.X < -9999:  # 主視窗縮到最小時沒有位置可以飛
            return x, y, S
        S0 = int(200 * self.k)
        n = int(S0 + (S - S0) * p)
        cx = (m.X + m.Width / 2) * (1 - p) + (x + S / 2) * p
        cy = (m.Y + m.Height / 2) * (1 - p) + (y + S / 2) * p
        return int(cx - n / 2), int(cy - n / 2), n

    def _paint_ring(self, g, S: int, t: float, rgb: tuple) -> None:
        """跟主畫面的圓環（index.html 的 #hud，190 格的 SVG）同樣的半徑。JARVIS 正在動作時轉得比較快。"""
        import System.Windows.Forms as F
        from System import Array, Single
        from System.Drawing import Color, Font, FontStyle, GraphicsUnit, Pen, RectangleF, SolidBrush, StringAlignment, StringFormat
        from System.Drawing.Text import TextRenderingHint

        q, r = S / 190, S / 2
        c = F.Cursor.Position
        self.hover = S == self.S and (c.X - self.x - r) ** 2 + (c.Y - self.y - r) ** 2 <= (50 * q) ** 2
        self.form.Cursor = F.Cursors.Hand if self.hover else F.Cursors.Default
        spin = t * (150 if self.app.ctl.busy else 24)

        def disc(rad, col) -> None:
            b = SolidBrush(col)
            g.FillEllipse(b, r - rad * q, r - rad * q, 2 * rad * q, 2 * rad * q)
            b.Dispose()

        def arc(rad, wide, alpha, start=0.0, sweep=360.0, dash=None) -> None:
            pen = Pen(Color.FromArgb(int(255 * alpha), *rgb), max(1.0, wide * q))
            if dash:
                pen.DashPattern = Array[Single](dash)
            g.DrawArc(pen, r - rad * q, r - rad * q, 2 * rad * q, 2 * rad * q, start % 360, sweep)
            pen.Dispose()

        disc(92, Color.FromArgb(200, 8, 6, 4))  # 底色：後面是白色視窗也看得清楚，整個圓都按得到
        arc(88, 5, .55, dash=(.5, 1.34))
        for i in range(3):
            arc(76, 9, .75 + .25 * self.amp, spin + i * 120, 89)
        arc(69, 1.6, .9)
        for s0, sw in ((0, 40), (60, 7), (87, 64), (180, 40), (240, 7), (267, 64)):
            arc(63, 7, .55, -spin * 1.4 + s0, sw)
        disc(52, Color.FromArgb(255, 226, 58, 74) if self.hover else Color.FromArgb(255, *(int(v * (.16 + .3 * self.amp)) for v in rgb)))
        arc(52, 2.2, .9)
        if self.state == "hold":
            arc(90, 4, 1)
        font = Font("Microsoft JhengHei UI" if self.hover else "Bahnschrift", (19 if self.hover else 18) * q, FontStyle.Bold, GraphicsUnit.Pixel)
        fmt, white = StringFormat(), SolidBrush(Color.White)
        fmt.Alignment = fmt.LineAlignment = StringAlignment.Center
        g.TextRenderingHint = TextRenderingHint.AntiAlias
        g.DrawString("停止操控" if self.hover else "JARVIS", font, white, RectangleF(0, 0, S, S), fmt)
        for x in (font, fmt, white):
            x.Dispose()

    def close(self) -> None:
        def go() -> None:
            if self.timer:
                self.timer.Stop()
            if self.form:
                self.form.Close()
            self.form = None

        try:
            self._ui(go)
        except Exception:  # noqa: BLE001
            pass


class OrbApi:
    """光球視窗的 JavaScript 呼叫：按住說話、拖曳、叫出主視窗。"""

    def __init__(self, app: "App") -> None:
        self._app, self._o0 = app, None

    def hold(self, act: str) -> None:
        if self._app.ui_ready and act in ("down", "up", "cancel"):
            self._app._hotkey("jarvis", act)

    def drag(self, dx: float, dy: float) -> None:
        o = self._app.orb
        if not o:
            return
        if self._o0 is None:
            self._o0 = (o.x, o.y)
        o.move(int(self._o0[0] + dx), int(self._o0[1] + dy))

    def drag_end(self) -> None:
        o, self._o0 = self._app.orb, None
        if o:
            self._app.cfg["orb_pos"] = [o.x, o.y]
            save_config(self._app.cfg)

    def show_main(self) -> None:
        w = self._app.window
        try:
            w.restore()
            w.show()
            w.on_top = True  # 拉到最前面再放開
            w.on_top = False
        except Exception:  # noqa: BLE001
            log.exception("show main failed")


class Hotkeys:
    """全域按住說話（Windows）：在任何視窗按住 Alt+J（Jarvis）／Alt+K（Rebekah）講話，放開送出，按 Esc 取消。
    用低階鍵盤掛鉤，因為要知道「放開」，也要把 J／K 吃掉，不然會打進目前的視窗。
    只看這幾個鍵，其他按鍵原封不動放行，不記錄。"""

    KEYS = {0x4A: "jarvis", 0x4B: "rebekah"}
    ALT = (0x12, 0xA4, 0xA5)
    ESC, MASK = 0x1B, 0xE8  # MASK：沒有作用的鍵，讓前景視窗不會因為單獨放開 Alt 而跳到選單列

    def __init__(self, send, ready) -> None:
        self.send, self.ready = send, ready  # send(who, down|up|cancel)；ready()：JARVIS 介面載入了沒
        self.q: queue.Queue = queue.Queue()
        self.who = ""            # 正按著跟誰講
        self.eat: set[int] = set()  # 按下時吃掉的鍵，到放開為止都吃掉

    def start(self) -> None:
        if sys.platform == "win32":
            threading.Thread(target=self._worker, name="hotkey-send", daemon=True).start()
            threading.Thread(target=self._hook, name="hotkey-hook", daemon=True).start()

    def _end(self, act: str) -> None:
        who, self.who = self.who, ""
        if who:
            self.q.put((time.time(), who, act))

    def on_key(self, vk: int, down: bool, alt: bool, other_mod) -> bool:
        """回傳 True = 吃掉這個鍵。在掛鉤裡執行，只能做很快的事。"""
        if vk in self.eat:
            if not down:
                self.eat.discard(vk)
                if self.KEYS.get(vk) == self.who:
                    self._end("up")
            return True
        if self.who:
            if vk in self.ALT and not down:
                self._end("up")
            elif vk == self.ESC and down:
                self.eat.add(vk)
                self._end("cancel")
                return True
            return False
        if down and alt and vk in self.KEYS and not other_mod() and self.ready():
            self.who = self.KEYS[vk]
            self.eat.add(vk)
            self.q.put((time.time(), self.who, "down"))
            return True
        return False

    def _worker(self) -> None:
        import ctypes

        u = ctypes.windll.user32
        while True:
            try:
                t, who, act = self.q.get(timeout=0.5)
            except queue.Empty:
                # 保險：鎖定畫面或 UAC 時收不到放開
                if self.who and not u.GetAsyncKeyState(0x12) & 0x8000:
                    self.eat.clear()
                    self._end("up")
                continue
            if act == "down":
                u.keybd_event(self.MASK, 0, 0, 0)
                u.keybd_event(self.MASK, 0, 2, 0)
                if time.time() - t > 2:  # 介面卡住很久才輪到：不要突然開始收音
                    continue
            try:
                self.send(who, act)
            except Exception:  # noqa: BLE001
                log.exception("快捷鍵送到介面失敗")

    def _hook(self) -> None:
        import ctypes
        from ctypes import wintypes as w

        class KB(ctypes.Structure):
            _fields_ = [("vk", w.DWORD), ("scan", w.DWORD), ("flags", w.DWORD), ("time", w.DWORD), ("extra", ctypes.c_size_t)]

        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        proto = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, w.WPARAM, w.LPARAM)
        u.SetWindowsHookExW.argtypes = [ctypes.c_int, proto, w.HINSTANCE, w.DWORD]
        u.SetWindowsHookExW.restype = w.HHOOK
        u.CallNextHookEx.argtypes = [w.HHOOK, ctypes.c_int, w.WPARAM, w.LPARAM]
        u.CallNextHookEx.restype = ctypes.c_ssize_t
        u.UnhookWindowsHookEx.argtypes = [w.HHOOK]
        u.SetTimer.argtypes = [w.HWND, ctypes.c_size_t, w.UINT, ctypes.c_void_p]
        u.SetTimer.restype = ctypes.c_size_t
        k.GetModuleHandleW.argtypes, k.GetModuleHandleW.restype = [w.LPCWSTR], w.HMODULE

        def other_mod() -> bool:  # Ctrl、Shift、Win 也按著就不算（AltGr = Ctrl+Alt）
            return any(u.GetAsyncKeyState(v) & 0x8000 for v in (0x11, 0x10, 0x5B, 0x5C))

        def proc(code: int, wp: int, lp: int) -> int:
            try:
                if code == 0:
                    e = KB.from_address(lp)
                    if self.on_key(e.vk, wp in (0x100, 0x104), bool(e.flags & 0x20), other_mod):
                        return 1
            except Exception:  # noqa: BLE001
                log.exception("快捷鍵處理失敗")
            return u.CallNextHookEx(None, code, wp, lp)

        cb = proto(proc)  # 要一直留著參考，不然會被回收
        hook = u.SetWindowsHookExW(13, cb, k.GetModuleHandleW(None), 0)
        if not hook:
            log.error("全域快捷鍵裝不起來（錯誤 %s）", ctypes.get_last_error())
            return
        log.info("全域快捷鍵：按住 Alt+J（Jarvis）／Alt+K（Rebekah）講話")
        u.SetTimer(None, 0, 60000, None)
        msg = w.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0113 and not self.who and not self.eat:  # 每分鐘重裝：Windows 會默默移除回應太慢的掛鉤
                new = u.SetWindowsHookExW(13, cb, k.GetModuleHandleW(None), 0)
                if new:
                    u.UnhookWindowsHookEx(hook)
                    hook = new


class App:
    def __init__(self) -> None:
        self.cfg = load_config()
        self.tunnel: Tunnel | None = None
        self.relay: Relay | None = None
        self.mobile: MobileRelay | None = None
        self.media = False  # macOS：這次執行可以讓網頁用相機／麥克風（mac_media() 決定）
        self._gen = 0  # 每次重新連線 +1，舊的背景檢查看到就自己結束
        self.window: webview.Window | None = None
        self.ui_url = ""
        self.full = False  # 現在是不是全螢幕
        self.ui_ready = False  # 介面載入好了：全域快捷鍵才作用
        self.orb: webview.Window | None = None  # MCP 開著時螢幕右下角的光球
        self.yt_srv: ThreadingHTTPServer | None = None
        self.ctl: Helper | None = None  # 操控這台電腦
        self.mcp_on, self.orb_theme = False, ""  # 右下角：操控中＝圓環，不然有開光球的 MCP＝光球
        self.yt_win: webview.Window | None = None  # Google 登入視窗

    # --- 經由 Api 給網頁呼叫 ---
    def connect(self, cfg: dict) -> None:
        log.info("CONNECT pressed")
        self.cfg = {**DEFAULTS, **self.cfg, **cfg}
        save_config(self.cfg)
        threading.Thread(target=self._connect, daemon=True).start()

    def open_settings(self) -> None:
        self._gen += 1
        self.ui_ready = False
        self._close_tunnel()
        self.window.load_html(settings_html(self.cfg))

    # --- 內部 ---
    def _close_tunnel(self) -> None:
        if self.tunnel:
            self.tunnel.stop()
            self.tunnel = None
        if self.relay:
            self.relay.stop()
            self.relay = None
        if self.mobile:
            self.mobile.stop()
            self.mobile = None

    def _start_relay(self, base: str = "") -> None:
        if Relay.specs(self.cfg) and Relay.target(self.cfg) and not self.relay:
            self.relay = Relay(self.cfg)
            self.relay.start()
        if base and MobileRelay.port(self.cfg) and Relay.target(self.cfg) and not self.mobile:
            self.mobile = MobileRelay(self.cfg, base)
            self.mobile.start()

    def _on_tunnel_state(self, state: str, detail: str) -> None:
        try:
            self.window.evaluate_js(f"window.__jdState && window.__jdState({json.dumps(state)}, {json.dumps(detail)})")
        except Exception:  # noqa: BLE001
            pass

    def _connect(self) -> None:
        log.info("connect: mode=%s ready=%s", self.cfg.get("mode"), config_ready(self.cfg))
        try:
            self._connect_inner()
        except Exception:  # noqa: BLE001
            tb = traceback.format_exc()
            log.error("connect failed\n%s", tb)
            try:
                self.window.load_html(error_html(tb))
            except Exception:  # noqa: BLE001
                log.exception("顯示錯誤頁也失敗")

    def _connect_inner(self) -> None:
        if not config_ready(self.cfg):
            self.window.load_html(settings_html(self.cfg))
            return
        self._close_tunnel()
        self.window.load_html(status_html("連線到 JARVIS…"))
        try:
            if self.cfg["mode"] == "direct":
                base = find_jarvis(self.cfg["direct_url"], self.cfg["token"])
            else:
                self.tunnel = Tunnel(self.cfg, self._on_tunnel_state)
                self.tunnel.start()
                base = f"http://127.0.0.1:{self.tunnel.local_port}"
                check_jarvis(base, self.cfg["token"])
        except Exception as e:  # noqa: BLE001
            self._close_tunnel()
            self.window.load_html(settings_html(self.cfg, str(e)))
            return
        self.ui_url = f"{base}/ui?token={self.cfg['token']}"
        if self.media:
            mac_media_pref(self.window)
        self.window.load_url(self.ui_url)
        self._start_relay(base)
        if self.cfg["mode"] == "direct":
            self._gen += 1
            threading.Thread(target=self._watch_direct, args=(base, self._gen), daemon=True).start()

    def _watch_direct(self, base: str, gen: int) -> None:
        """直接模式：連續 30 秒連不到目前這台，就重新找（JARVIS 可能換到別台跑了）。"""
        import urllib.request

        fails = 0
        while gen == self._gen:
            time.sleep(10)
            if gen != self._gen:
                return
            try:
                urllib.request.urlopen(f"{base}/health", timeout=5).read()
                if fails:
                    self._on_tunnel_state("connected", "")
                fails = 0
                continue
            except Exception:  # noqa: BLE001
                fails += 1
            self._on_tunnel_state("reconnecting", "連不到 JARVIS，等它回來或換到別台…")
            if fails < 3:
                continue
            try:
                new = find_jarvis(self.cfg["direct_url"], self.cfg["token"])
            except Exception:  # noqa: BLE001
                continue
            if gen != self._gen:
                return
            base, fails = new, 0
            self.ui_url = f"{new}/ui?token={self.cfg['token']}"
            self.window.load_url(self.ui_url)

    def _on_loaded(self) -> None:
        try:
            url = self.window.get_current_url() or ""
            log.info("loaded: %s", url.split("?")[0][:120])
            self.ui_ready = bool(self.ui_url and "/ui" in url)
            if self.ui_ready:
                self.window.evaluate_js(INJECT_JS)
        except Exception:  # noqa: BLE001
            log.exception("loaded handler failed")

    def orb_sync(self) -> None:
        ring = bool(self.ctl and self.ctl.enabled)
        if isinstance(self.orb, WinOrb) and self.orb.ring != ring or not (ring or self.mcp_on):
            self.orb_hide()
        if ring or self.mcp_on:
            self.orb_show(self.orb_theme)

    def orb_show(self, theme: str = "") -> None:
        if isinstance(self.orb, WinOrb):
            self.orb.theme = "rbk" if theme == "rbk" else ""
            return
        if self.orb:
            try:
                self.orb.evaluate_js(f"setTheme({json.dumps(theme)})")
                self.orb.show()
                return
            except Exception:  # noqa: BLE001
                self.orb = None
        pos = self.cfg.get("orb_pos")
        if not (isinstance(pos, list) and len(pos) == 2):
            try:
                sc = webview.screens[0]
                pos = [sc.x + sc.width - ORB - 36, sc.y + sc.height - ORB - 80]  # 右下角，讓開工作列；換成比較大的圓環時也不會貼到邊
            except Exception:  # noqa: BLE001
                pos = [None, None]
        if sys.platform == "win32" and pos[0] is not None:
            try:
                self.orb = WinOrb(self, pos, "rbk" if theme == "rbk" else "")
                log.info("orb shown (native)")
                return
            except Exception:  # noqa: BLE001
                log.exception("native orb failed, using web orb")
                self.orb = None
        self.orb = webview.create_window(
            "JARVIS orb", html=ORB_HTML.replace("__THEME__", "rbk" if theme == "rbk" else ""), js_api=OrbApi(self),
            width=ORB, height=ORB, x=pos[0], y=pos[1], min_size=(ORB, ORB), resizable=False, frameless=True, easy_drag=False,
            shadow=False, focus=False, on_top=True, transparent=True, background_color="#000000")
        log.info("orb shown")

    def orb_hide(self) -> None:
        if isinstance(self.orb, WinOrb):
            self.orb.close()
            self.orb = None
            log.info("orb hidden")
        if self.orb:
            try:
                self.orb.destroy()
            except Exception:  # noqa: BLE001
                pass
            self.orb = None
            log.info("orb hidden")

    def control(self) -> dict:
        if sys.platform != "win32":
            return {"on": False, "msg": "只有 Windows 能用"}
        self.ctl = self.ctl or Helper(self)
        msg = self.ctl.stop() if self.ctl.enabled else self.ctl.start()
        return {"on": self.ctl.enabled, "msg": msg}

    def ctl_changed(self) -> None:
        """開始或停止操控：換右下角的圓環，讓介面的按鈕跟著亮或暗。"""
        self.orb_sync()
        if self.ui_ready:
            try:
                self.window.evaluate_js(f"window.ctlState && ctlState({json.dumps(self.ctl.enabled)})")
            except Exception:  # noqa: BLE001
                log.exception("ctl state failed")

    def ctl_close(self) -> None:
        if self.ctl and self.ctl.enabled:
            self.ctl.enabled = False
            self.ctl.register(False)  # 程式要結束了：在這裡等它登記完

    def yt_port(self) -> int:
        if not self.yt_srv:
            self.yt_srv = ThreadingHTTPServer(("127.0.0.1", 0), YtPage)
            threading.Thread(target=self.yt_srv.serve_forever, daemon=True).start()
        return self.yt_srv.server_port

    def yt_login(self) -> None:
        """登入 Google：獨立視窗而且不給 js_api，外面的網頁才碰不到滑鼠控制和連線設定。登入狀態留在共用的瀏覽器資料夾。"""
        self.yt_close()
        self.yt_win = webview.create_window("登入 YouTube", YT_LOGIN, width=1000, height=760)

    def yt_home(self) -> str:
        """在看不到的視窗打開首頁，讀完就關。登入狀態在共用的瀏覽器資料夾，這裡不碰 cookie。"""
        done = threading.Event()
        win = webview.create_window("YouTube", "https://www.youtube.com/", hidden=True)
        win.events.loaded += done.set
        try:
            return (done.wait(20) and win.evaluate_js("JSON.stringify(window.ytInitialData || {})")) or ""
        except Exception:  # noqa: BLE001
            log.exception("youtube home failed")
            return ""
        finally:
            win.destroy()

    def yt_close(self) -> None:
        win, self.yt_win = self.yt_win, None
        if win and win in webview.windows:  # 主人自己關掉的就不用再關
            win.destroy()

    def _hotkey(self, who: str, act: str) -> None:
        self.window.evaluate_js(f"window.pttGlobal && void window.pttGlobal({json.dumps(who)}, {json.dumps(act)})")

    def run(self) -> None:
        Hotkeys(self._hotkey, lambda: self.ui_ready).start()
        ready = config_ready(self.cfg)
        self.media = mac_media()
        # 第一個畫面在開視窗前就決定好：還沒設定過就直接是設定頁，不靠背景執行緒去換
        first = status_html("連線到 JARVIS…") if ready else settings_html(self.cfg)
        self.window = webview.create_window(
            APP, html=first, js_api=Api(self), width=1500, height=920,
            min_size=(1000, 640), background_color="#04060c", text_select=True,
        )
        self.window.events.loaded += self._on_loaded
        self.window.events.closed += self._close_tunnel
        self.window.events.closed += self.orb_hide
        self.window.events.closed += self.ctl_close
        self.window.events.closed += self.yt_close  # 不然登入視窗還開著，程式就不會結束
        atexit.register(self._close_tunnel)
        opts: dict = {}
        ico = icon_path()
        if ico:
            opts["icon"] = ico
            if sys.platform == "win32":  # 不設的話，工作列會把它跟其他 Python 程式併在一起、用 Python 的圖示
                try:
                    import ctypes

                    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("JARVIS.Desktop")
                except Exception:  # noqa: BLE001
                    log.exception("set app id failed")
        debug = os.environ.get("JARVIS_DEBUG") == "1"  # 設成 1 會開開發者工具
        log.info("start: ready=%s debug=%s pywebview=%s", ready, debug, getattr(webview, "__version__", "?"))
        if ready:
            webview.start(self._connect, private_mode=False, debug=debug, **opts)
        else:
            webview.start(private_mode=False, debug=debug, **opts)


def find_jarvis(urls: str, token: str) -> str:
    """直接模式：依序試每個網址，回傳第一個有 JARVIS 在跑的。"""
    errors = []
    for u in [x.strip().rstrip("/") for x in urls.split(",") if x.strip()]:
        if "://" not in u:
            u = "http://" + u
        try:
            check_jarvis(u, token)
            return u
        except Exception as e:  # noqa: BLE001
            errors.append(f"{u}：{e}")
    hint = ("\n\n確認：① 電腦的 NetBird 已連線 ② server 上 JARVIS 有在跑，且 .env 設了 UI_BIND=netbird "
            "③ 實驗室的 NetBird 規則允許連到這個 port（不行的話改用 SSH 通道）")
    raise RuntimeError("\n\n".join(errors) + hint)


def check_jarvis(base: str, token: str) -> None:
    """確認那頭真的是 JARVIS、token 也對，錯了給看得懂的訊息。"""
    import urllib.error
    import urllib.request

    try:
        urllib.request.urlopen(f"{base}/health", timeout=8).read()
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"JARVIS 沒有回應（{e}）") from e
    req = urllib.request.Request(f"{base}/api/state", headers={"Cookie": f"jarvis_ui={token}"})
    try:
        urllib.request.urlopen(req, timeout=8).read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise RuntimeError("UI token 不對，或 JARVIS 的 .env 沒有設 UI_TOKEN。") from e
        raise


def setup_logging() -> None:
    path = config_path().parent / "app.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(threadName)s %(message)s",
        # pythonw／打包成 exe 時沒有終端機（sys.stderr 是 None），只寫檔案
        handlers=[logging.FileHandler(path, encoding="utf-8")] + ([logging.StreamHandler()] if sys.stderr else []),
    )
    # 沒被接住的例外（包含背景執行緒）也寫進 log：用 pythonw / exe 執行時沒有主控台可以看
    sys.excepthook = lambda t, v, tb: log.critical("uncaught", exc_info=(t, v, tb))
    threading.excepthook = lambda a: log.critical("uncaught in thread %s", a.thread, exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


# ---- 操控這台電腦（原本的 home_helper.py／JARVIS Control） ----
# - 預設關閉：主人在介面齒輪按「操控這台電腦」才開始，重開 JARVIS 又是關的。開著的時候右下角一定有圓環。
#   滑鼠移到圓環中心按「停止操控」、再按一次齒輪那顆、關 JARVIS、Ctrl+Alt+Shift+F12、或把滑鼠甩到螢幕左上角，都會立刻停止。
# - 只開在這台電腦的 Tailscale 位址，只接受 mypc（JARVIS）來的連線，每個要求都要帶 token。
# - 瀏覽器用 JARVIS 專用的 Chrome 設定檔（不碰主人平常的 Chrome 和已登入的網站）。沒有指令就閒著。
# - 送出表單／登入／密碼欄／付款／刪除這類動作，回傳 needs_confirm，由 JARVIS 跳確認卡問主人。
# 需要：pip install playwright pyautogui pillow（install_home_helper.bat；用電腦上的 Chrome）
APPDIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "JarvisDesktop"
CFG_PATH = APPDIR / "helper.json"
PROFILE = Path(os.environ.get("LOCALAPPDATA", str(APPDIR))) / "JarvisDesktop" / "chrome-profile"
CDP_PORT = 9223
# allow：只接受這些位址來的連線。第一次開始操控之後，到 %APPDATA%\JarvisDesktop\helper.json 填 JARVIS 那台的 Tailscale／NetBird IP
CTL_DEFAULTS = {"port": 8790, "allow": [], "max_chars": 1500}
SENSITIVE = re.compile(
    r"登入|登錄|登出|註冊|付款|支付|購買|結帳|下單|訂購|刪除|移除|送出|提交|寄出|轉帳|匯款|確認|授權|訂閱|"
    r"log ?in|log ?out|sign ?(in|up|out)|pay|buy|checkout|order|purchase|delete|remove|submit|send|transfer|confirm|authori[sz]e|subscribe",
    re.I)
ELEMENTS_JS = r"""([find, maxEl]) => {
  const vis = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const kw = (find || '').toLowerCase().split(/[\s,，]+/).filter(Boolean);
  document.querySelectorAll('[data-jref]').forEach((e) => e.removeAttribute('data-jref'));
  const out = []; let n = 0;
  for (const e of document.querySelectorAll('a[href],button,input:not([type=hidden]),textarea,select,[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[contenteditable=true]')) {
    if (!vis(e)) continue;
    n++; e.setAttribute('data-jref', n);
    const tag = e.tagName.toLowerCase(), ty = (e.type || '').toLowerCase(), role = e.getAttribute('role');
    const kind = ty === 'password' ? '密碼欄' : tag === 'a' || role === 'link' ? '連結' : tag === 'select' ? '選單' : ty === 'checkbox' || role === 'checkbox' ? '勾選'
      : tag === 'button' || role === 'button' || ty === 'submit' || ty === 'button' ? '按鈕' : '輸入框';
    const t = ((ty !== 'password' && (e.innerText || e.value)) || e.getAttribute('aria-label') || e.placeholder || e.title || e.name || '').trim().replace(/\s+/g, ' ').slice(0, 50);
    out.push([n, `[${n}] ${kind} ${t}`, t.toLowerCase()]);
  }
  let pick = kw.length ? out.filter((x) => kw.some((k) => x[2].includes(k))) : out;
  if (!pick.length) pick = out.slice(0, 15);   // 關鍵字沒對到任何元素：給前 15 個
  return { title: document.title, url: location.href, elements: pick.slice(0, maxEl).map((x) => x[1]), total: n, text: document.body ? document.body.innerText : '' };
}"""
INFO_JS = r"""(e) => { const ty = (e.type || '').toLowerCase(), f = e.form || e.closest('form');
  return { t: (e.innerText || (ty !== 'password' && e.value) || e.getAttribute('aria-label') || e.title || '').trim().slice(0, 80), ty,
    pw: ty === 'password', form: !!f && ((f.getAttribute('method') || 'get').toLowerCase() === 'post' || !!f.querySelector('input[type=password]')), formpw: !!(f && f.querySelector('input[type=password]')),
    submit: !!f && (ty === 'submit' || ty === 'image') }; }   // <button> 預設 type 是 submit，但不在表單裡就不會送出"""


def load_cfg() -> dict:
    APPDIR.mkdir(parents=True, exist_ok=True)
    try:
        cfg = {**CTL_DEFAULTS, **json.loads(CFG_PATH.read_text("utf-8"))}
    except Exception:  # noqa: BLE001
        cfg = dict(CTL_DEFAULTS)
    if not cfg.get("token"):
        cfg["token"] = secrets.token_urlsafe(32)
        CFG_PATH.write_text(json.dumps(cfg, indent=2), "utf-8")
    return cfg


def tailscale_ip() -> str:
    for exe in ("tailscale", r"C:\Program Files\Tailscale\tailscale.exe"):
        try:
            out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=5,
                                 creationflags=0x08000000).stdout.strip().split()
            if out and out[0].startswith("100."):
                return out[0]
        except Exception:  # noqa: BLE001
            pass
    for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
        ip = info[4][0]
        a, b = ip.split(".")[:2]
        if a == "100" and 64 <= int(b) < 128:
            return ip
    return ""


def focus_text(text: str, find: str, limit: int) -> str:
    """只留和關鍵字有關的行（前後各 2 行）；沒給關鍵字就取開頭。"""
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    kws = [k.lower() for k in re.split(r"[\s,，]+", find or "") if k]
    if kws:
        keep = set()
        for i, ln in enumerate(lines):
            if any(k in ln.lower() for k in kws):
                keep.update(range(max(0, i - 2), min(len(lines), i + 3)))
        lines = [lines[i] for i in sorted(keep)] or ["（頁面上找不到這些關鍵字）"]
    out = "\n".join(lines)
    return out[:limit] + ("…" if len(out) > limit else "")


class NeedConfirm(Exception):
    pass


class Worker:
    """所有瀏覽器／滑鼠鍵盤動作都在這一條執行緒裡做（playwright 不能跨執行緒用）。"""

    def __init__(self, app: "Helper") -> None:
        self.app, self.q = app, queue.Queue()
        self.pw = self.browser = self.page = None
        self.chrome = None
        self.shot_scale = 1.0
        threading.Thread(target=self._loop, daemon=True).start()

    def call(self, req: dict, timeout: float = 60) -> dict:
        box: dict = {}
        ev = threading.Event()
        self.q.put((req, box, ev))
        if not ev.wait(timeout):
            return {"error": "逾時"}
        return box["r"]

    def _loop(self) -> None:
        while True:
            req, box, ev = self.q.get()
            try:
                if req.get("action") == "_close":
                    self._close(); box["r"] = {"ok": True}
                elif not self.app.enabled:
                    box["r"] = {"error": "主人沒有開啟操控（小程式在關閉狀態）"}
                else:
                    try:
                        box["r"] = self.do(req)
                    except Exception as e:  # noqa: BLE001  主人把 Chrome 視窗關掉了：重連一次再試
                        if "Closed" not in type(e).__name__ and "closed" not in str(e):
                            raise
                        self._close()
                        box["r"] = self.do(req)
            except NeedConfirm as e:
                box["r"] = {"needs_confirm": str(e)}
            except Exception as e:  # noqa: BLE001
                box["r"] = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
            ev.set()

    # --- 瀏覽器 ---
    def _chrome_path(self) -> str:
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
            p = Path(base or "") / "Google" / "Chrome" / "Application" / "chrome.exe"
            if base and p.exists():
                return str(p)
        raise RuntimeError("找不到 Chrome")

    def _profile_dir(self, name: str) -> str:
        """設定檔顯示名稱（例如 Work）→ 資料夾名稱（例如 Profile 3）。只讀 Local State 裡的名稱。"""
        st = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data" / "Local State"
        try:
            cache = json.loads(st.read_text("utf-8"))["profile"]["info_cache"]
        except Exception:  # noqa: BLE001
            raise RuntimeError("讀不到 Chrome 的設定檔清單")
        for d, info in cache.items():
            if name.lower() in (d.lower(), str(info.get("name", "")).lower()):
                return d
        for d, info in cache.items():
            if name.lower() in str(info.get("name", "")).lower():
                return d
        raise RuntimeError("找不到這個設定檔，可用的：" + "、".join(str(i.get("name", d)) for d, i in cache.items()))

    def _page(self):
        if self.browser and self.browser.is_connected():
            pages = [p for c in self.browser.contexts for p in c.pages if not p.is_closed()]
            if self.page and not self.page.is_closed():
                return self.page
            if pages:
                self.page = pages[-1]
                return self.page
        if not self.pw:
            from playwright.sync_api import sync_playwright
            self.pw = sync_playwright().start()
        try:
            self.browser = self.pw.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}", timeout=1500)
        except Exception:  # noqa: BLE001
            PROFILE.mkdir(parents=True, exist_ok=True)
            self.chrome = subprocess.Popen([self._chrome_path(), f"--remote-debugging-port={CDP_PORT}", "--remote-debugging-address=127.0.0.1",
                                            f"--user-data-dir={PROFILE}", "--no-first-run", "--no-default-browser-check", "about:blank"])
            for _ in range(30):
                time.sleep(0.5)
                try:
                    self.browser = self.pw.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}", timeout=1500)
                    break
                except Exception:  # noqa: BLE001
                    pass
            else:
                raise RuntimeError("Chrome 開不起來")
        ctx = self.browser.contexts[0] if self.browser.contexts else self.browser.new_context()
        self.page = ctx.pages[-1] if ctx.pages else ctx.new_page()
        return self.page

    def _close(self) -> None:
        try:
            if self.pw:
                self.pw.stop()
        except Exception:  # noqa: BLE001
            pass
        self.pw = self.browser = self.page = None

    def _read(self, page, find: str, limit: int) -> dict:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=8000)
        except Exception:  # noqa: BLE001
            pass
        d = page.evaluate(ELEMENTS_JS, [find, 40 if not find else 25])
        text = focus_text(d.pop("text"), find, limit)
        d["text"] = text
        if d["total"] > len(d["elements"]):
            d["more"] = f"共 {d['total']} 個可操作元素，只列出 {len(d['elements'])} 個（用 find 篩選）"
        return d

    def _el(self, page, ref):
        loc = page.locator(f'[data-jref="{int(ref)}"]')
        if not loc.count():
            raise RuntimeError("找不到這個編號，先 read 一次拿新的編號")
        return loc.first

    def _shot(self, img, width: int) -> dict:
        from PIL import Image
        if not isinstance(img, Image.Image):
            img = Image.open(io.BytesIO(img))
        width = max(200, min(int(width or 800), 1280))
        self.shot_scale = img.width / width if img.width > width else 1.0
        if img.width > width:
            img = img.resize((width, int(img.height * width / img.width)))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=50, optimize=True)
        return {"image": base64.b64encode(buf.getvalue()).decode(), "size": [img.width, img.height]}

    def do(self, r: dict) -> dict:
        a, ok = r.get("action"), bool(r.get("confirmed"))
        limit = max(200, min(int(r.get("max_chars") or self.app.cfg["max_chars"]), 4000))
        if a == "open_url":
            url = str(r.get("url") or "")
            if not re.match(r"^https?://", url, re.I):
                raise RuntimeError("只能開 http/https 網址")
            page = self._page()
            if r.get("new_tab"):
                page = self.page = page.context.new_page()
            page.goto(url, timeout=30000)
            page.bring_to_front()
            return self._read(page, str(r.get("find") or ""), limit)
        if a == "chrome_open":  # 用主人自己的 Chrome（指定設定檔）開網址；沒有除錯連線，之後用截圖和滑鼠鍵盤
            url = str(r.get("url") or "")
            if not re.match(r"^https?://", url, re.I):
                url = "https://" + url if re.fullmatch(r"[\w.-]+\.[a-z]{2,}(/\S*)?", url, re.I) else ""
            if not url:
                raise RuntimeError("只能開 http/https 網址")
            args = [self._chrome_path()]
            prof = str(r.get("profile") or "").strip()
            if prof:
                args.append(f"--profile-directory={self._profile_dir(prof)}")
            subprocess.Popen(args + [url])
            return {"ok": True, "note": "已在主人的 Chrome 開啟；要看畫面用 screenshot scope=screen"}
        if a == "read":
            return self._read(self._page(), str(r.get("find") or ""), limit)
        if a in ("click", "type", "select"):
            page = self._page()
            el = self._el(page, r.get("ref"))
            info = el.evaluate(INFO_JS)
            if a == "click":
                if not ok and (info["submit"] and info["form"] or SENSITIVE.search(info["t"] or "")):
                    raise NeedConfirm(f"要在網頁上按「{info['t'] or '（無文字）'}」（可能送出資料、登入、付款或刪除）")
                el.click(timeout=8000)
            elif a == "select":
                el.select_option(label=str(r.get("text") or ""), timeout=8000)
            else:
                enter = bool(r.get("enter"))
                if not ok and info["pw"]:
                    raise NeedConfirm("要在密碼欄輸入文字")
                if not ok and enter and info["form"]:
                    raise NeedConfirm(f"要輸入後按 Enter 送出表單（欄位「{info['t'] or '輸入框'}」）")
                el.fill(str(r.get("text") or ""), timeout=8000)
                if enter:
                    el.press("Enter")
            time.sleep(0.8)
            return self._read(page, str(r.get("find") or ""), limit)
        if a == "screenshot":
            if r.get("scope") == "screen":
                import pyautogui
                return self._shot(pyautogui.screenshot(), r.get("width"))
            return self._shot(self._page().screenshot(type="jpeg", quality=60), r.get("width"))
        if a == "tabs":
            page = self._page()
            pages = [p for p in page.context.pages if not p.is_closed()]
            if r.get("ref") is not None:
                self.page = pages[int(r["ref"])]
                self.page.bring_to_front()
                return self._read(self.page, str(r.get("find") or ""), limit)
            return {"tabs": [f"[{i}] {p.title()[:60]} {p.url[:80]}" for i, p in enumerate(pages)]}
        # --- 桌面 ---
        import pyautogui
        pyautogui.FAILSAFE = True
        if a == "open_app":
            name = str(r.get("name") or "")
            if not re.fullmatch(r"[\w .+-]{1,40}", name):
                raise RuntimeError("只能給程式名稱，不能給路徑")
            if not ok and r.get("sensitive"):
                raise NeedConfirm(f"要開啟程式 {name}")
            try:
                os.startfile(name)
            except OSError:
                os.startfile(name + ".exe")
            return {"ok": True}
        if not ok and r.get("sensitive"):
            raise NeedConfirm(str(r.get("why") or "這個桌面操作可能有風險"))
        if a == "mouse":
            x, y = r.get("x"), r.get("y")
            if x is not None:
                x, y = int(int(x) * self.shot_scale), int(int(y) * self.shot_scale)  # 座標用最後一張截圖的比例
            if r.get("scroll"):
                pyautogui.scroll(int(r["scroll"]), x, y)
            elif r.get("move_only"):
                pyautogui.moveTo(x, y, duration=0.2)
            else:
                pyautogui.click(x, y, clicks=int(r.get("clicks") or 1), button=str(r.get("button") or "left"))
            return {"ok": True}
        if a == "key":
            keys = [k.strip().lower() for k in str(r.get("keys") or "").split("+") if k.strip()]
            if not keys or not all(k in pyautogui.KEYBOARD_KEYS for k in keys):
                raise RuntimeError("按鍵名稱不對，例如 ctrl+l、enter、alt+tab")
            pyautogui.hotkey(*keys)
            return {"ok": True}
        if a == "type_text":
            text = str(r.get("text") or "")
            self.app.clip(text)   # 一律經剪貼簿貼上：中文輸入法不會把英文吃掉
            time.sleep(0.3)
            pyautogui.hotkey("ctrl", "v")
            return {"ok": True}
        raise RuntimeError(f"不認識的動作 {a}")


class Helper:
    """操控的開關和連線。沒有自己的視窗：開著的時候右下角是 JARVIS 圓環（WinOrb）。"""

    def __init__(self, app: App) -> None:
        self.app, self.cfg = app, load_cfg()
        self.enabled = self.busy = False
        self.ip = ""
        self.srv: ThreadingHTTPServer | None = None
        self.worker = Worker(self)
        threading.Thread(target=self._hotkey, daemon=True).start()

    def clip(self, text: str) -> None:
        from System import Action
        from System.Windows.Forms import Clipboard

        self.app.window.native.Invoke(Action(lambda: Clipboard.SetText(text) if text else Clipboard.Clear()))

    def register(self, on: bool) -> str:
        """向 JARVIS 登記（或取消）這台的位址和 token。"""
        body = json.dumps({"url": f"http://{self.ip}:{self.cfg['port']}", "token": self.cfg["token"]} if on else {"off": True}).encode()
        try:
            req = urllib.request.Request(f"{self.app.ui_url.split('/ui?')[0]}/api/home_helper?token={self.app.cfg.get('token', '')}", body, {"content-type": "application/json"})
            urllib.request.urlopen(req, timeout=5).read()
            return ""
        except Exception:  # noqa: BLE001
            return "連不到 JARVIS，沒有開始操控"

    def start(self) -> str:
        """開始操控；沒開成就回傳原因。"""
        if not all(importlib.util.find_spec(m) for m in ("playwright", "pyautogui", "PIL")):
            return "還缺套件：先執行一次 install_home_helper.bat，再重開 JARVIS"
        self.ip = tailscale_ip()
        if not self.ip:
            return "找不到 Tailscale 位址，先開 Tailscale"
        try:
            self.srv = ThreadingHTTPServer((self.ip, int(self.cfg["port"])), make_handler(self))
        except OSError as e:
            return f"開不了埠（舊的 JARVIS Control 還開著的話先關掉）：{e}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.enabled = True
        if msg := self.register(True):
            self.stop()
            return msg
        self.app.ctl_changed()
        return ""

    def stop(self) -> str:
        if not self.enabled:
            return ""
        self.enabled = False
        if self.srv:
            srv, self.srv = self.srv, None
            threading.Thread(target=lambda: (srv.shutdown(), srv.server_close()), daemon=True).start()
        threading.Thread(target=lambda: self.worker.call({"action": "_close"}, 10), daemon=True).start()
        threading.Thread(target=lambda: self.register(False), daemon=True).start()
        self.app.ctl_changed()
        return ""

    def _hotkey(self) -> None:
        user32 = ctypes.windll.user32
        if not user32.RegisterHotKey(None, 1, 0x0001 | 0x0002 | 0x0004 | 0x4000, 0x7B):  # Ctrl+Alt+Shift+F12
            return
        import ctypes.wintypes as wt
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            if msg.message == 0x0312:
                self.stop()


def make_handler(app: Helper):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # 不記錄內容（可能有輸入的文字）
            pass

        def _send(self, code: int, obj: dict) -> None:
            data = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):  # noqa: N802
            if self.client_address[0] not in app.cfg["allow"]:
                return self._send(403, {"error": "forbidden"})
            tok = self.headers.get("authorization", "").removeprefix("Bearer ").strip()
            if not hmac.compare_digest(tok.encode(), app.cfg["token"].encode()):
                return self._send(401, {"error": "bad token"})
            if not app.enabled:
                return self._send(503, {"error": "主人沒有開啟操控"})
            try:
                req = json.loads(self.rfile.read(min(int(self.headers.get("content-length") or 0), 200000)) or b"{}")
            except Exception:  # noqa: BLE001
                return self._send(400, {"error": "bad json"})
            if req.get("action") == "off":
                self._send(200, {"ok": True})
                return app.stop()
            if req.get("action") == "status":
                return self._send(200, {"ok": True, "enabled": app.enabled})
            app.busy = True
            try:
                self._send(200, app.worker.call(req))
            finally:
                app.busy = False

    return H


if __name__ == "__main__":
    setup_logging()
    App().run()
