"""大腦模型的選擇：主人指定哪一個，或 auto（依問題分流）。

auto 的規則刻意保守、不多花一次模型呼叫：
- 只有「主人說的短句、而且看不出要讀信／上網／動主機／寫東西／多步驟」才交給小模型（Haiku）。
- 會讀到外部內容（信件、網頁）或會對外行動的，一律用大模型：小模型比較容易被外部內容帶著走。
- 剛用大模型處理完事情的幾分鐘內，後續短句（「好」「就這樣」）留在大模型，免得事情做到一半換腦。
確認卡片是程式強制的，跟用哪個模型無關。
"""
from __future__ import annotations

import re
import time

from .config import settings
from .storage import read_json, write_json

FILE = settings.data_dir / "brain.json"

MODELS = {
    "haiku": "claude-haiku-5-5",
    "sonnet": "claude-sonnet-5-5",
    "opus": "claude-opus-5-5",
}
MODES = ("auto", *MODELS)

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


def pick(prompt: str, role: str, last_model: str = "", last_time: float = 0.0) -> tuple[str, str]:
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
    if last_model and last_model != MODELS["haiku"] and time.time() - last_time < STICKY_SEC:
        return big, "接續剛才的事"
    return MODELS["haiku"], "簡短問答"


def label(model: str) -> str:
    return model.removeprefix("claude-").upper()
