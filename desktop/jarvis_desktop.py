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
import json
import logging
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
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
        self._app.orb_show(theme) if on else self._app.orb_hide()

    def orb_state(self, state: str) -> None:
        o = self._app.orb
        if isinstance(o, WinOrb):
            o.state = str(state)[:10]
        elif o:
            try:
                o.evaluate_js(f"window.setState && setState({json.dumps(str(state)[:10])})")
            except Exception:  # noqa: BLE001
                pass


ORB = 96  # 右下角光球的大小（邏輯像素）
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
    按住＝按住說話（跟 Alt+J 一樣），拖曳＝移動，點兩下或右鍵＝叫出 JARVIS 主視窗。畫面用 System.Drawing 畫，每秒約 30 張。"""

    def __init__(self, app: "App", pos: list, theme: str) -> None:
        self.app, self.theme, self.state, self.amp = app, theme, "idle", 0.0
        self.form = self.timer = None
        self._down = self._drag = None
        try:
            sc = webview.screens[0]
            self.k = float(getattr(sc, "scale", 1) or 1)
        except Exception:  # noqa: BLE001
            self.k = 1.0
        self.S = int(ORB * self.k)
        self.x, self.y = int(pos[0] * self.k), int(pos[1] * self.k)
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
        f.MouseDoubleClick += lambda s, e: self._main()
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
        self._down, self._drag = (p.X, p.Y, self.x, self.y), False
        if self.app.ui_ready:
            self._bg(self.app._hotkey, "jarvis", "down")

    def _mmove(self, s, e) -> None:
        import System.Windows.Forms as F

        if not self._down:
            return
        p = F.Cursor.Position
        dx, dy = p.X - self._down[0], p.Y - self._down[1]
        if not self._drag and dx * dx + dy * dy > 64 * self.k * self.k:
            self._drag = True
            if self.app.ui_ready:
                self._bg(self.app._hotkey, "jarvis", "cancel")
        if self._drag:
            self.x, self.y = self._down[2] + dx, self._down[3] + dy

    def _mup(self, s, e) -> None:
        if not self._down:
            return
        self._down = None
        if self._drag:
            self.app.cfg["orb_pos"] = [int(self.x / self.k), int(self.y / self.k)]
            save_config(self.app.cfg)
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
        t, S, st = time.time(), self.S, self.state
        R, G, B = (255, 225, 74) if st == "think" else (178, 128, 255) if self.theme == "rbk" else (255, 150, 40)
        want = (1 if st == "hold" else .55 + .35 * abs(math.sin(t * 9)) if st == "speak" else .45 if st == "listen"
                else .4 if st == "think" else .18 + .08 * math.sin(t * 1.6))
        self.amp += (want - self.amp) * .15
        a, r = self.amp, S / 2
        bmp = Bitmap(S, S, PixelFormat.Format32bppArgb)
        g = Graphics.FromImage(bmp)
        g.SmoothingMode = SmoothingMode.AntiAlias
        g.Clear(Color.Transparent)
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
        u, gd = ctypes.windll.user32, ctypes.windll.gdi32
        u.GetForegroundWindow.restype = ctypes.c_void_p
        show = self._down is not None or (u.GetForegroundWindow() or 0) != self.main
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
        u.UpdateLayeredWindow(self.form.Handle.ToInt64(), sdc, ctypes.byref(w.POINT(self.x, self.y)), ctypes.byref(w.SIZE(S, S)),
                              mdc, ctypes.byref(w.POINT(0, 0)), 0, ctypes.byref(BF(0, 0, 255 if show else 0, 1)), 2)
        gd.SelectObject(mdc, old)
        gd.DeleteObject(hb)
        gd.DeleteDC(mdc)
        u.ReleaseDC(None, sdc)
        bmp.Dispose()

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
        self._gen = 0  # 每次重新連線 +1，舊的背景檢查看到就自己結束
        self.window: webview.Window | None = None
        self.ui_url = ""
        self.full = False  # 現在是不是全螢幕
        self.ui_ready = False  # 介面載入好了：全域快捷鍵才作用
        self.orb: webview.Window | None = None  # MCP 開著時螢幕右下角的光球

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
                pos = [sc.x + sc.width - ORB - 18, sc.y + sc.height - ORB - 62]  # 右下角，讓開工作列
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

    def _hotkey(self, who: str, act: str) -> None:
        self.window.evaluate_js(f"window.pttGlobal && void window.pttGlobal({json.dumps(who)}, {json.dumps(act)})")

    def run(self) -> None:
        Hotkeys(self._hotkey, lambda: self.ui_ready).start()
        ready = config_ready(self.cfg)
        # 第一個畫面在開視窗前就決定好：還沒設定過就直接是設定頁，不靠背景執行緒去換
        first = status_html("連線到 JARVIS…") if ready else settings_html(self.cfg)
        self.window = webview.create_window(
            APP, html=first, js_api=Api(self), width=1500, height=920,
            min_size=(1000, 640), background_color="#04060c", text_select=True,
        )
        self.window.events.loaded += self._on_loaded
        self.window.events.closed += self._close_tunnel
        self.window.events.closed += self.orb_hide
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


if __name__ == "__main__":
    setup_logging()
    App().run()
