"""集中讀取 .env 設定。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _list(name: str, default: str = "") -> tuple[str, ...]:
    return tuple(x.strip() for x in os.getenv(name, default).split(",") if x.strip())


def _get(name: str, default: str | None = None, required: bool = False) -> str:
    val = os.getenv(name, default)
    if required and not val:
        raise RuntimeError(f"缺少環境變數 {name}（請檢查 .env）")
    return val or ""


@dataclass(frozen=True)
class Settings:
    claude_model: str = _get("CLAUDE_MODEL", "claude-sonnet-5-6")
    # 另一個大腦：LiteLLM 閘道。網址和金鑰都有填才會出現在模型選單
    litellm_url: str = _get("LITELLM_BASE_URL", "").rstrip("/")
    litellm_key: str = _get("LITELLM_API_KEY", "")
    litellm_model: str = _get("LITELLM_MODEL", "qwen4")
    # 同一個閘道上只支援 Chat Completions 的模型：選單名稱=模型名稱，逗號分隔（由 gwproxy.py 轉格式）
    litellm_chat_models: dict = field(default_factory=lambda: {
        k.strip().lower(): v.strip() for k, _, v in (x.partition("=") for x in _list("LITELLM_CHAT_MODELS")) if k.strip() and v.strip()})
    # 對話幾輪、或閒置幾分鐘後換新 session（上下文靠對話紀錄＋記憶接續）
    session_max_turns: int = int(_get("SESSION_MAX_TURNS", "25"))
    session_idle_min: int = int(_get("SESSION_IDLE_MIN", "120"))
    brain_resident: bool = _get("BRAIN_RESIDENT", "true").lower() != "false"  # 大腦用常駐連線（每則訊息快約 0.3 秒）；false = 照舊每則重開

    # Telegram 是選配：沒設就只用操作介面（JARVIS Desktop / 瀏覽器）
    telegram_token: str = _get("TELEGRAM_BOT_TOKEN", "")
    telegram_owner_id: int = int(_get("TELEGRAM_OWNER_ID", "0") or 0)

    google_client_secret: Path = ROOT / _get("GOOGLE_CLIENT_SECRET_FILE", "data/client_secret.json")
    google_token: Path = ROOT / _get("GOOGLE_TOKEN_FILE", "data/google_token.json")
    # JARVIS 自己的信箱（用它的名義寄信）；密碼用 scripts/set_secret.sh JARVIS_EMAIL_PASSWORD 填
    jarvis_email: str = _get("JARVIS_EMAIL", "")
    jarvis_email_password: str = _get("JARVIS_EMAIL_PASSWORD", "")
    jarvis_email_name: str = _get("JARVIS_EMAIL_NAME", "JARVIS")
    jarvis_smtp_host: str = _get("JARVIS_SMTP_HOST", "")
    jarvis_smtp_port: int = int(_get("JARVIS_SMTP_PORT", "587"))
    jarvis_imap_host: str = _get("JARVIS_IMAP_HOST", "")
    jarvis_email_watch_interval: int = int(_get("JARVIS_EMAIL_WATCH_INTERVAL", "90"))  # 秒；0 = 不檢查新信
    # 主人的台大信箱和 NTU COOL（只讀）；密碼和 token 用 scripts/set_secret.sh 填
    gpu_hosts: tuple[str, ...] = _list("GPU_HOSTS", "local")  # 介面 GPU 面板要看的主機
    disk_hosts: tuple[str, ...] = _list("DISK_HOSTS", "")  # 同一個面板上只看「在不在線＋剩多少硬碟」的裝置
    dev_session: str = _get("DEV_SESSION", "Jarvis開發")  # 負責開發 JARVIS 的 Claude session 名稱（缺功能時找它）；空的＝不找
    dev_session_host: str = _get("DEV_SESSION_HOST", "local")
    # 缺功能、要修 JARVIS 時傳訊息給誰（上面的 DEV_SESSION 只剩用量統計在用）
    dev_talk: str = _get("DEV_TALK_SESSION", "")
    dev_talk_host: str = _get("DEV_TALK_HOST", "local")
    discord_webhook_url: str = _get("DISCORD_WEBHOOK_URL", "")  # Claude session 的提問／檔案也送一份到這個 Discord webhook；空的＝不送
    health_mail_key: str = _get("HEALTH_MAIL_KEY", "")  # 健康資料信的通關碼（主旨「HEALTH <通關碼>」）；空的＝不收
    ntu_mail_user: str = _get("NTU_MAIL_USER", "")
    ntu_mail_password: str = _get("NTU_MAIL_PASSWORD", "")
    ntu_mail_proto: str = _get("NTU_MAIL_PROTO", "pop3").lower()  # pop3 = NTU Webmail；imap = NTU Mail 2.0（Exchange）
    ntu_mail_host: str = _get("NTU_MAIL_HOST", "") or ("mail.ntu.edu.tw" if _get("NTU_MAIL_PROTO", "pop3").lower() == "imap" else "msa.ntu.edu.tw")
    ntu_cool_token: str = _get("NTU_COOL_TOKEN", "")
    ntu_cool_url: str = _get("NTU_COOL_URL", "https://cool.ntu.edu.tw")
    # 主人的 GitHub（只讀）；token 用 scripts/set_secret.sh GITHUB_TOKEN 填（fine-grained，只給唯讀權限）
    github_token: str = _get("GITHUB_TOKEN", "")
    github_user: str = _get("GITHUB_USER", "")
    google_oauth_port: int = int(_get("GOOGLE_OAUTH_PORT", "8790"))
    calendar_id: str = _get("CALENDAR_ID", "primary")
    timezone: str = _get("TIMEZONE", "Asia/Taipei")

    server_host: str = _get("SERVER_HOST", "127.0.0.1")
    # 額外監聽的位址，給自己電腦上的 JARVIS Desktop 直接連：netbird = NetBird 網卡（NETBIRD_IFACE）的 IP；
    # 也可以直接填 IP；空白 = 不額外監聽
    ui_bind: str = _get("UI_BIND", "")
    netbird_iface: str = _get("NETBIRD_IFACE", "wt0")
    # 手機版（/m）：在 127.0.0.1 另開一個 HTTPS 埠（iPhone 要 HTTPS 才能用麥克風），由主人電腦中繼進來。0 = 不開
    mobile_https_port: int = int(_get("MOBILE_HTTPS_PORT", "0"))
    # 手機版對外的網址（例：經 JupyterHub 轉接的 https://…/user/<帳號>/proxy/8787/m）。/app 會回這個網址
    mobile_url: str = _get("MOBILE_URL", "")
    server_port: int = int(_get("SERVER_PORT", "8787"))
    public_base_url: str = _get("PUBLIC_BASE_URL", "").rstrip("/")
    # 只給 Retell 用的公開入口（只有 /retell/* 和 /health）；Cloudflare 通道連到這裡
    public_port: int = int(_get("PUBLIC_PORT", "8788"))
    # cloudflared = JARVIS 自己開 Cloudflare 免費通道（網址會變，會自動同步到 Retell）；空白 = 不開
    tunnel: str = _get("TUNNEL", "").lower()

    retell_api_key: str = _get("RETELL_API_KEY", "")
    retell_agent_id: str = _get("RETELL_AGENT_ID", "")  # 空白 = 自動建立（存在 data/retell.json）
    retell_voice_id: str = _get("RETELL_VOICE_ID", "")
    retell_from_number: str = _get("RETELL_FROM_NUMBER", "")
    # 本地語音（models/ 裡的 SenseVoice + Kokoro）：CPU 執行緒數、語速
    voice_threads: int = int(_get("VOICE_THREADS", "8"))
    voice_speed: float = float(_get("VOICE_SPEED", "1.05"))
    voice_tts_gpu: bool = _get("VOICE_TTS_GPU", "true").lower() != "false"  # 語音合成用顯示卡（要先裝 GPU 版，見 gpuvoice.py；沒裝就自動用 CPU）
    speech_model: str = _get("SPEECH_MODEL", "claude-haiku-5-5")  # 把中文內容翻成要念的英文
    # Google Maps：金鑰用 scripts/set_secret.sh GOOGLE_MAPS_API_KEY 填；MAPS_HOME = 預設出發地（出門提醒的起點）
    google_maps_api_key: str = _get("GOOGLE_MAPS_API_KEY", "")
    maps_home: str = _get("MAPS_HOME", "")
    weather_home: str = _get("WEATHER_HOME", "台北市")  # get_weather 沒指定地點時用（填主人家，只到區就好）
    # 網路電話（SIP，免費 Linphone 帳號）：JARVIS 打給主人手機上的 Linphone
    sip_user: str = _get("SIP_USER", "")
    sip_pass: str = _get("SIP_PASS", "")
    sip_owner: str = _get("SIP_OWNER", "")
    tavily_key: str = _get("TAVILY_API_KEY", "")  # Tavily 搜尋 API（每月 1000 次免費）
    google_cse_key: str = _get("GOOGLE_CSE_KEY", "")  # Google Custom Search JSON API（每天 100 次免費）
    google_cse_cx: str = _get("GOOGLE_CSE_CX", "")    # Programmable Search Engine 的搜尋引擎 ID
    sip_domain: str = _get("SIP_DOMAIN", "sip.linphone.org")
    sip_transport: str = _get("SIP_TRANSPORT", "tcp")  # tls 不行：伺服器回 sips: 路由，這版 baresip 不支援
    sip_srtp: str = _get("SIP_SRTP", "srtp-mand")  # 主人的 Linphone 設成 SRTP 必要
    maps_default_mode: str = _get("MAPS_DEFAULT_MODE", "transit")  # transit / drive / walk / bicycle / scooter
    maps_leave_buffer: int = int(_get("MAPS_LEAVE_BUFFER", "10"))  # 出門提醒多抓幾分鐘緩衝
    # 上網查資料：claude = 用 Claude 內建的網路搜尋（走 JARVIS 自己的 Claude 帳號，不用另外的金鑰）；off = 關閉。
    # 之後要改用 Gemini 就把金鑰用 scripts/set_secret.sh GEMINI_API_KEY 填好，再接成 gemini 這個選項（還沒實作）
    web_search: str = _get("WEB_SEARCH", "claude").lower()
    gemini_api_key: str = _get("GEMINI_API_KEY", "")
    # Spotify：Client ID／Secret 用 scripts/set_secret.sh 填，再跑 scripts/spotify_login.py 授權（要 Premium）
    spotify_client_id: str = _get("SPOTIFY_CLIENT_ID", "")
    spotify_client_secret: str = _get("SPOTIFY_CLIENT_SECRET", "")
    spotify_redirect_uri: str = _get("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8888/callback")
    event_reminder_minutes: int = int(_get("EVENT_REMINDER_MINUTES", "10"))  # 行程開始前幾分鐘提醒；0 = 不提醒
    # JARVIS 只有兩個聲音：英文用 Lewis；中文（整句中文、或英文句子裡的中文名字）用「Lewis＋中文男聲」的混合聲音。
    # VOICE_ZH_BLEND = 混合聲音裡 Lewis 佔的比例（越高越像 Lewis，但中文咬字越不清楚；實測 0.45 最均衡）
    voice_zh_blend: float = float(_get("VOICE_ZH_BLEND", "0.45"))
    voice_zh_base_sid: int = int(_get("VOICE_ZH_BASE_SID", "49"))  # Kokoro v1.0 的中文男聲 zm_yunjian
    voice_en_sid: int = int(_get("VOICE_EN_SID", "27"))  # Kokoro v1.0：27 = bm_lewis（英式男聲）
    # 傳到主人 Telegram 的每則訊息都附一段語音（本地 Kokoro）；false = 只有用語音問的回覆和 🚨 提醒才附
    telegram_voice_all: bool = _get("TELEGRAM_VOICE_ALL", "true").lower() != "false"
    # web = 網頁測試通話（在操作介面接聽，你扮演店家）；test = 只能打給 OWNER_PHONE；live = 真的打
    call_mode: str = _get("CALL_MODE", "web").lower()
    owner_phone: str = _get("OWNER_PHONE", "")
    retell_skip_signature: bool = _get("RETELL_SKIP_SIGNATURE", "false").lower() == "true"
    owner_pin: str = _get("OWNER_PIN", "")

    whisper_model: str = _get("WHISPER_MODEL", "small")
    whisper_device: str = _get("WHISPER_DEVICE", "cpu")
    # 語音辨識引擎的預設值（操作介面切換後存在 data/stt.json，以那個為準）：auto | sensevoice | parakeet | whisper
    stt_engine: str = _get("STT_ENGINE", "auto")

    # ---- 遠端工作管理 ----
    # local = Jarvis 所在的機器；其他名稱要能 `ssh <名稱>` 免密碼登入
    session_hosts: tuple[str, ...] = _list("SESSION_HOSTS", "local")
    # SESSION_HOSTS 裡哪幾台共用同一個家目錄（例如都掛 NAS）：檔案存一次大家都看得到、token 用量只算一次
    shared_home_hosts: tuple[str, ...] = _list("SHARED_HOME_HOSTS", "")
    # SESSION_HOSTS 裡哪幾台是 Windows（沒有 bash／tmux：只能看 Claude session、跑 Windows 版的唯讀指令）
    windows_hosts: tuple[str, ...] = _list("WINDOWS_HOSTS", "")
    # WINDOWS_HOSTS 裡哪幾台就是 JARVIS 所在的這台（WSL 裡跑）：直接用 WSL interop 呼叫 powershell.exe，不走 ssh
    windows_local: tuple[str, ...] = _list("WINDOWS_LOCAL", "")
    pipeline_patterns: tuple[str, ...] = _list("PIPELINE_PATTERNS", "main_pipeline")
    log_dirs: tuple[str, ...] = _list("LOG_DIRS", "/home/")
    session_watch_interval: int = int(_get("SESSION_WATCH_INTERVAL", "300"))  # 0 = 不監看
    # 所有 Claude session 的狀態（做完、在問你、停在確認視窗、中途不見）：每幾秒掃一次；0 = 不監看
    session_alert_interval: int = int(_get("SESSION_ALERT_INTERVAL", "30"))
    session_alert_all: bool = _get("SESSION_ALERT_ALL", "true").lower() != "false"  # 短回合也通知（只送文字，不念）
    session_alert_min_turn: int = int(_get("SESSION_ALERT_MIN_TURN", "120"))  # 一輪做超過幾秒才回報「做完了」

    # 操作介面 /ui 的通行碼；沒設就不開介面
    ui_token: str = _get("UI_TOKEN", "")

    # 記憶、session、鎖都在這裡。多台機器輪流跑 JARVIS 時，必須指到同一個共享位置（NAS）
    data_dir: Path = Path(_get("DATA_DIR", str(ROOT / "data"))).expanduser()

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_token and self.telegram_owner_id)

    @property
    def retell_enabled(self) -> bool:
        if not self.retell_api_key:
            return False
        if self.call_mode == "web":
            return True  # agent 會在通道建好後自動建立
        has_agent = bool(self.retell_agent_id) or (self.data_dir / "retell.json").exists()
        return has_agent and bool(self.retell_from_number)


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
