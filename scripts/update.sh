#!/usr/bin/env bash
# 更新 JARVIS。你的 .env、data/（記憶、授權、紀錄）和 models/ 都不會動；你改過的檔案會先備份到 data/update-backup-*/。
#   ./scripts/update.sh                     用 git clone 裝的：從 GitHub 抓最新版、裝新套件、重啟
#   ./scripts/update.sh --check             只看有沒有新版
#   ./scripts/update.sh --no-restart        更新但先不重啟        --restart  只重啟
#   bash <解壓縮的更新檔>/scripts/update.sh ~/jarvis        不是用 git 裝的：把更新檔套到那個資料夾
# 結束代碼：0 完成（--check：有新版）、3 已經是最新、1 沒有完成（檔案會還原）
set -u
say() { printf '%s\n' "$*"; }
die() { say "$*"; exit 1; }
ver() { cat "$1/VERSION" 2>/dev/null || echo "1.0"; }

pick_python() { # 跟 run_forever.sh 用同一個
  PY=".venv-$(hostname)/bin/python"; [ -x "$PY" ] || PY=".venv/bin/python"; [ -x "$PY" ] || PY=python3
}

install_deps() { # $1 = 新的 requirements.txt；跟現在一樣就不用裝
  cmp -s "$1" requirements.txt && return 0
  say "安裝新的套件…"
  "$PY" -m pip install -q --disable-pip-version-check -r "$1" 2>&1 | tail -5
  [ "${PIPESTATUS[0]}" -eq 0 ]
}

keep() { mkdir -p "$BK/$(dirname "$1")" && cp -p "$1" "$BK/$1"; } # 備份一個檔案

put_back_mine() { # $1 = 取得「更新前原版」的函式：把使用者自己的修改合併回新版
  local f tmp; tmp=$(mktemp -d)
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    case "$f" in data/skills/*) cp -p "$BK/$f" "$f"; say "  留用你的技能：$f"; continue;; esac
    if [ -f "$f" ] && "$1" "$f" >"$tmp/base" 2>/dev/null && git merge-file -p "$BK/$f" "$tmp/base" "$f" >"$tmp/out" 2>/dev/null; then
      cat "$tmp/out" >"$f"; say "  保留了你的修改：$f"
    else
      say "  $f 改用新版（你的版本在 $BK/$f）"
    fi
  done <<<"$MINE"
  rm -rf "$tmp"
}

new_settings() { # $1 = 舊的 .env.example
  local n; n=$(comm -13 <(grep -oE '^[A-Z_0-9]+=' "$1" 2>/dev/null | sort -u) <(grep -oE '^[A-Z_0-9]+=' .env.example | sort -u) | tr -d '=' | paste -sd ' ')
  [ -z "$n" ] || say "新的選填設定（說明在 .env.example）：$n"
}

restart() {
  local wd pid found=
  wd=$(systemctl --user show jarvis -p WorkingDirectory --value 2>/dev/null)
  if [ -n "$wd" ] && [ "$(readlink -f "$wd")" = "$DIR" ] && systemctl --user is-active -q jarvis; then
    trap 'exit 0' TERM # JARVIS 自己叫的：關 JARVIS 時這支也一起被關，那就是成功（以前被當成失敗，試用新版的記號被刪掉，開不起來也不會退回）
    systemctl --user restart --no-block jarvis && say "JARVIS 重新啟動中" && return 0
  fi
  for pid in $(pgrep -u "$(id -u)" -f 'jarvis\.main'); do # run_forever.sh 會在 5 秒後把它重新開起來
    [ "$(readlink -f "/proc/$pid/cwd" 2>/dev/null)" = "$DIR" ] || continue
    if tr '\0' ' ' <"/proc/$(ps -o ppid= -p "$pid" | tr -d ' ')/cmdline" 2>/dev/null | grep -q run_forever; then
      kill "$pid" && say "JARVIS 重新啟動中" && return 0
    fi
    case "$(cat "/proc/$pid/comm" 2>/dev/null)" in python*) found=1;; esac
  done
  [ -z "$found" ] || die "JARVIS 是你手動開的：請把它關掉，再執行一次 python -m jarvis.main"
  say "JARVIS 現在沒有在跑，下次啟動就是新版"
}

from_git() {
  local new old n tmp f
  git rev-parse --verify -q HEAD >/dev/null || die "這個資料夾的 git 紀錄不完整，沒有更新"
  git fetch -q origin main 2>"$DIR/.git/jarvis-fetch" || die "連不到 GitHub，沒有更新：$(grep -m1 -iE "fatal|error|denied" "$DIR/.git/jarvis-fetch")
（在終端機跑 git fetch 看看，可能要重新登入）"
  old=$(git rev-parse HEAD); new=$(git rev-parse FETCH_HEAD); n=$(git rev-list --count "$old..$new")
  [ "$n" -gt 0 ] || { say "已經是最新版（$(ver .)）"; exit 3; }
  say "有新版：$(ver .) → $(git show "$new:VERSION" 2>/dev/null || echo '?')"
  git show "$new:CHANGELOG.md" 2>/dev/null | awk '/^## /{if(k++)exit;next} k' | sed '/^$/d' | head -20
  [ "$MODE" != --check ] || exit 0
  git merge-base --is-ancestor "$old" "$new" || die "你有自己 commit 過的修改，不能直接更新：請自己 git pull 合併"
  tmp=$(mktemp -d); git show "$new:requirements.txt" >"$tmp/req"; cp .env.example "$tmp/env" 2>/dev/null
  install_deps "$tmp/req" || die "套件沒裝成功，程式沒有更動"
  # 改過的、和新版同名但不在 git 裡的（例如自己加的技能）：先備份，更新後放回去
  MINE=$(git -c core.quotePath=false diff --name-only --diff-filter=d HEAD)
  while IFS= read -r f; do
    [ -n "$f" ] && [ -e "$f" ] && MINE="$MINE"$'\n'"$f" && keep "$f" && rm -f "$f"
  done < <(git -c core.quotePath=false diff --name-only --diff-filter=A "$old" "$new")
  while IFS= read -r f; do [ -n "$f" ] && [ -e "$f" ] && keep "$f"; done <<<"$MINE"
  gone=$(git -c core.quotePath=false diff --name-only --diff-filter=D HEAD -- data/skills) # 刪掉的技能不要又跑回來
  undo() { git reset -q --hard "$old"; [ ! -d "$BK" ] || cp -rp "$BK/." .; [ -z "$gone" ] || tr '\n' '\0' <<<"$gone" | xargs -0 rm -f; }
  if ! { git reset -q --hard "$new" && "$PY" -m compileall -q jarvis; }; then undo; die "新版檢查沒過，已經還原成原本的版本"; fi
  base() { git show "$old:$1"; }
  put_back_mine base
  "$PY" -m compileall -q jarvis || { undo; die "合併你的修改後程式有錯，已經還原成原本的版本"; }
  [ -z "$gone" ] || while IFS= read -r f; do rm -f "$f"; done <<<"$gone"
  new_settings "$tmp/env"
  git diff --quiet "$old" "$new" -- desktop/jarvis_desktop.py || say "桌面程式也有新版：到那台 Windows 執行 update_desktop.bat（見 desktop/README.md）"
  rm -rf "$tmp"
}

from_package() { # 更新檔在 $PKG，要更新的是 $DIR
  local f tmp
  say "$(ver .) → $(ver "$PKG")"
  tmp=$(mktemp -d); cp .env.example "$tmp/env" 2>/dev/null
  install_deps "$PKG/requirements.txt" || die "套件沒裝成功，程式沒有更動"
  while IFS= read -r -d '' f; do f=${f#./}
    case "$f" in data/skills/*) [ -e "$f" ] && continue;; .env|models/*) continue;; esac
    if [ -e "$f" ]; then cmp -s "$PKG/$f" "$f" && continue; keep "$f"; else echo "$f" >>"$tmp/added"; fi
    mkdir -p "$(dirname "$f")"; cp "$PKG/$f" "$f.new~" && mv "$f.new~" "$f"
  done < <(cd "$PKG" && find . -type f ! -path './.git/*' ! -name '*.pyc' -print0)
  chmod +x scripts/*.sh
  if ! "$PY" -m compileall -q jarvis; then
    [ ! -d "$BK" ] || cp -rp "$BK/." .; [ ! -f "$tmp/added" ] || while IFS= read -r f; do rm -f "$f"; done <"$tmp/added"
    die "新版檢查沒過，已經還原成原本的版本"
  fi
  [ ! -d "$BK" ] || say "換掉的舊檔案在 $BK（你有改過的話從那裡找）"
  new_settings "$tmp/env"; rm -rf "$tmp"
}

main() {
  local here; here="$(cd "$(dirname "$0")/.." && pwd -P)"; MODE=; PKG=; DIR=$here
  for a in "$@"; do case "$a" in
    --check|--no-restart|--restart) MODE=$a;;
    -h|--help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0;;
    -*) die "不認得 $a";;
    *) PKG=$here; DIR="$(cd "$a" 2>/dev/null && pwd -P)" || die "找不到資料夾 $a"; [ "$DIR" != "$PKG" ] || PKG=;;
  esac; done
  cd "$DIR" && [ -f jarvis/main.py ] || die "$DIR 不是 JARVIS 的資料夾"
  [ "$MODE" != --restart ] || { restart; exit; }
  pick_python; BK="data/update-backup-$(date +%Y%m%d-%H%M%S)"
  if [ -n "$PKG" ]; then from_package
  elif [ -e .git ]; then from_git
  else die "這份 JARVIS 不是用 git clone 裝的：到 GitHub 的 Releases 下載更新檔，解壓縮後執行  bash <更新檔資料夾>/scripts/update.sh $DIR"; fi
  say "更新完成：$(ver .)"
  [ "$MODE" = --no-restart ] || restart
}
main "$@"; exit
