# 更新紀錄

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
