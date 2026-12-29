"""Jarvis 講話用哪種語言（預設英文）。

- speech_lang()：目前語言（data/voice.json 的 lang，預設 en）；set_speech_lang("en"/"zh") 切換。
- to_spoken(text)：要念出來的文字。英文模式下，含中文的內容先翻成口語英文（一次性的小模型呼叫，
  不進對話記錄、不用工具），再交給 Lewis 念；翻譯失敗就照原文念。
- voice_hint()：語音對話時附在主人那句話後面的提示（決定大腦直接用哪種語言回）。
"""
from __future__ import annotations

import logging
import re
from collections import OrderedDict

from . import en_text
from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)
VOICE_FILE = settings.data_dir / "voice.json"
_CJK = re.compile(r"[㐀-鿿]")
_cache: OrderedDict[str, str] = OrderedDict()

TRANSLATE_PROMPT = (
    "You turn text from JARVIS, a personal assistant, into what JARVIS will SAY ALOUD in English. "
    "Speak naturally like a polite British butler; address the owner as 'sir' (the source says 老闆). "
    "Chinese proper nouns (roads, streets, districts, stations, shops, restaurants, people, song and event titles): "
    "if there is a widely used English name (Taipei, Kaohsiung, Taipei 101, National Taiwan University), use it; "
    "otherwise KEEP THE ORIGINAL CHINESE CHARACTERS inside the English sentence, e.g. 'Take 忠孝東路 to 公館站, sir.' "
    "They will be pronounced in Mandarin. NEVER write pinyin or any romanisation. Everything else must be English. "
    "Drop markdown, emoji, code and URLs; say numbers and times naturally. Keep it about the same length. "
    "Use British spelling (organise, analyse, colour). "
    "Output ONLY the spoken English, nothing else."
)


def speech_lang() -> str:
    lang = (read_json(VOICE_FILE, {}) or {}).get("lang", "en")
    return lang if lang in ("en", "zh") else "en"


def set_speech_lang(lang: str) -> None:
    if lang not in ("en", "zh"):
        raise ValueError("lang 只能是 en 或 zh")
    data = read_json(VOICE_FILE, {}) or {}
    data["lang"] = lang
    write_json(VOICE_FILE, data)


def voice_hint() -> str:
    base = "\n\n（主人正在用語音跟你對話：回覆要口語，一句話講完，最多兩句；直接講答案或結果，不要開場白、不要交代過程、結尾不要問還需要什麼；不要用 markdown、表格或網址。需要確認的事一樣會跳卡片。這句是語音辨識來的：讀起來不通或接不上前文，多半是聽錯字，先照 skill「聽錯重猜」想，不要照字面硬答。"
    if speech_lang() == "en":
        base += ("這段回覆會被念出來：用英文回答、稱呼 sir；除非主人這次明確要你講中文。念出來的內容不要有網址。"
                 "中文專有名詞（路名、地名、站名、店名、人名、歌名）如果沒有通用的英文名稱，直接寫中文字放在英文句子裡"
                 "（例：Take 忠孝東路 to 公館站, sir.），語音會用中文發音念；絕對不要寫拼音。")
    return base + "）"


# ---------- 傳給主人的文字 → 要念的部分（程式碼、指令、網址、路徑、markdown、emoji 不念） ----------
_FENCE = re.compile(r"```.*?(?:```|$)", re.S)
_INDENTED_CODE = re.compile(r"^(?: {4}|\t).*$", re.M)
_SHELL_LINE = re.compile(r"^\s*(?:\$\s|>>>|sudo\s|cd\s|ssh\s|git\s|pip\s|python3?\s|systemctl\s|bash\s|tmux\s).*$", re.M)
_INLINE_CODE = re.compile(r"`([^`\n]*)`")
_MD_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_URL = re.compile(r"(?:https?://|www\.)\S+|\b[\w.-]+\.(?:com|net|org|io|dev|ai|tw)/\S+")
_PATH = re.compile(r"(?<![\w/])(?:~|\.{1,2})?/[\w.@-]+(?:/[\w.@-]*)+")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF⌀-⏿☀-➿⬀-⯿️‍]")


def _inline(m: re.Match) -> str:
    """行內 code：單一名稱（server2、jarvis）照念；像指令的（有空白、斜線、= 等）不念。"""
    s = m.group(1).strip()
    return s if re.fullmatch(r"[\w.\-]{1,30}", s) and not s.startswith("-") else ""


def voice_text(text: str) -> str:
    """把要傳給主人的訊息整理成要念的文字；沒有可念的內容就回傳空字串。"""
    t = _FENCE.sub("", text or "")
    t = _INDENTED_CODE.sub("", t)
    t = _SHELL_LINE.sub("", t)
    t = _INLINE_CODE.sub(_inline, t)
    t = _MD_LINK.sub(r"\1", t)
    t = _URL.sub("", t)
    t = _PATH.sub("", t)
    t = _EMOJI.sub("", t)
    t = re.sub(r"^\s*([-*_])\s*(?:\1\s*){2,}$", "", t, flags=re.M)  # 分隔線
    t = re.sub(r"[*_~#>]+", " ", t)  # 其餘 markdown 記號；表格、清單由 localvoice.speakable 處理
    t = re.sub(r"[（(]\s*[)）]|[:：]\s*$", "", t, flags=re.M)  # 拿掉東西後留下的空括號、行尾冒號
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n\n", t).strip()
    return t if re.search(r"[A-Za-z0-9㐀-鿿]", t) else ""


async def _translate(text: str) -> str:
    from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, ResultMessage, TextBlock, query

    opts = ClaudeAgentOptions(
        model=settings.speech_model,
        system_prompt=TRANSLATE_PROMPT,
        tools=[],
        allowed_tools=[],
        setting_sources=[],
        max_turns=1,
        cwd=str(settings.data_dir),
    )
    out, texts = "", []
    async for msg in query(prompt=text, options=opts):
        if isinstance(msg, AssistantMessage):
            texts += [b.text for b in msg.content if isinstance(b, TextBlock)]
        elif isinstance(msg, ResultMessage):
            out = msg.result or ""
    return (out or "".join(texts)).strip()


async def to_spoken(text: str) -> str:
    text = (text or "").strip()
    if not text or speech_lang() != "en" or not _CJK.search(text):
        return text
    if en_text.is_english_matrix(text):  # 已經是英文句子，只是夾了中文名字：不用翻，中文名字會用中文念
        return text
    if text in _cache:
        _cache.move_to_end(text)
        return _cache[text]
    try:
        en = await _translate(text[:3000])
    except Exception:  # noqa: BLE001
        from . import lifecycle

        if lifecycle.stopping:  # 關閉中，翻譯用的子程序被關掉了：不是錯誤
            log.info("關閉中，語音翻譯沒做完，照原文念")
        else:
            log.exception("語音翻譯失敗，照原文念")
        return text
    if not en:
        return text
    if _CJK.search(en) and not en_text.is_english_matrix(en):
        return en  # 沒翻乾淨：照念，但不快取
    _cache[text] = en
    while len(_cache) > 200:
        _cache.popitem(last=False)
    return en
