#!/usr/bin/env bash
# 讓 JARVIS 一直活著：程式掛掉 5 秒後重啟；別台已經在跑（exit 75）就待命，每分鐘再試。
# 在兩台機器各跑一份 = 自動接手：主力那台關機後約 2 分鐘，待命那台會接手（記憶在 NAS 上，直接接續）。
# 換新版重啟時（data/restart-trial，jarvis/restart.py 寫的，能用之後會刪掉）：兩次都起不來就退回上一個能用的版本。
cd "$(dirname "$0")/.." || exit 1
mkdir -p data/logs
# 每台機器的 Python 版本可能不同：優先用 .venv-<hostname>，再來 .venv
PY=".venv-$(hostname)/bin/python"; [ -x "$PY" ] || PY=".venv/bin/python"; [ -x "$PY" ] || PY=python3
LOG="data/logs/jarvis-$(hostname).log"; TRIAL=data/restart-trial; GOOD=refs/jarvis/good; CODE='jarvis/*.py'

rollback() { # 新版（還沒 commit 的也算）存到分支，程式換回 $GOOD
  local bad br idx=$PWD/data/restart.index
  br="failed-$(date +%Y%m%d-%H%M%S)"
  GIT_INDEX_FILE=$idx git read-tree HEAD && GIT_INDEX_FILE=$idx git add -A -- "$CODE" &&
    bad=$(git commit-tree "$(GIT_INDEX_FILE=$idx git write-tree)" -p HEAD -m "啟動失敗的版本") && git branch "$br" "$bad" || { rm -f "$idx"; return 1; }
  rm -f "$idx"
  git diff --name-only -z --no-renames --diff-filter=A "$GOOD" "$bad" -- "$CODE" | xargs -0r rm -f --
  git checkout -q "$GOOD" -- "$CODE" || return 1
  git commit -q --no-verify -m "退回上一個能啟動的版本（新版在 $br）" -- "$CODE"
  printf '新改動在分支 %s，沒有不見。錯誤：%s\n' "$br" "$(grep -vE '^\s*$| exited with ' "$LOG" | tail -n 1 | cut -c1-300)" >data/restart-failed
}

while true; do
  if [ -f "$TRIAL" ]; then # 卡住沒有開好也算失敗
    ( sleep "${TRIAL_WAIT:-150}"; [ ! -f "$TRIAL" ] || { pkill -P $$ -f jarvis.main; sleep 20; [ ! -f "$TRIAL" ] || pkill -9 -P $$ -f jarvis.main; } ) & dog=$!
  fi
  "$PY" -m jarvis.main >>"$LOG" 2>&1
  code=$?
  if [ "$code" -eq 75 ]; then
    sleep 60
    continue
  fi
  echo "$(date '+%F %T') jarvis exited with $code, restarting in 5s" >>"$LOG"
  if [ -f "$TRIAL" ]; then
    kill "$dog" 2>/dev/null
    if [ "$(cat "$TRIAL")" = 0 ]; then echo 1 >"$TRIAL"
    else rm -f "$TRIAL"; rollback >>"$LOG" 2>&1 || echo "退回失敗，照原本的方式一直重試" >>"$LOG"; fi
  fi
  sleep 5
done
