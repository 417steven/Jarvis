"""Claude 格式（/v1/messages）和 OpenAI Chat Completions 互轉。只用標準函式庫：gwproxy.py（JARVIS 自己用）和 host_gw.py（放到 server 上）共用。"""
from __future__ import annotations

import json
import secrets

STOP = {"stop": "end_turn", "tool_calls": "tool_use", "function_call": "tool_use", "length": "max_tokens"}


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") if b.get("type") == "text" else "（圖片見下一則）" if b.get("type") == "image" else "" for b in content or [])


def _image(b: dict) -> dict:
    s = b.get("source") or {}
    url = s.get("url") if s.get("type") == "url" else f"data:{s.get('media_type', 'image/png')};base64,{s.get('data', '')}"
    return {"type": "image_url", "image_url": {"url": url}}


def _rounds(messages: list[dict]) -> int:
    """主人最後一句話之後，已經用了幾輪工具。"""
    n = 0
    for m in reversed(messages):
        c = m.get("content")
        if m.get("role") == "user" and not (isinstance(c, list) and any(b.get("type") == "tool_result" for b in c)):
            break
        n += m.get("role") == "user"
    return n


def _repeats(messages: list[dict]) -> int:
    """最近連續幾次用同一個工具、同樣的參數。"""
    calls = [json.dumps([b.get("name"), b.get("input")], sort_keys=True, ensure_ascii=False) for m in messages[-40:] if m.get("role") == "assistant" and isinstance(m.get("content"), list)
             for b in m["content"] if b.get("type") == "tool_use"]
    n = 0
    for c in reversed(calls):
        if c != calls[-1]:
            break
        n += 1
    return n


def to_chat(body: dict, max_rounds: int = 8, max_tokens: int = 16000) -> dict:
    """Claude 的請求 → Chat Completions 的請求。max_rounds：主人說一句話，最多連續用幾輪工具，到了就要它直接回答。"""
    out: list[dict] = []
    system = _text(body.get("system"))
    if system:
        out.append({"role": "system", "content": system})
    for m in body.get("messages") or []:
        content = m.get("content")
        role = "assistant" if m["role"] == "assistant" else "user"  # 對話中間的 system 有些模型不收
        if isinstance(content, str):
            out.append({"role": role, "content": content})
            continue
        if role == "assistant":  # 思考的內容不帶回去
            calls = [{"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {}, ensure_ascii=False)}}
                     for b in content if b.get("type") == "tool_use"]
            text = "\n".join(b["text"] for b in content if b.get("type") == "text" and b.get("text"))
            if text or calls:
                out.append({"role": "assistant", "content": text or None, **({"tool_calls": calls} if calls else {})})
            continue
        parts: list[dict] = []
        for b in content:
            t = b.get("type")
            if t == "tool_result":
                r = b.get("content")
                out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": ("錯誤：" if b.get("is_error") else "") + (_text(r) or "（沒有內容）")})
                parts += [_image(x) for x in r if x.get("type") == "image"] if isinstance(r, list) else []
            elif t == "text":
                parts.append({"type": "text", "text": b.get("text", "")})
            elif t == "image":
                parts.append(_image(b))
            elif t == "document":
                parts.append({"type": "text", "text": "（這裡有一份 PDF，但你讀不了。用指令轉成文字再看，例如 pdftotext）"})
        if parts:
            only_text = all(p["type"] == "text" for p in parts)
            out.append({"role": role, "content": "\n".join(p["text"] for p in parts) if only_text else parts})
    effort = {"medium": "high", "high": "high", "xhigh": "max", "max": "max"}.get((body.get("output_config") or {}).get("effort"), "low")  # 這個模型只收 low／high／max
    req = {"model": body["model"], "messages": out, "max_tokens": min(int(body.get("max_tokens") or 4096), max_tokens), "reasoning_effort": effort}
    tools = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""), "parameters": t["input_schema"]}}
             for t in body.get("tools") or [] if t.get("input_schema")]
    if tools:
        req["tools"] = tools
        kind = (body.get("tool_choice") or {}).get("type", "auto")
        req["tool_choice"] = {"any": "required", "none": "none"}.get(kind, "auto")
        same = _repeats(body.get("messages") or [])
        if same >= 3:
            out.append({"role": "user", "content": f"（系統：你已經連續 {same} 次用同一個工具、同樣的參數，結果不會變。換一個做法，或直接說你卡在哪裡。）"})
        if _rounds(body.get("messages") or []) >= max_rounds or same >= 6:
            req["tool_choice"] = "none"
            out.append({"role": "user", "content": "（系統：工具次數用完了。現在直接用上面查到的資料回答，還沒做完或不確定的部分要老實說。）"})
    return req


def _usage(u: dict | None) -> dict:
    u = u or {}
    hit = int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
    return {"input_tokens": max(0, int(u.get("prompt_tokens") or 0) - hit), "cache_read_input_tokens": hit,
            "cache_creation_input_tokens": 0, "output_tokens": int(u.get("completion_tokens") or 0)}


def _args(raw: str) -> dict:
    try:
        d = json.loads(raw or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def from_chat(d: dict, model: str) -> dict:
    c = (d.get("choices") or [{}])[0]
    m = c.get("message") or {}
    blocks = [{"type": "text", "text": m["content"]}] if m.get("content") else []
    calls = m.get("tool_calls") or []
    blocks += [{"type": "tool_use", "id": t.get("id") or "call_" + secrets.token_hex(8), "name": t["function"]["name"], "input": _args(t["function"].get("arguments"))} for t in calls]
    return {"id": "msg_" + secrets.token_hex(12), "type": "message", "role": "assistant", "model": model, "content": blocks,
            "stop_reason": "tool_use" if calls else STOP.get(c.get("finish_reason"), "end_turn"), "stop_sequence": None, "usage": _usage(d.get("usage"))}


def _sse(kind: str, **data) -> str:
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **data}, ensure_ascii=False)}\n\n"


class Stream:
    """Chat Completions 的串流 → Claude 的串流事件。feed(一行) 和 finish() 都回傳要送出去的文字。"""

    def __init__(self, model: str):
        self.model, self.idx, self.text_open, self.stop, self.usage, self.calls, self.quiet, self.dead = model, -1, False, "", None, {}, 0, False

    def start(self) -> str:
        return _sse("message_start", message={"id": "msg_" + secrets.token_hex(12), "type": "message", "role": "assistant", "model": self.model, "content": [],
                                              "stop_reason": None, "stop_sequence": None, "usage": _usage(None)})

    def error(self, text: str) -> str:
        self.dead = True
        return _sse("error", error={"type": "api_error", "message": text[:300]})

    def feed(self, line: str) -> str:
        if self.dead or not line.startswith("data:") or line[5:].strip() == "[DONE]":
            return ""
        try:
            d = json.loads(line[5:])
        except ValueError:
            return ""
        if d.get("error"):  # 講到一半閘道出錯
            return self.error(str(d["error"]))
        out = ""
        self.usage = d.get("usage") or self.usage
        for c in d.get("choices") or []:
            delta = c.get("delta") or {}
            self.stop = c.get("finish_reason") or self.stop
            if delta.get("content"):
                if not self.text_open:
                    self.idx, self.text_open = self.idx + 1, True
                    out += _sse("content_block_start", index=self.idx, content_block={"type": "text", "text": ""})
                out += _sse("content_block_delta", index=self.idx, delta={"type": "text_delta", "text": delta["content"]})
            elif delta.get("reasoning_content") or delta.get("tool_calls"):  # 還在想、還在寫參數：偶爾送個訊號，免得被當成斷線
                self.quiet += 1
                if self.quiet % 40 == 1:
                    out += _sse("ping")
            for t in delta.get("tool_calls") or []:  # 參數會分好幾段來：收齊再送
                k = self.calls.setdefault(t.get("index", len(self.calls)), {"id": "", "name": "", "args": ""})
                f = t.get("function") or {}
                k["id"] = k["id"] or t.get("id") or ""
                k["name"] = k["name"] or f.get("name") or ""
                k["args"] += f.get("arguments") or ""
        return out

    def finish(self) -> str:
        if self.dead:
            return ""
        out = _sse("content_block_stop", index=self.idx) if self.text_open else ""
        calls = [self.calls[i] for i in sorted(self.calls) if self.calls[i]["name"]]
        for k in calls:
            self.idx += 1
            out += _sse("content_block_start", index=self.idx, content_block={"type": "tool_use", "id": k["id"] or "call_" + secrets.token_hex(8), "name": k["name"], "input": {}})
            out += _sse("content_block_delta", index=self.idx, delta={"type": "input_json_delta", "partial_json": json.dumps(_args(k["args"]), ensure_ascii=False)})
            out += _sse("content_block_stop", index=self.idx)
        out += _sse("message_delta", delta={"stop_reason": "tool_use" if calls else STOP.get(self.stop, "end_turn"), "stop_sequence": None}, usage=_usage(self.usage))
        return out + _sse("message_stop")
