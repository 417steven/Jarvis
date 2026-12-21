"""Word／PowerPoint／Excel／文字檔 → 預覽框用的 HTML（只用標準函式庫）。

檔案是外部內容：每個字都跳脫，只輸出自己組的標籤；圖片只收點陣圖並內嵌。回應另外加 CSP sandbox，不能跑程式、不能連外。
"""
from __future__ import annotations

import base64
import html
import io
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from . import attachments

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
IMG = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "bmp": "image/bmp", "webp": "image/webp"}
MAX_IMG = 12 * 1024 * 1024  # 內嵌圖片總量
MAX_TEXT = 400_000
OFFICE = (".docx", ".docm", ".pptx", ".pptm", ".xlsx", ".xlsm")
TEXT = (".txt", ".md", ".csv", ".tsv", ".json", ".log", ".py", ".js", ".ts", ".c", ".cpp", ".h", ".java", ".sh", ".yaml", ".yml", ".toml", ".ini", ".tex", ".bib", ".srt", ".xml", ".sql", ".r", ".m")

CSS = """html{color-scheme:light}body{margin:0;padding:26px 30px;background:#fff;color:#1b1f24;font:15px/1.65 "Noto Sans TC","Microsoft JhengHei",system-ui,sans-serif;overflow-wrap:anywhere}
h1{font-size:1.65em}h2{font-size:1.35em}h3,h4,h5,h6{font-size:1.12em}h1,h2,h3,h4,h5,h6{line-height:1.35;margin:1em 0 .45em}p{margin:.45em 0;min-height:1em}
table{border-collapse:collapse;margin:.8em 0;max-width:100%}td{border:1px solid #c4ccd4;padding:4px 9px;vertical-align:top}td p{margin:0}
img{max-width:100%;height:auto}.li{margin:.2em 0}.scroll{overflow-x:auto}pre{white-space:pre-wrap;font:13px/1.55 ui-monospace,Consolas,monospace;margin:0}
.slide{border:1px solid #d5dbe1;border-radius:8px;padding:12px 18px;margin:0 0 14px}.slide b.n{color:#7b8794;font-size:12px}.note{color:#7b8794;font-size:13px}"""


def _page(body: str) -> str:
    return f'<!DOCTYPE html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>{body}</body></html>'


def _xml(z: zipfile.ZipFile, name: str, budget: list[int]) -> ET.Element:
    x = attachments._read_member(z, name, budget)
    if "<!DOCTYPE" in x or "<!ENTITY" in x:  # Office 檔不會有：擋掉實體展開炸彈
        raise ValueError("不正常的 XML")
    return ET.fromstring(x)


def _rels(z: zipfile.ZipFile, budget: list[int]) -> dict[str, str]:
    n = "word/_rels/document.xml.rels"
    if n not in z.namelist():
        return {}
    return {r.get("Id", ""): posixpath.normpath(posixpath.join("word", r.get("Target", "")))
            for r in _xml(z, n, budget) if r.get("TargetMode") != "External"}


def _on(pr: ET.Element | None, tag: str) -> bool:
    e = pr.find(W + tag) if pr is not None else None
    return e is not None and e.get(W + "val", "1") not in ("0", "false", "none")


class _Docx:
    def __init__(self, z: zipfile.ZipFile, budget: list[int]):
        self.z, self.budget, self.img, self.names = z, budget, 0, set(z.namelist())
        self.rels = _rels(z, budget)
        self.heads: dict[str, int] = {}
        if "word/styles.xml" in self.names:  # 中文版 Word 的標題樣式 id 是「1」「a3」這種，要看名稱
            for s in _xml(z, "word/styles.xml", budget).iter(W + "style"):
                nm = s.find(W + "name")
                v = (nm.get(W + "val", "") if nm is not None else "").lower()
                m = re.fullmatch(r"heading (\d)", v)
                if m or v == "title":
                    self.heads[s.get(W + "styleId", "")] = min(6, int(m.group(1))) if m else 1

    def image(self, rid: str) -> str:
        name = self.rels.get(rid or "", "")
        mime = IMG.get(name.rsplit(".", 1)[-1].lower())
        if name not in self.names or not mime:
            return ""
        size = self.z.getinfo(name).file_size
        if self.img + size > MAX_IMG:
            return '<span class="note">〔圖片太大，請下載原檔看〕</span>'
        self.img += size
        return f'<img alt="" src="data:{mime};base64,{base64.b64encode(self.z.read(name)).decode()}">'

    def run(self, r: ET.Element) -> str:
        out = []
        for c in r:
            if c.tag == W + "t":
                out.append(html.escape(c.text or ""))
            elif c.tag == W + "tab":
                out.append("&emsp;")
            elif c.tag in (W + "br", W + "cr"):
                out.append("<br>")
            elif c.tag in (W + "drawing", W + "pict"):
                out += [self.image(b.get(R + "embed", "")) for b in c.iter(A + "blip")]
            elif c.tag.endswith("}AlternateContent"):  # 只取第一種寫法，免得同一張圖出現兩次
                blips = {b.get(R + "embed", "") for b in c.iter(A + "blip")}
                out += [self.image(b) for b in sorted(blips)]
        s, pr = "".join(out), r.find(W + "rPr")
        for tag, h in (("b", "b"), ("i", "i"), ("u", "u"), ("strike", "s")):
            if s and _on(pr, tag):
                s = f"<{h}>{s}</{h}>"
        va = pr.find(W + "vertAlign") if pr is not None else None
        if s and va is not None and va.get(W + "val") in ("superscript", "subscript"):
            h = "sup" if va.get(W + "val") == "superscript" else "sub"
            s = f"<{h}>{s}</{h}>"
        return s

    def inline(self, e: ET.Element) -> str:
        out = []
        for c in e:
            if c.tag == W + "r":
                out.append(self.run(c))
            elif c.tag.endswith("}oMath") or c.tag.endswith("}oMathPara"):
                out.append("<i>" + html.escape("".join(t.text or "" for t in c.iter() if t.tag.endswith("}t"))) + "</i>")
            elif c.tag not in (W + "pPr", W + "del", W + "moveFrom"):  # 連結、追蹤修訂的新增、內容控制項：往裡面看；刪掉的字不顯示
                out.append(self.inline(c))
        return "".join(out)

    def para(self, p: ET.Element) -> str:
        pr, body = p.find(W + "pPr"), self.inline(p)
        style = pr.find(W + "pStyle") if pr is not None else None
        lv = self.heads.get(style.get(W + "val", "")) if style is not None else None
        if lv:
            return f"<h{lv}>{body}</h{lv}>" if body else ""
        num = pr.find(W + "numPr") if pr is not None else None
        if num is not None and body:
            il = num.find(W + "ilvl")
            deep = min(8, int(il.get(W + "val", "0") or 0)) if il is not None else 0
            return f'<div class="li" style="margin-left:{1.2 + deep * 1.4:.1f}em">• {body}</div>'
        jc = pr.find(W + "jc") if pr is not None else None
        al = {"center": "center", "right": "right", "end": "right"}.get(jc.get(W + "val", "")) if jc is not None else None
        return f'<p style="text-align:{al}">{body}</p>' if al else f"<p>{body}</p>"

    def table(self, t: ET.Element) -> str:
        rows = []
        for tr in t.iter(W + "tr") if t.find(W + "tr") is None else t.findall(W + "tr"):
            cells = []
            for tc in tr.findall(W + "tc"):
                span = tc.find(f"{W}tcPr/{W}gridSpan")
                n = span.get(W + "val", "1") if span is not None else "1"
                cells.append(f"<td{f' colspan={int(n)}' if n.isdigit() and 1 < int(n) < 100 else ''}>{self.blocks(tc)}</td>")
            rows.append("<tr>" + "".join(cells) + "</tr>")
        return '<div class="scroll"><table>' + "".join(rows) + "</table></div>"

    def blocks(self, e: ET.Element) -> str:
        out = []
        for c in e:
            if c.tag == W + "p":
                out.append(self.para(c))
            elif c.tag == W + "tbl":
                out.append(self.table(c))
            elif c.tag in (W + "sdt", W + "sdtContent", W + "ins"):
                out.append(self.blocks(c))
        return "".join(out)


def _sections(text: str) -> list[tuple[str, str]]:
    """attachments 抽出來的「--- 標題 ---\\n內容」切成一段一段。"""
    parts = re.split(r"^--- (.*) ---$", text, flags=re.M)
    return list(zip(parts[1::2], (p.strip("\n") for p in parts[2::2])))


def _rows(lines: list[str], sep: str = "\t") -> str:
    return '<div class="scroll"><table>' + "".join(
        "<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in ln.split(sep)) + "</tr>" for ln in lines[:2000]) + "</table></div>" + (
        '<p class="note">（只顯示前 2000 列，完整內容請下載）</p>' if len(lines) > 2000 else "")


def can(name: str) -> bool:
    return name.lower().endswith(OFFICE + TEXT)


def render(path: Path) -> str:
    """回傳整頁 HTML；讀不了就丟 ValueError（訊息可以直接給主人看）。"""
    low = path.name.lower()
    with path.open("rb") as fh:  # 很大的 log：只讀前面，切在換行才不會切壞中文字
        data = fh.read() if low.endswith(OFFICE) else fh.read(4 * MAX_TEXT + 1)
    if not low.endswith(OFFICE) and len(data) > 4 * MAX_TEXT:
        data = data[: data.rfind(b"\n") + 1] or data
    try:
        if not low.endswith(OFFICE):
            text = attachments._plain(attachments.Attachment(name=path.name, data=data))
            cut = '<p class="note">（檔案太長，只顯示前面，完整內容請下載）</p>' if len(text) > MAX_TEXT else ""
            text = text[:MAX_TEXT]
            return _page((_rows(text.splitlines(), "\t") if low.endswith(".tsv") else f"<pre>{html.escape(text)}</pre>") + cut)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            budget = [attachments.MAX_UNZIPPED]
            if low.endswith((".docx", ".docm")):
                body = _xml(z, "word/document.xml", budget).find(W + "body")
                return _page(_Docx(z, budget).blocks(body) or '<p class="note">（這份文件沒有文字）</p>')
            if low.endswith((".pptx", ".pptm")):
                return _page('<p class="note">只顯示文字，圖片和版面請下載原檔看。</p>' + "".join(
                    f'<div class="slide"><b class="n">{html.escape(t)}</b>' + "".join(f"<p>{html.escape(x)}</p>" for x in b.splitlines()) + "</div>"
                    for t, b in _sections(attachments._pptx(z, budget))))
            return _page("".join(f"<h3>{html.escape(t)}</h3>" + _rows(b.splitlines()) for t, b in _sections(attachments._xlsx(z, budget))))
    except attachments.AttachmentError as e:
        raise ValueError(str(e)) from None
    except Exception:  # noqa: BLE001  壞掉、加密或格式不對
        raise ValueError("這個檔案打不開（損壞、有密碼，或其實不是這種格式），請下載原檔看。") from None


def error_page(msg: str) -> str:
    return _page(f'<p class="note">{html.escape(msg)}</p>')
