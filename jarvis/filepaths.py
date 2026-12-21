"""/path：最近經手的檔案放在哪（session 交來的、Jarvis 傳到畫面上的、主人上傳後存進伺服器的）。不經過大腦。"""
from __future__ import annotations

import time

from . import showfile
from .config import settings
from .storage import read_json, write_json

COPY = f"local:{showfile.ROOT}/"
UPLOADS = settings.data_dir / "uploads.json"  # 主人上傳後存進伺服器的：[{name, at（主機:路徑）, t}]


def note_upload(name: str, at: str) -> None:
    rows = [r for r in read_json(UPLOADS, []) or [] if r.get("at") != at]
    write_json(UPLOADS, [*rows, {"name": name, "at": at, "t": time.time()}][-200:])


def rows(q: str = "") -> list[dict]:
    """新的在前；同一個位置只留最新的一次。"""
    out = [{"name": r["name"], "at": r["at"], "t": r["t"], "by": "你上傳的"} for r in read_json(UPLOADS, []) or []]
    shown = showfile.recent(400)
    known = {(m["name"], m.get("size")) for m in shown if m.get("host") and m.get("path")}
    for m in shown:
        if not (m.get("host") and m.get("path")) and (m["name"], m.get("size")) in known:
            continue  # 同一個檔案有原本的位置，就不列這台的副本
        out.append({"name": m["name"], "at": f"{m['host']}:{showfile.origin(m)}" if m.get("host") and m.get("path") else f"local:{showfile.ROOT / m['id'] / m['name']}",
                    "t": m.get("t", 0), "by": ""})
    seen, uniq, words = set(), [], q.lower().split()
    for r in sorted(out, key=lambda r: -r["t"]):
        if r["at"] in seen or not all(w in (r["name"] + r["at"]).lower() for w in words):
            continue
        seen.add(r["at"])
        uniq.append(r)
    return uniq


def text(q: str = "", limit: int = 25) -> str:
    """照資料夾分組，路徑可以直接複製。"""
    got = rows(q)
    if not got:
        return (f"最近的檔案裡沒有符合「{q}」的。" if q else "最近沒有經手的檔案。") + "（只記得最近 7 天傳到畫面上的，和你上傳到伺服器的）"
    groups: dict[str, list[dict]] = {}
    for r in got[:limit]:
        d, _, n = r["at"].rpartition("/")
        if d.startswith(COPY):  # 沒記到來源的（舊的）：每個檔案各一個資料夾，併在一起列
            d, n = COPY[:-1], r["at"][len(COPY):]
        groups.setdefault(d or r["at"], []).append({**r, "name": n})
    out = []
    for d, rs in groups.items():
        host, _, path = d.partition(":")
        out.append(f"{'這台電腦' if host == 'local' else host}  {path}/{'（這台留的副本，原本的位置沒記到）' if d == COPY[:-1] else ''}\n" + "\n".join(f"　{r['name']}（{time.strftime('%m/%d %H:%M', time.localtime(r['t']))}{'，' + r['by'] if r['by'] else ''}）" for r in rs))
    more = f"\n\n還有 {len(got) - limit} 個較舊的，用「/path 關鍵字」找。" if len(got) > limit else "" if q else "\n\n找特定的檔案：/path 關鍵字"
    return ("檔案位置" + (f"（{q}）" if q else "") + "\n" + "\n\n".join(out) + more)


def parse(s: str) -> str | None:
    import re

    m = re.match(r"[/／]paths?(?=\s|$)\s*(.*)", s.strip(), re.I | re.S)
    return m[1].strip() if m else None
