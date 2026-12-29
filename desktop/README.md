# JARVIS Desktop（在你的電腦上遙控 server 上的 JARVIS）

點兩下打開，就是一個獨立視窗的 JARVIS 操作介面。連線自動處理，不用自己下 ssh 或開 port forwarding。

## 第一次設定（Windows，用 NetBird）

實驗室的 server 都在 NetBird 私人網路裡。電腦開著 NetBird（用 Keycloak 登入）時，
就能直接連到 server，流量由 NetBird（WireGuard）加密。不需要 ssh 金鑰，也不需要 sudo。

### 1. server 上的 JARVIS 設定（`.env`）
```
UI_TOKEN=<一串亂數>        # python -c "import secrets;print(secrets.token_urlsafe(24))"
UI_BIND=netbird            # 除了 127.0.0.1，也監聽 NetBird 網卡（wt0）的位址
```
JARVIS 啟動時 log 會印出 `介面也開在 http://100.96.x.x:8787/ui`，這就是要填進 app 的網址。

### 2. 取得 app（兩種方式擇一）
- **打包成 exe（建議）**：把整個 `desktop` 資料夾複製到電腦，點兩下 `build_windows.bat`，
  完成後 `dist\JarvisDesktop.exe` 就是 app，可以放桌面或釘到工作列。
- **直接用 Python 跑**：`pip install pywebview`，然後 `pythonw jarvis_desktop.py`

### 3. 打開 app（先確認 NetBird 已連線）
| 欄位 | 填什麼 |
|---|---|
| 連線方式 | 直接連線（NetBird） |
| JARVIS 網址 | `http://100.x.x.x:8787`（server2）。JARVIS 可能在好幾台跑就用逗號全部填上 |
| UI token | `.env` 的 `UI_TOKEN` |

設定存在 `%APPDATA%\JarvisDesktop\config.json`，下次打開會自動連線。右下角齒輪裡的「連線設定」可以改設定（改完按 CONNECT，不改按 close 或 Esc 回到 JARVIS）。

在 JARVIS 的 MCP 面板幫某個外部工具打開「光球」後，它接上時螢幕右下角會多一顆 JARVIS 光球，按住就能說話（等於 Alt+J）。

<img src="../docs/screenshots/desktop-connect.jpg" alt="連線設定頁" width="420">

### 連不上？
- NetBird 沒連線 → 先在 NetBird 按 Connect
- 實驗室的 NetBird 存取規則可能只開放 ssh（22 port）→ 改用「SSH 通道」模式：
  SSH 目標填 `user@100.x.x.x`，但要先設定金鑰登入（PowerShell 跑 `ssh-keygen`，
  把 `id_ed25519.pub` 的內容加到 server 的 `~/.ssh/authorized_keys`，這一步不需要 sudo）

## 更新
把新版的 `desktop` 資料夾（或 Releases 的 `JARVIS-desktop-update.zip`）放到這台電腦，點兩下 `update_desktop.bat`：
會從 JARVIS 捷徑找到正在用的那份換掉，舊檔留在同一個資料夾，設定不變。打包成 exe 的要重新執行 `build_windows.bat`。

## 行為
- 全域快捷鍵（Windows）：在任何視窗按住 Alt+J（Jarvis）／Alt+K（Rebekah）講話，放開送出，Esc 取消。JARVIS 視窗要開著（可以縮到最小）
- 桌面手勢（✋PC）：伸食指＋中指往右揮 = 上一頁、往左揮 = 下一頁（游標底下的視窗，瀏覽器和檔案總管都可以）
- 網路斷掉、server 重開 → 上方出現黃色提示條，自動重連
- JARVIS 換到別台跑（主力關機、待命接手）→ 30 秒內自動找到新的那台（網址要都填上）
- 關掉視窗 → 背景的 ssh（SSH 模式）一起結束
- 連不上時會直接說原因：NetBird 沒連、JARVIS 沒在跑、token 不對、（SSH 模式）沒用金鑰

## YouTube（Windows）
齒輪選單的「YouTube」：第一次按「登入」用 Premium 帳號登入 Google，之後貼影片或播放清單的連結就能播。
帳號密碼直接打在 Google 的網頁，JARVIS 不讀也不存；登入狀態留在這台電腦的瀏覽器資料夾（`%APPDATA%\pywebview`）。

## 讓 JARVIS 操控這台電腦（Windows，原本的 JARVIS Control）
齒輪選單的「操控這台電腦」按一下開始、再按一下停止；關掉 JARVIS 也會停，重開之後預設是關的。
操控時切到別的視窗，JARVIS 的圓環會縮到右下角：按住外圈說話、拖曳移動、點兩下叫出主視窗，滑鼠移到中心按「停止操控」。
第一次用要先執行一次 `install_home_helper.bat`（裝 playwright、pyautogui、pillow）。

## 也可以用在 macOS / Linux
一樣 `pip install pywebview` 後執行 `jarvis_desktop.py`；設定存在 `~/Library/Application Support/JarvisDesktop/`
或 `~/.config/JarvisDesktop/`。

### macOS 包成 .app 之後：相機和麥克風（手勢控制、語音）
系統只認 .app 自己的 `Info.plist` 裡有沒有相機／麥克風的用途說明。沒有說明時 app 照常能用，只是手勢和語音開不起來。
`bash build_mac.sh` 會打包、加說明、重新簽名、放到桌面（原本的 app 改名留著）。自己打包的話，包好之後在終端機貼這一行（每次重新打包都要再貼一次）：

```
A=~/Desktop/jarvis_desktop.app; plutil -replace NSCameraUsageDescription -string "JARVIS 的手勢控制要用相機" "$A/Contents/Info.plist" && plutil -replace NSMicrophoneUsageDescription -string "JARVIS 的語音要用麥克風" "$A/Contents/Info.plist" && codesign --force --deep --sign - "$A" && echo 好了
```

用 PyInstaller 的 .spec 打包的話，也可以直接寫在 `BUNDLE(..., info_plist={...})` 裡，就不用每次貼。
