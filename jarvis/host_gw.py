"""放在 server 上的小程式：讓那台的 Claude Code session 能用閘道上只支援 Chat Completions 的模型（mistral-5-nano）。

JARVIS 開 session 時自動放到 ~/.config/jarvis/，只用標準函式庫。
- setup <模型>：寫 mistral.json（給 claude --settings 用，裡面沒有金鑰）。
- key：claude 的 apiKeyHelper。確定轉換程式有在跑（沒有就開），印出本機通行碼。
- serve：轉換程式。只聽 127.0.0.1，要通行碼；閘道的金鑰從 qwen.json 讀，不交給 session。12 小時沒人用就自己關掉。
"""
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIR = os.environ.get("JARVIS_GW_DIR") or os.path.expanduser("~/.config/jarvis")
PORT = int(os.environ.get("JARVIS_GW_PORT") or 27000 + os.getuid() % 5000)
IDLE = 12 * 3600
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gwconv import Stream, from_chat, to_chat  # noqa: E402


def version() -> str:
    h = hashlib.sha256()
    for f in ("gwconv.py", "host_gw.py"):
        h.update(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), f), "rb").read())
    return h.hexdigest()[:12]


def token() -> str:
    p = os.path.join(DIR, "gw_token")
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(32))
    except FileExistsError:
        pass
    for _ in range(20):
        t = open(p).read().strip()
        if t:
            return t
        time.sleep(0.1)
    raise SystemExit("gw_token 是空的")


def sign(tok: str, nonce: str) -> str:
    return hmac.new(tok.encode(), nonce.encode(), "sha256").hexdigest()


def ping(tok: str):
    """那個埠上的是不是我們自己的程式（共用主機，別人可能佔了同一個埠）。回傳版本；沒開＝""；是別人的＝None。"""
    n = secrets.token_hex(12)
    try:
        d = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/ping?n=%s" % (PORT, n), timeout=5).read())
        return d["v"] if hmac.compare_digest(d.get("sig", ""), sign(tok, n + d["v"])) else None
    except urllib.error.URLError as e:
        return "" if isinstance(getattr(e, "reason", None), ConnectionRefusedError) else None
    except Exception:
        return None


def key() -> None:
    tok = token()
    lock = open(os.path.join(DIR, ".gw_lock"), "w")
    fcntl.flock(lock, fcntl.LOCK_EX)  # 好幾個 session 同時來要：一個一個來，只開一份
    v = ping(tok)
    if v is None:
        raise SystemExit("埠 %d 被別的程式佔住，不能用" % PORT)
    if v and v != version():  # 換過新版：請舊的收工
        try:
            urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:%d/quit" % PORT, data=b"", headers={"Authorization": "Bearer " + tok}), timeout=5).read()
        except OSError:
            pass
        v = ""
        time.sleep(0.6)
    if not v:
        with open(os.path.join(DIR, "gw.log"), "w") as f:
            subprocess.Popen([sys.executable, os.path.abspath(__file__), "serve"], stdin=subprocess.DEVNULL, stdout=f, stderr=f, start_new_session=True, cwd="/", close_fds=True)
        for _ in range(60):
            time.sleep(0.1)
            if ping(tok) == version():
                break
        else:
            raise SystemExit("轉換程式沒有開起來，看 %s/gw.log" % DIR)
    print(tok)


def upstream() -> tuple:
    e = json.load(open(os.path.join(DIR, "qwen.json")))["env"]
    return e["ANTHROPIC_BASE_URL"], e["ANTHROPIC_AUTH_TOKEN"]


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    tok, last, busy, ver = "", time.time(), 0, ""

    def log_message(self, *a):
        pass

    def _json(self, code: int, d: dict) -> None:
        b = json.dumps(d, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _fail(self, code: int, text: str) -> None:
        print(time.strftime("%m/%d %H:%M:%S"), code, text[:300], file=sys.stderr, flush=True)
        self._json(code, {"type": "error", "error": {"type": "api_error", "message": text[:300]}})

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        n = self.path.partition("?n=")[2][:64]
        if self.path.startswith("/ping?n=") and n:
            return self._json(200, {"v": H.ver, "sig": sign(H.tok, n + H.ver)})
        self._json(404, {})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        given = (self.headers.get("Authorization") or "").replace("Bearer ", "", 1).strip() or (self.headers.get("X-Api-Key") or "").strip()
        if not hmac.compare_digest(given.encode(), H.tok.encode()):
            return self._json(401, {"type": "error", "error": {"type": "authentication_error", "message": "通行碼不對"}})
        path = self.path.partition("?")[0]
        if path == "/quit":
            self._json(200, {})
            threading.Thread(target=self.server.shutdown).start()
            return None
        H.last = time.time()
        if path == "/v1/messages/count_tokens":
            return self._json(200, {"input_tokens": len(raw) // 3})
        if path != "/v1/messages":
            return self._json(404, {})
        H.busy += 1
        try:
            self._messages(json.loads(raw))
        except (BrokenPipeError, ConnectionResetError):
            pass  # session 自己中斷了
        finally:
            H.busy -= 1
            H.last = time.time()

    def _messages(self, body: dict) -> None:
        url, k = upstream()
        stream = bool(body.get("stream"))
        req = to_chat(body, max_rounds=150, max_tokens=32000)
        if stream:
            req.update(stream=True, stream_options={"include_usage": True})
        try:
            r = urllib.request.urlopen(urllib.request.Request(url + "/v1/chat/completions", data=json.dumps(req).encode(),
                                                              headers={"Authorization": "Bearer " + k, "Content-Type": "application/json", "User-Agent": "jarvis-host-gw"}), timeout=180)
        except urllib.error.HTTPError as e:
            return self._fail(e.code, e.read().decode(errors="replace"))
        except OSError as e:
            return self._fail(502, "連不到閘道：%s" % type(e).__name__)
        with r:
            if not stream:
                return self._json(200, from_chat(json.loads(r.read()), body["model"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.close_connection = True
            self.end_headers()
            st = Stream(body["model"])

            def put(t: str) -> None:
                if t:
                    self.wfile.write(t.encode())
                    self.wfile.flush()

            put(st.start())
            try:
                for line in r:
                    put(st.feed(line.decode(errors="replace").rstrip("\r\n")))
            except (TimeoutError, OSError) as e:
                if isinstance(e, (BrokenPipeError, ConnectionResetError)):
                    raise
                return put(st.error("閘道斷線：%s" % type(e).__name__))
            put(st.finish())


class S(ThreadingHTTPServer):
    daemon_threads = False  # 收工時等手上的回答講完
    allow_reuse_address = True


def serve() -> None:
    os.umask(0o077)
    H.tok, H.ver = token(), version()
    srv = S(("127.0.0.1", PORT), H)

    def idle() -> None:
        while time.time() - H.last < IDLE or H.busy:
            time.sleep(60)
        srv.shutdown()

    threading.Thread(target=idle, daemon=True).start()
    srv.serve_forever()
    srv.socket.close()


def setup(model: str) -> None:
    """qwen.json 照抄，換模型、換成連本機的轉換程式。這個檔裡沒有金鑰。"""
    d = json.load(open(os.path.join(DIR, "qwen.json")))
    env = {k: (model if v == d["model"] else v) for k, v in d["env"].items() if k not in ("ANTHROPIC_AUTH_TOKEN",)}
    env.update(ANTHROPIC_BASE_URL="http://127.0.0.1:%d" % PORT, CLAUDE_CODE_API_KEY_HELPER_TTL_MS="60000")
    d.update(model=model, env=env, apiKeyHelper="python3 '%s' key" % os.path.abspath(__file__))
    p = os.path.join(DIR, "mistral.json")
    os.umask(0o077)
    tmp = "%s.%d" % (p, os.getpid())  # 可能同時開好幾個 session
    with open(tmp, "w") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


if __name__ == "__main__":
    a = sys.argv[1:] or [""]
    {"key": key, "serve": serve, "setup": lambda: setup(a[1])}.get(a[0], lambda: sys.exit(__doc__))()
