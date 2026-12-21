"""從 SESSION_HOSTS 的主機把檔案搬回來（給寄信當附件用）。

- 只讀不寫：Linux 走 ssh + bash，Windows 走 ssh + PowerShell，內容用 base64 帶回來。
- 路徑是資料夾時，拿它底下第一層的檔案（不往下找）。
- 有大小、數量上限；看起來像金鑰、密碼、token 的路徑一律不搬。
"""
from __future__ import annotations

import base64
import re
from pathlib import Path

from . import sessions, win_host
from .config import settings

MAX_FILES = 15
MAX_TOTAL = 20 * 1024 * 1024  # 一封信的附件總量
_SENSITIVE = re.compile(
    r"(^|[\\/])\.(ssh|aws|gnupg|kube|docker|claude)([\\/]|$)|(^|[\\/])\.env(\.|$)|\.claude\.json|id_(rsa|ed25519|ecdsa)"
    # 敏感字要是獨立的一段（前後是路徑分隔、. _ - 或開頭結尾），才不會誤擋 tokensynth、tokenizer 這類名稱
    r"|(^|[\\/._-])(credentials?|secrets?|tokens?|passw(or)?ds?|passwd)([\\/._-]|$)|\.(pem|key|pfx|p12|kdbx)$",
    re.I,
)


class FileError(RuntimeError):
    pass


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


_SH = r"""
p=$(printf %s '{path}' | base64 -d)
case "$p" in "~/"*) p="$HOME/${{p#\~/}}";; esac
[ -e "$p" ] || {{ echo "##NOFILE"; exit 0; }}
if [ -d "$p" ]; then mapfile -d '' fs < <(find "$p" -maxdepth 1 -type f -print0 | sort -z); else fs=("$p"); fi
n=${{#fs[@]}}
[ "$n" -ge 1 ] || {{ echo "##EMPTY"; exit 0; }}
[ "$n" -le {maxn} ] || {{ echo "##MANY $n"; exit 0; }}
tot=0
for f in "${{fs[@]}}"; do s=$(stat -c %s -- "$f") || {{ echo "##NOREAD"; exit 0; }}; tot=$((tot+s)); done
[ "$tot" -le {maxb} ] || {{ echo "##BIG $tot"; exit 0; }}
for f in "${{fs[@]}}"; do
  echo "##FILE $(basename -- "$f" | tr -d '\n' | base64 -w0)"
  base64 -w0 -- "$f" || {{ echo; echo "##NOREAD"; exit 0; }}
  echo
done
echo "##END"
"""

_PS = r"""
$p = {path}
if (-not (Test-Path -LiteralPath $p)) {{ "##NOFILE"; exit }}
$it = Get-Item -LiteralPath $p -Force
$fs = if ($it.PSIsContainer) {{ @(Get-ChildItem -LiteralPath $p -File -Force | Sort-Object Name) }} else {{ @($it) }}
if ($fs.Count -lt 1) {{ "##EMPTY"; exit }}
if ($fs.Count -gt {maxn}) {{ "##MANY $($fs.Count)"; exit }}
$tot = ($fs | Measure-Object Length -Sum).Sum
if ($tot -gt {maxb}) {{ "##BIG $tot"; exit }}
foreach ($f in $fs) {{
  try {{
    # 檔案可能正開在 Word 裡：用共享讀取
    $s = [IO.File]::Open($f.FullName, 'Open', 'Read', 'ReadWrite')
    try {{ $ms = New-Object IO.MemoryStream; $s.CopyTo($ms); $b = $ms.ToArray() }} finally {{ $s.Close() }}
  }} catch {{ "##NOREAD"; exit }}
  "##FILE " + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($f.Name))
  [Convert]::ToBase64String($b)
}}
"##END"
"""


def _parse(out: str, host: str, path: str, max_total: int = MAX_TOTAL) -> list[tuple[str, bytes]]:
    files: list[tuple[str, bytes]] = []
    name = None
    done = False
    for line in out.splitlines():
        line = line.strip()
        if line == "##NOFILE":
            raise FileError(f"{host} 上找不到 {path}")
        if line == "##EMPTY":
            raise FileError(f"{host} 的 {path} 是空資料夾")
        if line == "##NOREAD":
            raise FileError(f"{host} 的 {path} 讀不到（沒有權限或被鎖住）")
        if line.startswith("##MANY"):
            raise FileError(f"{host} 的 {path} 裡有 {line.split()[-1]} 個檔案，超過上限 {MAX_FILES} 個，請指定要哪幾個")
        if line.startswith("##BIG"):
            raise FileError(f"{host} 的 {path} 共 {int(line.split()[-1]) / 1048576:.1f} MB，超過上限 {max_total // 1048576} MB")
        if line.startswith("##FILE "):
            name = base64.b64decode(line[7:]).decode(errors="replace")
        elif line == "##END":
            done = True
        elif name is not None:
            files.append((name, base64.b64decode(line)))
            name = None
    if not done or not files:
        raise FileError(f"{host}：檔案沒有完整傳回來")
    return files


async def fetch(host: str, path: str, max_total: int = MAX_TOTAL) -> list[tuple[str, bytes]]:
    """回傳 [(檔名, 內容)]；path 是資料夾時是它第一層的所有檔案。"""
    host, path = str(host or "local").strip(), str(path or "").strip()
    if host not in settings.session_hosts:
        raise FileError(f"主機 {host!r} 不在 SESSION_HOSTS（{', '.join(settings.session_hosts)}）")
    if not path or "\n" in path or "\r" in path:
        raise FileError("沒有檔案路徑")
    if _SENSITIVE.search(path):
        raise FileError(f"{path} 看起來是金鑰、密碼或設定檔，不能當附件")
    try:
        if win_host.is_windows(host):
            if not re.match(r"^[A-Za-z]:[\\/]", path):
                raise FileError(f"{host} 是 Windows：路徑要像 C:\\Users\\…\\檔名")
            code, raw, err = await win_host.ps(
                host, _PS.format(path=win_host._ps_str(path), maxn=MAX_FILES, maxb=max_total), timeout=max(180, max_total // 1048576 * 3))
            out = raw.decode(errors="replace")
        else:
            if not path.startswith(("/", "~/")):
                raise FileError("路徑要是絕對路徑（/ 或 ~/ 開頭）")
            code, out, err = await sessions.run(
                host, _SH.format(path=_b64(path), maxn=MAX_FILES, maxb=max_total), timeout=max(180, max_total // 1048576 * 3))
    except (sessions.SessionError, win_host.WinError) as e:
        raise FileError(str(e)) from None
    if code != 0 and "##" not in out:
        raise FileError(f"{host}：連不上或執行失敗（{(err or '').strip()[:200] or code}）")
    files = _parse(out, host, path, max_total)
    for name, _ in files:
        if _SENSITIVE.search(name):
            raise FileError(f"{name} 看起來是金鑰、密碼或設定檔，不能當附件")
    return [(Path(n.replace("\\", "/")).name or "file", d) for n, d in files]
