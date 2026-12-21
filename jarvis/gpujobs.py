"""哪張顯示卡在跑哪個工作。在每台主機跑一段唯讀的 Python（標準函式庫）。

server 是容器，nvidia-smi 看不到程式名稱：改看每個程式開著哪些 /dev/nvidiaN。真正在用的那張會開十幾個，
只是看得到但沒在用的只開三個（2026-12-20 在 server5 實測 19 比 3）。別人的容器看不到，只能算出佔了多少記憶體。
"""
from __future__ import annotations

import asyncio
import json
import os

_PROBE = r'''
import os,re,glob,json,subprocess
def sh(c):
    try: return subprocess.run(c,shell=True,capture_output=True,text=True,timeout=8).stdout
    except Exception: return ""
gp={}
for l in sh("nvidia-smi --query-gpu=index,uuid,name,utilization.gpu,memory.used,memory.total --format=csv,noheader,nounits").splitlines():
    p=[x.strip() for x in l.split(",")]
    if len(p)==6 and p[0].isdigit(): gp[p[1]]={"gpu":int(p[0]),"name":re.sub("NVIDIA |GeForce | Max-Q Workstation Edition","",p[2]),"util":p[3],"used_gb":round(float(p[4])/1024,1),"total_gb":round(float(p[5])/1024),"_mine":0.0}
minor={}
for f in glob.glob("/proc/driver/nvidia/gpus/*/information"):
    t=open(f).read(); u=re.search(r"GPU-[0-9a-f-]+",t); m=re.search(r"Device Minor:\s*(\d+)",t)
    if u and m and u[0] in gp: minor[int(m[1])]=gp[u[0]]["gpu"]
apps={}
for l in sh("nvidia-smi --query-compute-apps=gpu_uuid,pid,used_memory --format=csv,noheader,nounits").splitlines():
    p=[x.strip() for x in l.split(",")]
    if len(p)==3 and p[0] in gp:
        apps.setdefault(int(p[1]),[]).append(gp[p[0]]["gpu"])
        if p[2].isdigit(): gp[p[0]]["_mine"]+=int(p[2])/1024
pr={}
for l in sh("ps -u $(id -u) -o pid=,ppid=,etimes=,pcpu=,rss=,args= -ww").splitlines():
    p=l.split(None,5)
    if len(p)==6: pr[int(p[0])]=dict(ppid=int(p[1]),el=int(p[2]),cpu=float(p[3]),rss=int(p[4]),cmd=p[5])
panes={}
for l in sh("tmux list-panes -a -F '#{pane_pid} #{session_name}' 2>/dev/null").splitlines():
    a,_,b=l.partition(" ")
    if a.isdigit(): panes[int(a)]=b
def up(pid):
    tm="";cl=False;n=0
    while pid in pr and n<40:
        tm=tm or panes.get(pid,""); cl=cl or bool(re.match(r"(\S*/)?claude(\s|$)",pr[pid]["cmd"])); pid=pr[pid]["ppid"]; n+=1
    return tm,cl
def cards(pid):
    c={}
    try:
        for f in os.listdir("/proc/%d/fd"%pid):
            try: t=os.readlink("/proc/%d/fd/%s"%(pid,f))
            except OSError: continue
            if re.fullmatch(r"/dev/nvidia\d+",t): k=minor.get(int(t[11:])); c[k]=c.get(k,0)+1
            elif t=="/dev/dxg": c["dxg"]=1
    except OSError: return [],True
    c.pop(None,None)
    if "dxg" in c: return apps.get(pid) or [], True
    if not c: return [],True
    on=[k for k,v in c.items() if v>=10]
    return (sorted(on),True) if on else (sorted(k for k,v in c.items() if v==max(c.values())),False)
jobs={}
for pid,p in pr.items():
    g,sure=cards(pid)
    if g and re.match(r"(\S*/)?(nvidia-smi|nvtop|nvitop)(\s|$)",p["cmd"]): continue
    if not g and (p["cpu"]<50 or p["el"]<20 or re.match(r"(\S*/)?(claude|node|Xtigervnc|sshd|tmux|ps|bash|sh|xargs)\b",p["cmd"])): continue
    try: cwd=os.readlink("/proc/%d/cwd"%pid)
    except OSError: cwd=""
    cmd=re.sub(r"(?i)((?:api[_-]?key|token|secret|passw(?:or)?d)\S*?[=\s])\S+",r"\1***",p["cmd"])
    cmd=re.sub(r"^\S*/(python[\d.]*)\b",r"\1",cmd)
    s=re.search(r"\S+\.(?:py|sh)\b|-m \S+",cmd); tm,cl=up(pid)
    k=(tuple(g),cwd,s[0] if s else cmd[:40],tm)
    j=jobs.setdefault(k,{"gpus":g,"cmd":cmd[:170],"dir":cwd,"n":0,"max_min":0,"min_min":10**9,"cpu":0,"ram_gb":0})
    j["n"]+=1;j["max_min"]=max(j["max_min"],p["el"]//60);j["min_min"]=min(j["min_min"],p["el"]//60);j["cpu"]+=p["cpu"];j["ram_gb"]+=p["rss"]/1048576
    if tm: j["tmux"]=tm
    if cl: j["from_claude_session"]=True
    if not sure: j["uncertain"]=True
out=[]
for g in sorted(gp.values(),key=lambda x:x["gpu"]):
    mine=g.pop("_mine"); has=any(g["gpu"] in j["gpus"] for j in jobs.values())
    free=g["used_gb"]<0.08*g["total_gb"]
    g["state"]="mine" if has else "free" if free else "not_mine"
    if has and mine and g["used_gb"]-mine>1.5: g["others_gb"]=round(g["used_gb"]-mine,1)
    out.append(g)
js=[]
for j in sorted(jobs.values(),key=lambda j:(not j["gpus"],-j["cpu"])):
    a,b=j.pop("min_min"),j.pop("max_min"); j["running_min"]=b if j["n"]==1 else "%d-%d"%(a,b)
    j["cpu_cores"]=round(j.pop("cpu")/100,1); j["ram_gb"]=round(j["ram_gb"],1); js.append(j)
print("@@"+json.dumps({"gpus":out,"jobs":[j for j in js if j["gpus"]][:10],"cpu_only_jobs":[j for j in js if not j["gpus"]][:4]}))
'''


async def _one(name: str, target: str) -> dict:
    from . import gpu

    cmd = ["python3", "-"] if target == "local" else [*gpu._SSH, target, "python3 -"]
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, env=env, stdin=asyncio.subprocess.PIPE,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(_PROBE.encode()), 25)
        except asyncio.TimeoutError:
            proc.kill()
            return {"host": name, "error": "逾時"}
    except OSError as e:
        return {"host": name, "error": str(e)[:80]}
    line = next((x for x in out.decode(errors="replace").splitlines() if x.startswith("@@")), "")
    if not line:
        return {"host": name, "error": (err.decode(errors="replace").strip().splitlines() or ["連不上"])[-1][:120]}
    d = json.loads(line[2:])
    if target == "local":  # WSL 只看得到 WSL 裡的程式
        for g in d["gpus"]:
            if g["state"] == "not_mine":
                g["state"] = "windows_or_unknown"
    return {"host": name, **{k: v for k, v in d.items() if v}}


async def jobs(host: str = "") -> list[dict]:
    from . import gpu

    want = [h for h in gpu.hosts() if not host or h[0].lower() == host.lower()]
    if not want:
        raise ValueError("host 要是其中一台：" + "、".join(n for n, _ in gpu.hosts()))
    return list(await asyncio.gather(*(_one(n, t) for n, t in want)))
