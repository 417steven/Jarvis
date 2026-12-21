"""一次性 Google OAuth 授權（Calendar + Gmail），產生 data/google_token.json。

第 2 階段加了 Gmail 權限，第 1 階段的 token 不能用，要重跑一次。

    python scripts/google_login.py

在遠端 server（沒有瀏覽器）上：
  1. 在你的電腦開 SSH 通道並保持開著：ssh -N -L 8790:localhost:8790 user@<server>
  2. 它會印出一個網址，用你自己電腦的瀏覽器打開、登入並同意
  3. 瀏覽器會導回 http://localhost:8790/...，看到「授權完成」就好了
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis.google_auth import get_credentials  # noqa: E402
from jarvis.google_calendar import _list_events_sync  # noqa: E402

get_credentials(interactive=True)
print("✅ 授權完成，測試讀取今天之後一週的事件：")
from datetime import datetime, timedelta  # noqa: E402

now = datetime.now()
for e in _list_events_sync(now.isoformat(), (now + timedelta(days=7)).isoformat()):
    print(f"  {e['start']}  {e['summary']}")
