"""點 SESSIONS 面板的一個 session：跳出它的對話視窗，主人直接跟它講話（打字或按住光球說話）。

- 看：chatparse 在那台上整理對話紀錄，每次只拿新的部分。
- 說：背景 session 和 tmux 裡的，直接把字打進它的輸入框（跟主人自己打的一樣，不用信差、不耗 token）；
  Windows、或開在主人自己視窗裡的打不進去，改用 live.talk 的信差。停著的用同一個 id 接著跑。
- /model、/effort：打開 Claude Code 的選單、選好後按 s（只用在這個 session）。直接打「/model sonnet」會改掉主人所有新 session 的預設值，所以不用。
- /progress（進度報告）：請它摘要進度；它回完，併進專案摘要（沒有專案就記進記憶），也帶給 Jarvis 的大腦。
- /skill on|off 資料夾：在這個 session 開一個 skill（打 /資料夾 執行一次，規則留在它的對話裡）或請它不要再照著做。
  清單是那台 ~/.claude/skills 裡裝的（JARVIS 的 skill 開了「Session 也用」會同步過去，叫 jarvis-xxx）。
- /stop：按 Esc 中斷它正在做的那一輪（排隊的話會接著跑，所以按到它真的停下來），再清掉被退回輸入框的字。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import secrets
import shlex
import time
from pathlib import Path

from . import chatparse, live, session_alerts, sessions, tokenuse, win_host

_SRC = Path(chatparse.__file__).read_text("utf-8")
_bg: set[asyncio.Task] = set()
_was: dict[str, str] = {}  # session id → 上次看到的狀態
_set: dict[str, dict] = {}  # session id → 在這裡換過的 model／effort（視窗上顯示目前的值）
_progress: dict[str, float] = {}  # session id → 按「進度報告」的時間：它下一次回完就記下來
log = logging.getLogger(__name__)
EFFORTS = ["low", "medium", "high", "xhigh", "max"]
MODELS = {"opus": "Opus", "sonnet": "Sonnet", "haiku": "Haiku", "fable": "Fable"}  # Claude Code 選單裡每一家的第一個＝最新的
CLAUDE_RE = re.compile(r"claude|opus|sonnet|haiku|fable", re.I)
CMD = re.compile(r"^[/／](model|effort|progress|stop|skill)(?:\s+(.*))?$", re.I | re.S)
SKILL_DIR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PROGRESS_ASK = (live.PROGRESS_MARK + "請用 3～6 行條列回報你目前的進度：做完了什麼、正在做什麼、下一步、有沒有卡住或在等主人決定。"
                "只回報，不要開始做新的事。JARVIS 會把它記下來。")

_PRE_SH = sessions.SCREEN_SH + r"""
export LC_ALL=C.UTF-8
T=__T__; HID=__HID__
end() { if [ $HID = 1 ]; then tmux send-keys -t "$T" C-z 2>/dev/null; sleep 0.5; tmux kill-session -t "$T" 2>/dev/null; fi; echo "$1"; exit 0; }
command -v tmux >/dev/null || { echo '##NOTMUX'; exit 0; }
if [ $HID = 1 ]; then
  tmux new-session -d -s "$T" -x 200 -y 50 __ATTACH__ || { echo '##NOPANE'; exit 0; }
  ok=0; for i in $(seq 50); do sleep 0.2; [ "$(tmux display-message -p -t "$T" '#{pane_dead}' 2>/dev/null)" = 0 ] || { echo '##NOPANE'; exit 0; }
    tmux capture-pane -p -t "$T" | grep -q '^[[:space:]]*❯' && ok=$((ok+1)) || ok=0; [ $ok -ge 2 ] && break; done
else
  pp=$(tmux display-message -p -t "$T" '#{pane_pid}' 2>/dev/null); par=$(ps -o ppid= -p __PID__ 2>/dev/null | tr -d ' ')
  [ "$pp" = "__PID__" ] || [ "$pp" = "$par" ] || { echo '##NOPANE'; exit 0; }
fi
case "$(jv_screen "$T")" in '##TRUST'|'##MENU'|'##LIST'|'##BLANK'|'##NOPANE') end '##MENU';; esac
"""
_SAY_SH = _PRE_SH + r"""
before=$(tmux capture-pane -p -t "$T" | cksum)
n=0; while IFS= read -r L || [ -n "$L" ]; do   # 一行一行打、用 Ctrl+J 換行：用貼的會被標成「貼上的內容」，它可能不當成主人說的
  [ $n = 0 ] || tmux send-keys -t "$T" C-j; n=1
  while [ -n "$L" ]; do tmux send-keys -t "$T" -l -- "${L:0:300}" || end '##FAIL'; L=${L:300}; sleep 0.12; done
done < <(echo __B64__ | base64 -d)
sleep 0.5
[ "$before" = "$(tmux capture-pane -p -t "$T" | cksum)" ] && sleep 1
[ "$before" = "$(tmux capture-pane -p -t "$T" | cksum)" ] && end '##FAIL'
tmux send-keys -t "$T" Enter; sleep 0.7
end '##SAID'
"""

# 打開 /effort 或 /model 的選單、移到要的那一格、按 s（只用在這個 session）。effort：先拉到最左再往右 V 格；model：V＝家族名稱
_CTL_SH = _PRE_SH + r"""
W=__WHAT__; V=__VAL__; PAT='Set \(effort level\|model\) to .*this session only'
tmux send-keys -t "$T" -l "/$W" || end '##FAIL'; sleep 0.4; tmux send-keys -t "$T" Enter
want='to adjust'; [ "$W" = model ] && want='Select model'
ok=0; for i in $(seq 25); do sleep 0.2; cap=$(tmux capture-pane -p -t "$T"); case "$cap" in *"$want"*) ok=1; break;; esac; done
[ $ok = 1 ] || { tmux send-keys -t "$T" Escape; sleep 0.4; end '##NOPICK'; }
n0=$(printf '%s\n' "$cap" | grep -c "$PAT")
if [ "$W" = effort ]; then
  for i in 1 2 3 4 5 6; do tmux send-keys -t "$T" Left; sleep 0.06; done
  for i in $(seq "$V"); do tmux send-keys -t "$T" Right; sleep 0.06; done
else
  c=$(printf '%s\n' "$cap" | grep -n '^[[:space:]]*❯ *[0-9]\+\.' | head -1 | cut -d: -f1)
  g=$(printf '%s\n' "$cap" | grep -n "^[[:space:]]*\(❯ *\)\?[0-9]\+\. \+$V [0-9]" | head -1 | cut -d: -f1)
  [ -n "$c" ] && [ -n "$g" ] || { tmux send-keys -t "$T" Escape; sleep 0.4; end '##NOMODEL'; }
  d=$((g-c)); k=Down; [ $d -lt 0 ] && { k=Up; d=$((-d)); }
  for i in $(seq $d); do tmux send-keys -t "$T" $k; sleep 0.06; done
fi
sleep 0.3; tmux send-keys -t "$T" s
for i in $(seq 12); do sleep 0.3; cap=$(tmux capture-pane -p -t "$T")
  [ "$(printf '%s\n' "$cap" | grep -c "$PAT")" -gt "$n0" ] && end "##SET $(printf '%s\n' "$cap" | grep -o "$PAT" | tail -1)"; done
end '##FAIL'
"""

# 停止：一直按 Esc 到它不再顯示「esc to interrupt」；輸入框還有退回來的字才再按兩次清掉（空的時候連按兩次會跳出「回到之前的訊息」選單）
_STOP_SH = _PRE_SH + r"""
for i in 1 2 3 4 5; do
  tmux capture-pane -p -t "$T" | grep -q 'esc to interrupt' || break
  tmux send-keys -t "$T" Escape; sleep 1.2
done
tmux capture-pane -p -t "$T" | grep -q 'esc to interrupt' && end '##BUSY'
tmux send-keys -t "$T" Escape; sleep 0.5
tmux capture-pane -p -t "$T" | grep -q 'esc again to clear' && { tmux send-keys -t "$T" Escape; sleep 0.4; }
end '##STOPPED'
"""


def _find(sid: str) -> dict:
    x = next((b for b in session_alerts.board() if b["id"] == sid), None)
    if not x:
        raise live.LiveError("面板上已經沒有這個 session 了")
    return x


async def _history(host: str, sid: str, off: int, want: int) -> dict:
    if not live.UUID_RE.match(sid):
        raise live.LiveError("session id 格式不對")
    if win_host.is_windows(host):
        if off >= 0:
            size, raw = await live._read(host, sid, off)
            if size >= off:
                return chatparse.since(raw, off)
        size, _ = await live._read(host, sid, -1)
        start = max(0, size - live.MAX_READ + 10_000)
        _, raw = await live._read(host, sid, start)
        size = start + len(raw)
        return chatparse.tail(lambda a, n: raw[a - start:] if a > start else raw, size, want)
    try:
        code, out, err = await sessions.run(host, f"python3 -I - {sid} {int(off)} {int(want)} <<'JVEOF'\n{_SRC}\nJVEOF\n", timeout=30)
    except sessions.SessionError as e:
        raise live.LiveError(str(e)) from None
    if "##CHAT" not in out:
        raise live.LiveError(f"{host}：讀不到對話紀錄（{(err or f'exit {code}').strip()[-200:]}）")
    return json.loads(out.split("##CHAT", 1)[1])


async def view(sid: str, off: int = -1, want: int = 60) -> dict:
    """對話的內容（off 之後的新內容）和現在的狀態。"""
    x = _find(sid)
    live.viewing[sid] = time.time()  # 主人正看著：它講完不用再念、再跳通知
    got, alive = await asyncio.gather(_history(x["host"], sid, off, max(20, min(want, 1500))), live.list_sessions(x["host"]), return_exceptions=True)
    if isinstance(got, BaseException):
        raise got if isinstance(got, live.LiveError) else live.LiveError(str(got)[:300])
    a = next((a for a in alive if a["id"] == sid), None) if isinstance(alive, list) else None
    st = {"busy": "working", "shell": "working", "waiting": "waiting"}.get(str((a or {}).get("status") or ""), "")
    if st == "working" and x.get("quiet"):
        st = ""
    dialog = st == "waiting"
    if x["state"] == "asking" and (dialog and x.get("dialog") or a and a["status"] == "shell"):
        st = "asking"  # 停在問題視窗，或問完了但背景指令還在跑
    if not st:  # 閒著：面板 30 秒才更新一次，剛做完的不要還寫 WORKING
        st = "finished" if a and (x["state"] in ("working", "waiting", "stuck") or x.get("dialog")) else x["state"]
    if _was.get(sid) == "working" and st != "working":
        session_alerts.poke()
    _was[sid] = st
    last = next((i["x"] for i in reversed(got["items"]) if i["k"] == "a"), "")
    return {**got, "id": sid, "name": str((a or {}).get("name") or x["name"]), "host": x["host"], "state": st, "dialog": dialog, "cwd": x["cwd"], "kind": x["kind"], "since": x["since"],
            "tok": x.get("tok") or [0, 0, 0], "live": bool(a), "picked": _set.get(sid) or {}, "choices": session_alerts._choices(last) if st != "working" and last else []}


async def say(sid: str, text: str, voice: bool = False) -> str:
    """把主人的話送進去。回傳怎麼送的（typed／resumed／message）。"""
    text = text.strip()
    if not text:
        raise live.LiveError("沒有要說的話")
    if len(text) > live.MAX_TEXT:
        raise live.LiveError(f"太長了（上限 {live.MAX_TEXT} 字）")
    x = _find(sid)
    host, name = x["host"], x["name"]
    a = next((a for a in await live.list_sessions(host) if a["id"] == sid), None)
    if a and a.get("status") == "waiting":
        raise live.LiveError("它停在一個要選的視窗，先在上面選")
    if voice:
        live.spoken.add(sid)  # 用說的：它回答完會念摘要
    how = ""
    if not a:
        p = live.parked(host, sid)
        if not p:
            raise live.LiveError("這個 session 已經關了，沒辦法再跟它說話")
        await live._resume(host, p, text)
        how = "resumed"
    elif not win_host.is_windows(host):
        pane = str(a.get("tmux") or "").rsplit(".", 1)[-1]
        hidden = not live.PANE_RE.match(pane)
        if not hidden or a.get("kind") == "bg":
            t = "jvchat-" + secrets.token_hex(4) if hidden else pane
            body = text + (" " if text[0] in "/@" or "@" in text.split()[-1] else "")  # 結尾補空格：不要讓 Enter 變成選自動完成的項目
            sh = _SAY_SH.replace("__ATTACH__", shlex.quote(f"env -u CLAUDE_CONFIG_DIR {sessions.CLAUDE} attach {shlex.quote(str(a.get('jobId') or sid[:8]))}"))
            for k, v in (("__T__", shlex.quote(t)), ("__HID__", "1" if hidden else "0"), ("__PID__", str(int(a.get("pid") or 0))), ("__B64__", base64.b64encode(body.encode()).decode())):
                sh = sh.replace(k, v)
            try:
                _, out, _ = await sessions.run(host, sh, timeout=30)
            except sessions.SessionError as e:
                raise live.LiveError(str(e)) from None
            if "##SAID" in out:
                how = "typed"
            elif "##MENU" in out:
                raise live.LiveError("它停在一個要選的畫面，現在打不進去")
    if not how:  # 打不進去的：信差（要十幾秒）
        r = await live.talk(host, sid, text, wait=1, allow_typing=False)
        how = r.get("how") or "message"
    session_alerts._replied[sid] = time.time()
    session_alerts.poke()
    live._notes.append(f"- 主人直接跟 {host} 的 session「{name}」說：{text[:150]}（已經送出，不用再送）")
    return how


# ---------- /model、/effort、/progress ----------
async def command(sid: str, m: re.Match) -> dict:
    what, arg = m[1].lower(), (m[2] or "").strip()
    if what == "stop":
        return {"how": "stop", "msg": await stop(sid)}
    if what == "skill":
        return await skill(sid, arg)
    if what == "progress":
        x = _find(sid)
        try:
            off, _ = await live._read(x["host"], sid, -1)
        except Exception:  # noqa: BLE001
            off = -1
        how = await say(sid, PROGRESS_ASK)
        t0 = _progress[sid] = time.time()
        if off >= 0:
            task = asyncio.create_task(_watch_progress(x["host"], sid, str(x["name"]), off, t0))
            _bg.add(task)
            task.add_done_callback(_bg.discard)
        return {"how": how, "msg": "已請它整理進度；它回完，Jarvis 會記下來"}
    msg = await ctl(sid, what, arg)
    return {"how": "set", "msg": msg, "picked": _set.get(sid) or {}}


async def ctl(sid: str, what: str, value: str) -> str:
    """只換這個 session 的 model 或 effort（從下一輪開始用）。"""
    value = value.lower()
    if what == "effort":
        if value not in EFFORTS:
            raise live.LiveError("effort 要是 " + "、".join(EFFORTS) + " 其中一個，例如 /effort high")
        arg = str(EFFORTS.index(value))
    else:
        fam = next((k for k in MODELS if value.startswith(k)), "")
        if not fam:
            raise live.LiveError("模型要是 " + "、".join(MODELS) + " 其中一個，例如 /model sonnet")
        arg = MODELS[fam]
    x = _find(sid)
    cur = str(x.get("model") or "")
    if cur and not CLAUDE_RE.search(cur):
        raise live.LiveError(f"這個 session 用的是 {cur}，只有 Claude 的 session 能在這裡換")
    x, a, rep = await _pane(sid, stop=False)
    host = x["host"]
    sh = _CTL_SH.replace("__WHAT__", what).replace("__VAL__", shlex.quote(arg))
    for k, v in rep.items():
        sh = sh.replace(k, v)
    try:
        _, out, _ = await sessions.run(host, sh, timeout=40)
    except sessions.SessionError as e:
        raise live.LiveError(str(e)) from None
    if "##SET" not in out:
        raise live.LiveError({"##MENU": "它停在一個要選的畫面，現在打不進去", "##NOMODEL": f"它的模型清單裡沒有 {arg}",
                              "##NOPICK": "沒有叫出選單，等它停下來再試一次"}.get(next((k for k in ("##MENU", "##NOMODEL", "##NOPICK") if k in out), ""), "沒有換成功，再試一次"))
    got = out.split("##SET", 1)[1].strip().splitlines()[0]
    mm = re.search(r"model to (.+?) for this session", got)
    if what == "model":
        _set.setdefault(sid, {})["model"] = mm[1] if mm else arg
    else:
        _set.setdefault(sid, {})["effort"] = value
    live._notes.append(f"- 主人把 {host} 的 session「{x['name']}」的 {what} 換成 {_set[sid][what]}（只有這個 session）")
    return f"{'模型' if what == 'model' else 'effort'}換成 {_set[sid][what]}，只用在這個 session，下一輪開始生效"


async def _pane(sid: str, stop: bool) -> tuple[dict, dict, dict]:
    """打得進去的 session：回傳（面板那一列、list_sessions 那一筆、腳本裡要換掉的值）。"""
    x = _find(sid)
    host = x["host"]
    if win_host.is_windows(host):
        raise live.LiveError("Windows 上的 session 打不進去，" + ("要到那台的視窗裡按 Esc 才停得下來" if stop else "沒辦法在這裡換"))
    a = next((a for a in await live.list_sessions(host) if a["id"] == sid), None)
    if not a:
        raise live.LiveError("這個 session 已經停了" if stop else "這個 session 停著，先跟它說句話讓它跑起來再換")
    if a.get("status") == "waiting":
        raise live.LiveError("它停在一個要選的視窗，" + ("在上面選「No」它就會停" if stop else "先在上面選"))
    if not stop and a.get("status") in ("busy", "shell"):
        raise live.LiveError("它正在做事，等它停下來再換")
    pane = str(a.get("tmux") or "").rsplit(".", 1)[-1]
    hidden = not live.PANE_RE.match(pane)
    if hidden and a.get("kind") != "bg":
        raise live.LiveError("這個 session 開在別的視窗裡，打不進去")
    t = "jvchat-" + secrets.token_hex(4) if hidden else pane
    return x, a, {"__ATTACH__": shlex.quote(f"env -u CLAUDE_CONFIG_DIR {sessions.CLAUDE} attach {shlex.quote(str(a.get('jobId') or sid[:8]))}"),
                  "__T__": shlex.quote(t), "__HID__": "1" if hidden else "0", "__PID__": str(int(a.get("pid") or 0))}


async def stop(sid: str) -> str:
    """叫它停下來：中斷正在做的那一輪，排隊的話也不跑。"""
    x, a, rep = await _pane(sid, stop=True)
    if a.get("status") not in ("busy", "shell"):
        return "它現在沒在做事，不用停"
    sh = _STOP_SH
    for k, v in rep.items():
        sh = sh.replace(k, v)
    try:
        _, out, _ = await sessions.run(x["host"], sh, timeout=40)
    except sessions.SessionError as e:
        raise live.LiveError(str(e)) from None
    if "##STOPPED" not in out:
        raise live.LiveError("按了 Esc 它還在做，再按一次停止試試" if "##BUSY" in out else "它停在一個要選的畫面，現在打不進去")
    session_alerts.poke()
    live._notes.append(f"- 主人叫 {x['host']} 的 session「{x['name']}」停下來了（中斷了正在做的那一輪）")
    return "叫它停下來了：正在做的那一輪中斷了，排隊的話也沒送出"


async def _watch_progress(host: str, sid: str, name: str, off: int, t0: float) -> None:
    """盯著它的紀錄（只讀按下之後新寫的部分），看到進度報告寫完就記下來。
    面板每隔一段時間才掃一次，很快就答完的（例如用信差送到 Windows 的）會漏掉，所以不能只靠 progress_turn。"""
    delay, last = 3.0, None
    while _progress.get(sid) == t0 and time.time() - t0 < 3 * 3600:
        await asyncio.sleep(delay)
        delay = min(delay * 1.4, 30)
        try:
            _, raw = await live._read(host, sid, off)
        except Exception:  # noqa: BLE001  連不到：下一輪再讀
            continue
        hit = [t for t in live._turns(live._parse_pos(raw + b"\n")) if live.PROGRESS_MARK in t["prompt"] and t["texts"]]
        cur = hit[-1] if hit and hit[-1]["ended"] else None
        now = (len(cur["texts"]), cur["t1"]) if cur else None
        if now and now == last:  # 連兩次讀到一樣的：真的寫完了
            progress_turn(host, {"id": sid, "name": name}, cur)
            return
        last = now


def progress_turn(host: str, a: dict, t: dict | None) -> None:
    """session 做完一輪時呼叫（session_alerts._remember）：是主人要的進度報告就記下來。"""
    sid = a["id"]
    t0 = _progress.get(sid)
    if not t0 or not t:
        return
    if time.time() - t0 > 3 * 3600:
        _progress.pop(sid, None)
        return
    if live.PROGRESS_MARK not in (t.get("prompt") or "") or not t.get("texts"):
        return
    _progress.pop(sid, None)
    task = asyncio.create_task(_save_progress(host, a, t))
    _bg.add(task)
    task.add_done_callback(_bg.discard)


async def _save_progress(host: str, a: dict, t: dict) -> None:
    from . import projects
    from .events import bus
    from .memory import memory

    sid, name = a["id"], str(a.get("name") or a["id"][:8])
    flat = " ".join(str(t["texts"][-1]).split())
    it = None
    try:
        it = await projects.fold(sid, extra="<owner>主人按了「進度報告」：news 最後一則是這個 session 剛寫的最新進度，以它為準。</owner>\n")
        if not it:
            d = projects._load()
            it = next((p for p in d["items"] if p["id"] == d["map"].get(sid)), None)
    except Exception:  # noqa: BLE001
        log.exception("進度報告併進專案摘要失敗")
    if not it:  # 沒有歸到專案：記進記憶，同一個 session 只留最新一條
        key = f"[session 進度] {name}（{host}）"
        body = f"{key} {time.strftime('%m/%d %H:%M')}：{flat[:500]}"
        old = next((m for m in memory.all() if m["text"].startswith(key)), None)
        try:
            memory.update(old["id"], body) if old else memory.add(body, "進行中")
        except (ValueError, KeyError) as e:
            bus.publish("notice", text=f"「{name}」的進度沒記進記憶：{e}")
            return
    live._notes.append(f"- {host} 的 session「{name}」剛回報進度（主人按了進度報告，已記下）：{flat[:300]}")
    bus.publish("notice", text=f"已記下「{name}」的進度" + (f"，更新在專案「{it['name']}」" if it else "") + "。")


# ---------- 這個 session 開哪些 skill ----------
_SKILLS_SH = r"""
for f in ~/.claude/skills/*/SKILL.md; do [ -f "$f" ] || continue
  h=$(sed -n '1,20p' "$f")
  printf '%s\t%s\t%s\n' "$(basename "$(dirname "$f")")" "$(grep -m1 '^name:' <<<"$h" | cut -d: -f2-)" "$(grep -m1 '^description:' <<<"$h" | cut -d: -f2- | cut -c1-400)"
done
"""
_SKILLS_PS = r"""[Console]::OutputEncoding=[Text.Encoding]::UTF8
$d = Join-Path $env:USERPROFILE '.claude\skills'
if (Test-Path $d) { Get-ChildItem $d -Directory | ForEach-Object { $f = Join-Path $_.FullName 'SKILL.md'; if (Test-Path $f) {
  $h = Get-Content -Encoding UTF8 -TotalCount 20 $f
  $n = ($h | Where-Object { $_ -match '^name:' } | Select-Object -First 1) -replace '^name:\s*', ''
  $s = ($h | Where-Object { $_ -match '^description:' } | Select-Object -First 1) -replace '^description:\s*', ''
  "$($_.Name)`t$n`t$s" } } }
"""


def _unq(v: str) -> str:
    v = v.strip()
    if v[:1] == '"':
        try:
            return str(json.loads(v))
        except ValueError:
            pass
    return v.strip("'\" ")


async def host_skills(sid: str) -> dict:
    """那台主機裝了哪些 skill，哪些已經在這個 session 開過。"""
    from . import skills

    x = _find(sid)
    host = x["host"]
    try:
        if win_host.is_windows(host):
            _, out, _ = await win_host.ps(host, _SKILLS_PS)
            out = out.decode("utf-8", "replace") if isinstance(out, bytes) else str(out)
        else:
            _, out, _ = await sessions.run(host, _SKILLS_SH, timeout=25)
    except Exception as e:  # noqa: BLE001
        raise live.LiveError(f"{host}：讀不到它的 skill 清單（{str(e)[:150]}）") from None
    mine = {f"jarvis-{s['cmd']}": s["name"] for s in skills.all_skills() if s.get("cmd")}
    on = set((_set.get(sid) or {}).get("skills") or [])
    rows = []
    for line in out.splitlines():
        parts = (line.rstrip("\r").split("\t") + ["", ""])[:3]
        d = parts[0].strip()
        if not SKILL_DIR.match(d):
            continue
        rows.append({"dir": d, "name": _unq(parts[1]) or d, "label": mine.get(d, ""), "desc": _unq(parts[2])[:300], "on": d in on})
    rows.sort(key=lambda r: (not r["label"], r["dir"]))
    return {"host": host, "skills": rows}


async def skill(sid: str, arg: str) -> dict:
    """/skill on 資料夾：打 /資料夾 執行一次；/skill off 資料夾：請它不要再照著做。"""
    act, _, d = arg.partition(" ")
    act, d = act.lower(), d.strip()
    if act not in ("on", "off") or not SKILL_DIR.match(d):
        raise live.LiveError("用法：/skill on 資料夾名稱 或 /skill off 資料夾名稱（按 Skill 按鈕選比較方便）")
    x = _find(sid)
    win = win_host.is_windows(x["host"])
    if act == "on":  # Windows 打不進去，只能用信差傳字：請它自己用 Skill 工具載入
        text = f"請用 Skill 工具載入「{d}」這個 skill，之後照它的規則做。" if win else "/" + d
    else:
        text = f"從現在起不用再照「{d}」這個 skill 的規則做了，其他照常。"
    how = await say(sid, text)
    got = _set.setdefault(sid, {}).setdefault("skills", [])
    if act == "on" and d not in got:
        got.append(d)
    elif act == "off" and d in got:
        got.remove(d)
    return {"how": how, "msg": f"已在這個 session {'開啟' if act == 'on' else '關掉'} {d}", "picked": _set.get(sid) or {}}
