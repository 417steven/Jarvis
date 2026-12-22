# 更新紀錄

## 1.2.0（2026-12-22）

**Session 對話視窗**
- 上方可以換模型（Opus／Sonnet／Haiku／Fable）和 effort（low～max），只換這個 session，不會改到其他 session 的預設
- 「進度報告」按鈕：請它摘要進度，Jarvis 記進專案摘要（沒有專案就記進記憶），之後問進度直接答得出來
- 「Skill」按鈕：選這個 session 要開哪些技能（清單是那台電腦裝的技能）
- 打 `/` 跳出選單，↑↓ 選、Tab 補完；新指令 `/model`、`/effort`、`/progress`、`/skill`、`/stop`、`/kill`
- 送錯了：一分鐘內按 Esc 收回（它會停下來，字放回輸入框）；做事中可以按「停止」
- `/kill` 關掉 session 前會先跳確認視窗
- 輸入框按 ↑↓ 叫出之前說過的話

**Session 也能用技能**
- SKILLS 面板每個技能多了「Session 也用」：打開就同步到每台電腦的 Claude Code（Qwen、Mistral 的 session 也能用），在 session 裡打 `/技能名稱` 就能用

**介面**
- 右下角換成齒輪：所有設定按鈕都收在裡面，點外面就關；桌面程式的連線設定改成右上角的板手
- 「視窗」面板（`/windows`）：選主畫面要顯示哪些框，每台裝置各自記住
- 新指令直接開關功能：`/3d`、`/particles`、`/grid`、`/fullscreen`（再打一次退出）、`/glow`、`/labels`、`/center`、`/layout`、`/check`、`/reload`、`/settings`
- 打 `/` 時，技能（主題色）和指令（藍色）用不同顏色分開
- 彈出視窗右上角的按鈕統一改成 close

**桌面程式**
- 連線設定頁改成橘色，多了 close 可以不改設定直接回到 JARVIS（要更新桌面程式）

**修正**
- session 傳來的大檔案（超過 20 MB）會自動傳給你，不用再問一次
- 很快就答完的 session（例如 Windows 上的）進度報告也記得到

## 1.1.0（2026-12-22）

**更新方式**
- 新增 `scripts/update.sh`：一個指令更新、裝新套件、重啟；出錯會自動還原，`.env` 和 `data/` 不會動
- 在介面或 Telegram 輸入 `/update` 看有沒有新版，`/update now` 直接更新
- Windows 桌面程式：執行 `desktop/update_desktop.bat` 就會換成新版

**Session**
- 點 SESSIONS 的一列就跳出對話視窗，可以打字，或按住小光球說話
- 「＋」新增 session：選主機、資料夾、模型；可以改名
- 顯示每個 session 用的模型和燒了多少 token
- 看改動、合併、刪除 git worktree；同一個任務可以做幾版來比較
- 透過 LiteLLM 閘道的模型也能開 session

**介面**
- PROJECTS 面板：每個專案的 session 和 worktree，等你回覆的可以直接在那裡回
- SKILLS 面板：看全部技能，設定哪些預設開啟（數量不限）
- 所有彈出視窗都能拖曳、調整大小，會記住位置
- 傳訊息給 session 前的確認卡片可以拖曳、直接改內容
- 可以上傳任何類型的檔案，連續傳不會互相蓋掉

**指令和技能**
- `/report` 把問題傳給開發用的 session、`/path` 查檔案存在哪
- 新技能：平行工作、精簡開發、追問清楚、session取名

## 1.0（2026-12-21）

第一個版本。
