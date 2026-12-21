"""點 SESSIONS 面板的一個 session：跳出它的對話視窗，主人直接跟它講話（打字或按住光球說話）。

- 看：chatparse 在那台上整理對話紀錄，每次只拿新的部分。
- 說：背景 session 和 tmux 裡的，直接把字打進它的輸入框（跟主人自己打的一樣，不用信差、不耗 token）；
  Windows、或開在主人自己視窗裡的打不進去，改用 live.talk 的信差。停著的用同一個 id 接著跑。
"""
from __future__ import annotations

import asyncio
import base64
import json
import secrets
import shlex
import time
from pathlib import Path

from . import chatparse, live, session_alerts, sessions, tokenuse, win_host

_SRC = Path(chatparse.__file__).read_text("utf-8")
_bg: set[asyncio.Task] = set()
_was: dict[str, str] = {}  # session id → 上次看到的狀態

_SAY_SH = sessions.SCREEN_SH + r"""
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
    if not st:  # 閒著：面板 30 秒才更新一次，剛做完的不要還寫 WORKING
        st = "finished" if a and x["state"] in ("working", "waiting", "stuck") else x["state"]
    if _was.get(sid) == "working" and st != "working":
        session_alerts.poke()
    _was[sid] = st
    last = next((i["x"] for i in reversed(got["items"]) if i["k"] == "a"), "")
    return {**got, "id": sid, "name": str((a or {}).get("name") or x["name"]), "host": x["host"], "state": st, "cwd": x["cwd"], "kind": x["kind"], "since": x["since"],
            "tok": x.get("tok") or [0, 0, 0], "live": bool(a), "choices": session_alerts._choices(last) if st != "working" and last else []}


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
