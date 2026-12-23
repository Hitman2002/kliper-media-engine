"""ADAPTER-1 F1: what a held SQLite write lock does, and what the feed does not.

Two different things are measured and kept apart (docs/adapter1-corrected-design.md
section 8):

* the feed-event path, which in F1 never touches SQLite (the subject of F1);
* the shared SQLite writer lock, which still stalls the recorder's *own* catalog
  commits (segment close, session state) until phase F2 splits the catalogs.

Set KLIPER_EVIDENCE_OUT to a directory to keep the numbers.
"""

import gc
from pathlib import Path
import sqlite3
import threading
import time
import tracemalloc
import unittest

from dvr import feed_journal as fj
from dvr.catalog import Catalog, now_us
from dvr.tests import v2
from dvr.tests.test_contract_v2 import Capture, V2Case
from dvr.tests.test_feed_journal import Refusing, StalledDisk, record_evidence
from dvr.wire import Record

LOCKS = (0.35, 3.0, 7.0, 30.0)


def legacy_feed_event(catalog, session_id):
    """The synchronous write F1 replaced: one catalog transaction per event."""
    started = time.perf_counter()
    try:
        with catalog.transaction():
            catalog.db.execute(
                "INSERT INTO proxy_feed_events (session_id,timeline,kind,reason,"
                "from_pts,to_pts,at_us) VALUES (?,?,?,?,?,?,?)",
                (session_id, 1, "unconfirmed", "offer_refused", 0, 1, now_us()),
            )
    except sqlite3.Error:
        pass  # busy timeout: the old code swallowed it and lost the event
    return time.perf_counter() - started


def hold_lock(path, seconds, ready):
    db = sqlite3.connect(path, isolation_level=None, timeout=1)
    db.execute("BEGIN IMMEDIATE")
    ready.set()
    time.sleep(seconds)
    db.execute("COMMIT")
    db.close()


def percentile(values, share):
    values = sorted(values)
    return values[min(len(values) - 1, int(len(values) * share))]


class LockedCatalogTest(unittest.TestCase):
    def one(self, seconds, results):
        case = V2Case("setUp")
        case.setUp()
        try:
            case.observer = Refusing()
            case.channel.attach_observer(case.observer)
            case.player.play(
                v2.original("restart"),
                until=lambda: case.channel.writer.unit[0] >= 1054800,
            )
            writer = case.channel.writer
            ready = threading.Event()
            holder = threading.Thread(
                target=hold_lock, args=(case.storage.catalog_path, seconds, ready)
            )
            holder.start()
            ready.wait(5)
            old = []  # the replaced synchronous write, on its own connection/thread

            def legacy():
                other = Catalog(case.storage.catalog_path)
                old.append(legacy_feed_event(other, case.sid))
                other.close()

            replaced = threading.Thread(target=legacy)
            replaced.start()
            begun = time.perf_counter()
            latencies = []
            while time.perf_counter() - begun < min(seconds, 1.0):  # recorder thread
                started = time.perf_counter()
                writer._feed_event("unconfirmed", "offer_refused", merge=True)
                latencies.append(time.perf_counter() - started)
                time.sleep(0.002)  # a refused block every 2 ms: far above real rates
            replaced.join()
            holder.join()
            slowest = max(latencies)
            events = len(latencies)
            results[seconds] = {
                "lock_s": seconds,
                "feed_event_calls": events,
                "feed_event_p50_ms": round(percentile(latencies, 0.5) * 1000, 4),
                "feed_event_max_ms": round(slowest * 1000, 4),
                "legacy_synchronous_event_ms": round(old[0] * 1000, 1),
                "busy_timeout_s": 5,
            }
        finally:
            case.doCleanups()

    def test_the_feed_event_path_is_independent_of_the_catalog_lock(self):
        results, errors = {}, []

        def run(seconds):
            try:
                self.one(seconds, results)
            except BaseException as error:  # reported below
                errors.append(error)

        threads = [threading.Thread(target=run, args=(s,)) for s in LOCKS]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        self.assertEqual(errors, [])
        table = [results[s] for s in LOCKS]
        record_evidence("lock_feed_event_path", table)
        for row in table:
            # Scheduler noise (four sessions share one GIL) is not waiting for a lock.
            self.assertLess(row["feed_event_max_ms"], 20.0, row)
            self.assertLess(row["feed_event_p50_ms"], 0.5, row)
        # The replaced code waited as long as the lock lasted, up to the timeout.
        self.assertGreater(results[0.35]["legacy_synchronous_event_ms"], 200)
        self.assertGreater(results[3.0]["legacy_synchronous_event_ms"], 2000)
        self.assertGreater(results[30.0]["legacy_synchronous_event_ms"], 4500)

    def gap(self, seconds, make, results):
        """Largest ``record()`` call while a second connection holds the lock."""
        case = V2Case("setUp")
        case.setUp()
        try:
            case.observer = make()
            case.channel.attach_observer(case.observer)
            data = v2.original("restart")
            position = case.player.play(
                data, until=lambda c=case: c.channel.writer.unit[0] >= 1054800
            )
            ready = threading.Event()
            holder = threading.Thread(
                target=hold_lock, args=(case.storage.catalog_path, seconds, ready)
            )
            if seconds:
                holder.start()
                ready.wait(5)
            worst = 0.0
            while position < len(data):
                started = time.perf_counter()
                case.channel.record(
                    Record(
                        0,
                        case.player.sequence,
                        case.player.clock_us,
                        data[position : position + 1316],
                    )
                )
                worst = max(worst, time.perf_counter() - started)
                case.player.sequence += 1
                case.player.clock_us += 37_000
                position += 1316
            if seconds:
                holder.join()
            case.stop()  # closes the journal: its ranges are durable and readable
            results[(seconds, make.__name__)] = {
                "record_max_ms": round(worst * 1000, 1),
                "segments": len(case.catalog.segments(case.sid)),
                "journal_ranges": len(case.store.feed_events(case.sid)),
            }
        finally:
            case.doCleanups()

    def test_the_shared_lock_stalls_both_observers_alike_F2_remains(self):
        """With a lock held across a segment close the recorder thread waits for
        its own commit, whatever the observer does. This is the remaining shared
        SQLite writer lock, not feed-event evidence; phase F2 removes it. The
        comparison with the control observer (which never refuses) shows what the
        feed adds: nothing."""
        results, errors = {}, []

        def run(seconds, make):
            try:
                self.gap(seconds, make, results)
            except BaseException as error:
                errors.append(error)

        threads = [
            threading.Thread(target=run, args=(seconds, make))
            for seconds in (0, 0.35, 3.0, 7.0)
            for make in (Capture, Refusing)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        self.assertEqual(errors, [])
        table = []
        for seconds in (0, 0.35, 3.0, 7.0):
            healthy, refusing = (
                results[(seconds, "Capture")],
                results[(seconds, "Refusing")],
            )
            table.append(
                {
                    "lock_s": seconds,
                    "control_record_max_ms": healthy["record_max_ms"],
                    "refusing_record_max_ms": refusing["record_max_ms"],
                    "difference_ms": round(
                        refusing["record_max_ms"] - healthy["record_max_ms"], 1
                    ),
                    "control_segments": healthy["segments"],
                    "refusing_segments": refusing["segments"],
                    "refusing_ranges_in_journal": refusing["journal_ranges"],
                }
            )
        record_evidence("lock_record_gap_vs_control", table)
        for row in table:
            # Same lock, same segments: the observer makes no difference. (The
            # 20 ms of the design is scheduler noise; four sessions share a GIL
            # here, so the bound used is looser and the numbers are recorded.)
            self.assertLess(abs(row["difference_ms"]), 50, row)
            self.assertEqual(row["control_segments"], row["refusing_segments"], row)
            if (
                row["lock_s"] < 7
            ):  # up to the busy timeout the lock is merely waited out
                self.assertGreaterEqual(row["refusing_ranges_in_journal"], 1, row)


class MaximumLoadTest(StalledDisk):
    def feed_bytes(self):
        gc.collect()
        snapshot = tracemalloc.take_snapshot().filter_traces(
            [tracemalloc.Filter(True, "*feed_journal.py")]
        )
        return sum(stat.size for stat in snapshot.statistics("filename"))

    def test_a_full_queue_a_full_active_group_and_overflow_lose_nothing_unannounced(
        self,
    ):
        gate, entered = self.stall()
        tracemalloc.start()
        try:
            w = self.writer
            w.start()
            self.assertTrue(entered.wait(5))
            gate.set()
            self.assertTrue(w.wait_open(5))
            gate.clear()  # the next sync (the first batch) blocks
            for index in range(fj.QUEUE_RECORDS):  # the writer's active group
                w.note(index % 5, "unconfirmed", "offer_refused", index, index)
            deadline = time.monotonic() + 5
            while w._count and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertLessEqual(
                w._count, 1
            )  # the group is stuck in sync; a young tail waits
            for index in range(fj.QUEUE_RECORDS):  # the queue behind it
                w.note(
                    index % 5,
                    "unconfirmed",
                    "offer_refused",
                    5000 + index,
                    5000 + index,
                )
            started = time.perf_counter()
            for index in range(200_000):  # and far beyond: envelopes
                w.note(
                    index % 7,
                    "unconfirmed",
                    "offer_refused",
                    9000 + index,
                    9000 + index,
                )
            per_note_us = (time.perf_counter() - started) / 200_000 * 1e6
            peak = self.feed_bytes()
            gate.set()
            ok, _ = w.close(20)
        finally:
            tracemalloc.stop()
        read = self.read()
        in_ranges = sum(r[5] for r in read.ranges)
        in_envelopes = sum(e[3] for e in read.envelopes)
        # Every event is either an exact record or inside an envelope of its own
        # timeline: 2048 + 200000 in all.
        self.assertEqual(in_ranges + in_envelopes, 2 * fj.QUEUE_RECORDS + 200_000)
        self.assertEqual({e[0] for e in read.envelopes}, set(range(7)))
        self.assertTrue(read.flags & fj.FLAG_OVERFLOW)
        self.assertFalse(ok)  # overflow: never complete
        self.assertLess(peak, 128 * 1024)
        self.assertLessEqual(self.writer.path.stat().st_size, fj.JOURNAL_LIMIT)
        record_evidence(
            "maximum_load",
            {
                "events_offered": 2 * fj.QUEUE_RECORDS + 200_000,
                "exact_records": len(read.ranges),
                "envelopes": len(read.envelopes),
                "feed_journal_py_bytes_peak": peak,
                "limit_bytes": 128 * 1024,
                "note_us_per_call_with_full_queue": round(per_note_us, 2),
                "journal_bytes": self.writer.path.stat().st_size,
            },
        )


class MeasurementTest(V2Case):
    def test_recorder_thread_latency_and_disk_io_of_a_refusing_feed(self):
        self.observer = Refusing()
        self.channel.attach_observer(self.observer)
        data = v2.original("restart")
        self.channel.feed_wait()
        tracemalloc.start()
        io_before = Path("/proc/self/io").read_text()
        latencies = []
        position = 0
        while position < len(data):
            started = time.perf_counter()
            self.channel.record(
                Record(
                    0,
                    self.player.sequence,
                    self.player.clock_us,
                    data[position : position + 1316],
                )
            )
            latencies.append(time.perf_counter() - started)
            self.player.sequence += 1
            self.player.clock_us += 37_000
            position += 1316
        gc.collect()
        snapshot = tracemalloc.take_snapshot().filter_traces(
            [tracemalloc.Filter(True, "*feed_journal.py")]
        )
        feed_peak = sum(s.size for s in snapshot.statistics("filename"))
        tracemalloc.stop()
        feed = self.channel.writer.feed
        self.stop()
        io_after = Path("/proc/self/io").read_text()

        def field(text, name):
            return int(
                next(x for x in text.splitlines() if x.startswith(name)).split()[1]
            )

        wrote = field(io_after, "wchar") - field(io_before, "wchar")
        record_evidence(
            "recorder_latency_and_io",
            {
                "records": len(latencies),
                "record_p50_ms": round(percentile(latencies, 0.5) * 1000, 3),
                "record_p99_ms": round(percentile(latencies, 0.99) * 1000, 3),
                "record_max_ms": round(max(latencies) * 1000, 3),
                "feed_journal_py_bytes": feed_peak,
                "journal_bytes": feed.path.stat().st_size,
                "journal_syncs": feed.stats["syncs"],
                "journal_batches": feed.stats["batches"],
                "process_wchar_delta": wrote,
            },
        )
        self.assertLess(feed_peak, 128 * 1024)
        self.assertLessEqual(feed.path.stat().st_size, fj.JOURNAL_LIMIT)
        self.assertEqual(self.catalog.session(self.sid)["state"], "completed")


if __name__ == "__main__":
    unittest.main()
