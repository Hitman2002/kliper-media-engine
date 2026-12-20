"""Phase 2B.3.2: the three blockers B1-B3 of the 2B.3.1 review. Each test fails
on b9cb441 (see docs/evidence/phase2b32)."""

import json
import random
import sqlite3
import threading
import time
import unittest

from dvr.catalog import Catalog, Conflict
from dvr.proxy_ingest import Budget, IngestWorker
from dvr.proxy_store import (
    LOSS_RANGES,
    MAX_END_LOSSES,
    Rejected,
    normalize_losses,
)
from dvr.tests import v2
from dvr.tests.test_contract_v2 import V2Case
from dvr.tests.test_reliability import QueueTest

SLACK = 0.35  # what a loaded CI machine may add to a deadline


class Blocked:
    """A store whose pair write, and optionally loss write, wait for the test."""

    def __init__(self, real, block_losses=False):
        self.real, self.block_losses = real, block_losses
        self.write_entered, self.write_release = threading.Event(), threading.Event()
        self.loss_entered, self.loss_release = threading.Event(), threading.Event()
        self.stored, self.loss_calls = [], []

    def ingest_ack(self, metadata, payload):
        self.write_entered.set()
        self.write_release.wait(20)
        ack = self.real.ingest_ack(metadata, payload)
        self.stored.append(metadata["sequence"])
        return ack

    def record_loss(self, *args):
        self.loss_entered.set()
        if self.block_losses:
            self.loss_release.wait(20)
        self.loss_calls.append(args)
        self.real.record_loss(*args)


class StopDeadlineTest(V2Case):
    """B1: stop() returns within its deadline even if recording a loss blocks."""

    pairs = QueueTest.pairs

    def prepared(self, block_losses=True, **kw):
        pairs, self.generation_number = self.pairs()
        self.blocked = Blocked(self.store, block_losses)
        self.budget = Budget(8 << 20)
        self.worker = IngestWorker(
            self.blocked, budget=self.budget, deadline=30, **kw
        ).start()
        # Last in, first out: free the gates, then end the worker, then close.
        self.addCleanup(self.worker.stop, 10)
        self.addCleanup(self.blocked.write_release.set)
        self.addCleanup(self.blocked.loss_release.set)
        return pairs

    def test_a_blocked_loss_record_does_not_hold_stop(self):
        pairs = self.prepared()
        for meta, payload in pairs[:3]:
            self.assertTrue(self.worker.submit(meta, payload))
        self.assertTrue(self.blocked.write_entered.wait(5))
        sizes = [IngestWorker.charge(m, p) for m, p in pairs[:3]]
        started = time.monotonic()
        result = self.worker.stop(0.2)
        elapsed = time.monotonic() - started
        self.assertFalse(result)
        self.assertLess(elapsed, 0.2 + SLACK)  # the deadline covers the whole call
        self.assertFalse(self.worker.stop_confirmed)  # and nothing was pretended
        # Resources: the waiting pairs are released once, the active one is not.
        self.assertEqual(self.budget.used, sizes[0])
        self.assertTrue(self.worker.snapshot()["writing"])
        # The reasons for the waiting pairs are not lost: held by the helper
        # that is blocked in the store, or still in the ledger.
        self.assertTrue(self.blocked.loss_entered.wait(2))
        self.blocked.loss_release.set()
        self.blocked.write_release.set()
        self.assertTrue(self.worker.stop(10))
        self.assertTrue(self.worker.stop_confirmed)
        self.assertEqual(self.budget.used, 0)
        self.assertEqual(self.blocked.stored, [0])  # the active pair, stored once
        stopped = {
            n
            for x in self.blocked.loss_calls
            if x[5] == "stopped"
            for n in range(x[2], x[3])
        }
        self.assertEqual(stopped, {1, 2})  # no reason lost, none for the active one
        rows = self.store.losses(self.sid)
        covered = {n for r in rows for n in range(r["seq_from"], r["seq_to"])}
        self.assertTrue({1, 2} <= covered and 0 not in covered)

    def test_repeated_stops_while_the_database_is_blocked(self):
        pairs = self.prepared()
        for meta, payload in pairs[:3]:
            self.worker.submit(meta, payload)
        self.assertTrue(self.blocked.write_entered.wait(5))
        for _ in range(5):
            started = time.monotonic()
            self.assertFalse(self.worker.stop(0.05))
            self.assertLess(time.monotonic() - started, 0.05 + SLACK)
        self.assertEqual(self.worker.stats["stop_timeouts"], 5)
        self.blocked.loss_release.set()
        self.blocked.write_release.set()
        self.assertTrue(self.worker.stop(10))
        self.assertEqual(self.budget.used, 0)
        self.assertEqual(len(self.blocked.stored), 1)
        # Each waiting pair has exactly one stored reason, however often stop ran.
        stopped = [
            n
            for x in self.blocked.loss_calls
            if x[5] == "stopped"
            for n in range(x[2], x[3])
        ]
        self.assertEqual(sorted(stopped), [1, 2])

    def test_a_locked_sqlite_database_does_not_hold_stop(self):
        """The reviewer's probe: another connection holds BEGIN IMMEDIATE."""
        pairs, generation = self.pairs()
        worker = IngestWorker(self.store, budget=Budget(8 << 20), deadline=30)
        base = {
            "session": self.sid,
            "discontinuity": generation,
            "original_ticks": [0, 1],
        }
        with worker.condition:
            for seq in (4, 5, 9):
                worker._owe(dict(base, sequence=seq), "queue_overflow")
        other = sqlite3.connect(
            self.storage.catalog_path, isolation_level=None, timeout=5
        )
        self.addCleanup(other.close)
        reader = Catalog(self.storage.catalog_path)  # its own connection
        self.addCleanup(reader.close)
        other.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        self.assertFalse(worker.stop(0.05))
        self.assertLess(time.monotonic() - started, 0.05 + SLACK)
        self.assertEqual(reader.all("SELECT * FROM proxy_losses"), [])  # not yet
        self.assertFalse(worker.stop_confirmed)
        other.execute("ROLLBACK")
        self.assertTrue(worker.stop(10))  # the same reasons, now stored
        covered = {
            n
            for r in self.store.losses(self.sid)
            for n in range(r["seq_from"], r["seq_to"])
        }
        self.assertEqual(covered, {4, 5, 9})

    def test_a_failing_store_does_not_spin_or_hold_stop(self):
        class Down:
            calls = 0

            def record_loss(_, *args):
                _.calls += 1
                raise sqlite3.OperationalError("database is locked")

        down = Down()
        worker = IngestWorker(down, budget=Budget(1 << 20))
        with worker.condition:
            worker._owe({"session": "s", "discontinuity": 1, "sequence": 3}, "x")
        started = time.monotonic()
        self.assertFalse(worker.stop(2.0))  # fails fast: nothing to wait for
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(len(worker.ledger_snapshot()), 1)  # kept, not lost
        self.assertLess(down.calls, 5)


class UnconfirmedPairsTest(V2Case):
    """B2: at most max_pairs unconfirmed pairs, the active one included."""

    pairs = QueueTest.pairs

    def prepared(self, max_pairs):
        pairs, _ = self.pairs()
        self.blocked = Blocked(self.store)
        self.worker = IngestWorker(
            self.blocked, max_pairs=max_pairs, budget=Budget(32 << 20)
        ).start()
        self.addCleanup(self.worker.stop, 10)
        self.addCleanup(self.blocked.write_release.set)
        return pairs

    def test_eight_in_all_with_a_write_in_progress(self):
        pairs = self.prepared(8)
        meta, payload = pairs[0]
        self.assertTrue(self.worker.submit(meta, payload))
        self.assertTrue(self.blocked.write_entered.wait(5))  # one is active now
        taken = [
            self.worker.submit(dict(meta, sequence=100 + n), payload) for n in range(12)
        ]
        self.assertEqual(taken.count(True), 7)  # 1 active + 7 waiting = 8
        snapshot = self.worker.snapshot()
        self.assertEqual(snapshot["queued"] + (1 if snapshot["writing"] else 0), 8)
        self.assertFalse(self.worker.submit(dict(meta, sequence=999), payload))
        # A place frees only when the active pair is confirmed.
        self.blocked.write_release.set()
        deadline = time.monotonic() + 10
        while self.worker.snapshot()["queued"] and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(self.worker.submit(dict(meta, sequence=1000), payload))

    def test_one_pair_in_all(self):
        pairs = self.prepared(1)
        meta, payload = pairs[0]
        self.assertTrue(self.worker.submit(meta, payload))
        self.assertTrue(self.blocked.write_entered.wait(5))
        self.assertFalse(self.worker.submit(dict(meta, sequence=1), payload))
        self.assertEqual(self.worker.snapshot()["queued"], 0)
        self.blocked.write_release.set()
        deadline = time.monotonic() + 10
        while self.worker.snapshot()["writing"] and time.monotonic() < deadline:
            time.sleep(0.02)
        # confirmed: the place is free again
        self.assertTrue(self.worker.submit(dict(meta, sequence=2), payload))

    def test_the_refused_pairs_are_recorded_not_dropped_silently(self):
        pairs = self.prepared(2)
        meta, payload = pairs[0]
        self.worker.submit(meta, payload)
        self.assertTrue(self.blocked.write_entered.wait(5))
        self.worker.submit(dict(meta, sequence=1), payload)
        self.assertFalse(self.worker.submit(dict(meta, sequence=2), payload))
        self.assertEqual(self.worker.stats["overflowed"], 1)
        self.assertEqual(
            [tuple(e[2:5]) for e in self.worker.ledger_snapshot()],
            [(2, 3, "queue_overflow")],
        )


class NormalizeTest(unittest.TestCase):
    """B3: the reduction is bounded in time and independent of the order."""

    def items(self, count, gap=1, reason="branch_limit"):
        return [
            (n * (1 + gap), n * (1 + gap) + 1, reason, None, None) for n in range(count)
        ]

    def test_bounded_result_covers_every_range(self):
        for count in (1, 127, 128, 129, 1024, 5000):
            with self.subTest(count=count):
                out = normalize_losses(self.items(count))
                self.assertLessEqual(len(out), LOSS_RANGES)
                covered = {n for a, b, *_ in out for n in range(a, b)}
                self.assertTrue({a for a, *_ in self.items(count)} <= covered)
                for first, second in zip(out, out[1:]):
                    self.assertLessEqual(first[1], second[0])

    def test_it_is_not_quadratic(self):
        started = time.monotonic()
        out = normalize_losses(self.items(200_000))
        self.assertLess(time.monotonic() - started, 5.0)  # a quadratic merge: hours
        self.assertEqual(len(out), LOSS_RANGES)

    def test_the_order_does_not_matter(self):
        base = self.items(1024)
        expected = normalize_losses(base)
        for seed in range(6):
            shuffled = base[:]
            random.Random(seed).shuffle(shuffled)
            self.assertEqual(normalize_losses(shuffled), expected)

    def test_a_merge_over_a_gap_is_conservative_and_stays_so(self):
        out = normalize_losses(self.items(300))
        self.assertTrue(all(r[2] == "coalesced" for r in out if r[1] - r[0] > 1))
        again = normalize_losses([*out, (0, 2, "other", None, None)], validate=False)
        for r in again:
            if r[1] - r[0] > 1 and r[0] != 0:
                self.assertEqual(r[2], "coalesced")  # never downgraded to mixed

    def test_invalid_items_are_refused(self):
        for bad in (
            (5, 5, "x", None, None),
            (1, 2, "", None, None),
            (1, 2, 5, None, None),
        ):
            with self.assertRaises(Rejected):
                normalize_losses([bad])


class EndMessageTest(V2Case):
    """B3: bounded, atomic handling of the final message."""

    def start_generation(self):
        self.player.play(v2.original("restart"))
        self.g = self.generation(self.observer.epochs[0])
        self.base = {
            "contract_version": "2.0",
            "session": self.sid,
            "proxy_generation": self.g,
            "original_timeline_id": 0,
        }
        self.store.handle(dict(self.base, type="running", active_backend="cpu"))

    def end(self, count, spacing=2, **extra):
        losses = [[n * spacing, n * spacing + 1, "branch_limit"] for n in range(count)]
        return dict(
            self.base,
            type="end",
            status="COMPLETED",
            confirmed_end=True,
            last_sequence=count * spacing,
            dropped=count,
            losses=losses,
            **extra,
        )

    def state(self):
        return self.store.generation(self.sid, self.g)["state"]

    def test_an_oversized_message_is_refused_at_once_and_changes_nothing(self):
        self.start_generation()
        for count in (MAX_END_LOSSES + 1, 5000, 100_000):
            with self.subTest(count=count):
                message = self.end(count)
                started = time.monotonic()
                with self.assertRaisesRegex(Rejected, "invalid_status"):
                    self.store.handle(message)
                self.assertLess(time.monotonic() - started, 0.05)  # no processing
                self.assertEqual(self.state(), "RUNNING")  # path to recovery stays open
                self.assertEqual(self.store.losses(self.sid), [])

    def test_recovery_is_the_same_end_with_merged_ranges(self):
        self.start_generation()
        big = self.end(2000)
        with self.assertRaises(Rejected):
            self.store.handle(big)
        merged = [
            list(r[:3])
            for r in normalize_losses(
                [(a, b, why, None, None) for a, b, why in big["losses"]]
            )
        ]
        self.assertLessEqual(len(merged), LOSS_RANGES)
        self.assertEqual(
            self.store.handle(dict(big, losses=merged))["state"], "COMPLETED"
        )
        self.assertEqual(self.state(), "COMPLETED")
        # The same message again is idempotent.
        self.assertEqual(
            self.store.handle(dict(big, losses=merged))["state"], "COMPLETED"
        )
        self.assertLessEqual(len(self.store.losses(self.sid)), LOSS_RANGES)

    def test_the_largest_accepted_message_is_fast_and_does_not_hold_other_writers(self):
        self.start_generation()
        other = Catalog(self.storage.catalog_path)
        self.addCleanup(other.close)
        other.db.execute("PRAGMA busy_timeout=50")
        waits = []

        def writer():
            time.sleep(0.001)
            started = time.monotonic()
            try:
                with other.transaction():
                    pass
                waits.append(time.monotonic() - started)
            except sqlite3.OperationalError as error:
                waits.append(str(error))

        thread = threading.Thread(target=writer)
        thread.start()
        started = time.monotonic()
        state = self.store.handle(self.end(MAX_END_LOSSES, spacing=3))
        elapsed = time.monotonic() - started
        thread.join()
        self.assertEqual(state["state"], "COMPLETED")
        self.assertLess(elapsed, 1.0)
        self.assertEqual(len(waits), 1)
        self.assertIsInstance(waits[0], float, waits)  # not "database is locked"
        self.assertLess(waits[0], 0.05)
        self.assertLessEqual(len(self.store.losses(self.sid)), LOSS_RANGES)

    def test_state_and_losses_become_visible_together(self):
        self.start_generation()
        reader = Catalog(self.storage.catalog_path)
        self.addCleanup(reader.close)
        seen, stop = [], threading.Event()

        def look():
            while not stop.is_set():
                state = reader.one(
                    "SELECT state FROM proxy_generations WHERE session_id=? "
                    "AND generation=?",
                    self.sid,
                    self.g,
                )["state"]
                count = reader.one(
                    "SELECT COUNT(*) AS n FROM proxy_losses WHERE session_id=?",
                    self.sid,
                )["n"]
                seen.append((state, count))

        thread = threading.Thread(target=look)
        thread.start()
        try:
            self.store.handle(self.end(MAX_END_LOSSES, spacing=3))
        finally:
            stop.set()
            thread.join()
        seen.append(("COMPLETED", len(self.store.losses(self.sid))))
        self.assertTrue(seen)
        # Never a finished generation without its reasons.
        self.assertEqual([x for x in seen if x[0] == "COMPLETED" and x[1] == 0], [])

    def test_a_failure_while_storing_the_losses_rolls_back_the_state(self):
        self.start_generation()

        def broken(*args, **kwargs):
            raise sqlite3.OperationalError("injected")

        self.store._store_losses = broken
        with self.assertRaises(sqlite3.OperationalError):
            self.store.handle(self.end(10))
        self.assertEqual(self.state(), "RUNNING")  # not COMPLETED with no reasons
        self.assertEqual(self.store.losses(self.sid), [])

    def test_a_conflicting_end_stores_no_losses(self):
        self.start_generation()
        self.store.handle(self.end(3))
        self.assertEqual(self.state(), "COMPLETED")
        before = json.dumps(self.store.losses(self.sid), sort_keys=True)
        other = self.end(5, spacing=7)
        other["status"], other["confirmed_end"] = "FAILED", True
        with self.assertRaises(Conflict):
            self.store.handle(dict(other, failure="x"))
        self.assertEqual(
            json.dumps(self.store.losses(self.sid), sort_keys=True), before
        )

    def test_a_malformed_range_changes_nothing(self):
        self.start_generation()
        for bad in ([[5, 2, "x"]], [[1, 2]], [[1, 2, "x" * 65]], "no", [[1, 2, 3]]):
            with (
                self.subTest(bad=bad),
                self.assertRaisesRegex(Rejected, "invalid_status"),
            ):
                self.store.handle(dict(self.end(1), losses=bad))
            self.assertEqual(self.state(), "RUNNING")


if __name__ == "__main__":
    unittest.main()
