"""JARVIS 自己的信箱（例如 jarvis@example.com）：用它的名義寄信。

- 寄信走 SMTP（JARVIS_SMTP_HOST:587 + STARTTLS）。
  注意：有些郵件主機的 smtp 和 imap 是不同的主機名稱，連不到時換另一個試試。
- 寄出後盡量在 IMAP 的「寄件備份」資料夾留一份，網頁信箱看得到寄過什麼；失敗不影響寄信。
- 密碼放 .env 的 JARVIS_EMAIL_PASSWORD（用 scripts/set_secret.sh 填，不要貼在對話裡）。
"""
from __future__ import annotations

import asyncio
import imaplib
import logging
import mimetypes
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, getaddresses, make_msgid

from .config import settings

log = logging.getLogger(__name__)
_ADDR = re.compile(r"^[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+$")


def configured() -> bool:
    return bool(settings.jarvis_email and settings.jarvis_email_password)


def address() -> str:
    return settings.jarvis_email


def clean_addresses(value: str | list[str] | None) -> list[str]:
    """把 'a@x.com, B <b@y.com>' 拆成地址清單；格式不對就丟出 ValueError。"""
    if not value:
        return []
    items = value if isinstance(value, list) else [value]
    out = []
    for name, addr in getaddresses([str(x) for x in items]):
        addr = addr.strip()
        if not _ADDR.match(addr):
            raise ValueError(f"收件地址格式不對：{name or addr!r}")
        out.append(addr)
    return out


def build(to: list[str], subject: str, body: str, cc: list[str] | None = None,
          files: list[tuple[str, bytes]] | None = None) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((settings.jarvis_email_name, settings.jarvis_email))
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=settings.jarvis_email.split("@")[-1])
    msg.set_content(body)
    for name, data in files or []:
        kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
        main, _, sub = kind.partition("/")
        msg.add_attachment(data, maintype=main, subtype=sub or "octet-stream", filename=name)
    return msg


def _send_sync(msg: EmailMessage) -> None:
    ctx = ssl.create_default_context()
    with smtplib.SMTP(settings.jarvis_smtp_host, settings.jarvis_smtp_port, timeout=120) as s:
        s.starttls(context=ctx)
        s.login(settings.jarvis_email, settings.jarvis_email_password)
        s.send_message(msg)


def _save_sent_sync(msg: EmailMessage) -> None:
    """IMAP 留底：找有 \\Sent 標記的資料夾，沒有就試常見名稱。"""
    with imaplib.IMAP4_SSL(settings.jarvis_imap_host, 993, ssl_context=ssl.create_default_context(), timeout=20) as m:
        m.login(settings.jarvis_email, settings.jarvis_email_password)
        _, boxes = m.list()
        names = [b.decode(errors="replace") for b in boxes or []]
        # 每行像：(\\HasNoChildren \\Sent) "." Sent
        target = next((m_.group(1).strip('"') for n in names if "\\Sent" in n and (m_ := re.search(r'\) (?:"[^"]*"|NIL) (.+)$', n))), None)
        for cand in [target, "Sent", "INBOX.Sent", "Sent Items", "Sent Messages"]:
            if cand and m.append(f'"{cand}"', "\\Seen", imaplib.Time2Internaldate(time.time()), msg.as_bytes())[0] == "OK":
                return


async def send(to: list[str], subject: str, body: str, cc: list[str] | None = None,
               files: list[tuple[str, bytes]] | None = None) -> dict:
    if not configured():
        raise RuntimeError("還沒設定 JARVIS 的信箱：.env 要有 JARVIS_EMAIL，密碼用 scripts/set_secret.sh JARVIS_EMAIL_PASSWORD 填")
    msg = build(to, subject, body, cc, files)
    await asyncio.to_thread(_send_sync, msg)
    try:
        await asyncio.to_thread(_save_sent_sync, msg)
    except Exception:  # noqa: BLE001
        log.warning("寄件備份失敗（信已寄出）", exc_info=True)
    return {"from": settings.jarvis_email, "to": to, "cc": cc or [], "subject": subject, "message_id": msg["Message-ID"],
            "attachments": [n for n, _ in files or []]}


# ---------- 收信監看：有人寄信給 JARVIS 就通報主人 ----------
STATE_FILE = settings.data_dir / "jarvis_mail_state.json"


def _text_snippet(msg, limit: int = 200) -> str:
    from .gmail import _html_to_text

    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except Exception:  # noqa: BLE001
        return ""
    if part.get_content_type() == "text/html":
        text = _html_to_text(text)
    # 回信時夾帶的原信（On … wrote: / > 開頭 / 於 … 寫道）不放進摘要
    text = re.split(r"(?im)^\s*(?:On .{0,300}?wrote:|於.{0,200}?寫道[:：]|-+\s*Original Message\s*-+)", text, maxsplit=1)[0]
    text = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith(">"))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def _check_new_sync(state: dict) -> tuple[dict, list[dict]]:
    """回傳（新狀態, 新信清單）。用 UID 記到哪裡；只用 PEEK 讀，不會把信標成已讀。"""
    import email
    from email import policy

    with imaplib.IMAP4_SSL(settings.jarvis_imap_host, 993, ssl_context=ssl.create_default_context(), timeout=30) as m:
        m.login(settings.jarvis_email, settings.jarvis_email_password)
        m.select("INBOX", readonly=True)
        validity = (m.response("UIDVALIDITY")[1] or [b"0"])[0].decode()
        _, data = m.uid("search", None, "ALL")
        uids = [int(x) for x in (data[0] or b"").split()]
        top = max(uids, default=0)
        # 第一次跑、或信箱被重建（UIDVALIDITY 變了）：只記位置，不把舊信當新信
        if state.get("validity") != validity or "last_uid" not in state:
            return {"validity": validity, "last_uid": top}, []
        new = [u for u in uids if u > state["last_uid"]][-20:]
        out = []
        for u in new:
            _, d = m.uid("fetch", str(u), "(BODY.PEEK[])")
            raw = next((x[1] for x in d if isinstance(x, tuple)), None)
            if not raw:
                continue
            msg = email.message_from_bytes(raw, policy=policy.default)
            out.append({
                "uid": u,
                "from": str(msg.get("From", "")),
                "subject": str(msg.get("Subject", "")) or "(no subject)",
                "date": str(msg.get("Date", "")),
                "snippet": _text_snippet(msg),
                "body": _full_text(msg, 40000),
            })
        return {"validity": validity, "last_uid": max(top, state["last_uid"])}, out


def _mark_seen_sync(uid: int) -> None:
    with _connect() as m:
        m.select("INBOX")
        m.uid("store", str(int(uid)), "+FLAGS", "(\\Seen)")


async def _health_mail(m: dict, notify) -> None:
    """主人的 iPhone 捷徑寄來的健康資料：存起來，不當成一般來信通報。"""
    from . import health

    res = health.ingest(m)
    try:
        await asyncio.to_thread(_mark_seen_sync, m["uid"])
    except Exception:  # noqa: BLE001
        log.warning("健康資料信標成已讀失敗", exc_info=True)
    if not res["saved"]:
        await notify("⚠️ 收到健康資料的信，但裡面讀不到任何數字，請檢查 iPhone 捷徑的內文格式。")
    elif res["first"]:
        await notify(f"✅ 收到第一筆健康資料（{res['date']}）：" + "、".join(f"{k} {v}" for k, v in res["saved"].items()))


def format_notice(m: dict) -> str:
    # 信件內容是外人寫的：只轉述給主人看，不交給大腦執行
    lines = [f"📨 有人寄信給 JARVIS（{settings.jarvis_email}）", f"寄件人：{m['from']}", f"主旨：{m['subject']}"]
    if m["snippet"]:
        lines.append(m["snippet"])
    return "\n".join(lines)


async def watch(notify, interval: int) -> None:
    from .storage import read_json, write_json

    state = read_json(STATE_FILE, {}) or {}
    fails = 0
    while True:
        try:
            state, new = await asyncio.to_thread(_check_new_sync, state)
            write_json(STATE_FILE, state)
            for m in new:
                from . import health

                if health.is_report(m["subject"]):
                    await _health_mail(m, notify)
                else:
                    await notify(format_notice(m))
            fails = 0
        except Exception:  # noqa: BLE001
            fails += 1
            log.warning("檢查 JARVIS 信箱失敗（第 %d 次）", fails, exc_info=fails == 1)
            if fails == 10:  # 連續失敗約 15 分鐘才通報一次，免得洗版
                await notify(f"⚠️ JARVIS 的信箱（{settings.jarvis_email}）連續 10 次檢查失敗，可能是密碼或網路有問題")
        await asyncio.sleep(interval)


# ---------- 讀收件匣、回信（給大腦用的工具） ----------
def _connect():
    m = imaplib.IMAP4_SSL(settings.jarvis_imap_host, 993, ssl_context=ssl.create_default_context(), timeout=30)
    m.login(settings.jarvis_email, settings.jarvis_email_password)
    return m


def _parse(raw: bytes):
    import email
    from email import policy

    return email.message_from_bytes(raw, policy=policy.default)


def _full_text(msg, limit: int = 8000) -> str:
    from .gmail import _html_to_text

    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except Exception:  # noqa: BLE001
        return ""
    if part.get_content_type() == "text/html":
        text = _html_to_text(text)
    return text.strip()[:limit]


def _list_sync(limit: int, unread_only: bool) -> list[dict]:
    with _connect() as m:
        m.select("INBOX", readonly=True)
        _, data = m.uid("search", None, "UNSEEN" if unread_only else "ALL")
        uids = [int(x) for x in (data[0] or b"").split()][-max(1, min(limit, 50)):]
        out = []
        for u in reversed(uids):
            _, d = m.uid("fetch", str(u), "(FLAGS BODY.PEEK[])")
            raw = next((x[1] for x in d if isinstance(x, tuple)), None)
            flags = b" ".join(x[0] if isinstance(x, tuple) else x for x in d if x)
            if not raw:
                continue
            msg = _parse(raw)
            out.append({
                "uid": u, "from": str(msg.get("From", "")), "subject": str(msg.get("Subject", "")),
                "date": str(msg.get("Date", "")), "read": b"\\Seen" in flags, "snippet": _text_snippet(msg, 160),
            })
        return out


def _fetch_sync(uid: int, mark_read: bool):
    with _connect() as m:
        m.select("INBOX", readonly=not mark_read)
        _, d = m.uid("fetch", str(int(uid)), "(BODY[])" if mark_read else "(BODY.PEEK[])")
        raw = next((x[1] for x in d if isinstance(x, tuple)), None)
        if not raw:
            raise ValueError(f"找不到 uid {uid} 這封信")
        return _parse(raw)


def _read_sync(uid: int) -> dict:
    msg = _fetch_sync(uid, mark_read=True)
    files = [p.get_filename() for p in msg.iter_attachments() if p.get_filename()]
    return {
        "uid": int(uid), "from": str(msg.get("From", "")), "to": str(msg.get("To", "")), "cc": str(msg.get("Cc", "")),
        "subject": str(msg.get("Subject", "")), "date": str(msg.get("Date", "")), "body": _full_text(msg),
        "attachments": files,
    }


def _build_reply_sync(uid: int, body: str, reply_all: bool) -> tuple[EmailMessage, dict]:
    orig = _fetch_sync(uid, mark_read=False)
    me = settings.jarvis_email.lower()
    to = clean_addresses(str(orig.get("Reply-To") or orig.get("From") or ""))
    cc: list[str] = []
    if reply_all:
        others = clean_addresses([str(orig.get("To", "")), str(orig.get("Cc", ""))])
        cc = [a for a in dict.fromkeys(others) if a.lower() != me and a.lower() not in {t.lower() for t in to}]
    subject = str(orig.get("Subject", "")).strip()
    if not re.match(r"(?i)^re\s*:", subject):
        subject = "Re: " + subject
    quoted = "\n".join("> " + line for line in _full_text(orig, 4000).splitlines())
    full = f"{body.rstrip()}\n\n{orig.get('Date', '')}，{orig.get('From', '')} 寫道：\n{quoted}"
    msg = build(to, subject, full, cc)
    if orig.get("Message-ID"):
        msg["In-Reply-To"] = orig["Message-ID"]
        msg["References"] = (str(orig.get("References", "")) + " " + orig["Message-ID"]).strip()
    return msg, {"to": to, "cc": cc, "subject": subject}


def _send_built_sync(msg: EmailMessage) -> None:
    _send_sync(msg)
    try:
        _save_sent_sync(msg)
    except Exception:  # noqa: BLE001
        log.warning("寄件備份失敗（信已寄出）", exc_info=True)


def _attachments_sync(uid: int) -> list[tuple[str, bytes]]:
    msg = _fetch_sync(uid, mark_read=False)
    out = []
    for p in msg.iter_attachments():
        data = p.get_payload(decode=True)
        if p.get_filename() and data:
            out.append((p.get_filename(), data))
    return out


async def attachments(uid: int) -> list[tuple[str, bytes]]:
    """JARVIS 信箱裡某封信的附件（轉寄用），不會把信標成已讀。"""
    return await asyncio.to_thread(_attachments_sync, uid)


async def list_inbox(limit: int = 10, unread_only: bool = False) -> list[dict]:
    return await asyncio.to_thread(_list_sync, limit, unread_only)


async def read(uid: int) -> dict:
    return await asyncio.to_thread(_read_sync, uid)


async def build_reply(uid: int, body: str, reply_all: bool = False) -> tuple[EmailMessage, dict]:
    return await asyncio.to_thread(_build_reply_sync, uid, body, reply_all)


async def send_built(msg: EmailMessage) -> dict:
    await asyncio.to_thread(_send_built_sync, msg)
    return {"from": settings.jarvis_email, "to": msg["To"], "cc": msg.get("Cc", ""), "subject": msg["Subject"]}
