"""手機版用的 HTTPS 憑證（只給 NetBird 內網位址用）。

iPhone 的瀏覽器要 HTTPS 才肯開麥克風，而 NetBird 位址拿不到公開憑證，所以自己簽：
- 一張自簽的根憑證（ca.crt）裝到手機上、手動信任一次。
- 根憑證用 nameConstraints 限定只能替這幾個 IP 簽，而且簽完就把根憑證的私鑰刪掉：
  就算 data/ 外流，也沒辦法拿它替別的網站簽憑證來攔截手機流量。
- 伺服器憑證 820 天（iOS 對自裝根憑證的上限是 825 天）。快到期或 IP 變了會整組重做，手機要重裝一次。
"""
from __future__ import annotations

import logging
import subprocess
import time
from pathlib import Path

from .config import settings
from .storage import read_json, write_json

log = logging.getLogger(__name__)
DIR = settings.data_dir / "tls"
CA, CRT, KEY, META = DIR / "ca.crt", DIR / "server.crt", DIR / "server.key", DIR / "meta.json"
DAYS = 820
RENEW_BEFORE = 21 * 86400


def _run(*args: str) -> None:
    subprocess.run(["openssl", *args], check=True, capture_output=True, timeout=60)


def ensure(ips: list[str]) -> tuple[Path, Path, bool]:
    """ips：手機會連的位址（中繼電腦的 NetBird IP，可以多個）。回傳 (憑證檔, 私鑰檔, 這次是否重做)。"""
    ips = sorted(set(ips))
    if not ips:
        raise ValueError("沒有位址可以簽")
    meta = read_json(META, {}) or {}
    ok = (CA.exists() and CRT.exists() and KEY.exists() and meta.get("ips") == ips
          and meta.get("expires", 0) - time.time() > RENEW_BEFORE)
    if ok:
        return CRT, KEY, False
    DIR.mkdir(parents=True, exist_ok=True)
    DIR.chmod(0o700)
    ca_key, csr, ext = DIR / "ca.key", DIR / "server.csr", DIR / "server.ext"
    try:
        _run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", "3650",
             "-keyout", str(ca_key), "-out", str(CA), "-subj", "/O=JARVIS/CN=JARVIS local CA",
             "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
             "-addext", "keyUsage=critical,keyCertSign,cRLSign",
             "-addext", "nameConstraints=critical," + ",".join(f"permitted;IP:{ip}/255.255.255.255" for ip in ips)
             + ",permitted;DNS:jarvis.invalid")
        _run("req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(KEY), "-out", str(csr), "-subj", "/O=JARVIS/CN=JARVIS mobile server")  # CN 不能長得像網域／IP，否則會被 nameConstraints 擋
        ext.write_text("subjectAltName=" + ",".join(f"IP:{ip}" for ip in ips) + "\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n"
                       "keyUsage=critical,digitalSignature,keyEncipherment\n")
        _run("x509", "-req", "-in", str(csr), "-CA", str(CA), "-CAkey", str(ca_key), "-CAcreateserial",
             "-out", str(CRT), "-days", str(DAYS), "-sha256", "-extfile", str(ext))
    finally:
        for f in (ca_key, csr, ext, DIR / "ca.srl"):
            f.unlink(missing_ok=True)
    KEY.chmod(0o600)
    write_json(META, {"ips": ips, "expires": time.time() + DAYS * 86400})
    log.warning("手機版 HTTPS 憑證已重新產生（%s）：手機要重新安裝並信任 ca.crt", ", ".join(ips))
    return CRT, KEY, True
