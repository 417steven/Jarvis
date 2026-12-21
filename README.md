# JARVIS

自架的個人語音助理。用說的或打字下指令，它幫你管行事曆、信件、待辦、音樂，
也能盯著你在各台機器上跑的 Claude Code session 和訓練工作，做完或卡住時主動告訴你。

![桌面版介面](docs/screenshots/desktop.png)

<img src="docs/screenshots/mobile.png" alt="手機版介面" width="280">

> 截圖是示範模式（`/ui?demo`）的假資料，新聞和股價是公開資料。

## 能做什麼

- **語音對話**：說「Jarvis」喚醒，可以隨時插話打斷；語音辨識和語音合成都在本機跑，不用付費 API
- **兩位助理**：Jarvis（Claude）和 Rebekah（Gemini，選配），各有自己的聲音
- **行事曆、Gmail、待辦、提醒**：改行程、回信這類動作會先跳確認卡片
- **遠端工作**：列出各台主機的 tmux、Claude Code session、GPU 使用；session 做完、問問題、等確認時通知你
- **直接跟 session 對話**：點一下就跳出對話視窗，用打的或按住說話；也能新增 session、看 git worktree 的改動、照專案整理
- **打電話給你**：免費的網路電話（SIP／Linphone），可以自訂「什麼事發生就打給我」和勿擾時段
- **技能**：`data/skills/` 裡的 Markdown，告訴 JARVIS 遇到某類要求時怎麼做，可以請它自己新增
- **長期記憶**：記住你的偏好、人和進行中的事，重開機後接續
- **介面**：桌面版 `/ui`（可拖曳排版）、手機版 `/m`、Windows 桌面 App（全域按住說話、鏡頭手勢控制）
- 其他：Spotify、Google Maps 交通時間與出門提醒、天氣、新聞、股市、認歌、上網查資料、Telegram

所有會花錢、對外送出或不可逆的動作，都要你按確認才會執行。

## 需要什麼

- Linux 或 WSL2，Python 3.11 以上，`ffmpeg`、`tmux`
- [Claude Code CLI](https://claude.com/claude-code)，並且已經登入（JARVIS 的大腦是 Claude Agent SDK）
- 選配：`baresip`（網路電話，要放在指定的資料夾，見 SETUP.md）、Chrome／Chromium（背景瀏覽器）、各服務的金鑰（見 `.env.example`）

## 安裝

從零開始的完整步驟（遠端主機、手機、常駐執行、疑難排解）寫在 [SETUP.md](SETUP.md)（英文）。最短的版本：

```bash
git clone <這個 repo> jarvis && cd jarvis
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium          # 選配：browse_page 要用
./scripts/download_voice_models.sh   # 本地語音模型，約 1.5 GB
cp .env.example .env                 # 至少填 UI_TOKEN
python -m jarvis.main
```

啟動後開 `http://127.0.0.1:8787/ui?token=<你的 UI_TOKEN>`。
只想先看介面長什麼樣：先用上面的網址進去一次，再開 `http://127.0.0.1:8787/ui?demo`，會用假資料，不需要其他金鑰。

要讓它一直跑：`./scripts/start.sh`（在 tmux 裡啟動，掛掉會自己重啟）。

## 更新

```bash
cd jarvis && ./scripts/update.sh
```

它會從 GitHub 抓最新版、裝新套件、重啟 JARVIS。`.env`、`data/`（記憶、授權、紀錄）和語音模型都不會動；
你改過的檔案會先備份，能合併的自動合併，出錯會還原成原本的版本。

- 也可以在介面或 Telegram 輸入 `/update` 看有沒有新版，`/update now` 直接更新
- **第一次從 1.0 升級**：那一版還沒有這個指令，先 `git pull`，再 `pip install -r requirements.txt`，然後重啟，之後就能用上面的方式
- 不是用 `git clone` 裝的：到 Releases 下載 `JARVIS-update-*.tar.gz`，解壓縮後執行 `bash <那個資料夾>/scripts/update.sh <你的 jarvis 資料夾>`
- Windows 桌面程式要在那台電腦另外更新：到 Releases 下載 `JARVIS-desktop-update.zip`，解壓縮後點兩下 `update_desktop.bat`

每一版改了什麼：[CHANGELOG.md](CHANGELOG.md)

## 設定

全部在 `.env`，每一項的說明寫在 `.env.example`。只有 `UI_TOKEN` 必填，其他功能沒填就自動停用。

| 功能 | 要填什麼 | 之後要做 |
|---|---|---|
| Telegram | `TELEGRAM_BOT_TOKEN`、`TELEGRAM_OWNER_ID` | |
| 行事曆、Gmail | 把 OAuth 用戶端存成 `data/client_secret.json` | `python scripts/google_login.py` |
| Rebekah | `GEMINI_API_KEY` | |
| Spotify | `SPOTIFY_CLIENT_ID`、`SPOTIFY_CLIENT_SECRET` | `python scripts/spotify_login.py` |
| 網路電話 | `SIP_USER`、`SIP_PASS`、`SIP_OWNER` | 手機裝 Linphone，登入 `SIP_OWNER` 那個帳號 |
| 另一個大腦（LiteLLM 閘道） | `LITELLM_BASE_URL`、`LITELLM_API_KEY`、`LITELLM_MODEL` | 模型選單會多一個 QWEN |
| 地圖 | `GOOGLE_MAPS_API_KEY`、`MAPS_HOME` | |
| 遠端主機 | `SESSION_HOSTS`、`GPU_HOSTS` | 每台都要能 `ssh <名稱>` 免密碼登入 |

密碼和金鑰建議用 `./scripts/set_secret.sh <名稱>` 填，不會留在 shell 紀錄裡。

## 桌面 App 和家用電腦操控

`desktop/` 裡是 Windows 用的兩個小程式，說明在 [`desktop/README.md`](desktop/README.md)：

- `jarvis_desktop.py`：獨立視窗的 JARVIS 介面，支援全域快捷鍵（Alt+J／Alt+K 按住說話）和鏡頭手勢
- `home_helper.py`：讓 JARVIS 操控這台電腦的瀏覽器和滑鼠鍵盤。預設關閉，要在視窗上按「允許」才會接受指令

## 目錄

```
jarvis/            主程式
  main.py          入口
  agent.py         大腦（Claude Agent SDK）和系統提示
  tools.py         給大腦用的工具
  ui/              桌面版和手機版介面
  sipcall.py       網路電話
  localvoice.py    本地語音辨識與合成
  session_alerts.py、live.py、sessions.py   監看和操作 Claude Code session
desktop/           Windows 桌面 App、家用電腦操控小程式
scripts/           啟動、更新、登入、下載模型
data/              執行時的私人資料（不進版本控制，只有 skills/ 例外）
models/            語音模型（不進版本控制）
```

## 隱私

- 記憶、對話紀錄、授權檔、錄音、log 都只存在你自己機器的 `data/`，`.gitignore` 已經排除
- `.env` 不進版本控制。要分享自己的修改前，先確認沒有把金鑰或 `data/` 提交進去
- 這個 repo 不含任何人的金鑰、記憶或私人紀錄，是一份空的架構

## 注意

這是個人專案整理出來給人試用的版本，介面和提示以繁體中文為主，預設值偏向台灣的使用情境
（時區、天氣、新聞來源、台股）。有些模組是針對特定環境寫的（例如台大信箱、NTU COOL），不用就不必設定。
