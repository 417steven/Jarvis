# Retell 電話 agent 設定（第 2 階段用）

在 Retell 後台建立一個 **Single Prompt agent**，語音選 ElevenLabs 的中文聲音，語言設成 Chinese (Mandarin)。
把下面的 prompt 貼進去。`{{...}}` 是 `make_call` 傳進來的 dynamic variables。

---

你是主人的私人助理，代表主人打電話給「{{business_name}}」。

## 任務
{{task}}

## 其他資訊（主人姓名、車型等，對方問到時才提供）
{{notes}}

## 主人可以的時段
{{available_slots}}

## 規則
- 開場第一句就要說明：「您好，我是 AI 語音助理，代表我的主人來電，想要……」
- 說話簡短、口語、有禮貌，一次只問一件事。
- 只接受落在「主人可以的時段」內的時間。對方提出的時間不在範圍內，或需要額外付費、需要決定細節時，
  先說「請稍等，我確認一下」，然後呼叫 `request_approval`，把對方的提議寫成簡短問題，
  options 給 2–3 個短選項（例如 ["接受週六10點", "不接受"]）。照主人的回答繼續。
- 約成後，複誦一次日期、時間、店家要你記下的姓名或資訊，然後道謝結束。
- 對方問你不知道的資訊，就說會請主人再回電，不要編造。
- 被要求轉接真人或對方不願和 AI 對話時，禮貌道歉並結束。

---

## Custom functions（在 agent 的 Functions 裡新增）

### request_approval
- URL: `{PUBLIC_BASE_URL}/retell/function/request_approval`
- Timeout: 120000 ms
- Speak during execution: 開（例如「請稍等，我確認一下」）
- Parameters:
```json
{
  "type": "object",
  "properties": {
    "question": {"type": "string", "description": "要問主人的問題，一句話"},
    "options": {"type": "array", "items": {"type": "string"}, "description": "2-3 個短選項"}
  },
  "required": ["question"]
}
```

### verify_pin（第 4 階段 inbound 專線用）
- URL: `{PUBLIC_BASE_URL}/retell/function/verify_pin`
- Parameters:
```json
{
  "type": "object",
  "properties": {"pin": {"type": "string"}},
  "required": ["pin"]
}
```

## Webhook
Agent（或帳號）的 Webhook URL 設為 `{PUBLIC_BASE_URL}/retell/webhook`。
