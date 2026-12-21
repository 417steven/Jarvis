"""把主機上的檔案即時顯示在操作介面上（照片、影片直接看，其他檔案給檔名大小），可以下載到主人正在用的電腦。

- show(host, path)：用 files.fetch 從那台主機把檔案拿回來（local 直接讀），存到 data/shown/<id>/，
  然後在事件匯流排上發 file_show，介面跳出預覽框。
- 目標裝置：每個介面有自己的裝置代號（jarvis_dev cookie），主人一有操作就回報 /api/ui/active；
  檔案只在「最近在用的那台」跳出大框，其他台只出一個小提示。超過 TARGET_STALE 都沒人動，就每台都跳。
- 只保留最近 KEEP_DAYS 天、總量 KEEP_BYTES 以內的檔案，舊的自動刪掉。
"""
from __future__ import annotations

import json
import mimetypes
import re
import secrets
import shutil
import time
from pathlib import Path

from . import files as remote_files
from .config import settings
from .events import bus

SHOW_MAX = 200 * 1024 * 1024  # 一次最多 200 MB（影片）
KEEP_DAYS = 7
KEEP_BYTES = 2 * 1024 * 1024 * 1024
TARGET_STALE = 6 * 3600
ROOT = settings.data_dir / "shown"
_ID = re.compile(r"^[0-9a-f]{16}$")

_origin: dict[tuple[str, int], tuple[str, str]] = {}  # (檔名, 大小) → (主機, 完整路徑)：session 交來的檔案，送出前先記

_active: dict[str, float] = {}  # 裝置代號 -> 最後操作時間


def touch(dev: str) -> None:
    if dev:
        _active[dev] = time.time()


def target() -> str:
    if not _active:
        return ""
    dev, t = max(_active.items(), key=lambda kv: kv[1])
    return dev if time.time() - t < TARGET_STALE else ""


def _kind(name: str) -> tuple[str, str]:
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    low = name.lower()
    if low.endswith((".heic", ".heif", ".svg", ".svgz")):
        return "file", mime  # heic 多數瀏覽器顯示不了；svg 可以帶程式碼，當一般檔案
    if mime.startswith("image/"):
        return "image", mime
    if mime.startswith("video/") or low.endswith((".mkv", ".mov")):
        return "video", mime if mime.startswith("video/") else "video/mp4"
    if mime.startswith("audio/"):
        return "audio", mime
    if mime == "application/pdf":
        return "pdf", mime
    return "file", mime


def _safe_name(name: str) -> str:
    name = Path(str(name).replace("\\", "/")).name.strip() or "file"
    name = re.sub(r"[\x00-\x1f/]", "_", name)
    return name[:180]


def _cleanup() -> None:
    if not ROOT.exists():
        return
    items = []
    for d in ROOT.iterdir():
        meta = d / "meta.json"
        try:
            m = json.loads(meta.read_text())
        except Exception:  # noqa: BLE001
            shutil.rmtree(d, ignore_errors=True)
            continue
        items.append((m.get("t", 0), d, m.get("size", 0)))
    items.sort(reverse=True)
    total, cutoff = 0, time.time() - KEEP_DAYS * 86400
    for t, d, size in items:
        total += size
        if t < cutoff or total > KEEP_BYTES:
            shutil.rmtree(d, ignore_errors=True)


def came_from(host: str, path: str, got: list[tuple[str, bytes]]) -> None:
    """記下從哪裡拿來的，/path 才說得出位置。"""
    for n, d in got:
        _origin[(_safe_name(n), len(d))] = (host, path if path.replace("\\", "/").rsplit("/", 1)[-1] == n else path.rstrip("/\\") + "/" + n)
    while len(_origin) > 300:
        _origin.pop(next(iter(_origin)))


def origin(m: dict) -> str:
    """完整路徑：傳整個資料夾時，path 記的是資料夾。"""
    p = str(m.get("path") or "")
    return p if p.replace("\\", "/").rsplit("/", 1)[-1] == m["name"] else p.rstrip("/\\") + "/" + m["name"]


def _store(name: str, data: bytes, host: str, path: str, note: str) -> dict:
    fid = secrets.token_hex(8)
    d = ROOT / fid
    d.mkdir(parents=True, exist_ok=True)
    name = _safe_name(name)
    if not host:
        host, path = _origin.get((name, len(data)), ("", ""))
    (d / name).write_bytes(data)
    kind, mime = _kind(name)
    m = {"id": fid, "name": name, "size": len(data), "kind": kind, "mime": mime,
         "host": host, "path": path, "note": note[:300], "t": time.time()}
    (d / "meta.json").write_text(json.dumps(m, ensure_ascii=False))
    return m


def publish(items: list[dict]) -> None:
    if items:
        bus.publish("file_show", files=items, target=target())


async def show(host: str, path: str, note: str = "") -> list[dict]:
    """把 host:path（檔案，或資料夾第一層的檔案）拿回來並推到介面。回傳每個檔案的資訊。"""
    host, path = str(host or "local").strip(), str(path or "").strip()
    got: list[tuple[str, bytes]]
    p = Path(path).expanduser()
    if host == "local" and path.startswith(("/", "~/")) and p.is_file():
        if remote_files._SENSITIVE.search(path):
            raise remote_files.FileError(f"{path} 看起來是金鑰、密碼或設定檔，不能顯示")
        if p.stat().st_size > SHOW_MAX:
            raise remote_files.FileError(f"{path} 有 {p.stat().st_size / 1048576:.0f} MB，超過上限 {SHOW_MAX // 1048576} MB")
        got = [(p.name, p.read_bytes())]
    else:
        got = await remote_files.fetch(host, path, max_total=SHOW_MAX)
    items = [_store(n, d, host, path, note) for n, d in got]
    _cleanup()
    publish(items)
    return items


def push_bytes(files: list[tuple[str, bytes]], host: str, note: str = "") -> list[dict]:
    """已經拿回來的檔案（例如 session 回報附的檔）直接推到介面。"""
    items = [_store(n, d, host, "", note) for n, d in files if len(d) <= SHOW_MAX]
    _cleanup()
    publish(items)
    return items


def get(fid: str) -> tuple[dict, Path] | None:
    if not _ID.match(fid or ""):
        return None
    d = ROOT / fid
    try:
        m = json.loads((d / "meta.json").read_text())
    except Exception:  # noqa: BLE001
        return None
    f = d / m["name"]
    return (m, f) if f.is_file() else None


def recent(n: int = 60) -> list[dict]:
    if not ROOT.exists():
        return []
    out = []
    for d in ROOT.iterdir():
        try:
            out.append(json.loads((d / "meta.json").read_text()))
        except Exception:  # noqa: BLE001
            pass
    return sorted(out, key=lambda m: m.get("t", 0), reverse=True)[:n]
