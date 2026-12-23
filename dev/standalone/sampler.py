"""Resource sampling for the lab: containers through `docker stats`, host processes through /proc.

One sample per interval, appended as JSON lines so a crash keeps what was measured. CPU is percent of
one core (100 = one full core). Memory is resident bytes (containers: working set from the daemon).
"""

import json
import os
from pathlib import Path
import subprocess
import threading
import time

TICKS = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")


def to_bytes(text):
    units = {"B": 1, "KiB": 1 << 10, "MiB": 1 << 20, "GiB": 1 << 30, "kB": 1000, "MB": 10**6, "GB": 10**9}
    number = "".join(c for c in text.split("/")[0].strip() if c in "0123456789.")
    unit = text.split("/")[0].strip()[len(number):].strip()
    return int(float(number) * units.get(unit, 1))


def parse_docker_stats(lines):
    """`docker stats --no-stream --format '{{json .}}'` lines -> {name: {cpu_percent, memory_bytes}}."""
    found = {}
    for line in lines:
        if not line.strip():
            continue
        item = json.loads(line)
        found[item["Name"]] = {"cpu_percent": float(item["CPUPerc"].rstrip("%")),
                               "memory_bytes": to_bytes(item["MemUsage"])}
    return found


def process_times(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / TICKS, int(fields[21]) * PAGE


class Sampler(threading.Thread):
    def __init__(self, path, containers, processes, interval=5.0):
        super().__init__(daemon=True)
        self.path, self.containers, self.processes, self.interval = Path(path), list(containers), dict(processes), interval
        self.stop_event = threading.Event()
        self.last = {}

    def sample(self):
        now = time.time()
        row = {"t": now, "containers": {}, "processes": {}}
        if self.containers:
            result = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{json .}}", *self.containers],
                                    capture_output=True, text=True, timeout=30)
            row["containers"] = parse_docker_stats(result.stdout.splitlines())
        for name, pid in self.processes.items():
            try:
                cpu_seconds, rss = process_times(pid)
            except (OSError, IndexError, ValueError):
                continue
            before = self.last.get(name)
            percent = 0.0 if before is None else max(0.0, (cpu_seconds - before[1]) / (now - before[0]) * 100)
            self.last[name] = (now, cpu_seconds)
            row["processes"][name] = {"cpu_percent": round(percent, 1), "memory_bytes": rss}
        return row

    def run(self):
        with self.path.open("a") as out:
            while not self.stop_event.is_set():
                try:
                    out.write(json.dumps(self.sample()) + "\n")
                    out.flush()
                except (subprocess.SubprocessError, OSError, ValueError):
                    pass
                self.stop_event.wait(self.interval)

    def stop(self):
        self.stop_event.set()
        self.join(10)


def series(path, kind, name):
    """Samples of one container or process from a JSON-lines file."""
    result = []
    for line in Path(path).read_text().splitlines():
        row = json.loads(line)
        if name in row[kind]:
            result.append(row[kind][name])
    return result
