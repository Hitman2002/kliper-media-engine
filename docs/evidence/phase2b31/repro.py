"""Reproduces the four findings of the Phase 2B.3 review that stayed open (D3,
D4a, D4b, D5) against whatever tree is on PYTHONPATH. From the root of an export:

    PYTHONPATH=. python3 -W ignore docs/evidence/phase2b31/repro.py

Local, no network, CPU; it uses the repository's own test fixtures.
"""

import json
import threading
import time
import traceback

from dvr.catalog import Conflict, now_us
from dvr.proxy_ingest import Budget, IngestWorker
from dvr.proxy_store import ProxyStore, Rejected, validate
from dvr.tests.test_reliability import DurationTest, LeaseTest, QueueTest


def case(cls, name):
    test = cls(name)
    test.setUp()
    return test


def d3():
    test = case(DurationTest, "test_exactly_the_limit_is_accepted")
    for target, ticks in ((8, 720000), (8, 720001), (9, 720001)):
        try:
            test.setUp()
            test.store = ProxyStore(test.catalog, test.storage, target_seconds=target)
            meta, payload = test.pair_with(ticks, ticks)
            outcome = test.store.ingest(meta, payload)
            files = test.store.pair_directory(test.sid, test.g, 0).exists()
            print(
                f"D3 target={target}s ticks={ticks}: {outcome}, files on disk={files}"
            )
        except Rejected as error:
            print(f"D3 target={target}s ticks={ticks}: rejected {error.code}")
        except ValueError as error:
            print(
                f"D3 target={target}s ticks={ticks}: store refused to start ({error})"
            )
    meta, payload = test.pair_with(720001, 720001)
    try:
        validate(meta, payload, 9 * 90000)
        print("D3 validate(limit=9 s, 720001 ticks): accepted")
    except Rejected as error:
        print(f"D3 validate(limit=9 s, 720001 ticks): rejected {error.code}")


def d4a():
    test = case(
        QueueTest, "test_the_real_size_is_charged_and_oversized_pairs_are_refused"
    )
    pairs, _ = test.pairs()

    class Blocked:
        entered, release = threading.Event(), threading.Event()

        def ingest_ack(_, metadata, payload):
            _.entered.set()
            _.release.wait(10)
            return test.store.ingest_ack(metadata, payload)

        def record_loss(_, *args):
            test.store.record_loss(*args)

    crashed, acks = [], []
    hook, threading.excepthook = threading.excepthook, lambda a: crashed.append(a)
    budget = Budget(8 << 20)
    store = Blocked()
    worker = IngestWorker(store, acknowledge=acks.append, budget=budget).start()
    for meta, payload in pairs[:2]:
        worker.submit(meta, payload)
    store.entered.wait(5)
    started = time.monotonic()
    result = worker.stop(0.3)
    print(f"D4a stop(0.3) returned {result!r} after {time.monotonic() - started:.2f} s")
    print(
        f"D4a budget while the write is still running: {budget.used} B (pair 0 = "
        f"{IngestWorker.charge(*pairs[0])} B)"
    )
    losses = [(x[2], x[5]) for x in test.store.losses(test.sid) and []]
    store.release.set()
    worker.thread.join(5)
    print(
        f"D4a after the write ended: acks={[a['status'] for a in acks]}, "
        f"budget={budget.used} B, worker crashed={[c.exc_type.__name__ + ': ' + str(c.exc_value) for c in crashed]}"
    )
    rows = test.store.losses(test.sid)
    print(
        "D4a durable losses:", [(r["seq_from"], r["seq_to"], r["reason"]) for r in rows]
    )
    threading.excepthook = hook


def d4b():
    test = case(
        QueueTest, "test_the_real_size_is_charged_and_oversized_pairs_are_refused"
    )
    pairs, generation = test.pairs()
    worker = IngestWorker(test.store)
    base = {"session": test.sid, "discontinuity": generation, "original_ticks": [0, 1]}
    with worker.condition:
        for seq in list(range(2, 514, 2)) + [0]:
            worker._owe(dict(base, sequence=seq), "queue_overflow")
    worker._flush_ledger()
    rows = test.store.losses(test.sid)
    covered = {n for r in rows for n in range(r["seq_from"], r["seq_to"])}
    print(
        f"D4b 256 even sequences 2..512, then 0: ranges={len(rows)}, "
        f"sequence 0 has a record={0 in covered}, all 257 covered={set(range(0, 514, 2)) <= covered}"
    )


def d5():
    test = case(LeaseTest, "test_a_timely_renewal_extends_the_lease")
    clock = [now_us()]
    test.store = ProxyStore(
        test.catalog, test.storage, lease_seconds=10, clock=lambda: clock[0]
    )
    test.started()
    test.running()
    before = test.store.generation(test.sid, test.g)
    clock[0] += 9_999_999
    try:
        test.store.handle(dict(test.message, type="renew", active_backend="nvenc"))
        verdict = "ACCEPTED"
    except (Rejected, Conflict) as error:
        verdict = f"refused ({error.code})"
    after = test.store.generation(test.sid, test.g)
    print(
        f"D5 cpu generation, renew active_backend=nvenc 1 us before expiry: {verdict}; "
        f"lease moved={after['lease_until_us'] != before['lease_until_us']}, state={after['state']}"
    )


def d_end():
    test = case(LeaseTest, "test_a_timely_renewal_extends_the_lease")
    for count in (1024, 1026, 5000):
        test.setUp()  # a fresh session for every message
        test.started()
        test.running()
        losses = [[n * 2, n * 2 + 1, "branch_limit"] for n in range(count)]
        end = dict(
            test.message,
            type="end",
            status="FAILED",
            failure="x",
            confirmed_end=True,
            last_sequence=count * 2,
            losses=losses,
        )
        end.pop("active_backend", None)
        try:
            state = test.store.handle(end)["state"]
        except Rejected as error:
            state = f"refused ({error.code})"
        row = test.store.generation(test.sid, test.g)["state"]
        print(
            f"END {count} loss ranges in the final message: {state}; "
            f"generation is {row}; stored ranges={len(test.store.losses(test.sid))}"
        )


for step in (d3, d4a, d4b, d5, d_end):
    try:
        step()
    except Exception:  # noqa: BLE001
        print(step.__name__, "raised")
        traceback.print_exc(limit=2)
