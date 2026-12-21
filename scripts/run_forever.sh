#!/usr/bin/env bash
# 讓 JARVIS 一直活著：程式掛掉 5 秒後重啟；別台已經在跑（exit 75）就待命，每分鐘再試。
# 在兩台機器各跑一份 = 自動接手：主力那台關機後約 2 分鐘，待命那台會接手（記憶在 NAS 上，直接接續）。
cd "$(dirname "$0")/.." || exit 1
mkdir -p data/logs
# 每台機器的 Python 版本可能不同：優先用 .venv-<hostname>，再來 .venv
PY=".venv-$(hostname)/bin/python"; [ -x "$PY" ] || PY=".venv/bin/python"; [ -x "$PY" ] || PY=python3
while true; do
  "$PY" -m jarvis.main >>"data/logs/jarvis-$(hostname).log" 2>&1
  code=$?
  if [ "$code" -eq 75 ]; then
    sleep 60
  else
    echo "$(date '+%F %T') jarvis exited with $code, restarting in 5s" >>"data/logs/jarvis-$(hostname).log"
    sleep 5
  fi
done
