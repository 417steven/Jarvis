#!/usr/bin/env bash
# 在這台機器的 tmux session "jarvis-bot" 裡啟動 run_forever.sh；已經在跑就不重複開。
#   ./scripts/start.sh            # 本機
#   ssh server4 /path/to/scripts/start.sh   # 遠端拉起
DIR="$(cd "$(dirname "$0")/.." && pwd)"
if tmux has-session -t jarvis-bot 2>/dev/null; then
  echo "這台已經有 tmux session jarvis-bot（tmux attach -t jarvis-bot 查看）"
  exit 0
fi
tmux new-session -d -s jarvis-bot -c "$DIR" "$DIR/scripts/run_forever.sh"
echo "已在 $(hostname) 的 tmux session jarvis-bot 啟動；log：$DIR/data/logs/jarvis-$(hostname).log"
