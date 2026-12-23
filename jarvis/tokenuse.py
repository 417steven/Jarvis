"""token 都花在哪：讀各台 Claude 的對話紀錄（每則回覆都有用量），整理成「哪個 session、哪種事、哪個模型、哪句話」。

只讀紀錄檔，不呼叫模型，也不送出任何資料。本機的檔案記住讀到哪，之後只讀新增的部分（Windows 那邊一個檔就 400 MB）。
索引在 data/token_index.db：用量數字、session 標題、每次要求的前 60 個字；超過 KEEP 天的刪掉。
共用家目錄的（SHARED_HOME_HOSTS）只讀其中一台；同一則訊息在多個檔案出現（分支、接續的 session）用訊息 id 去重。
"""
from __future__ import annotations

import asyncio
import glob
import json
import logging
import os
import sqlite3
import threading
import time

from .config import settings

log = logging.getLogger(__name__)
KEEP, TTL = 30, 300  # 留幾天；幾秒內重複問不重讀
DB = settings.data_dir / "token_index.db"
_mu = threading.Lock()
_last = 0.0
_bad: list[str] = []

# 每百萬 token 美元（輸入, 輸出, 快取讀取佔輸入的比例）。2026-12-20 照 Anthropic 官方價目；寫快取＝輸入的 1.25 倍（5 分鐘）或 2 倍（1 小時）
PRICE = {"fable-5-2": (8, 40, .025), "mythos-5-2": (8, 40, .025), "fable-5-1": (10, 50, .025), "fable-5": (10, 50, .1),
         "opus-5-6": (4, 20, .05), "opus-5-5": (4, 20, .05), "opus": (5, 25, .1), "sonnet-5-6": (2, 10, .05), "sonnet-5-5": (2, 10, .05), "sonnet-5": (2, 10, .1), "sonnet": (3, 15, .1),
         "haiku-5-5": (.1, .5, .1), "haiku": (1, 5, .1)}

# 本機直接 exec；遠端用 ssh 送過去跑。只用標準函式庫。
_SCAN = r'''
import json,os,re,glob,time
_IMG=6000
def _text(c):
    return c if isinstance(c,str) else "\n".join(x.get("text","") for x in c if isinstance(x,dict) and x.get("type")=="text")
def _ask(t):
    """(種類, 這次要求的前 60 個字)"""
    kind=""
    if "<previous-summary>" in t[:200]: return "整理對話","（自動把舊對話整理成摘要）"
    if "<session-output>" in t[:200]: return "看 session 輸出","（判讀 session 的輸出）"
    if "主人正在用語音通話" in t: kind="電話"
    elif "主人正在用語音" in t: kind="語音對話"
    if "[/背景資料]" in t: kind=kind or "打字或系統事件"; t=t.split("[/背景資料]")[-1]
    t=t.split("\n\n（主人正在用語音")[0].strip()
    while t.startswith("（") and "）\n" in t: t=t.split("）\n",1)[1].strip()
    t=re.sub(r"<(system-reminder|command-\w+|local-command-\w+|pasted_content)[^>]*>.*?</\1>"," ",t,flags=re.S)
    t=re.sub(r"<[^>]{1,80}>"," ",t)
    return kind," ".join(t.split())[:60]
def scan_file(p,off,ctx,since):
    """讀一個檔新增的部分，回傳 (新位置, 狀態, [列])。"""
    rows=[];names={};sub="/subagents/" in p.replace("\\","/")
    sid0=re.search(r"([0-9a-f-]{36})",os.path.basename(os.path.dirname(os.path.dirname(p))) if sub else os.path.basename(p)); sid0=sid0[1] if sid0 else os.path.basename(p)
    with open(p,"rb") as f:
        f.seek(off)
        for l in f:
            if not l.endswith(b"\n"): break
            off+=len(l)
            if not (b'"type":"assistant"' in l or b'"type":"user"' in l or b'-title"' in l): continue
            try: d=json.loads(l)
            except ValueError: continue
            ty=d.get("type"); sid=sid0
            if ty in("custom-title","ai-title"):
                t=d.get("customTitle") or d.get("aiTitle") or d.get("title")
                if t: rows.append(["t",sid,str(t)[:80],1 if ty[0]=="c" else 0])
                continue
            m=d.get("message")
            if not isinstance(m,dict): continue
            c=m.get("content") or ""
            try: ts=__import__("calendar").timegm(time.strptime(str(d.get("timestamp"))[:19],"%Y-%m-%dT%H:%M:%S"))
            except ValueError: continue
            if ty=="user":
                res=[x for x in c if isinstance(x,dict) and x.get("type")=="tool_result"] if isinstance(c,list) else []
                for x in res:
                    b=x.get("content") or ""
                    n=len(b) if isinstance(b,str) else sum(len(y.get("text","")) if y.get("type")=="text" else _IMG for y in b if isinstance(y,dict))
                    if ts>=since: rows.append(["r",x.get("tool_use_id"),ts,sid,names.get(x.get("tool_use_id"),"?"),n])
                if not res and not d.get("isMeta"):
                    t=_text(c)
                    if ctx[1] and re.match(r"\s*(This session is being continued|<task-notification|\[Request interrupted)",t): continue  # 不是新的要求：算在原本那句話上
                    k,a=_ask(t)
                    if a: ctx=[k,a,"%s:%d"%(sid[:8],ts)]
                continue
            if ty!="assistant": continue
            if isinstance(c,list):
                for x in c:
                    if isinstance(x,dict) and x.get("type")=="tool_use": names[x.get("id")]=x.get("name","?")
            u=m.get("usage"); mo=str(m.get("model") or "")
            if not u or not m.get("id") or mo.startswith("<") or ts<since: continue
            cc=u.get("cache_creation") or {}; w=u.get("cache_creation_input_tokens") or 0; w1=cc.get("ephemeral_1h_input_tokens") or 0
            rows.append(["m",m["id"],ts,sid,d.get("cwd") or "",mo,int(sub or bool(d.get("isSidechain"))),u.get("input_tokens") or 0,max(0,w-w1),w1,u.get("cache_read_input_tokens") or 0,u.get("output_tokens") or 0,int(u.get("speed")=="fast"),*ctx])
    return off,ctx,rows
def files(base,since):
    out=[]
    for r,_,fs in os.walk(base):
        for n in fs:
            if n.endswith(".jsonl"):
                p=os.path.join(r,n)
                try: s=os.stat(p)
                except OSError: continue
                if s.st_mtime>=since: out.append((p,s.st_size))
    return out
'''
_REMOTE = _SCAN + r'''
import sys
since=float(SINCE)
for p,_ in files(os.path.expanduser("~/.claude/projects"),since):
    try:
        for r in scan_file(p,0,["","",""],since)[2]: print(json.dumps(r))
    except OSError: pass
print("@@done")
'''
_ns: dict = {}
exec(_SCAN, _ns)  # noqa: S102  同一份程式本機和遠端共用


def _open() -> sqlite3.Connection:
    if not DB.exists():
        DB.touch(mode=0o600)  # 裡面有主人講過的話的片段
    c = sqlite3.connect(DB, timeout=20)
    c.executescript("""
      create table if not exists msg(id text primary key, ts int, src text, sid text, cwd text, model text, sub int,
        i int, w5 int, w1 int, r int, o int, fast int, kind text, ask text, turn text);
      create index if not exists msg_ts on msg(ts);
      create table if not exists res(id text primary key, ts int, src text, sid text, tool text, chars int);
      create table if not exists title(sid text primary key, title text, own int);
      create table if not exists file(path text primary key, off int, ctx text);""")
    return c


def _save(c: sqlite3.Connection, src: str, rows: list) -> None:
    for r in rows:
        if r[0] == "m":
            c.execute("insert into msg values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) on conflict(id) do update set o=max(o,excluded.o)", [r[1], r[2], src, *r[3:]])
        elif r[0] == "r" and r[1]:
            c.execute("insert into res values(?,?,?,?,?,?) on conflict(id) do nothing", [r[1], r[2], src, *r[3:]])
        elif r[0] == "t":  # 主人自己取的名字優先
            c.execute("insert into title values(?,?,?) on conflict(sid) do update set title=excluded.title, own=excluded.own where excluded.own>=own", r[1:])


def _local(c: sqlite3.Connection, since: float) -> None:
    bases = [("JARVIS", str(settings.data_dir / "claude-config" / "projects")), ("mypc（WSL）", os.path.expanduser("~/.claude/projects"))]
    bases += [("mypc（Windows）", p) for p in glob.glob("/mnt/c/Users/*/.claude/projects")]
    for src, base in bases:
        for p, size in _ns["files"](base, since):
            row = c.execute("select off, ctx from file where path=?", (p,)).fetchone()
            off, ctx = (row[0], json.loads(row[1])) if row else (0, ["", "", ""])
            if size == off:
                continue
            if size < off:  # 檔案重寫過：從頭讀（訊息 id 會去重）
                off, ctx = 0, ["", "", ""]
            try:
                off, ctx, rows = _ns["scan_file"](p, off, ctx, since)
            except OSError as e:
                log.info("讀不到 %s：%s", p, e)
                continue
            _save(c, src, rows)
            c.execute("insert into file values(?,?,?) on conflict(path) do update set off=excluded.off, ctx=excluded.ctx", (p, off, json.dumps(ctx, ensure_ascii=False)))
            c.commit()


async def _ssh(host: str, since: float) -> list | None:
    from .gpu import _SSH

    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
    try:
        proc = await asyncio.create_subprocess_exec(*_SSH, host, "python3 -", env=env, stdin=asyncio.subprocess.PIPE,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(_REMOTE.replace("SINCE", str(int(since)), 1).encode()), 60)
        except asyncio.TimeoutError:
            proc.kill()
            return None
    except OSError:
        return None
    lines = out.decode(errors="replace").splitlines()
    return [json.loads(x) for x in lines[:-1]] if lines and lines[-1] == "@@done" else None


async def refresh(force: bool = False) -> None:
    global _last
    if not force and time.time() - _last < TTL:
        return
    from . import win_host

    since = time.time() - KEEP * 86400
    hosts = [h for h in settings.session_hosts if h != "local" and not win_host.is_windows(h)]
    shared, other = [h for h in hosts if h in settings.shared_home_hosts], [h for h in hosts if h not in settings.shared_home_hosts]

    async def servers() -> tuple[str, list | None]:
        for h in shared:  # 共用家目錄：第一台連得上的就夠了
            r = await _ssh(h, since)
            if r is not None:
                return "server（共用）", r
        return "server（共用）", None

    async def one(h: str) -> tuple[str, list | None]:
        return h, await _ssh(h, since)

    def local() -> None:
        with _mu:
            c = _open()
            try:
                _local(c, since)
                for t in ("msg", "res"):
                    c.execute(f"delete from {t} where ts<?", (since,))
                c.commit()
            finally:
                c.close()

    got = await asyncio.gather(asyncio.to_thread(local), *([servers()] if shared else []), *(one(h) for h in other))

    def remote() -> None:
        with _mu:
            c = _open()
            try:
                for src, rows in got[1:]:
                    if rows:
                        _save(c, src, rows)
                c.commit()
            finally:
                c.close()

    await asyncio.to_thread(remote)
    _bad[:] = [src for src, rows in got[1:] if rows is None]
    _last = time.time()


# ---------- 每個 session 燒多少（介面的 SESSIONS、PROJECTS 用）----------
BURN: dict[str, dict] = {}  # session id（JARVIS 自己＝"JARVIS"）→ {src, name, cwd, last, day/week/month: [token 數, 等值美元]}


def _burn() -> None:
    now = time.time()
    lt = time.localtime(now)
    since = {"day": time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)), "week": now - 7 * 86400, "month": now - KEEP * 86400}
    with _mu:
        c = _open()
        try:
            titles = dict(c.execute("select sid, title from title"))
            rows = c.execute("select ts,src,sid,cwd,model,i,w5,w1,r,o,fast from msg order by ts").fetchall()
        finally:
            c.close()
    got: dict[str, dict] = {}
    for ts, src, sid, cwd, model, i, w5, w1, r, o, fast in rows:
        k = "JARVIS" if src == "JARVIS" else sid
        e = got.setdefault(k, {"src": src, "name": "JARVIS" if k == "JARVIS" else titles.get(sid) or sid[:8], "cwd": cwd, "day": [0, 0.0], "week": [0, 0.0], "month": [0, 0.0]})
        e["last"], usd = ts, sum(_cost(model, i, w5, w1, r, o, fast))
        for p, t in since.items():
            if ts >= t:
                e[p][0] += i + w5 + w1 + r + o
                e[p][1] += usd
    BURN.clear()
    BURN.update(got)


async def watch(interval: int = 600) -> None:
    """每 10 分鐘讀一次新增的紀錄。只讀檔，不呼叫模型。"""
    while True:
        try:
            await refresh(True)
            await asyncio.to_thread(_burn)
        except Exception:  # noqa: BLE001
            log.exception("統計 token 失敗")
        await asyncio.sleep(interval)


# ---------- 報告 ----------
def _price(model: str) -> tuple[float, float, float]:
    if "claude" not in model:  # 閘道的模型（Qwen、Mistral）：不吃 Claude 額度
        return 0.0, 0.0, 0.0
    return next((v for k, v in PRICE.items() if k in model), PRICE["opus"])


def _cost(model: str, i: int, w5: int, w1: int, r: int, o: int, fast: int) -> tuple[float, float, float, float]:
    """(新輸入, 寫快取, 重讀快取, 輸出) 的等值美元。"""
    a, b, cr = _price(model)
    if "haiku-5-5" in model and i + w5 + w1 + r > 100_000:
        a, b = .5, 2.5
    k = (2 if fast else 1) / 1e6
    return i * a * k, (w5 * 1.25 + w1 * 2) * a * k, r * a * cr * k, o * b * k


def _top(d: dict, total: float, n: int, extra=None) -> list[dict]:
    out = []
    for k, v in sorted(d.items(), key=lambda x: -x[1]["usd"])[:n]:
        if v["usd"] < total * 0.005 and out:
            break
        out.append({"name": k, "pct": round(100 * v["usd"] / total, 1), "usd": round(v["usd"], 2), **(extra(k, v) if extra else {})})
    return out


def report(days: float = 7, session: str = "") -> dict:
    now = time.time()
    if days <= 0:  # 0＝今天
        lt = time.localtime(now)
        since = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    else:
        since = now - min(days, KEEP) * 86400
    with _mu:
        c = _open()
        try:
            titles = dict(c.execute("select sid, title from title"))
            rows = c.execute("select ts,src,sid,cwd,model,sub,i,w5,w1,r,o,fast,kind,ask,turn from msg where ts>=?", (since,)).fetchall()
            res = c.execute("select src,sid,tool,chars from res where ts>=?", (since,)).fetchall()
        finally:
            c.close()
    q = session.strip().lower()

    def label(src: str, sid: str) -> str:
        return "JARVIS" if src == "JARVIS" else titles.get(sid) or sid[:8]

    def wanted(src: str, sid: str) -> bool:
        return not q or q in label(src, sid).lower() or sid.startswith(q)

    S, K, M, P, A, D = {}, {}, {}, {}, {}, {}
    parts = [0.0] * 4
    tok, agent_usd, cold = 0, 0.0, 0.0

    def add(d: dict, k, usd: float, **kw) -> dict:
        e = d.setdefault(k, {"usd": 0.0, "calls": 0, "ctx": 0})
        e["usd"] += usd
        e["calls"] += 1
        e.update(kw)
        return e

    for ts, src, sid, cwd, model, sub, i, w5, w1, r, o, fast, kind, ask, turn in rows:
        if not wanted(src, sid):
            continue
        p = _cost(model, i, w5, w1, r, o, fast)
        usd, ctx = sum(p), i + w5 + w1 + r
        for n in range(4):
            parts[n] += p[n]
        tok += ctx + o
        agent_usd += usd if sub else 0
        miss = p[1] if ctx > 20_000 and w5 + w1 > ctx / 2 else 0.0  # 大半歷史都重存一次
        cold += miss
        e = add(S, (src, "" if src == "JARVIS" else sid), usd, src=src, cwd=cwd, sid=sid)
        e["ctx"] += ctx
        e["sub"] = e.get("sub", 0) + (usd if sub else 0)
        e["reread"] = e.get("reread", 0) + p[2] + p[1]
        e["cold"] = e.get("cold", 0) + miss
        e["last"] = max(e.get("last", 0), ts)
        e["turns"] = e.get("turns", set()) | {turn}
        add(M, model.replace("claude-", ""), usd)
        add(P, src, usd)
        add(D, time.strftime("%m/%d", time.localtime(ts)), usd)
        add(A, turn or sid, usd, ask=ask, who=label(src, sid))
        if src == "JARVIS":
            add(K, kind or ("通知翻成語音" if "haiku" in model and ctx < 3000 else "打字或系統事件"), usd)
    total = sum(parts)
    if not total:
        return {"note": "這段期間沒有紀錄" + (f"（找不到名稱含「{session}」的 session）" if q else ""), "unreadable": _bad[:]}
    T: dict[str, list[int]] = {}
    for src, sid, tool, n in res:
        if wanted(src, sid):
            t = T.setdefault(tool.replace("mcp__jarvis__", "").replace("mcp__", ""), [0, 0])
            t[0] += n
            t[1] += 1
    dev = settings.dev_session or "-"

    def sess(k, v) -> dict:
        return {"name": label(v["src"], v["sid"]), "where": v["src"], "folder": os.path.basename(v["cwd"].replace("\\", "/").rstrip("/")),
                "requests": len(v["turns"]), "model_calls": v["calls"], "avg_context_k": round(v["ctx"] / v["calls"] / 1000),
                "history_pct": round(100 * v["reread"] / v["usd"]), "full_resave_pct": round(100 * v["cold"] / v["usd"]), "last_used": time.strftime("%m/%d %H:%M", time.localtime(v["last"])), **({"subagents_pct": round(100 * v["sub"] / v["usd"])} if v["sub"] > v["usd"] * .05 else {}),
                **({"billing": "儲值 token，不算訂閱額度"} if v["sid"].startswith(dev) or label(v["src"], v["sid"]) == dev else {})}

    return {
        "period": f"{time.strftime('%m/%d %H:%M', time.localtime(since))} 到現在", "total_usd_equivalent": round(total, 2), "total_tokens_m": round(tok / 1e6, 1),
        "by_type_pct": {n: round(100 * x / total, 1) for n, x in zip(("新輸入", "把新內容存進快取", "重讀對話歷史", "輸出（含思考）"), parts)},
        "full_resave_pct": round(100 * cold / total, 1),
        "by_place": _top(P, total, 6), "by_session": _top(S, total, 8, sess), "by_model": _top(M, total, 5),
        **({"jarvis_by_kind": _top(K, sum(v["usd"] for v in K.values()), 6, lambda k, v: {"calls": v["calls"]})} if K else {}),
        "subagents_pct": round(100 * agent_usd / total, 1),
        "top_requests": [{"ask": x["ask"] or "（沒有文字）", "session": x["who"], "pct": round(100 * x["usd"] / total, 1), "model_calls": x["calls"]}
                         for x in sorted(A.values(), key=lambda x: -x["usd"])[:6]],
        "biggest_tool_outputs": [{"tool": k, "approx_tokens_k": round(v[0] / 3000), "times": v[1]} for k, v in sorted(T.items(), key=lambda x: -x[1][0])[:6]],
        "by_day": {k: round(100 * v["usd"] / total) for k, v in sorted(D.items())},
        **({"unreadable": _bad[:]} if _bad else {}),
        "meaning": "full_resave_pct＝整段歷史重新存一次的花費（隔太久快取過期、換模型、剛開新對話）；history_pct＝花在帶著對話歷史、不是新產出的比例；avg_context_k＝平均每次呼叫帶多少千 token",
        "note": "比例用 API 定價換算（不同模型、快取的價格差很多，直接加 token 數會誤導）；不是實際帳單，也不等於訂閱額度的算法。",
    }


async def usage(days: float = 7, session: str = "") -> dict:
    await refresh()
    return await asyncio.to_thread(report, days, session)
