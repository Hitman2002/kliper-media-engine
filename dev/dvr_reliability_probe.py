#!/usr/bin/env python3
"""Measurements behind Phase 2B.3 (D4): memory bounds and non-blocking submit.

    python3 dev/dvr_reliability_probe.py [--out FILE]

Local and loopback only, no gateway, no Proxy, no network. It records the
fixture stream with the real recorder and then measures, with a consumer that
never answers:

* the largest ``submit()`` call (several queues at once) and the peak bytes
  that the shared budget held;
* the largest tap buffer while the frame rate is unknown (a long stream of
  null packets), and that the original kept recording;
* the peak resident memory of this process.
"""

import argparse
import json
from pathlib import Path
import resource
import sys
import threading
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from dvr import segmenter  # noqa: E402
from dvr.catalog import now_us  # noqa: E402
from dvr.proxy_ingest import Budget, IngestWorker  # noqa: E402
from dvr.tests import v2  # noqa: E402
from dvr.tests.test_contract_v2 import V2Case  # noqa: E402
from dvr.wire import Record  # noqa: E402


def rss_mib():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def submit_probe(case):
    case.player.play(v2.original("restart"))
    announcement = case.observer.epochs[0]
    generation = case.generation(announcement)
    fixture = v2.case("restart")
    meta, payload = case.pair(fixture, fixture["segments"][0], announcement, generation)
    gate = threading.Event()

    class Stalled:
        def ingest_ack(self, metadata, body):
            gate.wait(60)
            raise OSError("stalled")

        record_loss = staticmethod(lambda *a, **k: gate.wait(60))

    budget = Budget(8 << 20)
    workers = [
        IngestWorker(Stalled(), budget=budget, deadline=0).start() for _ in range(4)
    ]
    worst, calls, accepted = 0.0, 0, 0
    for number in range(2000):
        for worker in workers:
            started = time.perf_counter()
            accepted += worker.submit(dict(meta, sequence=number), payload)
            worst = max(worst, time.perf_counter() - started)
            calls += 1
    result = {
        "queues": len(workers),
        "calls": calls,
        "accepted": accepted,
        "refused": calls - accepted,
        "worst_submit_ms": round(worst * 1000, 3),
        "budget_total_bytes": budget.total,
        "budget_peak_bytes": budget.peak,
        "ledger_ranges_max": max(len(w.ledger_snapshot()) for w in workers),
        "ledger_ranges_limit": IngestWorker.LEDGER_RANGES,
        "charge_per_pair_bytes": IngestWorker.charge(meta, payload),
        "stored_pair_bytes": len(payload) + len(json.dumps(meta)),
    }
    gate.set()
    for worker in workers:
        worker.stop(timeout=1)
    return result


def tap_probe(case):
    case.player.play(
        v2.original("restart"), until=lambda: case.channel.writer.anchor is not None
    )
    writer = case.channel.writer
    null = b"\x47\x1f\xff\x10" + b"\xff" * 184
    biggest, sent = 0, 0
    for _ in range(64 << 20 >> 8):  # 64 MiB of null packets, no frame rate
        case.channel.record(Record(0, case.player.sequence, now_us(), null * 7))
        case.player.sequence += 1
        sent += len(null) * 7
        biggest = max(biggest, len(writer.tap))
    writer.release_feed()  # make the journal durable and readable
    events = case.store.feed_events(case.sid)
    return {
        "stream_bytes": sent,
        "largest_tap_bytes": biggest,
        "limit_bytes": segmenter.PRE_ANNOUNCE_BYTES,
        "observer_isolated": writer.observer is None,
        "feed_events": [e["reason"] for e in events],
        "original_bytes_in_segment": writer.segment.bytes if writer.segment else None,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out")
    args = parser.parse_args()
    results = {}
    for name, probe in (("submit", submit_probe), ("pre_announce_tap", tap_probe)):
        case = V2Case()
        case.setUp()
        try:
            results[name] = probe(case)
        finally:
            case.doCleanups()
    results["peak_rss_mib"] = round(rss_mib(), 1)
    text = json.dumps(results, indent=1) + "\n"
    if args.out:
        Path(args.out).write_text(text)
    print(text)


if __name__ == "__main__":
    main()
