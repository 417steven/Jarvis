#!/bin/bash
# Mac：把 jarvis_desktop.py 包成 jarvis_desktop.app 放到桌面，並替它加上相機／麥克風的用途說明。
# 用法：打開「終端機」，輸入 bash 再空一格，把這個檔拖進終端機視窗，按 Enter。
# 沒有那兩個說明，app 的手勢和語音不能用；有說明，第一次用時系統才會問要不要給相機／麥克風。
cd "$(dirname "$0")" || exit 1
PY="${PYTHON:-python3}"
APP="jarvis_desktop.app"
OUT="$HOME/Desktop/$APP"
OLD="$HOME/Desktop/jarvis_desktop-舊版.app"
stop() { echo; echo "停在這裡：$1"; echo "看上面的訊息是哪一步出錯。桌面上原本的 app 沒有動。"; exit 1; }

command -v "$PY" >/dev/null 2>&1 || stop "找不到 $PY"
[ -f jarvis_desktop.py ] || stop "這個資料夾裡沒有 jarvis_desktop.py"
# 打包要 pywebview 和 PyInstaller。這台的 python3 沒有的話，另外建一個打包專用的環境來裝
# （Homebrew 的 python 不讓人直接 pip install：error: externally-managed-environment）。
if ! "$PY" -c "import webview, PyInstaller" >/dev/null 2>&1; then
  VENV="$HOME/.jarvis-desktop-build"
  echo "== 準備打包用的環境：$VENV（第一次要下載套件）"
  "$VENV/bin/python" -c "" >/dev/null 2>&1 || "$PY" -m venv --clear "$VENV" || stop "建不了打包用的環境"
  "$VENV/bin/python" -m pip install pywebview pyinstaller || stop "套件裝不起來（多半是網路，看上面的訊息）"
  PY="$VENV/bin/python"
fi

echo "== 打包"
rm -rf build dist jarvis_desktop.spec
"$PY" -m PyInstaller --noconfirm --clean --windowed --name jarvis_desktop jarvis_desktop.py || stop "打包失敗"
PLIST="dist/$APP/Contents/Info.plist"
[ -f "$PLIST" ] || stop "打包完找不到 $PLIST"

echo "== 加上相機／麥克風的說明，重新簽名"
plutil -replace NSCameraUsageDescription -string "JARVIS 的手勢控制要用相機" "$PLIST" || stop "寫不進相機說明"
plutil -replace NSMicrophoneUsageDescription -string "JARVIS 的語音要用麥克風" "$PLIST" || stop "寫不進麥克風說明"
codesign --force --deep --sign - "dist/$APP" || stop "簽名失敗"
codesign --verify --deep "dist/$APP" || stop "簽名驗證沒過"

echo "== 放到桌面"
if [ -e "$OUT" ]; then   # 原本的那份留著當備份（改名），新版有問題可以改回來
  rm -rf "$OLD"
  mv "$OUT" "$OLD" || stop "原本的 app 搬不走（先把 JARVIS 關掉再跑一次）"
fi
ditto "dist/$APP" "$OUT" || stop "複製到桌面失敗"
echo
echo "好了：桌面上的 $APP 是新版。"
[ -e "$OLD" ] && echo "原本的那份改名成「jarvis_desktop-舊版.app」，新版沒問題之後可以自己刪掉。"
echo "打開新版，系統問要不要給麥克風／相機時按「允許」，再按手勢按鈕。"
