#!/usr/bin/env bash
# 安全地把金鑰填進 .env：輸入時不顯示、不會留在指令歷史。
#   bash scripts/set_secret.sh TELEGRAM_BOT_TOKEN
set -euo pipefail
NAME="${1:-}"
ENV="$(cd "$(dirname "$0")/.." && pwd)/.env"
# NTU COOL：LOGIN＝台大帳密（自動登入），COOKIE＝只貼瀏覽器的 cookie。不放 .env；先試能不能登入才存（jarvis/ntu_cool.py）
if [ "$NAME" = NTU_COOL_LOGIN ] || [ "$NAME" = NTU_COOL_COOKIE ]; then
  cd "$(dirname "$ENV")"; PY=".venv-$(hostname)/bin/python"; [ -x "$PY" ] || PY=".venv/bin/python"; [ -x "$PY" ] || PY=python3
  if [ "$NAME" = NTU_COOL_LOGIN ]; then exec "$PY" -m jarvis.ntu_cool login; fi
  exec "$PY" -m jarvis.ntu_cool
fi
case "$NAME" in
  TELEGRAM_BOT_TOKEN|RETELL_API_KEY|ANTHROPIC_API_KEY|JARVIS_EMAIL_PASSWORD|GOOGLE_MAPS_API_KEY|SPOTIFY_CLIENT_ID|SPOTIFY_CLIENT_SECRET|GEMINI_API_KEY|NTU_MAIL_USER|NTU_MAIL_PASSWORD|GITHUB_TOKEN|HEALTH_MAIL_KEY|DISCORD_WEBHOOK_URL) ;;
  *) echo "用法：bash scripts/set_secret.sh TELEGRAM_BOT_TOKEN"; exit 1 ;;
esac
read -r -s -p "貼上 $NAME 後按 Enter（畫面不會顯示）: " VAL; echo
# 密碼可能有空白，只去掉頭尾；其他金鑰去掉所有空白（貼上時常夾帶換行）
if [ "$NAME" = JARVIS_EMAIL_PASSWORD ] || [ "$NAME" = NTU_MAIL_PASSWORD ]; then
  VAL="$(printf '%s' "$VAL" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
else
  VAL="$(printf '%s' "$VAL" | tr -d '[:space:]')"
fi
if [ -z "$VAL" ]; then echo "沒有輸入，什麼都沒改"; exit 1; fi
if [ "$NAME" = TELEGRAM_BOT_TOKEN ] && ! [[ "$VAL" =~ ^[0-9]{6,12}:[A-Za-z0-9_-]{30,}$ ]]; then
  echo "這看起來不像 Telegram token（應該像 1234567890:AAH...），什麼都沒改"; exit 1
fi
if [ "$NAME" = GITHUB_TOKEN ] && ! [[ "$VAL" =~ ^(github_pat_|ghp_)[A-Za-z0-9_]{20,}$ ]]; then
  echo "這看起來不像 GitHub token（應該是 github_pat_ 開頭），什麼都沒改"; exit 1
fi
python3 - "$ENV" "$NAME" "$VAL" <<'PY'
import sys, re
path, name, val = sys.argv[1:]
s = open(path).read()
if re.search(rf"^{name}=", s, re.M):
    s = re.sub(rf"^{name}=.*$", lambda m: f"{name}={val}", s, count=1, flags=re.M)
else:
    s += f"\n{name}={val}\n"
open(path, "w").write(s)
PY
chmod 600 "$ENV"
echo "✅ 已填入 $NAME（長度 ${#VAL}）"
