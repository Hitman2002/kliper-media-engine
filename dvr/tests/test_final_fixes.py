"""Phase 2B.3.1: the four findings that the independent review of 2B.3 kept
open (D3, D4a, D4b, D5). Each test fails on 5df1335."""

import json
import os
import random
import tempfile
import threading
import time
import unittest

from dvr.catalog import Catalog, Conflict, now_us
from dvr.proxy_ingest import Budget, IngestWorker
from dvr.proxy_store import (
    ABSOLUTE_MAX_TICKS,
    ProxyStore,
    Rejected,
    validate,
)
from dvr.settings import Settings
from dvr.tests.test_contract_v2 import V2Case
from dvr.tests.test_reliability import DurationTest, LeaseTest, QueueTest


class AbsoluteDurationTest(V2Case):
    """D3: 720000 ticks is the ceiling whatever the configuration says."""

    pair_with = DurationTest.pair_with

    def test_the_ceiling_is_720000_ticks(self):
        self.assertEqual(ABSOLUTE_MAX_TICKS, 720000)

    def test_a_larger_target_is_not_a_larger_limit(self):
        for target in (9, 10, 30, 0, -1, True, 8.0, None):
            with self.subTest(target=target), self.assertRaises(ValueError):
                ProxyStore(self.catalog, self.storage, target_seconds=target)

    def test_validate_clamps_a_caller_supplied_limit(self):
        meta, payload = self.pair_with(720001, 720001)
        for limit in (9 * 90000, 100 * 90000, 2**40):
            with (
                self.subTest(limit=limit),
                self.assertRaisesRegex(Rejected, "segment_exceeds_target_duration"),
            ):
                validate(meta, payload, limit)
        meta, payload = self.pair_with(720000, 720000)
        validate(meta, payload, 9 * 90000)  # exactly the ceiling still passes

    def test_an_invalid_pair_gets_no_ack_and_no_files_under_any_target(self):
        for target in range(1, 9):
            with self.subTest(target=target):
                self.store = ProxyStore(
                    self.catalog, self.storage, target_seconds=target
                )
                self.setUp()
                self.store = ProxyStore(
                    self.catalog, self.storage, target_seconds=target
                )
                meta, payload = self.pair_with(720001, 720001)
                with self.assertRaises(Rejected):
                    self.store.ingest_ack(json.dumps(meta).encode(), payload)
                self.assertEqual(self.store.rows(self.sid), [])
                self.assertFalse(
                    self.store.pair_directory(self.sid, self.g, 0).exists()
                )

    def test_a_stricter_target_is_honoured(self):
        self.store = ProxyStore(self.catalog, self.storage, target_seconds=4)
        meta, payload = self.pair_with(720000, 720000)
        with self.assertRaisesRegex(Rejected, "segment_exceeds_target_duration"):
            self.store.ingest(meta, payload)

    def test_the_settings_file_cannot_raise_the_ceiling(self):
        base = dict(
            root="/tmp/dvrx", channels={}, quota_bytes=1, proxy_target_seconds=9
        )
        for value in (9, 0, True, 8.5):
            with self.subTest(value=value):
                path = os.path.join(tempfile.mkdtemp(prefix="s", dir="/tmp"), "s.json")
                with open(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
                    json.dump(dict(base, proxy_target_seconds=value), f)
                with self.assertRaises(ValueError):
                    Settings.load(path)
        path = os.path.join(tempfile.mkdtemp(prefix="s", dir="/tmp"), "s.json")
        with open(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
            json.dump(dict(base, proxy_target_seconds=8), f)
        self.assertEqual(Settings.load(path).proxy_target_seconds, 8)


class BackendIdentityTest(V2Case):
    """D5: running and renew apply the same identity check."""

    started, state, running = LeaseTest.started, LeaseTest.state, LeaseTest.running

    def snapshot(self):
        row = self.store.generation(self.sid, self.g)
        return row["state"], row["lease_until_us"], row["active_backend"]

    def test_renew_with_a_contradicting_backend_changes_nothing(self):
        clock = [now_us()]
        self.store = ProxyStore(
            self.catalog, self.storage, lease_seconds=10, clock=lambda: clock[0]
        )
        self.started()
        self.running()
        before = self.snapshot()
        clock[0] += 9_999_999  # one microsecond before the lease runs out
        for backend in ("nvenc", "auto", "", 5):
            with (
                self.subTest(backend=backend),
                self.assertRaisesRegex(Rejected, "backend_changed_in_generation"),
            ):
                self.store.handle(
                    dict(self.message, type="renew", active_backend=backend)
                )
            self.assertEqual(self.snapshot(), before)  # lease and state untouched
        self.store.handle(dict(self.message, type="renew"))  # still renewable
        self.store.handle(dict(self.message, type="renew", active_backend="cpu"))
        self.assertGreater(self.snapshot()[1], before[1])

    def test_running_and_renew_agree_in_every_state(self):
        self.started()
        for kind in ("running", "renew"):
            with (
                self.subTest(kind=kind),
                self.assertRaisesRegex(Rejected, "backend_changed_in_generation"),
            ):
                self.store.handle(dict(self.message, type=kind, active_backend="nvenc"))
        self.assertEqual(self.state(), "STARTING")

    def test_terminal_states_still_win_over_a_backend_check(self):
        self.started()
        self.running()
        self.store.finish_generation(
            self.sid, self.g, status="FAILED", failure="x", confirmed_end=True
        )
        for kind in ("running", "renew"):
            with (
                self.subTest(kind=kind),
                self.assertRaisesRegex(Conflict, "generation_not_active"),
            ):
                self.store.handle(dict(self.message, type=kind))
        self.assertEqual(self.state(), "FAILED")


class StoppedWriteTest(V2Case):
    """D4a: stop() while a write is in progress."""

    pairs = QueueTest.pairs

    class Blocked:
        """A store whose write waits for the test, then succeeds or fails."""

        def __init__(self, real, outcome="ok"):
            self.real, self.outcome = real, outcome
            self.entered, self.release = threading.Event(), threading.Event()
            self.calls = 0
            self.losses = []

        def ingest_ack(self, metadata, payload):
            self.calls += 1
            self.entered.set()
            self.release.wait(10)
            if self.outcome == "fail":
                raise OSError("injected")
            if self.outcome == "reject":
                raise Rejected("invalid_map")
            return self.real.ingest_ack(metadata, payload)

        def record_loss(self, *args):
            self.losses.append(args)
            self.real.record_loss(*args)

    def setup_worker(self, outcome="ok", **kw):
        pairs, self.generation_number = self.pairs()
        self.acks, self.rejects = [], []
        self.blocked = self.Blocked(self.store, outcome)
        budget = Budget(8 << 20)
        self.budget = budget
        self.worker = IngestWorker(
            self.blocked,
            acknowledge=self.acks.append,
            reject=lambda key, code: self.rejects.append((key, code)),
            budget=budget,
            deadline=0 if outcome == "fail" else 30,
            **kw,
        ).start()
        # Cleanups run last-in first: release the write, then end the worker,
        # and only then does the catalog close.
        self.addCleanup(self.worker.stop, 5)
        self.addCleanup(self.blocked.release.set)
        for number, (meta, payload) in enumerate(pairs[:2]):
            self.assertTrue(self.worker.submit(meta, payload))
        self.assertTrue(self.blocked.entered.wait(5))
        self.sizes = [IngestWorker.charge(m, p) for m, p in pairs[:2]]
        return pairs

    def settle(self):
        deadline = time.monotonic() + 10
        while self.worker.thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(self.worker.thread.is_alive())

    def test_a_timed_out_stop_keeps_the_active_pair_charged(self):
        self.setup_worker()
        started = time.monotonic()
        self.assertFalse(self.worker.stop(0.2))  # not a confirmed end
        self.assertLess(time.monotonic() - started, 2)
        self.assertFalse(self.worker.stop_confirmed)
        # The waiting pair is settled and released; the one being written is not.
        self.assertEqual(self.budget.used, self.sizes[0])
        self.assertEqual(self.worker.bytes, self.sizes[0])
        self.assertTrue(self.worker.snapshot()["writing"])
        self.assertEqual(
            [e[4] for e in self.worker.ledger_snapshot()], []
        )  # the ledger was flushed
        stopped = [x for x in self.blocked.losses if x[5] == "stopped"]
        self.assertEqual([x[2] for x in stopped], [1])  # only the waiting pair

    def test_a_late_success_is_acknowledged_once_and_released_once(self):
        self.setup_worker()
        self.assertFalse(self.worker.stop(0.1))
        self.blocked.release.set()
        self.settle()
        self.assertEqual(len(self.acks), 1)
        self.assertEqual(self.acks[0]["status"], "stored")
        self.assertEqual(self.budget.used, 0)
        self.assertEqual(self.worker.bytes, 0)
        self.assertEqual(self.rejects, [])
        # no contradictory outcome: stored, so no loss for sequence 0
        self.assertEqual([x for x in self.blocked.losses if x[2] == 0 or x[3] == 1], [])
        self.assertTrue(self.worker.stop(0.1))  # repeated stop confirms the end
        self.assertTrue(self.worker.stop_confirmed)
        self.assertEqual(self.budget.used, 0)  # and frees nothing twice
        self.assertEqual(self.worker.stats["acknowledged"], 1)
        self.assertEqual(self.worker.thread.is_alive(), False)

    def test_a_late_failure_is_one_loss_and_never_stored(self):
        self.setup_worker("fail")
        self.assertFalse(self.worker.stop(0.1))
        self.blocked.release.set()
        self.settle()
        self.assertEqual(self.acks, [])
        self.assertEqual(
            self.rejects,
            [((self.sid, self.generation_number, 0), "storage_unavailable")],
        )
        self.assertEqual(self.budget.used, 0)
        reasons = {(x[2], x[5]) for x in self.blocked.losses}
        self.assertIn((0, "storage_unavailable"), reasons)
        self.assertIn((1, "stopped"), reasons)
        self.assertEqual(self.store.rows(self.sid), [])

    def test_a_late_refusal_by_the_store_is_settled_once(self):
        self.setup_worker("reject")
        self.assertFalse(self.worker.stop(0.1))
        self.blocked.release.set()
        self.settle()
        self.assertEqual(len(self.rejects), 1)
        self.assertEqual(self.budget.used, 0)
        self.assertTrue(self.worker.stop(0.1))

    def test_repeated_stops_before_the_write_ends(self):
        self.setup_worker()
        for _ in range(4):
            self.assertFalse(self.worker.stop(0.05))
        self.assertEqual(self.budget.used, self.sizes[0])
        self.assertEqual(self.worker.stats["stop_timeouts"], 4)
        stopped = [x for x in self.blocked.losses if x[5] == "stopped"]
        self.assertEqual(len(stopped), 1)  # the waiting pair is owed once
        self.blocked.release.set()
        self.settle()
        self.assertEqual(self.budget.used, 0)

    def test_a_vanished_owner_does_not_break_the_late_write(self):
        self.setup_worker()

        def gone(ack):
            raise RuntimeError("proxy pipe closed")

        self.worker.acknowledge = gone
        self.assertFalse(self.worker.stop(0.1))
        self.blocked.release.set()
        self.settle()
        self.assertEqual(self.budget.used, 0)
        self.assertEqual(self.worker.stats["acknowledged"], 1)

    def test_stop_without_a_write_in_progress_is_confirmed(self):
        pairs, _ = self.pairs()
        worker = IngestWorker(self.store, budget=Budget(8 << 20)).start()
        self.assertTrue(worker.submit(*pairs[0]))
        self.assertTrue(worker.stop(5))
        self.assertTrue(worker.stop_confirmed)
        self.assertEqual(worker.budget.used, 0)

    def test_submit_after_stop_is_refused_and_does_not_block(self):
        pairs = self.setup_worker()
        self.assertFalse(self.worker.stop(0.1))
        started = time.monotonic()
        self.assertFalse(self.worker.submit(*pairs[2]))
        self.assertLess(time.monotonic() - started, 0.1)
        self.assertEqual(self.budget.used, self.sizes[0])


class LedgerOrderTest(unittest.TestCase):
    """D4b: bounded ledger, coverage independent of the arrival order."""

    class Store:
        def __init__(self):
            self.rows = []

        def record_loss(self, *args):
            self.rows.append(args)

    def meta(self, seq, generation=1, session="s"):
        return {
            "session": session,
            "discontinuity": generation,
            "sequence": seq,
            "original_ticks": [seq * 10, seq * 10 + 5],
        }

    def feed(self, sequences, reason="queue_overflow", **kw):
        worker = IngestWorker(self.Store())
        with worker.condition:
            for seq in sequences:
                worker._owe(self.meta(seq, **kw), reason)
        return worker

    def covered(self, worker, generation=1):
        seen = set()
        for session, g, a, b, *_ in worker.ledger_snapshot():
            if g == generation:
                seen.update(range(a, b))
        return seen

    def check(self, sequences):
        worker = self.feed(sequences)
        self.assertLessEqual(len(worker.ledger_snapshot()), IngestWorker.LEDGER_RANGES)
        self.assertEqual(worker.stats["ledger_lost"], 0)
        self.assertTrue(set(sequences) <= self.covered(worker), "a refusal was lost")
        ranges = worker.ledger_snapshot()
        self.assertEqual(ranges, sorted(ranges, key=lambda r: r[:3]))
        for first, second in zip(ranges, ranges[1:]):
            self.assertLessEqual(first[3], second[2])  # never overlapping
        return worker

    def test_the_reviewers_case_a_late_sequence_zero(self):
        evens = list(range(2, 514, 2))
        self.assertEqual(len(evens), 256)
        worker = self.check(evens + [0])
        self.assertIn(0, self.covered(worker))

    def test_ascending_descending_random_and_duplicated(self):
        base = list(range(0, 4000, 2))
        random.seed(7)
        shuffled = base[:]
        random.shuffle(shuffled)
        for name, order in (
            ("ascending", base),
            ("descending", base[::-1]),
            ("random", shuffled),
            ("duplicated", base + base[::3] + base[::-1]),
            ("interleaved", base[::2] + base[1::2]),
        ):
            with self.subTest(name):
                self.check(order)

    def test_many_random_orders_cover_everything(self):
        rng = random.Random(11)
        for round_number in range(40):
            sequences = rng.sample(range(0, 3000), rng.randint(1, 900))
            with self.subTest(round=round_number):
                self.check(sequences)

    def test_the_result_does_not_depend_on_the_order(self):
        base = list(range(0, 300, 3))  # fewer than the bound: exact ranges
        expected = self.feed(base).ledger_snapshot()
        for seed in range(5):
            rng = random.Random(seed)
            order = base[:]
            rng.shuffle(order)
            self.assertEqual(self.feed(order).ledger_snapshot(), expected)

    def test_coalescing_across_a_gap_is_marked_conservatively(self):
        worker = self.check(list(range(0, 2000, 2)))
        merged = [r for r in worker.ledger_snapshot() if r[3] - r[2] > 1]
        self.assertTrue(merged)
        self.assertTrue(all(r[4] == "coalesced" for r in merged))
        exact = [r for r in worker.ledger_snapshot() if r[3] - r[2] == 1]
        self.assertTrue(all(r[4] == "queue_overflow" for r in exact))

    def test_adjacent_refusals_with_one_reason_form_one_range(self):
        worker = self.feed(range(10, 20))
        self.assertEqual(len(worker.ledger_snapshot()), 1)
        self.assertEqual(worker.ledger_snapshot()[0][2:5], [10, 20, "queue_overflow"])

    def test_different_reasons_stay_apart_until_they_overlap(self):
        worker = IngestWorker(self.Store())
        with worker.condition:
            worker._owe(self.meta(5), "queue_overflow")
            worker._owe(self.meta(6), "stopped")
            worker._owe(self.meta(5), "stopped")  # the same sequence, a new reason
        reasons = {tuple(r[2:5]) for r in worker.ledger_snapshot()}
        self.assertEqual(reasons, {(5, 6, "mixed"), (6, 7, "stopped")})

    def test_generations_and_sessions_are_never_mixed(self):
        worker = IngestWorker(self.Store())
        with worker.condition:
            for seq in range(0, 100, 2):
                for generation in (1, 2):
                    worker._owe(self.meta(seq, generation), "queue_overflow")
            worker._owe(self.meta(1, 1, "other"), "queue_overflow")
        for generation in (1, 2):
            self.assertTrue(set(range(0, 100, 2)) <= self.covered(worker, generation))
        self.assertTrue(any(r[0] == "other" for r in worker.ledger_snapshot()))

    def test_malformed_metadata_is_ignored_not_fatal(self):
        worker = IngestWorker(self.Store())
        with worker.condition:
            for bad in (
                {},
                {"session": 1, "discontinuity": 1, "sequence": 1},
                {"session": "s", "discontinuity": "1", "sequence": 1},
                {"session": "s", "discontinuity": 1, "sequence": True},
                {
                    "session": "s",
                    "discontinuity": 1,
                    "sequence": 1,
                    "original_ticks": 5,
                },
            ):
                worker._owe(bad, "queue_overflow")
        self.assertLessEqual(len(worker.ledger_snapshot()), 1)

    def test_more_generations_than_ranges_is_counted_not_silent(self):
        worker = IngestWorker(self.Store())
        with worker.condition:
            for generation in range(IngestWorker.LEDGER_RANGES + 5):
                worker._owe(self.meta(0, generation), "queue_overflow")
        self.assertEqual(len(worker.ledger_snapshot()), IngestWorker.LEDGER_RANGES)
        self.assertEqual(worker.stats["ledger_lost"], 5)


class DurableLossTest(V2Case):
    """D4b end to end: the reviewer's sequence, stored and reopened."""

    def test_sequence_zero_has_a_reason_after_reopening_the_database(self):
        self.player.play(__import__("dvr.tests.v2", fromlist=["x"]).original("restart"))
        announcement = self.observer.epochs[0]
        generation = self.generation(announcement)
        worker = IngestWorker(self.store)
        meta = {
            "session": self.sid,
            "discontinuity": generation,
            "original_ticks": [0, 1],
        }
        with worker.condition:
            for seq in list(range(2, 514, 2)) + [0]:
                worker._owe(dict(meta, sequence=seq), "queue_overflow")
        worker._flush_ledger()
        path = self.storage.catalog_path
        self.catalog.close()
        reopened = Catalog(path)
        self.addCleanup(reopened.close)
        rows = ProxyStore(reopened, self.storage).losses(self.sid)
        covered = set()
        for row in rows:
            covered.update(range(row["seq_from"], row["seq_to"]))
        self.assertIn(0, covered)
        self.assertTrue(set(range(0, 514, 2)) <= covered)
        self.assertLessEqual(len(rows), 128)
        self.catalog = reopened


class EndLossesTest(V2Case):
    """Alignment with the Proxy: the final message is never refused for its
    number of loss ranges (the producer's schema has no limit), and what the
    DVR keeps stays bounded."""

    def ended(self, count, **extra):
        from dvr.tests import v2

        self.player.play(v2.original("restart"))
        generation = self.generation(self.observer.epochs[0])
        self.store.handle(
            {
                "contract_version": "2.0",
                "type": "running",
                "session": self.sid,
                "proxy_generation": generation,
                "original_timeline_id": 0,
                "active_backend": "cpu",
            }
        )
        losses = [
            [number * 2, number * 2 + 1, "branch_limit"] for number in range(count)
        ]
        end = {
            "contract_version": "2.0",
            "type": "end",
            "session": self.sid,
            "proxy_generation": generation,
            "original_timeline_id": 0,
            "status": "FAILED",
            "last_sequence": count * 2,
            "confirmed_end": True,
            "failure": "encoder_exit",
            "losses": losses,
        }
        return generation, self.store.handle(dict(end, **extra)), losses

    def test_the_final_message_is_accepted_for_any_number_of_ranges(self):
        for count in (1024, 1025, 1026, 4000):
            with self.subTest(count=count):
                self.setUp()
                generation, state, losses = self.ended(count)
                self.assertEqual(state["state"], "FAILED")  # not left RUNNING
                rows = self.store.losses(self.sid)
                self.assertLessEqual(len(rows), 128)
                covered = set()
                for row in rows:
                    covered.update(range(row["seq_from"], row["seq_to"]))
                for first, last, _ in losses:
                    self.assertIn(first, covered)  # nothing reported was forgotten
                self.assertTrue(
                    all(r["reason"] in ("branch_limit", "coalesced") for r in rows)
                )

    def test_a_malformed_range_is_still_refused_and_changes_nothing(self):
        from dvr.tests import v2

        self.player.play(v2.original("restart"))
        generation = self.generation(self.observer.epochs[0])
        end = {
            "contract_version": "2.0",
            "type": "end",
            "session": self.sid,
            "proxy_generation": generation,
            "original_timeline_id": 0,
            "status": "FAILED",
            "confirmed_end": True,
            "failure": "x",
            "losses": [[5, 2, "branch_limit"]],
        }
        with self.assertRaisesRegex(Rejected, "invalid_status"):
            self.store.handle(end)
        self.assertEqual(
            self.store.generation(self.sid, generation)["state"], "STARTING"
        )
        self.assertEqual(self.store.losses(self.sid), [])


if __name__ == "__main__":
    unittest.main()
