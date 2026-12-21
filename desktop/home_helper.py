"""JARVIS 家用電腦操控小程式（在主人開著 JARVIS UI 的那台 Windows 電腦上跑）。

- 預設關閉：視窗上按「允許操控」才開始接受指令；按「停止」、關視窗、Ctrl+Alt+Shift+F12、
  或把滑鼠甩到螢幕左上角，都會立刻停止。
- 只開在這台電腦的 Tailscale 位址，只接受 mypc（JARVIS）來的連線，每個要求都要帶 token。
- 瀏覽器用 JARVIS 專用的 Chrome 設定檔（不碰主人平常的 Chrome 和已登入的網站）。
- 不輪詢、不常駐做事：沒有指令就閒著。
- 送出表單／登入／密碼欄／付款／刪除這類動作，回傳 needs_confirm，由 JARVIS 跳確認卡問主人。
需要：pip install playwright pyautogui pillow（不用下載 playwright 的瀏覽器，用電腦上的 Chrome）
"""
from __future__ import annotations

import base64
import ctypes
import hmac
import io
import json
import os
import queue
import re
import secrets
import socket
import subprocess
import threading
import time
import tkinter as tk
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APPDIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "JarvisDesktop"
CFG_PATH = APPDIR / "helper.json"
DESK_CFG = APPDIR / "config.json"  # 桌面 app 的設定（JARVIS 網址和 UI token），用來向 JARVIS 登記
PROFILE = Path(os.environ.get("LOCALAPPDATA", str(APPDIR))) / "JarvisDesktop" / "chrome-profile"
CDP_PORT = 9223
# allow：只接受這些位址來的連線。第一次執行後到 %APPDATA%\\JarvisDesktop\\helper.json 填 JARVIS 那台的 Tailscale／NetBird IP
DEFAULTS = {"port": 8790, "allow": [], "max_chars": 1500}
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
        cfg = {**DEFAULTS, **json.loads(CFG_PATH.read_text("utf-8"))}
    except Exception:  # noqa: BLE001
        cfg = dict(DEFAULTS)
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
    def __init__(self) -> None:
        self.cfg = load_cfg()
        self.enabled = False
        self.ip = ""
        self.srv: ThreadingHTTPServer | None = None
        self.worker = Worker(self)
        try:  # 工作列用自己的圖示，不要跟其他 Python 程式併在一起
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("JARVIS.Control")
        except Exception:  # noqa: BLE001
            pass
        self.root = tk.Tk()
        try:
            self.root.iconbitmap(default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "jarvis_control.ico"))
        except Exception:  # noqa: BLE001  圖示檔不在就用預設的
            pass
        self.root.title("JARVIS 操控")
        self.root.attributes("-topmost", True)
        self.root.resizable(False, False)
        self.root.configure(bg="#04060c")
        self.lbl = tk.Label(self.root, text="", bg="#04060c", fg="#7df9ff", font=("Microsoft JhengHei UI", 10), justify="left")
        self.lbl.pack(padx=12, pady=(10, 4))
        self.btn = tk.Button(self.root, text="", command=self.toggle, width=22, relief="flat")
        self.btn.pack(padx=12, pady=(0, 10))
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.root.update_idletasks()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"+{sw - 300}+{sh - 170}")
        self.render()
        threading.Thread(target=self._hotkey, daemon=True).start()

    def render(self, note: str = "") -> None:
        if self.enabled:
            self.lbl.config(fg="#ffb347", text=f"JARVIS 操控中（{self.ip}）\n緊急停止：Ctrl+Alt+Shift+F12" + (f"\n{note}" if note else ""))
            self.btn.config(text="停止操控", bg="#ff5c6c", fg="white")
        else:
            self.lbl.config(fg="#7df9ff", text="JARVIS 操控：關閉" + (f"\n{note}" if note else ""))
            self.btn.config(text="允許 JARVIS 操控這台電腦", bg="#1d3b47", fg="#7df9ff")

    def clip(self, text: str) -> None:
        self.root.after(0, lambda: (self.root.clipboard_clear(), self.root.clipboard_append(text)))

    def _register(self, on: bool) -> str:
        """向 JARVIS 登記（或取消）這台小程式的位址和 token，用桌面 app 存的 JARVIS 網址和 UI token。"""
        try:
            d = json.loads(DESK_CFG.read_text("utf-8"))
        except Exception:  # noqa: BLE001
            return "找不到桌面 app 設定，JARVIS 那邊沒登記到"
        body = json.dumps({"url": f"http://{self.ip}:{self.cfg['port']}", "token": self.cfg["token"]} if on else {"off": True}).encode()
        for base in [u.strip().rstrip("/") for u in str(d.get("direct_url") or "").split(",") if u.strip()]:
            try:
                req = urllib.request.Request(f"{base}/api/home_helper?token={d.get('token', '')}", body, {"content-type": "application/json"})
                urllib.request.urlopen(req, timeout=5).read()
                return ""
            except Exception:  # noqa: BLE001
                continue
        return "連不到 JARVIS，沒登記到"

    def toggle(self) -> None:
        if self.enabled:
            return self.stop()
        self.ip = tailscale_ip()
        if not self.ip:
            return self.render("找不到 Tailscale 位址，先開 Tailscale")
        try:
            self.srv = ThreadingHTTPServer((self.ip, int(self.cfg["port"])), make_handler(self))
        except OSError as e:
            return self.render(f"開不了埠：{e}")
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.enabled = True
        self.render(self._register(True))

    def stop(self, note: str = "") -> None:
        self.enabled = False
        if self.srv:
            srv, self.srv = self.srv, None
            threading.Thread(target=lambda: (srv.shutdown(), srv.server_close()), daemon=True).start()
        threading.Thread(target=lambda: self.worker.call({"action": "_close"}, 10), daemon=True).start()
        threading.Thread(target=lambda: self._register(False), daemon=True).start()
        self.render(note)

    def quit(self) -> None:
        self.stop()
        self.root.after(300, self.root.destroy)

    def _hotkey(self) -> None:
        user32 = ctypes.windll.user32
        if not user32.RegisterHotKey(None, 1, 0x0001 | 0x0002 | 0x0004 | 0x4000, 0x7B):  # Ctrl+Alt+Shift+F12
            return
        import ctypes.wintypes as wt
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            if msg.message == 0x0312:
                self.root.after(0, lambda: self.stop("已緊急停止"))

    def run(self) -> None:
        self.root.mainloop()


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
                app.root.after(0, lambda: app.stop("JARVIS 關閉了操控"))
                return self._send(200, {"ok": True})
            if req.get("action") == "status":
                return self._send(200, {"ok": True, "enabled": app.enabled})
            app.root.after(0, lambda: app.render(f"最近動作：{req.get('action')}"))
            self._send(200, app.worker.call(req))

    return H


if __name__ == "__main__":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # 截圖和滑鼠座標用實際像素
    except Exception:  # noqa: BLE001
        pass
    Helper().run()
