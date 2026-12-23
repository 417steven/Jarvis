"""Git worktree：讓好幾個 Claude session 同時改同一個專案，各改各的（做法參考 Orca）。

背景 session 改 git 專案時，Claude Code 會把它搬到 <專案>/.claude/worktrees/<名稱>，改動留在那個分支，不會自己合併回來。
這裡負責：找出有哪些 worktree、看改了什麼、把逐行意見傳回給 session、合併、刪除。
- 只碰 `git worktree list` 列出來的、不是主要資料夾的那些；主人的主要資料夾只有合併時才會動到。
- 合併：主要資料夾有還沒 commit 的改動就不做；有衝突就整個退回，不留一半。
- 刪除：還有沒合併的東西、或被 .gitignore 忽略的輸出檔（刪了救不回來），先說清楚，主人再確認一次才刪。
"""
from __future__ import annotations

import asyncio
import logging
import re
import shlex
import time

from . import sessions
from .config import settings
from .sessions import SessionError

log = logging.getLogger(__name__)
q = shlex.quote
MAX_DIFF = 600_000
MAX_COPIES = 4
_cache: dict = {"t": 0.0, "items": []}
_lock = asyncio.Lock()
_bg: set[asyncio.Task] = set()

# 唯讀查詢不要去搶 index.lock（那個 session 可能正在 commit）
_HEAD = "export GIT_OPTIONAL_LOCKS=0 LC_ALL=C.UTF-8 GIT_TERMINAL_PROMPT=0\n"
_ONE = r"""
one() {  # $1=主要資料夾 $2=主要分支（空的=沒有在分支上） $3=worktree
  cd "$3" 2>/dev/null || return
  base=${2:-$(git -C "$1" rev-parse HEAD)}; mb=$(git merge-base "$base" HEAD 2>/dev/null)
  echo "AHEAD $(git rev-list --count "$base"..HEAD 2>/dev/null) $(git rev-list --count HEAD.."$base" 2>/dev/null)"
  echo "DIRTY $(timeout 12 git status --porcelain 2>/dev/null | wc -l)"
  echo "STAT $(timeout 12 git diff --shortstat ${mb:-HEAD} -- 2>/dev/null)"
  echo "NEW $(timeout 12 git ls-files -o --exclude-standard 2>/dev/null | wc -l)"
  echo "LAST $(git log -1 --format='%ct %s' 2>/dev/null)"
}
"""
_SCAN = _HEAD + _ONE + r"""
seen=""
repo() {
  m=$(git -C "$1" worktree list --porcelain 2>/dev/null | head -1); m=${m#worktree }
  [ -n "$m" ] || return
  case "$seen" in *"|$m|"*) return;; esac; seen="$seen|$m|"
  b=$(git -C "$m" symbolic-ref --short -q HEAD)
  echo "REPO $(stat -c %i "$m") $m"; echo "BASE $b"
  n=0; git -C "$m" worktree list --porcelain | while IFS= read -r l; do
    case "$l" in
      "worktree "*) n=$((n+1)); p=${l#worktree }; [ $n -gt 1 ] && echo "WT $p";;
      "branch "*) [ $n -gt 1 ] && echo "BRANCH ${l#branch refs/heads/}";;
      locked*) [ $n -gt 1 ] && echo "LOCKED ${l#locked}";;
      "") [ $n -gt 1 ] && one "$m" "$b" "$p";;
    esac; done
}
for d in "$@"; do
  [ -d "$d" ] && [ "$d" != / ] || continue
  if git -C "$d" rev-parse --git-dir >/dev/null 2>&1; then repo "$d"
  else while IFS= read -r g; do repo "${g%/.git}"; done < <(timeout 6 find "$d" -maxdepth 2 -name .git 2>/dev/null | head -20); fi
done
"""


def _linux() -> list[str]:
    return [h for h in settings.session_hosts if h not in settings.windows_hosts]


async def _sh(host: str, body: str, *args: str, timeout: float = 45) -> tuple[int, str, str]:
    if host not in _linux():
        raise SessionError(f"{host} 不支援 worktree 功能（只支援 Linux 主機）")
    return await sessions.run(host, "set -- " + " ".join(q(a) for a in args) + "\n" + body, timeout=timeout)


def _live() -> list[dict]:
    from . import session_alerts

    return session_alerts.board()


def _dead(s: dict) -> bool:
    """失敗或擱置、而且程式已經不在。出錯停下來但視窗還開著的不算（照樣不能動它的資料夾）。"""
    return s["dead"] if "dead" in s else s["state"] in ("failed", "shelved") and not s.get("alive")


def _under(cwd: str, path: str) -> bool:
    return cwd == path or cwd.startswith(path.rstrip("/") + "/")


def _parse(host: str, out: str) -> list[dict]:
    items, repo, base, inode, w = [], "", "", "", None
    for line in out.splitlines():
        k, _, v = line.partition(" ")
        if k == "REPO":
            inode, _, repo = v.partition(" ")
            w = None
        elif k == "BASE":
            base = v
        elif k == "WT":
            w = {"host": host, "repo": repo, "inode": inode, "base": base, "path": v, "name": v.rstrip("/").rsplit("/", 1)[-1], "branch": "", "locked": "",
                 "ahead": 0, "behind": 0, "dirty": 0, "files": 0, "add": 0, "del": 0, "new": 0, "last": 0, "subject": ""}
            items.append(w)
        elif w is None:
            continue
        elif k == "BRANCH":
            w["branch"] = v
        elif k == "LOCKED":
            w["locked"] = v.strip() or "locked"
        elif k == "AHEAD":
            a, _, b = v.partition(" ")
            w["ahead"], w["behind"] = int(a or 0), int(b or 0)
        elif k == "DIRTY":
            w["dirty"] = int(v or 0)
        elif k == "NEW":
            w["new"] = int(v or 0)
        elif k == "STAT":
            for key, pat in (("files", r"(\d+) file"), ("add", r"(\d+) insertion"), ("del", r"(\d+) deletion")):
                m = re.search(pat, v)
                w[key] = int(m[1]) if m else 0
        elif k == "LAST":
            t, _, w["subject"] = v.partition(" ")
            w["last"] = int(t or 0) * 1000
    return items


def _with_session(w: dict, board: list[dict]) -> dict:
    s = [b for b in board if _under(b["cwd"], w["path"]) and b["state"] != "gone"]
    s.sort(key=lambda b: _dead(b))
    return {**w, "files": w["files"] + w["new"], "session": {k: s[0][k] for k in ("id", "host", "name", "state", "kind")} | {"dead": _dead(s[0]), "mid": bool(s[0].get("mid")), "asleep": bool(s[0].get("asleep"))} if s else None}


async def scan(fresh: bool = False) -> list[dict]:
    """所有 session 用到的 git 專案裡的 worktree。結果留兩分鐘。"""
    async with _lock:
        if fresh or time.time() - _cache["t"] > 120:
            board, linux, dirs = _live(), _linux(), {}
            for b in board:
                if b["host"] in linux and b["cwd"].startswith("/"):
                    c = b["cwd"].split("/.claude/worktrees/")[0]
                    dirs.setdefault(b["host"], {})[c] = 1
            for host, repo in _known():
                if host in linux:
                    dirs.setdefault(host, {})[repo] = 1

            async def one(host: str, ds: dict) -> list[dict]:
                try:
                    return _parse(host, (await _sh(host, _SCAN, *ds))[1])
                except SessionError as e:
                    log.info("worktree 掃描 %s：%s", host, e)
                    return [w for w in _cache["items"] if w["host"] == host]  # 連不到：先用上次的

            uniq: dict = {}  # 幾台主機共用同一個 NAS：同一個資料夾只留一份
            for r in await asyncio.gather(*(one(h, d) for h, d in dirs.items())):
                for w in r:
                    uniq.setdefault((w["path"], w["inode"]), w)
            _cache.update(t=time.time(), items=list(uniq.values()))
            _remember({(w["host"], w["repo"]) for w in uniq.values()})
        board = _live()
        return sorted((_with_session(w, board) for w in _cache["items"]), key=lambda w: (w["repo"], -w["last"]))


def latest() -> list[dict]:
    """上次掃描的結果，不連主機。太舊就在背景重掃一次。"""
    if time.time() - _cache["t"] > 120 and not _lock.locked():
        t = asyncio.create_task(scan())
        _bg.add(t)
        t.add_done_callback(lambda x: (_bg.discard(x), x.cancelled() or x.exception()))
    board = _live()
    return [_with_session(w, board) for w in _cache["items"]]


def _known_file():
    return settings.data_dir / "worktrees.json"


def _known() -> list[tuple[str, str]]:
    from .storage import read_json

    return [(str(h), str(r)) for h, r in (read_json(_known_file(), {}) or {}).get("repos", [])][:40]


def _remember(repos: set) -> None:
    """有 worktree 的專案記起來：session 關掉以後，留下的 worktree 還是看得到。"""
    from .storage import write_json

    if sorted(repos) != sorted(_known()):
        write_json(_known_file(), {"repos": sorted(repos)[:40]})


async def find(target: str, host: str = "") -> dict:
    """target = 路徑、名稱、分支或 session 名稱（空格、底線、大小寫不計）。要剛好一個。"""
    items = [w for w in await scan(fresh=True) if not host or host in (w["host"], (w["session"] or {}).get("host")) or w["path"] == target]
    plain = lambda s: re.sub(r"[\s_\-]+", "", str(s or "")).lower()
    hit = [w for w in items if w["path"] == target]
    for f in (lambda a, b: a == b, lambda a, b: a in b):
        hit = hit or [w for w in items if plain(target) and any(f(plain(target), plain(n)) for n in (w["name"], w["branch"], (w["session"] or {}).get("name")))]
    if len(hit) != 1:
        names = "、".join(f"{w['name']}（{w['repo'].rsplit('/', 1)[-1]}）" for w in (hit or items)) or "（沒有）"
        raise SessionError(f"{'有好幾個符合' if hit else '找不到'}「{target}」。目前的 worktree：{names}")
    return hit[0]


async def diff(w: dict, limit: int = MAX_DIFF) -> str:
    """跟主要分支分開之後的全部改動：已 commit、還沒 commit、新檔案都算。"""
    body = _HEAD + r"""
cd "$1" || exit 3
mb=$(git merge-base "${2:-$(git -C "$3" rev-parse HEAD)}" HEAD) || mb=HEAD
g() { git -c core.quotepath=off diff --no-color --no-ext-diff --no-textconv "$@"; }
{ g $mb --; git ls-files -o --exclude-standard -z | head -z -n 80 | while IFS= read -r -d '' f; do
  if [ "$(stat -c %s -- "$f")" -gt 200000 ]; then printf 'diff --git a/%s b/%s\nnew file\nBinary files (%s bytes)\n' "$f" "$f" "$(stat -c %s -- "$f")"; else g --no-index -- /dev/null "$f"; fi; done; } | head -c """ + str(limit)
    code, out, err = await _sh(w["host"], body, w["path"], w["base"], w["repo"], timeout=60)
    if code == 3 or (code and not out):
        raise SessionError(err.strip()[:300] or "這個 worktree 已經不在了")
    return out


def _busy(w: dict) -> dict | None:
    s = w["session"]
    return s if s and (s["state"] in ("working", "waiting") or s.get("mid")) else None  # mid：停在問題視窗、背景指令還在跑，也是做到一半


async def merge(w: dict, message: str = "") -> dict:
    """把 worktree 的分支合併回主要資料夾目前的分支。還沒 commit 的改動先在 worktree 裡 commit。"""
    if not w["branch"] or not w["base"]:
        raise SessionError("它或主要資料夾現在不在任何分支上，沒辦法合併")
    if s := _busy(w):
        raise SessionError(f"「{s['name']}」還在改，等它做完再合併")
    title = " ".join((message or w["name"]).split())[:120]
    body = r"""export LC_ALL=C.UTF-8 GIT_TERMINAL_PROMPT=0 GIT_EDITOR=true
cd "$1" || exit 3
[ "$(git symbolic-ref --short -q HEAD)" = "$2" ] || { echo "分支變了，請重新整理"; exit 10; }
[ "$(git -C "$3" symbolic-ref --short -q HEAD)" = "$4" ] || { echo "主要資料夾換了分支，請重新整理"; exit 10; }
if [ -e "$(git -C "$3" rev-parse --absolute-git-dir)/MERGE_HEAD" ]; then echo "主要資料夾正在合併別的東西，先處理完"; exit 10; fi
d=$(git -C "$3" status --porcelain --untracked-files=no | head -5)
[ -z "$d" ] || { echo "主要資料夾有還沒 commit 的改動，先處理完再合併："; echo "$d"; exit 10; }
git config user.email >/dev/null || { echo "這台還沒設定 git 的 user.name 和 user.email"; exit 10; }
if [ -n "$(git status --porcelain)" ]; then git add -A && git commit -q -m "$5" 2>&1 || { echo "commit 沒成功"; exit 10; }; fi
[ "$(git rev-list --count "$4".."$2")" -gt 0 ] || { echo "沒有要合併的東西"; exit 10; }
old=$(git -C "$3" rev-parse HEAD)
if ! o=$(git -C "$3" merge --no-ff -m "Merge $2: $5" "$2" 2>&1); then
  f=$(git -C "$3" diff --name-only --diff-filter=U | head -20 | tr '\n' ' ')
  git -C "$3" merge --abort 2>/dev/null
  if [ -n "$f" ]; then echo "有衝突，已經整個退回，主要資料夾沒有變。衝突的檔案：$f"; else echo "合併沒成功：$(echo "$o" | tail -6)"; fi; exit 11
fi
echo "OK $old $(git -C "$3" rev-parse HEAD) $(git -C "$3" diff --shortstat "$old" HEAD)"
"""
    code, out, err = await _sh(w["host"], body, w["path"], w["branch"], w["repo"], w["base"], title, timeout=90)
    _cache["t"] = 0
    last = out.strip().splitlines()[-1] if out.strip() else ""
    if code or not last.startswith("OK "):
        raise SessionError((out.strip() or err.strip() or f"exit {code}")[:600])
    _, old, new, stat = last.split(" ", 3)
    log.info("worktree 合併 %s:%s → %s（%s → %s）", w["host"], w["path"], w["base"], old[:8], new[:8])
    return {"merged": w["name"], "into": w["base"], "repo": w["repo"], "before": old[:12], "after": new[:12], "stat": stat.strip()}


async def losses(w: dict) -> list[str]:
    """現在刪掉會失去什麼（空的＝可以放心刪）。"""
    body = _HEAD + r"""cd "$1" || exit 3
echo "D $(git status --porcelain | wc -l)"
echo "A $(git rev-list --count "${2:-$(git -C "$3" rev-parse HEAD)}"..HEAD)"
mapfile -t ig < <(git -c core.quotepath=off ls-files -o -i --exclude-standard --directory | grep -vE '(^|/)(__pycache__|\.ipynb_checkpoints|node_modules|\.pytest_cache)/|\.pyc$' | head -200)
sz=0; [ ${#ig[@]} -gt 0 ] && sz=$(timeout 10 du -ch -- "${ig[@]}" 2>/dev/null | tail -1 | cut -f1)
echo "I ${#ig[@]} ${sz:-?} ${ig[*]:0:5}"
"""
    code, out, err = await _sh(w["host"], body, w["path"], w["base"], w["repo"])
    v = dict(x.split(" ", 1) for x in out.splitlines() if " " in x)
    if code or not {"D", "A", "I"} <= v.keys():
        raise SessionError(err.strip()[:300] or "看不到這個 worktree 的狀態，先不刪")
    n, size, names = (v["I"].split(" ", 2) + ["", ""])[:3]
    return [t for ok, t in ((int(v["D"]), f"{v['D']} 個檔案的改動還沒 commit"), (int(v["A"]), f"{v['A']} 個 commit 還沒合併到 {w['base'] or '主要分支'}"),
                            (int(n), f"{n} 個沒納入 git 的輸出檔或資料夾（{size}）：{names.strip()}")) if ok]


async def remove(w: dict, force: bool = False) -> dict:
    """刪掉 worktree 和它的分支。會失去東西時要 force（主人看過 losses 再確認）。"""
    s = w["session"]
    if s and not _dead(s) and not s.get("asleep"):  # 睡著的沒有程式在跑
        raise SessionError(f"「{s['name']}」還開著，先在 SESSIONS 面板把它停掉再刪")
    lost = await losses(w)
    if lost and not force:
        return {"needs_confirm": True, "lost": lost}
    if m := re.search(r"pid[ :=]*(\d+)", w["locked"]):  # 鎖著的：確定那個程式已經不在任何一台上
        async def alive(h: str) -> bool:
            try:
                return "claude" in (await sessions.run(h, f"ps -o args= -p {int(m[1])} 2>/dev/null", 15))[1]
            except SessionError:
                return True  # 連不到就當作還在
        if any(await asyncio.gather(*(alive(h) for h in _linux()))):
            raise SessionError("還有 Claude 在用這個 worktree（或有主機連不到、沒辦法確認），先不刪")
    body = r"""export LC_ALL=C.UTF-8
git -C "$3" worktree list --porcelain | tail -n +2 | grep -qxF "worktree $1" || { echo "git 的清單裡沒有它"; exit 10; }
git -C "$3" worktree unlock "$1" 2>/dev/null
git -C "$3" worktree remove $4 "$1" 2>&1 || exit 11
[ -z "$2" ] || git -C "$3" branch $5 "$2" 2>&1 || echo "分支 $2 留著"
"""
    code, out, err = await _sh(w["host"], body, w["path"], w["branch"], w["repo"], "--force" if force else "", "-D" if force else "-d", timeout=90)
    _cache["t"] = 0
    if code:
        raise SessionError((out.strip() or err.strip())[:400])
    log.info("worktree 刪除 %s:%s%s", w["host"], w["path"], "（主人確認過會失去的東西）" if lost else "")
    return {"removed": w["name"], "note": out.strip()[-200:]}


# ---------- 開新的 ----------
async def repo_of(host: str, cwd: str) -> str:
    """cwd 所在的 git 專案。cwd 本身不是、但底下剛好有一個（例如 專案/code）就用那個。"""
    if not cwd.startswith("/") or ".." in cwd.split("/"):
        raise SessionError("cwd 必須是絕對路徑")
    body = _HEAD + r"""[ -d "$1" ] || exit 3
m=$(git -C "$1" worktree list --porcelain 2>/dev/null | head -1); [ -n "$m" ] && { echo "${m#worktree }"; exit; }
timeout 8 find "$1" -maxdepth 2 -name .git 2>/dev/null | head -12 | sed 's#/\.git$##'
"""
    code, out, _ = await _sh(host, body, cwd)
    if code == 3:
        raise SessionError(f"{host} 上沒有 {cwd}")
    found = out.split("\n")[:-1] if out.endswith("\n") else out.splitlines()
    if len(found) == 1:
        return found[0]
    raise SessionError(f"{cwd} 底下有好幾個 git 專案，要指定一個：{'、'.join(found)}" if found else
                       f"{cwd} 不是 git 專案，不能用 worktree。可以照一般方式開 session（直接改原本的檔案），或主人同意後先在那裡 git init 並 commit 一次")


def names(name: str, copies: int) -> list[str]:
    n = max(1, min(int(copies or 1), MAX_COPIES))
    return [name] if n == 1 else [f"{name}-{i}" for i in range(1, n + 1)]


def _brief(repo: str, name: str, total: int) -> str:
    return (f"\n\n（你在獨立的 git worktree 裡工作，分支 worktree-{name}，不會影響原本的專案 {repo}。沒納入 git 的資料、模型、.env 不在這裡，"
            "要用就用原本專案的絕對路徑讀，不要改那邊的檔案。做完把改動 commit 在這個分支，commit 訊息不要加 Co-Authored-By 或任何 AI 署名；"
            "不要合併、不要 push，主人看過 diff 會自己決定。"
            + (f"同一個任務有 {total} 個 session 各做一版讓主人比較，照你自己覺得最好的做法做。" if total > 1 else "") + "最後用兩三句說你怎麼做、測了什麼。）")


async def start(host: str, repo: str, prompt: str, name: str, copies: int = 1, model: str = "") -> list[dict]:
    """每個 session 一個 worktree。回傳每個的結果；第一個就失敗時直接丟錯誤。"""
    ns, out = names(name, copies), []
    for n in ns:
        sessions._check_name(n)
    code, o, _ = await _sh(host, _HEAD + 'cd "$1" && shift && git rev-parse -q --verify HEAD >/dev/null || { echo NOCOMMIT; exit; }\nfor n in "$@"; do [ -e ".claude/worktrees/$n" ] || git show-ref -q --verify "refs/heads/worktree-$n" && echo "$n"; done; true', repo, *ns)
    if "NOCOMMIT" in o:
        raise SessionError(f"{repo} 還沒有任何 commit，先 commit 一次才能開 worktree")
    if o.strip():
        raise SessionError(f"已經有同名的 worktree 或分支：{'、'.join(o.split())}。換個名稱")
    for n in ns:
        try:
            msg = await sessions.start_claude_bg(host, repo, prompt + _brief(repo, n, len(ns)), n, worktree=True, model=model)
            out.append({"name": n, "status": "started", "output": msg[-300:]})
        except SessionError as e:
            if "not trusted" in str(e).lower():
                e = SessionError(f"Claude 還沒信任這個資料夾，要主人自己同意一次：在 {host} 執行  cd {q(repo)} && claude  ，選 Yes 之後離開，再叫我開")
            if not out:
                raise e from None
            out.append({"name": n, "status": "failed", "error": str(e)[:300]})
    _cache["t"] = 0
    return out


# ---------- 傳意見、比較 ----------
def notes_text(w: dict, notes: list[dict]) -> str:
    """[{file, line, end, code, text}] → 一則訊息。"""
    out = [f"我看過你在 worktree「{w['name']}」的改動，有 {len(notes)} 個地方要改。一次改完，commit 在同一個分支，再簡短說每一點怎麼處理："]
    for i, n in enumerate(notes, 1):
        at = f"{n['file']}:{n['line']}" + (f"-{n['end']}" if n.get("end") and n["end"] != n["line"] else "")
        out.append(f"{i}. {at}" + (f"  `{n['code'][:160]}`" if n.get("code") else "") + f"\n   {n['text']}")
    return "\n".join(out)


def clean_notes(raw) -> list[dict]:
    if not isinstance(raw, list) or not 0 < len(raw) <= 40:
        raise SessionError("沒有意見可以傳（一次最多 40 條）")
    out = []
    for n in raw:
        t = str((n or {}).get("text") or "").strip()[:1000]
        if t:
            out.append({"file": str(n.get("file") or "")[:300], "line": int(n.get("line") or 0), "end": int(n.get("end") or 0),
                        "code": str(n.get("code") or "").strip()[:200], "text": t})
    if not out:
        raise SessionError("意見是空的")
    return out


async def send_notes(w: dict, notes: list[dict]) -> str:
    """傳給正在用這個 worktree 的 session；沒有的話在同一個 worktree 開一個新的來改。"""
    from . import live, server

    text = notes_text(w, notes)
    if len(text) > live.MAX_TEXT - 200:
        raise SessionError("意見太長了，分兩次傳")
    s = w["session"]
    if not s or _dead(s):
        name = f"{w['name'][:50]}-fix{time.strftime('%H%M')}"
        await sessions.start_claude_bg(w["host"], w["path"], text + "\n（你就在這個 worktree 裡，先用 git log 和 git diff 看之前改了什麼。commit 訊息不要加 AI 署名；不要合併、不要 push。）", name,
                                       model=next((m for m in sessions.session_models() if f"-{m}" in w["name"]), ""))
        return f"原本的 session 已經關了，開了新的「{name}」來改"

    async def go() -> None:
        try:
            await live.talk(s["host"], s["id"], text, wait=20)
        except Exception as e:  # noqa: BLE001
            await server.notify(f"⚠️ 給「{s['name']}」的修改意見沒送成功：{str(e)[:300]}")

    t = asyncio.create_task(go())
    _bg.add(t)
    t.add_done_callback(_bg.discard)
    return f"傳給「{s['name']}」了，它改完會通知你"


async def compare(prefix: str) -> list[dict]:
    """同一個任務的幾個版本（名稱-1、名稱-2…）：各改了什麼、session 最後怎麼說。"""
    ws = [w for w in await scan(fresh=True) if re.fullmatch(re.escape(prefix) + r"-\d", w["name"])]
    if len(ws) < 2:
        raise SessionError(f"找不到「{prefix}-1、{prefix}-2…」這樣的一組 worktree")

    async def one(w: dict) -> dict:
        s, said = w["session"], ""
        if s:
            try:
                said = await sessions.remote_last_reply(s["host"], s["id"], 1200)
            except Exception as e:  # noqa: BLE001
                said = f"（讀不到：{str(e)[:80]}）"
        return {**brief(w), "said": said, "diff": (await diff(w, 7000))}

    return list(await asyncio.gather(*(one(w) for w in sorted(ws, key=lambda w: w["name"]))))


def brief(w: dict) -> dict:
    s = w["session"]
    return {"name": w["name"], "project": w["repo"], "host": w["host"], "branch": w["branch"], "into": w["base"],
            "changed": f"{w['files']} 個檔案 +{w['add']} -{w['del']}", "unmerged_commits": w["ahead"], "uncommitted": w["dirty"], "behind": w["behind"],
            "last_commit": w["subject"][:120], "session": f"{s['name']}（{s['state']}）" if s else None}
