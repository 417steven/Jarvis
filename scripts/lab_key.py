"""把 LiteLLM 閘道的設定放到主機上，JARVIS 才能在那台開用閘道模型的 session。由主人自己執行。

    python scripts/lab_key.py                    # 放到 SHARED_HOME_HOSTS 的第一台（共用家目錄，一次就好）；沒設就是這台
    python scripts/lab_key.py server1            # 指定主機
    python scripts/lab_key.py --remove server1   # 刪掉

金鑰從 .env 的 LITELLM_API_KEY 讀，經 ssh 的標準輸入送過去，不會出現在畫面、指令列或紀錄裡。
放在那台的 ~/.config/jarvis/qwen.json，只有你的帳號讀得到（600）。換金鑰時改 .env 再執行一次。
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis import sessions  # noqa: E402
from jarvis.config import settings  # noqa: E402

WRITE = r"""set -e; umask 077; d="$HOME/.config/jarvis"; mkdir -p "$d"; chmod 700 "$d"
cat > "$d/.qwen.tmp" <<'JARVIS_EOF'
@@
JARVIS_EOF
chmod 600 "$d/.qwen.tmp"; mv "$d/.qwen.tmp" "$d/qwen.json"; stat -c '%a' "$d/qwen.json"
"""
CHECK = r"""f="$HOME/.config/jarvis/qwen.json"; [ -r "$f" ] || { echo '沒有設定檔'; exit; }
python3 - "$f" <<'P'
import json, sys, urllib.request
e = json.load(open(sys.argv[1]))["env"]
try:
    r = urllib.request.urlopen(urllib.request.Request(e["ANTHROPIC_BASE_URL"] + "/v1/models", headers={"Authorization": "Bearer " + e["ANTHROPIC_AUTH_TOKEN"], "User-Agent": "curl/8"}), timeout=15)
    print("可以用" if r.status == 200 else "閘道回 %s" % r.status)
except Exception as x:
    print("連閘道沒成功：", type(x).__name__, getattr(x, "code", ""))
P
"""


def content() -> str:
    m = settings.litellm_model
    env = {"ANTHROPIC_BASE_URL": settings.litellm_url, "ANTHROPIC_AUTH_TOKEN": settings.litellm_key, "ANTHROPIC_API_KEY": "", "CLAUDE_CODE_OAUTH_TOKEN": "",
           "ANTHROPIC_DEFAULT_HAIKU_MODEL": m, "ANTHROPIC_DEFAULT_SONNET_MODEL": m, "ANTHROPIC_DEFAULT_OPUS_MODEL": m, "CLAUDE_CODE_SUBAGENT_MODEL": m,
           "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "600000",  # 閘道上的 qwen4 約 68.7 萬，留空間給回答
           "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1"}
    # effort：閘道不收 medium。WebSearch：只有 Claude 有。attribution：commit 不要署名 Claude
    return json.dumps({"model": m, "effortLevel": "high", "attribution": {"commit": "", "pr": ""}, "permissions": {"deny": ["WebSearch"]}, "env": env}, indent=1)


async def main() -> int:
    args = [a for a in sys.argv[1:] if a != "--remove"]
    hosts, bad = args or list(settings.shared_home_hosts[:1]) or ["local"], 0
    linux = [h for h in settings.session_hosts if h not in settings.windows_hosts]
    for h in hosts:
        if h not in linux:
            print(f"{h}：不支援。可以用的：{'、'.join(linux)}")
            return 1
    if "--remove" in sys.argv:
        for h in hosts:
            await sessions.run(h, 'rm -f "$HOME/.config/jarvis/qwen.json"', 20)
            print(f"{h}：已刪除")
        return 0
    if not (settings.litellm_url and settings.litellm_key):
        print(".env 沒有 LITELLM_BASE_URL 或 LITELLM_API_KEY")
        return 1
    for h in hosts:
        code, out, err = await sessions.run(h, WRITE.replace("@@", content()), 30)
        if code or out.strip() != "600":
            print(f"{h}：沒放成功：{err.strip()[:200] or out.strip()[:80]}")
            bad = 1
    if bad:
        return 1
    check = [h for h in linux if h in hosts or (h in settings.shared_home_hosts and any(x in settings.shared_home_hosts for x in hosts))]
    for h, r in zip(check, await asyncio.gather(*(sessions.run(h, CHECK, 30) for h in check), return_exceptions=True)):
        print(f"{h}：{r if isinstance(r, Exception) else r[1].strip() or r[2].strip()[:120]}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
