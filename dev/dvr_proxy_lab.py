#!/usr/bin/env python3
"""Original DVR and the real Proxy branch of PR #14 on one shared time domain.

The proxy module is not part of this branch. Give it an unchanged export of it:

    git archive e1de25d proxy | tar -x -C /tmp/proxy-e1de25d
    python3 -m dev.dvr_proxy_lab --proxy /tmp/proxy-e1de25d --out result.json

A synthetic source is replayed in real time through the recorder (no gateway,
no network), with one source reconnect. Needs ffmpeg/ffprobe with libx264.
"""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
import tempfile
from threading import Thread
import time
import uuid

from dvr import mpegts
from dvr.catalog import Catalog
from dvr.proxy_store import ProxyStore
from dvr.recorder import Channel
from dvr.settings import Settings
from dvr.storage import Storage
from dvr.wire import Record

CHANNEL = "11111111-1111-4111-8111-111111111111"


class ProxyBridge:
    """Recorder observer -> proxy Branch -> ProxyStore. Never blocks the recorder."""

    def __init__(self, root, storage, work):
        self.root, self.storage, self.work = root, storage, work
        self.queue = None
        self.threads, self.report = [], []

    def epoch(self, value):
        self.queue = Queue(256)
        thread = Thread(target=self.run, args=(value, self.queue), daemon=True)
        thread.start()
        self.threads.append(thread)

    def data(self, chunk):
        self.queue.put_nowait(chunk)  # raises when the proxy falls behind

    def end(self, _epoch):
        self.queue.put_nowait(None)

    def run(self, value, queue):
        from proxy.branch import Branch, Profile
        from proxy.timeline import Epoch

        anchor = datetime.fromtimestamp(value["utc_anchor_us"] / 1e6, timezone.utc)
        epoch = Epoch(
            value["session"],
            anchor,
            value["discontinuity"],
            value["original_pts"],
            value["elapsed_us"],
            value["fps"],
        )
        branch = Branch(
            self.work, epoch, Profile(height=144, kbps=300, gop=50, backend="cpu"), True
        )
        catalog = Catalog(self.storage.catalog_path)
        store = ProxyStore(catalog, self.storage)
        results = []

        def consume():
            try:
                metadata, payload = branch.dvr.get(timeout=0.1)
            except Empty:
                return False
            results.append(store.ingest(metadata, payload))
            return True

        while (chunk := queue.get()) is not None:
            branch.offer(chunk)
            consume()
        final = branch.finish()
        while consume():
            pass
        store.finish_epoch(
            value["session"],
            value["discontinuity"],
            final["sequence"],
            final["failure"],
        )
        catalog.close()
        self.report.append(
            {
                "epoch": value,
                "stored": results.count("stored"),
                "dvr_missed": final["dvr_missed"],
                "failure": final["failure"],
                "backend": final["backend"],
            }
        )


def source(path, seconds):
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
         "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000",
         "-map", "0:v", "-map", "1:a", "-map", "2:a", "-t", str(seconds),
         "-c:v", "libx264", "-preset", "ultrafast", "-g", "50", "-keyint_min", "50",
         "-sc_threshold", "0", "-bf", "2", "-c:a", "aac",
         "-output_ts_offset", "1000", "-f", "mpegts", str(path)],
        check=True,
        timeout=120,
    )  # fmt: skip
    return Path(path).read_bytes()


def play(channel, data, seconds, generation, sequence):
    chunks = [data[i : i + 1316] for i in range(0, len(data), 1316)]
    started = time.monotonic()
    for number, chunk in enumerate(chunks):
        delay = started + seconds * number / len(chunks) - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        sequence += 1
        channel.record(Record(generation, sequence, time.time_ns() // 1000, chunk))
        if number % 200 == 0:
            channel.control()
    return sequence


def video_pts(paths):
    """All video PTS of the recorded original segments."""
    found = set()
    for path in paths:
        program, splitter = mpegts.Program(), mpegts.Splitter()
        for packet in splitter.feed(path.read_bytes()):
            pid = mpegts.pid_of(packet)
            if program.is_table(pid):
                program.observe(packet)
            elif pid == program.video_pid and mpegts.payload_start(packet):
                if times := mpegts.pes_times(packet):
                    found.add(times[0])
    return found


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--proxy", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--seconds", type=int, default=30)
    arguments = parser.parse_args()
    sys.path.insert(0, str(Path(arguments.proxy).resolve()))
    with tempfile.TemporaryDirectory(prefix="dvrp", dir="/tmp") as tmp:
        base = Path(tmp)
        settings = Settings(
            root=str(base / "root"),
            channels={CHANNEL: "Court 1"},
            quota_bytes=1 << 30,
            min_free_bytes=0,
        )
        storage = Storage(settings.root, settings.quota_bytes, settings.min_free_bytes)
        catalog = Catalog(storage.catalog_path)
        store = ProxyStore(catalog, storage)
        bridge = ProxyBridge(base, storage, base / "live")
        channel = Channel(CHANNEL, catalog, storage, settings, bridge)
        operation = catalog.request(
            "lab", str(uuid.uuid4()), "start", {"channel_id": CHANNEL}
        )
        session_id = operation["session_id"]
        channel.control()
        data = source(base / "source.ts", arguments.seconds)

        sequence = play(channel, data, arguments.seconds, 1, 0)
        during = {
            "original_state": catalog.session(session_id)["state"],
            "proxy_segments_readable_while_recording": len(store.rows(session_id)),
        }
        first = store.rows(session_id)[0]
        first_map = store.read(first, "map.json")
        short = source(base / "second.ts", 10)
        play(channel, short, 10, 2, sequence)  # the source reconnects
        catalog.request(
            "lab",
            str(uuid.uuid4()),
            "stop",
            {"channel_id": CHANNEL, "session_id": session_id},
        )
        channel.control()
        for thread in bridge.threads:
            thread.join(60)
        catalog.close()

        catalog = Catalog(storage.catalog_path)  # a restarted reader
        store = ProxyStore(catalog, storage)
        directory = storage.session_directory(session_id)
        timelines = catalog.timelines(session_id)
        originals = catalog.segments(session_id)
        frames = missing = 0
        coverage = {}
        per_epoch = {
            t["timeline"]: video_pts(
                [
                    directory / s["name"]
                    for s in originals
                    if s["timeline"] == t["timeline"]
                ]
            )
            for t in timelines
        }
        for row in store.rows(session_id):
            metadata = json.loads(store.read(row, "map.json"))
            store.read(row, "segment.ts")
            for _, original, proxy in metadata["frames"]:
                frames += 1
                missing += original % (1 << 33) not in per_epoch[row["epoch"]]
                status = store.resolve(session_id, row["epoch"], row["seq"], proxy)
                status = status["original"]["status"]
                coverage[status] = coverage.get(status, 0) + 1
        result = {
            "during_recording": during,
            "final_state": catalog.session(session_id)["state"],
            "first_map_unchanged": store.read(store.rows(session_id)[0], "map.json")
            == first_map,
            "first_map_sha256": sha256(first_map).hexdigest(),
            "original": {
                "segments": len(originals),
                "timelines": timelines,
                "video_frames": sum(len(v) for v in per_epoch.values()),
            },
            "proxy": {
                "epochs": sorted(
                    bridge.report, key=lambda r: r["epoch"]["discontinuity"]
                ),
                "segments": len(store.rows(session_id)),
                "mapped_frames": frames,
                "mapped_frames_absent_from_original_dvr": missing,
                "original_coverage": coverage,
                "gaps": store.gaps(session_id),
                "conflicts": len(store.conflicts(session_id)),
            },
        }
        catalog.close()
    Path(arguments.out).write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
