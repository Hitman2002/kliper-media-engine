"""Keep five-second snapshots independent from HLS processing."""
from concurrent.futures import ThreadPoolExecutor
import json
import shutil
import time

from results import record
from resources import kv
from stability import check_diagnostics, check_peak, diagnostics
from resources import watch
from media import HLS, channels, file_probe, require
from project import save
from resources import CAP, MARGIN, RAM, SYSTEM, memory, self_group, stats

PENDING = ("queue_occupancy_bytes", "in_flight_bytes", "unobserved_bytes")


def balance(h, final=False):
    rx = h["received_bytes"]
    src = h["srt_transport"]
    require(h["continuity_ok"] and src["connection_index"] == 1 and
            not src["runtime_session_unrecoverable_drop_packets"], "SRT loss or reconnect")
    tr = h["sinks"]["media"]["transport"]
    require(not any(tr[k] for k in ("sender_drop_events", "sender_dropped_bytes",
                                    "incomplete_closes", "unconfirmed_packets")), "transport loss")
    if final:
        require(tr["confirmed_closes"] > 0, "unconfirmed Media close")
    else:
        require(h["overall_ready"] and h["state"] == "Connected", "gateway not ready")
    for name, result in (("file", "written_bytes"), ("media", "srt_accepted_bytes")):
        sink = h["sinks"][name]
        total = sink[result] + sum(sink[k] for k in (*PENDING, "dropped_bytes", "unknown_bytes"))
        require(rx > 0 and total == rx, f"{name} accounting {total} != {rx}")
        require(not (sink["dropped_bytes"] or sink["unknown_bytes"] or sink["errors"]),
                f"{name} loss/error")
        if final:
            require(sink[result] == rx, f"{name} not drained")
        else:
            require(sink["process_alive"] and not sink["stalled"], f"{name} stalled")
    require(h["sinks"]["file"]["written_bytes"] < CAP, "recording cap")


def health(p, n):
    return json.loads((p.root/n/"out/health.json").read_text())


def drained(p):
    for n in channels():
        h = health(p, n)
        if h["state"] != "Listening" or any(s[k] for s in h["sinks"].values() for k in PENDING):
            return False
    return True


def guard_media(p, report):
    group = SYSTEM/("docker-"+p.ids["media"]+".scope")
    current = int((group/"memory.current").read_text())
    peak = int((group/"memory.peak").read_text())
    report["media_guard_peak_bytes"] = max(peak, report.get("media_guard_peak_bytes", 0))
    check_peak(current, peak)


def finish(p, check, report=None):
    p.stop("tx-")
    deadline = time.monotonic()+12
    while time.monotonic() < deadline:
        if drained(p):
            break
        time.sleep(.25)
    p.stop("gw-")
    failure = None
    if check and report is not None:
        try:
            guard_media(p, report)
        except (ValueError, OSError) as exc:
            failure = exc
    p.stop("media")
    final = {n: health(p, n) for n in channels()}
    save(p.root/"final-health.json", final)
    if failure is not None:
        raise failure
    if check:
        require(all(h["srt_transport"]["connection_index"] == 1 for h in final.values()),
                "unexpected final source count")
        for r, item in p.inspect(p.containers()).items():
            state = item["State"]
            require(not state["OOMKilled"] and not item["RestartCount"], r+" OOM/restart")
            if r.startswith("gw-"):
                require(state["ExitCode"] == 0, r+" failed on shutdown")
        for n, h in final.items():
            balance(h, True)
            require((p.root/n/"out/record.ts").stat().st_size == h["received_bytes"],
                    n+" file length mismatch")


def sample(p):
    resources = {"observer": stats(self_group())}
    for r, row in p.inspect(p.containers()).items():
        state = row["State"]
        require(state["Running"] and not state["OOMKilled"] and not row["RestartCount"],
                r+" stopped/OOM/restart")
        require(state.get("Health", {}).get("Status") != "unhealthy", r+" unhealthy")
        group = SYSTEM/("docker-"+row["Id"]+".scope")
        resources[r] = dict(stats(group), pid=state["Pid"], restarts=row["RestartCount"],
                            started=state["StartedAt"])
        if r == "media" and getattr(p, "observer", None):
            memory_stats = kv(group/"memory.stat")
            resources[r].update(anon=memory_stats["anon"], file=memory_stats["file"],
                                peak=int((group/"memory.peak").read_text()))
    return dict(epoch=time.time(), free=shutil.disk_usage(p.root).free, memory=memory(),
                resources=resources, ram=sum(x["ram"] for x in resources.values()),
                cpu_us=sum(x["cpu_us"] for x in resources.values()),
                channels={n: health(p, n) for n in channels()})


def validate(row, previous, stale):
    require(row["memory"]["MemAvailable:"] >= MARGIN and row["ram"] <= RAM,
            "RAM margin or cap")
    require(row["free"] > MARGIN + sum(CAP - h["sinks"]["file"]["written_bytes"]
                                        for h in row["channels"].values()), "disk headroom")
    for r, stats_row in row["resources"].items():
        require(not stats_row["oom"], r+" OOM")
        if previous and r != "observer":
            require(stats_row["pid"] == previous["resources"][r]["pid"], r+" PID changed")
    for n, h in row["channels"].items():
        try:
            balance(h)
            old = row["epoch"]-h["heartbeat_epoch"] > 3
            unknown = any(v["unobserved_bytes"] for v in h["sinks"].values())
            stale[n] = stale.get(n, 0)+1 if old or unknown else 0
            require(stale[n] < 3, "stale health/unobserved")
            if previous and not old:
                before = previous["channels"][n]
                require(h["received_bytes"] > before["received_bytes"] and
                        h["sinks"]["file"]["written_bytes"] > before["sinks"]["file"]["written_bytes"],
                        "no progress")
        except ValueError as exc:
            raise ValueError(f"{n}: {exc}") from exc


def monitor(p, catalog, seconds, report, abort):
    nets = p.inspect(["media"])["media"]["NetworkSettings"]["Networks"]
    ip = next(v["IPAddress"] for v in nets.values() if v["NetworkID"] == p.ids["net"])
    require(ip and len(nets) == 1, "unexpected media endpoint")
    p.media_ip = ip
    probes = {n: HLS(ip, n, catalog) for n in channels()}
    save(p.root/"urls.json", {n: f"http://{ip}:8888/{n}/index.m3u8" for n in probes})
    baseline = {}
    try:
        measure(p, catalog, seconds, report, abort, probes, baseline)
    finally:
        # Capture partial HLS evidence on every failure path.
        report["hls"] = {}
        for n, probe in probes.items():
            v, a = probe.timeline.covered()
            bv, ba = baseline.get(n, (v, a))
            report["hls"][n] = dict(segments=probe.count, redirects=probe.redirects,
                                     audio_status="PASS" if a-ba >= seconds and report.get("hls_complete") else "NOT VERIFIED",
                                     video_status="PASS" if v-bv >= seconds and report.get("hls_complete") else "NOT VERIFIED",
                                     video_units=probe.timeline.total[0], audio_units=probe.timeline.total[1],
                                     video_s=v-bv, audio_s=a-ba,
                                     verified=report.get("hls_complete", False)
                                     and min(v-bv, a-ba) >= seconds)


def measure(p, catalog, seconds, report, abort, probes, baseline):
    stale, tasks, files, errors = {}, {}, {}, {}
    watched = 0
    previous = None
    boundary = {}
    diagnostic_errors = 0
    with ThreadPoolExecutor(max_workers=4) as pool, (p.root/"metrics.jsonl").open("w") as log:
        deadline = time.monotonic()+70
        while True:
            abort()
            guard_media(p, report)
            if time.monotonic()-watched >= 2:
                watch(report, "environment_latest")
                watched = time.monotonic()
            require(time.monotonic() < deadline, f"warm-up timeout: {errors}")
            if all(health(p, n)["received_bytes"] > 3_000_000 for n in probes):
                def ready(h):
                    try:
                        h.update()
                        return True
                    except OSError as exc:
                        errors[h.name] = str(exc)
                        if h.count:
                            raise
                        return False
                if all(list(pool.map(ready, probes.values()))):
                    break
            time.sleep(.5)
        baseline.update({n: h.timeline.covered() for n,h in probes.items()})
        start = tick = time.monotonic()
        while True:
            now = time.monotonic()
            abort()
            guard_media(p, report)
            for n, probe in probes.items():
                if n not in tasks or tasks[n].done():
                    if n in tasks:
                        try:
                            tasks[n].result()
                        except Exception as exc:
                            raise ValueError(f"{n}: {exc}") from exc
                    tasks[n] = pool.submit(probe.update)
                require(now-probe.updated < 9, n+" no HLS progress")
            if now >= tick:
                require(now-tick < 1, "sampling deadline missed")
                environment = watch(report, "environment_latest")
                row = sample(p)
                row["existing_services"] = environment
                row["seconds"] = now-start
                row["diagnostics"] = diagnostics(p.media_ip, p.observer)
                row["hls"] = {n: dict(seq=h.last, count=h.count, end_pts=h.end,
                                      verified_video=h.timeline.total[0], verified_audio=h.timeline.total[1],
                                      coverage=h.timeline.covered(), age=time.monotonic()-h.updated)
                              for n, h in probes.items()}
                if previous:
                    row["cpu_cores"] = (row["cpu_us"]-previous["cpu_us"])/1e6/(
                        row["seconds"]-previous["seconds"])
                log.write(json.dumps(row)+"\n")
                log.flush()
                record(report, row, previous)
                validate(row, previous, stale)
                media = row["resources"]["media"]
                check_peak(media["ram"], media["peak"])
                diagnostic_errors = (0 if check_diagnostics(row["diagnostics"])
                                     else diagnostic_errors + 1)
                require(diagnostic_errors < 3, "HLS / heap diagnostics NOT VERIFIED for three samples")
                report["samples"] += 1
                report["peak_bytes"] = max(report["peak_bytes"], row["ram"])
                report["peak_cores"] = max(report["peak_cores"], row.get("cpu_cores", 0))
                report["seconds"] = row["seconds"]
                for n in probes:
                    if n in files:
                        require(files[n].done(), n+" file probe late")
                        files[n].result()
                    files[n] = pool.submit(file_probe, p.root/n/"out/record.ts", catalog, n)
                previous = row
                tick += 5
                require(now-start < seconds+16, "HLS did not cover common interval")
                # Commit the interval only after the following segment proves
                # continuity across the last required AAC batch boundary.
                if now-start >= seconds:
                    for n, h in probes.items():
                        if min(x-y for x,y in zip(h.timeline.covered(), baseline[n])) >= seconds:
                            boundary.setdefault(n, h.count)
                    if all(n in boundary and h.count > boundary[n] for n,h in probes.items()):
                        break
            time.sleep(.25)
        for n in probes:
            try:
                tasks[n].result()
                files[n].result()
            except Exception as exc:
                raise ValueError(f"{n}: {exc}") from exc
        report["segments"] = {n: h.count for n, h in probes.items()}
        require(all(h.count >= seconds//3 and time.monotonic()-h.updated < 8
                    for h in probes.values()), "insufficient HLS coverage")
        report["hls_complete"] = True
