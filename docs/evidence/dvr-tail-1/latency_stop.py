#!/usr/bin/env python3
"""DVR-TAIL-1.1: Stop latency with a realistically paced source and the production control cadence.

    PYTHONPATH=. python3 docs/evidence/dvr-tail-1/latency_stop.py [N] [SECONDS]

A generated 1280x720 stream (H.264 + two AAC) is fed to the real recorder at its own bit rate (records of 1316 B
at their real-time schedule); the control loop ticks every 200 ms as ``serve`` does. At a random moment a Stop is
requested through the API. Latency = from the request to the session ended. ``continue``: the source goes on;
``gone``: it stops at the request; ``old``: the Stop path of before DVR-TAIL-1.1 (end at once, not sealed) for
comparison. Wall-clock measurements on this machine, not limits."""

import json
import random
import sys
import tempfile
import time
import uuid
from pathlib import Path

from dvr import segmenter
from dvr.catalog import now_us
from dvr.tests.tailrig import AUTH, CHANNEL, rig
from dvr.tests.test_dvr import make_ts
from dvr.wire import Record


def one(data, rate, start_after, mode):
    with rig() as (config, api, storage, catalog, channel):
        sid = api.post(
            f"/api/v1/channels/{CHANNEL}/recording/start",
            json={},
            headers={**AUTH, "Idempotency-Key": str(uuid.uuid4())},
        ).json()["session_id"]
        channel.control()
        channel.feed_wait()
        t0 = time.monotonic()
        next_tick = t0 + 0.2
        requested = None
        index = 0
        records = len(data) // 1316
        while True:
            now = time.monotonic()
            if requested is None and now - t0 >= start_after:
                api.post(
                    f"/api/v1/channels/{CHANNEL}/recording/stop",
                    json={"session_id": sid},
                    headers={**AUTH, "Idempotency-Key": str(uuid.uuid4())},
                )
                requested = time.monotonic()
            due = int((now - t0) * rate / 1316)
            feeding = not (requested is not None and mode == "gone")
            while feeding and index < min(due, records):
                channel.record(
                    Record(0, index, now_us(), data[index * 1316 : (index + 1) * 1316])
                )
                index += 1
            if now >= next_tick:
                next_tick += 0.2
                channel.control()
                if requested is not None and catalog.session(sid)["state"] in (
                    "completed",
                    "failed",
                ):
                    return time.monotonic() - requested
            time.sleep(0.002)
            if requested is not None and now - requested > 8:
                return None


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    seconds = int(sys.argv[2]) if len(sys.argv) > 2 else 14
    with tempfile.TemporaryDirectory() as media:
        data = make_ts(Path(media) / "a.ts", seconds=seconds, audio=2, size="1280x720")
    rate = len(data) / seconds  # bytes per second
    print(json.dumps({"bytes": len(data), "mbit_s": round(rate * 8 / 1e6, 2)}))
    generator = random.Random(3)
    original = segmenter.SessionWriter.close_segment
    for mode in ("continue", "gone", "old"):
        if mode == "old":
            segmenter.SessionWriter.close_segment = (
                lambda self, next_dts=None, seal=False: original(self, next_dts, False)
            )
            segmenter.SessionWriter.stop_wait = lambda self, *a: False
        times = sorted(
            round(
                one(
                    data,
                    rate,
                    generator.uniform(3, seconds - 3),
                    "gone" if mode != "continue" else "continue",
                ),
                3,
            )
            for _ in range(count)
        )
        print(
            json.dumps(
                {
                    "mode": mode,
                    "n": count,
                    "p50": times[len(times) // 2],
                    "p95": times[int(len(times) * 0.95)],
                    "max": times[-1],
                    "min": times[0],
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
