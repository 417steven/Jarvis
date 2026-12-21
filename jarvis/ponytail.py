"""精簡寫碼模式：JARVIS 開的 session 都帶一套「能不寫就不寫」的規則。等級存在 data/ponytail.json，預設 full。

做法參考 ponytail（https://github.com/DietrichGebert/ponytail，MIT）；文字是自己寫的精簡版，加上省 token 的規則。
token 監控在 tokenuse.py（每個 session）和 projects.py（每個專案）。
"""
from __future__ import annotations

import shlex

from .config import settings
from .storage import read_json, write_json

FILE = settings.data_dir / "ponytail.json"
LEVELS = {"lite": "照做，但有更小的做法會先提一句", "full": "只寫必要的程式", "ultra": "動工前先質疑哪些不用做", "off": "關閉"}
_KEEP = ("Never cut: input validation at trust boundaries, error handling that prevents data loss, security, accessibility, "
         "hardware calibration and safety limits, or anything the user asked for.")
_FULL = f"""When you write or change code, work like a lazy senior developer: the best code is the code you never write.
Before editing, read the code involved and list every place the change must reach (callers, tests, config, exports).
Then take the first option that fully works: 1) skip it if nobody asked for it, and say so in one line; 2) reuse what this codebase already has; 3) the standard library or a platform feature; 4) a dependency that is already installed; 5) one clear line; 6) the least code that works.
No unrequested abstractions, options, config or "for later" code. Fix a bug once, at its root, after checking every caller.
{_KEEP}
Logic with a branch, loop, parser, money or hardware motion gets one small check that you actually run. Mark a deliberate shortcut with a comment: `shortcut: <limit>, <when to upgrade>`.
Save tokens too: read only the parts of files you need, keep command output short, and don't repeat file contents in replies.
End with one or two lines: what you skipped or did not check, and any risk."""
RULES = {
    "lite": f"When you write or change code, build what was asked. If a clearly smaller solution exists, name it in one line and let the user choose. {_KEEP}",
    "full": _FULL,
    "ultra": _FULL + "\nBefore building, question the request itself: if the need does not justify a part of it, say so and propose the smaller version first.",
}
# 傳給 session 的固定要求（skill 叫 Jarvis 用 talk 工具傳）
ASK = {
    "review": "Review the uncommitted changes (or, if there are none, the last commit) without editing anything. List at most 8 points, most important first: "
              "bugs, security, data loss, risky code without a check, and what can be deleted or replaced by something that already exists. One line each, with file:line.",
    "audit": "Look over this repository without editing anything. List at most 10 things to cut or simplify, biggest win first: dead code, duplicates, needless abstractions, "
             "dependencies used for a few lines. One line each, with file:line and roughly how many lines it saves.",
    "debt": "List every `shortcut:` comment in this repository: file:line, the limit, and when to upgrade. Say which ones already hit their limit. Don't edit anything.",
}


def level() -> str:
    v = (read_json(FILE, {}) or {}).get("level")
    return v if v in LEVELS else "full"


def set_level(v: str) -> str:
    if v not in LEVELS:
        raise ValueError("等級只有 " + "、".join(LEVELS))
    write_json(FILE, {"level": v})
    return v


def rules() -> str:
    return RULES.get(level(), "")


def flags() -> str:
    """claude 的參數：放在系統提示裡，對話壓縮後也還在。"""
    r = rules()
    return f"--append-system-prompt {shlex.quote(r)} " if r else ""
