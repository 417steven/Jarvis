"""各台 server 的 GPU 使用狀況（操作介面的 GPU 面板和 gpu_status 工具用）。只讀：ssh 過去跑 nvidia-smi。

GPU_HOSTS（.env）是「顯示名稱=ssh 主機」的清單，local 代表 JARVIS 這台；預設 server2 3 4 5 7。
連不上的（例如那台的 pod 沒開）顯示離線，不影響其他台。
"""
from __future__ import annotations

import asyncio
import os
import shutil
import time

from .config import settings

TTL = 20          # 幾秒內重複問就用上次的結果
TIMEOUT = 12
_QUERY = "nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits"
_SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6"]
_cache: dict = {"t": 0.0, "data": None}
_lock = asyncio.Lock()


def hosts() -> list[tuple[str, str]]:
    out = []
    for item in settings.gpu_hosts:
        name, _, target = item.partition("=")
        out.append((name.strip(), (target or name).strip()))
    return out


def _num(x: str) -> float | None:
    try:
        return float(x)
    except ValueError:
        return None  # nvidia-smi 有時回 [N/A]


def _parse(text: str) -> list[dict]:
    gpus = []
    for line in text.splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) < 6 or not p[0].isdigit():
            continue
        name = p[1].replace("NVIDIA ", "").replace(" Max-Q Workstation Edition", "").replace("GeForce ", "")
        gpus.append({"index": int(p[0]), "name": name, "util": _num(p[2]), "mem_used": _num(p[3]), "mem_total": _num(p[4]), "temp": _num(p[5])})
    return gpus


async def _one(name: str, target: str) -> dict:
    if target == "local":
        if not shutil.which("nvidia-smi"):
            return {"host": name, "ok": True, "gpus": [], "note": "這台沒有 GPU"}
        cmd = ["bash", "-c", _QUERY]
    else:
        cmd = [*_SSH, target, _QUERY]
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, env=env, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), TIMEOUT)
        except asyncio.TimeoutError:
            proc.kill()
            return {"host": name, "ok": False, "gpus": [], "note": "逾時"}
    except OSError as e:
        return {"host": name, "ok": False, "gpus": [], "note": str(e)[:80]}
    if proc.returncode != 0:
        msg = err.decode(errors="replace").strip().splitlines()
        why = msg[-1][:80] if msg else f"exit {proc.returncode}"
        if "not found" in why:
            return {"host": name, "ok": True, "gpus": [], "note": "這台沒有 GPU"}
        return {"host": name, "ok": False, "gpus": [], "note": "連不上（可能沒開機）" if "resolve" in why or "refused" in why or "timed out" in why else why}
    return {"host": name, "ok": True, "gpus": _parse(out.decode(errors="replace")), "note": ""}


async def _disk(name: str, target: str) -> dict:
    """只看在不在線和根目錄剩多少空間的裝置（例如 NUC）。"""
    cmd = [*_SSH, target, "df -B1 --output=avail,size / | tail -n 1"]
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
    row = {"host": name, "kind": "disk", "ok": False, "gpus": [], "note": ""}
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, env=env, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), TIMEOUT)
        except asyncio.TimeoutError:
            proc.kill()
            return {**row, "note": "逾時"}
    except OSError as e:
        return {**row, "note": str(e)[:80]}
    if proc.returncode != 0:
        return {**row, "note": "連不上（關機，或中繼的電腦沒開）"}
    row["ok"] = True
    p = out.decode(errors="replace").split()
    if len(p) >= 2 and p[0].isdigit() and p[1].isdigit():
        row["free"], row["total"] = int(p[0]), int(p[1])
    return row


_CPU = ("nproc; cut -d' ' -f1 /proc/loadavg; awk '/MemTotal|MemAvailable/{print $2}' /proc/meminfo; "
        "cat /sys/fs/cgroup/memory.max /sys/fs/cgroup/memory.current /sys/fs/cgroup/cpu.max 2>/dev/null")


async def _cpu(name: str, target: str) -> tuple[str, dict]:
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
    try:
        proc = await asyncio.create_subprocess_exec(*(["bash", "-c", _CPU] if target == "local" else [*_SSH, target, _CPU]), env=env,
                                                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), TIMEOUT)
        except asyncio.TimeoutError:
            proc.kill()
            return name, {}
        p = out.decode(errors="replace").split("\n")
        d = {"cores": int(p[0]), "load1": float(p[1]), "ram_gb": round(int(p[2]) / 1048576), "ram_free_gb": round(int(p[3]) / 1048576)}
        if len(p) > 5 and p[4].strip().isdigit():  # 容器有記憶體上限：超過會被砍掉，要看這個而不是整台的
            lim, cur = int(p[4]), int(p[5])
            d.update(container_ram_limit_gb=round(lim / 2**30), container_ram_free_gb=round((lim - cur) / 2**30))
        q = p[6].split() if len(p) > 6 else []
        if len(q) == 2 and q[0].isdigit():
            d["container_cores"] = round(int(q[0]) / int(q[1]), 1)
        return name, d
    except (OSError, ValueError, IndexError):
        return name, {}


async def compute() -> list[dict]:
    """GPU 加上 CPU 核心、負載、記憶體（估工作時間用；介面面板不需要）。"""
    data, cpus = await asyncio.gather(status(fresh=True), asyncio.gather(*(_cpu(n, t) for n, t in hosts())))
    by = dict(cpus)
    return [{**h, **({"cpu": by[h["host"]]} if by.get(h["host"]) else {})} for h in data["hosts"]]


async def status(fresh: bool = False) -> dict:
    async with _lock:
        if not fresh and _cache["data"] is not None and time.time() - _cache["t"] < TTL:
            return _cache["data"]
        disks = [(n.strip(), (t or n).strip()) for n, _, t in (x.partition("=") for x in settings.disk_hosts)]
        rows = await asyncio.gather(*(_one(n, t) for n, t in hosts()), *(_disk(n, t) for n, t in disks))
        data = {"hosts": list(rows), "updated": time.time()}
        _cache.update(t=time.time(), data=data)
        return data
