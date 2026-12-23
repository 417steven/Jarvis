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
        self._until: dict[str, list[float]] = {}  # req_id → [等到什麼時候, 最晚, 什麼時候問的]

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
        self._until[req_id] = [now + timeout, now + max(timeout, LONGEST), now]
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
        head = str(self._cards.get(req_id, {}).get("question") or "").strip().split("\n", 1)[0]  # 只看在問什麼，不看信件內容
        index = match_spoken(text, entry[1], f"{head} {self.spoken.get(req_id, '')}")
        if index is None:
            return None, True
        return self.resolve(req_id, str(index), draft), True

    def reply(self, text: str) -> str | None:
        """主人沒按卡片，直接打字或說話回答（輸入框、手機、Telegram）。只有大腦正停下來等這一張、而且聽得出選哪個才算；
        session 的卡片和重啟的卡片（有 tag）不算：那時主人可能是在跟 JARVIS 講別的事。"""
        rids = [r for r, tag in self._tags.items() if not tag]
        if len(rids) != 1 or time.monotonic() - self._until[rids[0]][2] < 2:  # 剛跳出來：這句話是在看到卡片之前講的
            return None
        return self.resolve_spoken(rids[0], text)[0]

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
_NO_ANY = re.compile(r"dont|donot|cancel|nevermind|abort|notnow|notyet|不|取消|算了|別(?:寄|做|送|執行|弄|打|撥|重|急)|先別|等一下|等等", re.I)
_ASKING = re.compile(r"嗎|什麼|怎麼|哪|誰|為什麼|幾|多久|(?:要|是|好|能|可|會)不(?:要|是|好|能|可|會)|what|why|which|who|how|where|when", re.I)
_FILLER = re.compile(r"^(?:jarvis|sir|well|um+|uh+|oh|hey|欸|嗯+|喔|那個|那)+", re.I)
_LATER = re.compile(r"\b(?:later|another time|in a (?:bit|while|moment|minute)|wait|hold on|not yet)\b|晚一?點|待會|等會|等下|等一下|等等|改天|過一?會|還沒", re.I)
_UNSURE = re.compile(r"不知道|不確定|不清楚|不曉得|也許|可能|或許|看情況|^好了啦?$|dontknow|notsure|maybe|perhaps", re.I)
_SEEMS_NO = re.compile(r"\b(?:no problem|not a problem|why not|dont wait|cant wait)\b|(?:不要|不用|別)(?:再?等)了?", re.I)  # 有「不」但其實是同意
# 同意但要改、要晚一點做：照原樣做就錯了，再問一次
_BUT = re.compile(r"\b(?:but|except|instead|change|unless|only|after|before|tomorrow|tonight|(?:minute|min|hour|hr|second)s?)\b|\d|但|不過|可是|改|換|除非|以後|之後|明天|今晚|分鐘|小時", re.I)
_YES_PHRASE = re.compile(
    r"\b(?:go ahead|go for it|of course|by all means|make it (?:so|happen)|lets (?:do (?:it|that|this)|go)|do (?:it|that|so)|send it|please do|i do|sounds (?:good|great|fine)"
    r"|(?:thats|its|that is|it is) (?:fine|right|ok|okay|correct|good)|that works|works for me|fine (?:by|with) me|all right|you (?:can|may)|be my guest|uh huh|mm hmm)\b|^\W*right\W*$", re.I)
_YES_WORD = re.compile(r"yes+|yea+h*|yep|yup|ya|sure|ok|okay|alright|affirmative|absolutely|definitely|certainly|correct|exactly|approved?|confirm(?:ed)?|proceed|fine|go|please"
                       r"|好的?|對的?|是的?|行|嗯+|可以|同意|執行|沒問題|確認|確定|當然|沒錯|做吧|去做|做|要|來吧|麻煩|就這樣|沒意見", re.I)
_YES_FILL = re.compile(r"我(?:剛才|剛剛)?說了?|it|that|this|them|him|her|now|right|away|immediately|just|sir|jarvis|travis|i|im|ill|id|you|we|can|may|will|would|like|want|said|to|and|then|so|well|oh|um+|uh+|hey|the|thing|thanks|thank"
                       r"|very|much|good|great|perfect|do|again|already|yourself|[啊呀喔哦噢吧啦了呢耶欸的你您我請就快去它那掉]|幫我?|直接|馬上|立刻|現在|老闆|謝謝|感謝|這個|一下|自己", re.I)
_ACTS = [re.compile(p, re.I) for p in (  # 卡片在問這件事，主人直接講這個動作：也是同意
    r"\b(?:restart|reboot)\b|重新啟動|重啟|重開", r"\b(?:send|reply)\b|[寄傳送發](?:出去?|過去|給)?", r"\bcall\b|撥出?|打(?:電話|過去|給)?", r"\b(?:delete|remove)\b|刪除?",
    r"\binstall\b|安?裝", r"\bupdate\b|更新", r"\b(?:run|execute)\b|跑", r"\bmerge\b|合併")]


def yes_no(text: str, about: str = "") -> bool | None:
    """主人自然的回答 → 同意 True／不要 False／聽不出來 None（要再問一次，不能當作沒聽到）。
    同意要整句都聽得懂才算：以前只看開頭，「好笑」「對話」「do it later」都被當成同意，真的執行過（2026-12-18、19）。
    about：卡片在問什麼（主人直接講那個動作「restart」「寄出去」也算同意）。"""
    s = _SEEMS_NO.sub(" yes ", re.sub(r"['’]", "", str(text).lower()).replace("-", " "))
    t = _norm(s)
    core = _FILLER.sub("", t) or t
    if not t or len(t) > 60:
        return None
    if _LATER.search(s):
        return False
    if _UNSURE.search(t):
        return None
    if _NO.match(core):
        return False
    if _ASKING.search(core) or _BUT.search(s):
        return None
    if len(core) <= 20 and _NO_ANY.search(core):
        return False
    acts = [r for r in _ACTS if r.search(about)]
    s = _YES_PHRASE.sub(" yes ", s)
    yes = did = odd = 0
    while s := re.sub(r"^[^0-9a-z\u3400-\u9fff]+", "", s):
        en = re.match(r"[0-9a-z]+", s)
        hit = lambda r: r.fullmatch(en[0]) if en else r.match(s)  # noqa: B023,E731  英文要整個字：「yesterday」不是 yes
        if m := next((m for r in acts if (m := hit(r))), None):
            did += 1
        elif m := hit(_YES_WORD):
            yes += 1
        elif not (m := hit(_YES_FILL)):
            m = en or re.match(".", s)
            odd += 1 if m[0] not in ("no", "not", "never", "cant", "stop") else 9
        s = s[m.end():]
    # 「Yes, please, Travis. Yes.」：講了好幾次同意，中間一個字聽錯沒關係
    return True if yes + did and odd <= (1 if yes > 1 and not did else 0) else None


_HEARD = [(re.compile(p), w) for p, w in (
    (r"(?:claude|克勞德)(?=opus|sonnet|haiku)", ""), (r"claude|克勞德|歐普斯|奧普斯|歐帕斯|opis|opes", "opus"), (r"桑尼特|索尼特|十四行詩?|sonet|sonnets", "sonnet"), (r"俳句|海庫|hiku|haikou", "haiku"),
    (r"千問|通義|queen|quen|kwen|gwen|quinn", "qwen"), (r"米斯特(?:拉|羅)?|密斯特(?:拉|羅)?|mistrial|mistro|minstrel|mistrel", "mistral"))]
_ORD = [("第一", "first", "one", "1"), ("第二", "second", "two", "2"), ("第三", "third", "three", "3"), ("第四", "fourth", "four", "4"), ("第五", "fifth", "five", "5")]


def _norm(text: str) -> str:
    return re.sub(r"[^0-9a-z\u3400-\u9fff]", "", str(text).lower().replace("’", "'").replace("'", ""))


def match_spoken(text: str, options: list[str], about: str = "") -> int | None:
    """把主人說的話對到選項編號；聽不出來（或話太長、不像在回答）回傳 None。"""
    t = _norm(text)
    opts = [_norm(o) for o in options]
    # 兩個選項、一個是「做」一個是「不做」：聽是或否
    yes = [i for i, o in enumerate(options) if _YES_OPT.search(o) and not _NO_OPT.search(o)]
    no = [i for i, o in enumerate(options) if _NO_OPT.search(o)]
    if len(options) == 2 and len(yes) == 1 and len(no) == 1:
        v = yes_no(text, f"{about} {options[yes[0]]}")
        part = [i for i, o in enumerate(opts) if len(t) >= (3 if t.isascii() else 2) and t in o]  # 照著選項念
        return (yes if v else no)[0] if v is not None else part[0] if len(part) == 1 else None
    if not t or len(t) > 40:
        return None
    # 好幾個選項、其中一個是取消：聽到「不要」就是取消，不要拿去對別的選項
    stop = no if len(options) > 2 else []
    if len(stop) == 1:
        core = _FILLER.sub("", t) or t
        if _NO.match(core) or (len(core) <= 20 and _NO_ANY.search(core)):
            return stop[0]
        if core.startswith("not"):  # 「not Opus」：只說了不要哪個，再問一次
            return None
    # 選項文字本身（「下午三點」…）
    for rx, word in _HEARD:  # 在選模型：名稱常被聽錯；只說 Claude 就當作 Opus
        if "opus" in opts:
            t = rx.sub(word, t)
    hits = [i for i, o in enumerate(opts) if o and (o in t or (len(t) >= (3 if t.isascii() else 2) and t in o))]
    if len(hits) == 1 and not (len(options) == 2 and (_NO.match(_FILLER.sub("", t) or t) or _NO_ANY.search(t))):
        return hits[0]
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
