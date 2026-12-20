"""The three open findings of the Phase 2B.3.1 review (B1, B2, B3), reproduced
against whatever tree is on PYTHONPATH. They follow the reviewer's probes
(check.py, lock.py, load.py). From the root of an export:

    PYTHONPATH=. python3 -W ignore docs/evidence/phase2b32/repro.py

Local, no network, CPU; it uses the repository's own test fixtures.
"""

import sqlite3
import threading
import time
import tracemalloc

from dvr.proxy_ingest import IngestWorker
from dvr.tests.test_reliability import LeaseTest, QueueTest


def b1_b2():
    case = QueueTest()
    case.setUp()
    pairs, _ = case.pairs()
    meta, payload = pairs[0]
    db = sqlite3.connect(
        case.storage.catalog_path, check_same_thread=False, isolation_level=None
    )
    gate, entered = threading.Event(), threading.Event()

    class Slow:
        def ingest_ack(self, *args):
            entered.set()
            gate.wait(10)
            return case.store.ingest_ack(*args)

        def record_loss(self, *args):
            return case.store.record_loss(*args)

    worker = IngestWorker(Slow()).start()
    assert worker.submit(meta, payload) and entered.wait(2)
    answers = [worker.submit(dict(meta, sequence=i), payload) for i in range(1, 12)]
    snapshot = worker.snapshot()
    print(
        f"B2 max_pairs={worker.max_pairs}: 1 active + offers 2..12 accepted="
        f"{answers.count(True)} (waiting={snapshot['queued']}, writing={snapshot['writing']}) "
        f"-> unconfirmed={snapshot['queued'] + int(snapshot['writing'])}"
    )
    db.execute("BEGIN IMMEDIATE")  # the database is locked for 450 ms
    timer = threading.Timer(0.45, db.rollback)
    timer.start()
    started = time.monotonic()
    confirmed = worker.stop(0.03)
    elapsed = (time.monotonic() - started) * 1000
    print(
        f"B1 stop(30 ms) with the database locked for 450 ms: returned {confirmed!r} "
        f"after {elapsed:.0f} ms; budget in use {worker.budget.used} B"
    )
    timer.join()
    gate.set()
    print(
        f"B1 after the lock and the write ended: stop(5)={worker.stop(5)!r}, "
        f"budget={worker.budget.used} B, acks={worker.stats['acknowledged']}"
    )
    rows = case.store.losses(case.sid)
    covered = {n for r in rows for n in range(r["seq_from"], r["seq_to"])}
    print(f"B1 reasons stored for the waiting pairs: {len(covered)} sequences covered")
    db.close()
    case.stop()
    case.doCleanups()


def b3():
    case = LeaseTest()
    case.setUp()
    case.started()
    other = sqlite3.connect(
        case.storage.catalog_path, timeout=0.05, check_same_thread=False
    )
    for count in (1024, 4096, 16384):
        generation = case.generation(case.announcement)
        message = dict(
            case.message,
            type="end",
            proxy_generation=generation,
            status="COMPLETED",
            confirmed_end=True,
            last_sequence=2 * count - 1,
            dropped=count,
            losses=[[2 * i, 2 * i + 1, "refused"] for i in range(count)],
        )
        seen = []
        stop = threading.Event()

        def look():
            while not stop.is_set():
                state = other.execute(
                    "SELECT state FROM proxy_generations WHERE generation=?",
                    (generation,),
                ).fetchone()
                rows = other.execute(
                    "SELECT COUNT(*) FROM proxy_losses WHERE generation=?",
                    (generation,),
                ).fetchone()
                seen.append((state[0], rows[0]))

        watcher = threading.Thread(target=look)
        watcher.start()
        tracemalloc.start()
        started = time.monotonic()
        try:
            outcome = case.store.handle(message)["state"]
        except Exception as error:  # noqa: BLE001
            outcome = f"refused ({getattr(error, 'code', type(error).__name__)})"
        elapsed = (time.monotonic() - started) * 1000
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        stop.set()
        watcher.join()
        torn = sum(1 for state, rows in seen if state == "COMPLETED" and rows == 0)
        state = other.execute(
            "SELECT state FROM proxy_generations WHERE generation=?", (generation,)
        ).fetchone()[0]
        try:
            other.execute("BEGIN IMMEDIATE")
            other.rollback()
            writer = "available"
        except sqlite3.OperationalError as error:
            writer = str(error)
        print(
            f"B3 end with {count} ranges: {outcome} in {elapsed:.1f} ms, peak alloc {peak} B; "
            f"generation {state}; observer saw COMPLETED with 0 reasons {torn} times; "
            f"another writer: {writer}"
        )
    other.close()
    case.stop()
    case.doCleanups()


for step in (b1_b2, b3):
    step()
