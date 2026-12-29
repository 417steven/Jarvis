"""把 Claude Code 的對話紀錄（jsonl）整理成對話視窗要的精簡內容。只用標準函式庫：
sesschat.py 會把這個檔案整個送到那台主機上執行（python3 - <session id> <offset> <幾則>），只傳回結果，不用搬整份紀錄。"""
import glob
import json
import os
import re
import sys

CHUNK, TOP = 1_500_000, 24_000_000


def _cut(s, n):
    s = str(s).strip()
    return s if len(s) <= n else s[:n] + "…"


def _short(name, i):
    """一個工具呼叫用一行說清楚在做什麼。"""
    if not isinstance(i, dict):
        return ""
    if name == "AskUserQuestion":
        return _cut("；".join(str(q.get("question") or "") for q in i.get("questions") or [] if isinstance(q, dict)), 600)
    for k in ("description", "file_path", "path", "pattern", "query", "url", "skill", "command", "prompt", "subject"):
        if isinstance(i.get(k), str) and i[k].strip():
            return _cut(" ".join(i[k].split()), 160)
    return _cut(json.dumps(i, ensure_ascii=False), 160) if i else ""


def _say(d):
    """使用者那一則：(誰, 文字)。系統自己塞的回傳 ("", "")。"""
    m, o = (d.get("message") or {}).get("content"), d.get("origin") or {}
    kind = o.get("kind")
    if d.get("isCompactSummary"):
        return "sys", "前面的對話已經整理成摘要，它從這裡接著做"
    if d.get("isMeta") and kind != "peer":
        return "", ""
    pics = sum(b.get("type") == "image" for b in m if isinstance(b, dict)) if isinstance(m, list) else 0
    t = m if isinstance(m, str) else "\n".join(str(b.get("text") or "") for b in m or [] if isinstance(b, dict) and b.get("type") == "text")
    if kind == "peer" and o.get("body"):
        t = str(o["body"])
    t = re.sub(r"<system-reminder[^>]*>.*?</system-reminder[^>]*>", "", t, flags=re.S)
    c = re.search(r"<command-name>\s*(.*?)\s*</command-name>", t, re.S)
    if c:
        a = re.search(r"<command-args>(.*?)</command-args>", t, re.S)
        return "you", (c[1] + " " + (a[1].strip() if a else "")).strip()
    if "<task-notification>" in t:
        s = re.search(r"<summary>(.*?)</summary>", t, re.S)
        return "sys", _cut(s[1] if s else "背景工作有新消息", 200)
    if re.match(r"\s*<(local-command|bash-)", t):
        t = re.sub(r"\x1b\[[0-9;]*m", "", re.sub(r"<[^>]{1,60}>", "", t)).strip()
        return ("sys", _cut(t, 2500)) if t else ("", "")
    if t.startswith("[Request interrupted"):
        return "sys", "你中斷了它"
    who = "you"
    j = re.search(r"\[(Jarvis（|主人本人在 JARVIS).*?ref:\w+\]\s*(.*?)(?:\n*（直接在這個對話裡回答就好.*)?$", t, re.S)
    if j or "（經 Jarvis 轉達" in t:
        who, t = "you" if j and j[1] != "Jarvis（" else "jarvis", (j[2] if j else re.sub(r"（經 Jarvis 轉達.*", "", t, flags=re.S))
    elif "（主人本人在 JARVIS 介面" in t:
        t = re.sub(r"（主人本人在 JARVIS 介面.*", "", t, flags=re.S)
    elif kind == "peer":
        who = "peer"
    t = re.sub(r"</?(cross-session-message|untrusted|pasted_content)[^>]*>", "", t).strip()
    return (who, _cut(t, 8000) + ("\n[圖片 %d 張]" % pics if pics else "")) if t or pics else ("", "")


def parse(raw):
    out, model, ctx = [], "", 0
    for line in raw.split(b"\n"):
        if b'"user"' not in line and b'"assistant"' not in line and b"queued_command" not in line and b'"local_command"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("isSidechain"):
            continue
        typ, t, u = d.get("type"), d.get("timestamp") or "", str(d.get("uuid") or "")[:8]
        if typ == "system" and d.get("subtype") == "local_command":  # /context、/cost 這類指令和它的輸出
            who, x = _say({"message": {"content": str(d.get("content") or "")}})
            if x:
                out.append({"k": who, "x": x, "t": t, "u": u})
            continue
        if typ == "attachment":
            a = d.get("attachment") or {}
            if a.get("type") == "queued_command":
                p = a.get("prompt")
                who, x = _say({"message": {"content": p}, "origin": a.get("origin") or {}})
                if x:
                    out.append({"k": who, "x": x, "t": t, "u": u})
            continue
        m = d.get("message") if isinstance(d.get("message"), dict) else {}
        bl = [b for b in m.get("content") if isinstance(b, dict)] if isinstance(m.get("content"), list) else []
        if typ == "user":
            res = [b for b in bl if b.get("type") == "tool_result"]
            for b in res:
                c = b.get("content")
                c = c if isinstance(c, str) else "\n".join(str(x.get("text") or "") for x in c or [] if isinstance(x, dict))
                out.append({"k": "res", "id": str(b.get("tool_use_id"))[-12:], "bad": bool(b.get("is_error")), "x": _cut(c, 700)})
            if not res:
                who, x = _say(d)
                if x:
                    out.append({"k": who, "x": x, "t": t, "u": u})
        elif typ == "assistant":
            if m.get("model") and m["model"] != "<synthetic>":
                model, g = m["model"], m.get("usage") or {}
                ctx = sum(int(g.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")) or ctx
            if isinstance(m.get("content"), str):
                bl = [{"type": "text", "text": m["content"]}]
            for b in bl:
                if b.get("type") == "text" and str(b.get("text") or "").strip():
                    out.append({"k": "err" if d.get("isApiErrorMessage") else "a", "x": _cut(b["text"], 30000), "t": t, "u": u})
                elif b.get("type") == "tool_use":
                    out.append({"k": "t", "id": str(b.get("id"))[-12:], "n": str(b.get("name") or ""), "x": _short(b.get("name"), b.get("input")), "t": t})
    return out, model, ctx


def tail(read, size, want):
    """從檔尾往前讀，讀到有 want 則以上（或讀到頭、或到上限）。read(start, length) → bytes"""
    n = CHUNK
    while True:
        start = max(0, size - n)
        raw = read(start, size - start)
        if start:
            raw = raw[raw.find(b"\n") + 1:]
        end = raw.rfind(b"\n") + 1
        items, model, ctx = parse(raw[:end])
        if start == 0 or n >= TOP or len([i for i in items if i["k"] != "res"]) >= want:
            cut = [i for i, x in enumerate(items) if x["k"] != "res"]
            more = start > 0 or len(cut) > want
            return {"items": items[cut[-want]:] if len(cut) > want else items, "off": size - (len(raw) - end), "model": model, "ctx": ctx, "more": more, "first": True}
        n *= 4


def since(raw, off):
    end = raw.rfind(b"\n") + 1
    items, model, ctx = parse(raw[:end])
    return {"items": items, "off": off + end, "model": model, "ctx": ctx}


def main(sid, off, want):
    got = glob.glob(os.path.expanduser("~/.claude/projects/*/%s.jsonl" % sid))
    if not got:
        return {"items": [], "off": 0, "model": "", "ctx": 0, "first": True}
    f = open(max(got, key=os.path.getmtime), "rb")
    size = os.fstat(f.fileno()).st_size

    def read(a, n):
        f.seek(a)
        return f.read(n)

    return since(read(off, min(size - off, TOP)), off) if 0 <= off <= size and size - off < TOP else tail(read, size, want)


if __name__ == "__main__":
    print("##CHAT" + json.dumps(main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))))
