"""把 JARVIS 這台主機上的 git repo 推到 GitHub（只推，不 commit、不 force）。

- 只由 tools.github_write 的 push 動作在主人按下確認卡片後呼叫。
- token 透過環境變數交給 git（不出現在指令列、不寫進 repo 的設定或 remote 網址）。
"""
from __future__ import annotations

import asyncio
import base64
import os
import re
from pathlib import Path

from . import github

_REMOTE = re.compile(r"^(?:https://(?:[^@/]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
_BRANCH = re.compile(r"^(?!-)[A-Za-z0-9_./-]{1,200}$")


class PushError(RuntimeError):
    pass


def _env() -> dict:
    basic = base64.b64encode(f"x-access-token:{github._token()}".encode()).decode()
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/true", "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader", "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
            "GIT_CONFIG_KEY_1": "credential.helper", "GIT_CONFIG_VALUE_1": ""}


async def _git(cwd: Path, *args: str, auth: bool = False, timeout: float = 60) -> tuple[int, str]:
    p = await asyncio.create_subprocess_exec("git", "-C", str(cwd), *args, stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.STDOUT,
                                             env=_env() if auth else {**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    try:
        out, _ = await asyncio.wait_for(p.communicate(), timeout)
    except asyncio.TimeoutError:
        p.kill()
        raise PushError(f"git {args[0]} 超過 {int(timeout)} 秒沒有結束") from None
    return p.returncode or 0, out.decode(errors="replace").strip()


async def plan(path: str, branch: str = "") -> dict:
    """檢查 repo，算出要推上去的 commit；不改任何東西。"""
    d = Path(path).expanduser()
    if not d.is_dir():
        raise PushError(f"找不到資料夾：{path}")
    rc, top = await _git(d, "rev-parse", "--show-toplevel")
    if rc:
        raise PushError("這個資料夾不是 git repo")
    d = Path(top)
    rc, url = await _git(d, "remote", "get-url", "origin")
    m = _REMOTE.match(url) if not rc else None
    if not m:
        raise PushError("這個 repo 的 origin 不是 GitHub 的 repo")
    full = f"{m.group(1)}/{m.group(2)}"
    if not branch:
        rc, branch = await _git(d, "symbolic-ref", "--short", "HEAD")
        if rc:
            raise PushError("現在不在任何分支上（detached HEAD），請指定 branch")
    if not _BRANCH.match(branch) or ".." in branch:
        raise PushError("分支名稱不合法")
    rc, head = await _git(d, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}")
    if rc:
        raise PushError(f"本機沒有分支 {branch}")
    push_url = f"https://github.com/{full}.git"
    rc, out = await _git(d, "ls-remote", push_url, f"refs/heads/{branch}", auth=True)
    if rc:
        raise PushError(f"連不到 GitHub 上的 {full}（token 沒有權限，或 repo 不存在）")
    remote = out.split()[0] if out else ""
    if remote == head:
        raise PushError(f"{branch} 已經和 GitHub 一樣，沒有東西要推")
    if remote:
        rc, _ = await _git(d, "merge-base", "--is-ancestor", remote, head)
        if rc:
            raise PushError(f"GitHub 上的 {branch} 有本機沒有的 commit，要先 pull 再推（這裡不做 force push）")
        rng = f"{remote}..{head}"
    else:
        rng = head
    _, n = await _git(d, "rev-list", "--count", rng)
    _, log = await _git(d, "log", "--format=%h %s", "-n", "20", rng)
    _, dirty = await _git(d, "status", "--porcelain")
    return {"dir": str(d), "repo": full, "branch": branch, "head": head, "new_branch": not remote, "count": int(n or 0),
            "commits": log.splitlines(), "uncommitted": len(dirty.splitlines()), "url": push_url}


async def push(p: dict) -> dict:
    d = Path(p["dir"])
    # 推卡片上看到的那個 commit，不是當下的 HEAD：確認期間 repo 若又多了 commit，不會順便被推上去
    rc, out = await _git(d, "push", p["url"], f"{p['head']}:refs/heads/{p['branch']}", auth=True, timeout=900)
    if rc:
        raise PushError("push 失敗：" + out[-400:])
    await _git(d, "update-ref", f"refs/remotes/origin/{p['branch']}", p["head"])
    return {"pushed": p["repo"], "branch": p["branch"], "commits": p["count"], "head": p["head"][:7]}
