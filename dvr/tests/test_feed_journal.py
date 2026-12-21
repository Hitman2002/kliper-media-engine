"""ADAPTER-1 phase F1: the durable feed journal (docs/adapter1-corrected-design.md).

Sections: the journal itself (format, bounds, reader), the recorder protocol
(A1 start, A2 end), the 20 crash scenarios (real SIGKILL in a child process),
database locks, a really full disk, and the measurements that go into
docs/evidence/adapter1-f1/ (set KLIPER_EVIDENCE_OUT to a directory to write them).
"""

import json
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
import unittest
import uuid
import zlib

from fastapi.testclient import TestClient

from dvr import feed_journal as fj
from dvr.api import create_app
from dvr.catalog import Catalog
from dvr.tests import v2
from dvr.tests.test_contract_v2 import Capture, V2Case
from dvr.tests.test_dvr import AUTH, CHANNEL_A
from unittest import mock

UNSHARE = shutil.which("unshare")
EVIDENCE = os.environ.get("KLIPER_EVIDENCE_OUT")


def record_evidence(name, value):
    if EVIDENCE:
        Path(EVIDENCE).mkdir(parents=True, exist_ok=True)
        (Path(EVIDENCE) / f"{name}.json").write_text(json.dumps(value, indent=1))


def fixed(row, **changes):
    """A catalog row as the reader sees it once the session has ended."""
    return {**dict(row), "state": "completed", **changes}


class Refusing(Capture):
    def data(self, value):
        super().data(value)
        return len(self.blocks) < 3  # from the third block on: refused


class Journal(unittest.TestCase):
    """A bare JournalWriter in a temporary directory."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="fj", dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.sid = str(uuid.uuid4())
        self.writer = fj.JournalWriter(self.tmp.name, self.sid)

    def row(self, closed=None, **changes):
        w = self.writer
        base = {
            "id": self.sid,
            "state": "completed",
            "feed_expected": 1,
            "feed_token": w.token,
            "feed_journal": w.name,
            "feed_closed": 0 if closed is None else 1,
            "feed_final_crc": closed,
        }
        return {**base, **changes}

    def open(self):
        self.writer.start()
        self.assertTrue(self.writer.wait_open(5))

    def read(self):
        return fj.read_journal(self.writer.path)

    def evidence(self, **kw):
        return fj.evidence(self.row(**kw), self.tmp.name)


class FormatAndBoundsTest(Journal):
    def test_the_header_and_open_record_are_durable_before_open_is_reported(self):
        self.open()
        read = self.read()
        self.assertTrue(read.header_ok and read.opened)
        self.assertEqual(read.token, self.writer.token)
        self.assertEqual(self.writer.path.stat().st_size, fj.HEADER_SIZE + 48)
        self.assertGreaterEqual(self.writer.stats["syncs"], 1)

    def test_a_clean_close_gives_complete_only_with_the_catalog_confirmation(self):
        self.open()
        self.writer.note(1, "unconfirmed", "offer_refused", 100, 200)
        ok, crc = self.writer.close(5)
        self.assertTrue(ok)
        self.assertEqual(self.writer.confirm(), (True, crc))
        self.assertEqual(self.read().closed_crc, crc)
        self.assertEqual(self.evidence(closed=crc)["reliability"], "complete")
        self.assertEqual(self.evidence()["reasons"], ["close_unconfirmed"])
        self.assertEqual(
            self.evidence(closed=crc ^ 1)["reasons"], ["late_write"]
        )  # the catalog's CRC is not the journal's
        ranges = self.evidence(closed=crc)["ranges"]
        self.assertEqual((ranges[0]["from_pts"], ranges[0]["to_pts"]), (100, 200))

    def test_ranges_merge_only_inside_one_timeline_kind_and_reason(self):
        self.open()
        w = self.writer
        w.note(1, "unconfirmed", "offer_refused", 0, 10, merge=True)
        w.note(1, "unconfirmed", "offer_refused", 10, 20, merge=True)
        w.note(2, "unconfirmed", "offer_refused", 5, 9, merge=True)  # new timeline
        w.note(2, "unconfirmed", "observer_failed", 9, 12, merge=True)  # new reason
        w.note(2, "unconfirmed", "observer_failed", 12, 13, merge=False)  # not asked
        ok, _ = w.close(5)
        self.assertTrue(ok)
        got = [
            (r[0], r[2], r[3], r[4], r[5]) for r in self.read().ranges
        ]  # timeline, reason, from, to, events
        self.assertEqual(
            got,
            [(1, 1, 0, 20, 2), (2, 1, 5, 9, 1), (2, 2, 9, 12, 1), (2, 2, 12, 13, 1)],
        )

    def test_overflow_goes_into_per_timeline_envelopes_and_a_sticky_bit(self):
        w = self.writer  # not started: the queue fills and nothing drains it
        for index in range(fj.QUEUE_RECORDS):
            self.assertTrue(
                w.note(index % 2, "unconfirmed", "offer_refused", index, index)
            )
        self.assertEqual(w.flags, 0)
        w.note(7, "unconfirmed", "offer_refused", 5000, 5001)
        w.note(7, "unconfirmed", "offer_refused", 5002, 5003)
        w.note(8, "unconfirmed", "offer_refused", 9000, 9001)
        self.assertEqual(w.flags & fj.FLAG_OVERFLOW, fj.FLAG_OVERFLOW)
        self.assertEqual(
            [(t, e[:3]) for t, e in w.envelopes],
            [(7, (5000, 5003, 2)), (8, (9000, 9001, 1))],
        )  # timelines 7 and 8 are never merged

    def test_more_than_256_timelines_make_the_evidence_unverified(self):
        w = self.writer
        for index in range(fj.QUEUE_RECORDS):
            w.note(0, "unconfirmed", "offer_refused", index, index)
        for timeline in range(100, 100 + fj.MAX_TIMELINES + 5):
            w.note(timeline, "unconfirmed", "offer_refused", 1, 2)
        self.assertEqual(len(w.envelopes), fj.MAX_TIMELINES)
        self.assertTrue(w.flags & fj.FLAG_UNVERIFIED)
        self.assertEqual(w.unrecorded, 5)

    def test_memory_per_session_stays_under_128_KiB(self):
        import gc

        gc.collect()
        tracemalloc.start()
        try:
            base = tracemalloc.get_traced_memory()[0]
            w = fj.JournalWriter(self.tmp.name, self.sid)
            for index in range(fj.QUEUE_RECORDS):  # the memory ring, full
                w.note(index % 3, "unconfirmed", "offer_refused", index, index + 1)
            for timeline in range(1000, 1000 + fj.MAX_TIMELINES + 40):  # 256 envelopes
                w.note(timeline, "unconfirmed", "offer_refused", 1, 2)
            current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        used = peak - base
        record_evidence(
            "memory",
            {
                "bytes_peak_with_full_ring_and_256_envelopes": used,
                "limit_bytes": 128 * 1024,
                "upper_bound_reported_by_writer": w.memory_bytes(),
                "queue_records": fj.QUEUE_RECORDS,
                "record_bytes": fj.RECORD_SIZE,
            },
        )
        self.assertLess(used, 128 * 1024)
        self.assertLess(w.memory_bytes(), 128 * 1024)

    def test_the_file_never_passes_256_KiB_and_keeps_16_KiB_for_control_records(self):
        self.open()
        w = self.writer
        for index in range(7000):  # 336 KB of records, more than the 240 KiB of data
            w.note(1, "unconfirmed", "offer_refused", index, index)
            if w._count > 900:
                time.sleep(0.08)
        ok, _ = w.close(10)
        size = w.path.stat().st_size
        self.assertLessEqual(size, fj.JOURNAL_LIMIT)
        read = self.read()
        self.assertTrue(read.flags & fj.FLAG_OVERFLOW)
        self.assertTrue(read.envelopes)  # what did not fit is summarised
        self.assertFalse(ok)  # overflow: no CLOSED, the evidence stays unverified
        self.assertIn("overflow", self.evidence()["reasons"])
        record_evidence("journal_size", {"bytes": size, "limit": fj.JOURNAL_LIMIT})

    def test_events_after_close_are_counted_and_never_make_a_complete_journal(self):
        self.open()
        w = self.writer
        ok, crc = w.close(5)
        self.assertTrue(ok)
        self.assertFalse(w.note(1, "unconfirmed", "offer_refused", 1, 2))
        self.assertEqual(w.rejected_after_close, 1)
        self.assertEqual(w.confirm(), (False, None))  # E5 is refused
        self.assertEqual(self.read().ranges, [])  # and nothing was written

    def test_a_writer_that_cannot_create_the_file_never_blocks_or_raises(self):
        os.mkdir(self.writer.path)  # the name is taken
        started = time.monotonic()
        self.writer.start()
        self.assertFalse(self.writer.wait_open(5))
        self.assertTrue(self.writer.open_failed)
        self.assertLess(time.monotonic() - started, 2)
        self.assertTrue(self.writer.note(1, "unconfirmed", "offer_refused", 1, 2))


class ReaderTest(Journal):
    def closed(self):
        self.open()
        self.writer.note(1, "unconfirmed", "offer_refused", 1, 2)
        ok, crc = self.writer.close(5)
        self.assertTrue(ok)
        return crc

    def test_a_missing_journal_a_foreign_token_and_a_foreign_session(self):
        crc = self.closed()
        self.assertEqual(
            fj.evidence(
                self.row(closed=crc, feed_journal="feed-nope.journal"), self.tmp.name
            )["reasons"],
            ["journal_missing"],
        )
        self.assertEqual(
            self.evidence(closed=crc, feed_token=os.urandom(16))["reasons"],
            ["token_mismatch"],
        )
        self.assertEqual(
            self.evidence(closed=crc, id=str(uuid.uuid4()))["reasons"],
            ["token_mismatch"],
        )
        self.assertEqual(
            self.evidence(closed=crc, feed_journal="../../etc/passwd")["reasons"],
            ["journal_missing"],
        )

    def test_a_flipped_byte_ends_the_chain(self):
        crc = self.closed()
        raw = bytearray(self.writer.path.read_bytes())
        raw[fj.HEADER_SIZE + 48 + 20] ^= 0xFF  # inside the first RANGE record
        self.writer.path.write_bytes(raw)
        reasons = self.evidence(closed=crc)["reasons"]
        self.assertIn("torn_tail", reasons)
        self.assertNotIn("complete", reasons)

    def test_corrupt_or_incomplete_headers_are_unverified(self):
        crc = self.closed()
        raw = self.writer.path.read_bytes()
        for broken in (raw[:30], b"", b"\0" * 200, raw[:10] + b"XX" + raw[12:]):
            self.writer.path.write_bytes(broken)
            found = self.evidence(closed=crc)
            self.assertEqual(found["reliability"], "unverified")

    def test_a_partial_record_at_the_tail_is_a_torn_tail(self):
        self.open()
        with open(self.writer.path, "ab") as handle:
            handle.write(b"\x02" * 20)
        self.assertEqual(self.evidence()["reasons"], ["torn_tail", "restart"])

    def test_bytes_after_closed_are_a_late_write(self):
        crc = self.closed()
        for extra in (b"\x01", b"\x00" * 48, b"\xff" * 96):
            with open(self.writer.path, "ab") as handle:
                handle.write(extra)
            self.assertEqual(self.evidence(closed=crc)["reasons"], ["late_write"])

    def test_a_valid_record_chained_after_closed_is_also_a_late_write(self):
        crc = self.closed()
        raw, _ = fj._seal(fj._pack(fj.T_RANGE, 1, 1, 0, 1, 5, 6, 1), crc)
        with open(self.writer.path, "ab") as handle:
            handle.write(raw)
        self.assertEqual(self.evidence(closed=crc)["reasons"], ["late_write"])

    def test_a_shutdown_timeout_bit_survives_a_later_closed(self):
        self.open()
        w = self.writer
        # Build FLAG(SHUTDOWN_TIMEOUT) then CLOSED by hand, in chain order.
        raw = w.path.read_bytes()
        chain = zlib.crc32(raw[: fj._HEADER.size])
        crc = chain
        offset = fj.HEADER_SIZE
        while offset < len(raw):
            (crc,) = struct.unpack("<I", raw[offset + 44 : offset + 48])
            offset += 48
        flag, crc = fj._seal(fj._pack(fj.T_FLAG, aux=fj.FLAG_SHUTDOWN_TIMEOUT), crc)
        closed, crc = fj._seal(fj._pack(fj.T_CLOSED, extra=3), crc)
        with open(w.path, "ab") as handle:
            handle.write(flag + closed)
        found = self.evidence(closed=crc)
        self.assertEqual(found["reliability"], "unverified")
        self.assertIn("shutdown_timeout", found["reasons"])  # complete never erases it

    def test_the_reader_writes_nothing(self):
        crc = self.closed()
        before = (self.writer.path.read_bytes(), os.stat(self.writer.path).st_mtime_ns)
        for _ in range(3):
            self.evidence(closed=crc)
        self.assertEqual(
            before,
            (self.writer.path.read_bytes(), os.stat(self.writer.path).st_mtime_ns),
        )

    def test_pending_not_applicable_and_legacy(self):
        self.open()
        self.assertEqual(self.evidence(state="recording")["reliability"], "pending")
        self.assertEqual(
            self.evidence(feed_expected=0)["reliability"], "not_applicable"
        )
        legacy = self.evidence(feed_expected=None)
        self.assertEqual(
            (legacy["reliability"], legacy["reasons"]), ("unverified", ["legacy"])
        )


class StalledDisk(Journal):
    """The writer's fdatasync blocked by the test: a disk that has stopped."""

    def stall(self, only_after_close=False):
        gate = threading.Event()
        original = self.writer._sync
        entered = threading.Event()

        def blocked(fd):
            if not only_after_close or self.writer.close_requested:
                entered.set()
                gate.wait(30)
            return original(fd)

        self.writer._sync = blocked
        self.addCleanup(gate.set)
        return gate, entered


class WriterNeverBlocksTest(StalledDisk):
    def test_the_recorder_side_never_waits_for_the_disk_I7(self):
        gate, entered = self.stall()
        self.writer.start()
        self.assertTrue(entered.wait(5))  # S3 is blocked: the file is not durable
        self.assertFalse(self.writer.open_durable)
        worst = 0.0
        for index in range(20_000):
            started = time.perf_counter()
            self.writer.note(
                1, "unconfirmed", "offer_refused", index, index, merge=True
            )
            worst = max(worst, time.perf_counter() - started)
        self.assertLess(worst, 0.02)
        # The lock is free while the writer sits in fdatasync.
        self.assertTrue(self.writer.cv.acquire(timeout=0.5))
        self.writer.cv.release()
        record_evidence("note_latency_with_blocked_disk_ms", {"max": worst * 1000})
        gate.set()

    def test_close_gives_up_at_its_deadline_and_a_late_write_is_not_confirmed(self):
        self.open()
        gate, entered = self.stall(only_after_close=True)
        w = self.writer
        w.note(1, "unconfirmed", "offer_refused", 1, 2)
        started = time.monotonic()
        ok, crc = w.close(0.4)
        took = time.monotonic() - started
        self.assertFalse(ok)
        self.assertTrue(0.35 <= took < 1.0, took)
        self.assertTrue(w.abandoned)
        gate.set()  # the disk comes back; the writer finishes what it had begun
        w.thread.join(10)
        self.assertEqual(w.confirm(), (False, None))  # the timeout is final
        read = self.read()
        # Either a durable CLOSED (decided before the deadline) or the timeout bit:
        # never a confirmation.
        self.assertTrue(read.closed or read.flags & fj.FLAG_SHUTDOWN_TIMEOUT)


class Protocol(V2Case):
    """The recorder-side protocol with the real SessionWriter."""

    def row(self):
        return self.catalog.session(self.sid)

    def evidence(self):
        return fj.evidence(self.row(), self.storage.session_directory(self.sid))

    def segment_bytes(self):
        directory = self.storage.session_directory(self.sid)
        return [
            (s["name"], (directory / s["name"]).read_bytes())
            for s in self.catalog.segments(self.sid)
        ]

    def stall_journal(self, only_after_close=False):
        gate, entered = threading.Event(), threading.Event()
        writer = self.channel.writer.feed
        original = writer._sync

        def blocked(fd):
            if not only_after_close or writer.close_requested:
                entered.set()
                gate.wait(30)
            return original(fd)

        writer._sync = blocked
        self.addCleanup(gate.set)
        return gate, entered


class StartProtocolTest(Protocol):
    def test_a_new_session_is_marked_before_anything_is_offered_S1_to_S7(self):
        row = self.row()
        self.assertEqual(row["feed_expected"], 0)  # S1: not yet
        self.assertIsNone(row["feed_journal"])
        feed = self.channel.writer.feed
        self.assertIsNotNone(feed)
        self.assertEqual(self.channel.writer.feed_phase, "opening")
        self.channel.feed_wait()
        row = self.row()
        self.assertEqual(self.channel.writer.feed_phase, "active")
        self.assertEqual((row["feed_expected"], row["feed_journal"]), (1, feed.name))
        self.assertEqual(row["feed_token"], feed.token)
        self.assertTrue(feed.open_durable)
        self.assertEqual(row["feed_closed"], 0)

    def test_nothing_is_offered_while_the_journal_is_not_durable_I1(self):
        self.stop()  # the session of setUp, before any media
        gate = threading.Event()
        original = fj.JournalWriter._sync

        def blocked(writer, fd):  # S3 blocks: the journal is not durable
            gate.wait(30)
            return original(writer, fd)

        self.addCleanup(gate.set)
        with mock.patch.object(fj.JournalWriter, "_sync", blocked):
            self.sid = self.start()
            data = v2.original("restart")
            from dvr.catalog import now_us
            from dvr.wire import Record

            clock, sequence, position = now_us(), 0, 0

            def feed_until(limit):
                nonlocal clock, sequence, position
                while position < limit:
                    self.channel.record(
                        Record(0, sequence, clock, data[position : position + 1316])
                    )
                    sequence, clock, position = (
                        sequence + 1,
                        clock + 37_000,
                        position + 1316,
                    )

            feed_until(len(data) // 2)  # Player.play would wait for the gate
            self.assertEqual(self.channel.writer.feed_phase, "opening")
            self.assertEqual(self.observer.epochs, [])  # no announcement
            self.assertEqual(self.observer.blocks, [])  # no media
            self.assertEqual(self.row()["feed_expected"], 0)  # and no mark
            self.assertGreater(self.channel.writer.segment.bytes, 10_000)
            gate.set()
            self.channel.feed_wait()
            feed_until(len(data))
        self.stop()
        self.assertTrue(self.observer.blocks)  # it joined at the next keyframe
        self.assertEqual(self.evidence()["reliability"], "complete")

    def test_a_journal_that_cannot_be_created_leaves_the_session_without_a_feed(self):
        feed = self.channel.writer.feed
        self.channel.writer.feed = None  # discard the real one, then simulate failure
        os.makedirs(self.storage.session_directory(self.sid), exist_ok=True)
        broken = fj.JournalWriter(self.storage.session_directory(self.sid), self.sid)
        os.mkdir(broken.path)
        self.channel.writer.feed = broken
        self.channel.writer.feed_phase = "opening"
        broken.start()
        self.channel.feed_wait()
        self.assertEqual(self.channel.writer.feed_phase, "refused")
        self.assertIsNone(self.channel.writer.observer)
        self.assertEqual(self.row()["feed_expected"], 0)  # never activated
        self.assertEqual(self.evidence()["reliability"], "not_applicable")
        feed.close(1)

    def test_a_session_with_a_mark_from_an_earlier_run_gets_no_new_feed(self):
        self.channel.feed_wait()
        self.channel.writer.release_feed()
        again = type(self.channel)(
            CHANNEL_A,
            self.catalog,
            self.storage,
            self.settings,
            Capture(),
        )
        again.control()
        self.assertIsNone(again.writer.observer)  # feed_expected is already 1
        self.assertEqual(again.writer.feed_phase, "off")

    def test_a_catalog_from_before_f1_is_migrated_and_old_sessions_stay_legacy(self):
        self.channel.feed_wait()
        self.channel.writer.release_feed()
        self.catalog.close()
        raw = sqlite3.connect(self.storage.catalog_path)
        for name in (
            "feed_expected",
            "feed_token",
            "feed_journal",
            "feed_closed",
            "feed_final_crc",
        ):
            raw.execute(f"ALTER TABLE sessions DROP COLUMN {name}")
        raw.commit()
        raw.close()
        self.catalog = Catalog(self.storage.catalog_path)
        self.addCleanup(self.catalog.close)
        row = self.row()
        self.assertIsNone(row["feed_expected"])
        self.assertEqual(row["feed_closed"], 0)
        found = fj.evidence(fixed(row), self.storage.session_directory(self.sid))
        self.assertEqual(
            (found["reliability"], found["reasons"]), ("unverified", ["legacy"])
        )


class EndProtocolTest(Protocol):
    def test_a_healthy_session_ends_complete_with_feed_closed_E1_to_E5(self):
        self.player.play(v2.original("restart"))
        self.stop()
        row = self.row()
        self.assertEqual((row["state"], row["feed_closed"]), ("completed", 1))
        self.assertIsNotNone(row["feed_final_crc"])
        self.assertEqual(
            self.evidence(), {"reliability": "complete", "reasons": [], "ranges": []}
        )
        self.assertEqual(self.channel.writer is None or True, True)

    def test_the_observer_is_detached_and_flushed_before_intake_closes_E1(self):
        self.player.play(v2.original("restart"))
        writer = self.channel.writer
        order = []
        feed = writer.feed
        original_close = feed.close
        feed.close = lambda timeout: (
            order.append(("close", writer.observer is None, len(self.observer.ended))),
            original_close(timeout),
        )[1]
        self.stop()
        # At E1 the observer was already ended (flushed, epoch ended) and detached.
        self.assertEqual(order, [("close", True, 1)])

    def test_all_events_between_E3_and_E5_are_either_recorded_or_counted(self):
        """Nothing legitimate can arrive after E1: the observer is gone. A caller
        that still tries is counted, and a journal with such a count is refused
        at E5 (it would not read ``complete``)."""
        self.player.play(v2.original("restart"))
        writer = self.channel.writer
        feed = writer.feed
        writer.close_segment()
        writer._end_epoch()
        crc = writer.feed_finish(confirm=True)  # E1-E4
        self.assertIsNotNone(crc)
        self.assertFalse(writer._observe("data", b"x"))  # no observer: nothing
        self.assertFalse(feed.note(1, "unconfirmed", "offer_refused", 1, 2))  # rejected
        self.assertEqual(feed.rejected_after_close, 1)
        self.assertEqual(feed.confirm(), (False, None))
        self.assertEqual(fj.read_journal(feed.path).ranges, [])

    def test_a_refused_range_is_in_the_journal_and_the_api(self):
        self.observer = Refusing()
        self.channel.attach_observer(self.observer)
        self.player.play(v2.original("restart"))
        self.stop()
        found = self.evidence()
        self.assertEqual(found["reliability"], "complete")  # exactly known losses
        self.assertEqual([r["reason"] for r in found["ranges"]], ["offer_refused"])
        client = TestClient(create_app(self.settings))
        body = client.get(f"/api/v1/sessions/{self.sid}", headers=AUTH).json()
        self.assertEqual(body["proxy_loss_evidence"]["reliability"], "complete")
        self.assertEqual(
            body["proxy_loss_evidence"]["ranges"][0]["reason"], "offer_refused"
        )
        self.assertEqual(body["original_media"]["availability"], "available")
        self.assertIn("proxy_media", body)
        feed_events = client.get(
            f"/api/v1/sessions/{self.sid}/proxy/generations", headers=AUTH
        ).json()["feed_events"]
        self.assertEqual([e["reason"] for e in feed_events], ["offer_refused"])

    def test_existing_api_fields_keep_name_type_and_value(self):
        self.player.play(v2.original("restart"))
        self.stop()
        client = TestClient(create_app(self.settings))
        body = client.get(f"/api/v1/sessions/{self.sid}", headers=AUTH).json()
        old = {
            "recording_session_id", "channel_id", "external_event_id", "assignment_id",
            "state", "health", "created_at", "started_at", "ended_at", "available_from",
            "available_until", "duration_seconds", "size_bytes", "segment_count",
            "storage", "original_dvr_url", "proxy_dvr_url", "discontinuities",
            "has_gaps", "error", "archive",
        }  # fmt: skip
        new = {"original_media", "proxy_media", "proxy_loss_evidence"}
        self.assertEqual(set(body), old | new)  # additive only
        self.assertEqual(body["state"], "completed")
        self.assertEqual(body["archive"], {"state": "none", "error": None})
        self.assertEqual(body["segment_count"], 3)
        self.assertEqual(body["health"], "ok")

    def test_a_timeout_is_final_and_a_late_closed_never_triggers_E5(self):
        """A2.6: the deadline passes while CLOSED is being written; the writer
        finishes it later (durable) and the process may even crash then."""
        self.player.play(v2.original("restart"))
        writer = self.channel.writer
        writer.feed_close_seconds = 0.3
        gate, entered = self.stall_journal(only_after_close=True)
        self.stop()  # E4 times out
        self.assertEqual(self.row()["state"], "completed")  # the session ended anyway
        self.assertEqual(self.row()["feed_closed"], 0)
        gate.set()
        writer.feed.thread.join(10)
        self.assertTrue(writer.feed.closed_durable)  # the late CLOSED is on disk...
        time.sleep(0.3)
        self.assertEqual(self.row()["feed_closed"], 0)  # ...and nothing confirmed it
        found = self.evidence()
        self.assertEqual(found["reliability"], "unverified")
        self.assertEqual(found["reasons"], ["close_unconfirmed"])

    def test_a_timeout_with_unwritten_data_leaves_the_timeout_bit_A2_7(self):
        self.observer = Refusing()
        self.channel.attach_observer(self.observer)
        self.player.play(v2.original("restart"))
        writer = self.channel.writer
        writer.feed_close_seconds = 0.3
        gate, entered = self.stall_journal(only_after_close=True)
        self.stop()
        gate.set()
        writer.feed.thread.join(10)
        found = self.evidence()
        self.assertEqual(found["reliability"], "unverified")
        self.assertIn("shutdown_timeout", found["reasons"])
        self.assertEqual(self.row()["feed_closed"], 0)

    def test_stopping_the_recorder_without_stopping_the_session_is_close_unconfirmed(
        self,
    ):
        self.player.play(v2.original("restart"))
        self.channel.shutdown()
        self.assertEqual(self.row()["feed_closed"], 0)
        self.assertEqual(
            fj.evidence(fixed(self.row()), self.storage.session_directory(self.sid))[
                "reasons"
            ],
            ["close_unconfirmed"],
        )


class OriginalIsUntouchedTest(Protocol):
    def segments_with(self, observer, stall=False):
        self.setUp()
        self.observer = observer
        self.channel.attach_observer(observer)
        gate = None
        if stall:
            gate, _ = self.stall_journal()
        self.player.channel.feed_wait = lambda timeout=5.0: None
        self.player.play(v2.original("restart"))
        if gate:
            gate.set()
        self.stop()
        return self.segment_bytes()

    def test_segments_are_byte_identical_with_every_kind_of_feed(self):
        none = self.segments_with(None)
        healthy = self.segments_with(Capture())
        refusing = self.segments_with(Refusing())
        stalled = self.segments_with(Capture(), stall=True)
        self.assertEqual(len(none), 3)
        for other in (healthy, refusing, stalled):
            self.assertEqual(none, other)  # names and bytes


class MonotonyTest(Journal):
    """Section 8, criterion 7 / invariant I5: no order of records yields more
    than the records justify."""

    PARTS = ("range", "flag", "envelope", "closed")

    def build(self, order):
        """A journal whose records follow ``order``; returns the CLOSED crc."""
        w = self.writer
        w.path.parent.mkdir(exist_ok=True)
        head, crc = fj._header(self.sid, w.token, 1)
        data, closed_crc = bytearray(head), None
        opened, crc = fj._seal(fj._pack(fj.T_OPEN, extra=1), crc)
        data += opened
        makers = {
            "range": fj._pack(fj.T_RANGE, 1, 1, 0, 1, 10, 20, 1),
            "flag": fj._pack(fj.T_FLAG, aux=fj.FLAG_SHUTDOWN_TIMEOUT),
            "envelope": fj._pack(fj.T_ENVELOPE, 0, 0, 0, 1, 30, 40, 5),
            "closed": fj._pack(fj.T_CLOSED, extra=9),
        }
        for part in order:
            sealed, crc = fj._seal(makers[part], crc)
            data += sealed
            if part == "closed":
                closed_crc = crc
        w.path.write_bytes(data)
        return closed_crc

    def test_complete_only_when_nothing_but_ranges_precede_the_last_closed(self):
        import itertools

        checked = 0
        for size in range(1, 5):
            for order in itertools.permutations(self.PARTS, size):
                crc = self.build(order)
                found = self.evidence(closed=crc)
                expect_complete = (
                    order[-1] == "closed"
                    and order.count("closed") == 1
                    and "flag" not in order
                    and "envelope" not in order
                )
                self.assertEqual(
                    found["reliability"] == "complete", expect_complete, (order, found)
                )
                if "flag" in order:
                    self.assertIn("shutdown_timeout", found["reasons"], order)
                if "envelope" in order:
                    self.assertIn("overflow", found["reasons"], order)
                checked += 1
        self.assertEqual(checked, 64)

    def test_an_unconfirmed_or_mismatched_catalog_never_completes_any_order(self):
        import itertools

        for order in itertools.permutations(self.PARTS, 4):
            crc = self.build(order)
            for bad in (None, crc ^ 5 if crc else 5):
                found = fj.evidence(
                    self.row(feed_closed=1 if bad else 0, feed_final_crc=bad),
                    self.tmp.name,
                )
                self.assertNotEqual(found["reliability"], "complete", (order, bad))


class InvariantsTest(Protocol):
    """I1-I8 of docs/adapter1-corrected-design.md section 13, one place."""

    def test_I1_nothing_offered_before_journal_and_mark_are_durable(self):
        # Proven end to end by the crash tests (offered == 0 before S6) and by
        # StartProtocolTest.test_nothing_is_offered_while_the_journal_is_not_durable_I1.
        self.assertEqual(self.observer.epochs, [])
        self.assertEqual(self.channel.writer.feed_phase, "opening")

    def test_I2_a_journal_is_found_only_through_the_mark(self):
        self.channel.feed_wait()
        directory = self.storage.session_directory(self.sid)
        own = self.row()["feed_journal"]
        other = fj.JournalWriter(directory, self.sid)  # same session, other token
        other.start()
        self.assertTrue(other.wait_open(5))
        other.close(5)
        self.stop()
        self.assertNotEqual(other.name, own)
        found = self.evidence()
        self.assertEqual(found["reliability"], "complete")  # the stray one is ignored
        stray = fj.evidence({**dict(self.row()), "feed_journal": other.name}, directory)
        self.assertEqual(stray["reasons"], ["token_mismatch"])  # and cannot be adopted

    def test_I3_complete_needs_every_condition(self):
        self.player.play(v2.original("restart"))
        self.stop()
        row = fixed(self.row())
        directory = self.storage.session_directory(self.sid)
        self.assertEqual(fj.evidence(row, directory)["reliability"], "complete")
        for change in (
            {"feed_expected": None},
            {"feed_token": os.urandom(16)},
            {"feed_journal": None},
            {"feed_closed": 0},
            {"feed_final_crc": 1},
            {"id": str(uuid.uuid4())},
        ):
            found = fj.evidence({**row, **change}, directory)
            self.assertNotEqual(found["reliability"], "complete", change)

    def test_I4_feed_closed_is_written_once_and_only_by_the_stop_path(self):
        self.player.play(v2.original("restart"))
        self.assertEqual(self.row()["feed_closed"], 0)  # not by the feed itself
        self.stop()
        self.assertEqual(self.row()["feed_closed"], 1)
        crc = self.row()["feed_final_crc"]
        with self.catalog.transaction():  # a second attempt changes nothing
            done = self.catalog.db.execute(
                "UPDATE sessions SET feed_closed=1, feed_final_crc=? "
                "WHERE id=? AND feed_expected=1 AND feed_closed=0",
                (crc ^ 7, self.sid),
            )
        self.assertEqual(done.rowcount, 0)
        self.assertEqual(self.row()["feed_final_crc"], crc)

    def test_I4_the_shutdown_path_never_writes_feed_closed(self):
        self.player.play(v2.original("restart"))
        self.channel.writer.release_feed()  # recorder shutdown / hand-over
        self.assertEqual(self.row()["feed_closed"], 0)
        self.assertIsNone(self.row()["feed_final_crc"])

    def test_I5_flag_bits_only_accumulate(self):
        w = fj.JournalWriter("/tmp", self.sid)
        seen = 0
        for _ in range(3):
            for index in range(fj.QUEUE_RECORDS + 3):
                w.note(1, "unconfirmed", "offer_refused", index, index)
            self.assertEqual(w.flags & seen, seen)
            seen = w.flags
        self.assertTrue(seen & fj.FLAG_OVERFLOW)
        # the permutation test above covers the reader side

    def test_I6_errors_crashes_and_timeouts_give_only_unverified(self):
        # Writer failure, timeout and crash: CrashTests, StalledDisk, ENOSPC. Here
        # the cheapest: a journal that cannot be created.
        directory = self.storage.session_directory(self.sid)
        broken = fj.JournalWriter(directory, self.sid)
        os.mkdir(broken.path)
        broken.start()
        self.assertFalse(broken.wait_open(5))
        self.assertEqual(broken.close(1), (False, None))
        self.assertEqual(broken.confirm(), (False, None))

    def test_I7_the_lock_is_free_while_the_writer_does_io(self):
        # WriterNeverBlocksTest measures it with a blocked fdatasync; here the
        # structural guarantee: the module has no I/O call inside a `with self.cv`.
        import ast
        import inspect

        tree = ast.parse(inspect.getsource(fj))
        bad = {"write", "fdatasync", "fsync", "_write_all", "_sync", "sleep", "open"}
        for node in ast.walk(tree):
            if isinstance(node, ast.With) and any(
                "cv" in ast.unparse(item.context_expr) for item in node.items
            ):
                for inner in ast.walk(node):
                    if isinstance(inner, ast.Call):
                        name = ast.unparse(inner.func).split(".")[-1]
                        self.assertNotIn(name, bad, ast.unparse(node)[:80])

    def test_I8_a_single_appender_never_rewrites(self):
        import fcntl

        self.channel.feed_wait()
        feed = self.channel.writer.feed
        before = feed.path.read_bytes()
        fd = os.open(feed.path, os.O_RDONLY)
        try:
            with self.assertRaises(BlockingIOError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # a second appender
        finally:
            os.close(fd)
        self.observer = Refusing()
        self.channel.attach_observer(self.observer)
        self.player.play(v2.original("restart"))
        self.stop()
        after = feed.path.read_bytes()
        self.assertTrue(after.startswith(before))  # appended, never rewritten
        self.assertGreater(len(after), len(before))


class IndependentFactsTest(Protocol):
    def test_original_without_evidence_and_evidence_without_original(self):
        client = TestClient(create_app(self.settings))
        # A feed that ended cleanly but a session without any media.
        self.channel.feed_wait()
        self.stop()
        empty = client.get(f"/api/v1/sessions/{self.sid}", headers=AUTH).json()
        self.assertEqual(empty["original_media"]["availability"], "none")
        self.assertEqual(empty["proxy_loss_evidence"]["reliability"], "complete")
        # Media available, evidence unverified (a legacy session).
        self.sid = self.start()
        self.player.play(v2.original("restart"))
        self.stop()
        with self.catalog.transaction():
            self.catalog.db.execute(
                "UPDATE sessions SET feed_expected=NULL WHERE id=?", (self.sid,)
            )
        full = client.get(f"/api/v1/sessions/{self.sid}", headers=AUTH).json()
        self.assertEqual(full["original_media"]["availability"], "available")
        self.assertEqual(full["proxy_loss_evidence"]["reliability"], "unverified")
        self.assertEqual(full["proxy_loss_evidence"]["reasons"], ["legacy"])


class NoSqliteInTheFeedPathTest(Protocol):
    def test_the_journal_module_has_no_sqlite_and_the_old_table_is_not_written(self):
        import inspect

        source = inspect.getsource(fj)
        self.assertNotIn("sqlite", source)  # the journal never opens a database
        self.observer = Refusing()
        self.channel.attach_observer(self.observer)
        actions = []

        def authorizer(action, arg1, arg2, database, source):
            actions.append((action, arg1))
            return sqlite3.SQLITE_OK

        self.catalog.db.set_authorizer(authorizer)
        self.player.play(v2.original("restart"))
        self.stop()
        self.catalog.db.set_authorizer(None)
        inserted = {arg for action, arg in actions if action == sqlite3.SQLITE_INSERT}
        self.assertNotIn("proxy_feed_events", inserted)
        self.assertEqual(self.catalog.all("SELECT * FROM proxy_feed_events"), [])
        self.assertTrue(self.store.feed_events(self.sid))  # yet the evidence exists


# -- the 20 crash scenarios ---------------------------------------------------


class CrashCase(unittest.TestCase):
    def run_child(self, failpoint=None, mode="healthy", **extra_env):
        tmp = tempfile.mkdtemp(prefix="crash", dir="/tmp")
        self.addCleanup(shutil.rmtree, tmp, True)
        root = f"{tmp}/r"
        env = {**os.environ, **extra_env}
        env.pop("KLIPER_FAILPOINT", None)
        if failpoint:
            env["KLIPER_FAILPOINT"] = failpoint
        done = subprocess.run(
            [sys.executable, "-m", "dvr.tests.feed_crash", root, mode],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if failpoint:
            self.assertEqual(done.returncode, -9, done.stderr[-2000:])  # real SIGKILL
        else:
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        return self.inspect(root)

    def inspect(self, root):
        from dvr.storage import Storage

        storage = Storage(root, 1 << 30, 0)
        catalog = Catalog(storage.catalog_path)
        self.addCleanup(catalog.close)
        row = catalog.all("SELECT * FROM sessions")[0]
        directory = storage.session_directory(row["id"])
        offered = Path(root + ".offered")
        return {
            "row": row,
            "directory": directory,
            "journals": sorted(p.name for p in directory.glob("feed-*.journal")),
            "offered": offered.stat().st_size if offered.exists() else 0,
            "evidence": fj.evidence(fixed(row), directory),
        }

    def expect(self, got, reliability, reason=None, *, expected=None, offered=None):
        found = got["evidence"]
        self.assertEqual(found["reliability"], reliability, found)
        if reason:
            self.assertIn(reason, found["reasons"], found)
        if expected is not None:
            self.assertEqual(got["row"]["feed_expected"], expected)
        if offered == 0:
            self.assertEqual(got["offered"], 0)  # I1: nothing before the mark


SCENARIOS = {}  # id -> what was reproduced (filled by the tests below)
NOT_RUN = {}  # id -> why a scenario could not run here (never counted as reproduced)


def scenario(name):
    def wrap(function):
        def run(self):
            function(self)
            SCENARIOS[name] = "reproduced"

        run.__name__ = function.__name__
        return run

    return wrap


class A1CrashTest(CrashCase):
    """Start protocol: killed after each durable step."""

    @scenario("A1.1")
    def test_A1_1_s1(self):
        got = self.run_child("s1.token")
        self.expect(got, "not_applicable", expected=0, offered=0)
        self.assertEqual(got["journals"], [])

    @scenario("A1.2")
    def test_A1_2_s2(self):
        for point in ("s2.created", "s2.header_written"):
            got = self.run_child(point)
            self.expect(got, "not_applicable", expected=0, offered=0)
            self.assertEqual(len(got["journals"]), 1)  # an orphan: never adopted
            self.assertIsNone(got["row"]["feed_journal"])

    @scenario("A1.3")
    def test_A1_3_s3(self):
        got = self.run_child("s3.file_synced")
        self.expect(got, "not_applicable", expected=0, offered=0)

    @scenario("A1.4")
    def test_A1_4_s4(self):
        got = self.run_child("s4.dir_synced")
        self.expect(got, "not_applicable", expected=0, offered=0)
        self.assertEqual(len(got["journals"]), 1)  # a valid journal without a mark
        self.assertIsNone(got["row"]["feed_journal"])

    @scenario("A1.5")
    def test_A1_5_s6(self):
        before = self.run_child("s6.before_mark")
        self.expect(before, "not_applicable", expected=0, offered=0)
        after = self.run_child("s6.mark_committed")  # the commit was durable
        self.expect(after, "unverified", "restart", expected=1, offered=0)

    @scenario("A1.6")
    def test_A1_6_s7(self):
        got = self.run_child("s6.mark_committed")  # mark durable, gate not yet open
        self.expect(got, "unverified", "restart", expected=1, offered=0)
        self.assertEqual(got["row"]["feed_journal"], got["journals"][0])

    @scenario("A1.7")
    def test_A1_7_mid_feed(self):
        got = self.run_child("w.batch_durable", mode="refuse")
        self.expect(got, "unverified", "restart", expected=1)
        self.assertGreater(got["offered"], 0)  # the feed was running
        self.assertTrue(got["evidence"]["ranges"])  # what was durable is visible

    @scenario("A1.8")
    def test_A1_8_deleted(self):
        got = self.run_child()
        (got["directory"] / got["journals"][0]).unlink()
        found = fj.evidence(fixed(got["row"]), got["directory"])
        self.assertEqual(
            (found["reliability"], found["reasons"]),
            ("unverified", ["journal_missing"]),
        )

    @scenario("A1.9")
    def test_A1_9_foreign(self):
        first, second = self.run_child(), self.run_child()
        foreign = first["directory"] / first["journals"][0]
        own = second["directory"] / second["journals"][0]
        shutil.copy(foreign, own)  # a journal of another session under our name
        found = fj.evidence(fixed(second["row"]), second["directory"])
        self.assertEqual(
            (found["reliability"], found["reasons"]), ("unverified", ["token_mismatch"])
        )

    @scenario("A1.10")
    def test_A1_10_legacy(self):
        got = self.run_child()
        row = dict(got["row"], feed_expected=None, feed_journal=None, feed_token=None)
        found = fj.evidence(fixed(row), got["directory"])
        self.assertEqual(
            (found["reliability"], found["reasons"]), ("unverified", ["legacy"])
        )


class A2CrashTest(CrashCase):
    """End protocol: killed after each durable step."""

    @scenario("A2.1")
    def test_A2_1_e1(self):
        for point in ("e1.intake_closed", "e3.before_closed_write"):
            self.expect(self.run_child(point), "unverified", "restart", expected=1)

    @scenario("A2.2")
    def test_A2_2_torn(self):
        got = self.run_child("e3.closed_half")  # half of CLOSED reached the file
        self.expect(got, "unverified", "torn_tail", expected=1)

    @scenario("A2.3")
    def test_A2_3_e3(self):
        for point in ("e3.closed_written", "e3.closed_durable"):
            got = self.run_child(point)
            self.expect(got, "unverified", "close_unconfirmed", expected=1)
            self.assertEqual(got["row"]["feed_closed"], 0)

    @scenario("A2.4")
    def test_A2_4_e5(self):
        before = self.run_child("e5.before_commit")
        self.expect(before, "unverified", "close_unconfirmed")
        after = self.run_child("e5.committed")
        self.expect(after, "complete")  # atomic: one or the other, both safe

    def test_B2_crash_right_after_e5_with_a_late_event(self):
        # F1.1: no corrective write exists to be lost. Rogue event before the fence:
        got = self.run_child("e5.committed", mode="rogue_before_fence")
        self.assertNotEqual(got["evidence"]["reliability"], "complete", got)
        self.assertEqual(got["row"]["feed_closed"], 0)
        # A producer still in flight at E1, delayed beyond the deadline, disk blocked:
        got = self.run_child("e5.committed", mode="inflight_stuck")
        self.assertNotEqual(got["evidence"]["reliability"], "complete", got)
        self.assertEqual(got["row"]["feed_closed"], 0)

    def test_B2_concurrent_callback_result_survives_sigkill_after_e5(self):
        got = self.run_child("e5.committed", mode="concurrent_callback")
        reasons = [r["reason"] for r in got["evidence"]["ranges"]]
        self.assertIn("offer_refused", reasons, got["evidence"])  # not dropped
        self.covered(got)  # and the whole 18-frame block, not a single point
        self.assertNotIn("stale", str(got["evidence"]))
        self.assertEqual(got["row"]["feed_closed"], 1)  # the fence itself held

    def covered(self, got, low=1_018_800, high=1_080_000):
        """Every 90 kHz frame PTS of the 18-frame block lies in a recorded range."""
        ranges = got["evidence"]["ranges"]
        for pts in range(low, high + 1, 3600):
            self.assertTrue(
                any(r["from_pts"] <= pts <= r["to_pts"] for r in ranges),
                (pts, ranges),
            )

    def test_B2_whole_refused_block_is_covered_after_sigkill_at_e5(self):
        for mode in ("serial_block", "serial_raise", "serial_second_chunk"):
            got = self.run_child("e5.committed", mode=mode)
            self.covered(got)
            self.assertEqual(got["row"]["feed_closed"], 1, mode)

    def test_B2_real_b_frame_blocks_are_covered_after_sigkill_at_e5(self):
        # F1.4: a real recorded stream with reordered B-frames, every block refused,
        # SIGKILL right after E5. The parent reads what the observer was offered.
        from dvr.tests.test_feed_pts_cover import synthetic

        for codec, kind in (("h264", "pyramid"), ("hevc", "hierarchical")):
            with self.subTest(codec=codec, gop=kind):
                tmp = tempfile.mkdtemp(prefix="bfr", dir="/tmp")
                self.addCleanup(shutil.rmtree, tmp, True)
                source = Path(tmp) / "in.ts"
                source.write_bytes(synthetic(kind, codec))
                got = self.run_child(
                    "e5.committed", mode="bframes", KLIPER_TEST_TS=str(source)
                )
                self.assertEqual(got["row"]["feed_closed"], 1)
                self.assertEqual(got["evidence"]["reliability"], "complete")
                log = Path(got["directory"].parents[1].as_posix() + ".pts")
                self.assertTrue(log.exists(), log)
                chunks = [json.loads(line) for line in log.read_text().splitlines()]
                self.assertTrue(any(c and max(c) != c[-1] for c in chunks))
                ranges = got["evidence"]["ranges"]
                for chunk in chunks:
                    for pts in chunk:
                        self.assertTrue(
                            any(r["from_pts"] <= pts <= r["to_pts"] for r in ranges),
                            (pts, ranges),
                        )

    @scenario("A2.5")
    def test_A2_5_done(self):
        got = self.run_child()
        self.expect(got, "complete", expected=1)
        self.assertEqual(got["row"]["feed_closed"], 1)
        self.assertEqual(got["evidence"]["reasons"], [])

    @scenario("A2.6")
    def test_A2_6_timeout_then_late_closed_then_crash(self):
        # The deadline passes while CLOSED is stalled; CLOSED becomes durable
        # late and the process dies at that very moment.
        got = self.run_child("e3.closed_durable", mode="timeout_late")
        self.expect(got, "unverified", "close_unconfirmed")
        self.assertEqual(got["row"]["feed_closed"], 0)  # the timeout was final
        self.assertEqual(got["row"]["state"], "completed")  # the session ended

    @scenario("A2.7")
    def test_A2_7_timeout_bit(self):
        # Unwritten ranges stall at close: the writer is abandoned, so it writes
        # the timeout bit and never CLOSED.
        got = self.run_child(mode="timeout_data")
        self.expect(got, "unverified", "shutdown_timeout", expected=1)
        self.assertEqual(got["row"]["feed_closed"], 0)
        self.assertNotIn("close_unconfirmed", got["evidence"]["reasons"])

    @scenario("A2.8")
    def test_A2_8_late_write(self):
        got = self.run_child()
        path = got["directory"] / got["journals"][0]
        with open(path, "ab") as handle:
            handle.write(b"\x01" * 48)
        found = fj.evidence(fixed(got["row"]), got["directory"])
        self.assertEqual(
            (found["reliability"], found["reasons"]), ("unverified", ["late_write"])
        )

    @scenario("A2.9")
    def test_A2_9_overflow(self):
        got = self.run_child(mode="overflow")
        self.expect(got, "unverified", "overflow", expected=1)
        self.assertTrue(got["evidence"]["ranges"])  # recorded ranges plus envelopes

    @staticmethod
    def private_mount_namespace():
        """A command prefix that gives the child its own mount namespace, so the
        child may mount a tmpfs that no other process sees. Unprivileged user
        namespaces first (the developer machine); where the kernel forbids them
        (GitHub's ubuntu-24.04 runners) the same ``unshare -m`` under passwordless
        ``sudo``. Either way only a private tmpfs is mounted; nothing global."""
        if not UNSHARE:
            return None, None
        probe = subprocess.run([UNSHARE, "-Urm", "true"], capture_output=True)
        if probe.returncode == 0:
            return "user-namespace", [UNSHARE, "-Urm"]
        sudo = shutil.which("sudo")
        if (
            sudo
            and subprocess.run(
                [sudo, "-n", UNSHARE, "-m", "true"], capture_output=True
            ).returncode
            == 0
        ):
            return "sudo-mount-namespace", [sudo, "-n", UNSHARE, "-m"]
        return None, None

    @scenario("A2.10")
    def test_A2_10_enospc(self):
        method, prefix = self.private_mount_namespace()
        if not prefix:
            NOT_RUN["A2.10"] = "no private mount namespace is available"
            self.skipTest(NOT_RUN["A2.10"])  # reported as skipped, never as passed
        tmp = tempfile.mkdtemp(prefix="enospc", dir="/tmp")
        self.addCleanup(shutil.rmtree, tmp, True)
        os.mkdir(
            f"{tmp}/mnt"
        )  # the mount point (the tmpfs vanishes with the namespace)
        done = subprocess.run(
            [
                *prefix,
                sys.executable,
                "-m",
                "dvr.tests.feed_crash",
                f"{tmp}/mnt",
                "enospc",
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(
            done.returncode, 0, done.stderr[-2000:]
        )  # no exception anywhere
        result = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertTrue(result["broken"])
        self.assertTrue(result["flags"] & fj.FLAG_PERSIST_FAILED)
        self.assertEqual(result["evidence"]["reliability"], "unverified")
        self.assertTrue(
            {"restart", "torn_tail", "persist_failed"}
            & set(result["evidence"]["reasons"])
        )
        result["isolation"] = method
        record_evidence("enospc", result)


class ScenarioTable(unittest.TestCase):
    def test_zz_all_twenty_scenarios_ran(self):
        names = {f"A1.{i}" for i in range(1, 11)} | {f"A2.{i}" for i in range(1, 11)}
        if not SCENARIOS and not NOT_RUN:
            self.skipTest("the crash classes did not run in this process")
        missing = names - set(SCENARIOS)
        record_evidence(
            "crash_scenarios",
            {
                "reproduced": sorted(SCENARIOS),
                "not_run": NOT_RUN,
                "missing": sorted(missing),
            },
        )
        if os.environ.get("CI") == "true":
            self.assertEqual(missing, set())  # CI must reproduce all twenty
        elif missing:
            self.skipTest(f"not reproduced here: {sorted(missing)} {NOT_RUN}")


if __name__ == "__main__":
    unittest.main()
