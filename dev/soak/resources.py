"""Linux-only local resource gates. Sizes are binary bytes."""
import json
import os
import platform
import shutil
import subprocess
import time
from pathlib import Path

import local_docker as guard
from media import require

G = 1 << 30
M = 1 << 20
CAP = 8*G
MARGIN = 2*G
LIMITS = {"gw": 320, "tx": 128, "media": 2176}
OBSERVER = 1280*M
CONTAINERS = (10*(LIMITS["gw"]+LIMITS["tx"])+LIMITS["media"])*M
RAM = CONTAINERS + OBSERVER
CG = Path("/sys/fs/cgroup")
SYSTEM = CG / "system.slice"
MTX = "bluenviron/mediamtx:1.21.2@sha256:c7540465f868a02652118bea5a0daab12a29ac0f6cb8485abd535939ecddf886"
FF = "bluenviron/mediamtx:1.21.2-ffmpeg@sha256:c0feb4acc548d5f410d57d9046f62dfa355e2abc4098f5243de9e86430c77a95"


def cmd(*args, timeout=15):
    return subprocess.check_output(args, text=True, timeout=timeout).strip()


def docker(*args, timeout=15):
    return cmd(*guard.DOCKER, *args, timeout=timeout)


def kv(path):
    return {k: int(v) for k, v, *_ in (s.split() for s in path.read_text().splitlines())}


def memory():
    m = kv(Path("/proc/meminfo"))
    return {k: m[k]*1024 for k in ("MemAvailable:", "SwapTotal:", "SwapFree:")}


def self_group():
    return CG / Path("/proc/self/cgroup").read_text().strip().split("::")[1].lstrip("/")


def allowance(group, size):
    reasons, limits = [], {}
    while group != CG:
        ceiling = (group/"memory.max").read_text().strip()
        current = int((group/"memory.current").read_text())
        limits[str(group)] = [ceiling, current]
        if ceiling != "max" and int(ceiling)-current < size:
            reasons.append(f"cgroup headroom {group}")
        group = group.parent
    return limits, reasons


def gate(available, free, source_size):
    reasons = []
    # recording caps, in-memory HLS allowance, telemetry and safety reserve
    disk = max(150*G, 10*CAP + 2*G + 4*G + MARGIN + source_size)
    if free < disk:
        reasons.append("insufficient disk")
    if available < RAM + MARGIN:
        reasons.append("MemAvailable below 9.75 GiB")
    if max(source_size, 1) > G:
        reasons.append("source budget exceeded")
    return disk, reasons


def observer_limits(group, live):
    # A dedicated scope already contains the observer. Check the cap there
    # and reserve the budget only at its ancestors.
    scoped = (group/"memory.max").read_text().strip() == str(OBSERVER)
    if live or scoped:
        require(scoped and (group/"memory.swap.max").read_text().strip() == "0",
                "run observer in documented limited systemd scope")
        return allowance(group.parent, OBSERVER)
    return allowance(group, OBSERVER)


def preflight(root, records, live=False):
    guard.require_local_engine()
    guard.reject_server_environment()
    info = docker("info", "--format", "{{.CgroupDriver}} {{.CgroupVersion}} {{.MemTotal}}")
    group = self_group()
    require(os.getuid() != 0, "run as a regular user")
    limits, problems = allowance(SYSTEM, CONTAINERS)
    host, missing = observer_limits(group, live)
    problems += missing
    if not info.startswith("systemd 2 ") or int(info.split()[-1]) < RAM+MARGIN:
        problems.append("Docker needs systemd cgroup v2 and sufficient RAM")
    for image in (MTX, FF):
        if docker("image", "inspect", "--format", "{{.Id}}", image) == "":
            problems.append("missing pinned image")
    # No host port is published. Capture only port numbers and process counts.
    ports = sorted({line.split()[4].split(":")[-1] for line in
                    cmd("ss", "-H", "-lntu").splitlines()})
    running = docker("ps", "--no-trunc", "--format", "{{.ID}} {{.Names}}").splitlines()
    current = cmd("git", "rev-parse", "HEAD")
    dirty = bool(cmd("git", "status", "--porcelain"))
    if dirty:
        problems.append("uncommitted changes")
    for r in records.values():
        if max(r["bytes"]/8, 9000000/8) * 3800 * 1.1 >= CAP:
            problems.append("source may exceed recording cap")
    free = shutil.disk_usage(root).free
    mem = memory()
    disk, issues = gate(mem["MemAvailable:"], free, sum(r["bytes"] for r in records.values()))
    cpu = [int(v) for v in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
    time.sleep(1)
    after = [int(v) for v in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
    ticks = sum(after)-sum(cpu)
    busy = 100*(1-(sum(after[3:5])-sum(cpu[3:5]))/max(1, ticks))
    return dict(cpu_busy_percent=round(busy, 2), at=time.time(), sha=current, dirty=dirty, kernel=platform.release(),
                docker=info, engine=docker("version", "--format", "{{.Server.Version}}"),
                compose=docker("compose", "version", "--short"),
                ffmpeg=cmd("ffmpeg", "-version").splitlines()[0],
                ram_limit=RAM, margin=MARGIN, memory=mem, cgroups={**host, **limits},
                free=free, required=disk, host_ports=ports, processes=len(list(Path("/proc").glob("[0-9]*"))),
                running=running, problems=problems+issues, cpu=Path("/proc/stat").read_text().splitlines()[0])


def stats(group):
    cpu = kv(group/"cpu.stat")
    events = kv(group/"memory.events")
    try:
        io = (group/"io.stat").read_text().strip()
    except (FileNotFoundError, PermissionError):
        io = None
    return dict(cpu_us=cpu["usage_usec"], throttled_us=cpu.get("throttled_usec", 0),
                ram=int((group/"memory.current").read_text()),
                swap=int((group/"memory.swap.current").read_text()), oom=events["oom"],
                controllers=(group/"cgroup.controllers").read_text().split(), io=io, tasks=int((group/"pids.current").read_text()))

def inventory(ids=None):
    """Read only state metadata, never config, logs or environment."""
    if ids is None:
        ids = docker("ps", "-q", "--no-trunc").split()
    if not ids:
        return {}
    # Listing again captures missing IDs instead of treating them as stopped.
    visible = set(docker("ps", "-aq", "--no-trunc").split())
    present = [ident for ident in ids if ident in visible]
    rows = {}
    if present:
        fmt = "{{.Id}} {{.RestartCount}} {{json .State}}"
        for line in docker("inspect", "--format", fmt, *present).splitlines():
            ident, restarts, raw = line.split(" ", 2)
            state = json.loads(raw)
            events = SYSTEM / ("docker-"+ident+".scope") / "memory.events"
            rows[ident] = dict(status=state["Status"], health=state.get("Health", {}).get("Status"),
                               restarts=int(restarts), started=state["StartedAt"], pid=state["Pid"],
                               oom_killed=state["OOMKilled"],
                               oom=kv(events)["oom"] if state["Running"] else None)
    return rows


def check_inventory(before, current):
    for ident, base in before.items():
        row = current.get(ident)
        require(row is not None, f"existing service missing {ident[:12]}")
        require(base["status"] == "running" and base["health"] in ("healthy", None)
                and not base["oom_killed"], f"existing service not ready {ident[:12]}")
        for key in base:
            require(row[key] == base[key], f"existing service {ident[:12]} changed {key}")


def watch(report, stage):
    before = report["environment_before"]
    current = inventory(before)
    report[stage] = current
    check_inventory(before, current)
    return current
