"""Phase 2B.3: the five blockers D1-D5 of the independent review, and the
controlled hand-over of the observer. Each test fails on 6aed0c8."""

import json
import threading
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from dvr.api import create_app
from dvr import mpegts
from dvr.catalog import Catalog, Conflict, now_us
from dvr.playlist import render_proxy
from dvr.proxy_ingest import Budget, IngestWorker
from dvr.proxy_store import ProxyStore, Rejected, expected_us, utc_us, video_units
from dvr.tests import v2
from dvr.tests.test_contract_v2 import AUTH, Capture, V2Case
from dvr.wire import Record


class Prepared(V2Case):
    """A finished session of the `restart` case, all three pairs acknowledged."""

    def finished(self, name="restart"):
        self.player.play(v2.original(name))
        announcement = self.observer.epochs[0]
        generation = self.generation(announcement)
        self.stop()
        fixture = v2.case(name)
        self.pairs = []
        for segment in fixture["segments"]:
            meta, payload = self.pair(fixture, segment, announcement, generation)
            raw = json.dumps(meta).encode()
            self.assertEqual(self.store.ingest_ack(raw, payload)["status"], "stored")
            self.pairs.append((meta, raw, payload))
        self.store.finish_generation(
            self.sid,
            generation,
            status="COMPLETED",
            last_sequence=len(self.pairs) - 1,
            confirmed_end=True,
        )
        self.generation_number, self.announcement = generation, announcement
        self.assertTrue(self.store.complete(self.sid))
        return generation

    def files(self, seq):
        directory = self.store.pair_directory(self.sid, self.generation_number, seq)
        return directory / "segment.ts", directory / "map.json"


class IntegrityTest(Prepared):
    """D1: an acknowledgement means durable, identical and valid files."""

    def damaged(self, seq, which, how):
        self.finished()
        path = self.files(seq)[which]
        if how == "delete":
            path.unlink()
        else:
            path.write_bytes(bytes(path.stat().st_size))  # same length
        row = self.store.row(self.sid, self.generation_number, seq)
        self.assertNotEqual(self.store.status(row), "READY")
        self.assertFalse(self.store.complete(self.sid))
        client = TestClient(create_app(self.settings))
        body = client.get(
            f"/api/v1/sessions/{self.sid}/availability", headers=AUTH
        ).json()
        self.assertFalse(body["proxy_complete"])
        covered = sum(1 for _ in body["proxy"])
        self.assertTrue(covered >= 1)
        return row

    def test_a_missing_or_damaged_pair_is_neither_ready_nor_complete(self):
        for seq, which, how, status in (
            (1, 0, "delete", "MEDIA_MISSING"),
            (1, 0, "zeros", "MEDIA_CORRUPT"),
            (2, 1, "delete", "MAP_MISSING"),
            (0, 1, "zeros", "MAP_CORRUPT"),
        ):
            with self.subTest(status=status):
                self.tearDown_session()
                row = self.damaged(seq, which, how)
                self.assertEqual(self.store.status(row), status)

    def tearDown_session(self):
        """A fresh session and store for the next sub-test."""
        self.setUp()

    def test_the_same_delivery_restores_it_and_a_different_one_is_a_conflict(self):
        row = self.damaged(1, 0, "zeros")
        meta, raw, payload = self.pairs[1]
        changed = dict(meta, tracks=[])
        with self.assertRaisesRegex(Rejected, "conflict"):
            self.store.ingest_ack(changed, payload)
        self.assertNotEqual(self.store.status(row), "READY")  # nothing was replaced
        ack = self.store.ingest_ack(raw, payload)  # the producer repeats it
        self.assertEqual(ack["ts_sha256"], row["ts_sha256"])
        self.assertEqual(
            self.store.status(self.store.row(self.sid, row["epoch"], 1)), "READY"
        )
        self.assertEqual(self.files(1)[0].read_bytes(), payload)
        self.assertEqual(self.files(1)[1].read_bytes(), raw)
        self.assertEqual(len(self.store.conflicts(self.sid)), 1)
        self.assertFalse(self.store.complete(self.sid))  # a conflict is never complete

    def test_a_healthy_pair_is_not_rewritten_by_a_duplicate(self):
        self.finished()
        meta, raw, payload = self.pairs[0]
        before = self.files(0)[0].stat().st_mtime_ns
        self.assertEqual(self.store.ingest_ack(raw, payload)["status"], "duplicate")
        self.assertEqual(self.files(0)[0].stat().st_mtime_ns, before)

    def crashed(self):
        self.player.play(v2.original("restart"))
        announcement = self.observer.epochs[0]
        generation = self.generation(announcement)
        fixture = v2.case("restart")
        meta, payload = self.pair(
            fixture, fixture["segments"][0], announcement, generation
        )
        raw = json.dumps(meta).encode()
        with mock.patch.object(ProxyStore, "_commit", side_effect=OSError("crash")):
            with self.assertRaises(OSError):
                self.store.ingest_ack(raw, payload)
        directory = self.store.pair_directory(self.sid, generation, 0)
        self.assertTrue(directory.is_dir())
        self.assertIsNone(self.store.row(self.sid, generation, 0))
        return meta, raw, payload, generation, directory

    def test_a_different_pair_after_a_crash_is_a_conflict_and_the_first_survives(self):
        meta, raw, payload, generation, directory = self.crashed()
        changed = json.dumps(dict(meta, extension="changed")).encode()
        with self.assertRaisesRegex(Rejected, "conflict"):
            self.store.ingest_ack(changed, payload)
        self.assertEqual((directory / "map.json").read_bytes(), raw)
        self.assertEqual(len(self.store.conflicts(self.sid)), 1)
        self.assertEqual(list(directory.parent.glob(".orphan-*")), [])
        self.assertEqual(
            self.store.status(self.store.row(self.sid, generation, 0)), "READY"
        )
        self.assertEqual(self.store.ingest_ack(raw, payload)["status"], "duplicate")

    def test_the_same_pair_after_a_crash_is_acknowledged_once_catalogued(self):
        meta, raw, payload, generation, directory = self.crashed()
        self.assertEqual(self.store.ingest_ack(raw, payload)["status"], "stored")
        self.assertEqual(
            self.store.status(self.store.row(self.sid, generation, 0)), "READY"
        )
        self.assertEqual(self.store.ingest_ack(raw, payload)["status"], "duplicate")

    def test_an_unreadable_leftover_is_set_aside_not_trusted(self):
        meta, raw, payload, generation, directory = self.crashed()
        (directory / "segment.ts").write_bytes(b"\0" * 200)  # torn leftover
        self.assertEqual(self.store.ingest_ack(raw, payload)["status"], "stored")
        self.assertEqual(len(list(directory.parent.glob(".orphan-*"))), 1)
        self.assertEqual((directory / "segment.ts").read_bytes(), payload)


class StaleReadyTest(Prepared):
    """D2: READY is only true while the original frame is really there."""

    def frame(self, seq=0, index=3):
        meta = self.pairs[seq][0]
        return meta["frames"][index][2]

    def original_file(self):
        segment = self.catalog.segments(self.sid)[0]
        return self.storage.session_directory(self.sid) / segment["name"]

    def test_removed_original_is_not_ready_in_the_same_process(self):
        self.finished()
        found = self.store.resolve(self.sid, self.generation_number, 0, self.frame())
        self.assertEqual(found["original"]["status"], "READY")
        path = self.original_file()
        content = path.read_bytes()
        path.unlink()
        again = self.store.resolve(self.sid, self.generation_number, 0, self.frame())
        self.assertEqual(again["original"]["status"], "NOT_AVAILABLE")
        self.assertEqual(again["original"]["reason"], "original_media_missing")
        self.assertEqual(again["original_pts"], found["original_pts"])  # the map stays
        path.write_bytes(content)  # restored: confirmed again
        third = self.store.resolve(self.sid, self.generation_number, 0, self.frame())
        self.assertEqual(third["original"]["status"], "READY")

    def test_damaged_or_truncated_original_is_not_ready(self):
        self.finished()
        self.store.resolve(self.sid, self.generation_number, 0, self.frame())
        path = self.original_file()
        content = path.read_bytes()
        path.write_bytes(content[: len(content) // 2 // 188 * 188])  # keeps the header
        found = self.store.resolve(self.sid, self.generation_number, 0, self.frame())
        self.assertNotEqual(found["original"]["status"], "READY")
        self.assertEqual(found["original"]["reason"], "original_media_damaged")
        path.write_bytes(bytes(len(content)))
        found = self.store.resolve(self.sid, self.generation_number, 0, self.frame())
        self.assertNotEqual(found["original"]["status"], "READY")

    def test_a_confirmed_segment_is_not_read_again_for_every_lookup(self):
        self.finished()
        self.store.resolve(self.sid, self.generation_number, 0, self.frame())
        with mock.patch("dvr.proxy_store.video_units", wraps=video_units) as parse:
            for index in range(10):
                self.store.resolve(
                    self.sid, self.generation_number, 0, self.frame(0, index)
                )
        self.assertEqual(parse.call_count, 0)


class DurationTest(V2Case):
    """D3: at most 720000 ticks in the original and in the proxy domain."""

    def pair_with(self, original=720000, proxy=720000):
        self.player.play(v2.original("half100"))
        announcement = self.observer.epochs[0]
        generation = self.g = self.generation(announcement)
        fixture = v2.case("half96")
        meta, payload = self.pair(
            fixture, fixture["segments"][0], announcement, generation
        )
        self.assertEqual(meta["original_ticks"][1] - meta["original_ticks"][0], 720000)
        # Only the end of one domain changes; the frames and the media do not.
        meta["original_ticks"][1] = meta["original_ticks"][0] + original
        meta["proxy_ticks"][1] = meta["proxy_ticks"][0] + proxy
        meta["utc_end"] = v2.iso(expected_us(meta, meta["original_ticks"][1]))
        meta["duration"] = proxy / 90000
        return meta, payload

    def test_exactly_the_limit_is_accepted(self):
        meta, payload = self.pair_with(720000, 720000)
        self.assertEqual(self.store.ingest(meta, payload), "stored")

    def test_each_domain_is_limited_independently(self):
        for original, proxy, why in (
            (720001, 720000, "original one tick over"),
            (720720, 720000, "original 8.008 s"),
            (750000, 720000, "original 8.333 s, valid proxy"),
            (720000, 720001, "proxy one tick over"),
            (720000, 720720, "proxy 8.008 s"),
            (720000, 750000, "proxy 8.333 s, valid original"),
            (750000, 750000, "both"),
        ):
            with self.subTest(why):
                self.setUp()
                meta, payload = self.pair_with(original, proxy)
                with self.assertRaisesRegex(
                    Rejected, "segment_exceeds_target_duration"
                ):
                    self.store.ingest(meta, payload)
                self.assertEqual(self.store.rows(self.sid), [])  # nothing durable
                self.assertFalse(
                    self.store.pair_directory(self.sid, self.g, 0).exists()
                )

    def test_the_same_mux_offset_at_both_ends(self):
        meta, payload = self.pair_with(
            719990, 720000
        )  # valid alone, not the same frames
        with self.assertRaisesRegex(Rejected, "mux_offset_not_constant"):
            self.store.ingest(meta, payload)

    def test_ticks_outside_int64_are_refused(self):
        meta, payload = self.pair_with()
        meta["original_ticks"][1] = 1 << 70
        with self.assertRaisesRegex(Rejected, "invalid_map"):
            self.store.ingest(meta, payload)


class LeaseTest(V2Case):
    """D5: a late message never revives a closed generation."""

    def started(self):
        self.player.play(v2.original("restart"))
        self.announcement = self.observer.epochs[0]
        self.g = self.generation(self.announcement)
        self.message = {
            "contract_version": "2.0",
            "session": self.sid,
            "proxy_generation": self.g,
            "original_timeline_id": 0,
            "active_backend": "cpu",
        }
        return self.g

    def state(self, g=None):
        return self.store.generation(self.sid, self.g if g is None else g)["state"]

    def running(self, **extra):
        return self.store.handle(dict(self.message, type="running", **extra))

    def test_a_timely_renewal_extends_the_lease(self):
        self.started()
        self.running()
        first = self.store.generation(self.sid, self.g)["lease_until_us"]
        time.sleep(0.01)
        self.store.handle(dict(self.message, type="renew"))
        self.assertGreater(
            self.store.generation(self.sid, self.g)["lease_until_us"], first
        )
        self.assertEqual(self.state(), "RUNNING")

    def test_nothing_revives_a_closed_generation_or_the_playlist_end(self):
        self.started()
        self.running()
        self.stop()
        expired = self.store.generation(self.sid, self.g)["lease_until_us"] + 1
        self.assertEqual(self.store.recover_generations(self.sid, expired), [self.g])
        self.assertTrue(self.store.final(self.catalog.session(self.sid)))
        for kind in ("running", "renew"):
            with self.assertRaisesRegex(Conflict, "generation_not_active"):
                self.store.handle(dict(self.message, type=kind))
        with self.assertRaisesRegex(Conflict, "generation_not_active"):
            self.store.renew_generation(self.sid, self.g)
        self.assertEqual(self.state(), "UNKNOWN")
        self.assertIn(
            "ENDLIST",
            render_proxy([], 8, self.store.final(self.catalog.session(self.sid))),
        )
        # Late, definite evidence completes the history; it does not reopen anything.
        self.store.handle(
            dict(self.message, type="end", status="COMPLETED", confirmed_end=True)
        )
        self.assertEqual(self.state(), "COMPLETED")
        self.assertTrue(self.store.final(self.catalog.session(self.sid)))
        for kind in ("running", "renew"):
            with self.assertRaisesRegex(Conflict, "generation_not_active"):
                self.store.handle(dict(self.message, type=kind))

    def test_failed_and_completed_stay_closed(self):
        for status in ("FAILED", "COMPLETED"):
            self.setUp()
            self.started()
            self.store.handle(
                dict(self.message, type="end", status=status, confirmed_end=True)
            )
            with self.assertRaisesRegex(Conflict, "generation_not_active"):
                self.running()
            self.assertEqual(self.state(), status)

    def test_an_expired_lease_is_not_renewed_retroactively(self):
        clock = [now_us()]
        self.store = ProxyStore(
            self.catalog, self.storage, lease_seconds=10, clock=lambda: clock[0]
        )
        self.started()
        self.running()
        clock[0] += 9_000_000
        self.running()  # in time: lease now ends at +19 s
        clock[0] += 30_000_000
        with self.assertRaisesRegex(Conflict, "lease_expired"):
            self.running()
        self.assertEqual(self.state(), "UNKNOWN")
        self.assertEqual(
            self.store.generation(self.sid, self.g)["failure"], "owner_lost"
        )

    def test_identity_and_owner_must_match(self):
        self.started()
        for change in (
            {"original_timeline_id": 5},
            {"proxy_generation": 99},
            {"session": "x"},
        ):
            with self.assertRaises((Rejected, Conflict)):
                self.store.handle(dict(self.message, type="running", **change))
        with self.assertRaisesRegex(Rejected, "backend_changed_in_generation"):
            self.running(active_backend="nvenc")
        self.assertEqual(self.state(), "STARTING")

    def test_an_older_generation_cannot_come_back_after_a_new_one_starts(self):
        self.started()
        self.running()
        self.store.handle(
            dict(self.message, type="end", status="FAILED", failure="encoder_exit")
        )  # the old encoder is gone; the end is not confirmed
        self.assertEqual(self.state(), "FAILED")
        newer = self.generation(self.announcement)
        self.assertEqual(self.state(newer), "STARTING")
        for kind in ("running", "renew"):  # a late message of the old generation
            with self.assertRaisesRegex(Conflict, "generation_not_active"):
                self.store.handle(dict(self.message, type=kind))
        self.assertEqual(self.state(), "FAILED")
        # The new generation is unaffected and registers normally.
        self.store.handle(dict(self.message, type="running", proxy_generation=newer))
        self.assertEqual(self.state(newer), "RUNNING")

    def test_generations_reserved_together_start_independently(self):
        """The Proxy reserves several generations before it starts any of them."""
        self.started()
        second = self.generation(self.announcement)
        self.store.handle(dict(self.message, type="running"))
        self.store.handle(dict(self.message, type="running", proxy_generation=second))
        self.assertEqual(
            (self.state(self.g), self.state(second)), ("RUNNING", "RUNNING")
        )

    def test_duplicates_and_reordering(self):
        self.started()
        end = dict(
            self.message, type="end", status="FAILED", failure="x", confirmed_end=True
        )
        self.running()
        self.running()  # duplicate: only a renewal
        first = self.store.handle(end)
        self.assertEqual(self.store.handle(end), first)  # duplicate end
        with self.assertRaises(Conflict):
            self.running()  # arrives after the end
        self.assertEqual(self.state(), "FAILED")

    def test_concurrent_expiry_and_renewal_never_leave_a_revived_generation(self):
        for attempt in range(40):
            self.setUp()
            clock = [now_us()]
            other = Catalog(self.storage.catalog_path)
            self.addCleanup(other.close)
            a = ProxyStore(
                self.catalog, self.storage, lease_seconds=10, clock=lambda: clock[0]
            )
            b = ProxyStore(
                other, self.storage, lease_seconds=10, clock=lambda: clock[0]
            )
            self.store = a
            self.started()
            self.running()
            lease = a.generation(self.sid, self.g)["lease_until_us"]
            clock[0] = lease - 1  # the renewal is just in time, expiry just after
            barrier, outcome = threading.Barrier(2), {}

            def renew():
                barrier.wait()
                try:
                    b.handle(dict(self.message, type="renew"))
                    outcome["renew"] = "ok"
                except Conflict as error:
                    outcome["renew"] = error.code

            def expire():
                barrier.wait()
                outcome["expired"] = a.recover_generations(self.sid, at_us=lease + 1)

            threads = [threading.Thread(target=renew), threading.Thread(target=expire)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            row = a.generation(self.sid, self.g)
            if outcome["renew"] == "ok":  # renewal first: the lease moved on
                self.assertEqual(row["state"], "RUNNING", outcome)
                self.assertGreater(row["lease_until_us"], lease + 1)
            else:  # expiry first: closed for good
                self.assertEqual(row["state"], "UNKNOWN", outcome)
                self.assertEqual(outcome["renew"], "generation_not_active")

    def test_leases_survive_a_restart_of_the_dvr_process(self):
        self.started()
        self.running()
        lease = self.store.generation(self.sid, self.g)["lease_until_us"]
        other = Catalog(self.storage.catalog_path)
        self.addCleanup(other.close)
        fresh = ProxyStore(other, self.storage)
        self.assertEqual(fresh.generation(self.sid, self.g)["lease_until_us"], lease)
        fresh.handle(dict(self.message, type="renew"))
        self.assertEqual(fresh.recover_generations(self.sid, lease + 1), [])  # renewed
        late = fresh.generation(self.sid, self.g)["lease_until_us"] + 1
        self.assertEqual(fresh.recover_generations(self.sid, late), [self.g])
        with self.assertRaisesRegex(Conflict, "generation_not_active"):
            fresh.handle(dict(self.message, type="renew"))


class FeedTest(V2Case):
    """Controlled hand-over of the observer, and its sudden loss."""

    def test_replacing_the_observer_loses_none_of_the_accepted_packets(self):
        """Without the flush the outgoing branch lost up to a chunk of video
        (89 instead of 100 frames in the reference probe)."""
        data = v2.original("restart")
        consumed = self.player.play(
            data, until=lambda: self.channel.writer.unit[0] >= 1054800
        )
        old, self.observer = self.observer, Capture()
        self.channel.attach_observer(self.observer)
        self.assertEqual(old.ended, [])  # not yet: the frame boundary comes first
        self.player.play(data[consumed:])
        self.stop()
        pid = self.channel.program.video_pid
        packets = [data[i : i + 188] for i in range(0, len(data), 188)]
        video = [i for i, p in enumerate(packets) if mpegts.pid_of(p) == pid]
        seen = [
            bytes(p)
            for block in old.blocks
            for p in (block[i : i + 188] for i in range(0, len(block), 188))
            if mpegts.pid_of(p) == pid
        ]
        self.assertEqual(sum(len(b) % 188 for b in old.blocks), 0)
        # The outgoing branch got a gapless run of the input's video packets...
        first = next(i for i in video if packets[i] == seen[0])
        run = [packets[i] for i in video if i >= first][: len(seen)]
        self.assertEqual(seen, run)
        # ...that ends exactly before the first packet of a new frame.
        following = next(i for i in video if i > first and packets[i] == seen[-1])
        after = next(i for i in video if i > following)
        self.assertTrue(mpegts.payload_start(packets[after]))
        self.assertEqual(old.ended, [0])  # told after its last block
        self.assertEqual(self.observer.blocks[0][0], 0x47)
        self.assertEqual(len(self.catalog.timelines(self.sid)), 1)
        self.assertEqual(self.catalog.events(self.sid), [])
        self.assertEqual(self.catalog.all("SELECT * FROM proxy_feed_events"), [])

    def test_a_refused_block_is_recorded_and_the_original_is_untouched(self):
        class Refusing(Capture):
            def data(self, value):
                super().data(value)
                return len(self.blocks) < 3  # from the third block on: refused

        self.observer = Refusing()
        self.channel.attach_observer(self.observer)
        self.player.play(v2.original("restart"))
        self.stop()
        events = self.catalog.all(
            "SELECT * FROM proxy_feed_events WHERE session_id=?", self.sid
        )
        # One merged event, however many blocks were refused: bounded.
        self.assertEqual([(e["kind"], e["reason"]) for e in events],
                         [("unconfirmed", "offer_refused")])  # fmt: skip
        self.assertGreater(len(self.observer.blocks), 3)
        self.assertEqual(len(self.catalog.segments(self.sid)), 3)
        self.assertEqual(self.catalog.session(self.sid)["state"], "completed")

    def test_the_original_recording_is_the_same_whatever_the_observer_does(self):
        """Segments (hence both audio tracks) are byte-identical with a healthy,
        a refusing, a crashing and a replaced observer, and with none."""

        class Refusing(Capture):
            def data(self, value):
                super().data(value)
                return False

        class Crashing(Capture):
            def data(self, value):
                raise RuntimeError("boom")

        def record(observer, replace=False):
            self.setUp()
            self.observer = observer
            self.channel.attach_observer(observer)
            data = v2.original("restart")
            if replace:
                n = self.player.play(
                    data, until=lambda: self.channel.writer.unit[0] >= 1054800
                )
                self.channel.attach_observer(Capture())
                self.player.play(data[n:])
            else:
                self.player.play(data)
            self.stop()
            names = [s["name"] for s in self.catalog.segments(self.sid)]
            directory = self.storage.session_directory(self.sid)
            return [(directory / n).read_bytes() for n in names]

        baseline = record(None)
        self.assertGreater(len(baseline), 1)
        for observer, replace in (
            (Capture(), False),
            (Refusing(), False),
            (Crashing(), False),
            (Capture(), True),
        ):
            with self.subTest(type(observer).__name__, replaced=replace):
                self.assertEqual(record(observer, replace), baseline)

    def test_a_crashing_observer_is_not_flushed_and_the_range_is_recorded(self):
        class Crashing(Capture):
            def data(self, value):
                super().data(value)
                if len(self.blocks) == 2:
                    raise RuntimeError("boom")

        self.observer = Crashing()
        self.channel.attach_observer(self.observer)
        self.player.play(v2.original("restart"))
        self.stop()
        events = self.catalog.all(
            "SELECT * FROM proxy_feed_events WHERE session_id=?", self.sid
        )
        self.assertEqual(
            [(e["kind"], e["reason"]) for e in events],
            [("unconfirmed", "observer_failed")],
        )
        self.assertEqual(len(self.observer.blocks), 2)
        self.assertEqual(len(self.catalog.segments(self.sid)), 3)

    def test_the_tap_before_the_frame_rate_is_known_is_bounded(self):
        from dvr import segmenter

        data = v2.original("restart")
        self.player.play(data, until=lambda: self.channel.writer.anchor is not None)
        writer = self.channel.writer
        self.assertIsNone(writer.fps)
        null = b"\x47\x1f\xff\x10" + b"\xff" * 184
        biggest = 0
        for number in range(8 << 20 >> 8):  # 8 MiB of null packets
            self.channel.record(Record(0, self.player.sequence, now_us(), null * 7))
            self.player.sequence += 1
            biggest = max(biggest, len(writer.tap))
        self.assertLessEqual(biggest, segmenter.PRE_ANNOUNCE_BYTES + 4 * 1316)
        events = self.catalog.all(
            "SELECT * FROM proxy_feed_events WHERE session_id=?", self.sid
        )
        self.assertEqual([e["reason"] for e in events], ["announce_timeout"])
        self.assertIsNone(writer.observer)
        self.assertGreater(writer.segment.bytes, 8 << 20)  # the original kept recording


class QueueTest(V2Case):
    """D4: bounded memory, no I/O under the lock, losses summarised."""

    def pairs(self):
        self.player.play(v2.original("restart"))
        announcement = self.observer.epochs[0]
        generation = self.generation(announcement)
        fixture = v2.case("restart")
        return [
            self.pair(fixture, segment, announcement, generation)
            for segment in fixture["segments"]
        ], generation

    def test_submit_never_waits_for_a_failing_write(self):
        pairs, generation = self.pairs()
        meta, payload = pairs[0]
        gate, entered = threading.Event(), threading.Event()

        class Failing:
            def ingest_ack(_, md, body):
                raise OSError("injected full disk")

            def record_drop(_, *args, **kw):
                entered.set()
                gate.wait(2)

            def record_loss(_, *args, **kw):
                entered.set()
                gate.wait(2)

        worker = IngestWorker(Failing(), deadline=0).start()
        self.addCleanup(worker.stop)
        worker.submit(meta, payload)
        self.assertTrue(entered.wait(2))  # the worker is inside the slow bookkeeping
        threading.Timer(0.3, gate.set).start()
        worst = 0.0
        for _ in range(50):
            started = time.monotonic()
            worker.submit(dict(meta, sequence=meta["sequence"] + 1), payload)
            worst = max(worst, time.monotonic() - started)
        self.assertLess(worst, 0.05)

    def test_the_real_size_is_charged_and_oversized_pairs_are_refused(self):
        pairs, generation = self.pairs()
        meta, payload = pairs[0]
        worker = IngestWorker(self.store, max_bytes=32768)
        big = dict(meta, pad="x" * 65536)
        self.assertFalse(worker.submit(big, b"x" * 1000))
        self.assertEqual(worker.bytes, 0)
        ok = IngestWorker(self.store, max_bytes=1 << 20, max_pairs=2)
        self.assertTrue(ok.submit(meta, payload))
        self.assertGreaterEqual(ok.bytes, len(payload) + len(json.dumps(meta)))

    def test_loss_history_is_bounded_and_keeps_every_range(self):
        pairs, generation = self.pairs()
        meta, payload = pairs[0]
        worker = IngestWorker(self.store, max_pairs=1).start()
        self.addCleanup(worker.stop)
        gate = threading.Event()
        real = self.store.ingest_ack
        worker.store = mock.Mock(wraps=self.store)
        worker.store.ingest_ack = lambda m, p: (gate.wait(5), real(m, p))[1]
        worker.submit(dict(meta, sequence=5000), payload)
        for number in range(1, 10001, 2):  # every other one: many separate ranges
            worker.submit(dict(meta, sequence=number), payload)
        self.assertLessEqual(len(worker.ledger_snapshot()), IngestWorker.LEDGER_RANGES)
        gate.set()
        deadline = time.monotonic() + 10
        while worker.snapshot()["queued"] and time.monotonic() < deadline:
            time.sleep(0.05)
        worker.stop()
        rows = self.store.losses(self.sid)
        self.assertLessEqual(len(rows), 512)
        covered = set()
        for row in rows:
            covered.update(range(row["seq_from"], row["seq_to"]))
        refused = set(range(1, 10001, 2)) - {
            r["seq"]
            for r in self.store.catalog.all(
                "SELECT seq FROM proxy_segments WHERE session_id=?", self.sid
            )
        }
        self.assertTrue(refused <= covered)  # nothing was forgotten

    def test_one_budget_for_all_queues(self):
        pairs, generation = self.pairs()
        meta, payload = pairs[0]
        size = IngestWorker.charge(meta, payload)
        budget = Budget(size * 3 + 10)
        gate = threading.Event()

        class Stalled:
            def ingest_ack(_, m, p):
                gate.wait(5)
                raise OSError

            record_drop = record_loss = staticmethod(lambda *a, **k: None)

        workers = [
            IngestWorker(Stalled(), budget=budget, max_pairs=8).start()
            for _ in range(3)
        ]
        for worker in workers:
            self.addCleanup(worker.stop)
        accepted = sum(
            worker.submit(meta, payload) for worker in workers for _ in range(5)
        )
        self.assertEqual(accepted, 3)
        self.assertLessEqual(budget.used, budget.total)
        gate.set()

    def test_a_stalled_store_with_many_queues_keeps_the_original_recording(self):
        pairs, generation = self.pairs()
        meta, payload = pairs[0]
        gate = threading.Event()

        class Stalled:
            def ingest_ack(_, m, p):
                gate.wait(10)
                raise OSError

            record_drop = record_loss = staticmethod(lambda *a, **k: None)

        budget = Budget(1 << 20)
        workers = [
            IngestWorker(Stalled(), budget=budget, max_pairs=8, deadline=0).start()
            for _ in range(4)
        ]
        for worker in workers:
            self.addCleanup(worker.stop)
        before = len(self.catalog.segments(self.sid))
        worst = 0.0
        for number in range(200):
            for worker in workers:
                started = time.monotonic()
                worker.submit(dict(meta, sequence=number), payload)
                worst = max(worst, time.monotonic() - started)
        self.player.reconnect()
        self.player.play(v2.original("wrap"))
        self.assertGreater(len(self.catalog.segments(self.sid)), before)
        self.assertLess(worst, 0.05)
        self.assertLessEqual(budget.peak, budget.total)
        self.assertEqual(self.catalog.session(self.sid)["state"], "recording")
        gate.set()


class LossTest(Prepared):
    def test_producer_losses_and_proven_empty_generations(self):
        self.player.play(v2.original("restart"))
        announcement = self.observer.epochs[0]
        empty = self.generation(announcement)
        lossy = self.generation(announcement)
        unknown = self.generation(announcement)
        self.stop()
        self.store.finish_generation(
            self.sid,
            empty,
            status="FAILED",
            failure="start_FileNotFoundError",
            confirmed_end=True,
        )
        end = {
            "contract_version": "2.0", "type": "end", "session": self.sid,
            "proxy_generation": lossy, "original_timeline_id": 0, "status": "COMPLETED",
            "last_sequence": 9, "confirmed_end": True, "dropped": 2, "confirmed": 8,
            "losses": [[8, 10, "branch_limit"]],
        }  # fmt: skip
        self.store.handle(end)
        self.store.finish_generation(
            self.sid, unknown, status="FAILED", failure="encoder_exit"
        )
        gaps = {g["discontinuity"]: g for g in self.store.gaps(self.sid)}
        self.assertNotIn(empty, gaps)  # proven empty
        self.assertEqual(
            [
                (g["from_sequence"], g["to_sequence"], g["reason"])
                for g in self.store.gaps(self.sid)
                if g["discontinuity"] == lossy
            ],
            [(0, 8, "not_received"), (8, 10, "branch_limit")],
        )
        self.assertEqual(gaps[unknown]["status"], "UNKNOWN")
        client = TestClient(create_app(self.settings))
        body = client.get(
            f"/api/v1/sessions/{self.sid}/proxy/generations", headers=AUTH
        ).json()
        proof = {g["proxy_generation"]: g["proof"] for g in body["generations"]}
        self.assertEqual(
            proof,
            {
                empty: "EMPTY_CONFIRMED",
                lossy: "LOSSES_REPORTED",
                unknown: "UNKNOWN_END",
            },
        )
        # 2B.3.1: the final message is accepted whatever the number of ranges
        # (see test_final_fixes.EndLossesTest); what is stored is bounded:
        # merged to a fixed number of ranges.
        for i in range(0, 1000, 2):
            self.store.record_loss(self.sid, unknown, i, i + 1, None, "queue_overflow")
        stored = [r for r in self.store.losses(self.sid) if r["generation"] == unknown]
        self.assertLessEqual(len(stored), 128)
        covered = {n for r in stored for n in range(r["seq_from"], r["seq_to"])}
        self.assertTrue(set(range(0, 1000, 2)) <= covered)

    def test_a_start_failure_is_empty_but_a_kill_is_unknown(self):
        self.player.play(v2.original("restart"))
        announcement = self.observer.epochs[0]
        never = self.generation(announcement)
        killed = self.generation(announcement)
        self.stop()
        self.store.handle(
            {
                "contract_version": "2.0", "type": "end", "session": self.sid,
                "proxy_generation": never, "original_timeline_id": 0,
                "status": "FAILED", "failure": "start_FileNotFoundError",
                "confirmed_end": False,
            }
        )  # fmt: skip
        self.store.generation_running(self.sid, killed, active_backend="cpu")
        self.store.finish_generation(
            self.sid, killed, status="FAILED", failure="start_oops"
        )  # it did run: the name of the failure is not a proof
        by = {
            g["generation"]: self.store.proof(g)
            for g in self.store.generations(self.sid)
        }
        self.assertEqual(by, {never: "EMPTY_NEVER_STARTED", killed: "UNKNOWN_END"})
        self.assertEqual(
            [g["discontinuity"] for g in self.store.gaps(self.sid)], [killed]
        )

    def test_the_open_reply_matches_the_proxy_utc_format(self):
        self.player.play(v2.original("restart"))
        a = self.observer.epochs[0]
        opened = self.store.handle(
            {
                "contract_version": "2.0", "type": "open", "session": self.sid,
                "original_timeline_id": 0, "start_original_pts": a["start_original_pts"],
                "backend": "cpu",
            }
        )  # fmt: skip
        self.assertEqual(utc_us(opened["utc_anchor"]), opened["utc_anchor_us"])
        self.assertRegex(
            opened["utc_anchor"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{6})?\+00:00$"
        )


if __name__ == "__main__":
    unittest.main()
