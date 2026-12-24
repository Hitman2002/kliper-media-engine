#!/usr/bin/env python3
"""DVR-TAIL-1: cost of the per-packet PES tracking (Segment.follow) in SessionWriter.packet.

    PYTHONPATH=. python3 docs/evidence/dvr-tail-1/bench_packet.py [ROUNDS]

Feeds the same generated stream through the real Channel.record path, with and without the tracking
(follow replaced by a no-op), alternating, and prints the best time per pass and the difference."""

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


def one_pass(data):
    with rig() as (_, api, _, catalog, channel):
        api.post(
            f"/api/v1/channels/{CHANNEL}/recording/start",
            json={},
            headers={**AUTH, "Idempotency-Key": str(uuid.uuid4())},
        )
        channel.control()
        channel.feed_wait()
        records = [
            Record(0, n, now_us() + n * 40, data[i : i + 1316])
            for n, i in enumerate(range(0, len(data), 1316))
        ]
        started = time.perf_counter()
        for record in records:
            channel.record(record)
        return time.perf_counter() - started


def main():
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    with tempfile.TemporaryDirectory() as media:
        data = make_ts(Path(media) / "a.ts", seconds=20, audio=2, size="640x360")
    packets = len(data) // 188
    real = segmenter.Segment.follow
    best = {"with": 1e9, "without": 1e9}
    for _ in range(rounds):
        segmenter.Segment.follow = real
        best["with"] = min(best["with"], one_pass(data))
        segmenter.Segment.follow = lambda self, pid, packet: None
        best["without"] = min(best["without"], one_pass(data))
    segmenter.Segment.follow = real
    extra = best["with"] - best["without"]
    print(
        f"packets={packets} bytes={len(data)} with={best['with']:.3f}s without={best['without']:.3f}s "
        f"extra={extra * 1e6 / packets:.3f}us/packet ({100 * extra / best['without']:.1f}% of the record path)"
    )


if __name__ == "__main__":
    main()
