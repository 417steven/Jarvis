"""大腦模型的選擇：主人指定哪一個，或 auto（依問題分流）。

auto 的規則刻意保守、不多花一次模型呼叫：
- 只有「主人說的短句、而且看不出要讀信／上網／動主機／寫東西／多步驟」才交給小模型（Haiku）。
- 會讀到外部內容（信件、網頁）或會對外行動的，一律用大模型：小模型比較容易被外部內容帶著走。
- 剛用大模型處理完事情的幾分鐘內，後續短句（「好」「就這樣」）留在大模型，免得事情做到一半換腦。
確認卡片是程式強制的，跟用哪個模型無關。

qwen、mistral：走 LiteLLM 閘道（.env 的 LITELLM_*），一樣用 Claude Code 的迴圈和 jarvis 工具，只是換模型。只有主人指定時才用，auto 不會選到。
LITELLM_CHAT_MODELS 裡的（例如 mistral）閘道不支援 Claude 格式，多經過一層 gwproxy.py 轉換。
"""
from __future__ import annotations

import re
import time

from .config import settings
from .storage import read_json, write_json

FILE = settings.data_dir / "brain.json"

MODELS = {
    "haiku": "claude-haiku-5-5",
    "sonnet": "claude-sonnet-5-6",
    "opus": "claude-opus-5-6",
}
if settings.litellm_url and settings.litellm_key:
    MODELS["qwen"] = settings.litellm_model
    MODELS.update({k: v for k, v in settings.litellm_chat_models.items() if k != "auto" and k not in MODELS})
MODES = ("auto", *MODELS)
_GATEWAY = {v for k, v in MODELS.items() if k not in ("haiku", "sonnet", "opus")}

# 接在 system prompt 後面：這個模型跟 Claude 不一樣的地方
GATEWAY_NOTE = """

# 這次的環境（跟上面衝突時以這裡為準）
- 你沒有 WebSearch。上面凡是說用 WebSearch 的，一律改用 browse_page(query=關鍵字) 搜尋，再用 browse_page(url=…, find=…) 打開看內容。
- 呼叫工具時名稱要寫完整，前面一定有 mcp__jarvis__，例如 mcp__jarvis__browse_page、mcp__jarvis__list_events（上面為了簡短省略了）。
  看到「No such tool available」就是少了前綴：補上再叫一次，不要跟主人說功能壞了。
- 寫中文一律用台灣的繁體字和用語，不要夾雜簡體字，也不要在中文句子裡混英文單字（專有名詞除外）。
- 工具做完才能說做完了；沒有呼叫工具，就不要說已經查過或已經處理。
"""


# 小模型（LITELLM_CHAT_MODELS）查資料會停不下來，一直重開同一頁：再多講兩條
SMALL_NOTE = """- 查網路時：搜尋一次、最多再打開 2 個網頁，就要用手上的資料回答。同一個網址不要開第二次；查不完整就先講查到的，並說哪裡還不確定。
- 一件事最多用 5 次工具。資料夠回答就立刻回答，不用查到完美。
"""


def note(model: str) -> str:
    if not is_gateway(model):
        return ""
    return GATEWAY_NOTE + (SMALL_NOTE if model in settings.litellm_chat_models.values() else "")


class GatewayDown(Exception):
    """閘道連不上或回錯誤，而且這回合還沒動過任何工具：可以安全地改用 Claude 重來。"""


def is_gateway(model: str) -> bool:
    return model in _GATEWAY


_s2t = None


def tidy(text: str) -> str:
    """閘道的模型偶爾夾簡體字：只換掉「繁體裡沒有」的字（Big5 編不出來的），后、里、只、台 這種兩邊都有的不動。"""
    global _s2t

    def one(c: str) -> str:
        try:
            c.encode("big5")
            return "聖" if c == "圣" else c
        except UnicodeEncodeError:
            return _s2t.convert(c)

    try:
        if _s2t is None:
            import opencc

            _s2t = opencc.OpenCC("s2tw")
        return re.sub(r"[\u4e00-\u9fff]", lambda m: one(m.group(0)), text)
    except Exception:  # noqa: BLE001  轉換是錦上添花，壞了就給原文
        return text


def gateway_env(model: str) -> dict[str, str]:
    """只給這個大腦的 Claude Code 子程序用。設定資料夾另外放：主人的 Claude 登入不會被讀到，也就不可能送到閘道。"""
    home = settings.data_dir / "claude_gateway"
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    m, url, key = model, settings.litellm_url, settings.litellm_key
    if model in settings.litellm_chat_models.values():  # 連到 JARVIS 自己的轉換層；閘道的金鑰留在那裡
        from . import gwproxy

        url, key = gwproxy.base_url(), gwproxy.TOKEN
    return {
        "ANTHROPIC_BASE_URL": url, "ANTHROPIC_AUTH_TOKEN": key,
        "ANTHROPIC_API_KEY": "", "CLAUDE_CODE_OAUTH_TOKEN": "", "CLAUDE_CONFIG_DIR": str(home),
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": m, "ANTHROPIC_DEFAULT_SONNET_MODEL": m, "ANTHROPIC_DEFAULT_OPUS_MODEL": m,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1",
        "CLAUDE_CODE_MAX_RETRIES": "1", "API_TIMEOUT_MS": "90000",
    }

SHORT = 60  # 字數以內才考慮小模型
STICKY_SEC = 180  # 大模型回合後這段時間內的後續訊息留在大模型

_HEAVY = re.compile(
    r"信|郵件|寄|回覆|草稿|查|搜尋|上網|新聞|天氣|股|匯率|電話|撥|訂位|預約|主機|伺服器|指令|程式|委派|交辦|任務|進度|"
    r"研究|分析|規劃|計畫|比較|整理|摘要|總結|翻譯|寫|為什麼|怎麼|如何|解釋|建議|記住|記憶|"
    r"\b(?:e?mail|inbox|send|reply|draft|search|look\s*up|google|news|weather|forecast|stock|price|call|phone|book|reserv\w*|"
    r"server|host|command|code|delegate|task|progress|research|analy[sz]\w*|plan|compare|summar\w*|translate|write|"
    r"why|how\s+(?:do|does|did|to|can|should|would)|explain|recommend|suggest|remember)\b|http",
    re.I,
)


def mode() -> str:
    m = (read_json(FILE, {}) or {}).get("mode", "auto")
    return m if m in MODES else "auto"


def set_mode(m: str) -> str:
    m = (m or "").strip().lower()
    if m not in MODES:
        raise ValueError(f"模型只能是：{'、'.join(MODES)}")
    write_json(FILE, {"mode": m})
    return m


def default_model() -> str:
    """auto 模式下「不是簡單問題」時用的模型（.env 的 CLAUDE_MODEL）。"""
    return settings.claude_model


ASK_STICKY_SEC = 900  # 大模型最後是在問主人問題：他的回答（多半很短）也留在大模型，最多等這麼久


def pick(prompt: str, role: str, last_model: str = "", last_time: float = 0.0, asked: bool = False) -> tuple[str, str]:
    """回傳 (模型, 原因)。"""
    if role == "voice" and "（主人正在用語音通話跟你講話" in prompt:  # 網路電話：一律 Haiku，回得快（主人 2026-12-19 指定）
        return MODELS["haiku"], "電話中"
    m = mode()
    if m != "auto":
        return MODELS[m], f"主人指定 {m}"
    big = default_model()
    if role not in ("user", "voice"):
        return big, "系統事件"
    text = prompt.split("\n\n（主人正在用語音", 1)[0].strip()  # 語音回合後面附的說明不算在句子長度裡
    if len(text) > SHORT:
        return big, "句子較長"
    hit = _HEAVY.search(text)
    if hit:
        return big, f"關鍵字「{hit.group(0)}」"
    ago = time.time() - last_time
    if last_model and last_model != MODELS["haiku"] and ago < (ASK_STICKY_SEC if asked else STICKY_SEC):
        return big, "接續剛才的事" if ago < STICKY_SEC else "回答剛才問的問題"
    return MODELS["haiku"], "簡短問答"


def label(model: str) -> str:
    return model.removeprefix("claude-").upper()
