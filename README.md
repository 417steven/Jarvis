# JARVIS

自架的個人語音助理。用說的或打字下指令，它幫你管行事曆、信件、待辦、音樂，
也能盯著你在各台機器上跑的 Claude Code session 和訓練工作，做完或卡住時主動告訴你。

| Jarvis | Rebekah |
|---|---|
| <img src="docs/screenshots/desktop-jarvis.jpg" alt="桌面版，Jarvis 模式"> | <img src="docs/screenshots/desktop-rebekah.jpg" alt="桌面版，Rebekah 模式"> |

<p align="center"><img src="docs/screenshots/desktop-mercury.jpg" alt="桌面版，Mercury 模式" width="860"></p>

<p align="center"><img src="docs/screenshots/mobile-jarvis.jpg" alt="手機版，Jarvis" width="230"> <img src="docs/screenshots/mobile-rebekah.jpg" alt="手機版，Rebekah" width="230"> <img src="docs/screenshots/mobile-sessions.jpg" alt="手機版 session 清單" width="230"></p>

> 所有截圖都是假資料。

- [能做什麼](#能做什麼)
- [安裝教學](#安裝教學)：[準備](#步驟-1準備電腦) → [下載](#步驟-2下載和安裝) → [登入 Claude](#步驟-3登入-claude) → [設定](#步驟-4設定-env) → [啟動](#步驟-5啟動和打開介面) → [常駐](#步驟-6讓它一直跑) → [手機](#步驟-7在手機或別台電腦上用) → [Windows 程式](#步驟-8windows-桌面程式選配) → [其他服務](#步驟-9接上其他服務選配) → [常見問題](#常見問題)
- [功能教學](#功能教學)：[畫面](#1-認識畫面) · [說話](#2-說話和打字) · [Jarvis 和 Rebekah](#3-jarvis-和-rebekah) · [確認卡片](#4-確認卡片) · [Session](#5-session) · [專案](#6-專案) · [Worktree](#7-worktree) · [技能和指令](#8-技能和指令) · [檔案](#9-檔案) · [音樂](#10-音樂) · [其他面板](#11-行事曆待辦股市裝置新聞) · [電話](#12-電話) · [手勢（beta）](#13-手勢控制beta) · [排版](#14-設定排版和全螢幕) · [系統檢查](#15-系統檢查) · [手機版](#16-手機版) · [Mercury](#17-mercury-模式) · [MCP](#18-外部工具mcp)
- [更新](#更新) · [目錄](#目錄) · [隱私](#隱私) · [注意](#注意)

## 能做什麼

- **語音對話**：說「Jarvis」喚醒，可以隨時插話打斷；語音辨識和語音合成都在自己的電腦跑（也可以搬到另一台的顯示卡），不用付費 API
- **兩位助理**：Jarvis（Claude）和 Rebekah（Gemini，選配），各有自己的聲音
- **行事曆、Gmail、待辦、提醒**：改行程、回信這類動作會先跳確認卡片
- **遠端工作**：列出各台主機的 tmux、Claude Code session、GPU 使用；session 做完、問問題、等確認時通知你
- **直接跟 session 對話**：點一下就跳出對話視窗（可以同時開好幾個），用打的或按住說話；可以換它的模型和 effort、選它要用的技能、請它回報進度，送錯了按 Esc 收回；可以傳檔案給它、封存、選用哪個 Claude 帳號；也能新增 session、看 git worktree 的改動、照專案整理
- **打電話給你**：免費的網路電話（SIP／Linphone），可以自訂「什麼事發生就打給我」和勿擾時段
- **技能**：`data/skills/` 裡的 Markdown，告訴 JARVIS 遇到某類要求時怎麼做，可以請它自己新增；也能同步給每台電腦的 Claude Code session 用
- **長期記憶**：記住你的偏好、人和進行中的事，重開機後接續
- **外部工具（MCP）**：接上自己的 MCP server（http／sse），JARVIS 就能用它的工具，預設每次執行前都先問你
- **Mercury 模式**：工作用的 Jarvis，叫 Claude session 更快、畫面更專注，會多用一點記憶體（[跟 Jarvis 模式差在哪、實測數字](#17-mercury-模式)）
- **[JARVIS, take over](#jarvis-take-over)**：把一個專案交給 Jarvis，它分給幾個 session 同時做，各自只改自己範圍的檔案
- **認識自己**：它知道自己哪裡出錯、現在是哪一版，問它「你怎麼了」會先自我檢查再回答
- **介面**：桌面版 `/ui`（每個框直接拖曳、改大小）、手機版 `/m`、Windows 桌面 App（全域按住說話、YouTube）
- **手勢控制（beta）**：用鏡頭看你的手勢操作畫面，也能控制整台 Windows 電腦（[說明](#13-手勢控制beta)）
- **操控你的 Windows 電腦（beta）**：桌面程式裡的功能，讓 JARVIS 幫你操作瀏覽器和滑鼠鍵盤，預設關閉（[說明](#19-操控這台電腦beta)）
- 其他：Spotify、Google Maps 交通時間與出門提醒、天氣、新聞、股市、認歌、上網查資料、Telegram

所有會花錢、對外送出或不可逆的動作，都要你按確認才會執行。

## 安裝教學

必做的只有步驟 1 到 5，做完就能用。步驟 6 以後看需要。英文的完整參考（所有設定、多台主機、備援）在 [SETUP.md](SETUP.md)。

### 步驟 1：準備電腦

需要 Linux，或 Windows 上的 WSL2；JARVIS 主程式不能直接在 Windows 或 macOS 上跑。

- Python 3.11 以上
- 硬碟：語音模型約 1.5 GB，另外加上 Python 套件
- 顯示卡不是必要的，語音用 CPU 也能跑

**Windows 使用者先裝 WSL**：用系統管理員身分開 PowerShell，執行下面這行，重開機後打開「Ubuntu」，之後的指令都在裡面打。

```powershell
wsl --install
```

**安裝需要的程式**（Ubuntu／Debian）：

```bash
sudo apt update
sudo apt install -y python3-venv git curl bzip2 openssl ffmpeg tmux
python3 --version        # 要 3.11 以上
```

**安裝 Claude Code**，JARVIS 的大腦要靠它：

```bash
curl -fsSL https://claude.ai/install.sh | bash
```

裝完重開一個終端機，`claude --version` 有印出版本就對了。

### 步驟 2：下載和安裝

```bash
git clone https://github.com/417steven/jarvis.git
cd jarvis
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
./scripts/download_voice_models.sh     # 語音模型，約 1.5 GB
playwright install chromium            # 選配：讓它能自己開網頁查資料
```

- repo 是私人的時候，`git clone` 會要你登入有權限的 GitHub 帳號
- 不下載語音模型也能用，只是不能說話，用打字的
- Chromium 說缺系統套件時：`sudo .venv/bin/playwright install-deps chromium`

### 步驟 3：登入 Claude

先幫 JARVIS 開一個自己的登入資料夾，介面上的用量圓環才讀得到。在 `jarvis` 資料夾裡執行：

```bash
mkdir -p data/claude-config
CLAUDE_CONFIG_DIR="$PWD/data/claude-config" claude
```

進去後輸入 `/login`，在瀏覽器完成登入，再用 `/exit` 離開。

### 步驟 4：設定 `.env`

```bash
cp .env.example .env && chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(24))"    # 產生一串密碼
echo "$PWD/data/claude-config"                                   # 印出步驟 3 的資料夾
```

用編輯器打開 `.env`（例如 `nano .env`），填這兩項：

```ini
UI_TOKEN=剛剛產生的那串密碼
CLAUDE_CONFIG_DIR=剛剛印出的資料夾路徑
```

`UI_TOKEN` 是打開介面的密碼，有它就能指揮 JARVIS，不要給別人。其他設定都可以先空著，沒填的功能會自動停用。

### 步驟 5：啟動和打開介面

```bash
source .venv/bin/activate      # 新開的終端機要先做這行
python -m jarvis.main
```

用 Chrome 或 Edge 打開（把 `<UI_TOKEN>` 換成你的）：

```
http://127.0.0.1:8787/ui?token=<UI_TOKEN>
```

第一次進去後瀏覽器會記住，之後開 `http://127.0.0.1:8787/ui` 就好。瀏覽器問麥克風時按「允許」。

**確認成功**：在下面的輸入框打「你好」，它有回答，就裝好了。

只想先看長什麼樣子：開 `http://127.0.0.1:8787/ui?demo`，會用假資料。

### 步驟 6：讓它一直跑

步驟 5 的終端機一關，JARVIS 就停了。先按 Ctrl+C 停掉它，再改用：

```bash
./scripts/start.sh             # 在背景跑，當掉會自己重開
tmux attach -t jarvis-bot      # 想看它的輸出；按 Ctrl+B 再按 D 離開
```

想要開機就自動啟動，做成 systemd 服務，設定檔在 [SETUP.md 第 6 節](SETUP.md#6-keep-it-running)。兩種方式選一種。

### 步驟 7：在手機或別台電腦上用

JARVIS 預設只有本機連得到。**不要把 8787 直接開到網路上**，有密碼的人就能控制它。

**別台電腦**：用 SSH 通道，麥克風也能用。在那台電腦執行下面這行，然後開步驟 5 的網址。

```bash
ssh -N -L 8787:127.0.0.1:8787 <帳號>@<跑 JARVIS 的電腦>
```

**手機**：用 [Tailscale](https://tailscale.com/)（個人使用免費）。

1. 跑 JARVIS 的電腦和手機都裝 Tailscale，登入同一個帳號
2. 在跑 JARVIS 的電腦執行 `tailscale serve --bg 8787`，它會給你一個 `https://` 開頭的網址
3. 把那個網址加上 `/m`，填進 `.env` 的 `MOBILE_URL`，重啟 JARVIS
4. 在桌面版輸入 `/app` 拿到網址和一次性登入碼，用手機打開
5. 用瀏覽器選單的「加入主畫面」，就會像 App 一樣

### 步驟 8：Windows 桌面程式（選配）

獨立視窗，在任何程式裡都能用快捷鍵叫 JARVIS。

1. 把 repo 裡的 `desktop` 資料夾放到 Windows 電腦上，並裝好 [Python](https://www.python.org/downloads/)
2. 在那個資料夾執行 `pip install pywebview`，然後 `pythonw jarvis_desktop.py`；想要單一的 `.exe` 就點兩下 `build_windows.bat`
3. 第一次打開會問 JARVIS 的網址和 `UI_TOKEN`，填一次就會記住。之後要改，按右下角齒輪裡的「連線設定」；不改就按 close 回到 JARVIS

<img src="docs/screenshots/desktop-connect.jpg" alt="桌面程式的連線設定頁" width="420">

桌面程式還能看 [YouTube](#10-音樂)，也能讓 JARVIS [操控那台電腦](#19-操控這台電腦beta)（beta）。

Mac：在 `desktop` 資料夾執行 `bash build_mac.sh`，會打包成 app 放到桌面。

### 步驟 9：接上其他服務（選配）

需要哪個再做哪個，填在 `.env`，改完要重啟 JARVIS。密碼和金鑰可以用 `bash scripts/set_secret.sh <名稱>` 填，不會留在指令紀錄裡；它沒收錄的名稱（例如 `SIP_PASS`）就直接編輯 `.env`。

| 功能 | 要填什麼 | 還要做 |
|---|---|---|
| Rebekah（第二位助理） | `GEMINI_API_KEY` | |
| Google 行事曆、Gmail | 見下面 | `python scripts/google_login.py` |
| Spotify（要 Premium） | `SPOTIFY_CLIENT_ID`、`SPOTIFY_CLIENT_SECRET` | 在 Spotify 後台登記 `SPOTIFY_REDIRECT_URI`，再跑 `python scripts/spotify_login.py` |
| 打電話 | `SIP_USER`、`SIP_PASS`、`SIP_OWNER` | 手機裝 Linphone，登入 `SIP_OWNER`；JARVIS 這邊要裝 `baresip`，見 [SETUP.md](SETUP.md#phone-calls) |
| 看別台電腦的 session 和 GPU | `SESSION_HOSTS`、`GPU_HOSTS`，例如 `local,server1` | 每台都要能 `ssh <名稱>` 免密碼登入 |
| Telegram | `TELEGRAM_BOT_TOKEN`、`TELEGRAM_OWNER_ID` | 跟 @BotFather 要 token，跟 @userinfobot 問自己的 ID |
| 地圖、出門提醒 | `GOOGLE_MAPS_API_KEY`、`MAPS_HOME` | |
| 更多搜尋來源 | `TAVILY_API_KEY` | 不填也能搜尋 |
| 另一個大腦 | `LITELLM_BASE_URL`、`LITELLM_API_KEY`、`LITELLM_MODEL` | 模型選單會多一個選項 |

<details>
<summary><b>Google 行事曆和 Gmail 的步驟</b></summary>

1. 到 [Google Cloud Console](https://console.cloud.google.com/) 建一個專案，啟用 **Google Calendar API** 和 **Gmail API**
2. 設定 OAuth 同意畫面，把自己的帳號加進測試使用者
3. 建立 OAuth 用戶端，類型選「電腦版應用程式」，下載的檔案存成 `data/client_secret.json`
4. 執行 `python scripts/google_login.py`，打開它印出的連結，按同意

跑 JARVIS 的電腦沒有瀏覽器時：第 4 步期間，在自己的電腦開著 `ssh -N -L 8790:localhost:8790 <帳號>@<那台電腦>`。

登入一週後失效，是因為 OAuth 應用程式還在「測試中」。把它發布，再重新登入一次。

</details>

所有設定的說明在 [`.env.example`](.env.example) 和 [SETUP.md](SETUP.md)。

### 常見問題

| 狀況 | 怎麼辦 |
|---|---|
| 介面顯示 404 | 還沒登入：用帶 `?token=` 的網址開一次。`UI_TOKEN` 沒填或填錯也會這樣 |
| 沒有回答，或說登入有問題 | 重做步驟 3，並確認 `.env` 的 `CLAUDE_CONFIG_DIR` 是同一個資料夾 |
| 不能用麥克風 | 網址要是 `127.0.0.1`、`localhost` 或 `https://`，再檢查瀏覽器的網站權限 |
| 不能說話，或它沒有聲音 | 確認跑過 `download_voice_models.sh`，也裝了 `ffmpeg` |
| 啟動後馬上結束，代碼 75 | 已經有另一個 JARVIS 在用同一個 `data/` |
| 看不到某台主機 | 在 JARVIS 的電腦上跑 `ssh <名稱> true`，不能跳出任何詢問 |
| 其他 | 看 `data/logs/` 裡的 log |

## 功能教學

### 1. 認識畫面

<img src="docs/screenshots/desktop-guide.jpg" alt="桌面版各區塊的編號">

| | 區塊 | 做什麼 |
|---|---|---|
| 1 | JARVIS OPS | 搜尋中間的節點；點節點看內容 |
| 2 | 時間、天氣 | |
| 3 | 正在播放 | Spotify 的歌、切歌、音量 |
| 4 | PROJECTS | 照專案整理的 session 和用量 |
| 5 | NEWS | 台灣／國際新聞，點標題打開原文 |
| 6 | SESSIONS | 各台電腦上的 Claude Code session 和狀態 |
| 7 | 粒子球 | JARVIS 的記憶、主機和工具。它說話時會跟著聲音動 |
| 8 | TODAY | 行事曆，左右箭頭換日期 |
| 9 | 圓環 | 按住說話；滑鼠移上去有設定 |
| 10 | TO-DO | 待辦清單 |
| 11 | ACTIVITY | 對話和 JARVIS 做過的事 |
| 12 | MARKETS | 台股、美股和短期預測 |
| 13 | DEVICES | 每台主機每張顯示卡的使用率和記憶體 |
| 14 | 齒輪、重新整理、全螢幕 | 齒輪打開設定：置中、標籤、3D、粒子、系統檢查、Skills、MCP、視窗、網格（桌面程式多一個連線設定）。介面有新版時 ↻ 會亮，按下去才更新 |
| 15 | 輸入列 | 打字、附檔案、切換助理、手勢控制；最右邊的紙飛機是送出 |

### 2. 說話和打字

三種方式都可以：

- **叫名字**：把圓環選單的 WAKE WORD 打開，說「Jarvis，今天有什麼行程？」。它講完會再聽幾秒，可以直接接著說
- **按住說話**：按住圓環，或按住 Alt+J（Jarvis）、Alt+K（Rebekah），放開就送出，按 Esc 取消。裝了 Windows 桌面程式的話，在任何視窗都能按
- **打字**：在下面的輸入列，Enter 送出，Ctrl+Enter 換行；按 ↑↓ 叫出之前打過的話

它說話時直接開口就能打斷。圓環的樣子就是它目前的狀態：

<img src="docs/screenshots/voice-states.jpg" alt="圓環的四種狀態：待命、正在聽、思考中、做事中" width="860">

滑鼠移到圓環上會展開選單，可以換 Jarvis 和 Rebekah 的模型、開關喚醒詞、換語音辨識引擎、看 Google 授權：

<img src="docs/screenshots/hud-menu.jpg" alt="圓環選單" width="420">

圓環外圈是用量，滑鼠移上去看數字。也可以打 `/model` 換模型：AUTO 會自己挑，簡單的問題用快的模型。

### 3. Jarvis 和 Rebekah

| | Jarvis | Rebekah |
|---|---|---|
| 大腦 | Claude | Gemini |
| 顏色 | 琥珀色 | 紫色 |
| 適合 | 做事：行程、信件、session、檔案、音樂、電話 | 聊天、問問題、上網查資料 |

- **換人**：直接叫名字，或按輸入列的 JARVIS／REBEKAH 按鈕，整個畫面會跟著換色
- 兩位共用技能和最近的對話，換人不用重講
- 需要實際動手的事，Rebekah 會轉給 Jarvis
- 也可以跟 Jarvis 說「幫我問 Rebekah …」，由她用自己的聲音回答

<img src="docs/screenshots/voice-states-rebekah.jpg" alt="Rebekah 的待命、正在聽、思考中" width="640">

### 4. 確認卡片

會對外送出、花錢或不能復原的動作，例如寄信、改行程、傳話給 session，都會先跳出紅色卡片，按「執行」才會做。也可以用自己的話回答；你在講別的事、想改內容或反問時，不會當成同意。

<img src="docs/screenshots/approval.jpg" alt="兩張確認卡片，第一張可以直接改內容" width="620">

傳話給 session 的卡片可以直接改內容再送出。卡片擋到畫面時，拖曳標題移開。

有些卡片多一顆「執行，以後不用再問」：之後同一類動作直接做，並在 ACTIVITY LOG 寫一筆。要收回，按齒輪拉到最下面的「免確認」，或打 `/approvals`。

### 5. Session

SESSIONS 面板列出每台電腦上的 Claude Code session：

| 狀態 | 意思 |
|---|---|
| APPROVE | 在等你允許某個動作 |
| REPLY | 在等你回覆 |
| WORKING | 正在做 |
| DONE／FAILED | 做完了／失敗了 |
| IDLE | 閒著 |
| SHELVED | 你說先不處理 |

做完、失敗或需要你時，JARVIS 會主動說。按住任何一列就能拖曳排序，可以排到任何位置；拖過之後照你的順序排，按「自動排序」恢復。右邊兩個按鈕是封存和刪除；封存的收在最下面的「已封存」，隨時可以復原。

**跟 session 對話**：點任何一個 session，跳出對話視窗；可以同時開好幾個，各自拖到想要的位置。可以打字，也可以按住右下角的光球說話。它在等你選擇時，選項會直接出現在裡面。

| Jarvis | Rebekah |
|---|---|
| <img src="docs/screenshots/session-chat.jpg" alt="session 對話視窗"> | <img src="docs/screenshots/session-chat-rebekah.jpg" alt="Rebekah 配色的 session 對話視窗"> |

視窗上方的按鈕，從左到右：

| 按鈕 | 做什麼 |
|---|---|
| 模型 | 換成 Opus、Sonnet、Haiku 或 Fable。只換這個 session，其他 session 和之後新開的不受影響。它在忙也能換，換不了就先排著 |
| effort | 想多久：low 最快，max 最仔細。一樣只換這個 session |
| Skill | 勾選這個 session 要用的技能，按「套用」 |
| 進度報告 | 請它用幾行摘要現在的進度。Jarvis 會記進專案摘要（沒有專案就記進記憶），之後問「那個做到哪了」就答得出來 |
| 看改動 | 它在 worktree 裡改了什麼（有 worktree 才會出現） |
| close | 關掉視窗（session 繼續跑） |

**打 `/` 叫出選單**：上面是那台電腦裝的技能（主題色），下面是指令（藍色）。↑↓ 選，Tab 補完；打 `/model ` 或 `/effort ` 會接著列出能選的值。

| 指令 | 做什麼 |
|---|---|
| `/model sonnet` | 換模型（跟上方選單一樣） |
| `/effort high` | 換 effort |
| `/progress` | 進度報告 |
| `/skill` | 打開技能清單 |
| `/login` | 登入、換 Claude 帳號，或加另一個帳號 |
| `/stop` | 叫它停下手上的事 |
| `/kill` | 關掉這個 session，會先跳確認 |
| `/compact` | 請它把對話整理成摘要，騰出空間 |

| `/` 選單 | 選技能 | 關掉前確認 |
|---|---|---|
| <img src="docs/screenshots/session-slash.jpg" alt="session 視窗的斜線選單"> | <img src="docs/screenshots/session-skill.jpg" alt="選這個 session 要用的技能"> | <img src="docs/screenshots/session-kill.jpg" alt="kill 前的確認視窗"> |

**送錯了怎麼辦**：送出後一分鐘內按 Esc，它會停下來，剛剛那段字放回輸入框，改好再送。它做到一半想叫它停，按送出鈕右邊的紅色停止鈕或打 `/stop`。

**傳檔案**：按輸入框旁的 +、拖進視窗或直接貼上。檔案存到那個 session 所在的電腦，單檔 20 MB 以內。

**用好幾個 Claude 帳號**：打 `/login`，可以在同一台電腦加另一個帳號，開新 session 時再選用哪個。每個帳號一種顏色，標在清單和視窗上。Windows 主機只看得到帳號，不能從這裡登入。

**叫出之前的話**：在輸入框按 ↑，會一則一則往回找你跟它說過的話，↓ 往回走。

**開新的 session**：按 SESSIONS 標題旁的「＋」，選電腦、模型，寫任務，按「開始」。名稱可以讓 Jarvis 取。那個資料夾還沒被 Claude 信任時，會先跳卡片問你。用說的也行：「在 server1 開一個 session，幫我加優惠碼欄位」。

<img src="docs/screenshots/new-session.jpg" alt="新增 session 的視窗" width="420">

### 6. 專案

PROJECTS 把 session 照專案分好。點一個專案，可以看摘要、每個 session 的狀態和用掉多少 token，在等你的可以直接在這裡回答。分錯的用右邊的選單換專案。按「＋ 新增」直接開這個專案的 session，按 × 刪掉。

<img src="docs/screenshots/project-page.jpg" alt="專案頁面" width="760">

按 PROJECTS 標題旁的「＋」新增專案。名稱旁的筆可以改名。

#### JARVIS, take over

<img src="docs/jarvis-take-over.jpg" alt="JARVIS, take over" width="480">

把整個專案交給 Jarvis，它分給幾個 session 同時做。

1. 在專案頁面打開「Jarvis, take over」，寫這次要做什麼（空著就照摘要裡還沒做完的事），選在哪一台做和專案的資料夾，按「擬計畫」
2. Jarvis 列出每個角色要做什麼、能改哪些檔案、用哪個模型。你可以直接改、新增或移除角色
3. 按「開工（N 個 session）」才會開 session。每個 session 只能改自己範圍裡的檔案；需要別的角色配合時由 Jarvis 轉達
4. 做完、卡住或要你決定時會通知你，進度記進專案摘要。關掉開關後，session 不會被關掉，只是不再受範圍限制

<img src="docs/screenshots/takeover.jpg" alt="Jarvis 擬好的分工計畫" width="640">

同時開好幾個 session 會比較花 token。專案當天的用量超過一週額度的 1/7（估計值）會提醒一次，但不會自己停。

只支援 Linux（含 WSL）主機，每台先裝一次：把 `scripts/jarvis-takeover` 複製到 `~/.local/bin/`，執行 `jarvis-takeover install`。它會在那台的 `~/.claude/settings.json` 加上 hook（會先備份）；之前裝過 `jarvis-tree` 的會一起換掉。每個 session 做完一輪會自動 commit 自己改的檔案（只在本機，不會 push）。

### 7. Worktree

Worktree 是 git 的功能：同一個專案開好幾份獨立的資料夾，讓幾個 session 同時改，互不影響。

- **開始**：跟 Jarvis 說「用 worktree 開兩個 session，各做一版」
- **看改動**：按 SESSIONS 上的 WORKTREES，紅色是刪掉的、綠色是新增的
- **寫意見**：點某一行寫下意見，按「傳意見給 session」，它會照著改
- **結束**：滿意就按「合併」，不要就按「刪除」

<img src="docs/screenshots/worktrees.jpg" alt="worktree 的改動" width="760">

### 8. 技能和指令

技能告訴 JARVIS 某類事情該怎麼做，檔案是 `data/skills/` 裡的 Markdown。說「幫我新增一個技能，…」它就會自己寫。

打 `/skills` 或按右下角齒輪裡的 Skills，設定每個技能什麼時候用：**預設開啟**（一直套用）、**自動**（講到相關的事才用）、**手動**（打指令才用）。

每個技能下面還有「**Session 也用**」：打開後，JARVIS 會把它裝到每台電腦的 Claude Code（`~/.claude/skills/`），之後在任何 session 裡打 `/技能名稱` 就能用，Qwen、Mistral 開的 session 也可以。改了技能會自動同步。

<img src="docs/screenshots/skills.jpg" alt="SKILLS 面板" width="640">

在輸入列打 `/` 會跳出選單，上下鍵選，Enter 送出。技能是主題色、標 SKILL；指令是藍色、標「指令」：

<img src="docs/screenshots/slash-menu.jpg" alt="斜線指令選單" width="760">

| 系統指令 | |
|---|---|
| `/model` | 看或換大腦 |
| `/usage` | 用量 |
| `/skills` | 技能設定 |
| `/memory` | 看它記住了什麼 |
| `/path <關鍵字>` | 找最近的檔案存在哪 |
| `/app` | 手機版網址和登入碼 |
| `/cancel` | 停下還沒處理完的訊息 |
| `/compact`、`/reset` | 整理對話、清掉短期上下文（長期記憶都會留著） |
| `/report` | 回報問題給開發 JARVIS 的 session（要先設定 `DEV_TALK_SESSION`） |
| `/update` | 檢查和安裝新版 |

| 介面指令 | |
|---|---|
| `/settings` | 打開右下角的設定 |
| `/windows` | 選要顯示哪些框 |
| `/mercury` | Mercury 模式（工作用，叫 session 比較快、多用一點記憶體），再打一次換回來（只有 Jarvis 有） |
| `/mcp` | 外部工具（MCP）面板 |
| `/fullscreen` | 全螢幕，再打一次退出 |
| `/3d`、`/particles`、`/grid`、`/glow`、`/labels` | 開關 3D 視角、粒子、網格、發光、標籤 |
| `/center` | 把節點圖置中 |
| `/check` | 系統檢查 |
| `/reload` | 重新整理頁面 |
| `/connect` | 桌面程式的連線設定（只有桌面程式有） |

### 9. 檔案

- **給它檔案**：按輸入列的「＋」、拖進視窗，或直接貼上截圖，然後說要做什麼
- **它給你檔案**：會跳出 FILES 視窗，圖片、PDF、Word、Markdown 可以直接看，也能下載

<img src="docs/screenshots/file-preview.jpg" alt="檔案預覽" width="480">

### 10. 音樂

接好 Spotify 後，說「放點適合寫程式的音樂」「下一首」「小聲一點」。也可以問「這是什麼歌？」，它會聽外面的音樂認歌。

在正在播放的面板（畫面圖的 3），按住 CD 順時針轉是快轉，逆時針是倒轉；旁邊是上一首、循環、下一首和音量。

**YouTube**（Windows 桌面程式才有）：齒輪裡的「YouTube」打開視窗，可以搜尋、貼連結，也能登入自己的帳號看首頁。按標題列的 CD 圖示，影片會縮成右邊那張 CD，歌繼續放。也可以打 `/yt play 歌名`，或直接說「用 YouTube 放……」。密碼直接打在 Google 的網頁，JARVIS 不讀也不存。

### 11. 行事曆、待辦、股市、裝置、新聞

- **行事曆**：「下週三下午兩點加一個會議」。改動前會跳確認卡片
- **待辦**：在 TO-DO 最下面打字，或說「提醒我明天買車票」。左邊的點可以拖曳排序
- **股市**：在 MARKETS 輸入代號，例如 `2330`、`AAPL`。點一檔看走勢；黃色是模型預測，僅供參考
- **裝置**：DEVICES 用綠、黃、橘、紅表示忙碌程度。可以問「哪張卡有空？」「server2 的第一張卡在跑什麼？」
- **新聞**：NEWS 上方切換台灣或國際

### 12. 電話

設定好網路電話後，JARVIS 可以打到你手機的 Linphone，你也能打給它。走網路，不用電話費。

- 「模型訓練完打給我」
- 「每天早上八點打給我，報今天的行程」
- 「明天早上八點前不要打給我」（你自己設的定時電話照打）

用說的設定就好，也可以打 `/callme`。

### 13. 手勢控制（beta）

> **Beta**：還在測試，光線、鏡頭角度不同時可能會認錯。

按輸入列的手掌圖示，用鏡頭控制畫面。影像只在你的電腦上處理，不會上傳。

| 手勢 | 動作 |
|---|---|
| 左手移動 | 移動游標 |
| 右手捏食指／捏中指 | 左鍵／右鍵 |
| 右手握拳 | 拖曳 |
| 伸兩指上下 | 捲動 |
| 伸兩指往右揮／往左揮 | 上一頁／下一頁 |
| 兩手捏住，拉開或靠近 | 縮放 |

再按一次會切到「桌面」模式，可以控制整台電腦，這要裝 Windows 桌面程式。

### 14. 設定、排版和全螢幕

右下角的齒輪打開設定，所有開關都在裡面；點視窗外面就會關。

| 設定 | 選要顯示的框 |
|---|---|
| <img src="docs/screenshots/settings.jpg" alt="右下角齒輪打開的設定"> | <img src="docs/screenshots/windows.jpg" alt="選要顯示哪些框"> |

**排版**不用進任何模式，直接拖：

- 按住框的標題約 0.2 秒，它會浮起來，拖到想要的位置。時鐘和天氣按住本身就能拖
- 圓環：按下後馬上拖是移動，按住不動是說話
- 每個框的右下角可以拖曳改大小；拖單邊就只改寬或只改高
- 開「網格」（或打 `/grid`）後，拖曳和改大小都會對齊格線。格線畫在最底層，從螢幕正中間往外排；按 Esc 關掉

<img src="docs/screenshots/layout-grid.jpg" alt="開著網格拖曳一個框" width="860">

跳出來的視窗也都能拖曳標題移動、拖右下角改大小，在標題點兩下會回到預設位置。按 F11、Alt+Enter、齒輪裡的「全螢幕」或打 `/fullscreen` 進入全螢幕，再打一次退出。

不想看到某些框：按齒輪裡的「視窗」或打 `/windows`，把開關關掉就會藏起來，「全部顯示」一次打開。每台裝置各自記住，空出來的位置可以直接把別的框拖過去。

齒輪裡的按鈕都有指令可以直接打：`/3d`、`/particles`、`/grid`、`/glow`、`/labels`、`/center`、`/check`、`/reload`、`/settings`、`/mcp`。打 `/` 時，技能和指令會用不同顏色分開。

**把語音搬到另一台的顯示卡**（選配）：跑 JARVIS 的電腦沒有夠新的 NVIDIA 顯示卡時，可以讓別台 Linux 主機來念和辨識。那台要寫在 `SESSION_HOSTS`，並照 `jarvis/voicefar.py` 開頭的指令裝好一次。之後按齒輪裡的「語音：本機」切換；連不上或太慢時，那一句自動用本機。

### 15. 系統檢查

按「系統檢查」，或說「system check」，會逐項檢查大腦、語音、Google、每台主機、電話、硬碟和額度，並標出有問題的地方。

<img src="docs/screenshots/system-check.jpg" alt="系統檢查結果" width="420">

齒輪裡的「粒子」（或 `/particles`）可以換成這張圖的樣子，省一點效能。

**問它自己**：說「你怎麼了」「剛才為什麼失敗」「最近更新了什麼」，JARVIS 會先自我檢查再回答，包括最近 24 小時的錯誤在哪個檔案哪一行。設定了 `DEV_TALK_SESSION` 時，它可以把問題交給開發它的 session（送出前會先問你）。網頁本身的錯誤它看不到，請描述或附截圖。

### 16. 手機版

網址是 `/m`，安裝方式見[步驟 7](#步驟-7在手機或別台電腦上用)。上方切換 Jarvis 和 Rebekah，點麥克風說話，點卡片打開行程、待辦、session 和對話。

| Jarvis | Rebekah | 跟 Jarvis 對話 |
|---|---|---|
| <img src="docs/screenshots/mobile-jarvis.jpg" alt="Jarvis" width="230"> | <img src="docs/screenshots/mobile-rebekah.jpg" alt="Rebekah" width="230"> | <img src="docs/screenshots/mobile-chat-jarvis.jpg" alt="跟 Jarvis 對話" width="230"> |

| 跟 Rebekah 對話 | 今天的行程 | 待辦 |
|---|---|---|
| <img src="docs/screenshots/mobile-chat-rebekah.jpg" alt="跟 Rebekah 對話" width="230"> | <img src="docs/screenshots/mobile-today.jpg" alt="今天的行程" width="230"> | <img src="docs/screenshots/mobile-todo.jpg" alt="待辦" width="230"> |

| Session 清單 | 跟 session 對話 | 開新的 session |
|---|---|---|
| <img src="docs/screenshots/mobile-sessions.jpg" alt="Session 清單" width="230"> | <img src="docs/screenshots/mobile-session-chat.jpg" alt="跟 session 對話" width="230"> | <img src="docs/screenshots/mobile-new-session.jpg" alt="開新的 session" width="230"> |

| 設定 |
|---|
| <img src="docs/screenshots/mobile-settings.jpg" alt="設定" width="230"> |

手機版沒有專案、Worktree、技能和手勢的畫面，這些請用桌面版，或直接用說的。

### 17. Mercury 模式

**一般使用用 Jarvis，工作時用 Mercury。** Mercury 會多用一點主機的記憶體，換叫 Claude session 的速度。畫面是黑白的操作台，只留工作用得到的框（Sessions、Projects、Devices、Activity、音樂、圓環）。中間的線球是 Jarvis 的神經網路，它說話時訊號會沿著線傳出去。

<img src="docs/screenshots/desktop-mercury.jpg" alt="Mercury 模式" width="860">

- **適合誰**：同時管好幾個 Claude session、常常叫 Jarvis 傳話的時候。只是聊天、查資料、放音樂，用一般的 Jarvis 就好
- **進入和離開**：按住輸入列的 JARVIS 按鈕約 2 秒（按鈕會變色、抖一下），或打 `/mercury`；再做一次就換回來
- 只有 Jarvis 有。切到 Rebekah 時會先回到一般畫面，切回 Jarvis 再恢復
- **Last task**：上一件交代的事每一步花了多久（語音辨識、挑技能、思考、每個工具、回答）
- 其他功能都一樣：session 視窗、專案、技能、設定、指令

#### Jarvis 和 Mercury 差在哪

| | Jarvis（一般使用） | Mercury（工作用） |
|---|---|---|
| 傳話給閒著的 session，到收到它的簡短回覆 | 7～10 秒 | **2～4 秒** |
| 查所有主機的 session（7 台） | 約 0.9 秒 | **約 0.5 秒** |
| 查一台遠端 Linux 主機 | 0.2～0.8 秒 | **0.05～0.2 秒** |
| 更新 session 的狀態 | 每 30 秒 | **每 10 秒** |
| 語音辨識、語音合成、大腦的回答速度 | 一樣 | 一樣 |
| 多用的資源 | 無 | 每台傳過話的主機約 170 MB 記憶體（閒置 10 分鐘就放掉）；到各主機的 SSH 連線保持開著 |

Mercury 快在兩件事：傳話用的 Claude 先開好待命，內容由程式直接填進去，不必每次重開、也不必請模型把整段話重打一遍；SSH 連線用過就留著，下一個指令直接用同一條。待命的傳話失敗時，會自動改用一般的方式再送。

**它不會讓回答變快**：從你講完話到聽見回答，時間大多花在等雲端的模型。顯示卡也沒有用得比較多；語音要不要用顯示卡是在 `.env` 設定的，兩種模式都一樣。

#### 實測數字

2026-12-24 量的。主機是 Intel i5-14400、WSL2（16 GB 記憶體）、RTX 3070 Ti，連 5 台遠端 Linux 主機和 1 台 Windows。次數不多，當參考就好；網路、主機和模型不同，數字也會不同。

| 量什麼 | 結果 | 怎麼量的 |
|---|---|---|
| 傳話，Jarvis | 9.7、8.1、9.3、6.7 秒 | 同一台電腦上的測試 session，只請它回「OK」 |
| 傳話，Mercury | 4.3、4.1、4.3、4.1、4.2、2.4 秒 | 同上 |
| Mercury 正式使用時的一則 | 按同意後 1.2 秒送到，4.3 秒可以接下一件事 | JARVIS 的紀錄，只有這一則 |
| 一個 SSH 指令 | 約 0.25 秒 → 約 0.02 秒 | 連線留著之後，4 台遠端主機 |
| Python 自己佔的時間 | 查所有 session 570 ms 裡佔 16 ms（3%） | 所以沒有改用 Rust 重寫：剩下的都在等主機和網路 |

下面這些是兩種模式都有的改善：

| 量什麼 | 之前 | 現在 | 怎麼量的 |
|---|---|---|---|
| JARVIS 用的記憶體 | 9～12 GB | 4～5 GB | 正式使用中，同時載入 Breeze 和 Whisper turbo |
| 語音辨識（2～5 秒的句子） | 1.36 秒（10 句） | 0.83 秒（4 句） | 正式使用中，Breeze-ASR-25、顯示卡 |
| 對方正在忙時，傳話後的空等 | 最多 25 秒 | 約 9 秒（Mercury 約 3 秒） | 不含送出的時間；模擬測試，還沒有真實紀錄 |

<img src="docs/screenshots/mercury-chat.jpg" alt="Mercury 模式下的 session 對話視窗" width="860">

### 18. 外部工具（MCP）

JARVIS 可以接上你自己的 MCP server，用它提供的工具。按齒輪裡的 MCP，或打 `/mcp`：

<img src="docs/screenshots/mcp.jpg" alt="MCP 面板" width="520">

- **新增**：填名字和網址，選 http 或 sse。只接這兩種，不接 stdio（那等於讓一個設定檔在這台電腦上跑任意程式）
- 設定存在 `data/mcp.json`，格式跟 Claude Code 的 `.mcp.json` 一樣。改了下一則訊息就生效，不用重啟
- **每次核准**：預設開著，外部工具每次執行前都先跳卡片問你；信得過的 server 再關掉
- **啟用**：暫時不用就關掉。開著的 server 會把它所有工具的說明帶進每一輪對話，用不到的開著會多花 token
- **光球**：打開後，這個 server 接上時，Windows 桌面程式會在螢幕右下角顯示 JARVIS 光球，按住就能說話
- server 沒開也沒關係，JARVIS 照常運作，等它開了下一輪自動接上
- server 跑在 Windows、JARVIS 跑在 WSL 時，在 `data/mcp.json` 那個 server 的設定加上 `"windows": true`

### 19. 操控這台電腦（beta）

> **Beta**：還在測試，操作時請在旁邊看著。

Windows 桌面程式裡的功能（1.4.0 以前是另外一個程式 JARVIS Control），讓 JARVIS 幫你操作那台電腦的瀏覽器和滑鼠鍵盤。例如說「在我的電腦打開這個網頁，幫我找價格」。

- **安裝**：先裝好[桌面程式](#步驟-8windows-桌面程式選配)，再點兩下 `desktop/install_home_helper.bat` 裝需要的套件。電腦要有 Chrome 和 Python
- **連線**：電腦要跟 JARVIS 在同一個 Tailscale／NetBird 網路。第一次開始操控後，在 `%APPDATA%\JarvisDesktop\helper.json` 的 `allow` 填 JARVIS 那台的 IP，再重開桌面程式；只有名單裡的位址能連
- **預設關閉**：按齒輪裡的「操控這台電腦」才開始，再按一次停止；重開 JARVIS 之後又是關的。操控時圓環會縮在右下角
- **馬上停下來**：滑鼠移到圓環中心按「停止操控」、關掉 JARVIS、按 Ctrl+Alt+Shift+F12，或把滑鼠甩到螢幕左上角
- 平常用 JARVIS 專用的 Chrome 設定檔，沒有你的登入；你明確要求時，才會用你自己的 Chrome 開網址
- 登入、付款、送出表單、刪除這類動作，會先跳確認卡片問你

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
- 自己改了 `jarvis/` 裡的程式：JARVIS 會跳卡片問什麼時候重啟（現在、幾分鐘後、幾點），重啟好了會通知你更新了什麼；只改介面（`jarvis/ui/`）不用重啟。用 `scripts/run_forever.sh` 啟動、而且這個資料夾有用 git 管理時，新版起不來會自動退回上一個能啟動的版本，新版留在一個分支上

每一版改了什麼、跟舊版的差別：[CHANGELOG.md](CHANGELOG.md)

## 目錄

```
jarvis/            主程式
  main.py          入口
  agent.py         大腦（Claude Agent SDK）和系統提示
  tools.py         給大腦用的工具
  ui/              桌面版和手機版介面
  sipcall.py       網路電話
  localvoice.py    本地語音辨識與合成（voicefar.py：搬到別台的顯示卡）
  session_alerts.py、live.py、sessions.py   監看和操作 Claude Code session
  mcpext.py        外部 MCP server
  restart.py       改了程式後問什麼時候重啟
  takeover.py      Jarvis, take over：把專案分給幾個 session
  diag.py          自我檢查、收集自己的錯誤
  ARCHITECTURE.md  各部分的組成、什麼症狀先看哪裡
  timing.py        上一個任務每一步花的時間
desktop/           Windows／Mac 桌面 App（含 YouTube、操控這台電腦）
scripts/           啟動、更新、登入、下載模型、jarvis-takeover（裝在各台主機，讓每個 session 只改自己範圍的檔案）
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

介面用的字型 Orbitron、Geist 和 Geist Mono 以 SIL Open Font License 1.1 授權，全文在 [jarvis/ui/vendor/FONTS-LICENSE.txt](jarvis/ui/vendor/FONTS-LICENSE.txt)。
