"""主人的台大信箱：只讀。

台大有兩套信箱，用 .env 的 NTU_MAIL_PROTO 選：
- pop3（預設）＝舊的 NTU Webmail（webmail.ntu.edu.tw）。它對外只開 POP3（msa.ntu.edu.tw:995，教職員是 ccms.ntu.edu.tw）。
  用 TOP 讀信，不下 DELE，所以信不會被刪、也不會被搬走。POP3 沒有已讀／未讀和資料夾，只看得到收件匣。
- imap＝NTU Mail 2.0（Exchange，mail.ntu.edu.tw:993）。用 BODY.PEEK 讀，不會把信標成已讀。

帳號放 NTU_MAIL_USER（學號，不用加 @ntu.edu.tw），密碼用 scripts/set_secret.sh NTU_MAIL_PASSWORD 填。
"""
from __future__ import annotations

import asyncio
import imaplib
import poplib
import ssl
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from .config import settings
from .own_mail import _full_text, _parse


def configured() -> bool:
    return bool(settings.ntu_mail_user and settings.ntu_mail_password)


def _connect():
    m = imaplib.IMAP4_SSL(settings.ntu_mail_host, 993, ssl_context=ssl.create_default_context(), timeout=30)
    try:
        m.login(settings.ntu_mail_user, settings.ntu_mail_password)
    except imaplib.IMAP4.error as e:
        raise RuntimeError(f"登入台大信箱失敗（帳號或密碼不對，或學校擋了 IMAP）：{e}") from None
    return m


def _list_sync(limit: int, unread_only: bool, days: int) -> list[dict]:
    crit = ["UNSEEN"] if unread_only else []
    if days > 0:
        crit += ["SINCE", (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")]
    with _connect() as m:
        m.select("INBOX", readonly=True)
        _, data = m.uid("search", None, *(crit or ["ALL"]))
        uids = [int(x) for x in (data[0] or b"").split()][-max(1, min(limit, 50)):]
        out = []
        for u in reversed(uids):
            _, d = m.uid("fetch", str(u), "(FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
            raw = next((x[1] for x in d if isinstance(x, tuple)), None)
            flags = b" ".join(x[0] if isinstance(x, tuple) else x for x in d if x)
            if not raw:
                continue
            msg = _parse(raw)
            out.append({"uid": u, "from": str(msg.get("From", "")), "subject": str(msg.get("Subject", "")),
                        "date": str(msg.get("Date", "")), "read": b"\\Seen" in flags})
        return out


def _read_sync(uid: int) -> dict:
    with _connect() as m:
        m.select("INBOX", readonly=True)
        _, d = m.uid("fetch", str(int(uid)), "(BODY.PEEK[])")
        raw = next((x[1] for x in d if isinstance(x, tuple)), None)
        if not raw:
            raise ValueError(f"找不到 uid {uid} 這封信")
        msg = _parse(raw)
    return {
        "uid": int(uid), "from": str(msg.get("From", "")), "to": str(msg.get("To", "")), "cc": str(msg.get("Cc", "")),
        "subject": str(msg.get("Subject", "")), "date": str(msg.get("Date", "")), "body": _full_text(msg),
        "attachments": [p.get_filename() for p in msg.iter_attachments() if p.get_filename()],
    }


# ---------- POP3（NTU Webmail）----------
def _pop():
    m = poplib.POP3_SSL(settings.ntu_mail_host, 995, context=ssl.create_default_context(), timeout=30)
    try:
        m.user(settings.ntu_mail_user)
        m.pass_(settings.ntu_mail_password)
    except poplib.error_proto as e:
        try:
            m.close()
        except Exception:  # noqa: BLE001
            pass
        raise RuntimeError(f"登入台大 Webmail 失敗（帳號或密碼不對）：{e}") from None
    return m


def _pop_list_sync(limit: int, days: int) -> list[dict]:
    m = _pop()
    try:
        count = m.stat()[0]
        uidl = {int(x.split()[0]): x.split()[1].decode() for x in m.uidl()[1]}
        since = datetime.now(timezone.utc) - timedelta(days=days) if days > 0 else None
        limit = max(1, min(limit, 50))
        rows = []
        # 信箱裡的順序不一定照日期（公告信的日期是排程時間）：多看一些信頭，再照日期排
        for n in range(count, max(0, count - max(120, limit * 3)), -1):
            msg = _parse(b"\r\n".join(m.top(n, 0)[1]))
            try:
                when = parsedate_to_datetime(str(msg.get("Date", "")))
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
            except Exception:  # noqa: BLE001
                when = datetime.fromtimestamp(0, timezone.utc)
            if since is not None and when < since:
                continue
            rows.append((when, {"uid": uidl.get(n, str(n)), "from": str(msg.get("From", "")),
                                "subject": str(msg.get("Subject", "")), "date": str(msg.get("Date", ""))}))
        rows.sort(key=lambda r: r[0], reverse=True)
        out = [r[1] for r in rows[:limit]]
        return out
    finally:
        try:
            m.quit()
        except Exception:  # noqa: BLE001
            pass


def _pop_read_sync(uid: str) -> dict:
    m = _pop()
    try:
        n = next((int(x.split()[0]) for x in m.uidl()[1] if x.split()[1].decode() == str(uid)), None)
        if n is None:
            raise ValueError(f"找不到 uid {uid} 這封信（可能已經被刪掉或搬走）")
        size = int(m.list(n).split()[-1])
        if size > 30 * 1024 * 1024:
            raise ValueError(f"這封信有 {size / 1048576:.0f} MB，太大了")
        msg = _parse(b"\r\n".join(m.top(n, 10_000_000)[1]))  # TOP：拿全文但不算「收走」
    finally:
        try:
            m.quit()
        except Exception:  # noqa: BLE001
            pass
    return {
        "uid": str(uid), "from": str(msg.get("From", "")), "to": str(msg.get("To", "")), "cc": str(msg.get("Cc", "")),
        "subject": str(msg.get("Subject", "")), "date": str(msg.get("Date", "")), "body": _full_text(msg),
        "attachments": [p.get_filename() for p in msg.iter_attachments() if p.get_filename()],
    }


def is_pop() -> bool:
    return settings.ntu_mail_proto != "imap"


async def list_inbox(limit: int = 10, unread_only: bool = False, days: int = 0) -> list[dict]:
    if is_pop():
        return await asyncio.to_thread(_pop_list_sync, limit, days)
    return await asyncio.to_thread(_list_sync, limit, unread_only, days)


async def read(uid) -> dict:
    if is_pop():
        return await asyncio.to_thread(_pop_read_sync, str(uid))
    return await asyncio.to_thread(_read_sync, int(uid))
