"""Ten concurrent, local DVR/Proxy media paths; no gateway/network deployment."""
import argparse
import json
import multiprocessing as mp
import os
from pathlib import Path
from queue import Empty, Full, Queue
import resource
import signal
from threading import Event, Thread
import time
import traceback
import uuid

from dev.qa_media.validate import decode, digest
from dev.qa_proxy import profile
from dev.qa2_media import (CLOCK, FRAME_TICKS, FPS, actual_packets, generate_inputs,
                           join_segments, picture, segment_pts, validate_input, validate_map)
from dev.soak.media import require
from dvr.catalog import Catalog
from dvr.feed_journal import evidence as feed_evidence
from dvr.playlist import render_proxy
from dvr.proxy_store import ProxyStore, negotiate
from dvr.recorder import Channel
from dvr.settings import Settings
from dvr.storage import Storage
from dvr.wire import Record
from proxy.contract import offer_contract, open_request, running_message
from proxy.coordinator import Generation
from proxy.timeline import RecorderEpoch

GAP_SECONDS = 5.5
CHUNK = 1316


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


class Observer:
    """Bounded local handoff from actual recorder callbacks to a v2 Proxy worker."""

    def __init__(self, storage, root):
        self.storage = storage
        self.root = root
        self.active = None
        self.threads = []
        self.reports = []

    def epoch(self, announcement):
        require(self.active is None, "observer received overlapping epoch")
        queue, ended = Queue(256), Event()
        report = {"announcement": announcement, "announced_monotonic": time.monotonic(), "acks": []}
        self.reports.append(report)
        self.active = queue, ended, report
        thread = Thread(target=self.process, args=(announcement, queue, ended, report), daemon=True)
        self.threads.append(thread)
        thread.start()
        return True

    def data(self, data):
        if self.active is None:
            return False
        queue, _, report = self.active
        if report.get("error"):
            return False
        try:
            queue.put_nowait(data)
        except Full:
            return False
        return True

    def end(self, timeline):
        if self.active is not None:
            _, ended, report = self.active
            require(report["announcement"]["original_timeline_id"] == timeline, "observer end identity")
            ended.set()
            self.active = None
        return True

    def close(self):
        if self.active is not None:
            self.active[1].set()
            self.active = None
        for thread in self.threads:
            thread.join(60)
            require(not thread.is_alive(), "QA-2 observer drain timeout")

    def process(self, event, queue, ended, report):
        cat = generation = None
        try:
            cat = Catalog(self.storage.catalog_path)
            store = ProxyStore(cat, self.storage)
            chosen = profile("source")
            opened = store.handle(open_request(event, chosen, "qa2-local", negotiate(offer_contract())))
            epoch = RecorderEpoch.from_observer(event, opened["proxy_generation"], event["start_original_pts"])
            generation = Generation(epoch)
            require(generation.start(self.root, chosen)["state"] == "RUNNING", "QA-2 Proxy start")
            store.handle(running_message(epoch, chosen))

            def consume():
                while packet := generation.outbox.poll():
                    key, raw, payload = packet
                    require(key["ts_sha256"] == digest(payload) and key["content_sha256"] == digest(raw),
                            "QA-2 delivery hash")
                    ack = store.ingest_ack(raw, payload)
                    require(generation.outbox.ack(ack), "QA-2 durable ACK mismatch")
                    report["acks"].append(ack)

            while not ended.is_set() or not queue.empty():
                try:
                    data = queue.get(timeout=0.05)
                except Empty:
                    consume()
                    continue
                require(generation.offer(data), "QA-2 Proxy refused observer chunk")
                consume()
            status = generation.branch.finish()
            require(not status["failure"] and status["exit"] == 0, f"QA-2 Proxy status {status}")
            consume()
            final = generation.finish(0)
            report["final"] = final
            report["catalog_final"] = store.handle(final)
            require(final["state"] == "COMPLETED" and not final["losses"] and final["dropped"] == 0,
                    "QA-2 Proxy completion/losses")
        except Exception:
            report["error"] = traceback.format_exc()
            if generation is not None and generation.final is None:
                report["failed_final"] = generation.finish(0)
        finally:
            if cat is not None:
                cat.close()


def worker(root, settings, channel_id, session_id, source, barrier):
    """One OS process per recorder, respecting the Proxy process-local slot limit."""
    os.setsid()
    out = root / "workers" / (source["channel"] + ".json")
    storage = Storage(settings.root, settings.quota_bytes, settings.min_free_bytes)
    cat = Catalog(storage.catalog_path)
    observer = Observer(storage, root / "live")
    channel = Channel(channel_id, cat, storage, settings, observer)
    report = {"channel": source["channel"], "channel_id": channel_id, "session": session_id,
              "epochs": [], "source_bytes": 0}
    sequence = 0
    try:
        channel.control()
        channel.feed_wait()
        barrier.wait(timeout=60)
        for index, spec in enumerate(source["epochs"]):
            if index:
                idle_begin = time.monotonic()
                while time.monotonic()-idle_begin < GAP_SECONDS:
                    channel.control()
                    time.sleep(0.1)
                channel.control()
                report["interrupt_seconds"] = time.monotonic()-idle_begin
                require(cat.session(session_id)["state"] != "completed", "QA-2 interruption ended session")
            data = (root / "input" / spec["file"]).read_bytes()
            require(len(data)%188 == 0, "QA-2 source TS alignment")
            duration = spec["video"]["frame_count"] / FPS
            chunks = (len(data)+CHUNK-1)//CHUNK
            started = time.monotonic()
            for number, start in enumerate(range(0,len(data),CHUNK)):
                wait = started + duration*number/chunks - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                channel.record(Record(index+1, sequence, time.time_ns()//1000, data[start:start+CHUNK]))
                sequence += 1
                if number%200 == 0:
                    channel.control()
            wait = started+duration-time.monotonic()
            if wait > 0:
                time.sleep(wait)
            report["epochs"].append({"timeline": index, "started": started, "ended": time.monotonic(),
                                     "bytes": len(data), "frames": spec["video"]["frame_count"]})
            report["source_bytes"] += len(data)
        cat.request("qa2", str(uuid.uuid4()), "stop", {"channel_id":channel_id,"session_id":session_id})
        channel.control()
        observer.close()
        report["recorder"] = channel.stats
        report["observer"] = observer.reports
        require(all("error" not in e for e in observer.reports), "QA-2 observer error")
        report["status"] = "completed"
    except Exception:
        report["status"] = "failed"
        report["error"] = traceback.format_exc()
    finally:
        try:
            channel.shutdown()
            observer.close()
        except Exception:
            report["cleanup_error"] = traceback.format_exc()
            report["status"] = "failed"
        report["recorder"] = channel.stats
        report["observer"] = observer.reports
        cat.close()
        own, children = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
        report["cpu_seconds"] = own.ru_utime+own.ru_stime+children.ru_utime+children.ru_stime
        report["worker_maxrss_kib"] = own.ru_maxrss
        report["child_maxrss_kib"] = children.ru_maxrss
        write_json(out, report)


def process_tree(pid):
    """Read only this harness's process tree, including children of worker threads."""
    pending, seen = [pid], set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        try:
            for task in (Path("/proc")/str(current)/"task").iterdir():
                try:
                    pending.extend(int(p) for p in (task/"children").read_text().split())
                except (FileNotFoundError, ProcessLookupError):
                    pass
        except (FileNotFoundError, ProcessLookupError):
            pass
    return seen


def rss_bytes(pid):
    total = 0
    for entry in process_tree(pid):
        try:
            fields = (Path("/proc")/str(entry)/"stat").read_text().rsplit(") ",1)[1].split()
            total += int(fields[21])*os.sysconf("SC_PAGE_SIZE")
        except (FileNotFoundError, ProcessLookupError):
            pass
    return total


def run_workers(root, settings, jobs):
    context = mp.get_context("spawn")
    barrier = context.Barrier(len(jobs)+1)
    processes = [context.Process(target=worker, args=(root,settings,cid,sid,spec,barrier))
                 for cid,sid,spec in jobs]
    samples = []
    started = time.monotonic()
    try:
        for process in processes:
            process.start()
        barrier.wait(timeout=60)
        started = time.monotonic()
        while any(p.is_alive() for p in processes):
            require(time.monotonic()-started < 180, "QA-2 worker deadline")
            sizes = [rss_bytes(p.pid) if p.is_alive() else 0 for p in processes]
            samples.append({"elapsed_seconds": time.monotonic()-started, "rss_bytes": sizes,
                            "total_rss_bytes": sum(sizes), "active_workers": sum(p.is_alive() for p in processes)})
            time.sleep(0.25)
    finally:
        for process in processes:
            if process.pid is None:
                continue
            if process.is_alive():
                # This worker created its own process group; do not signal unrelated processes.
                try:
                    if os.getpgid(process.pid) == process.pid:
                        os.killpg(process.pid, signal.SIGTERM)
                    else:
                        process.terminate()
                except ProcessLookupError:
                    pass
            process.join(5)
            if process.is_alive():
                process.kill()
                process.join()
    return samples, time.monotonic()-started, [p.exitcode for p in processes]


def playlist_names(path):
    lines = path.read_text().splitlines()
    return lines, [line for line in lines if line and not line.startswith("#")]


def validate_channel(root, catalog, storage, source, worker_report):
    """Check actual durable Originals, v2 pairs and rolling Live windows independently."""
    sid = worker_report["session"]
    store = ProxyStore(catalog, storage)
    session = catalog.session(sid)
    require(session["channel_id"] == worker_report["channel_id"] and session["state"] == "completed"
            and session["health"] == "ok", "QA-2 recorder session state")
    require(session["feed_expected"] == 1 and session["feed_closed"] == 1, "QA-2 feed journal closure")
    stats = worker_report["recorder"]
    require(stats["gaps"] == stats["lost_messages"] == 0 and stats["bytes"] == worker_report["source_bytes"],
            "QA-2 input record loss")
    require(worker_report["interrupt_seconds"] >= 5, "QA-2 interruption duration")
    events = catalog.events(sid)
    require({"signal_lost","source_reconnect"} <= {e["reason"] for e in events}, "QA-2 signal/reconnect events")
    require(not catalog.all("SELECT * FROM proxy_feed_events WHERE session_id=? AND kind=?",sid,"unconfirmed"),
            "QA-2 recorder observer loss")
    timelines = catalog.timelines(sid)
    generations = store.generations(sid)
    require([t["timeline"] for t in timelines] == [0,1] and
            [g["original_timeline"] for g in generations] == [0,1], "QA-2 recovery timelines/generations")
    require(all(g["state"] == "COMPLETED" and g["confirmed_end"] for g in generations), "QA-2 stored generation state")
    originals, proxies = catalog.segments(sid), store.rows(sid)
    require([r["seq"] for r in originals] == list(range(len(originals))), "QA-2 original sequence continuity")
    directory = storage.session_directory(sid)
    feed = feed_evidence(session, directory)
    require(feed["reliability"] == "complete" and not feed["ranges"], "QA-2 feed journal loss")
    require(not store.losses(sid) and not store.drops(sid) and not store.gaps(sid), "QA-2 stored Proxy losses")
    lines, names = playlist_names(directory/"index.m3u8")
    require(names == [r["name"] for r in originals] and "#EXT-X-ENDLIST" in lines and
            lines.count("#EXT-X-DISCONTINUITY") == 1 and "#EXT-X-GAP" not in lines, "QA-2 Original EVENT playlist")
    saved = root / "verification" / source["channel"]
    saved.mkdir(parents=True)
    archived = render_proxy(proxies, 8, True)
    (saved/"proxy-dvr.m3u8").write_text(archived)
    require(archived.count("#EXT-X-DISCONTINUITY") == 1 and "#EXT-X-GAP" not in archived,
            "QA-2 Proxy DVR continuity")
    results = []
    for n, (spec, timeline, generation) in enumerate(zip(source["epochs"],timelines,generations)):
        count = spec["video"]["frame_count"]
        expected_segments = (count+49)//50
        require(timeline["anchor_pts"] == spec["video"]["pts"][0] and timeline["fps"] == "25/1", "QA-2 DVR timeline anchor")
        original_rows = [r for r in originals if r["timeline"] == n]
        proxy_rows = [r for r in proxies if r["epoch"] == generation["generation"]]
        require(len(original_rows) == len(proxy_rows) == expected_segments, "QA-2 missing durable segments")
        original_paths, proxy_paths = [], []
        offset = None
        for seq,(original_row,proxy_row) in enumerate(zip(original_rows,proxy_rows)):
            orig = directory/original_row["name"]
            require(orig.stat().st_size == original_row["bytes"] and digest(orig.read_bytes()) == original_row["sha256"],
                    "QA-2 Original catalog hash")
            pts = spec["video"]["pts"][seq*50:(seq+1)*50]
            require(segment_pts(orig) == pts and original_row["pts_start"] == pts[0],"QA-2 Original segment PTS")
            require(round(original_row["duration"]*CLOCK) == len(pts)*FRAME_TICKS,"QA-2 Original segment duration")
            require(proxy_row["seq"] == seq and store.status(proxy_row) == "READY", "QA-2 Proxy durable readiness/sequence")
            pair = store.pair_directory(sid, proxy_row["epoch"], seq)
            media, meta = pair/"segment.ts", json.loads((pair/"map.json").read_text())
            physical_pts = segment_pts(media)
            if offset is None:
                offset = physical_pts[0]-pts[0]
            validate_map(meta, media, spec, sid, timeline, generation["generation"], seq, pts, offset)
            original_paths.append(orig)
            proxy_paths.append(media)
        live = root/"live"/sid/str(generation["generation"])/"index.m3u8"
        lines,names = playlist_names(live)
        first = max(0,expected_segments-5)
        require(names == [f"{i:09d}.ts" for i in range(first, expected_segments)]
                and f"#EXT-X-MEDIA-SEQUENCE:{first}" in lines and "#EXT-X-ENDLIST" in lines,
                "QA-2 rolling Proxy Live playlist")
        source_path = root/"input"/spec["file"]
        reference = validate_input(source_path, spec)
        original = join_segments(original_paths,saved/f"{n}-original.ts")
        proxy = join_segments(proxy_paths,saved/f"{n}-proxy.ts")
        original_packets, proxy_packets = actual_packets(original,spec), actual_packets(proxy,spec,offset)
        require(original_packets["audio_payload_hashes"] == proxy_packets["audio_payload_hashes"] ==
                reference["packets"]["audio_payload_hashes"], "QA-2 AAC copy payload continuity")
        orig_raw = decode(original,"0:v:0",["-pix_fmt","yuv420p","-fps_mode","passthrough","-f","rawvideo"])
        require(digest(orig_raw) == reference["picture"]["decoded_sha256"], "QA-2 Original video copy")
        proxy_picture = picture(proxy,spec)
        for index,track in enumerate(reference["audio"]):
            for candidate in (original,proxy):
                pcm = decode(candidate,f"0:a:{index}",["-c:a","pcm_s16le","-f","s16le"])
                require(digest(pcm) == track["decoded_sha256"], f"QA-2 decoded audio track {index} copy")
        results.append({"timeline":n,"frames":count,"original_segments":len(original_rows),"proxy_segments":len(proxy_rows),
                        "live_window":names,"live_media_sequence":first,"mux_offset_ticks":offset,
                        "audio_pts_per_track":[len(t["pts"]) for t in spec["audio"]],"audio_tracks":2,
                        "source_sha256":reference["sha256"],"source_picture":reference["picture"],
                        "proxy_picture":proxy_picture,"original_bytes":sum(r["bytes"] for r in original_rows),
                        "proxy_bytes":sum(p.stat().st_size for p in proxy_paths),"video_pts":len(original_packets["video_pts"]),
                        "audio_min_tone_fraction":min(min(t["tone_energy_fractions"]) for t in reference["audio"])})
    require(timelines[1]["anchor_utc_us"] > timelines[0]["anchor_utc_us"] + 12800000,
            "QA-2 planned discontinuity UTC gap")
    return {"epochs":results,"events":events,"timelines":timelines,"generations":generations,"feed_evidence":feed}


def run(root):
    root.mkdir(parents=True,exist_ok=False)
    (root/"workers").mkdir()
    (root/"verification").mkdir()
    specs = generate_inputs(root/"input")
    channels = {str(uuid.uuid5(uuid.NAMESPACE_URL, f"qa2-local-{s['channel']}")):s["channel"] for s in specs}
    settings = Settings(root=str(root/"dvr"),channels=channels,quota_bytes=1<<30,min_free_bytes=0)
    storage = Storage(settings.root, settings.quota_bytes, settings.min_free_bytes)
    catalog = Catalog(storage.catalog_path)
    # Provision the shared schema before concurrent workers open it.
    ProxyStore(catalog, storage)
    jobs = [(cid,catalog.request("qa2",str(uuid.uuid4()),"start",{"channel_id":cid})["session_id"],spec)
            for cid,spec in zip(channels,specs)]
    catalog.close()
    samples,elapsed,exitcodes = run_workers(root,settings,jobs)
    write_json(root/"resource-samples.json",samples)
    catalog = Catalog(storage.catalog_path)
    reports = []
    for cid,sid,source in jobs:
        path = root/"workers"/(source["channel"]+".json")
        report = json.loads(path.read_text()) if path.is_file() else {"channel":source["channel"],"status":"missing_worker"}
        if report["status"] == "completed":
            try:
                report["verification"] = validate_channel(root,catalog,storage,source,report)
            except Exception:
                report["status"] = "verification_failed"
                report["verification_error"] = traceback.format_exc()
        reports.append(report)
    catalog.close()
    started = [r["epochs"][0]["started"] for r in reports if r.get("epochs")]
    ended = [r["epochs"][0]["ended"] for r in reports if r.get("epochs")]
    overlap = min(ended)-max(started) if len(started)==len(jobs) else 0
    result = {"status":"PASS" if all(r["status"]=="completed" for r in reports) and all(x==0 for x in exitcodes) and overlap>=10 else "FAIL",
              "channels":reports,"worker_exit_codes":exitcodes,"measurement_elapsed_seconds":elapsed,
              "common_steady_seconds":overlap,"peak_concurrent_workers":max(s["active_workers"] for s in samples),
              "peak_total_rss_bytes":max(s["total_rss_bytes"] for s in samples),
              "cpu_seconds":sum(r.get("cpu_seconds",0) for r in reports)}
    result["mean_cpu_cores"] = result["cpu_seconds"]/elapsed
    for report in reports:
        if "verification" in report:
            epochs = report["verification"]["epochs"]
            duration = sum(e["frames"] for e in epochs)/FPS
            report["input_bitrate_bps"] = round(report["source_bytes"]*8/duration)
            report["original_bitrate_bps"] = round(sum(e["original_bytes"] for e in epochs)*8/duration)
            report["proxy_bitrate_bps"] = round(sum(e["proxy_bytes"] for e in epochs)*8/duration)
    write_json(root/"report.json",result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    result = run(args.out)
    print(result["status"], args.out/"report.json")
    raise SystemExit(0 if result["status"]=="PASS" else 1)
