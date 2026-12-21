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

from . import live, sessions, win_host, whendone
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
# 面板分組（主人要求 2026-12-20）：需回覆（含一天內停下來的 BLOCKED）→ 工作中 → 做完 → 其他（失敗、不見、已擱置、IDLE）
_GROUP = {"waiting": 0, "asking": 0, "blocked": 0, "working": 1, "stuck": 1, "finished": 2}
DONE_KEEP = 86400  # 做完超過一天就當閒置
_ORDER = {"waiting": 0, "asking": 1, "blocked": 1.5, "stuck": 2, "failed": 2.5, "shelved": 4.5, "working": 3, "finished": 4, "idle": 5, "gone": 6}


def _set(key: str, state: str, detail: str | None = None) -> None:
    i = _info.setdefault(key, {})
    if i.get("state") != state:
        i["since"] = time.time() * 1000
    i["state"] = state
    if detail is not None:
        i["detail"] = " ".join(detail.split())[:240]


def _remember(host: str, a: dict, t: dict | None) -> None:
    """做完一輪：記進專案摘要（見 projects.py）。失敗不影響狀態判斷。"""
    try:
        from . import projects

        projects.note(host, a, t)
    except Exception:  # noqa: BLE001
        log.exception("記專案進度失敗")


async def _remember_last(host: str, a: dict) -> None:
    await asyncio.sleep(3)  # 紀錄檔比狀態晚一點寫完
    _remember(host, a, await _last_turn(host, a["id"]))


async def _classify_idle(host: str, a: dict, key: str, after_work: bool) -> None:
    """不忙了：最後一輪是在問主人（asking），還是做完了（finished）／本來就閒著（idle）。"""
    try:
        t = await _last_turn(host, a["id"])
    except Exception:  # noqa: BLE001
        t = None
    if after_work:
        _remember(host, a, t)
    e = _board_cur.get(key)
    if e and e["status"] in WORKING:
        return  # 讀的期間又開始忙了
    ask = live._asks(t) if t else ""
    if ask:
        _set(key, "asking", ask)
    else:
        _set(key, "finished" if after_work else "idle", ((t or {}).get("texts") or [""])[-1])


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
                _set(key, "asking" if re.search(r"[?？]", over[-160:]) else "idle", over)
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


def _prefs_file():
    return settings.data_dir / "session_board.json"


def _prefs() -> dict:
    from .storage import read_json

    d = read_json(_prefs_file(), {}) or {}
    return {"order": list(d.get("order") or []), "hidden": list(d.get("hidden") or [])}


def _save_prefs(d: dict) -> None:
    from .storage import write_json

    write_json(_prefs_file(), d)


def reorder(ids: list[str]) -> None:
    """主人拖曳後的順序（空的＝回到照狀態自動排）。"""
    _save_prefs({**_prefs(), "order": ids})


def hide(sid: str) -> None:
    d = _prefs()
    _save_prefs({**d, "hidden": [*[x for x in d["hidden"] if x != sid], sid][-200:]})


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
    """停著的背景 session 是什麼時候停的：讀一次對話紀錄就記住，動起來就忘掉。"""
    live_ids = {e["a"]["id"] for e in _board_cur.values()}
    want = {a["sessionId"]: a for a in sessions.BACKGROUND
            if a.get("state") == "blocked" and a.get("sessionId") and a["sessionId"] not in live_ids}
    for sid in [s for s in _stopped if s not in want]:
        _stopped.pop(sid)

    async def one(sid: str, a: dict) -> None:
        try:
            t = await _last_turn(a["host"], sid)
        except live.LiveError:
            return  # 那台暫時連不上：下次再讀
        _stopped[sid] = {"t": ((t or {}).get("t1") or 0) * 1000 or a.get("startedAt") or 0,
                         "text": " ".join(((t or {}).get("texts") or [""])[-1].split())[-240:]}

    await asyncio.gather(*(one(s, a) for s, a in want.items() if s not in _stopped))


def board() -> list[dict]:
    now = time.time() * 1000
    followed = _followed()
    out = []
    for key, e in _board_cur.items():
        a, i = e["a"], _info.get(key) or {}
        out.append({"key": key, "host": e["host"], "name": str(a.get("name") or a["id"][:8]), "kind": a.get("kind") or "",
                    "state": i.get("state") or "idle", "detail": i.get("detail") or "", "since": i.get("since"),
                    "cwd": a.get("cwd") or "", "followed": a["id"] in followed})
    for x in out:  # 話講完了、但它開的背景指令還在跑
        if _board_cur[x["key"]]["status"] == "shell":
            x.update(state="working", detail=x["detail"] or "背景指令執行中")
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
        out.append({"key": f"{a['host']}:{sid}", "host": a["host"], "name": str(a.get("name") or sid[:8]), "kind": "bg", "state": st,
                    "detail": detail, "since": since,
                    "cwd": a.get("cwd") or "", "followed": sid in followed})
    for key, g in list(_gone.items()):
        if now - g["since"] > 30 * 60 * 1000 or key in _board_cur:
            _gone.pop(key, None)
        else:
            out.append(g)
    pref = _prefs()
    pos, hidden = {v: n for n, v in enumerate(pref["order"])}, set(pref["hidden"])
    for x in out:
        x["id"] = x["key"].split(":", 1)[1]
    out = [x for x in out if not sessions.removed(x["id"], 60)
           and (x["id"] not in hidden or x["state"] in ("working", "waiting", "asking", "stuck"))]
    for x in out:
        if x["state"] == "finished" and x["since"] and now - x["since"] > DONE_KEEP * 1000:
            x["state"] = "idle"
        x["group"] = _GROUP.get(x["state"], 3)
    # 先照分組；同一組裡照主人拖的順序（新出現的在前），沒排過的照狀態
    out.sort(key=lambda x: (x["group"], pos.get(x["id"], -1), _ORDER.get(x["state"], 9), -(x["since"] or 0)))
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
    turns = [t for t in await _recent_turns(host, sid) if t["texts"] or t["asks"]]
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
    _info.update(d.get("info") or {})  # 誰剛做完、誰在問你：重啟後不要全部變成閒置
    return d.get("prev") or {}


def _save_prev(cur: dict[str, dict]) -> None:
    from .storage import write_json

    keep = ("host", "status", "stamp", "busy_since")
    write_json(_state_file(), {"t": time.time(), "info": _info, "told": {k: v for k, v in _told.items() if v > time.time() - 86400},
                               "prev": {k: {**{x: e.get(x) for x in keep}, "a": {x: e["a"].get(x) for x in ("id", "name", "kind", "cwd")}}
                                        for k, e in cur.items()}})


async def watch(deliver, interval: int = 30, min_turn: int = 120) -> None:
    """deliver(text, speak, files)：跟 live.watch 一樣的回報管道（操作介面、念出來、Telegram）。"""
    prev: dict[str, dict] = {}  # host:id → {status, stamp, a, busy_since, wait_seen, wait_done}
    first = True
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
            for host, got in zip(hosts, results):
                if got is None:  # 這台這一輪沒掃到：沿用上次的紀錄
                    cur.update({k: v for k, v in prev.items() if v["host"] == host})
                    continue
                for a in got:
                    key = f"{host}:{a['id']}"
                    st, stamp = str(a.get("status") or ""), a.get("statusUpdatedAt")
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
                        if p and not first and not quiet and stamp and p.get("stamp") and _ms(stamp) > _ms(p["stamp"]):
                            _spawn(_report_new(host, a, _ms(p["stamp"]), deliver))  # 兩次掃描之間就答完了
                    # 面板狀態
                    if st == "busy":
                        if (_info.get(key) or {}).get("state") not in ("working", "stuck") and not p.get("over"):
                            _set(key, "working", "")
                    elif st == "waiting":
                        _set(key, "waiting", str(a.get("waitingFor") or "確認視窗"))
                    elif p.get("status") in WORKING:
                        _set(key, "finished")
                        _spawn(_classify_idle(host, a, key, True))
                    elif key not in _info:
                        _set(key, "idle")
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
                    e.update({x: p.get(x) for x in ("size", "grow_at", "stuck_told", "alive_at", "checked_at", "over")})
                    continue
                if r[0] != p.get("size") or not p.get("grow_at"):
                    e.update(size=r[0], grow_at=time.time(), stuck_told=False)
                    if p.get("over") or ((_info.get(k) or {}).get("state") in ("stuck", "working") and (_info.get(k) or {}).get("detail")):
                        _set(k, "working", "")  # 紀錄又長了：真的在做事
                    if not p.get("grow_at") and e["stamp"] and time.time() * 1000 - _ms(e["stamp"]) > STUCK_SECS * 1000:
                        _spawn(_check_stuck(e["host"], e["a"], k, e, deliver, False, only_over=True))  # 第一次看到、狀態卻很舊
                    continue
                e.update(size=r[0], **{x: p.get(x) for x in ("grow_at", "stuck_told", "alive_at", "checked_at", "over")})
                if e["over"]:
                    continue  # 這一輪早就講完、之後也沒有新動靜：閒著
                now = time.time()
                if now - e["grow_at"] > STUCK_SECS and now - (e["checked_at"] or 0) > CHECK_EVERY and not first:
                    e["checked_at"] = now
                    a = e["a"]
                    tell = not (a["id"] == settings.dev_session or a.get("name") == settings.dev_session)
                    _spawn(_check_stuck(e["host"], a, k, e, deliver, tell))
            for k in [k for k in _info if k not in cur]:
                _info.pop(k, None)
            _board_cur.clear()
            _board_cur.update(cur)
            await _note_stopped()
            whendone.scan(cur, {h for h, g in zip(hosts, results) if g is not None}, deliver)
            prev, first = cur, False
            _save_prev(cur)
        except Exception:  # noqa: BLE001
            log.exception("session alerts 掃描失敗")
        await asyncio.sleep(interval)
