"""讓「通話中的電話 agent」或「大腦」暫停，等你在 Telegram 按按鈕。

Server（Retell function）和 Telegram bot 在同一個 process / event loop，
所以用 asyncio.Future 就能把兩邊接起來。

按鈕的 callback_data 只放「請求 id + 選項編號」，不放選項文字：
Telegram 的上限是 64 bytes，一個中文字就佔 3 bytes。
"""
from __future__ import annotations

import asyncio
import re
import time
import uuid
from typing import Awaitable, Callable

from .config import settings
from .events import bus
from .storage import read_json, write_json

# 等待中的問題也存檔：重開機會把它們中斷，啟動時要讓主人知道
PENDING_FILE = settings.data_dir / "pending_approvals.json"

# 由 telegram_bot 註冊：送出一則帶選項按鈕的訊息 (req_id, question, options)
SendPrompt = Callable[[str, str, list[str]], Awaitable[None]]


YES, NO = "✅ 執行", "❌ 取消"
KEEP, LONGEST = 300, 900  # 主人正在改內容：每次續 5 分鐘，一張卡片最多等 15 分鐘


class ApprovalBroker:
    def __init__(self) -> None:
        self._pending: dict[str, tuple[asyncio.Future[str], list[str]]] = {}
        self.spoken: dict[str, str] = {}  # req_id → 念給主人聽的版本（網路電話中由電話問）
        self._send: SendPrompt | None = None
        self._tags: dict[str, str] = {}  # req_id → 這張卡片在問哪個 session
        self._cards: dict[str, dict] = {}  # req_id → {question, edit?}；edit = {head, text, tail}：text 可以直接在卡片上改
        self._until: dict[str, list[float]] = {}  # req_id → [等到什麼時候, 最晚]

    def register_sender(self, send: SendPrompt) -> None:
        self._send = send

    async def ask(self, question: str, options: list[str], timeout: float = 90, spoken: str = "", tag: str = "", edit: dict | None = None,
                  passive: bool = False) -> str | None:
        """問擁有者一個問題；回傳選到的選項文字，逾時回傳 None。

        spoken：語音對話時念給主人聽的簡短版本（不念全文）；主人口頭回答也算數。
        passive：卡片可能留很久（要不要重啟）：不念出來、不把狀態改成「等你確認」、重啟後不用提。
        edit 有 when：最後一個選項用主人填的時間（restart.parse_when）；這個選項 Telegram 沒有。
        """
        req_id = uuid.uuid4().hex[:8]
        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._pending[req_id] = (fut, options)
        self._tags[req_id] = tag
        self._cards[req_id] = {"question": question, **({"edit": edit} if edit else {})}
        now = time.monotonic()
        self._until[req_id] = [now + timeout, now + max(timeout, LONGEST)]
        if not passive:
            self._persist(req_id, question)
        self.spoken[req_id] = spoken or default_spoken(question, options)
        from . import sipcall

        bus.publish("approval", req_id=req_id, question=question, options=options,
                    spoken=self.spoken[req_id], **({"edit": dict(edit)} if edit else {}), **({"silent": True} if passive or sipcall.in_call() else {}))  # 通話中：電話那頭問，介面不念
        prev_status = bus.state.get("status", "idle")
        from . import timing

        if not passive:
            bus.set_status("waiting", question.splitlines()[0][:80])
            timing.hold(True)  # 等主人按的這段時間另外算
        answer = None
        try:
            if self._send is not None:  # 沒有 Telegram 時只在操作介面上問
                await self._send(req_id, question[:3500], options[: (edit or {}).get("when", len(options))])
            while not fut.done() and (left := self._until[req_id][0] - time.monotonic()) > 0:  # 等的時候期限可能被延長
                await asyncio.wait({fut}, timeout=left)
            answer = fut.result() if fut.done() else None
            return answer
        finally:
            if not passive:
                timing.hold(False)
            self._pending.pop(req_id, None)
            self._tags.pop(req_id, None)
            self._cards.pop(req_id, None)
            self._until.pop(req_id, None)
            self.spoken.pop(req_id, None)
            self._persist(req_id, None)
            new = (edit or {}).get("new")
            bus.publish("approval_done", req_id=req_id, answer=answer, **({"edited": new} if answer == YES and new else {}))
            if not passive:
                bus.set_status(prev_status)

    def drop(self, tag: str) -> None:
        """主人已經在別的地方回答了：把同一件事的卡片收掉（當作沒回答）。"""
        for rid, (fut, _) in self._pending.items():
            if tag and self._tags.get(rid) == tag and not fut.done():
                fut.set_result(None)

    def update(self, tag: str, edit: dict) -> None:
        """卡片還在等的時候，內容變了：只換文字，主人正在填的不動。"""
        for rid in [r for r, t in self._tags.items() if t == tag and "edit" in self._cards.get(r, {})]:
            card = self._cards[rid]
            card["edit"].update(edit)
            card["question"] = f"{edit['head']}\n\n{edit['tail']}"
            bus.send("approval_update", req_id=rid, **card)

    def pending(self) -> list[dict]:
        """給操作介面：目前等你回答的問題。"""
        return [{"req_id": rid, "options": opts, **self._cards.get(rid, {"question": ""})} for rid, (_, opts) in self._pending.items()]

    def keep(self, req_id: str) -> bool:
        """主人正在卡片上改內容：先不要逾時。"""
        u = self._until.get(req_id)
        if u:
            u[0] = max(u[0], min(time.monotonic() + KEEP, u[1]))
        return bool(u)

    def _persist(self, req_id: str, question: str | None) -> None:
        data = read_json(PENDING_FILE, {})
        if question is None:
            data.pop(req_id, None)
        else:
            data[req_id] = {"question": question[:300], "t": time.time()}
        write_json(PENDING_FILE, data)

    @staticmethod
    def take_interrupted() -> list[str]:
        """啟動時呼叫：回傳上次關機時還在等主人回答的問題，並清空。"""
        data = read_json(PENDING_FILE, {})
        if data:
            write_json(PENDING_FILE, {})
        return [v["question"] for v in data.values()]

    async def confirm(self, question: str, timeout: float = 300, spoken: str = "") -> bool:
        """是／否的核准。逾時當作否。"""
        return await self.ask(question, [YES, NO], timeout, spoken) == YES

    async def confirm_text(self, head: str, text: str, tail: str = "", timeout: float = 300, spoken: str = "") -> str | None:
        """要送出一段話之前的核准：主人可以在卡片上直接改內容。回傳最後要送的內容；不同意或逾時是 None。"""
        edit = {"head": head, "text": text, "tail": tail}
        ok = await self.ask(f"{head}\n{text}" + (f"\n\n{tail}" if tail else ""), [YES, NO], timeout, spoken, edit=edit) == YES
        return edit.get("new", text) if ok else None

    def resolve_spoken(self, req_id: str, text: str, draft: str | None = None) -> tuple[str | None, bool]:
        """主人口頭回答。回傳 (選到的選項, 這個問題還在不在)；聽不出是哪個選項時選項是 None。"""
        entry = self._pending.get(req_id)
        if not entry:
            return None, False
        if (when := (self._cards.get(req_id, {}).get("edit") or {}).get("when")) is not None:
            from .restart import parse_when

            return (None, True) if parse_when(text) is None else (self.resolve(req_id, str(when), text), True)
        index = match_spoken(text, entry[1])
        if index is None:
            return None, True
        return self.resolve(req_id, str(index), draft), True

    def resolve(self, req_id: str, index: str, draft: str | None = None) -> str | None:
        """按鈕被按下；回傳選到的選項文字，已逾時或無效則回傳 None。draft：主人在卡片上改過的內容（只有可以改的卡片才收）。"""
        entry = self._pending.get(req_id)
        if not entry:
            return None
        fut, options = entry
        try:
            answer = options[int(index)]
        except (ValueError, IndexError):
            return None
        if fut.done():
            return None
        edit = self._cards.get(req_id, {}).get("edit")
        if edit and int(index) == edit.get("when"):
            edit["new"] = (draft or "").strip()
        elif edit and draft is not None and answer == YES and draft.strip() and draft.strip() != edit["text"].strip():
            edit["new"] = draft.strip()
        fut.set_result(answer)
        return answer



# ---------- 口頭回答 ----------
_YES_OPT = re.compile(r"執行|撥出|同意|確認|好|是|可以|yes|ok|approve|confirm|send|call", re.I)
_NO_OPT = re.compile(r"取消|不|拒絕|否|no|cancel|deny|decline", re.I)
_NO = re.compile(
    r"^(?:no+(?:$|sir|thanks|thankyou|not|way|please|stop|wait)|nope|nah|negative|stop|skip|leaveit|forgetit|wait|holdon|否)", re.I)
# 句子裡任何地方出現否定就當作不同意（寧可多問一次，不要聽錯就做了）
_NO_ANY = re.compile(r"dont|donot|cancel|nevermind|abort|notnow|notyet|不|取消|算了|別(?:寄|做|送|執行|弄|打|撥)|等一下|等等", re.I)
_YES = re.compile(
    r"^(?:yes+|yeah|yep|yup|sure|ok(?:ay)?|alright|allright|goahead|goforit|go$|doit|pleasedo|please|proceed|approved?|confirm(?:ed)?"
    r"|affirmative|sendit|fine|correct|right|absolutely|ofcourse|thatsfine|soundsgood"
    r"|可以|同意|執行|沒問題|確認|確定|做吧|去做|麻煩了|好的|好啊|好吧|對的|是的)", re.I)
_YES_SHORT = re.compile(r"^(?:好|對|是|行|嗯|寄|做)")  # 單一個字的同意：整句要很短才算
_ASKING = re.compile(r"嗎|什麼|怎麼|哪|誰|為什麼|幾|what|why|which|who|how|where|when", re.I)
_FILLER = re.compile(r"^(?:jarvis|sir|well|um+|uh+|oh|hey|欸|嗯+|喔|那個|那)+", re.I)
_HEARD = [(re.compile(p), w) for p, w in (
    (r"(?:claude|克勞德)(?=opus|sonnet|haiku)", ""), (r"claude|克勞德|歐普斯|奧普斯|歐帕斯|opis|opes", "opus"), (r"桑尼特|索尼特|十四行詩?|sonet|sonnets", "sonnet"), (r"俳句|海庫|hiku|haikou", "haiku"),
    (r"千問|通義|queen|quen|kwen|gwen|quinn", "qwen"), (r"米斯特(?:拉|羅)?|密斯特(?:拉|羅)?|mistrial|mistro|minstrel|mistrel", "mistral"))]
_ORD = [("第一", "first", "one", "1"), ("第二", "second", "two", "2"), ("第三", "third", "three", "3"), ("第四", "fourth", "four", "4"), ("第五", "fifth", "five", "5")]


def _norm(text: str) -> str:
    return re.sub(r"[^0-9a-z\u3400-\u9fff]", "", str(text).lower().replace("’", "'").replace("'", ""))


def match_spoken(text: str, options: list[str]) -> int | None:
    """把主人說的話對到選項編號；聽不出來（或話太長、不像在回答）回傳 None。"""
    t = _norm(text)
    if not t or len(t) > 40:
        return None
    # 好幾個選項、其中一個是取消：聽到「不要」就是取消，不要拿去對別的選項
    stop = [i for i, o in enumerate(options) if _NO_OPT.search(o)] if len(options) > 2 else []
    if len(stop) == 1:
        core = _FILLER.sub("", t) or t
        if _NO.match(core) or (len(core) <= 20 and _NO_ANY.search(core)):
            return stop[0]
        if core.startswith("not"):  # 「not Opus」：只說了不要哪個，再問一次
            return None
    # 選項文字本身（「撥出」「取消」「下午三點」…）
    opts = [_norm(o) for o in options]
    for rx, word in _HEARD:  # 在選模型：名稱常被聽錯；只說 Claude 就當作 Opus
        if "opus" in opts:
            t = rx.sub(word, t)
    hits = [i for i, o in enumerate(opts) if o and (o in t or (len(t) >= (3 if t.isascii() else 2) and t in o))]
    if len(hits) == 1 and not (len(options) == 2 and (_NO.match(_FILLER.sub("", t) or t) or _NO_ANY.search(t))):
        return hits[0]
    # 兩個選項、一個是「做」一個是「不做」：聽是或否
    if len(options) == 2:
        yes = [i for i, o in enumerate(options) if _YES_OPT.search(o) and not _NO_OPT.search(o)]
        no = [i for i, o in enumerate(options) if _NO_OPT.search(o)]
        if len(yes) == 1 and len(no) == 1:
            core = _FILLER.sub("", t) or t
            if _NO.match(core) or (len(core) <= 20 and _NO_ANY.search(core)):
                return no[0]
            if _ASKING.search(core):  # 主人在反問，不是在回答
                return None
            if _YES.match(core) or (len(core) <= 6 and _YES_SHORT.match(core)):
                return yes[0]
            return None
    for pick in (lambda w: w[0] in t or w[1] in t, lambda w: w[2] in t or t == w[3]):  # 先認「second」，免得「the second one」被當成 one
        for i, words in enumerate(_ORD[: len(options)]):
            if pick(words):
                return i
    return None


def default_spoken(question: str, options: list[str]) -> str:
    """沒有特別準備口頭版本時：念問題的第一行（拿掉表情符號），不念內容全文。"""
    first = re.sub(r"^[^0-9A-Za-z\u3400-\u9fff]+", "", (question or "").strip().splitlines()[0] if question.strip() else "").strip()
    first = first[:120]
    if len(options) > 2 or (len(options) == 2 and match_spoken("yes", options) is None):
        first += " " + "、".join(re.sub(r"^[^0-9A-Za-z\u3400-\u9fff]+", "", o) for o in options[:4]) + "？"
    return first


broker = ApprovalBroker()
