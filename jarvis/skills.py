"""Skills 層：JARVIS 把做成功的多步驟任務寫成精簡的 skill 檔，之後遇到類似任務先照著做。

- 一個 skill 一個檔：data/skills/<名稱>.md。上一版和刪掉的留在 data/skills/.old/，可還原。
- 省 token：用關鍵字比對主人這句話。對得準才帶步驟；只沾到邊就只給名稱和說明；同一段對話同一版只帶一次。
- 主人打「/指令 內容」（標頭的「指令：」，或 skill 名稱）＝手動啟用，不看關鍵字。見 slash()。
- 標頭有「套用：每次」的不看關鍵字：步驟放進系統提示，說明當成每句話最後的提醒（例：「簡短說話」）。
- 安全：只有主人發起的回合能改；含密碼、金鑰、個資不收；這回合讀過外部內容的，要主人按同意才存。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from pathlib import Path

from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)

DIR: Path = settings.data_dir / "skills"
MAX_STEPS = 800    # 帶入時一定是完整的，所以存檔就要精簡
REHEAR = "聽錯重猜"  # 語音辨識沒把握時自動帶的 skill
_SAFE = re.compile(r"[^\w\u3400-\u9fff-]+")
_CJK = re.compile(r"[\u3400-\u9fff]")
# 幾乎每句話都會出現的字：當關鍵字只會亂觸發
GENERIC = set("時間 今天 明天 昨天 現在 什麼 幫我 主人 老闆 問題 東西 可以 需要 查詢 搜尋 處理 設定 打開 檔案 工作 任務 事情 "
              "the and for you help please find check open time today tomorrow search file work task jarvis sir".split())
SECRET = [(re.compile(p, re.I), what) for p, what in (
    (r"[\w.+-]+@[\w-]+\.[\w.-]+", "email"),
    (r"(?<!\d)(?:\+?886[-\s]?|0)9\d{2}[-\s]?\d{3}[-\s]?\d{3}(?!\d)|(?<!\d)\(?0[2-8]\)?[-\s]\d{3,4}[-\s]?\d{4}(?!\d)", "電話"),
    (r"(?<![a-z0-9])[a-z][12]\d{8}(?!\d)", "身分證字號"),
    (r"(?<!\d)(?:\d{4}[-\s]?){3}\d{4}(?!\d)", "卡號"),
    (r"\b(?:sk-|AIza|tvly-|gh[pousr]_|github_pat_|xox[a-z]-|AKIA|ya29\.)[\w-]{8,}", "金鑰"),
    (r"(?:密碼|password|passwd|token|secret|api[_ -]?key)\s*(?:是|[:：=])\s*\S{4,}", "密碼或金鑰"),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY", "金鑰"),
    (r"\b(?-i:(?=[\w-]*[a-z])(?=[\w-]*[A-Z])(?=[\w-]*\d)[A-Za-z0-9_-]{32,})\b", "像金鑰的長字串"),
)]

# ---------- 這一回合的狀態（大腦一次只跑一個回合）----------
_turn = {"owner": False, "external": False, "read": False, "voice": False, "used": []}  # used：這回合用到的 skill（時間分佈那一框要顯示）
_bg: set[asyncio.Task] = set()


def begin_turn(role: str, external: bool = False, read: bool = False) -> None:
    """read：這一輪一開始就帶著外面的內容（主人附的檔案）。跟 external 不一樣的地方：session 的回報摘要幾乎每一輪都有，
    算 external、不算 read；read 是給「同一類不用再問」用的（approvals._trusted_turn）。"""
    _turn.update(owner=role in ("user", "voice"), external=external, read=read, voice=role == "voice", used=[])


def turn_used() -> list[str]:
    """這回合用到的 skill：每次都套用的，加上這句話對到的、手動叫的、中途讀的。"""
    return list(dict.fromkeys([s["name"] for s in all_skills() if s["always"]] + _turn["used"]))


def note_external() -> None:
    """這回合讀了外人寫的內容（網頁、信件、程式輸出…）。"""
    _turn["external"] = True
    _turn["read"] = True


# ---------- 檔案 ----------
MODES = {"always": "每次", "auto": "", "manual": "手動"}  # 每句話都套用／說到關鍵字才用／只有主人打指令才用（標頭的「套用：」）
MODE_NAME = {"always": "每句話都套用", "auto": "說到相關的才用", "manual": "只有打指令才用"}


def _slug(name: str) -> str:
    s = _SAFE.sub("-", str(name).strip()).strip("-")[:40]
    if not s:
        raise ValueError("skill 名稱不能是空的")
    return s


def _one_line(v, limit: int) -> str:
    return " ".join(str(v or "").split())[:limit]


def _parse(p: Path) -> dict:
    text = p.read_text(encoding="utf-8")
    head, _, body = text.partition("\n---\n")
    desc = re.search(r"^說明：(.*)$", head, re.M)
    kw = re.search(r"^關鍵字：(.*)$", head, re.M)
    cmd = re.search(r"^指令：/?([\w-]+)\s*$", head, re.M)
    use = re.search(r"^套用：(\S+)", head, re.M)
    mode = next((k for k, v in MODES.items() if v and use and use.group(1) == v), "auto")
    return {"name": p.stem, "description": desc.group(1).strip() if desc else "",
            "keywords": [k.strip() for k in re.split(r"[,，、]", kw.group(1)) if k.strip()] if kw else [],
            "cmd": cmd.group(1).lower() if cmd else "",
            "always": mode == "always", "mode": mode,
            "steps": body.strip(), "ver": hashlib.sha1(text.encode()).hexdigest()[:8]}


def all_skills() -> list[dict]:
    out = []
    for p in sorted(DIR.glob("*.md")) if DIR.exists() else []:
        try:
            out.append(_parse(p))
        except (OSError, UnicodeDecodeError):
            continue
    return out


def always_rules() -> str:
    """每次都套用的 skill 全文：接在系統提示後面。"""
    return "".join(f"\n\n每次回覆都要照做的 skill「{s['name']}」（跟前面的規則衝突時以這裡為準）：\n{s['steps']}" for s in all_skills() if s["always"])


def always_note() -> str:
    """接在主人每句話最後的一行提醒：寫在前面的規則，資料一多就容易忘。"""
    return "".join(f"\n\n（提醒，skill「{s['name']}」：{s['description']}）" for s in all_skills() if s["always"])


def _old(slug: str) -> Path:
    return DIR / ".old" / f"{slug}.md"


def _stats() -> dict:
    return read_json(DIR / ".stats.json", {}) or {}


def _used(name: str) -> None:
    _turn["used"].append(name)
    d = _stats()
    e = d.setdefault(name, {"n": 0})
    e.update(n=e.get("n", 0) + 1, last=time.strftime("%Y-%m-%d"))
    write_json(DIR / ".stats.json", d)


def listing() -> list[dict]:
    st = _stats()
    return [{"name": s["name"], "cmd": "/" + (s["cmd"] or s["name"]), "description": s["description"], "used": st.get(s["name"], {}).get("n", 0),
             "last": st.get(s["name"], {}).get("last", "沒用過"), "mode": s["mode"]} for s in all_skills()]


def prepare(name: str, description: str, keywords, steps: str, force: bool = False) -> dict:
    """檢查並整理成可以寫入的樣子；有問題丟 ValueError。"""
    slug, desc, steps = _slug(name), _one_line(description, 120), str(steps or "").strip()
    if isinstance(keywords, str):
        keywords = re.split(r"[,，、]", keywords)
    kws = list(dict.fromkeys(re.sub(r"[,，、]", " ", _one_line(k, 30)).strip() for k in keywords or []))
    kws = [k for k in kws if len(k) >= 2 and k.lower() not in GENERIC][:20]
    if len(kws) < 2:
        raise ValueError("至少要兩個夠具體的關鍵字（「時間」「查詢」這種到處都有的字不算；把同義詞也寫進去）")
    if not steps:
        raise ValueError("沒有步驟")
    if len(steps) > MAX_STEPS:
        raise ValueError(f"步驟太長（{len(steps)} 字，上限 {MAX_STEPS}）：只留關鍵步驟和踩過的坑")
    for rx, what in SECRET:
        if rx.search("\n".join([slug, desc, *kws, steps])):
            raise ValueError(f"內容裡有{what}，不能存進 skill：改成通用寫法（例如「主人的信箱」）")
    exists = (DIR / f"{slug}.md").exists()
    if not exists:
        have = all_skills()
        mine = {k.lower() for k in kws}
        like = [s["name"] for s in have if len(mine & {k.lower() for k in s["keywords"]}) >= 2]
        if like and not force:
            raise ValueError(f"跟既有的「{'、'.join(like[:3])}」很像：先 skill_read 看內容，能合併就用同名更新；確定不同才 force=true")
    return {"name": slug, "description": desc, "keywords": kws, "steps": steps, "exists": exists}


def _changed() -> None:
    """skill 有變：同步給各台 session（skillsync 會自己判斷要不要送）。"""
    try:
        from . import skillsync
        skillsync.kick()
    except Exception:  # noqa: BLE001
        pass


def write(s: dict) -> dict:
    DIR.mkdir(parents=True, exist_ok=True)
    p, old = DIR / f"{s['name']}.md", _old(s["name"])
    existed = p.exists()
    was = _parse(p) if existed else {}
    mode, cmd = MODES[was.get("mode") or "auto"], was.get("cmd")  # 更新時保留原本的設定
    if existed:
        old.parent.mkdir(exist_ok=True)
        old.write_bytes(p.read_bytes())
    tmp = p.with_suffix(".tmp")
    tmp.write_text(f"# {s['name']}\n說明：{s['description']}\n關鍵字：{'、'.join(s['keywords'])}\n"
                   + (f"指令：{cmd}\n" if cmd else "") + (f"套用：{mode}\n" if mode else "") +
                   f"更新：{time.strftime('%Y-%m-%d')}\n---\n{s['steps']}\n", encoding="utf-8")
    tmp.replace(p)
    _changed()
    return {"name": s["name"], "status": "updated" if existed else "created"}


def set_mode(name: str, mode: str) -> dict:
    """改這個 skill 什麼時候啟用。只動標頭那一行。"""
    if mode not in MODES:
        raise ValueError("只能設成 " + "、".join(MODES))
    p = DIR / f"{_slug(name)}.md"
    if not p.exists():
        raise ValueError(f"沒有叫「{name}」的 skill")
    head, sep, body = p.read_text(encoding="utf-8").partition("\n---\n")
    lines = [x for x in head.split("\n") if not x.startswith("套用：")]
    if MODES[mode]:
        lines.insert(next((i for i, x in enumerate(lines) if x.startswith("更新：")), len(lines)), "套用：" + MODES[mode])
    tmp = p.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + sep + body, encoding="utf-8")
    tmp.replace(p)
    _changed()
    return {"name": p.stem, "mode": mode, "meaning": MODE_NAME[mode]}


def panel() -> dict:
    """SKILLS 面板：每個 skill 做什麼、怎麼叫、什麼時候啟用。cost：設成每次套用時，每句話多帶的字數（步驟＋提醒）。"""
    st = _stats()
    return {"items": [{"name": s["name"], "cmd": "/" + (s["cmd"] or s["name"]), "description": s["description"], "mode": s["mode"], "steps": s["steps"],
                       "keywords": [k.rstrip("!！") for k in s["keywords"]], "used": st.get(s["name"], {}).get("n", 0), "last": st.get(s["name"], {}).get("last", ""),
                       "cost": len(s["steps"]) + len(s["description"])} for s in all_skills()]}


def read(name: str) -> dict:
    p = DIR / f"{_slug(name)}.md"
    if not p.exists():
        raise ValueError(f"沒有叫「{name}」的 skill")
    _used(p.stem)
    return {k: v for k, v in _parse(p).items() if k != "ver"}


def delete(name: str) -> dict:
    """移到 .old（可還原）。"""
    p = DIR / f"{_slug(name)}.md"
    if not p.exists():
        raise ValueError(f"沒有叫「{name}」的 skill")
    _old(p.stem).parent.mkdir(exist_ok=True)
    p.replace(_old(p.stem))
    _changed()
    return {"name": p.stem, "status": "deleted"}


def restore(name: str) -> dict:
    """跟上一版對調（再還原一次就換回來）；刪掉的救回來。"""
    p = DIR / f"{_slug(name)}.md"
    old = _old(p.stem)
    if not old.exists():
        raise ValueError(f"「{name}」沒有上一版")
    prev, cur = old.read_bytes(), p.read_bytes() if p.exists() else None
    p.write_bytes(prev)
    if cur is None:
        old.unlink()
    else:
        old.write_bytes(cur)
    _changed()
    return {"name": p.stem, "status": "restored"}


# ---------- 給工具用：檢查權限、通知主人 ----------
def _tell(text: str) -> None:
    from .events import bus

    bus.publish("notice", text=text)


def _owner_only() -> None:
    if not _turn["owner"]:
        raise ValueError("只有主人發起的對話才能改 skill")


def change(name: str, action: str) -> dict:
    _owner_only()
    res = {"delete": delete, "restore": restore}[action](name)
    _tell(f"📘 skill「{res['name']}」{'刪掉了（可還原）' if action == 'delete' else '還原成上一版'}")
    return res


def save(name: str, description: str, keywords, steps: str, force: bool = False) -> dict:
    _owner_only()
    s = prepare(name, description, keywords, steps, force)
    verb = "更新" if s["exists"] else "新增"
    if not _turn["external"]:
        res = write(s)
        _tell(f"📘 {verb} skill「{s['name']}」：{s['description']}")
        return res

    async def ask() -> None:  # 背景問，不擋住這回合的回答
        from .approvals import broker
        from .speech import speech_lang

        spoken = "Shall I save what I learned as a skill, sir?" if speech_lang() == "en" else f"要把「{s['name']}」的做法存成 skill 嗎？"
        ok = await broker.confirm(f"📘 {verb} skill「{s['name']}」？（這次讀過外部內容，請看一下步驟有沒有怪東西）\n"
                                  f"{s['description']}\n關鍵字：{'、'.join(s['keywords'])}\n\n{s['steps']}", spoken=spoken)
        if ok:
            write(s)
            _tell(f"📘 {verb} skill「{s['name']}」")

    def done(t: asyncio.Task) -> None:
        _bg.discard(t)
        if not t.cancelled() and t.exception():
            log.error("skill 儲存失敗", exc_info=t.exception())

    t = asyncio.get_running_loop().create_task(ask())
    _bg.add(t)
    t.add_done_callback(done)
    return {"name": s["name"], "status": "已跳卡片請主人確認，同意才會存。不用等，直接回答主人"}


# ---------- 比對 ----------
def _has(word: str, text: str) -> bool:
    w = word.lower()
    if _CJK.search(w):
        return w in text
    return re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", text) is not None  # 英文要整個字相符


def match(text: str) -> list[tuple[bool, dict]]:
    """回傳 [(對得準嗎, skill)]，最像的在前。對得準＝對到兩個不同的關鍵字，或一個夠長的詞。"""
    t = text.lower()
    got = []
    for s in all_skills():
        if s["mode"] != "auto":  # 每次的本來就會帶，不要佔掉真正相關的那個；手動的等主人打指令
            continue
        words = {w.rstrip("!！").lower(): w[-1:] in "!！" for w in [*s["keywords"], s["name"]]}  # 字尾加 !：短詞單獨出現也算對得準
        hits = {w for w in words if _has(w, t)}
        hits = {h for h in hits if not any(h != o and h in o for o in hits)}  # 「音樂」「音樂會」只算一個
        if hits:
            strong = len(hits) >= 2 or any(words[h] or len(h) >= (4 if _CJK.search(h) else 7) for h in hits)
            got.append((strong, sum(map(len, hits)), s))
    got.sort(key=lambda x: (-x[0], -x[1]))
    return [(strong, s) for strong, _, s in got]


RESERVED = {"usage", "compact", "reset", "app", "memory", "cancel", "model", "snake", "skills", "start", "report", "path", "paths", "update", "windows", "window", "mcp",
            "settings", "connect", "3d", "particles", "neural", "mercury", "grid", "fullscreen", "glow", "labels", "center", "layout", "check", "reload"}  # 桌面版介面的指令


def slash(text: str) -> tuple[str, str]:
    """主人打「/指令 內容」手動啟用 skill：回傳 (skill 名稱, 後面的內容)；不是就回 ("", text)。
    指令、完整名稱、名稱的一部分（只對到一個時）都可以；中文名稱後面不空格也可以。"""
    t = (text or "").strip()
    m = re.match(r"[/／]([\w\u3400-\u9fff-]+)(?=[\s：:，,]|$)[\s：:，,]*", t)
    if not m or m.group(1).lower() in RESERVED:
        return "", text
    w, rest, have = m.group(1).lower(), t[m.end():].strip(), all_skills()
    for s in have:
        if w in (s["cmd"], s["name"].lower()):
            return s["name"], rest
    for s in sorted(have, key=lambda s: -len(s["name"])):
        if w.startswith(s["name"].lower()):
            return s["name"], (t[1 + len(s["name"]):]).strip()
    part = [s for s in have if (w in s["name"].lower() if _CJK.search(w) else len(w) >= 2 and s["cmd"].startswith(w))]
    return (part[0]["name"], rest) if len(part) == 1 else ("", text)


NO_TEXT = "（主人只打了 skill 的指令，沒有寫內容：直接照步驟開始；真的缺必要資訊才問一句。）"


def manual(name: str, seen: dict[str, str]) -> tuple[str, dict[str, str]]:
    """手動啟用：一定照這個 skill 做。同一段對話已經給過同一版步驟就不重帶。"""
    s = next((x for x in all_skills() if x["name"] == name), None)
    if not s:
        return "", dict(seen)
    _used(name)
    old = s["always"] or seen.get(name) == s["ver"]
    return (f"（主人手動啟用 skill「{name}」，這句話一定照它做" + ("，步驟前面給過了" if old else f"：{s['description']}\n{s['steps']}") + "）\n\n",
            {**seen, name: s["ver"]})


def menu() -> str:
    """/skills：每個 skill 的指令和會自動啟用的說法。"""
    out = []
    for s in all_skills():
        when = MODE_NAME[s["mode"]] if s["mode"] != "auto" else "說到「" + "」「".join(k.rstrip("!！") for k in s["keywords"][:4]) + "」等"
        out.append(f"/{s['cmd'] or s['name']}　{s['name']}\n　自動：{when}")
    return "📘 Skills（打「/指令 內容」手動啟用，中文名稱也可以）\n" + "\n".join(out)


def _force(hits: list, name: str) -> list:
    """指定的 skill 排到最前面（語音沒把握時帶「聽錯重猜」）。"""
    f = next((s for s in all_skills() if s["name"] == name and s["mode"] == "auto"), None) if name else None
    return [(True, f)] + [h for h in hits if h[1]["name"] != name] if f else hits


def hint(text: str, seen: dict[str, str], force: str = "") -> tuple[str, dict[str, str]]:
    """回傳 (要帶進 prompt 的提示, 這段對話已經帶過的 {skill: 版本})。seen：之前帶過的，同一版不重帶。"""
    seen = dict(seen)
    hits = match(text)
    f = _force(hits, force)
    if f and seen.get(f[0][1]["name"]) != f[0][1]["ver"]:  # 已經帶過就不要擠掉真正相關的那個
        hits = f
    if not hits:
        return "", seen
    strong, top = hits[0]
    out = ""
    if strong and seen.get(top["name"]) != top["ver"]:
        out = f"相關 skill「{top['name']}」：{top['description']}\n{top['steps']}"
        seen[top["name"]] = top["ver"]
    if strong:
        _used(top["name"])
    names = [s for _, s in hits[1 if strong else 0:][:2] if s["name"] not in seen]
    for s in names:
        seen[s["name"]] = "name"  # 只給過名稱；之後對得準還是會帶步驟
    if names:
        out += ("\n" if out else "") + "可能相關的 skill（用得上才 skill_read）：" + "；".join(f"{s['name']}（{s['description'][:40]}）" for s in names)
    return (f"（{out}）\n\n" if out else ""), seen


_rbk = {"name": "", "t": 0.0}


def rebekah_did(used: str, handoff: bool) -> None:
    """Rebekah 回答完：記住她正在用哪個 skill。轉給 Jarvis 的不算（由他那邊算）。"""
    if handoff:
        _rbk.update(name="", t=0.0)
        return
    if used:
        _used(used)
        _rbk["name"] = used
    if _rbk["name"] and (used or time.time() - _rbk["t"] < 600):
        _rbk["t"] = time.time()


def for_rebekah(text: str, force: str = "") -> tuple[str, str]:
    """給 Rebekah 的說明：全部 skill 的清單，加上這句話對到的那一個的步驟。回傳 (說明, 對到的 skill 名稱)。"""
    have = all_skills()
    if not have:
        return "", ""
    out = "你和 Jarvis 共用的 skill（做法說明，主人問有哪些時照這份回答）：\n" + "\n".join(f"- {s['name']}：{s['description']}" for s in have)
    hits = _force(match(text), force)
    if not hits or not hits[0][0]:
        last = next((s for s in have if s["name"] == _rbk["name"]), None) if time.time() - _rbk["t"] < 600 else None
        if last:  # 她每句話都是重新開始：10 分鐘內接著聊的，繼續帶同一個 skill
            out += f"\n\n你剛才正照著 skill「{last['name']}」跟主人說話。主人還在接著講就繼續照做；已經換成別的事就不用管它：\n{last['steps']}"
        return out, ""
    top = hits[0][1]
    return (out + f"\n\n主人這句話對到 skill「{top['name']}」，步驟：\n{top['steps']}\n"
            "只靠知識、上網搜尋、說話就能完成的：你自己照步驟做完。只要有一步要用到其他工具或實際動手：整件事轉給 Jarvis，不要只做一半，也不要叫主人自己去做。"), top["name"]
