"""一次性 Spotify 授權，產生 data/spotify_token.json（每 6 個月要重跑一次）。

先用 scripts/set_secret.sh 填好 SPOTIFY_CLIENT_ID 和 SPOTIFY_CLIENT_SECRET，再跑：

    python scripts/spotify_login.py

  1. 它會印出一個網址，用你自己電腦或手機的瀏覽器打開，登入 Spotify 並按同意
  2. 瀏覽器會跳到 http://127.0.0.1:8888/callback?code=…，畫面顯示「無法連線」是正常的
  3. 把網址列那一整串網址複製起來，貼回這裡按 Enter
"""
import secrets
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis import spotify  # noqa: E402

if not spotify.configured():
    sys.exit("還沒填 SPOTIFY_CLIENT_ID／SPOTIFY_CLIENT_SECRET，先跑 bash scripts/set_secret.sh SPOTIFY_CLIENT_ID")

state = secrets.token_urlsafe(12)
print("\n用瀏覽器打開這個網址，登入 Spotify 並按同意：\n")
print(spotify.authorize_url(state))
print("\n同意後瀏覽器會跳到 127.0.0.1:8888（顯示無法連線是正常的）。")
back = input("把網址列的整串網址貼在這裡按 Enter：\n").strip()
q = parse_qs(urlparse(back).query)
if q.get("error"):
    sys.exit(f"Spotify 回報：{q['error'][0]}（沒有授權）")
if not q.get("code"):
    sys.exit("網址裡沒有 code，請確認貼的是跳轉後的整串網址")
if q.get("state", [""])[0] != state:
    sys.exit("state 不符，請重跑一次，並用這次印出的網址")
spotify.exchange_code_sync(q["code"][0])
print("✅ 授權完成。重開 JARVIS 介面，右上會出現 ♫ 標籤。")
