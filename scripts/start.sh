#!/usr/bin/env bash
# 在這台機器的 tmux session "jarvis-bot" 裡啟動 run_forever.sh；已經在跑就不重複開；有 systemd 服務的機器不開。
#   ./scripts/start.sh            # 本機
#   ssh server4 /path/to/scripts/start.sh   # 遠端拉起
DIR="$(cd "$(dirname "$0")/.." && pwd)"
# 這台有設成開機啟動的 systemd 服務（jarvis.service，跑的是同一支 run_forever.sh）就交給它：
# 兩個都開的話，多的那個只會每分鐘試一次、搶不到，重啟的空檔還可能換成它在跑（環境變數跟服務不一樣）。
if systemctl --user is-enabled --quiet jarvis.service 2>/dev/null || [ -e "$HOME/.config/systemd/user/default.target.wants/jarvis.service" ]; then
  echo "這台由 systemd 服務 jarvis.service 啟動，不另外開 tmux（查看：systemctl --user status jarvis；沒在跑：systemctl --user start jarvis）"
  exit 0
fi
if tmux has-session -t jarvis-bot 2>/dev/null; then
  echo "這台已經有 tmux session jarvis-bot（tmux attach -t jarvis-bot 查看）"
  exit 0
fi
tmux new-session -d -s jarvis-bot -c "$DIR" "$DIR/scripts/run_forever.sh"
echo "已在 $(hostname) 的 tmux session jarvis-bot 啟動；log：$DIR/data/logs/jarvis-$(hostname).log"
