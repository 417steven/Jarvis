# session取名
說明：替 session 取簡短、好記、看得出是哪個專案的名稱；也能把現有的 session 改名
關鍵字：session 取名!、幫 session 取!、session 改名!、session 名稱!、改 session 的名!、重新命名、取個名字給 session、rename session、rename the session、name the session
指令：name
更新：2026-12-22
---
1. 格式：英文小寫「專案-在做什麼」，共 2～3 個字，用 - 連接，24 字元以內。例：shop-eval、music-demo、photo-upload、jarvis-ui。
2. 專案那個字：同專案的 session 已經有共同開頭就沿用；沒有就從專案的英文別名挑最短、最好認的一個字（網路商店→shop，音樂課→music，照片整理→photo）。沒給專案就只寫在做的事（整理照片→photo-sort），不要自己猜一個專案；這裡的例子只是示範格式。
3. 後面那個字：這個 session 負責的事（eval、train、report、demo、fix、data）。沒說要做什麼就用 work。
4. 不要寫：主機、日期、人名、流水號、模型名（系統會自己加）、new、test、final、session。不要跟現有的名稱一樣。
5. 主人要幫現有的 session 改名：先用 name_session(host, session) 拿建議。主人說「改掉」「幫我改」就 apply=true 直接改；只是問有什麼好名字就先唸給他聽。主人指定了名稱就填 new。好幾個要改就一個一個做，最後一句話講完改了哪些。
6. 正在忙的、Windows 上的、已經停掉的改不了，照工具說的原因告訴主人。
