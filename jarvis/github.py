"""GitHub：只讀。

- 用主人產生的 fine-grained personal access token（只給唯讀權限），走 GitHub REST API，只發 GET。
- token 用 scripts/set_secret.sh GITHUB_TOKEN 填；不寫進記憶、不進 log（只放在 Authorization 標頭）。
"""
from __future__ import annotations

import re

import httpx

from .config import settings

API = "https://api.github.com"
_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


class GitHubError(RuntimeError):
    pass


def _token() -> str:
    """啟動時 .env 裡有就用；沒有就每次重讀 .env，主人填好 token 後不必重啟。"""
    if settings.github_token:
        return settings.github_token
    from dotenv import dotenv_values

    from .config import ROOT

    return (dotenv_values(ROOT / ".env").get("GITHUB_TOKEN") or "").strip()


def configured() -> bool:
    return bool(_token())


def full_name(repo: str) -> str:
    """「repo」或「owner/repo」→「owner/repo」；沒寫 owner 就用主人的帳號。"""
    repo = (repo or "").strip().removeprefix("https://github.com/").removesuffix(".git").strip("/")
    owner, _, name = repo.rpartition("/")
    owner = owner or settings.github_user
    if not (_NAME.match(owner or "") and _NAME.match(name or "")) or {owner, name} & {".", ".."}:
        raise GitHubError("repo 要寫成「owner/名稱」或只寫名稱")
    return f"{owner}/{name}"


async def _get(path: str, params: dict | None = None, pages: int = 1) -> list | dict:
    url = API + path
    out: list = []
    headers = {"Authorization": f"Bearer {_token()}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "jarvis-assistant"}
    async with httpx.AsyncClient(timeout=20, headers=headers) as c:
        for _ in range(pages):
            r = await c.get(url, params=params)
            if r.status_code == 401:
                raise GitHubError("GitHub 不接受這個 token（過期或被撤銷），請主人重新產生")
            if r.status_code == 403 and r.headers.get("x-ratelimit-remaining") == "0":
                raise GitHubError("GitHub API 次數用完了，晚點再試")
            if r.status_code in (403, 404):
                raise GitHubError(f"GitHub 回 {r.status_code}：找不到，或這個 token 沒有權限看（{path}）")
            if r.status_code >= 400:
                raise GitHubError(f"GitHub 回 {r.status_code}：{r.text[:200]}")
            data = r.json()
            if not isinstance(data, list):
                return data
            out += data
            nxt = r.links.get("next", {}).get("url")
            if not nxt or not nxt.startswith(API + "/"):
                break
            url, params = nxt, None
    return out


def _n(limit, default: int = 20, top: int = 100) -> int:
    try:
        return max(1, min(int(limit or default), top))
    except (TypeError, ValueError):
        return default


def _cut(s: str | None, n: int = 600) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[:n] + "…"


async def repos(limit: int = 50) -> list[dict]:
    """主人看得到的 repo（含私人），最近 push 的在前。"""
    data = await _get("/user/repos", {"per_page": 100, "sort": "pushed", "affiliation": "owner,collaborator,organization_member"}, pages=3)
    return [{"repo": r["full_name"], "private": r.get("private"), "pushed_at": r.get("pushed_at"),
             "default_branch": r.get("default_branch"), "size_kb": r.get("size"), "description": _cut(r.get("description"), 120),
             "archived": r.get("archived") or None, "fork": r.get("fork") or None} for r in data[:_n(limit, 50, 300)]]


async def repo(name: str) -> dict:
    fn = full_name(name)
    r = await _get(f"/repos/{fn}")
    branches = await _get(f"/repos/{fn}/branches", {"per_page": 30})
    return {"repo": r["full_name"], "private": r.get("private"), "description": _cut(r.get("description"), 200),
            "default_branch": r.get("default_branch"), "pushed_at": r.get("pushed_at"), "updated_at": r.get("updated_at"),
            "size_kb": r.get("size"), "open_issues_and_prs": r.get("open_issues_count"), "url": r.get("html_url"),
            "branches": [{"name": b["name"], "sha": b["commit"]["sha"][:7]} for b in branches]}


async def commits(name: str, branch: str = "", limit: int = 10) -> list[dict]:
    params = {"per_page": _n(limit, 10, 50)}
    if branch:
        params["sha"] = branch
    data = await _get(f"/repos/{full_name(name)}/commits", params)
    out = []
    for c in data:
        g = c.get("commit") or {}
        out.append({"sha": c["sha"][:7], "date": (g.get("committer") or {}).get("date"),
                    "author": (g.get("author") or {}).get("name"), "message": _cut(g.get("message"), 200)})
    return out


async def releases(name: str, limit: int = 10) -> list[dict]:
    data = await _get(f"/repos/{full_name(name)}/releases", {"per_page": _n(limit, 10, 30)})
    return [{"tag": r.get("tag_name"), "name": r.get("name"), "draft": r.get("draft") or None,
             "prerelease": r.get("prerelease") or None, "published_at": r.get("published_at"),
             "notes": _cut(r.get("body"), 400), "url": r.get("html_url"),
             "assets": [{"name": a["name"], "size_bytes": a.get("size"), "size_mb": round((a.get("size") or 0) / 1048576, 1),
                         "state": a.get("state"), "uploaded_at": a.get("updated_at"), "downloads": a.get("download_count")}
                        for a in r.get("assets") or []]} for r in data]


async def files(name: str, path: str = "", branch: str = "") -> list[dict] | dict:
    """列出 repo 裡某個資料夾的檔案（名稱、大小），或看單一檔案的大小；不讀內容。"""
    path = (path or "").strip().strip("/")
    if ".." in path.split("/"):
        raise GitHubError("path 不能有 ..")
    data = await _get(f"/repos/{full_name(name)}/contents/{path}", {"ref": branch} if branch else None)
    items = data if isinstance(data, list) else [data]
    return [{"path": f.get("path"), "type": f.get("type"), "size_bytes": f.get("size") if f.get("type") == "file" else None}
            for f in items[:300]]


async def issues(name: str, state: str = "open", limit: int = 20) -> list[dict]:
    data = await _get(f"/repos/{full_name(name)}/issues", {"state": state if state in ("open", "closed", "all") else "open",
                                                             "per_page": _n(limit)})
    return [{"number": i["number"], "title": i.get("title"), "state": i.get("state"), "author": (i.get("user") or {}).get("login"),
             "labels": [x.get("name") for x in i.get("labels") or []], "comments": i.get("comments"),
             "updated_at": i.get("updated_at"), "body": _cut(i.get("body"), 400), "url": i.get("html_url")}
            for i in data if "pull_request" not in i]


async def pulls(name: str, state: str = "open", limit: int = 20) -> list[dict]:
    data = await _get(f"/repos/{full_name(name)}/pulls", {"state": state if state in ("open", "closed", "all") else "open",
                                                            "per_page": _n(limit)})
    return [{"number": p["number"], "title": p.get("title"), "state": p.get("state"), "draft": p.get("draft") or None,
             "merged_at": p.get("merged_at"), "author": (p.get("user") or {}).get("login"),
             "from": (p.get("head") or {}).get("ref"), "into": (p.get("base") or {}).get("ref"),
             "updated_at": p.get("updated_at"), "body": _cut(p.get("body"), 400), "url": p.get("html_url")} for p in data]


async def item(name: str, number: int) -> dict:
    """單一 issue 或 PR 的內容和最近留言。"""
    fn = full_name(name)
    i = await _get(f"/repos/{fn}/issues/{int(number)}")
    cs = await _get(f"/repos/{fn}/issues/{int(number)}/comments", {"per_page": 20})
    return {"number": i["number"], "kind": "pull_request" if "pull_request" in i else "issue", "title": i.get("title"),
            "state": i.get("state"), "author": (i.get("user") or {}).get("login"), "updated_at": i.get("updated_at"),
            "body": _cut(i.get("body"), 3000), "url": i.get("html_url"),
            "comments": [{"author": (c.get("user") or {}).get("login"), "at": c.get("created_at"), "body": _cut(c.get("body"), 800)}
                         for c in cs]}


# ---------------- 寫入：只由 tools.github_write 在主人按下確認卡片後呼叫 ----------------

UPLOAD_MAX = 2 * 1024 ** 3  # GitHub 單一 Release 檔案上限 2 GiB


async def _send(method: str, path: str, body: dict | None = None) -> dict:
    headers = {"Authorization": f"Bearer {_token()}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "jarvis-assistant"}
    async with httpx.AsyncClient(timeout=30, headers=headers) as c:
        r = await c.request(method, API + path, json=body)
    if r.status_code == 401:
        raise GitHubError("GitHub 不接受這個 token（過期或被撤銷）")
    if r.status_code in (403, 404):
        raise GitHubError(f"GitHub 回 {r.status_code}：找不到，或這個 token 沒有寫入權限（{path}）")
    if r.status_code >= 400:
        raise GitHubError(f"GitHub 回 {r.status_code}：{r.text[:300]}")
    return r.json() if r.content else {}


async def create_issue(name: str, title: str, body: str = "") -> dict:
    r = await _send("POST", f"/repos/{full_name(name)}/issues", {"title": title, "body": body})
    return {"number": r.get("number"), "url": r.get("html_url")}


async def comment(name: str, number: int, body: str) -> dict:
    r = await _send("POST", f"/repos/{full_name(name)}/issues/{int(number)}/comments", {"body": body})
    return {"url": r.get("html_url")}


async def set_state(name: str, number: int, state: str) -> dict:
    r = await _send("PATCH", f"/repos/{full_name(name)}/issues/{int(number)}", {"state": state})
    return {"number": r.get("number"), "state": r.get("state"), "url": r.get("html_url")}


async def merge_pull(name: str, number: int, method: str = "merge") -> dict:
    r = await _send("PUT", f"/repos/{full_name(name)}/pulls/{int(number)}/merge", {"merge_method": method})
    return {"merged": r.get("merged"), "sha": (r.get("sha") or "")[:7], "message": r.get("message")}


async def create_release(name: str, tag: str, title: str = "", notes: str = "", branch: str = "",
                         draft: bool = False, prerelease: bool = False) -> dict:
    body = {"tag_name": tag, "name": title or tag, "body": notes, "draft": bool(draft), "prerelease": bool(prerelease)}
    if branch:
        body["target_commitish"] = branch
    r = await _send("POST", f"/repos/{full_name(name)}/releases", body)
    return {"tag": r.get("tag_name"), "id": r.get("id"), "draft": r.get("draft"), "url": r.get("html_url")}


async def _release(fn: str, tag: str) -> dict:
    return await _get(f"/repos/{fn}/releases/tags/{tag}")


async def upload_asset(name: str, tag: str, filename: str, data) -> dict:
    """data：bytes，或本機檔案路徑（Path，串流上傳）。"""
    from pathlib import Path
    from urllib.parse import quote

    fn = full_name(name)
    rel = await _release(fn, tag)
    url = f"https://uploads.github.com/repos/{fn}/releases/{rel['id']}/assets?name={quote(filename, safe='')}"
    headers = {"Authorization": f"Bearer {_token()}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "jarvis-assistant",
               "Content-Type": "application/octet-stream"}

    async def _stream(p: Path):
        with p.open("rb") as f:
            while chunk := f.read(1 << 20):
                yield chunk

    if isinstance(data, Path):
        headers["Content-Length"] = str(data.stat().st_size)
        content = _stream(data)
    else:
        content = data
    async with httpx.AsyncClient(timeout=httpx.Timeout(60, write=3600, read=600), headers=headers) as c:
        r = await c.post(url, content=content)
    if r.status_code == 422:
        raise GitHubError(f"這個 Release 已經有同名的檔案 {filename}（要先刪掉舊的）")
    if r.status_code >= 400:
        raise GitHubError(f"上傳失敗，GitHub 回 {r.status_code}：{r.text[:300]}")
    a = r.json()
    return {"name": a.get("name"), "size_bytes": a.get("size"), "state": a.get("state"), "url": a.get("browser_download_url")}


async def delete_asset(name: str, tag: str, filename: str) -> dict:
    fn = full_name(name)
    rel = await _release(fn, tag)
    hit = [a for a in rel.get("assets") or [] if a.get("name") == filename]
    if not hit:
        raise GitHubError(f"Release {tag} 裡沒有 {filename}")
    await _send("DELETE", f"/repos/{fn}/releases/assets/{hit[0]['id']}")
    return {"deleted": filename}


async def delete_release(name: str, tag: str) -> dict:
    fn = full_name(name)
    rel = await _release(fn, tag)
    await _send("DELETE", f"/repos/{fn}/releases/{rel['id']}")
    return {"deleted_release": tag, "note": "git tag 還留著"}
