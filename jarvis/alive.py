"""忙碌中的 session 對話紀錄很久沒長時：看它是不是其實還在做事（不呼叫模型，只讀行程和檔案時間）。

看四件事，有一個就算在做事：
1. 它的子行程在用 CPU。
2. 它用背景指令開的東西還在跑（Claude 的 Bash 工具開的 shell，命令列裡有 shell-snapshots）。
3. 它最近的指令提到的 tmux 在用 CPU：tmux 裡的工作是 tmux server 的子行程，不在 Claude 底下，只看 1 會漏掉。
4. 它最近的指令提到的紀錄檔剛剛有寫入（輸出導到檔案時，tmux 畫面是空的）。
"""
from __future__ import annotations

import base64
import json
import logging
import re

from . import live, sessions, win_host

log = logging.getLogger(__name__)
CPU_MIN = 10.0  # 合計超過這個 CPU%（一顆核心 = 100）才算在跑

_FILE = re.compile(r"(?:[A-Za-z]:[\\/]|/)[\w.+\-/\\]+\.(?:log|out|output|txt|csv|jsonl?|tsv|pt|pth|ckpt|safetensors)\b")

_SH = r'''python3 - <<'PYEOF'
import base64,json,os,subprocess,time
q=json.loads(base64.b64decode("__Q__"))
HZ=os.sysconf("SC_CLK_TCK")
def table():
    t={}
    for p in os.listdir("/proc"):
        if not p.isdigit(): continue
        try: s=open("/proc/%s/stat"%p).read()
        except OSError: continue
        f=s[s.rindex(")")+2:].split()
        t[int(p)]=(int(f[1]),int(f[11])+int(f[12]),int(f[19]))
    return t
def cmd(p):
    try: return open("/proc/%d/cmdline"%p,"rb").read().replace(b"\0",b" ").decode("utf8","replace")
    except OSError: return ""
a=table(); t0=time.time(); time.sleep(1.0); b=table(); dt=time.time()-t0
kids={}
for p,(pp,_,_) in b.items(): kids.setdefault(pp,[]).append(p)
def tree(root):
    out=[];st=list(kids.get(root,[]))
    while st:
        p=st.pop(); out.append(p); st+=kids.get(p,[])
    return out
def cpu(ps):
    u=[(b[p][1]-a[p][1])*100.0/HZ/dt for p in ps if p in a and a[p][2]==b[p][2]]
    return round(sum(u)),sum(1 for x in u if x>=5)
me=q["pid"]; r={"up":me in b,"bg":[],"tmux":[],"files":[]}
if me in b:
    mine=tree(me); r["cpu"],r["n"]=cpu(mine)
    up=float(open("/proc/uptime").read().split()[0])
    for p in kids.get(me,[]):
        c=cmd(p)
        if "shell-snapshots" in c:
            sub=[cmd(x) for x in tree(p)]
            r["bg"].append([next((x for x in sub if x.strip()),"")[:160],int(up-b[p][2]/HZ)])
try: panes=subprocess.run(["tmux","list-panes","-a","-F","#{pane_pid} #{session_name}"],capture_output=True,text=True,timeout=5).stdout.splitlines()
except Exception: panes=[]
for l in panes:
    p,_,n=l.partition(" ")  # 不用 tab 分隔：新版 tmux 會把它改掉
    if n not in q["words"] or not p.isdigit(): continue
    ps=[int(p)]+tree(int(p))
    if me in ps: continue
    c,k=cpu(ps); r["tmux"].append([n,c,k])
for f in q["files"]:
    try: s=os.stat(f)
    except OSError: continue
    r["files"].append([f,int(time.time()-s.st_mtime)])
print("@@"+json.dumps(r))
PYEOF
'''

_PS = r'''
$q=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String("__Q__")) | ConvertFrom-Json
function Snap { $h=@{}; Get-CimInstance Win32_Process | %{ $h[[int]$_.ProcessId]=$_ }; $h }
$a=Snap; $t0=Get-Date; Start-Sleep -Milliseconds 1000; $b=Snap; $dt=((Get-Date)-$t0).TotalSeconds
$kids=@{}
foreach($p in $b.Values){ $pp=[int]$p.ParentProcessId; if($b[$pp] -and $p.CreationDate -ge $b[$pp].CreationDate){ if(-not $kids[$pp]){$kids[$pp]=@()}; $kids[$pp]+=[int]$p.ProcessId } }
function Tree($r){ $o=@(); $s=@($kids[$r]); while($s.Count){ $p=$s[0]; $s=@($s | Select-Object -Skip 1); if($p){ $o+=$p; if($kids[$p]){ $s+=$kids[$p] } } }; ,$o }
$me=[int]$q.pid; $r=@{up=[bool]$b[$me];bg=@();tmux=@();files=@();cpu=0;n=0}
if($b[$me]){
  $sum=0.0;$n=0
  foreach($p in (Tree $me)){ if($a[$p] -and $a[$p].CreationDate -eq $b[$p].CreationDate){ $u=(($b[$p].KernelModeTime+$b[$p].UserModeTime)-($a[$p].KernelModeTime+$a[$p].UserModeTime))/1e5/$dt; $sum+=$u; if($u -ge 5){$n++} } }
  $r.cpu=[math]::Round($sum);$r.n=$n
  foreach($p in @($kids[$me])){ if($p -and $b[$p].CommandLine -like "*shell-snapshots*"){ $r.bg+=,@("",[int]((Get-Date)-$b[$p].CreationDate).TotalSeconds) } }
}
foreach($f in $q.files){ $i=Get-Item -LiteralPath $f -ErrorAction SilentlyContinue; if($i){ $r.files+=,@($f,[int]((Get-Date)-$i.LastWriteTime).TotalSeconds) } }
"@@"+($r | ConvertTo-Json -Compress -Depth 4)
'''


def mentioned(tail: bytes) -> tuple[list[str], list[str]]:
    """最近的指令提到的 (字詞：拿來對 tmux 名稱, 紀錄檔路徑)。只看它下的指令，不看指令的輸出。"""
    words: dict[str, None] = {}
    files: dict[str, None] = {}
    for d in live._parse(tail):
        for b in live._blocks(d):
            inp = b.get("input")
            if b.get("type") != "tool_use" or not isinstance(inp, dict):
                continue
            c = str(inp.get("command") or "")
            if "tmux" in c:  # 跟 tmux 有關的指令裡的字才拿去對名稱，免得撞到一般單字
                for w in re.findall(r"[\w.\-]{2,60}", c):
                    words.pop(w, None)
                    words[w] = None
            for f in _FILE.findall(c):
                files.pop(f, None)
                files[f] = None
    return list(words)[-400:], list(files)[-40:]


def judge(r: dict, fresh: int) -> str:
    """探測結果 → 一句「它在做什麼」；看不出在做事就回空字串。"""
    def mins(s) -> str:
        return f"{max(1, round(s / 60))} 分鐘"

    busy = [t for t in r.get("tmux") or [] if t[1] >= CPU_MIN]
    if busy:
        n, c, k = max(busy, key=lambda t: t[1])
        return f"tmux「{n}」在跑：{max(1, k)} 個程式，CPU {c}%"
    if (r.get("cpu") or 0) >= CPU_MIN:
        return f"子程式在跑：{max(1, r.get('n') or 1)} 個，CPU {r['cpu']}%"
    new = sorted((f for f in r.get("files") or [] if 0 <= f[1] <= fresh), key=lambda f: f[1])
    if new:
        return f"{re.split(r'[\\/]', new[0][0])[-1]} {mins(new[0][1])}前有寫入"
    if r.get("bg"):
        c, s = max(r["bg"], key=lambda b: b[1])
        return f"背景指令執行中（{mins(s)}）" + (f"：{c.strip()[:120]}" if c.strip() else "")
    return ""


async def probe(host: str, a: dict, tail: bytes, fresh: int = 600) -> str:
    """還在做事就回一句說明，否則空字串。探測失敗會丟例外（不能當成卡住）。"""
    words, files = mentioned(tail)
    q = base64.b64encode(json.dumps({"pid": int(a.get("pid") or 0), "words": words, "files": files}).encode()).decode()
    if win_host.is_windows(host):
        _, raw, err = await win_host.ps(host, _PS.replace("__Q__", q), timeout=40)
        out = raw.decode(errors="replace")
    else:
        _, out, err = await sessions.run(host, _SH.replace("__Q__", q), timeout=30)
    m = re.search(r"^@@(\{.*\})\s*$", out, re.M)
    if not m:
        raise RuntimeError(f"探測沒有結果：{err.strip()[:150]}")
    return judge(json.loads(m[1]), fresh)
