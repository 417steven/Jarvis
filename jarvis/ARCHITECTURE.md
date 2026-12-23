# JARVIS 的組成（給 JARVIS 自己查，self_check what=architecture）

一個 Python 程式（systemd 使用者服務 `jarvis`，由 `scripts/run_forever.sh` 看著，當掉會自動重開）。同一個 event loop 裡有：

- 入口：`main.py` 把下面各部分開起來。設定在 `.env`，由 `config.py` 讀。
- 大腦：`agent.py`（提示、接續對話）→ `router.py` 選模型 → Claude Agent SDK。工具在 `tools.py`，外部工具在 `mcpext.py`。
- 介面：`ui_routes.py`（API）＋ `ui/index.html`（網頁）；`events.py` 把動態即時推到畫面。手機、Telegram 走 `mobile_relay.py`、`telegram_bot.py`。
- 聲音：`localvoice.py`（聽寫、合成）、`voiceprint.py`（只聽主人）、`speech.py`（語言、翻譯）、`firstline.py`（先合成第一句）、`sipcall.py`（電話）。
- 主人的 Claude session：`sessions.py`（列出、開、停）、`live.py`（對話）、`session_alerts.py`（狀態、通知）、`sesschat.py`（對話視窗）。
- mercury 模式：`mercury.py`（開著時：待命的信差 `courier.py`、SSH 連線不關、10 秒掃一次 session，用硬體換叫 session 的速度）。語音和大腦兩種模式都一樣。
- 記憶：`memory.py`、`compact.py`（整理對話）、`skills.py`、`projects.py`，資料都在 `data/`。
- 同意卡片：`approvals.py`。會寄出、改動、花錢的事都要經過它。
- 認識自己：`diag.py`（錯誤、自檢）、`syscheck.py`（各部分檢查）、`restart.py`（改版後問主人何時重啟）、`devreport.py`（交給開發 session）。

改了 `jarvis/*.py` 要重啟才生效；`ui/` 重新整理網頁就好。你不能改自己的程式：查清楚後用 report_bug 交給開發 session。

## 症狀 → 先查哪裡

| 症狀 | 多半在 | 先看什麼 |
|---|---|---|
| 行事曆、Gmail 不能用 | google_auth.py | 自檢的 Google auth；過期就請主人在介面按「重新授權 Google」 |
| 叫 Jarvis 沒反應、語音沒聽到 | localvoice.py、voiceprint.py | 自檢的 Voice models；模型正常就可能是聲紋判斷成不是主人 |
| 沒有聲音、念原文沒翻譯 | speech.py、localvoice.py | 錯誤裡的「語音翻譯失敗」、模型載入失敗 |
| 回覆很慢、沒回答 | agent.py、router.py、usage.py | 自檢的 Claude quota；錯誤裡的閘道、resume 失敗 |
| session 狀態不對、沒通知 | session_alerts.py、live.py、sessions.py | 自檢的 Host 和 Sessions；主機連不上就看不到上面的 session |
| 話沒送到 session | live.py；mercury 模式先看 courier.py | 目標 session 開著沒有；錯誤裡的 live.py |
| 卡片按了沒反應、事情停住 | approvals.py | 自檢的 Approvals 還有沒有在等的 |
| 音樂放不出來 | spotify.py、quickmusic.py | 自檢的 Spotify；有沒有開著的播放裝置 |
| 電話打不通 | sipcall.py、callrules.py | 錯誤裡的 sipcall；是不是勿擾時間 |
| 台股報價沒更新 | stocks.py | 證交所常逾時，會自己再試，通常不用處理 |
| Telegram 沒訊息 | telegram_bot.py | 自檢的 Telegram；NetworkError 偶爾出現會自己恢復 |
| 改好的功能沒生效 | restart.py | version 的 waiting_for_restart 有東西就是還沒重啟 |
| 畫面壞掉、按鈕沒用 | ui/index.html | 網頁自己的錯誤這裡看不到：請主人描述或截圖，再 report_bug |
