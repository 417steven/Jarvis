"""Spotify：讓 JARVIS 幫主人放音樂。

- 介面（/ui）裡嵌了 Spotify Web Playback SDK，開著 JARVIS App 的那台裝置會變成一台叫「JARVIS」的播放裝置，
  音樂就從那台出來。介面會定時回報自己的 device_id，播放時優先用最近回報的那台。
- 沒有開著的 JARVIS 介面時，退而用主人其他開著的 Spotify 裝置（手機、電腦的 Spotify App）。
- 需要 Spotify Premium。Client ID／Secret 用 scripts/set_secret.sh 填，再跑一次 scripts/spotify_login.py 授權。
- refresh token 授權後 6 個月到期（Spotify 2026/07 起的規定），到期要重跑 spotify_login.py。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
from urllib.parse import urlencode

import httpx

from .config import settings

log = logging.getLogger(__name__)
AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
SCOPES = (
    "streaming user-read-email user-read-private user-read-playback-state user-modify-playback-state "
    "user-read-currently-playing playlist-read-private playlist-read-collaborative user-library-read"
)
TOKEN_FILE = settings.data_dir / "spotify_token.json"
UI_DEVICE_TTL = 150  # 介面每 60 秒回報一次；超過這麼久沒回報就當它關了
KINDS = ("track", "album", "artist", "playlist")

_lock = asyncio.Lock()
UI_DEV_FILE = settings.data_dir / "spotify_ui_devices.json"  # 存檔：JARVIS 重啟後不用等介面下一次回報


def _load_ui_devices() -> dict[str, dict]:
    try:
        d = json.loads(UI_DEV_FILE.read_text())
        return {k: v for k, v in d.items() if isinstance(v, dict) and "seen" in v}
    except (OSError, ValueError):
        return {}


def _save_ui_devices() -> None:
    try:
        UI_DEV_FILE.write_text(json.dumps(_ui_devices))
    except OSError:
        pass


_ui_devices: dict[str, dict] = _load_ui_devices()  # device_id -> {"seen", "label", "client", "ip", "os", "used"}
# 每台電腦的介面有一個固定的 client id（存在那台的瀏覽器裡）；主人可以幫它取名字（mypc、家裡的電腦…）
UI_NAME_FILE = settings.data_dir / "ui_clients.json"


def _load_names() -> dict[str, str]:
    try:
        d = json.loads(UI_NAME_FILE.read_text())
        return {str(k): str(v) for k, v in d.items()}
    except (OSError, ValueError):
        return {}


_ui_names: dict[str, str] = _load_names()  # client id -> 名字
_ui_status: dict[str, dict] = {}  # 介面回報的播放器狀態：label -> {"event", "detail", "t"}（診斷用）


class SpotifyError(RuntimeError):
    pass


def configured() -> bool:
    return bool(settings.spotify_client_id and settings.spotify_client_secret)


def authorized() -> bool:
    return configured() and TOKEN_FILE.exists()


# ---------------- 授權 ----------------


def authorize_url(state: str) -> str:
    return AUTH_URL + "?" + urlencode({
        "client_id": settings.spotify_client_id, "response_type": "code",
        "redirect_uri": settings.spotify_redirect_uri, "scope": SCOPES, "state": state,
    })


def _basic() -> dict:
    raw = f"{settings.spotify_client_id}:{settings.spotify_client_secret}".encode()
    return {"Authorization": "Basic " + base64.b64encode(raw).decode()}


def _load() -> dict:
    try:
        return json.loads(TOKEN_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _save(tok: dict) -> None:
    tmp = TOKEN_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(tok, f)
    os.replace(tmp, TOKEN_FILE)


def exchange_code_sync(code: str) -> None:
    """spotify_login.py 用：把授權碼換成 token 存起來。"""
    r = httpx.post(TOKEN_URL, headers=_basic(), timeout=20, data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": settings.spotify_redirect_uri})
    if r.status_code != 200:
        raise SpotifyError(f"換 token 失敗 {r.status_code}：{r.text[:300]}")
    j = r.json()
    now = time.time()
    _save({"access_token": j["access_token"], "expires_at": now + int(j.get("expires_in", 3600)),
           "refresh_token": j["refresh_token"], "authorized_at": now})


async def access_token() -> str:
    """有效的 access token（快到期就先換新）。介面的播放器也用這個。"""
    if not configured():
        raise SpotifyError("Spotify 還沒設定（缺 SPOTIFY_CLIENT_ID／SPOTIFY_CLIENT_SECRET）。")
    async with _lock:
        tok = _load()
        if not tok.get("refresh_token"):
            raise SpotifyError("Spotify 還沒授權，請主人在 server 上跑 python scripts/spotify_login.py。")
        if tok.get("access_token") and tok.get("expires_at", 0) - time.time() > 120:
            return tok["access_token"]
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(TOKEN_URL, headers=_basic(),
                             data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
        if r.status_code != 200:
            if "invalid_grant" in r.text:
                raise SpotifyError("Spotify 授權過期了（每 6 個月要重新授權一次），請主人重跑 python scripts/spotify_login.py。")
            raise SpotifyError(f"更新 Spotify token 失敗 {r.status_code}：{r.text[:200]}")
        j = r.json()
        tok["access_token"] = j["access_token"]
        tok["expires_at"] = time.time() + int(j.get("expires_in", 3600))
        if j.get("refresh_token"):
            tok["refresh_token"] = j["refresh_token"]
        _save(tok)
        return tok["access_token"]


# ---------------- 呼叫 API ----------------


async def _api(method: str, path: str, params: dict | None = None, body: dict | None = None) -> dict:
    token = await access_token()
    params = {k: v for k, v in (params or {}).items() if v is not None}
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.request(method, API + path, params=params, json=body,
                            headers={"Authorization": f"Bearer {token}"})
    if r.status_code in (200, 201, 202, 204):
        try:
            return r.json() if r.content else {}
        except ValueError:
            return {}
    try:
        err = r.json().get("error", {})
        msg, reason = err.get("message", r.text), err.get("reason", "")
    except Exception:  # noqa: BLE001
        msg, reason = r.text, ""
    if r.status_code == 404 and (reason == "NO_ACTIVE_DEVICE" or "device" in msg.lower()):
        raise SpotifyError("找不到可以播放的裝置：請主人開著 JARVIS 介面，或在任一台裝置打開 Spotify。")
    if r.status_code == 403 and "premium" in (msg + reason).lower():
        raise SpotifyError("Spotify 說這個帳號不是 Premium，不能控制播放。")
    if r.status_code == 429:
        raise SpotifyError("Spotify 暫時限制了呼叫次數，等一下再試。")
    raise SpotifyError(f"Spotify API 錯誤 {r.status_code}：{str(msg)[:200]}")


# ---------------- 裝置 ----------------


def note_ui_status(label: str, event: str, detail: str = "") -> None:
    """介面回報播放器發生什麼事（ready、initialization_error…）：記在 log，找不到播放器時拿來告訴主人原因。"""
    label, event, detail = label[:60] or "?", event[:40], detail[:200]
    prev = _ui_status.get(label)
    if not prev or prev["event"] != event or prev["detail"] != detail:
        log.info("Spotify 播放器（%s）：%s %s", label, event, detail)
    _ui_status[label] = {"event": event, "detail": detail, "t": time.time()}


def _ui_problem() -> str:
    """最近 10 分鐘內介面回報的播放器問題（給大腦轉告主人）。"""
    bad = [f"{lb}：{s['event']}{'（' + s['detail'] + '）' if s['detail'] else ''}"
           for lb, s in _ui_status.items() if s["event"] != "ready" and time.time() - s["t"] < 600]
    return "；".join(bad)


def _label(client: str, os_name: str, ip: str) -> str:
    """這台介面叫什麼：主人取的名字；還沒取就用「系統＋來源 IP」，至少分得出是不同台。"""
    if client and _ui_names.get(client):
        return _ui_names[client]
    return (os_name or "?") + (f"（未命名，{ip}）" if ip else "（未命名）")


def note_ui_device(device_id: str, label: str = "", client: str = "", ip: str = "", idle: float | None = None) -> None:
    """介面回報：這個瀏覽器／App 裡的播放器還活著。idle＝主人多久沒有碰這台的介面（秒）。"""
    prev = _ui_devices.get(device_id) or {}
    now = time.time()
    name = _label(client, label[:40], ip)
    if not prev:
        log.info("Spotify：JARVIS 介面的播放器連上了（%s）", name)
    used = prev.get("used", 0.0)
    if idle is not None:
        used = max(used, now - max(0.0, float(idle)))
    _ui_devices[device_id] = {"seen": now, "label": name, "client": client[:40], "ip": ip[:45], "os": label[:40], "used": used}
    for d in [k for k, v in _ui_devices.items() if now - v["seen"] > 3600]:
        _ui_devices.pop(d, None)
    _save_ui_devices()


def note_ui_used(client: str) -> None:
    """主人剛從這台的介面下指令（打字或語音）：之後放音樂優先在這台。"""
    if not client:
        return
    for v in _ui_devices.values():
        if v.get("client") == client:
            v["used"] = time.time()


def drop_ui_device(device_id: str) -> None:
    _ui_devices.pop(device_id, None)
    _save_ui_devices()


def _live() -> list[tuple[str, dict]]:
    return [(k, v) for k, v in _ui_devices.items() if time.time() - v["seen"] < UI_DEVICE_TTL]


def _ui_device() -> str | None:
    """主人最後用的那台介面（不是最後回報的那台：每台都每分鐘回報一次，那樣等於隨機挑）。"""
    live = _live()
    return max(live, key=lambda kv: (kv[1].get("used", 0.0), kv[1]["seen"]))[0] if live else None


def ui_name(client: str) -> str:
    return _ui_names.get(client, "")


def name_ui(name: str, which: str = "") -> dict:
    """幫一台介面取名字。which 空＝主人現在用的那台；也可以給目前的名稱（或其中一段）。"""
    name = " ".join(str(name or "").split())[:30]
    if not name:
        raise SpotifyError("名字是空的。")
    live = _live()
    if which:
        want = which.strip().lower()
        hit = [(k, v) for k, v in live if want in v.get("label", "").lower() or want == v.get("ip")]
        if len(hit) != 1:
            raise SpotifyError(f"找不到叫「{which}」的介面，或對到不只一台。開著的有：" + "、".join(v["label"] for _, v in live))
        dev, info = hit[0]
    else:
        dev = _ui_device()
        if not dev:
            raise SpotifyError("目前沒有開著的 JARVIS 介面。")
        info = _ui_devices[dev]
    if not info.get("client"):
        raise SpotifyError("這台的介面還是舊版，請主人重新整理（或重開 App）後再取名字。")
    taken = [c for c, n in _ui_names.items() if n.lower() == name.lower() and c != info["client"]]
    for c in taken:  # 同一個名字只留給一台
        _ui_names.pop(c, None)
    old = info.get("label", "")
    _ui_names[info["client"]] = name
    try:
        UI_NAME_FILE.write_text(json.dumps(_ui_names, ensure_ascii=False))
    except OSError:
        pass
    for v in _ui_devices.values():
        if v.get("client"):
            v["label"] = _label(v["client"], v.get("os", ""), v.get("ip", ""))
    _save_ui_devices()
    return {"named": name, "was": old, "note": "Spotify 裝置清單上的名稱要等那台的介面重新整理後才會跟著改。"}


def ui_list() -> list[dict]:
    now, cur = time.time(), _ui_device()
    return [{"name": v["label"], "named": bool(v.get("client") and _ui_names.get(v["client"])), "current": k == cur,
             "last_used_s_ago": int(now - v["used"]) if v.get("used") else None} for k, v in _live()]


async def devices() -> list[dict]:
    res = await _api("GET", "/me/player/devices")
    cur = _ui_device()
    out = []
    for d in res.get("devices", []):
        if not d.get("id") or d.get("is_restricted"):
            continue
        ui = _ui_devices.get(d["id"])
        row = {"id": d.get("id"), "name": d.get("name"), "type": d.get("type"), "active": d.get("is_active"),
               "volume": d.get("volume_percent"), "jarvis_ui": bool(ui)}
        if ui:  # JARVIS 介面裡的播放器：是哪一台電腦、是不是主人現在用的那台
            row["ui_name"] = ui.get("label", "")
            row["owner_is_here"] = d["id"] == cur
        out.append(row)
    return out


async def _target(device: str | None = None) -> str | None:
    """要在哪台播：指定名稱 > 開著的 JARVIS 介面 > 目前正在播的裝置。
    都沒有就不自己挑（以前會挑到電視）：丟錯誤，列出可用的裝置讓大腦問主人。"""
    if device:
        want = device.strip().lower()
        ds = await devices()
        byname = [d for d in ds if want in (d.get("ui_name") or "").lower()]  # 介面的名字（mypc、家裡的電腦…）
        if len(byname) == 1:
            return byname[0]["id"]
        for d in ds:
            if want in (d["name"] or "").lower() or want == (d["type"] or "").lower():
                return d["id"]
        raise SpotifyError(f"找不到叫「{device}」的 Spotify 裝置。")
    ui = _ui_device()
    if ui:
        return ui
    ds = await devices()
    for d in ds:
        if d["active"]:
            return d["id"]
    why = _ui_problem()
    msg = "JARVIS 介面裡的播放器沒有連上" + (f"（介面回報：{why}）" if why else "（介面沒開、還沒重新整理，或這台裝置的瀏覽器不支援）") + "，所以沒辦法在主人這台裝置播。"
    if ds:
        names = "、".join(f"{d['name']}（{d['type']}）" for d in ds)
        msg += f"其他可以播的 Spotify 裝置：{names}。不要自己挑：問主人要不要改在其中一台播（再用 device 參數指定），或請主人重新整理 JARVIS 介面後再試。"
    else:
        msg += "目前也沒有其他開著的 Spotify 裝置。請主人重新整理 JARVIS 介面，或在這台裝置打開 Spotify。"
    raise SpotifyError(msg)


# ---------------- 搜尋／播放 ----------------


def _brief(it: dict) -> dict:
    out = {"type": it.get("type"), "name": it.get("name"), "uri": it.get("uri")}
    if it.get("artists"):
        out["artists"] = ", ".join(a.get("name", "") for a in it["artists"])
    if it.get("album") and it["album"].get("name"):
        out["album"] = it["album"]["name"]
    if it.get("owner"):
        out["owner"] = it["owner"].get("display_name")
    return out


async def search(query: str, kind: str = "track", limit: int = 5) -> list[dict]:
    kind = kind if kind in KINDS else "track"
    res = await _api("GET", "/search", {"q": query, "type": kind, "limit": max(1, min(int(limit), 10))})
    items = (res.get(kind + "s") or {}).get("items") or []
    return [_brief(i) | ({"_album_uri": i["album"]["uri"]} if kind == "track" and i.get("album", {}).get("uri") else {})
            for i in items if i]


async def liked(limit: int = 40) -> list[str]:
    """主人按過喜歡的歌（新的在前），推薦歌曲時看口味用。"""
    r = await _api("GET", "/me/tracks", {"limit": max(1, min(50, limit))})
    return [f"{t['name']} — {', '.join(a['name'] for a in t.get('artists') or [])}" for t in (i.get("track") for i in r.get("items") or []) if t]


async def my_playlists() -> list[dict]:
    res = await _api("GET", "/me/playlists", {"limit": 50})
    return [{"name": p.get("name"), "uri": p.get("uri")} for p in res.get("items", []) if p]


async def _find_my_playlist(name: str) -> dict | None:
    want = name.strip().lower()
    pls = await my_playlists()
    for p in pls:
        if (p["name"] or "").lower() == want:
            return p
    for p in pls:
        if want in (p["name"] or "").lower():
            return p
    return None


async def _radio(first: dict) -> list[str]:
    """單首歌：接著排同歌手的其他歌（隨機），播完不會停。Spotify 已停用推薦 API，所以用搜尋湊。"""
    import random
    uris = [first["uri"]]
    artist = (first.get("artists") or "").split(",")[0].strip()
    if artist:
        async def page(off: int) -> list[str]:
            try:
                res = await _api("GET", "/search", {"q": f'artist:"{artist}"', "type": "track", "limit": 10, "offset": off})
            except SpotifyError:
                return []
            return [i["uri"] for i in (res.get("tracks") or {}).get("items") or [] if i and i.get("uri")]
        more = [u for lst in await asyncio.gather(*(page(o) for o in range(0, 30, 5))) for u in lst]  # 一頁只回約 5 首
        random.shuffle(more)
        uris += [u for u in dict.fromkeys(more) if u != first["uri"]]
    return uris[:30]


async def play(query: str | None = None, kind: str = "track", uri: str | None = None,
               device: str | None = None, shuffle: bool | None = None) -> dict:
    """放音樂。query＋kind 用搜尋的；kind=my_playlist 找主人自己的歌單；uri 直接指定；都沒給就繼續播。"""
    dev = await _target(device)
    if not dev:
        raise SpotifyError("找不到可以播放的裝置：請主人開著 JARVIS 介面，或在任一台裝置打開 Spotify。")
    picked: dict | None = None
    body: dict | None = None
    if uri:
        picked = {"uri": uri}
        if ":track:" in uri:
            try:
                picked = _brief(await _api("GET", f"/tracks/{uri.rsplit(':', 1)[-1]}"))
            except SpotifyError:
                pass
            body = {"uris": await _radio(picked)}
        else:
            body = {"uris": [uri]} if ":episode:" in uri else {"context_uri": uri}
    elif query:
        if kind == "my_playlist":
            picked = await _find_my_playlist(query)
            if not picked:
                raise SpotifyError(f"主人的歌單裡沒有叫「{query}」的。")
            body = {"context_uri": picked["uri"]}
        else:
            found = await search(query, kind, 1)
            if not found:
                raise SpotifyError(f"Spotify 上找不到「{query}」。")
            picked = found[0]
            picked.pop("_album_uri", None)
            if kind == "track":  # 這首播完接同歌手的其他歌（以前接同專輯，單曲專輯只有一首就停了）
                body = {"uris": await _radio(picked)}
            else:
                body = {"context_uri": picked["uri"]}
    if shuffle is not None:
        try:
            await _api("PUT", "/me/player/shuffle", {"state": "true" if shuffle else "false", "device_id": dev})
        except SpotifyError:
            pass  # 裝置還沒啟用時設不了，不影響播放
    await _api("PUT", "/me/player/play", {"device_id": dev}, body)
    res = {"playing": picked or "繼續播放", "device": await _device_name(dev)}
    if dev not in _ui_devices and not device:
        why = _ui_problem()
        res["note"] = ("不是在 JARVIS 介面播，而是接續在目前正在播的裝置上播。JARVIS 介面的播放器沒有連上"
                       + (f"（{why}）" if why else "") + "；主人想在自己這台播的話，請他重新整理 JARVIS 介面。")
    return res


async def _device_name(dev: str) -> str:
    if dev in _ui_devices:
        return "JARVIS 介面" + (f"（{_ui_devices[dev]['label']}）" if _ui_devices[dev].get("label") else "")
    try:
        return next((d["name"] for d in await devices() if d["id"] == dev), dev)
    except SpotifyError:
        return dev


async def control(action: str, value: int | None = None) -> str:
    if action == "pause":
        await _api("PUT", "/me/player/pause")
        return "已暫停"
    if action == "resume":
        await play()
        return "繼續播放"
    if action == "next":
        await _api("POST", "/me/player/next")
        return "下一首"
    if action == "previous":
        await _api("POST", "/me/player/previous")
        return "上一首"
    if action == "seek":
        await _api("PUT", "/me/player/seek", {"position_ms": max(0, int(value or 0))})
        return "已跳轉"
    if action == "volume":
        if value is None:
            raise SpotifyError("音量要給 0～100 的數字。")
        v = max(0, min(100, int(value)))
        await _api("PUT", "/me/player/volume", {"volume_percent": v})
        return f"音量 {v}"
    if action in ("repeat_one", "repeat_all", "repeat_off"):
        state = {"repeat_one": "track", "repeat_all": "context", "repeat_off": "off"}[action]
        await _api("PUT", "/me/player/repeat", {"state": state})
        return {"track": "單曲循環：開", "context": "整張／整個歌單循環：開", "off": "循環：關"}[state]
    if action in ("shuffle_on", "shuffle_off"):
        await _api("PUT", "/me/player/shuffle", {"state": "true" if action == "shuffle_on" else "false"})
        return "隨機播放：開" if action == "shuffle_on" else "隨機播放：關"
    raise SpotifyError(f"不認得的動作：{action}")


async def now_playing() -> dict:
    res = await _api("GET", "/me/player")
    if not res or not res.get("item"):
        return {"playing": False}
    it = res["item"]
    dev = res.get("device") or {}
    imgs = (it.get("album") or {}).get("images") or it.get("images") or []
    return {"playing": bool(res.get("is_playing")), **_brief(it), "image": imgs[0]["url"] if imgs else "",
            "device": (f"JARVIS 介面（{_ui_devices[dev['id']].get('label', '')}）" if dev.get("id") in _ui_devices else dev.get("name")),
            "volume": dev.get("volume_percent"), "repeat": res.get("repeat_state") or "off", "shuffle": bool(res.get("shuffle_state")),
            "progress_s": int((res.get("progress_ms") or 0) / 1000), "length_s": int((it.get("duration_ms") or 0) / 1000)}
