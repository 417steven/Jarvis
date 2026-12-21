"""Google OAuth（Calendar + Gmail 共用同一個 token）。

google-api-python-client 是同步的，呼叫端要自己包 asyncio.to_thread。
"""
from __future__ import annotations

import secrets
import time

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from .config import settings

SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    # 讀信、標記、封存、回信（不能永久刪除）
    "https://www.googleapis.com/auth/gmail.modify",
]


def get_credentials(interactive: bool = False) -> Credentials:
    creds = None
    if settings.google_token.exists():
        creds = Credentials.from_authorized_user_file(str(settings.google_token))
        # 第 1 階段的 token 只有 calendar 權限 → 必須重新授權
        if not set(SCOPES).issubset(set(creds.scopes or [])):
            creds = None
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError as e:
            # 測試模式的 OAuth 應用程式，授權 7 天就失效
            settings.google_token.unlink(missing_ok=True)
            _publish_status()
            raise RuntimeError("Google 授權已過期，請主人在 JARVIS 介面按「重新授權 Google」") from e
    elif interactive:
        flow = InstalledAppFlow.from_client_secrets_file(str(settings.google_client_secret), SCOPES)
        # 在遠端 server 上沒有瀏覽器：印出網址讓你在自己電腦開，並用固定 port 方便開 SSH 通道
        port = settings.google_oauth_port
        print(f"\n1) 在你電腦的 PowerShell 開通道（保持開著）：ssh -N -L {port}:localhost:{port} user@<server>\n"
              "2) 用電腦的瀏覽器打開下面的網址，登入並同意\n", flush=True)
        creds = flow.run_local_server(port=port, open_browser=False, bind_addr="127.0.0.1",
                                      authorization_prompt_message="{url}\n",
                                      success_message="授權完成，可以關掉這個分頁。")
    else:
        raise RuntimeError("Google 尚未授權或權限不足，請主人在 JARVIS 介面按「重新授權 Google」")
    settings.google_token.write_text(creds.to_json())
    settings.google_token.chmod(0o600)
    return creds


# ---------- 從操作介面授權（不用 SSH 指令）----------
# 介面是透過 SSH 通道開在 http://127.0.0.1:<port>，「電腦版應用程式」的憑證允許導回任何 localhost port，
# 所以 Google 同意後直接導回介面自己的 /oauth/google/callback。
_pending: dict[str, tuple[object, float]] = {}


def status() -> str:
    """ok / missing（沒授權或過期）/ no_client（還沒放 client_secret.json）"""
    if not settings.google_client_secret.exists():
        return "no_client"
    if not settings.google_token.exists():
        return "missing"
    try:
        creds = Credentials.from_authorized_user_file(str(settings.google_token))
    except Exception:  # noqa: BLE001
        return "missing"
    return "ok" if set(SCOPES).issubset(set(creds.scopes or [])) and creds.refresh_token else "missing"


def _publish_status() -> None:
    from .events import bus

    bus.publish("google_auth", status=status())


def start_web_auth(origin: str) -> str:
    from google_auth_oauthlib.flow import Flow

    now = time.time()
    for k in [k for k, (_, t) in _pending.items() if now - t > 600]:
        _pending.pop(k, None)
    flow = Flow.from_client_secrets_file(
        str(settings.google_client_secret), SCOPES, redirect_uri=f"{origin}/oauth/google/callback"
    )
    state = secrets.token_urlsafe(24)
    url, _ = flow.authorization_url(access_type="offline", prompt="consent", state=state, include_granted_scopes="true")
    _pending[state] = (flow, now)
    return url


def finish_web_auth(state: str, code: str) -> None:
    item = _pending.pop(state, None)
    if not item or time.time() - item[1] > 600:
        raise ValueError("授權連結已失效，請回 JARVIS 介面重新按一次")
    flow = item[0]
    flow.fetch_token(code=code)
    creds = flow.credentials
    if not set(SCOPES).issubset(set(creds.scopes or SCOPES)):
        raise ValueError("沒有勾選全部權限（行事曆、Gmail），請重新授權並全部勾選")
    settings.google_token.write_text(creds.to_json())
    settings.google_token.chmod(0o600)
    _publish_status()
