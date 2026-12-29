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
_set: dict[str, dict] = {}  # session id → 在這裡換過的 model／effort、開的 skill（視窗上顯示目前的值；存檔，重啟還在）
_want: dict[str, dict] = {}  # session id → 現在換不了、排著要換的 {"model": "sonnet", "effort": "high", "t": 時間}（存檔，重啟還在）
_applying: set[str] = set()
_tried: dict[str, float] = {}  # session id → 上次補做的時間（對話視窗每一兩秒問一次，不要一直去打它）
_progress: dict[str, float] = {}  # session id → 按「進度報告」的時間：它下一次回完就記下來
log = logging.getLogger(__name__)
EFFORTS = ["low", "medium", "high", "xhigh", "max"]


class Later(live.LiveError):
    """現在換不了，但等一下可以（它停著、停在要選的視窗）：記下來，等它能打字的時候補做。"""


def _want_file() -> Path:
    from .config import settings

    return settings.data_dir / "session_ctl.json"


def _save_want() -> None:
    from .storage import write_json

    for k in [k for k, v in _want.items() if not ({"model", "effort"} & set(v))]:
        _want.pop(k)
    write_json(_want_file(), _want)


def _load_want() -> None:
    from .storage import read_json

    try:
        d = read_json(_want_file(), {}) or {}
        _want.update({str(k): dict(v) for k, v in d.items() if isinstance(v, dict) and time.time() - float(v.get("t") or 0) < 86400})
    except Exception as e:  # noqa: BLE001
        log.info("讀排著要換的 model／effort 失敗：%s", e)


def _set_file() -> Path:
    from .config import settings

    return settings.data_dir / "session_picked.json"


def _save_set(sid: str = "", a: dict | None = None) -> None:
    """存起來：以前只記在記憶體，JARVIS 一重啟視窗上的 effort 就跑掉（2026-12-28），其實那個 session 還是主人選的值。
    a：剛換過 model／effort 的那個 Claude 程式，記下是哪一支（見 _picked）。"""
    from .storage import write_json

    if sid:
        _set.setdefault(sid, {})["t"] = time.time()
        if a:
            _set[sid]["proc"] = _proc(a)
    for k in [k for k, v in _set.items() if time.time() - float(v.get("t") or 0) > 14 * 86400]:
        _set.pop(k)
    write_json(_set_file(), _set)


def _load_set() -> None:
    from .storage import read_json

    try:
        _set.update({str(k): dict(v) for k, v in (read_json(_set_file(), {}) or {}).items() if isinstance(v, dict)})
    except Exception as e:  # noqa: BLE001
        log.info("讀 session 換過的 model／effort 失敗：%s", e)


def _proc(a: dict) -> list:
    return [a.get("pid"), str(a.get("procStart") or "")]


def _picked(sid: str, a: dict | None = None) -> dict:
    """視窗上顯示的 model／effort。這兩個是「只用在這個 session」，跟著那支 Claude 程式：程式重開（背景 session 停了再被叫起來就是新的一支）
    effort 會回到它開的時候的設定（2026-12-28 實測；叫醒時不能用旗標帶，見 live._resume）。所以看到的不是當初那一支（a）時：effort 排著補回去（換好之前視窗顯示「→ 值」），model 不再顯示選的那個。"""
    d = _set.get(sid) or {}
    if a and d.get("proc") and d["proc"] != _proc(a):
        eff = d.pop("effort", None)
        d.pop("model", None)
        d.pop("proc", None)
        if eff and "effort" not in (_want.get(sid) or {}):
            _want.setdefault(sid, {}).update(effort=eff, t=time.time())
            _save_want()
            log.info("session %s 的程式重開過，effort 回到預設了：排著補回 %s", sid[:8], eff)
        _save_set()
    return {k: v for k, v in d.items() if k not in ("proc", "t")}


def restore(alive: list[dict]) -> None:
    """面板每次掃到的 session：在這裡選過 model／effort 的，看那支程式是不是換了（_picked）。視窗沒開著也要補。"""
    for a in alive:
        if a.get("id") in _set:
            _picked(a["id"], a)


def wanted() -> list[str]:
    return list(_want)

MODELS = {"opus": "Opus", "sonnet": "Sonnet", "haiku": "Haiku", "fable": "Fable"}  # Claude Code 選單裡每一家的第一個＝最新的
CLAUDE_RE = re.compile(r"claude|opus|sonnet|haiku|fable", re.I)
CMD = re.compile(r"^[/／](model|effort|progress|stop|skill)(?:\s+(.*))?$", re.I | re.S)
SKILL_DIR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PROGRESS_ASK = (live.PROGRESS_MARK + "請用 3～6 行條列回報你目前的進度：做完了什麼、正在做什麼、下一步、有沒有卡住或在等主人決定。"
                "只回報，不要開始做新的事。JARVIS 會把它記下來。")

_PRE_SH = sessions.SCREEN_SH + r"""
export LC_ALL=C.UTF-8
T=__T__; HID=__HID__
# 收尾：Ctrl+Z 離開 attach，暫時的 tmux 會自己關（實測約 0.7 秒）。不在這裡等它：結果先回去，背景補一刀以防它沒關
end() { if [ $HID = 1 ]; then tmux send-keys -t "$T" C-z 2>/dev/null; ( sleep 1.5; tmux kill-session -t "$T" 2>/dev/null ) </dev/null >/dev/null 2>&1 & fi; echo "$1"; exit 0; }
command -v tmux >/dev/null || { echo '##NOTMUX'; exit 0; }
if [ $HID = 1 ]; then
  tmux new-session -d -s "$T" -x 200 -y 50 __ATTACH__ || { echo '##NOPANE'; exit 0; }
  ok=0; for i in $(seq 200); do sleep 0.05; [ "$(tmux display-message -p -t "$T" '#{pane_dead}' 2>/dev/null)" = 0 ] || { echo '##NOPANE'; exit 0; }
    tmux capture-pane -p -t "$T" | grep -q '^[[:space:]]*❯' && ok=$((ok+1)) || ok=0; [ $ok -ge 3 ] && break; done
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

# 打開 /effort 或 /model 的選單、移到要的那一格、按 s（只用在這個 session）。effort：先拉到最左再往右 V 格；model：V＝家族名稱。
# 每一步都是「畫面出現了就往下走」：2026-12-28 實測 Claude Code 2.1.358 的選單 0.1～0.2 秒就有反應，以前每步固定等 0.3～0.5 秒，
# 換一次要 1.4～2.1 秒（背景 session 再加接上和收尾約 1.1 秒）。方向鍵一次送完，按 s 之前先看游標真的停在要的那一格
_CTL_SH = _PRE_SH + r"""
W=__WHAT__; V=__VAL__; N=__NAME__; BUSY=__BUSY__
want='Smarter'; ok='Set effort level to [a-z]* (this session only)'
[ "$W" = model ] && { want='Select model'; ok='Set model to .* for this session only'; }
shot() { tmux capture-pane -p -t "$T"; }
low() { printf '%s\n' "$1" | grep -v '^[[:space:]]*$' | tail -16; }   # 畫面最下面那一塊：選單、確認視窗都在這裡
fail() { echo '##SCR'; low "$(shot)" | cut -c1-160; end "$1"; }
keys() { tmux send-keys -t "$T" "$@"; }
rep() { local o= i; for i in $(seq "$2"); do o="$o $1"; done; echo $o; }   # rep Left 3 → Left Left Left
seen() { local n=$1 i; shift; for i in $(seq "$n"); do cap=$(shot); low "$cap" | grep -q "$@" && return 0; sleep 0.05; done; return 1; }   # 最多等 n×0.05 秒
at() {   # effort 的游標停在第幾格（0＝low … 4＝max）：▲ 對到下面哪一個字。畫面認不出來就不印
  local s l pre a c d w i=0 bd=999 best=
  s=$(printf '%s\n' "$1" | grep '▲' | tail -1); l=$(printf '%s\n' "$1" | grep 'low  *medium  *high  *xhigh  *max' | tail -1)
  [ -n "$s" ] && [ -n "$l" ] || return 0
  pre=${s%%▲*}; a=$(( ${#pre} * 2 ))
  for w in low medium ' high' xhigh max; do
    pre=${l%%"$w"*}; c=$(( ${#pre} * 2 + ${#w} - 1 )); [ "$w" = ' high' ] && c=$((c + 1))
    d=$(( a > c ? a - c : c - a )); [ $d -lt $bd ] && { bd=$d; best=$i; }; i=$((i + 1))
  done
  echo "$best"
}
rows() {   # 模型選單：c＝游標在第幾行、g＝要的模型在第幾行。只看選單那一塊：上面的對話裡也會有「❯ 1.」開頭的行（主人的話常常是 1. 開頭）
  blk=$(printf '%s\n' "$1" | awk -v w="$want" 'index($0, w) { n = NR } { l[NR] = $0 } END { for (i = n; i <= NR; i++) print l[i] }')
  c=$(printf '%s\n' "$blk" | grep -n '^[[:space:]]*❯ *[0-9]\+\.' | head -1 | cut -d: -f1)
  g=$(printf '%s\n' "$blk" | grep -n "^[[:space:]]*\(❯ *\)\?[0-9]\+\. \+$V [0-9]" | head -1 | cut -d: -f1)
}
cap=$(shot)
if ! low "$cap" | grep -q "$want"; then   # 選單還沒開。已經開著（之前送的指令這時候才跳出來）就直接選
  keys -l "/$W" || end '##FAIL'
  # 按 Enter 之前先看字是不是真的打在輸入框裡：剛好跳出一個要選的視窗（它要執行指令…）的話，Enter 會變成替主人按「Yes」
  if ! seen 12 "^[[:space:]]*❯ */$W"; then
    # 打在主人還沒送出的字後面：把自己打的那幾個字擦掉，不要留在他的草稿裡
    low "$(shot)" | grep -q "❯ .*/$W[[:space:]]*$" && for i in $(seq $((${#W}+1))); do keys BSpace; done
    [ "$BUSY" = 1 ] && fail '##LATER'; fail '##NOPICK'
  fi
  keys Enter
  if ! seen 100 "$want"; then
    [ "$BUSY" = 1 ] && fail '##LATER'   # 它正在做事：按 Esc 會打斷它，所以什麼都不按
    keys Escape; sleep 0.4; fail '##NOPICK'
  fi
fi
if [ "$W" = effort ]; then
  keys $(rep Left 6) $(rep Right "$V")
  hit=0; for i in $(seq 10); do [ "$(at "$(shot)")" = "$V" ] && { hit=1; break; }; sleep 0.05; done
  if [ $hit = 0 ]; then   # 沒停在那一格、或這一版的畫面認不出來：照舊一個鍵一個鍵按（最後還有「Set effort level to …」那一行把關）
    for i in 1 2 3 4 5 6; do keys Left; sleep 0.06; done
    for i in $(seq "$V"); do keys Right; sleep 0.06; done
    sleep 0.3
  fi
else
  rows "$cap"
  [ -n "$c" ] && [ -n "$g" ] || { sleep 0.15; rows "$(shot)"; }   # 可能剛好抓到畫到一半的畫面：再看一次
  printf '%s\n' "$blk" | grep -o '[0-9]\+\. \+[A-Z][a-z]\+ [0-9][0-9.]*' | sed 's/^[0-9. ]*/##ROW /'
  [ -n "$c" ] && [ -n "$g" ] || { keys Escape; sleep 0.4; fail '##NOMODEL'; }
  if [ "$c" != "$g" ]; then
    d=$((g-c)); k=Down; [ $d -lt 0 ] && { k=Up; d=$((-d)); }
    keys $(rep $k $d)
    hit=0; for i in $(seq 10); do rows "$(shot)"; [ -n "$c" ] && [ "$c" = "$g" ] && { hit=1; break; }; sleep 0.05; done
    if [ $hit = 0 ] && [ -n "$c" ] && [ -n "$g" ]; then   # 沒到位：剩下的一個鍵一個鍵按
      d=$((g-c)); k=Down; [ $d -lt 0 ] && { k=Up; d=$((-d)); }
      for i in $(seq $d); do keys $k; sleep 0.06; done
      sleep 0.3
    fi
  fi
fi
low "$(shot)" | grep -q "$want" || fail '##ASK'   # 選單不見了（被別的視窗蓋掉）：不按
keys s
asked=0; held=0; gone=0
for i in $(seq 150); do sleep 0.05; cap=$(shot); b=$(low "$cap")
  printf '%s\n' "$b" | grep -q "$want" && { gone=0; continue; }   # 選單還開著
  if printf '%s\n' "$b" | grep -q 'enter to confirm'; then
    gone=0
    # 換模型、它的快取還熱著：Claude Code 會多問一次「Switch model?」（下一次回答要重讀整段對話）。主人已經說要換：
    # 游標停在「Yes, switch to 那個模型」才按 Enter。其他要選的視窗（它要執行指令的確認…）一律不碰
    if [ $asked = 0 ]; then
      sleep 0.15; cap=$(shot); b=$(low "$cap")   # 可能才畫到一半：等它畫完再判斷
      if [ "$W" = model ] && printf '%s\n' "$b" | grep -q 'Switch model?' && printf '%s\n' "$b" | grep -q "❯ *1\. *Yes, switch to $V "; then
        keys Enter; asked=1; echo '##YES'; continue
      fi
      printf '%s\n' "$b" | grep -q 'enter to confirm' || continue
    fi
    held=$((held+1)); [ $asked = 1 ] && [ $held -le 36 ] && continue
    fail '##ASK'
  fi
  # 選單關掉之後連三次（0.15 秒）都沒有跳出確認視窗才算數：畫面上可能還留著上一次換成同一個的那一行
  gone=$((gone+1)); [ $gone -ge 3 ] || continue
  last=$(printf '%s\n' "$cap" | grep -o "$ok" | tail -1)
  case "$last" in *" to $N "*) end "##SET $last";; esac
done
fail '##FAIL'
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
    x = next((b for b in session_alerts.board(None) if b["id"] == sid), None)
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
    if _want.get(sid) and a and a.get("status") != "waiting" and time.time() - _tried.get(sid, 0) > 20:
        _spawn(apply_wanted(sid))  # 排著要換的 model／effort：它能打字了就補做
    from . import claudelogin

    return {**got, "acct": claudelogin.of_session(x["host"], sid), "id": sid, "name": str((a or {}).get("name") or x["name"]), "host": x["host"], "state": st, "dialog": dialog, "cwd": x["cwd"], "kind": x["kind"], "since": x["since"],
            "tok": x.get("tok") or [0, 0, 0], "live": bool(a), "picked": _picked(sid, a), "want": _wants(sid), "vers": sessions.claude_versions(), "choices": session_alerts._choices(last) if st != "working" and last else []}


async def say(sid: str, text: str, voice: bool = False, owner: bool = False) -> str:
    """把話送進去。回傳怎麼送的（typed／resumed／message）。owner：主人自己在視窗打的或說的（進度報告、skill、接管的話是程式寫的，不算）。"""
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
    if a and _want.get(sid):
        await apply_wanted(sid)  # 先把排著的 model／effort 換好，這則訊息就會用新的
    if not a:
        p = live.parked(host, sid)
        if not p:
            raise live.LiveError("這個 session 已經關了，沒辦法再跟它說話")
        await live._resume(host, p, text)
        how = "resumed"
        if _want.get(sid):
            _spawn(apply_wanted(sid, after=8))  # 它醒來之後再換
    elif not win_host.is_windows(host):
        pane = str(a.get("tmux") or "").rsplit(".", 1)[-1]
        hidden = not live.PANE_RE.match(pane)
        if not hidden or a.get("kind") == "bg":
            t = "jvchat-" + secrets.token_hex(4) if hidden else pane
            body = text + (" " if text[0] in "/@" or "@" in text.split()[-1] else "")  # 結尾補空格：不要讓 Enter 變成選自動完成的項目
            sh = _SAY_SH.replace("__ATTACH__", shlex.quote(sessions.attach_cmd(sid, str(a.get('jobId') or sid[:8]))))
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
        r = await live.talk(host, sid, text, wait=1, allow_typing=False, owner=owner)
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
    return {"how": "set", "msg": msg, "picked": _picked(sid), "want": _wants(sid)}


def _wants(sid: str) -> dict:
    return {k: v for k, v in (_want.get(sid) or {}).items() if k != "t"}


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _bg.add(task)
    task.add_done_callback(_bg.discard)


async def apply_wanted(sid: str, after: float = 0) -> None:
    """補做排著的 model／effort。還是不行就留著下次再試；超過一天、或真的換不了就放棄，跟主人說一聲。"""
    from .events import bus

    if sid in _applying or not _want.get(sid):
        return
    _applying.add(sid)
    try:
        if after:
            await asyncio.sleep(after)
        _tried[sid] = time.time()
        w = _want.get(sid) or {}
        if time.time() - float(w.get("t") or 0) > 86400:
            _want.pop(sid, None)
        for what in ("model", "effort"):
            if what not in (_want.get(sid) or {}):
                continue
            try:
                msg = await ctl(sid, what, _want[sid][what], queued=True)
                bus.publish("notice", text=f"排著的設定換好了：{msg}")
            except Later:
                break
            except (live.LiveError, sessions.SessionError) as e:
                (_want.get(sid) or {}).pop(what, None)
                bus.publish("notice", text=f"排著要換的 {what} 沒有換成：{str(e)[:200]}")
        _save_want()
    finally:
        _applying.discard(sid)


async def ctl(sid: str, what: str, value: str, queued: bool = False) -> str:
    """只換這個 session 的 model 或 effort。它正在做事也能換（2026-12-26 實測：選單照樣跳出來；模型從這一輪的下一步開始用，effort 從下一則訊息開始）。
    現在打不進去（它停著、停在要選的視窗）就記下來，等它能打字的時候補做（apply_wanted）；queued=True 是補做的那一次，不再重排。"""
    value = value.lower()
    if what == "effort":
        if value not in EFFORTS:
            raise live.LiveError("effort 要是 " + "、".join(EFFORTS) + " 其中一個，例如 /effort high")
        arg, name, keep, label = str(EFFORTS.index(value)), value, value, value
    else:
        fam = next((k for k in MODELS if value.startswith(k)), "")
        if not fam:
            raise live.LiveError("模型要是 " + "、".join(MODELS) + " 其中一個，例如 /model sonnet")
        arg = name = MODELS[fam]
        keep, label = fam, f"{arg} {sessions.claude_versions().get(fam, '')}".strip()
    x = _find(sid)
    cur = str(x.get("model") or "")
    if cur and not CLAUDE_RE.search(cur):
        raise live.LiveError(f"這個 session 用的是 {cur}，只有 Claude 的 session 能在這裡換")
    if not queued and what in (_want.get(sid) or {}):  # 主人又選了一次：以這次為準
        _want[sid].pop(what, None)
        _save_want()
    busy = False
    try:
        x, a, rep = await _pane(sid, stop=False)
        host, busy = x["host"], a.get("status") in ("busy", "shell")
        sh = _CTL_SH.replace("__WHAT__", what).replace("__VAL__", shlex.quote(arg)).replace("__NAME__", shlex.quote(name)).replace("__BUSY__", "1" if busy else "0")
        for k, v in rep.items():
            sh = sh.replace(k, v)
        try:
            _, out, _ = await sessions.run(host, sh, timeout=45)
        except sessions.SessionError as e:
            raise live.LiveError(str(e)) from None
        if "##YES" in out:
            log.info("換 %s 的模型：它問「Switch model?」（快取還熱），已經回答要換", x["name"])
        for row in re.findall(r"##ROW (.+)", out):
            sessions.note_model(row)  # 選單上寫的版本（Sonnet 5.6…）
        if "##SET" not in out:
            why = next((k for k in ("##LATER", "##MENU", "##ASK", "##NOMODEL", "##NOPICK") if k in out), "##FAIL")
            log.info("換 %s 的 %s 沒有成功（%s）：%s", x["name"], what, why, out.split("##SCR", 1)[1][:1200].strip() if "##SCR" in out else "")
            if why == "##LATER":
                raise Later("它正在做事，選單沒有跳出來")
            if why == "##MENU":
                raise Later("它停在一個要選的畫面")
            raise live.LiveError({"##ASK": "它跳出一個要選的視窗，我沒有動它：到它的視窗看一下", "##NOMODEL": f"它的模型清單裡沒有 {arg}",
                                  "##NOPICK": "沒有叫出選單，再試一次"}.get(why, "沒有換成功，再試一次"))
    except Later as e:
        if queued:
            raise
        _want.setdefault(sid, {}).update({what: keep, "t": time.time()})
        _save_want()
        return f"{e}：等它能換的時候，會自動換成 {label}"
    got = out.split("##SET", 1)[1].strip().splitlines()[0]
    mm = re.search(r"model to (.+?) for this session", got)
    if what == "model":
        _set.setdefault(sid, {})["model"] = mm[1] if mm else arg
        sessions.note_model(_set[sid]["model"])
    else:
        _set.setdefault(sid, {})["effort"] = value
    _save_set(sid, a)
    if what in (_want.get(sid) or {}):
        _want[sid].pop(what, None)
        _save_want()
    live._notes.append(f"- 主人把 {host} 的 session「{x['name']}」的 {what} 換成 {_set[sid][what]}（只有這個 session）")
    when = ("它手上這一輪接下來的步驟就會用" if busy else "下一則訊息開始用") if what == "model" else "下一則訊息開始用"
    return f"{'模型' if what == 'model' else 'effort'}換成 {_set[sid][what]}（只有這個 session），{when}"


async def _pane(sid: str, stop: bool) -> tuple[dict, dict, dict]:
    """打得進去的 session：回傳（面板那一列、list_sessions 那一筆、腳本裡要換掉的值）。"""
    x = _find(sid)
    host = x["host"]
    if win_host.is_windows(host):
        raise live.LiveError("Windows 上的 session 打不進去，" + ("要到那台的視窗裡按 Esc 才停得下來" if stop else "沒辦法在這裡換"))
    a = next((a for a in await live.list_sessions(host) if a["id"] == sid), None)
    if not a:
        if stop or not live.parked(host, sid):
            raise live.LiveError("這個 session 已經停了" if stop else "這個 session 已經關了，沒辦法換")
        raise Later("這個 session 現在停著")
    if a.get("status") == "waiting":
        if stop:
            raise live.LiveError("它停在一個要選的視窗，在上面選「No」它就會停")
        raise Later("它停在一個要選的視窗")
    pane = str(a.get("tmux") or "").rsplit(".", 1)[-1]
    hidden = not live.PANE_RE.match(pane)
    if hidden and a.get("kind") != "bg":
        raise live.LiveError("這個 session 開在別的視窗裡，打不進去")
    t = "jvchat-" + secrets.token_hex(4) if hidden else pane
    return x, a, {"__ATTACH__": shlex.quote(sessions.attach_cmd(sid, str(a.get('jobId') or sid[:8]))),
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
    _save_set(sid)
    return {"how": how, "msg": f"已在這個 session {'開啟' if act == 'on' else '關掉'} {d}", "picked": _picked(sid)}


_load_want()
_load_set()
