"""監看所有主機上的 Claude Code session，有事主動告訴主人（不呼叫模型、不改任何主機的設定）。

Claude Code 自己會把每個 session 的狀態寫在 ~/.claude/sessions/<pid>.json（busy／idle／waiting…），
live.list_sessions() 已經會讀。這裡每 interval 秒掃一次各主機，只在狀態改變時動作：

- 任何一輪回答完（busy → 不忙了，或兩次掃描之間就做完的短回合）：live.report_turn 通知主人。
  短回合只送文字；Jarvis 問的或做很久的才摘要、念出來、跳卡片。SESSION_ALERT_ALL=false 就只報後者。
- 停在確認視窗（waiting）超過一輪掃描（主人人在旁邊的話自己就按掉了）：Linux 跳 ask_owner 卡片，
  主人選了就替他按（live.answer_prompt，會再三核對畫面才按）；Windows 沒辦法替他按，只通知。
- 做事做到一半 session 不見了：通知可能當掉或被關掉。

閒置時：只有 ssh／PowerShell 讀狀態檔，0 token。回報時最後講的話超過 SUMMARY_OVER 字才用小模型摘要一次。
Jarvis 已經在追的 session（live.watch）和 Jarvis 開的 session（sessions.watch）不重複回報。
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

from . import live, mercury, sessions, tokenuse, win_host, whendone
from .config import settings

log = logging.getLogger(__name__)

SUMMARY_OVER = 400  # 最後講的話超過這麼多字才摘要（呼叫小模型）；以下直接轉貼
WORKING = {"busy", "waiting"}
_reported: dict[str, float] = {}  # session id → 上次回報的時間（跟 sessions.watch 共用，避免同一件事講兩次）
_bg: set[asyncio.Task] = set()

# ---------- 狀態面板：每個 session 現在在做什麼（/api/sessions/board）----------
STUCK_SECS = 600  # 忙碌中但對話紀錄這麼久沒長：開始查是不是卡住了
CHECK_EVERY = 180  # 沒長的期間，每隔這麼久再查一次還有沒有在做事
_board_cur: dict[str, dict] = {}  # 最近一次掃描的結果
_info: dict[str, dict] = {}  # host:id → {state, detail, since}
_gone: dict[str, dict] = {}  # 做到一半不見的：留 30 分鐘
_models: dict[str, list] = {}  # session id → [狀態時間, 模型]：狀態變過才再讀一次紀錄
_reading: set[str] = set()
# 面板分組（主人要求 2026-12-20）：需回覆（含一天內停下來的 BLOCKED）→ 工作中 → 做完 → 其他（失敗、不見、已擱置、IDLE）
_GROUP = {"waiting": 0, "asking": 0, "blocked": 0, "working": 1, "stuck": 1, "finished": 2}
DONE_KEEP = 86400  # 做完超過一天就當閒置
_ORDER = {"waiting": 0, "asking": 1, "blocked": 1.5, "stuck": 2, "failed": 2.5, "shelved": 4.5, "working": 3, "finished": 4, "idle": 5, "gone": 6}


def _set(key: str, state: str, detail: str | None = None, since: float | None = None) -> None:
    i = _info.setdefault(key, {})
    if since or i.get("state") != state:
        i["since"] = since or time.time() * 1000
    i["state"] = state
    if detail is not None:
        i["detail"] = " ".join(detail.split())[:240]


async def _read_models(cur: dict[str, dict]) -> None:
    """每個 session 現在用什麼模型（面板用）。同一台的一次讀完。"""
    todo: dict[str, dict] = {}
    rows = [(e["host"], e["a"]["id"], e["stamp"]) for e in cur.values()]
    rows += [(a["host"], a.get("sessionId") or "", a.get("startedAt")) for a in sessions.BACKGROUND if f"{a['host']}:{a.get('sessionId')}" not in cur]
    for host, sid, stamp in rows:
        old = _models.get(sid)
        if sid and sid not in _reading and (not old or old[0] != stamp or not old[1]):
            todo.setdefault(host, {})[sid] = stamp
    if len(_models) > 400:
        keep = {r[1] for r in rows}
        for k in [k for k in _models if k not in keep]:
            _models.pop(k)

    async def one(host: str, ids: dict) -> None:
        _reading.update(ids)
        try:
            got = await live.models(host, list(ids))
            for m in got.values():
                sessions.note_model(m)
            for sid, stamp in ids.items():
                _models[sid] = [stamp, got.get(sid) or (_models.get(sid) or [0, ""])[1]]
        except Exception as e:  # noqa: BLE001  連不到：下一輪再讀
            log.debug("讀 %s 的模型失敗：%s", host, e)
        finally:
            _reading.difference_update(ids)

    await asyncio.gather(*(one(h, i) for h, i in todo.items()))


def _remember(host: str, a: dict, t: dict | None) -> None:
    """做完一輪：記進專案摘要（見 projects.py）。失敗不影響狀態判斷。"""
    try:
        from . import projects

        projects.note(host, a, t)
        from . import sesschat

        sesschat.progress_turn(host, a, t)  # 主人按了「進度報告」：這一輪就是它的報告
        from . import takeover

        takeover.on_turn(host, a, t)  # Jarvis 接管中的角色：轉達、記狀態、通知主人
    except Exception:  # noqa: BLE001
        log.exception("記專案進度失敗")


async def _remember_last(host: str, a: dict) -> None:
    await asyncio.sleep(3)  # 紀錄檔比狀態晚一點寫完
    _remember(host, a, await _last_turn(host, a["id"]))


def _verdict(t: dict | None) -> tuple[str, str, float | None]:
    """一輪停下來了，算哪一種：(狀態, 內容, 最後講話的時間 ms)。醒著的、睡著的、JARVIS 剛重啟的都用這一套。
    failed 停在 API 錯誤（額度用完、模型連不上…）；idle 主人按停的，或做完超過一天；asking 在問主人；finished 一天內做完的。"""
    if not t:
        return "idle", "", None
    last, since = (t["texts"] or [""])[-1], t["t1"] * 1000 or None
    if t.get("error"):
        return "failed", t["error"], since
    if t.get("stopped"):
        return "idle", last, since
    if ask := live._asks(t):
        return "asking", ask, since
    return "finished" if since and time.time() * 1000 - since < DONE_KEEP * 1000 else "idle", last, since


async def _classify_wait(host: str, a: dict, key: str) -> None:
    """停在一個視窗：是在問主人問題（REPLY），還是等他批准（APPROVE）。看對話紀錄裡有沒有還沒回答的提問。"""
    try:
        t = await _last_turn(host, a["id"])
    except Exception:  # noqa: BLE001  讀不到：先當作等批准，下一輪再讀
        return
    q = "；".join(q for q in ((t or {}).get("asks") or {}).values() if q)
    if q and (_info.get(key) or {}).get("state") == "waiting":
        _set(key, "asking", q)


async def _classify_idle(host: str, a: dict, key: str, after_work: bool) -> None:
    """不忙了：最後一輪是在問主人（asking），還是做完了（finished）／本來就閒著（idle）。"""
    try:
        t = await _last_turn(host, a["id"])
        late = t and (t["t1"] * 1000 < _ms(a.get("statusUpdatedAt")) - 5000 or not t["ended"] and not t["asks"])
        if after_work and late:  # 紀錄檔比狀態晚一點寫完：最後一段話還沒進來，等一下再讀
            await asyncio.sleep(3)
            t = await _last_turn(host, a["id"])
    except Exception:  # noqa: BLE001
        t = None
    if after_work:
        _remember(host, a, t)
    e = _board_cur.get(key)
    if e and e["status"] in WORKING and _ms(e["stamp"]) > _ms(a.get("statusUpdatedAt")):
        return  # 讀的期間又開始忙了（要比時間：這一輪還沒掃完時，_board_cur 裡是上一輪「忙碌中」的舊狀態）
    st, detail, since = _verdict(t)
    if after_work and st == "idle" and not (t or {}).get("stopped"):  # 剛做完，只是紀錄讀不到或沒寫時間
        st, since = "finished", None
    _set(key, st, detail, since)


async def _check_stuck(host: str, a: dict, key: str, e: dict, deliver, tell: bool, only_over: bool = False) -> None:
    """忙碌中但紀錄很久沒長：還在做事（跑很久的指令、背景指令、tmux 裡的工作）就不算卡住；
    連續 STUCK_SECS 都看不出在做事才標成 stuck，通知一次。只讀行程和檔案時間，不呼叫模型。
    這一輪其實早就講完了（狀態檔沒更新，遠端遙控的 session 會這樣）：是閒著等指示，不是卡住。
    only_over：只查「是不是早就講完了」（剛啟動、還不知道紀錄多久沒長的時候用）。"""
    from . import alive

    grow = e["grow_at"]
    mins = round((time.time() - grow) / 60)
    doing = ""
    try:
        size, _ = await live._read(host, a["id"], -1)
        _, tail = await live._read(host, a["id"], max(0, size - 300_000))
        over = live._turn_over(tail)
        if over is not None or only_over:
            now = _board_cur.get(key) or e
            if over is not None and now["status"] == "busy" and now.get("grow_at") == grow:
                now["over"] = e["over"] = True
                _set(key, *_verdict(await _last_turn(host, a["id"])))
            return
        tool, detail = live._pending_tool(tail)
        if tool == "Bash":
            doing = f"執行指令中（{mins} 分鐘）：{detail.split(chr(10))[0]}"
        elif tool in ("Task", "Agent"):
            doing = f"子任務進行中（{mins} 分鐘）"
        else:
            doing = await alive.probe(host, a, tail, STUCK_SECS)
    except Exception as x:  # noqa: BLE001  查不到不等於卡住：維持原狀，下次再查
        log.info("查 %s 是否卡住失敗：%s", key, str(x)[:200])
        return
    now = _board_cur.get(key) or e
    if now["status"] != "busy" or now.get("grow_at") != grow:
        return  # 查的期間又有動靜了
    if doing:
        now["alive_at"] = e["alive_at"] = time.time()
        now["stuck_told"] = e["stuck_told"] = False
        _set(key, "working", doing)
        return
    if time.time() - max(grow, now.get("alive_at") or 0) < STUCK_SECS:
        return  # 剛剛還在做事：可能只是兩步之間，再等等
    _set(key, "stuck", f"{mins} 分鐘沒有動靜" + (f"，停在 {tool}" if tool else ""))
    if tell and not now.get("stuck_told"):
        now["stuck_told"] = e["stuck_told"] = True
        name = str(a.get("name") or a["id"][:8])
        mark(a["id"])
        await deliver(f"⚠️「{name}」（{host}）顯示忙碌中，但已經 {mins} 分鐘沒有任何進度，也沒有看到它的程式在跑，可能卡住了。",
                      f"{live.say_name(name, a['id'])} 好像卡住了，{mins} 分鐘沒有動靜。", [])


_shell: dict[str, dict] = {}  # host:id → {stamp 狀態時間, at 上次查的時間, size 對話紀錄多大, grew 什麼時候變長的, empty 連續幾次看不到東西在跑}


def _shell_over(host: str, a: dict, key: str, p: dict) -> bool:
    """Claude 說背景指令還在跑（shell），狀態卻很久沒變：不能照信，去看對話紀錄和程式。
    （2026-12-23：有一個標了 63 小時，底下一個程式都沒有，面板一直寫 WORKING，「做完叫我」也永遠等不到。）"""
    stamp = a.get("statusUpdatedAt")
    if a.get("status") != "shell" or time.time() * 1000 - _ms(stamp) < STUCK_SECS * 1000:
        _shell.pop(key, None)
        return False
    rec = _shell.get(key)
    if not rec or rec["stamp"] != stamp:  # JARVIS 重啟前就查過沒在做事：先照舊，馬上再確認，不要每次重啟都寫幾分鐘的 WORKING
        known = p.get("stamp") == stamp and p.get("status") == "idle"
        rec = _shell[key] = {"stamp": stamp, "at": 0.0, "size": None, "grew": 0.0, "empty": 2 if known else 0}
    if not rec.get("on"):  # 那台很慢、上一次還沒查完：不要重疊
        rec["on"] = True
        _spawn(_check_shell(host, a, key, rec))
    return rec["empty"] >= 2


async def _check_shell(host: str, a: dict, key: str, rec: dict) -> None:
    from . import alive

    was = rec["empty"] >= 2
    try:
        size, _ = await live._read(host, a["id"], -1)
        if size == rec["size"] and (was or time.time() - rec["at"] < CHECK_EVERY):
            return
        if size != rec["size"]:
            rec["grew"] = time.time()
        rec.update(size=size, at=time.time())
        _, tail = await live._read(host, a["id"], max(0, size - 300_000))
        t = await _last_turn(host, a["id"])
        # 對話比狀態檔新：狀態檔早就沒在更新了（遠端遙控的 session 會這樣），只能看對話紀錄
        frozen = bool(t) and t["t1"] * 1000 > _ms(rec["stamp"]) + 60_000
        over = live._turn_over(tail) is not None or bool((t or {}).get("stopped")) or time.time() - rec["grew"] > STUCK_SECS
        if over and not await alive.probe(host, a, tail, -1 if frozen else STUCK_SECS):  # -1：不看紀錄檔剛剛有沒有寫入，那是它自己這一輪寫的
            rec["empty"] = 2 if frozen or was else rec["empty"] + 1
        else:
            rec["empty"] = 0
    except Exception as x:  # noqa: BLE001  查不到不等於跑完：維持原狀，下次再查
        if time.time() - rec["at"] >= CHECK_EVERY:
            rec["at"] = time.time()
            log.info("查 %s 的背景指令失敗：%s", a["id"], str(x)[:200])
        return
    finally:
        rec["on"] = False
    if _shell.get(key) is not rec or key not in _info:
        return  # 查的期間狀態已經變了
    if not over:
        _set(key, "working", "")
    elif frozen:
        _set(key, *_verdict(t))
    if was != (rec["empty"] >= 2):
        poke()


def _prefs_file():
    return settings.data_dir / "session_board.json"


def _prefs() -> dict:
    from .storage import read_json

    d = read_json(_prefs_file(), {}) or {}
    return {"order": list(d.get("order") or []), "hidden": list(d.get("hidden") or []), "hidden_at": dict(d.get("hidden_at") or {}), "ignored": dict(d.get("ignored") or {}),
            "rename": dict(d.get("rename") or {})}  # rename：主人改名時它正在忙，等它閒下來補做


def _save_prefs(d: dict) -> None:
    from .storage import write_json

    write_json(_prefs_file(), d)


def reorder(ids: list[str]) -> None:
    """主人拖曳後的順序（空的＝回到照狀態自動排）。"""
    _save_prefs({**_prefs(), "order": ids})


ASK = ("waiting", "asking", "blocked", "failed")  # 停著等主人的
_replied: dict[str, float] = {}  # session id → 主人剛在面板上回答的時間：下一次掃描前先當作在做
_dlg: dict[str, tuple] = {}  # session id → (視窗的時間, 選項, 自己打字的方法)：主人看到的就是這一份，按的時候要對得上


def _rename_note(sid: str, p: dict | None) -> None:
    d = _prefs()
    rest = [(k, v) for k, v in d["rename"].items() if k != sid]
    _save_prefs({**d, "rename": dict([*rest, *([(sid, p)] if p else [])][-50:])})


async def rename(sid: str, new: str) -> dict:
    """主人在視窗上改 session 的名稱（在它的畫面打 /rename）。它正在忙就先記著，閒下來自動改。"""
    sessions._check_name(new)
    x = next((b for b in board() if b["id"] == sid), None)
    if not x:
        raise sessions.SessionError("找不到這個 session")
    if x["name"] == new:
        _rename_note(sid, None)
        return {"status": "same"}
    if not x.get("alive"):
        raise sessions.SessionError("它現在沒有開著，改不了名稱：先跟它說句話把它叫起來")
    try:
        r = await live.rename(x["host"], sid, new)
    except live.LiveBusy:
        _rename_note(sid, {"host": x["host"], "new": new, "t": time.time()})
        return {"status": "later", "new": new}
    _rename_note(sid, None)
    poke()
    return {"status": "done", **r}


_renaming = False


async def _apply_renames(cur: dict[str, dict]) -> None:
    """補做還沒改成的名稱。超過一天、或改不了（不是因為忙）就放棄。"""
    global _renaming
    todo = _prefs()["rename"]
    if not todo or _renaming:
        return
    _renaming = True
    try:
        for sid, p in todo.items():
            e = next((e for e in cur.values() if e["a"]["id"] == sid), None)
            if time.time() - p.get("t", 0) > 86400 or (e and e["a"].get("name") == p["new"]):
                _rename_note(sid, None)
            elif e and e["status"] == "idle":
                try:
                    await live.rename(e["host"], sid, p["new"])
                    poke()
                except live.LiveBusy:
                    continue
                except (live.LiveError, sessions.SessionError) as err:
                    log.info("補改名稱沒有成功 %s：%s", sid[:8], err)
                _rename_note(sid, None)
    finally:
        _renaming = False


def _tail(text: str, n: int = 240) -> str:
    """最後 n 個字，從一句話的開頭開始。"""
    t = " ".join(text.split())
    if len(t) <= n:
        return t
    t = t[-n:]
    m = re.search(r"[。！？!?]|\.\s", t[: n // 2])
    return "…" + (t[m.end():].strip() if m else t)


# 編號清單什麼時候算「要主人挑的選項」（其餘都當成報告的重點，不列成選項）：
# 清單前面那一行在問要哪一個／怎麼處理、或寫明是方案／選項；或清單後面有一句在問要哪一個。
_PICK = re.compile(r"哪[一幾]?[個種項樣條邊組點]|哪些|選哪|要選|請選|選一|挑一|擇一|二選一|\bwhich\b|\bchoose\b|\bpick\b|\bprefer\b|\beither\b", re.I)
_HOW = re.compile(r"怎麼(?:處理|做|辦|修|改)|要怎麼|如何處理|how (?:should|would you|do you want)|what should", re.I)
_INTRO = re.compile(r"[兩二三四五幾2-8]\s*[個種條](?:方案|選項|做法|選擇|方向)|(?:方案|選項|選擇)(?:如下|有)|可以選|請選|\boptions?\b|\bchoices?\b|\beither\b", re.I)
_KEYS = re.compile(r"(?<![A-Za-z0-9.])(\d|[A-Ha-h])\s*(?:還是|或是|或者|或|or)\s*(\d|[A-Ha-h])(?![A-Za-z0-9.])", re.I)  # 「1 還是 2」「A 或 B」


def _choices(text: str) -> list[str]:
    """問題裡要主人挑的選項（1. 2. 3. 或 A. B.）：最後連續的那一組，而且看得出是在問「要哪一個」。
    只是把重點編號列出來的報告不算（主人 2026-12-27：session 回報的重點被當成選項）。看不出來就沒有：主人可以自己打字回。"""
    tail = text[-2500:]
    lines = tail.split("\n")
    out, last, first, end = [], None, 0, 0
    for i, x in enumerate(lines):
        m = re.match(r"\s{0,4}(?:[-*]\s+)?\**(?:選項|方案|Option)?\s*(\d|[A-Ha-h])\**[.)、：:．]\**\s+(\S.*)", x)
        if m:
            k = m[1].upper()
            if k in ("1", "A"):
                out, first = [], i
            elif last is None or ord(k) != ord(last) + 1:
                out, last = [], None
                continue
            out.append(f"{k}. " + re.sub(r"[*`]", "", m[2]).strip()[:120])
            last, end = k, i
    if not 2 <= len(out) <= 8 or not re.search(r"[?？]", tail):
        return []
    if sum(1 for o in out if re.search(r"[?？]\s*$", o)) * 2 >= len(out):
        return []  # 每一條自己就是問題：那是好幾個問題，不是選項

    def clean(s: str) -> str:
        return re.sub(r"[*`#>_]", "", s).strip()

    head = next((clean(lines[j]) for j in range(first - 1, -1, -1) if lines[j].strip()), "")
    if re.search(r"[?？]", head) and (_PICK.search(head) or _HOW.search(head)):
        return out
    if re.search(r"[：:]$", head) and _INTRO.search(head):
        return out
    asks = [q for q in re.split(r"(?<=[?？。.!！])|\n", clean("\n".join(lines[end + 1:]))) if re.search(r"[?？]", q)]  # 清單後面的問句
    return out if any(_PICK.search(q) or _KEYS.search(q) for q in asks) else []


async def ask(sid: str) -> dict:
    """這個 session 在等什麼：確認視窗的選項，或它最後說的話。"""
    x = next((b for b in board() if b["id"] == sid), None)
    if not x:
        raise live.LiveError("面板上已經沒有這個 session 了")
    host, e = x["host"], _board_cur.get(x["key"])
    out = {"id": sid, "state": x["state"], "kind": "text", "text": "", "options": [], "free": True, "note": ""}
    if e and e["status"] == "waiting":
        if win_host.is_windows(host):
            return {**out, "kind": "none", "free": False, "text": (await live.waiting_note(host, sid, e["a"])).split("\n")[0], "note": f"{host} 是 Windows，沒辦法從這裡按，要到那台的視窗選"}
        a = next((a for a in await live.list_sessions(host) if a["id"] == sid), None)
        d = await live.dialog(host, a) if a and a.get("status") == "waiting" else None
        if not d:
            return {**out, "kind": "none", "free": False, "text": x["detail"], "note": "畫面上沒看到選項，可能剛剛已經處理掉了"}
        _dlg[sid] = (a.get("statusUpdatedAt"), d["options"], d["free"])
        skip = d["free"][0] if d["free"] and not d["free"][1] else -1  # 「Type something else」由輸入框代替
        return {**out, "kind": "dialog", "text": d["context"], "free": bool(d["free"]), "stamp": str(a.get("statusUpdatedAt")),
                "options": [{"i": i, "label": re.sub(r"^\d+\. ", "", l), "desc": c} for i, (l, c) in enumerate(zip(d["labels"], d["descs"])) if i != skip]}
    t = await _last_turn(host, sid) or {}
    text = t.get("error") or live._asks(t) or "\n\n".join((t.get("texts") or [""])[-2:])
    full = "\n\n".join((t.get("texts") or [""])[-2:])
    return {**out, "text": (full if len(full) > len(text) else text)[-6000:] or x["detail"], "options": [{"i": i, "label": o, "desc": ""} for i, o in enumerate(_choices(full))]}


async def answer(sid: str, action: str, text: str = "", index: int = -1, stamp: str = "") -> str:
    """主人在面板上直接回答：pick 選第幾個、reply 自己打的話、ignore 不理它（到它有新動靜為止）。"""
    from .approvals import broker

    x = next((b for b in board() if b["id"] == sid), None)
    if not x:
        raise live.LiveError("面板上已經沒有這個 session 了")
    host, key, name, e = x["host"], x["key"], x["name"], _board_cur.get(x["key"])
    if action == "ignore":
        d = _prefs()
        _save_prefs({**d, "ignored": dict([*((k, v) for k, v in d["ignored"].items() if k != sid), (sid, str(x["since"] or 0))][-200:])})
        return "先不理它了"
    text = text.strip()
    if e and e["status"] == "waiting":
        got = _dlg.get(sid)
        if not got or str(got[0]) != stamp:
            raise live.LiveError("它的畫面已經變了，重新看一次再選")
        when, opts, free = got
        a = next((a for a in await live.list_sessions(host) if a["id"] == sid), None)
        if not a:
            raise live.LiveError("找不到這個 session 了")
        if action == "reply":
            if not free or not text:
                raise live.LiveError("這個視窗只能選，不能打字" if not free else "沒有內容")
            res = await live.press(host, a, when, opts, free[0], text, free[1])
        else:
            if not 0 <= index < len(opts):
                raise live.LiveError("沒有這個選項")
            res = await live.press(host, a, when, opts, index)
        if not res.startswith("已經替你"):
            _dlg.pop(sid, None)
            raise live.LiveError(res)
        live._elsewhere.add(key)
        broker.drop(key)
        asyncio.get_running_loop().call_later(5, live._elsewhere.discard, key)
        mark(sid)
        said = text or re.sub(r"^\d+\. ", "", opts[index])
    else:
        if not text:
            raise live.LiveError("沒有內容")
        r = await live.talk(host, sid, text, wait=12, owner=True)
        res, said = r["reply"][-1500:] if r["done"] and r["reply"] else "送到了，它回答時會通知你", text
    _replied[sid] = time.time()
    live._notes.append(f"- 主人在面板上直接回答了 {host} 的 session「{name}」：{said[:300]}（已經送出，不用再送）")
    return res


def hide(sid: str) -> None:
    """封存：從 SESSIONS 和專案的清單收起來（session 本身不動），正在工作、停著等他的也收。封存之後又有新的問題要問他，才會回到清單。"""
    d = _prefs()
    hidden = [*[x for x in d["hidden"] if x != sid], sid][-500:]
    _save_prefs({**d, "hidden": hidden, "hidden_at": {**{k: v for k, v in d["hidden_at"].items() if k in hidden}, sid: time.time() * 1000}})


def restore(sid: str) -> None:
    """把封存的 session 放回清單。"""
    d = _prefs()
    _save_prefs({**d, "hidden": [x for x in d["hidden"] if x != sid], "hidden_at": {k: v for k, v in d["hidden_at"].items() if k != sid}})


def hidden_ids() -> set[str]:
    return set(_prefs()["hidden"])


async def remove(sid: str) -> str:
    x = next((b for b in board() if b["id"] == sid), None)
    if not x:
        raise sessions.SessionError("面板上已經沒有這個 session 了")
    if x["state"] == "gone":
        _gone.pop(x["key"], None)
        return "已移除"
    msg = await sessions.remove_session(x["host"], sid, x["kind"] != "interactive")
    _board_cur.pop(x["key"], None)
    sessions.BACKGROUND[:] = [a for a in sessions.BACKGROUND if a.get("sessionId") != sid]
    d = live._load()
    live._save({k: v for k, v in d.items() if v["sid"] != sid})  # 不用再追蹤
    return msg


SHELVE_AFTER = 86400  # 停下來超過一天的 BLOCKED 算「已擱置」
_stopped: dict[str, dict] = {}  # 停著的背景 session id → {t: 最後講話的時間 ms, text: 最後講的話}


async def _note_stopped() -> None:
    """停著（blocked）和睡著（done）的背景 session 是什麼時候停的、停在什麼：讀一次對話紀錄就記住，動起來就忘掉。"""
    live_ids = {e["a"]["id"] for e in _board_cur.values()}
    want = {a["sessionId"]: a for a in sessions.BACKGROUND
            if a.get("state") in ("blocked", "done") and a.get("sessionId") and a["sessionId"] not in live_ids}
    for sid in [s for s in _stopped if s not in want]:
        _stopped.pop(sid)

    async def one(sid: str, a: dict) -> None:
        try:
            t = await _last_turn(a["host"], sid)
        except live.LiveError:
            return  # 那台暫時連不上：下次再讀
        st, text, since = _verdict(t)
        _stopped[sid] = {"t": since or a.get("startedAt") or 0, "text": _tail(text), "state": st}

    await asyncio.gather(*(one(s, a) for s, a in want.items() if s not in _stopped))


_ok: dict[str, float] = {}  # 主機 → 最後一次掃到的時間（開始監看後才有；0＝還沒掃到過）


def down(host: str, stopped: bool = False) -> bool:
    """這台連不上超過 5 分鐘：上面的 session 是什麼狀態不知道，不能說成 CLOSED 或 WORKING。
    stopped：問的是沒有程式在跑的 session，剛啟動、背景清單還沒掃完時也還不知道。"""
    return host in _ok and (time.time() - _ok[host] > 300 or stopped and not sessions.LATEST)


def board(archived: bool | None = False) -> list[dict]:
    """面板上的 session。archived=True：改成回傳主人封存起來的那些（封存之後才問他的，照樣算在面板上，帶 archived）；None：兩種都要。"""
    now = time.time() * 1000
    followed = _followed()
    out = []
    for key, e in _board_cur.items():
        a, i = e["a"], _info.get(key) or {}
        out.append({"key": key, "host": e["host"], "name": str(a.get("name") or a["id"][:8]), "kind": a.get("kind") or "",
                    "state": i.get("state") or "idle", "detail": i.get("detail") or "", "since": i.get("since"),
                    "cwd": a.get("cwd") or "", "followed": a["id"] in followed, "alive": True, "dialog": e["status"] == "waiting", "mid": e["status"] in ("busy", "waiting", "shell") and not e.get("over"),
                    "quiet": bool(e.get("over")) or a.get("status") == "shell" and e["status"] == "idle"})  # quiet：狀態檔說在忙，其實沒有
    for x in out:  # 話講完了、但它開的背景指令還在跑（在問主人的照樣算在等他）
        if _board_cur[x["key"]]["status"] == "shell" and x["state"] not in ASK:
            x.update(state="working", detail=x["detail"] or ("" if x["state"] == "working" else "背景指令執行中"))
    # 沒有程式在跑的背景 session（停在等回覆、失敗…）：sessions.watch 每 5 分鐘掃到的
    seen = {e["a"]["id"] for e in _board_cur.values()}
    for a in sessions.BACKGROUND:
        sid = a.get("sessionId") or a.get("id") or ""
        if not sid or sid in seen:
            continue
        seen.add(sid)
        st = {"blocked": "blocked", "failed": "failed", "error": "failed", "working": "working"}.get(a.get("state") or "", "idle")
        t, since = a.get("startedAt"), None
        detail = time.strftime("%m/%d 開始", time.localtime(t / 1000)) if t else ""
        if st == "blocked":
            stop = _stopped.get(sid) or {}
            since, detail = stop.get("t") or None, stop.get("text") or detail
            if not since or now - since > SHELVE_AFTER * 1000:
                st = "shelved"
        elif a.get("state") == "done":  # 睡著了（程式被收掉，送話給它就會接著做）：看它最後講了什麼，跟醒著的一樣分
            stop = _stopped.get(sid) or {}
            st, since, detail = stop.get("state") or "idle", stop.get("t") or a.get("since"), stop.get("text") or detail
            if st == "asking" and now - (since or 0) > SHELVE_AFTER * 1000:
                st = "shelved"
        out.append({"key": f"{a['host']}:{sid}", "host": a["host"], "name": str(a.get("name") or sid[:8]), "kind": "bg", "state": st,
                    "detail": detail, "since": since, "asleep": a.get("state") == "done",
                    "cwd": a.get("cwd") or "", "followed": sid in followed})
    for key, g in list(_gone.items()):
        if now - g["since"] > 30 * 60 * 1000 or key in _board_cur:
            _gone.pop(key, None)
        else:
            out.append(g)
    for x in out:
        if down(x["host"]):
            x.update(state="offline", detail=x["detail"] or "連不上這台")
    pref = _prefs()
    pos, hidden = {v: n for n, v in enumerate(pref["order"])}, set(pref["hidden"])
    for x in out:
        if x["state"] in ASK:
            sid = x["key"].split(":", 1)[1]
            if pref["ignored"].get(sid) == str(x["since"] or 0):  # 主人說不理它：有新動靜（時間變了）才再提醒
                x["state"] = "shelved"
            elif time.time() - _replied.get(sid, 0) < 45:
                x.update(state="working", detail="收到你的回覆了")
    for x in out:
        x["id"] = x["key"].split(":", 1)[1]
        x["model"] = (_models.get(x["id"]) or [0, ""])[1] or next((m for k, m in sessions.session_models().items() if f"-{k}" in x["name"]), "")
        b = tokenuse.BURN.get(x["id"])
        x["tok"] = [b[p][0] for p in ("day", "week", "month")] if b else None
        if x["id"] in pref["rename"]:
            x["renaming"] = pref["rename"][x["id"]]["new"]  # 等它閒下來要改成的名稱
    out = [x for x in out if not sessions.removed(x["id"], 60)]
    for x in out:
        if x["id"] in hidden:
            x["archived"] = True
    if archived is not None:  # 沒有記封存時間的（舊資料）：一直收著
        out = [x for x in out if (x["id"] in hidden and not (x["state"] in ("waiting", "asking") and (x["since"] or 0) > pref["hidden_at"].get(x["id"], float("inf")))) == archived]
    for x in out:
        if x["state"] == "finished" and x["since"] and now - x["since"] > DONE_KEEP * 1000:
            x["state"] = "idle"
        x["old"] = bool(x.get("asleep")) and x["state"] == "idle" and now - (x["since"] or 0) > DONE_KEEP * 1000  # 只放在專案裡，不擠 SESSIONS
        x["group"] = _GROUP.get(x["state"], 3)
    # 主人拖過：整份清單照主人的順序，不分組（新出現的排最前面）；沒拖過：先照分組，再照狀態
    out.sort(key=lambda x: (pos.get(x["id"], -1) if pos else 0, x["group"], _ORDER.get(x["state"], 9), -(x["since"] or 0)))
    return out


_told: dict[str, float] = {}  # session id → 已經回報到哪個時間點為止的回合


def mark(sid: str, upto: float = 0) -> None:
    if sid:
        _reported[sid] = time.time()
        _told[sid] = max(_told.get(sid, 0), upto or time.time())


def told(sid: str, t1: float) -> bool:
    """這一輪（最後講話的時間 t1）是不是已經回報過。"""
    return bool(t1) and t1 <= _told.get(sid, 0)


def recent(sid: str, within: float = 300) -> bool:
    return bool(sid) and time.time() - _reported.get(sid, 0) < within


def _skip(a: dict) -> bool:
    if a.get("kind") == "print":  # claude -p（信差、單次指令）
        return True
    cwd = str(a.get("cwd") or "").rstrip("/")
    return bool(cwd) and cwd == str(settings.data_dir).rstrip("/")  # JARVIS 自己的大腦


def _followed() -> set[str]:
    try:
        return {v["sid"] for v in live._load().values()}
    except Exception:  # noqa: BLE001
        return set()


def _ms(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


async def _recent_turns(host: str, sid: str) -> list[dict]:
    size, _ = await live._read(host, sid, -1)
    if size <= 0:
        return []
    _, raw = await live._read(host, sid, max(0, size - 600_000))
    turns = live._turns(live._parse_pos(raw + b"\n"))
    if turns and size > 600_000 and not turns[0]["prompt"]:
        turns[0]["cut"] = True  # 這一輪的開頭在更前面：t0 不準，時間會算得太短
    return turns


async def _last_turn(host: str, sid: str) -> dict | None:
    every = await _recent_turns(host, sid)
    turns = [t for t in every if t["texts"] or t["asks"]]
    if turns and every[-1]["prompt"].lstrip().startswith("[Request interrupted"):
        turns[-1]["stopped"] = True  # 主人按停的：不是做完了
    return turns[-1] if turns else None


async def _report_new(host: str, a: dict, since_ms: float, deliver) -> None:
    """回報 since_ms 之後結束的每一輪（最多 3 輪）。狀態先變、紀錄晚一點才寫進去：沒看到就再讀一次。"""
    sid, name = a["id"], str(a.get("name") or a["id"][:8])
    for attempt in range(2):
        try:
            turns = [t for t in await _recent_turns(host, sid)
                     if (t["texts"] or t["asks"]) and (not t["t1"] or t["t1"] * 1000 >= since_ms - 2000)]
        except live.LiveError as e:
            log.info("讀 %s 的對話紀錄失敗：%s", name, e)
            turns = []
        if turns:
            break
        await asyncio.sleep(4)
    for t in turns[-3:]:
        await live.report_turn(host, sid, name, t, deliver)


async def _report_wait(host: str, a: dict, deliver) -> None:
    from . import callrules

    sid, name = a["id"], str(a.get("name") or a["id"][:8])
    callrules.on_session(host, name, sid, "waiting")
    if win_host.is_windows(host):
        note = ""
        try:
            note = await live.waiting_note(host, sid, a)
        except Exception:  # noqa: BLE001
            pass
        what = note.split("\n")[0] if note else f"它停在{a.get('waitingFor') or '確認視窗'}"
        live._notes.append(f"- {host} 的 session「{name}」在等主人決定：{what[:300]}")
        await deliver(f"⏸️「{name}」（{host}）在等你決定：{what[:700]}\n這台是 Windows，沒辦法替你按，請到那台的視窗裡處理。",
                      f"{live.say_name(name, sid)} 在等你決定，要到 {host} 上按。", [])
        return
    try:
        res = await live.answer_prompt(host, a)
    except live.LiveError as e:
        res = f"沒辦法替你按（{e}），請到那台按。"
    await deliver(f"🔐「{name}」（{host}）：{res}", "", [])


def _spawn(coro) -> None:
    t = asyncio.create_task(coro)
    _bg.add(t)

    def done(x: asyncio.Task) -> None:
        _bg.discard(x)
        if not x.cancelled() and x.exception():
            log.error("session 通知失敗", exc_info=x.exception())

    t.add_done_callback(done)


async def _scan(host: str) -> list[dict] | None:
    try:
        return [a for a in await live.list_sessions(host) if not _skip(a)]
    except Exception as e:  # noqa: BLE001  連不到就這一輪不比對（不能當成 session 都不見了）
        log.debug("掃描 %s 失敗：%s", host, e)
        return None


def _state_file():
    return settings.data_dir / "session_alerts.json"


def _load_prev() -> dict[str, dict]:
    """JARVIS 重啟前的狀態（10 分鐘內的才用）：重啟期間答完的也要補報。"""
    from .storage import read_json

    d = read_json(_state_file(), {}) or {}
    if time.time() - float(d.get("t") or 0) > 600:
        return {}
    _told.update(d.get("told") or {})
    _models.update(d.get("models") or {})
    _info.update(d.get("info") or {})  # 誰剛做完、誰在問你：重啟後不要全部變成閒置
    return d.get("prev") or {}


def _save_prev(cur: dict[str, dict]) -> None:
    from .storage import write_json

    keep = ("host", "status", "stamp", "busy_since")
    write_json(_state_file(), {"t": time.time(), "info": _info, "models": _models, "told": {k: v for k, v in _told.items() if v > time.time() - 86400},
                               "prev": {k: {**{x: e.get(x) for x in keep}, "a": {x: e["a"].get(x) for x in ("id", "name", "kind", "cwd")}}
                                        for k, e in cur.items()}})


_poke = asyncio.Event()


def poke() -> None:
    """剛開了新的 session：馬上再掃一次，不要等 30 秒。"""
    _poke.set()


async def watch(deliver, interval: int = 30, min_turn: int = 120) -> None:
    """deliver(text, speak, files)：跟 live.watch 一樣的回報管道（操作介面、念出來、Telegram）。"""
    prev: dict[str, dict] = {}  # host:id → {status, stamp, a, busy_since, wait_seen, wait_done}
    first = True
    _ok.update(dict.fromkeys(settings.session_hosts, 0.0))
    whendone.resume(deliver)
    try:
        prev = _load_prev()
        first = not prev
    except Exception:  # noqa: BLE001
        log.exception("讀取 session 監看狀態失敗")
    while True:
        try:
            hosts = list(settings.session_hosts)
            results = await asyncio.gather(*(_scan(h) for h in hosts))
            followed = _followed()
            now_ms = time.time() * 1000
            cur: dict[str, dict] = {}
            _ok.update({h: time.time() for h, g in zip(hosts, results) if g is not None})
            for host, got in zip(hosts, results):
                if got is None:  # 這台這一輪沒掃到：沿用上次的紀錄
                    cur.update({k: v for k, v in prev.items() if v["host"] == host})
                    continue
                for a in got:
                    key = f"{host}:{a['id']}"
                    st, stamp = "idle" if _shell_over(host, a, key, prev.get(key) or {}) else str(a.get("status") or ""), a.get("statusUpdatedAt")
                    p = prev.get(key) or {}
                    e = {"host": host, "a": a, "status": st, "stamp": stamp,
                         "busy_since": p.get("busy_since"), "wait_seen": p.get("wait_seen"), "wait_done": p.get("wait_done")}
                    sid, name = a["id"], str(a.get("name") or "")
                    quiet = sid in followed  # live.watch 已經在追：它自己會回報
                    if st in WORKING:
                        if not e["busy_since"]:
                            e["busy_since"] = _ms(stamp) or now_ms
                    elif p.get("status") in WORKING and e["busy_since"] and not first:
                        if not quiet:
                            _spawn(_report_new(host, a, e["busy_since"], deliver))
                        e["busy_since"] = None
                    else:
                        e["busy_since"] = None
                        if p and not first and stamp and p.get("stamp") and _ms(stamp) > _ms(p["stamp"]):
                            _spawn(_remember_last(host, a))
                            if st == "idle":
                                _spawn(_classify_idle(host, a, key, True))  # 狀態也要跟著變，不要還停在「等你回覆」
                        if p and not first and not quiet and stamp and p.get("stamp") and _ms(stamp) > _ms(p["stamp"]):
                            _spawn(_report_new(host, a, _ms(p["stamp"]), deliver))  # 兩次掃描之間就答完了
                    # 面板狀態
                    if st == "busy":
                        if (_info.get(key) or {}).get("state") not in ("working", "stuck") and not p.get("over"):
                            _set(key, "working", "")
                    elif st == "waiting":
                        what, i = str(a.get("waitingFor") or "確認視窗"), _info.get(key) or {}
                        if i.get("state") not in ("waiting", "asking") or p.get("stamp") != stamp:
                            _set(key, "waiting", what)
                        if "permission" not in what and _info[key]["state"] == "waiting":
                            _spawn(_classify_wait(host, a, key))
                    elif p.get("status") in WORKING:
                        _set(key, "finished")
                        _spawn(_classify_idle(host, a, key, True))
                    elif key not in _info:
                        _set(key, "idle", since=_ms(stamp) or None)
                        _spawn(_classify_idle(host, a, key, False))
                    if st == "waiting" and e["wait_seen"] != stamp and not quiet:
                        _spawn(live.try_auto(host, a))  # 唯讀指令（ls、cat、git status…）直接放行，不用等一輪
                    if st == "waiting" and not quiet and not first:
                        if e["wait_seen"] != stamp:
                            e["wait_seen"] = stamp  # 第一次看到：先等一輪
                        elif e["wait_done"] != stamp:
                            e["wait_done"] = stamp
                            mark(sid)
                            _spawn(_report_wait(host, a, deliver))
                    elif st == "waiting" and first:
                        e["wait_seen"] = stamp
                    cur[key] = e
            if not first:
                for key, p in prev.items():
                    if key in cur or p["status"] not in WORKING:
                        continue
                    a, host = p["a"], p["host"]
                    sid, name = a["id"], str(a.get("name") or a["id"][:8])
                    if a.get("kind") == "bg" or _skip(a) or sid in _followed() or sessions.removed(sid):
                        continue  # 背景 session 結束由 sessions.watch 回報；信差（claude -p）本來就是送完就結束
                        # （2026-12-21：信差結束被當成「不見了」，觸發主人的電話規則）
                    _gone[key] = {"key": key, "host": host, "name": name, "kind": a.get("kind") or "", "state": "gone",
                                  "detail": "做到一半不見了", "since": now_ms, "cwd": a.get("cwd") or "", "followed": False}
                    mark(sid)
                    from . import callrules

                    callrules.on_session(host, name, sid, "failed")
                    await deliver(f"⚠️「{name}」（{host}）做事做到一半就不見了（可能當掉、被關掉或電腦重開）。", f"{live.say_name(name, sid)} 中途結束了。", [])
            # 忙碌中的 session：看對話紀錄有沒有在長，很久沒長 = 可能卡住
            busy = [(k, e) for k, e in cur.items() if e["status"] == "busy" and e["host"] in {h for h, g in zip(hosts, results) if g is not None}]
            sizes = await asyncio.gather(*(live._read(e["host"], e["a"]["id"], -1) for _, e in busy), return_exceptions=True)
            for (k, e), r in zip(busy, sizes):
                p = prev.get(k) or {}
                if isinstance(r, BaseException):
                    e.update({x: p.get(x) for x in ("size", "grow_at", "stuck_told", "alive_at", "checked_at", "over", "peek")})
                    continue
                if r[0] != p.get("size") or not p.get("grow_at"):
                    e.update(size=r[0], grow_at=time.time(), stuck_told=False)
                    if p.get("over") or ((_info.get(k) or {}).get("state") in ("stuck", "working") and (_info.get(k) or {}).get("detail")):
                        _set(k, "working", "")  # 紀錄又長了：真的在做事
                    if not p.get("grow_at") and e["stamp"] and time.time() * 1000 - _ms(e["stamp"]) > STUCK_SECS * 1000:
                        _spawn(_check_stuck(e["host"], e["a"], k, e, deliver, False, only_over=True))  # 第一次看到、狀態卻很舊
                    continue
                e.update(size=r[0], **{x: p.get(x) for x in ("grow_at", "stuck_told", "alive_at", "checked_at", "over", "peek")})
                if e["over"]:
                    continue  # 這一輪早就講完、之後也沒有新動靜：閒著
                now = time.time()
                if now - e["grow_at"] > 60 and e["peek"] != e["grow_at"] and now * 1000 - _ms(e["stamp"]) > STUCK_SECS * 1000:
                    e["peek"] = e["grow_at"]  # 狀態很久沒更新、對話也停了一分鐘：可能早就講完了，不要等 10 分鐘才改標籤
                    _spawn(_check_stuck(e["host"], e["a"], k, e, deliver, False, only_over=True))
                elif now - e["grow_at"] > STUCK_SECS and now - (e["checked_at"] or 0) > CHECK_EVERY and not first:
                    e["checked_at"] = now
                    a = e["a"]
                    tell = not (a["id"] == settings.dev_session or a.get("name") == settings.dev_session)
                    _spawn(_check_stuck(e["host"], a, k, e, deliver, tell))
            for k in [k for k in _info if k not in cur]:
                _info.pop(k, None)
                _shell.pop(k, None)
            _board_cur.clear()
            _board_cur.update(cur)
            _spawn(_read_models(dict(cur)))
            _spawn(_apply_renames(dict(cur)))
            from . import sesschat

            sesschat.restore([e["a"] for e in cur.values()])  # 程式重開過的：主人選的 effort 排著補回去
            for sid in sesschat.wanted():  # 排著要換的 model／effort：它能打字了（不是停在要選的視窗）就補做
                if any(e["a"]["id"] == sid and e["status"] != "waiting" for e in cur.values()):
                    _spawn(sesschat.apply_wanted(sid))
            await _note_stopped()
            whendone.scan(cur, {h for h, g in zip(hosts, results) if g is not None}, deliver)
            prev, first = cur, False
            _save_prev(cur)
        except Exception:  # noqa: BLE001
            log.exception("session alerts 掃描失敗")
        try:
            await asyncio.wait_for(_poke.wait(), min(interval, mercury.SCAN_SEC) if mercury.on() else interval)
        except asyncio.TimeoutError:
            pass
        _poke.clear()
