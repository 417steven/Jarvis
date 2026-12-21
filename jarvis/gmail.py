"""Gmail 包裝：搜尋、讀信、封存、標為已讀、回信。

信件內容是外人寫的，回傳給大腦前一律標成不可信資料（見 tools.py）。
"""
from __future__ import annotations

import asyncio
import base64
import html
import re
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from functools import lru_cache

from googleapiclient.discovery import build

from .google_auth import get_credentials

MAX_BODY_CHARS = 8000


def _service():
    return build("gmail", "v1", credentials=get_credentials(), cache_discovery=False)


@lru_cache(maxsize=1)
def _my_address() -> str:
    return _service().users().getProfile(userId="me").execute()["emailAddress"].lower()


def _headers(msg: dict) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def _html_to_text(s: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", "", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\n\s*\n+", "\n\n", html.unescape(s)).strip()


def _walk(part: dict, plain: list[str], htmls: list[str], files: list[str]) -> None:
    mime = part.get("mimeType", "")
    body = part.get("body", {})
    if part.get("filename"):
        files.append(part["filename"])
    elif mime == "text/plain" and body.get("data"):
        plain.append(_decode(body["data"]))
    elif mime == "text/html" and body.get("data"):
        htmls.append(_decode(body["data"]))
    for p in part.get("parts", []) or []:
        _walk(p, plain, htmls, files)


def _summary(msg: dict) -> dict:
    h = _headers(msg)
    return {
        "id": msg["id"],
        "thread_id": msg.get("threadId"),
        "from": h.get("from", ""),
        "subject": h.get("subject", "(無主旨)"),
        "date": h.get("date", ""),
        "unread": "UNREAD" in msg.get("labelIds", []),
        "snippet": html.unescape(msg.get("snippet", "")),
    }


def _search_sync(query: str, max_results: int = 10) -> list[dict]:
    svc = _service()
    res = svc.users().messages().list(userId="me", q=query, maxResults=min(max_results, 50)).execute()
    out = []
    for m in res.get("messages", []):
        full = (
            svc.users()
            .messages()
            .get(userId="me", id=m["id"], format="metadata", metadataHeaders=["From", "Subject", "Date"])
            .execute()
        )
        out.append(_summary(full))
    return out


# ---------- 給大腦用的搜尋：找不到會自己放寬 ----------
_ATOM = re.compile(r'-?\w+:(?:\([^)]*\)|\{[^}]*\}|"[^"]*"|\S+)|-?"[^"]*"|\([^)]*\)|\{[^}]*\}|[^\s(){}]+')
_WHEN = re.compile(r"^(newer_than|older_than|newer|older|after|before|in|category):", re.I)
_STATE = re.compile(r"^-?(is|label|has|filename|larger|smaller|rfc822msgid):", re.I)  # 問的是狀態：沒有就是沒有，不放寬


_RETRY = ("說「沒有」之前再查一次：換中英文別名；活動、票券、訂位常是商店寄的訂單確認信，標題沒有活動名稱，"
          "改查 {訂單 order 票券 ticket 入場 confirmed} 加大概的購買期間，再 read_email 看可疑的")


def _parse_query(q: str) -> tuple[list[str], list[str]]:
    """拆成 (用 OR 連起來的那組詞, 其他條件)。不是剛好一組 OR 就回傳 ([], 全部)。"""
    groups: list[list[str]] = []
    join = False
    for a in _ATOM.findall(q):
        if a in ("OR", "|"):
            join = True
            continue
        if a[0] == "{":
            alts = _ATOM.findall(a[1:-1])
        elif a[0] == "(":
            inner, rest = _parse_query(a[1:-1])
            alts = inner if inner and not rest else [a]
        else:
            alts = [a]
        if join and groups:
            groups[-1] += alts
        else:
            groups.append(list(alts))
        join = False
    many = [g for g in groups if len(g) > 1]
    if len(many) != 1:
        return [], [x for g in groups for x in (g if len(g) == 1 else ["{" + " ".join(g) + "}"])]
    return list(dict.fromkeys(many[0])), [g[0] for g in groups if len(g) == 1]


def _batch(svc, reqs: list) -> list:
    """一次送一批（比一封一封快很多）；個別失敗的再單獨試一次。"""
    out: list = [None] * len(reqs)
    for i in range(0, len(reqs), 10):
        b = svc.new_batch_http_request(callback=lambda k, res, err: out.__setitem__(int(k), None if err else res))
        for k, r in enumerate(reqs[i:i + 10], i):
            b.add(r, request_id=str(k))
        b.execute()
    return [x if x is not None else r.execute() for x, r in zip(out, reqs)]


def _ids(svc, queries: list[str], n: int) -> list[list[str]]:
    res = _batch(svc, [svc.users().messages().list(userId="me", q=q, maxResults=n) for q in queries])
    return [[m["id"] for m in r.get("messages", [])] for r in res]


def _bare(term: str) -> str:
    return re.sub(r"^\w+:", "", term).strip('"(){} ').lower()


def _excerpt(msg: dict, shown: str, words: list[str]) -> str:
    """關鍵字只出現在內文時，附上那一小段（標題和摘要看得到就不附，省 token）。"""
    if not words or any(w in shown.lower() for w in words):
        return ""
    plain: list[str] = []
    htmls: list[str] = []
    _walk(msg.get("payload", {}), plain, htmls, [])
    for body in ("\n".join(plain), _html_to_text("\n".join(htmls))):
        body = " ".join(body.split())
        for w in words:
            i = body.lower().find(w)
            if i >= 0:
                return body[max(0, i - 60):i + 120]
    return ""


def _ranked(svc, alts: list[str], rest: list[str], n: int) -> tuple[list[str], bool]:
    """每個詞各查一次，命中越少的詞越具體、排越前面：「訂單」這種到處都有的詞不會把真正要找的擠掉。"""
    per = _ids(svc, [" ".join([a, *rest]) for a in alts[:20]], n + 1)
    best: dict[str, tuple] = {}
    for ids in per:
        for k, mid in enumerate(ids):
            best[mid] = min(best.get(mid, (999, 999)), (len(ids), k))
    order = sorted(best, key=lambda m: best[m])
    return order[:n], len(order) > n


def _find_sync(query: str, max_results: int = 10) -> dict:
    svc, n = _service(), max(1, min(max_results, 50))
    alts, rest = _parse_query(query)

    def run(alts: list[str], rest: list[str], n: int) -> tuple[list[str], bool]:
        if alts:
            return _ranked(svc, alts, rest, n)
        ids = _ids(svc, [" ".join(rest)], n + 1)[0]
        return ids[:n], len(ids) > n

    if alts:
        ids, more = run(alts, rest, n)
    else:
        ids = _ids(svc, [query], n + 1)[0]  # 沒有 OR：照原樣查
        ids, more = ids[:n], len(ids) > n
    note, atoms = "", alts + rest
    content = [a for a in atoms if not _WHEN.match(a) and not a.startswith("-")]
    if not ids and content and not any(_STATE.match(a) for a in atoms):
        wide = [a for a in rest if not _WHEN.match(a)] + ["in:anywhere"]
        ids, more = run(alts, wide, 5)
        note = "原本的條件 0 封；這是自動放寬（不限日期、含封存和垃圾信）的結果，先看日期和內容對不對"
        if not ids and not alts:  # 要求每個詞都出現太嚴：改成出現任何一個
            words = [re.sub(r"^subject:", "", a, flags=re.I) for a in content if not re.match(r"(from|to|cc):", a, re.I)]
            if len(words) > 1 or words != content:
                ids, more = _ranked(svc, words, [a for a in wide if a not in content or re.match(r"(from|to|cc):", a, re.I)], 5)
                note = "原本的條件 0 封；這是放寬成「不限日期、任何一個詞出現就算」的結果，先看內容對不對"
        if not ids:
            return {"emails": [], "note": "放寬到不限日期、含封存和垃圾信也是 0 封。" + _RETRY}
        note += "。都不是的話，" + _RETRY
    words = [w for w in map(_bare, content) if len(w) > 1]
    mails = []
    for m in _batch(svc, [svc.users().messages().get(userId="me", id=i, format="full") for i in ids]):
        e = _summary(m)
        hit = _excerpt(m, f"{e['from']} {e['subject']} {e['snippet']}", words)
        if hit:
            e["match"] = hit
        where = {"SPAM": "垃圾信", "TRASH": "垃圾桶"}
        for k in where.keys() & set(m.get("labelIds", [])):
            e["where"] = where[k]
        mails.append(e)
    if more:
        note += ("；" if note else "") + f"符合的不只這 {len(mails)} 封，沒看到要找的就用更具體的詞再查"
    return {"emails": mails, **({"note": note} if note else {})}


async def find(query: str, max_results: int = 10) -> dict:
    return await asyncio.to_thread(_find_sync, query, max_results)


def _read_sync(message_id: str) -> dict:
    msg = _service().users().messages().get(userId="me", id=message_id, format="full").execute()
    plain: list[str] = []
    htmls: list[str] = []
    files: list[str] = []
    _walk(msg.get("payload", {}), plain, htmls, files)
    body = "\n".join(plain) if plain else _html_to_text("\n".join(htmls))
    if len(body) > MAX_BODY_CHARS:
        body = body[:MAX_BODY_CHARS] + "\n…（後面省略）"
    h = _headers(msg)
    return {
        **_summary(msg),
        "to": h.get("to", ""),
        "cc": h.get("cc", ""),
        "attachments": files,
        "body": body,
    }


def _modify_sync(ids: list[str], remove: list[str]) -> int:
    _service().users().messages().batchModify(userId="me", body={"ids": ids, "removeLabelIds": remove}).execute()
    return len(ids)


def _build_reply_sync(message_id: str, body: str, reply_all: bool) -> dict:
    """組好回信但不寄出，回傳預覽和要寄的 raw。"""
    orig = (
        _service()
        .users()
        .messages()
        .get(
            userId="me",
            id=message_id,
            format="metadata",
            metadataHeaders=["From", "Reply-To", "To", "Cc", "Subject", "Message-ID", "References"],
        )
        .execute()
    )
    h = _headers(orig)
    me = _my_address()
    to = h.get("reply-to") or h.get("from", "")
    cc = ""
    if reply_all:
        others = [
            f"{n} <{a}>" if n else a
            for n, a in getaddresses([h.get("to", ""), h.get("cc", "")])
            if a and a.lower() != me and a.lower() != parseaddr(to)[1].lower()
        ]
        cc = ", ".join(others)
    subject = h.get("subject", "")
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"

    m = EmailMessage()
    m["To"] = to
    if cc:
        m["Cc"] = cc
    m["Subject"] = subject
    if h.get("message-id"):
        m["In-Reply-To"] = h["message-id"]
        m["References"] = f"{h.get('references', '')} {h['message-id']}".strip()
    m.set_content(body)
    return {
        "to": to,
        "cc": cc,
        "subject": subject,
        "thread_id": orig.get("threadId"),
        "raw": base64.urlsafe_b64encode(m.as_bytes()).decode(),
    }


def _send_sync(raw: str, thread_id: str | None) -> dict:
    body = {"raw": raw}
    if thread_id:
        body["threadId"] = thread_id
    sent = _service().users().messages().send(userId="me", body=body).execute()
    return {"id": sent["id"], "thread_id": sent.get("threadId")}


async def search(query: str, max_results: int = 10) -> list[dict]:
    return await asyncio.to_thread(_search_sync, query, max_results)


async def read(message_id: str) -> dict:
    return await asyncio.to_thread(_read_sync, message_id)


async def archive(ids: list[str]) -> int:
    return await asyncio.to_thread(_modify_sync, ids, ["INBOX"])


async def mark_read(ids: list[str]) -> int:
    return await asyncio.to_thread(_modify_sync, ids, ["UNREAD"])


async def build_reply(message_id: str, body: str, reply_all: bool = False) -> dict:
    return await asyncio.to_thread(_build_reply_sync, message_id, body, reply_all)


async def send(raw: str, thread_id: str | None) -> dict:
    return await asyncio.to_thread(_send_sync, raw, thread_id)
