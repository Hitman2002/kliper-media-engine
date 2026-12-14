"""Build conservative, per-channel evidence even after aborts."""
import json

from media import channels
from stability import DURATIONS, observation, verify_evidence


def record(report, row, old):
    rs = row["resources"]
    if "diagnostics" in row:
        report.setdefault("media_samples", []).append(observation(row, old))
    totals = report.setdefault("resources_peak", {})
    limits = report.setdefault("limitations", [])
    for role, item in rs.items():
        if item["io"] is None:
            message = role + ": io.stat unavailable"
            if message not in limits:
                limits.append(message)
    totals["media_ram"] = max(totals.get("media_ram", 0), rs["media"]["ram"])
    totals["media_curve"] = totals.get("media_curve", []) + [[row["seconds"], rs["media"]["ram"]]]
    totals["swap"] = max(totals.get("swap", 0), sum(s["swap"] for s in rs.values()))
    totals["oom"] = sum(s["oom"] for s in rs.values())
    totals["throttled_us"] = sum(s["throttled_us"] for s in rs.values())
    totals["io_available_bytes"] = {
        field: sum(int(part.split("=")[1]) for s in rs.values() if s["io"] is not None
                   for part in s["io"].split() if part.startswith(field+"="))
        for field in ("rbytes", "wbytes")}
    totals["disk_min_free"] = min(totals.get("disk_min_free", row["free"]), row["free"])
    for name in channels():
        roles = ("gw-"+name, "tx-"+name)
        item = report.setdefault("load", {}).setdefault(name, {})
        item["ram_bytes"] = max(item.get("ram_bytes", 0), sum(rs[r]["ram"] for r in roles))
        if old:
            delta = row["seconds"] - old["seconds"]
            cores = sum(rs[r]["cpu_us"]-old["resources"][r]["cpu_us"] for r in roles)/1e6/delta
            item["cpu_cores"] = max(item.get("cpu_cores", 0), cores)


def summarize(root, report):
    from monitor import balance
    final = root/"final-health.json"
    data = json.loads(final.read_text()) if final.exists() else {}
    reasons = [report[k] for k in ("reason", "cleanup_error", "drain_error", "environment_error",
                                    "image_error") if report.get(k)]
    target = DURATIONS.get(report["mode"], 30)
    if report["mode"] in DURATIONS and report["status"] == "PASS":
        try:
            series = report["media_samples"]
            if len(series) != report["samples"] or series[-1]["s"] != report["seconds"]:
                raise ValueError("inconsistent memory evidence")
            report["stability"] = verify_evidence(series, target)
            if not report["stability"].get("stable", True):
                raise ValueError("MediaMTX stability criterion failed")
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            report.update(status="FAIL", reason=str(exc))
            reasons.append(str(exc))
    outcomes = {}
    for n in channels():
        h = data.get(n, {})
        sinks = h.get("sinks", {})
        f, m = sinks.get("file", {}), sinks.get("media", {})
        tr = m.get("transport", {})
        hls = report.get("hls", {}).get(n, {})
        load = report.get("load", {}).get(n, {})
        problem = None
        try:
            if h:
                balance(h, True)
                if (root/n/"out/record.ts").stat().st_size != h["received_bytes"]:
                    problem = "file length mismatch"
        except (ValueError, OSError, KeyError) as exc:
            problem = str(exc)
        duration = min(report["seconds"], hls.get("video_s", 0), hls.get("audio_s", 0))
        proven = (duration >= target and hls.get("verified") and hls.get("segments")
                  and hls.get("video_units") and hls.get("audio_units")
                  and hls.get("audio_status") == hls.get("video_status") == "PASS")
        ok = (report["status"] == "PASS" and h and proven and not problem and not reasons
              and report.get("samples", 0) >= target//5+1 and "cpu_cores" in load
              and report.get("cleanup") == "verified twice"
              and "environment_before" in report and report.get("environment_after") ==
              report["environment_before"])
        failed = problem or any(n in err for err in reasons)
        status = "PASS" if ok else "FAIL" if failed else "NOT VERIFIED"
        reason = problem or "; ".join(reasons) or ("incomplete evidence" if not ok else "")
        outcomes[n] = dict(status=status, reason=reason, seconds=duration, hls=hls, **load,
                           received=h.get("received_bytes"), written=f.get("written_bytes"),
                           accepted=m.get("srt_accepted_bytes"), file_drop=f.get("dropped_bytes"),
                           media_drop=m.get("dropped_bytes"), sender_drop=tr.get("sender_dropped_bytes"),
                           file_unknown=f.get("unknown_bytes"), media_unknown=m.get("unknown_bytes"),
                           source_drop_packets=h.get("srt_transport", {}).get("runtime_session_unrecoverable_drop_packets"))
    report["channels"] = outcomes
    if report["status"] == "PASS" and any(v["status"] != "PASS" for v in outcomes.values()):
        report.update(status="FAIL", reason="incomplete channel evidence")
    return outcomes


def markdown(report):
    rows = ["", "## Channels", "", "CPU and RAM peaks cover sender + gateway. Losses are file / media / sender bytes and source packets.",
            "", "| Channel | Result | RX / File / SRT B | Losses | HLS | Video / audio units | Verified s | Cores | MiB | Reason |",
            "|---|---|---|---|---|---|---:|---:|---:|---|"]
    for n, d in report["channels"].items():
        h = d["hls"]
        def values(keys):
            return " / ".join(str(d[k]) if d[k] is not None else "—" for k in keys.split())
        reason = d["reason"].replace("|", "/").replace("\n", " ")
        ram = f"{d['ram_bytes']/2**20:.1f}" if "ram_bytes" in d else "—"
        cpu = f"{d['cpu_cores']:.3f}" if "cpu_cores" in d else "—"
        status = "verified" if h.get("verified") else "NOT VERIFIED"
        audio = h.get("audio_status", "NOT VERIFIED")
        video = h.get("video_status", "NOT VERIFIED")
        rows.append(f"| {n} | {d['status']} | {values('received written accepted')} | "
                    f"{values('file_drop media_drop sender_drop source_drop_packets')} | "
                    f"{status} ({h.get('segments',0)}) V {video} A {audio} | {h.get('video_units','—')} / "
                    f"{h.get('audio_units','—')} | {d['seconds']:.2f} | {cpu} | {ram} | {reason} |")
    rows += ["", "## Measurement limits", *report.get("limitations", ["No optional gaps observed"])]
    for k in ("environment_before", "environment_after", "resources_peak"):
        info = {a: b for a,b in report.get(k, {}).items() if a != "media_curve"}
        rows += ["", "## "+k, "```json", json.dumps(info, indent=2), "```"]
    if "media_samples" in report:
        rows += ["", "## MediaMTX", json.dumps(report.get("stability", {})),
                 "", "| s | MiB | Anon MiB | File MiB | CPU cores | Segments |",
                 "|---:|---:|---:|---:|---:|---:|"]
        for p in report["media_samples"]:
            rows.append(f"| {p['s']:.2f} | {p['bytes']/2**20:.1f} | {p['anon']/2**20:.1f} | "
                        f"{p['file']/2**20:.1f} | {p.get('cores','—')} | {p['segments']} |")
    return rows
