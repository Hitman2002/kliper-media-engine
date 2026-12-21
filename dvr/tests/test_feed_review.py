"""F1.1: the independent review's reproductions (B-1..B-4 and extra findings)."""

import signal
import sqlite3
import tempfile
import threading
import time
import tracemalloc
import unittest
from pathlib import Path

from dvr import failpoint
from dvr import feed_journal as j
from dvr.catalog import Catalog
from dvr.recorder import Channel
from dvr.tests import v2
from dvr.tests.test_contract_v2 import CHANNEL_A, Capture, V2Case
from dvr.tests.test_dvr import make_ts
from dvr.wire import Record


class _Case(V2Case):
    def reopen(self):
        db = Catalog(self.storage.catalog_path)
        try:
            return db.session(self.sid)
        finally:
            db.close()


class DeadlineTest(_Case):
    def test_late_durable_confirmation_is_never_complete(self):
        """B-1: D=50 ms, recorder paused 10 ms, fdatasync ends at ~104 ms, recorder
        resumes at ~190 ms. The decision depends on when the writer saw durability."""
        self.player.play(v2.original("restart"))
        s = self.channel.writer
        w = s.feed
        s.feed_close_seconds = 0.05
        sync, hit = w._sync, failpoint.hit
        started = []

        def slow(fd):
            time.sleep(0.10)
            sync(fd)

        def on_e1(name):
            if name == "e1.intake_closed":
                started.append(time.monotonic())
                signal.setitimer(signal.ITIMER_REAL, 0.01)

        signal.signal(signal.SIGALRM, lambda *a: time.sleep(0.18))
        w._sync, failpoint.hit = slow, on_e1
        try:
            self.stop()
        finally:
            failpoint.hit = hit
            signal.signal(signal.SIGALRM, signal.SIG_DFL)
        self.assertTrue(w.closed_durable)  # it did become durable ...
        self.assertGreater(w.closed_at, w.deadline)  # ... after the deadline
        row = self.reopen()
        self.assertEqual(row["feed_closed"], 0)
        self.assertIsNone(row["feed_final_crc"])
        found = j.evidence(row, w.directory)
        self.assertEqual(found["reliability"], "unverified")
        self.assertIn("close_unconfirmed", found["reasons"])


class FinalBoundaryTest(_Case):
    def _stop_with_event_after(self, point):
        self.player.play(v2.original("restart"))
        s = self.channel.writer
        w = s.feed
        if point == "before_commit":
            hit = failpoint.hit

            def inject(name):
                if name == "e5.before_commit":
                    t = threading.Thread(
                        target=lambda: w.note(1, "unconfirmed", "offer_refused", 5, 6)
                    )
                    t.start()
                    t.join()

            failpoint.hit = inject
        else:  # after the in-transaction confirmation, before COMMIT
            confirm = w.confirm
            calls = []

            def late(**kw):
                result = confirm(**kw)
                calls.append(1)
                if len(calls) < 2:  # the first call is E4's; the second is E5's
                    return result
                t = threading.Thread(
                    target=lambda: w.note(1, "unconfirmed", "offer_refused", 5, 6)
                )
                t.start()
                t.join()
                return result

            w.confirm = late
            hit = failpoint.hit
        try:
            self.stop()
        finally:
            failpoint.hit = hit
        return w

    def test_event_before_the_commit_never_gives_complete(self):
        w = self._stop_with_event_after("before_commit")
        row = self.reopen()
        self.assertEqual(w.rejected_after_close, 1)
        self.assertNotEqual(j.evidence(row, w.directory)["reliability"], "complete")

    def test_a_call_behind_the_final_fence_is_stale_not_a_session_event(self):
        """The fence is the sealing confirm inside the E5 transaction; what comes
        after it is counted as stale and nothing ever corrects the verdict later."""
        w = self._stop_with_event_after("in_transaction")
        row = self.reopen()
        self.assertEqual(w.stale_after_seal, 1)
        self.assertEqual(w.rejected_after_close, 0)
        self.assertEqual(j.evidence(row, w.directory)["reliability"], "complete")
        self.assertFalse(j.read_journal(w.path).trailing)  # no corrective write

    def test_a_producer_in_flight_blocks_the_fence(self):
        self.player.play(v2.original("restart"))
        s = self.channel.writer
        w = s.feed
        s.feed_close_seconds = 0.3
        self.assertTrue(w.enter())  # the callback chain has started ...
        self.stop()  # ... and is still running at E1 and at the deadline
        w.leave()
        row = self.reopen()
        self.assertEqual(row["feed_closed"], 0)
        self.assertFalse(w.closed_durable)
        self.assertNotEqual(j.evidence(row, w.directory)["reliability"], "complete")


class MemoryTest(unittest.TestCase):
    def test_peak_from_construction_to_the_end_of_the_writer(self):
        gate, inside = threading.Event(), threading.Event()
        with tempfile.TemporaryDirectory() as root:
            tracemalloc.start()
            try:
                w = j.JournalWriter(root, "memory")
                original = w._write_all

                def block(fd, data):
                    if len(data) > 10000 and not gate.is_set():
                        inside.set()
                        gate.wait(10)
                    original(fd, data)

                w._write_all = block
                w.start()
                self.assertTrue(w.wait_open(3))
                with w.cv:
                    for i in range(1024):
                        w.note(
                            i % 300,
                            "unconfirmed",
                            "offer_refused",
                            9 * 10**9 + i,
                            9 * 10**9 + i + 10,
                        )
                self.assertTrue(inside.wait(3))
                for i in range(1024, 100000):
                    w.note(
                        i % 300,
                        "unconfirmed",
                        "offer_refused",
                        9 * 10**9 + i,
                        9 * 10**9 + i + 10,
                    )
                gate.set()
                w.close(5)
                w.thread.join()
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
        self.assertLessEqual(peak, 131072, peak)


class MemoryMatrixTest(unittest.TestCase):
    """B-3 (F1.2): peak from before the constructor to thread.join(), for timelines
    inside and outside the small-int cache, a full journal and a blocked write."""

    LIMIT, RESERVE = 131072, 125000

    def peak(self, timelines, full):
        gate, inside = threading.Event(), threading.Event()
        blocking = [not full]
        with tempfile.TemporaryDirectory() as root:
            tracemalloc.start()
            try:
                w = j.JournalWriter(root, "memory")
                original = w._write_all

                def block(fd, data):
                    if len(data) > 10000 and not gate.is_set() and blocking[0]:
                        inside.set()
                        gate.wait(10)
                    original(fd, data)

                w._write_all = block
                w.start()
                self.assertTrue(w.wait_open(3))
                if full:
                    n = 0
                    while w.size < j.DATA_LIMIT - 4000:
                        with w.cv:
                            for _ in range(1000):
                                w.note(
                                    timelines[n % len(timelines)],
                                    "unconfirmed",
                                    "offer_refused",
                                    n * 10,
                                    n * 10 + 5,
                                )
                                n += 1
                        time.sleep(0.15)
                    blocking[0] = True
                with w.cv:
                    for i in range(1024):
                        w.note(
                            timelines[i % len(timelines)],
                            "unconfirmed",
                            "offer_refused",
                            9 * 10**9 + i,
                            9 * 10**9 + i + 10,
                        )
                self.assertTrue(full or inside.wait(5))
                for i in range(1024, 100000):
                    w.note(
                        timelines[i % len(timelines)],
                        "unconfirmed",
                        "offer_refused",
                        9 * 10**9 + i,
                        9 * 10**9 + i + 10,
                    )
                gate.set()
                w.close(8)
                w.thread.join()
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            read = j.read_journal(w.path)
        self.assertEqual(len(read.envelopes), 256)
        order = [e[0] for e in read.envelopes]
        self.assertEqual(order, sorted(order))  # deterministic record order
        return peak

    def test_the_matrix_stays_under_the_limit_with_a_reserve(self):
        cases = {
            "0..299": (list(range(300)), False),
            "256 above the int cache": ([1000 + i for i in range(256)], False),
            "300 above the int cache": ([100000 + i * 7 for i in range(300)], False),
            "full journal": (list(range(300)), True),
            "full journal above cache": ([1000 + i for i in range(256)], True),
        }
        peaks = {}
        for name, (timelines, full) in cases.items():
            peaks[name] = self.peak(timelines, full)
            self.assertLessEqual(peaks[name], self.RESERVE, (name, peaks))


class FlagTest(unittest.TestCase):
    def test_unknown_flag_bit_is_unverified(self):
        with tempfile.TemporaryDirectory() as root:
            for flag in (1, 2, 4, 8, 0x10, 0x80):
                header, crc = j._header("edge", b"t" * 16, 101)
                for record in (
                    j._pack(j.T_OPEN, extra=101),
                    j._pack(j.T_FLAG, aux=flag),
                    j._pack(j.T_CLOSED, extra=3),
                ):
                    sealed, crc = j._seal(record, crc)
                    header += sealed
                p = Path(root) / "x.journal"
                p.write_bytes(header)
                s = dict(
                    id="edge",
                    feed_token=b"t" * 16,
                    feed_expected=1,
                    feed_closed=1,
                    feed_final_crc=crc,
                    feed_journal=p.name,
                    state="completed",
                )
                found = j.evidence(s, root)
                self.assertEqual(found["reliability"], "unverified", flag)

    def test_envelope_keeps_a_real_timestamp(self):
        with tempfile.TemporaryDirectory() as root:
            w = j.JournalWriter(root, "at")
            w.start()
            self.assertTrue(w.wait_open(3))
            with w.cv:
                for i in range(1100):
                    w.note(1, "unconfirmed", "offer_refused", i, i + 1)
            w.close(5)
            w.thread.join()
            read = j.read_journal(w.path)
            self.assertTrue(read.envelopes)
            self.assertTrue(all(e[4] > 0 for e in read.envelopes))


class MarkInSegmentTransactionTest(_Case):
    def test_first_attach_under_a_lock_adds_no_commit_on_the_record_path(self):
        """B-4: attaching mid-segment, the record() call that sees the journal
        become durable takes (almost) as long as without any observer."""
        data = make_ts(Path(self.tmp.name) / "x.ts", 4, offset=1000, size="1280x720")

        def run(observer, delay):
            self.stop()
            self.channel = Channel(
                CHANNEL_A, self.catalog, self.storage, self.settings, None
            )
            self.sid = self.start()
            s = self.channel.writer
            cap = Capture()
            lag = 0.0
            n = len(data) // 1316
            for i in range(n):
                if i == n // 6:
                    if observer:
                        self.channel.attach_observer(cap)
                        self.assertTrue(s.feed.wait_open(3))
                    db = sqlite3.connect(
                        self.storage.catalog_path,
                        isolation_level=None,
                        check_same_thread=False,
                    )
                    db.execute("BEGIN IMMEDIATE")
                    timer = threading.Timer(delay, lambda: db.execute("COMMIT"))
                    timer.start()
                    t0 = time.monotonic()
                self.channel.record(
                    Record(
                        0,
                        i,
                        1700000000000000 + i * 3000,
                        data[i * 1316 : (i + 1) * 1316],
                    )
                )
                if i == n // 6:
                    lag = time.monotonic() - t0
                    timer.join()
                    db.close()
                    if observer:  # the gate is closed until the segment commit
                        self.assertEqual(s.feed_phase, "opening")
                        self.assertFalse(cap.blocks)
            self.stop()
            return lag, s, cap

        for delay in (0.35, 3.0):
            control, _, _ = run(False, delay)
            lag, s, cap = run(True, delay)
            self.assertLess(abs(lag - control), 0.02, (delay, lag, control))
        row = self.catalog.session(self.sid)
        self.assertEqual(row["feed_expected"], 1)  # the mark rode a segment commit
        self.assertEqual(s.feed_phase, "closed")


if __name__ == "__main__":
    unittest.main()
