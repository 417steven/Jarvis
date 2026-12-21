"""用你自己的錄音複製一個聲音，換成 Jarvis（語音對話 + 電話 agent）的聲音。

用法：
  python scripts/clone_voice.py 錄音.mp3 [更多錄音.wav ...] [--name JARVIS-我的聲音] [--provider minimax]
  python scripts/clone_voice.py --use <voice_id>     # 換回某個既有聲音（例如原本的 minimax-May）

錄音建議：本人（或有同意的人）的聲音、安靜環境、1–3 分鐘、單人說話、不要背景音樂。
provider：minimax（預設，中文好，只收 1 個檔）、elevenlabs（可多檔，最多 25 個）、cartesia（1 個檔）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jarvis.retell_setup import STATE_FILE, _client, state  # noqa: E402
from jarvis.storage import write_json  # noqa: E402


def apply_voice(voice_id: str) -> None:
    c, st = _client(), state()
    for key in ("voice_agent_id", "agent_id"):
        if st.get(key):
            c.agent.update(st[key], voice_id=voice_id)
            print(f"已套用到 {key} = {st[key]}")
    write_json(STATE_FILE, {**st, "voice_id": voice_id})


def main() -> None:
    args = sys.argv[1:]
    opt = lambda k, d: args[args.index(k) + 1] if k in args else d  # noqa: E731
    if "--use" in args:
        apply_voice(opt("--use", ""))
        return
    files = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or not args[i - 1].startswith("--"))]
    if not files:
        sys.exit(__doc__)
    provider = opt("--provider", "minimax")
    if provider in ("minimax", "cartesia") and len(files) > 1:
        sys.exit(f"{provider} 只收 1 個錄音檔；要用多個檔請加 --provider elevenlabs")
    for f in files:
        if not Path(f).is_file():
            sys.exit(f"找不到檔案：{f}")
    handles = [open(f, "rb") for f in files]
    try:
        v = _client().voice.clone(files=handles, voice_name=opt("--name", "JARVIS-custom"), voice_provider=provider)
    finally:
        for h in handles:
            h.close()
    print(f"已建立聲音 {v.voice_id}（{v.voice_name}, {v.provider}）")
    apply_voice(v.voice_id)
    print("完成。下次按 JARVIS 說話就是新聲音（電話 agent 也一起換了）。")


if __name__ == "__main__":
    main()
