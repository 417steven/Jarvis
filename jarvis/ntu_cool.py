"""NTU COOL（台大的 Canvas，cool.ntu.edu.tw）：只讀。

- 用主人在 NTU COOL「帳戶 → 設定 → 新增存取權杖」產生的 token，走 Canvas REST API，只發 GET。
- token 用 scripts/set_secret.sh NTU_COOL_TOKEN 填。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx

from .config import settings
from .gmail import _html_to_text


class CoolError(RuntimeError):
    pass


def configured() -> bool:
    return bool(settings.ntu_cool_token)


async def _get(path: str, params: list[tuple[str, str]] | None = None, pages: int = 3) -> list | dict:
    url = settings.ntu_cool_url.rstrip("/") + "/api/v1" + path
    out: list = []
    async with httpx.AsyncClient(timeout=20, headers={"Authorization": f"Bearer {settings.ntu_cool_token}"}) as c:
        for _ in range(pages):
            r = await c.get(url, params=params)
            if r.status_code == 401:
                raise CoolError("NTU COOL 不接受這個 token（過期或被撤銷），請主人重新產生")
            if r.status_code >= 400:
                raise CoolError(f"NTU COOL 回 {r.status_code}：{r.text[:200]}")
            data = r.json()
            if not isinstance(data, list):
                return data
            out += data
            nxt = r.links.get("next", {}).get("url")
            if not nxt:
                break
            url, params = nxt, None
    return out


def _text(html: str | None, limit: int = 1500) -> str:
    return _html_to_text(html or "")[:limit]


async def courses() -> list[dict]:
    data = await _get("/courses", [("enrollment_state", "active"), ("per_page", "50"), ("include[]", "term")])
    return [{"id": c["id"], "name": c.get("name"), "code": c.get("course_code"), "term": (c.get("term") or {}).get("name")}
            for c in data if c.get("name")]


async def todo() -> list[dict]:
    """還沒交、快到期的作業和測驗。"""
    data = await _get("/users/self/todo", [("per_page", "50")])
    out = []
    for t in data:
        a = t.get("assignment") or t.get("quiz") or {}
        out.append({"type": t.get("type"), "course": t.get("context_name"), "title": a.get("name") or a.get("title"),
                    "due_at": a.get("due_at"), "points": a.get("points_possible"), "url": a.get("html_url") or t.get("html_url")})
    return out


async def upcoming(days: int = 14) -> list[dict]:
    """接下來幾天的行事曆項目：作業期限、測驗、活動。"""
    now = datetime.now(timezone.utc)
    data = await _get("/planner/items", [("start_date", now.strftime("%Y-%m-%dT%H:%M:%SZ")),
                                         ("end_date", (now + timedelta(days=max(1, min(days, 60)))).strftime("%Y-%m-%dT%H:%M:%SZ")),
                                         ("per_page", "50")])
    out = []
    for p in data:
        pl = p.get("plannable") or {}
        sub = p.get("submissions") if isinstance(p.get("submissions"), dict) else {}
        out.append({"type": p.get("plannable_type"), "course": p.get("context_name"), "title": pl.get("title") or pl.get("name"),
                    "date": p.get("plannable_date"), "submitted": sub.get("submitted"), "graded": sub.get("graded"),
                    "url": settings.ntu_cool_url.rstrip("/") + p["html_url"] if p.get("html_url", "").startswith("/") else p.get("html_url")})
    return out


async def announcements(course_id: int | None = None, days: int = 14) -> list[dict]:
    ids = [course_id] if course_id else [c["id"] for c in await courses()]
    if not ids:
        return []
    params = [("context_codes[]", f"course_{i}") for i in ids[:30]]
    params += [("start_date", (datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 120)))).strftime("%Y-%m-%d")),
               ("per_page", "30")]
    data = await _get("/announcements", params, pages=1)
    return [{"course_id": int(str(a.get("context_code", "course_0")).split("_")[-1]), "title": a.get("title"),
             "posted_at": a.get("posted_at"), "author": (a.get("author") or {}).get("display_name"),
             "message": _text(a.get("message")), "url": a.get("html_url")} for a in data]


async def assignments(course_id: int) -> list[dict]:
    data = await _get(f"/courses/{int(course_id)}/assignments",
                      [("per_page", "50"), ("order_by", "due_at"), ("include[]", "submission")])
    out = []
    for a in data:
        sub = a.get("submission") or {}
        out.append({"id": a["id"], "name": a.get("name"), "due_at": a.get("due_at"), "points": a.get("points_possible"),
                    "submitted": bool(sub.get("submitted_at")), "score": sub.get("score"), "grade": sub.get("grade"),
                    "description": _text(a.get("description"), 800), "url": a.get("html_url")})
    return out
