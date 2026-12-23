"""Acceptance tests of DVR contract 2.0 with the shared fixtures (dvr-2c1).

The original of each case is recorded by the real recorder, so the anchor pair,
the unwrapped PTS and the segments are the recorder's. The proxy segments are
those of the unchanged Proxy at e1de25d (see dev/dvr_v2_fixtures.py).
"""

from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock
import uuid

from fastapi.testclient import TestClient

from dvr.api import create_app
from dvr.catalog import Catalog, Conflict, now_us
from dvr.proxy_ingest import IngestWorker
from dvr.proxy_store import ProxyStore, Rejected, negotiate
from dvr.recorder import Channel
from dvr.settings import Settings
from dvr.storage import Storage
from dvr.tests import v2
from dvr.tests.test_dvr import AUTH, CHANNEL_A, TOKEN
from dvr.timebase import WRAP
from dvr.wire import Record


class Capture:
    """A recorder observer that keeps what the proxy branch would receive."""

    def __init__(self):
        self.epochs, self.blocks, self.ended = [], [], []

    def epoch(self, value):
        self.epochs.append(value)

    def data(self, value):
        self.blocks.append(value)

    def end(self, value):
        self.ended.append(value)


class Player:
    """Feeds 1316-byte records into a Channel with increasing receive times."""

    def __init__(self, channel):
        self.channel, self.generation, self.sequence = channel, 0, 0
        self.clock_us = now_us()

    def play(self, data, *, until=None):
        self.channel.feed_wait()  # the feed gate (S5-S7) is open before media flows
        position = 0
        while position < len(data):
            self.channel.record(
                Record(
                    self.generation,
                    self.sequence,
                    self.clock_us,
                    data[position : position + 1316],
                )
            )
            self.sequence += 1
            self.clock_us += 37_000  # 6 s of media in about 160 records
            position += 1316
            if until and until():
                break
        self.channel.control()
        return position

    def reconnect(self):
        self.generation += 1
        self.clock_us += 5_000_000


class V2Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dvr", dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.settings = Settings(
            root=str(base / "root"),
            channels={CHANNEL_A: "Court 1"},
            quota_bytes=1 << 30,
            min_free_bytes=0,
            archive_root=str(base / "archive"),
            credentials=(
                {
                    "actor": "clipper",
                    "role": "manage",
                    "digest": sha256(TOKEN.encode()).hexdigest(),
                },
            ),
        )
        self.storage = Storage(self.settings.root, 1 << 30, 0)
        self.catalog = Catalog(self.storage.catalog_path)
        self.addCleanup(self.catalog.close)
        self.store = ProxyStore(self.catalog, self.storage)
        self.observer = Capture()
        self.channel = Channel(
            CHANNEL_A, self.catalog, self.storage, self.settings, self.observer
        )
        self.player = Player(self.channel)
        self.sid = self.start()

    def start(self):
        sid = self.catalog.request(
            "t", str(uuid.uuid4()), "start", {"channel_id": CHANNEL_A}
        )["session_id"]
        self.channel.control()
        return sid

    def stop(self, sid=None):
        self.catalog.request(
            "t",
            str(uuid.uuid4()),
            "stop",
            {"channel_id": CHANNEL_A, "session_id": sid or self.sid},
        )
        self.channel.control()

    def generation(self, announcement, backend="cpu"):
        return self.store.reserve_generation(
            announcement["session"],
            original_timeline_id=announcement["original_timeline_id"],
            start_original_pts=announcement["start_original_pts"],
            backend=backend,
        )

    def pair(self, fixture, segment, announcement, generation, **options):
        meta = v2.compose(fixture, segment, announcement, generation, **options)
        return meta, v2.segment_ts(segment)

    def ingest_case(self, name, announcement=None, generation=None):
        fixture = v2.case(name)
        announcement = announcement or self.observer.epochs[-1]
        if generation is None:
            generation = self.generation(announcement)
        acks = []
        for segment in fixture["segments"]:
            meta, payload = self.pair(fixture, segment, announcement, generation)
            acks.append(self.store.ingest_ack(meta, payload))
        return generation, acks


class TimebaseTest(unittest.TestCase):
    def test_lift_follows_the_reference_across_cycles(self):
        from dvr.timebase import HALF, AmbiguousClock, lift

        self.assertEqual(lift(5, WRAP - 3), WRAP + 5)
        self.assertEqual(lift(WRAP - 3, 5), -3)  # negative stays negative
        self.assertEqual(lift(7, 7 + 3 * WRAP), 7 + 3 * WRAP)
        with self.assertRaises(AmbiguousClock):
            lift(HALF, 0)  # exactly half a cycle is not decidable
        with self.assertRaises(ValueError):
            lift(WRAP, 0)

    def test_b_frames_across_the_wrap_and_several_cycles(self):
        from dvr.timebase import lift_stream

        # Decode order with reordering: PTS leads DTS by 2..4 ticks around the wrap.
        dts = [WRAP - 4 + k * 3 for k in range(6)]
        pts = [
            d + (4 if k % 3 == 0 else 2 if k % 3 == 1 else 3) for k, d in enumerate(dts)
        ]
        raw = [(p % WRAP, d % WRAP) for p, d in zip(pts, dts)]
        self.assertEqual(lift_stream(raw, WRAP - 6), list(zip(pts, dts)))
        # A quarter cycle per step: three whole cycles in one process.
        steps = [10 + k * (WRAP // 4) for k in range(13)]
        raw = [(v % WRAP, v % WRAP) for v in steps]
        self.assertEqual([p for p, _ in lift_stream(raw, 10)], steps)


class FixtureTest(V2Case):
    def test_fixtures_are_the_pinned_bytes(self):
        for fixture in v2.INDEX["cases"]:
            self.assertEqual(
                sha256(v2.original(fixture["name"])).hexdigest(),
                fixture["original_sha256"],
            )
            for segment in fixture["segments"]:
                self.assertEqual(
                    sha256(v2.segment_ts(segment)).hexdigest(), segment["ts_sha256"]
                )


class WrapTest(V2Case):
    def test_pts_wrap_gives_exact_utc_and_ready(self):
        self.player.play(v2.original("wrap"))
        announcement = self.observer.epochs[0]
        self.assertEqual(announcement["original_pts"], WRAP - 90000)
        self.assertEqual(announcement["start_original_pts"], WRAP - 90000)
        generation = self.generation(announcement)
        self.stop()
        generation, acks = self.ingest_case("wrap", announcement, generation)
        self.assertEqual([a["status"] for a in acks], ["stored"] * 3)
        # The recorder holds unwrapped values: later segments are above 2^33.
        self.assertGreater(self.catalog.segments(self.sid)[-1]["pts_start"], WRAP)
        fixture = v2.case("wrap")
        checked = 0
        last_pts = fixture["segments"][-1]["frames"][-1][1]
        for segment in fixture["segments"]:
            for _, original, proxy in segment["frames"]:
                found = self.store.resolve(
                    self.sid, generation, segment["sequence"], proxy
                )
                expected = (
                    announcement["utc_anchor_us"]
                    + announcement["elapsed_us"]
                    + round((original - announcement["original_pts"]) * 100 / 9)
                )
                self.assertEqual(found["original_pts"], original)
                self.assertEqual(found["utc_us"], expected)
                if original == last_pts:
                    # DVR-TAIL-1: a Stop ends the Original before a video unit that cannot be
                    # proven whole (no declared PES length); the frame is said to be missing,
                    # never READY from an unproven tail.
                    self.assertEqual(found["original"]["status"], "UNVERIFIED")
                    self.assertEqual(
                        found["original"]["reason"],
                        "frame_not_found_in_original_segment",
                    )
                else:
                    self.assertEqual(found["original"]["status"], "READY", (original,))
                    self.assertEqual(found["original"]["verification"], "CONFIRMED")
                checked += 1
        self.assertEqual(checked, 150)
        # The frame exactly at the wrap: one second after the start.
        at_wrap = self.store.resolve(self.sid, generation, 0, 7200 + 90000)
        self.assertEqual(at_wrap["original_pts"], WRAP)
        self.assertEqual(at_wrap["utc_us"], announcement["utc_anchor_us"] + 1_000_000)

    def test_wrong_pts_domain_is_rejected(self):
        self.player.play(v2.original("wrap"))
        announcement = self.observer.epochs[0]
        generation = self.generation(announcement)
        fixture = v2.case("wrap")
        first = fixture["segments"][0]
        payload = v2.segment_ts(first)
        meta = v2.compose(fixture, first, announcement, generation)
        # What the unchanged Proxy reports at the wrap: values one cycle low.
        low = json.loads(json.dumps(meta))
        low["frames"] = [[i, o - WRAP, p] for i, o, p in meta["frames"]]
        low["mux_offset_ticks"] += WRAP
        low["original_ticks"] = [t - WRAP for t in meta["original_ticks"]]
        with self.assertRaisesRegex(Rejected, "original_pts_domain_mismatch"):
            self.store.ingest(low, payload)
        # Proxy values that are not those of the transport stream.
        high = json.loads(json.dumps(meta))
        high["frames"] = [[i, o, p + 1] for i, o, p in meta["frames"]]
        high["mux_offset_ticks"] += 1
        high["proxy_ticks"] = [t + 1 for t in meta["proxy_ticks"]]
        with self.assertRaisesRegex(Rejected, "video_does_not_match_map"):
            self.store.ingest(high, payload)
        self.assertEqual(self.store.rows(self.sid), [])
        # Backend, identity and version are checked as well.
        for change, code in (
            ({"backend": "auto"}, "backend_not_explicit"),
            ({"proxy_generation": generation + 1}, "generation_identity_mismatch"),
            ({"original_timeline_id": 5}, "original_timeline_unknown"),
            (
                {"original_pts": meta["original_pts"] + 1},
                "original_reference_mismatch|utc_does_not_match_reference",
            ),
            ({"contract_version": "3.0"}, "unsupported_contract_version"),
            ({"required_capabilities": ["telepathy"]}, "unsupported_capability"),
            ({"utc_anchor_us": meta["utc_anchor_us"] + 1}, "utc_anchor_inconsistent"),
        ):
            with self.assertRaisesRegex(Rejected, code):
                self.store.ingest(dict(meta, **change), payload)

    def test_an_unconfirmed_frame_is_never_ready(self):
        self.player.play(v2.original("wrap"))
        announcement = self.observer.epochs[0]
        generation = self.generation(announcement)
        self.stop()
        fixture = v2.case("wrap")
        second = fixture["segments"][1]
        meta = v2.compose(fixture, second, announcement, generation)
        # A consistent shift by one tick: the frames are not in the original.
        meta["frames"] = [[i, o + 1, p] for i, o, p in meta["frames"]]
        meta["original_ticks"] = [t + 1 for t in meta["original_ticks"]]
        meta["mux_offset_ticks"] -= 1
        meta["program_date_time"] = v2.iso(self.expected(meta, meta["frames"][0][1]))
        meta["utc_end"] = v2.iso(self.expected(meta, meta["original_ticks"][1]))
        self.assertEqual(self.store.ingest(meta, v2.segment_ts(second)), "stored")
        found = self.store.resolve(self.sid, generation, 1, meta["frames"][0][2])
        self.assertEqual(found["original"]["status"], "UNVERIFIED")
        self.assertEqual(
            found["original"]["reason"], "frame_not_found_in_original_segment"
        )

    @staticmethod
    def expected(meta, original):
        from dvr.proxy_store import expected_us

        return expected_us(meta, original)

    def test_a_legacy_map_with_wrapped_values_is_not_ready(self):
        self.player.play(v2.original("wrap"))
        self.stop()
        announcement = self.observer.epochs[0]
        fixture = v2.case("wrap")
        first = fixture["segments"][0]
        meta = v2.compose(fixture, first, announcement, 0)
        legacy = v2.to_legacy(meta, shift=-WRAP)  # what e1de25d produced
        row_bytes = json.dumps(legacy).encode()
        self.assertEqual(self.store.ingest(row_bytes, v2.segment_ts(first)), "stored")
        found = self.store.resolve(self.sid, 0, 0, 7200)
        self.assertNotEqual(found["original"]["status"], "READY")
        self.assertEqual(found["contract_version"], "1.0")
        self.assertEqual(found["original"]["reason"], "outside_original_range")
        # The stored bytes are the delivered ones; nothing was corrected.
        row = self.store.row(self.sid, 0, 0)
        self.assertEqual(self.store.read(row, "map.json"), row_bytes)

    def test_a_correct_legacy_map_is_ready_only_by_presence(self):
        self.player.play(v2.original("restart"))
        self.stop()
        announcement = self.observer.epochs[0]
        fixture = v2.case("restart")
        first = fixture["segments"][0]
        legacy = v2.to_legacy(v2.compose(fixture, first, announcement, 0))
        self.assertEqual(
            self.store.ingest(json.dumps(legacy).encode(), v2.segment_ts(first)),
            "stored",
        )
        found = self.store.resolve(self.sid, 0, 0, first["frames"][3][2])
        self.assertEqual(found["original"]["status"], "READY")
        self.assertEqual(
            found["original"]["verification"], "LEGACY_CONFIRMED_BY_PRESENCE"
        )


class RestartTest(V2Case):
    def attach_after(self, name, limit):
        """Record `name` until a frame past `limit`, then give a new observer."""
        data = v2.original(name)
        consumed = self.player.play(
            data, until=lambda: self.channel.writer.unit[0] >= limit
        )
        old = self.observer
        self.observer = Capture()
        self.channel.attach_observer(self.observer)
        self.player.play(data[consumed:])
        return old

    def test_proxy_only_restart_keeps_the_original_timeline(self):
        old = self.attach_after("restart", 1080000 + 10000)
        first, second = old.epochs[0], self.observer.epochs[0]
        # The original was not interrupted: one timeline, no break event.
        self.assertEqual(len(self.catalog.timelines(self.sid)), 1)
        self.assertEqual(self.catalog.events(self.sid), [])
        recorded = self.catalog.segments(self.sid)
        self.assertEqual([s["seq"] for s in recorded], list(range(len(recorded))))
        self.assertEqual({s["timeline"] for s in recorded}, {0})
        self.assertEqual([s["discontinuity"] for s in recorded], [0] * len(recorded))
        self.assertEqual(second["original_timeline_id"], first["original_timeline_id"])
        for name in ("original_pts", "elapsed_us", "utc_anchor_us", "fps"):
            self.assertEqual(second[name], first[name])
        self.assertEqual(second["start_original_pts"], 1170000)  # next keyframe
        self.assertNotEqual(second["start_original_pts"], second["original_pts"])
        # The new observer's data begins with PAT/PMT and a keyframe.
        self.assertEqual(self.observer.blocks[0][0], 0x47)
        fixture = v2.case("restart")
        g0 = self.generation(first)
        meta, payload = self.pair(fixture, fixture["segments"][0], first, g0)
        self.assertEqual(self.store.ingest(meta, payload), "stored")
        self.store.finish_generation(
            self.sid, g0, status="FAILED", last_sequence=0, failure="proxy_restart"
        )
        # Generation 1, from the middle of the same timeline, input frames from 0.
        g1 = self.generation(second)
        self.assertEqual(g1, g0 + 1)
        # The generation numbers never repeat, also after a failure.
        self.assertEqual(self.generation(second), g1 + 1)
        self.stop()
        meta, payload = self.pair(
            fixture, fixture["segments"][1], second, g1, sequence=0, first_index=0
        )
        self.assertEqual(self.store.ingest_ack(meta, payload)["status"], "stored")
        found = self.store.resolve(self.sid, g1, 0, 1170000)
        self.assertEqual(found["original"]["status"], "READY")
        self.assertEqual(found["original"]["discontinuity"], 0)
        self.assertEqual(found["input_frame"], 0)
        # The first generation is untouched and its map still resolves.
        self.assertEqual(self.store.resolve(self.sid, g0, 0, 990000)["input_frame"], 0)
        # A frame outside the recorded timeline reference is refused.
        bad = dict(meta, original_timeline_id=0, original_pts=900000)
        with self.assertRaisesRegex(
            Rejected, "original_reference_mismatch|utc_does_not_match_reference"
        ):
            self.store.ingest(dict(bad, sequence=1), payload)

    def test_restart_after_the_wrap_selects_the_right_cycle(self):
        old = self.attach_after("wrap", WRAP + 10000)
        first, second = old.epochs[0], self.observer.epochs[0]
        self.assertEqual(second["original_pts"], WRAP - 90000)
        self.assertEqual(second["start_original_pts"], WRAP + 90000)
        fixture = v2.case("restart_after_wrap")
        generation = self.generation(second)
        self.stop()
        for segment in fixture["segments"][:2]:
            meta, payload = self.pair(fixture, segment, second, generation)
            self.assertEqual(self.store.ingest(meta, payload), "stored")
        found = self.store.resolve(self.sid, generation, 0, 90000)
        self.assertEqual(found["original_pts"], WRAP + 90000)
        self.assertEqual(found["utc_us"], first["utc_anchor_us"] + 2_000_000)
        self.assertEqual(found["original"]["status"], "READY")
        self.assertEqual(first["start_original_pts"], WRAP - 90000)

    def test_a_restart_on_the_wrong_cycle_is_refused(self):
        self.attach_after("wrap", WRAP + 10000)
        second = self.observer.epochs[0]
        generation = self.generation(second)
        fixture = v2.case("restart_after_wrap")
        meta, payload = self.pair(fixture, fixture["segments"][0], second, generation)
        wrong = dict(meta, start_original_pts=meta["start_original_pts"] - WRAP)
        with self.assertRaisesRegex(Rejected, "original_pts_domain_mismatch"):
            self.store.ingest(wrong, payload)
        with self.assertRaises(Rejected):
            self.store.reserve_generation(
                self.sid,
                original_timeline_id=0,
                start_original_pts=second["original_pts"] - 1,
                backend="cpu",
            )

    def test_original_reconnect_starts_a_new_timeline_and_generation(self):
        self.player.play(v2.original("restart"))
        self.player.reconnect()
        self.player.play(v2.original("wrap"))
        first, second = self.observer.epochs
        self.assertEqual(
            (first["original_timeline_id"], second["original_timeline_id"]), (0, 1)
        )
        g0, g1 = self.generation(first), self.generation(second)
        self.stop()
        self.assertEqual(self.observer.ended, [0, 1])
        self.ingest_case("restart", first, g0)
        self.ingest_case("wrap", second, g1)
        self.assertEqual((g0, g1), (0, 1))
        a = self.store.resolve(self.sid, g0, 0, 990000)
        b = self.store.resolve(self.sid, g1, 0, 7200)
        self.assertEqual(
            (a["original"]["discontinuity"], b["original"]["discontinuity"]), (0, 1)
        )
        self.assertEqual(
            (a["original"]["status"], b["original"]["status"]), ("READY", "READY")
        )
        self.assertEqual(b["utc_us"], second["utc_anchor_us"] + second["elapsed_us"])
        # The gap between the two timelines is a time gap, not hidden.
        self.assertEqual(len(self.store.time_gaps(self.sid)), 1)


class GenerationTest(V2Case):
    def prepare(self):
        self.player.play(v2.original("restart"))
        return self.observer.epochs[0]

    def test_registered_before_the_encoder_and_durable(self):
        announcement = self.prepare()
        generation = self.generation(announcement)
        other = Catalog(self.storage.catalog_path)  # another process
        self.addCleanup(other.close)
        row = ProxyStore(other, self.storage).generation(self.sid, generation)
        self.assertEqual(
            (row["state"], row["backend"], row["original_timeline"]),
            ("STARTING", "cpu", 0),
        )
        with self.assertRaisesRegex(Rejected, "backend_not_explicit"):
            self.store.reserve_generation(
                self.sid,
                original_timeline_id=0,
                start_original_pts=announcement["start_original_pts"],
                backend="auto",
            )
        fixture = v2.case("restart")
        meta, payload = self.pair(
            fixture, fixture["segments"][0], announcement, generation
        )
        with self.assertRaisesRegex(Rejected, "generation_not_registered"):
            self.store.ingest(dict(meta, discontinuity=9, proxy_generation=9), payload)
        self.store.generation_running(self.sid, generation, active_backend="cpu")
        self.assertEqual(
            self.store.generation(self.sid, generation)["state"], "RUNNING"
        )

    def test_generation_that_produced_no_segment(self):
        announcement = self.prepare()
        failed = self.generation(announcement)
        done = self.generation(announcement)
        lost = self.generation(announcement)
        self.stop()
        self.store.finish_generation(
            self.sid, failed, status="FAILED", failure="constructor_error",
            confirmed_end=True,
        )  # fmt: skip
        again = self.store.finish_generation(
            self.sid, failed, status="FAILED", failure="constructor_error",
            confirmed_end=True,
        )  # fmt: skip
        self.assertEqual(again["state"], "FAILED")
        with self.assertRaisesRegex(Conflict, "generation_already_finished"):
            self.store.finish_generation(
                self.sid, failed, status="COMPLETED", confirmed_end=True
            )
        with self.assertRaisesRegex(Rejected, "completed_requires_confirmed_end"):
            self.store.finish_generation(self.sid, done, status="COMPLETED")
        self.store.finish_generation(
            self.sid, done, status="COMPLETED", confirmed_end=True, dropped=0
        )
        self.assertEqual(self.store.gaps(self.sid)[0]["discontinuity"], lost)
        # Nothing was produced by either, so no sequence is missing; the third
        # never reported and stays an unknown tail.
        self.assertEqual(
            [(g["discontinuity"], g["status"]) for g in self.store.gaps(self.sid)],
            [(lost, "UNKNOWN")],
        )
        self.assertEqual(
            self.store.recover_generations(self.sid, now_us() + 10**12), [lost]
        )
        row = self.store.generation(self.sid, lost)
        self.assertEqual((row["state"], row["failure"]), ("UNKNOWN", "owner_lost"))
        self.assertEqual(self.store.gaps(self.sid)[0]["reason"], "owner_lost")
        # A late, definite status replaces UNKNOWN; it is not a conflict.
        self.store.finish_generation(
            self.sid, lost, status="COMPLETED", confirmed_end=True
        )
        self.assertEqual(self.store.gaps(self.sid), [])
        self.assertTrue(self.store.final(self.catalog.session(self.sid)))

    def test_completed_with_a_missing_sequence_is_a_gap(self):
        announcement = self.prepare()
        generation = self.generation(announcement)
        fixture = v2.case("restart")
        for index in (0, 2):
            meta, payload = self.pair(
                fixture, fixture["segments"][index], announcement, generation
            )
            self.store.ingest(meta, payload)
        self.stop()
        self.store.finish_generation(
            self.sid,
            generation,
            status="COMPLETED",
            last_sequence=2,
            confirmed_end=True,
        )
        self.assertEqual(
            [(g["from_sequence"], g["to_sequence"]) for g in self.store.gaps(self.sid)],
            [(1, 2)],
        )
        self.assertFalse(self.store.complete(self.sid))
        meta, payload = self.pair(
            fixture, fixture["segments"][1], announcement, generation
        )
        self.store.ingest(meta, payload)
        self.assertEqual(self.store.gaps(self.sid), [])
        self.assertTrue(self.store.complete(self.sid))

    def test_proxy_that_stops_early_is_not_complete(self):
        announcement = self.prepare()
        generation = self.generation(announcement)
        fixture = v2.case("restart")
        meta, payload = self.pair(
            fixture, fixture["segments"][0], announcement, generation
        )
        self.store.ingest(meta, payload)
        self.stop()
        # Its own status is orderly, but 4 s of the original have no proxy.
        self.store.finish_generation(
            self.sid,
            generation,
            status="COMPLETED",
            last_sequence=0,
            confirmed_end=True,
        )
        self.assertEqual(self.store.gaps(self.sid), [])
        tail = self.store.time_gaps(self.sid)
        self.assertEqual(len(tail), 1)
        self.assertGreater(tail[0]["to_us"] - tail[0]["from_us"], 3_000_000)
        self.assertIsNone(tail[0]["before"])
        self.assertFalse(self.store.complete(self.sid))
        client = TestClient(create_app(self.settings))
        body = client.get(
            f"/api/v1/sessions/{self.sid}/availability", headers=AUTH
        ).json()
        self.assertFalse(body["proxy_complete"])
        self.assertEqual(len(body["proxy_time_gaps"]), 1)

    def test_lifecycle_messages(self):
        announcement = self.prepare()
        opened = self.store.handle(
            {
                "contract_version": "2.0",
                "type": "open",
                "session": self.sid,
                "original_timeline_id": announcement["original_timeline_id"],
                "start_original_pts": announcement["start_original_pts"],
                "backend": "cpu",
            }
        )
        for name in ("original_pts", "elapsed_us", "utc_anchor_us", "fps"):
            self.assertEqual(opened[name], announcement[name])
        self.assertEqual(opened["state"], "STARTING")
        base = {
            "contract_version": "2.0",
            "session": self.sid,
            "proxy_generation": opened["proxy_generation"],
            "original_timeline_id": 0,
        }
        self.assertEqual(
            self.store.handle(dict(base, type="running", active_backend="cpu"))[
                "state"
            ],
            "RUNNING",
        )
        ended = dict(base, type="end", status="COMPLETED", last_sequence=None,
                     confirmed_end=True, dropped=0, exit_code=0)  # fmt: skip
        self.assertEqual(self.store.handle(ended)["state"], "COMPLETED")
        self.assertEqual(self.store.handle(ended)["state"], "COMPLETED")
        with self.assertRaisesRegex(Rejected, "unsupported_contract_version"):
            self.store.handle(dict(ended, contract_version="9.0"))
        self.assertEqual(
            negotiate({"contract_version": "2.1"})["contract_version"], "2.0"
        )
        with self.assertRaisesRegex(Rejected, "unsupported_contract_version"):
            negotiate({"contract_version": "3.0"})
        with self.assertRaisesRegex(Rejected, "unsupported_capability"):
            negotiate({"contract_version": "2.0", "required_capabilities": ["x"]})
        # The registry is exposed read-only.
        client = TestClient(create_app(self.settings))
        body = client.get(
            f"/api/v1/sessions/{self.sid}/proxy/generations", headers=AUTH
        ).json()
        self.assertEqual(body["generations"][0]["state"], "COMPLETED")
        self.assertEqual(body["generations"][0]["backend"], "cpu")

    def test_mixing_versions_in_one_generation_is_refused(self):
        announcement = self.prepare()
        generation = self.generation(announcement)
        fixture = v2.case("restart")
        meta, payload = self.pair(
            fixture, fixture["segments"][0], announcement, generation
        )
        with self.assertRaisesRegex(Rejected, "contract_version_mixed"):
            self.store.ingest(v2.to_legacy(meta), payload)


class DurabilityTest(V2Case):
    def prepare(self):
        self.player.play(v2.original("restart"))
        announcement = self.observer.epochs[0]
        generation = self.generation(announcement)
        fixture = v2.case("restart")
        meta, payload = self.pair(
            fixture, fixture["segments"][0], announcement, generation
        )
        return meta, payload, generation

    def test_redelivery_is_idempotent_and_a_change_is_a_conflict(self):
        meta, payload, generation = self.prepare()
        first = self.store.ingest_ack(meta, payload)
        again = self.store.ingest_ack(json.dumps(meta).encode(), payload)
        self.assertEqual((first["status"], again["status"]), ("stored", "duplicate"))
        self.assertEqual(
            {k: v for k, v in first.items() if k != "status"},
            {k: v for k, v in again.items() if k != "status"},
        )
        self.assertEqual(first["ts_sha256"], sha256(payload).hexdigest())
        self.assertEqual(
            (first["type"], first["proxy_generation"], first["sequence"]),
            ("ack", generation, 0),
        )
        changed = dict(meta, tracks=[])
        with self.assertRaisesRegex(Rejected, "conflict"):
            self.store.ingest_ack(changed, payload)
        row = self.store.row(self.sid, generation, 0)
        self.assertEqual(self.store.read(row, "segment.ts"), payload)
        self.assertEqual(len(self.store.conflicts(self.sid)), 1)

    def test_crash_during_the_durable_write_gives_no_ack_and_recovers(self):
        meta, payload, generation = self.prepare()
        # Crash after the pair was published but before the catalog row.
        with mock.patch.object(
            ProxyStore, "_commit", side_effect=sqlite3.OperationalError("crash")
        ):
            with self.assertRaises(sqlite3.OperationalError):
                self.store.ingest_ack(meta, payload)
        self.assertIsNone(self.store.row(self.sid, generation, 0))
        # A crash in the middle of the temporary write.
        stray = self.store.directory(self.sid) / str(generation) / ".tmp-dead"
        stray.mkdir(parents=True)
        (stray / "segment.ts").write_bytes(payload[:100])
        other = Catalog(self.storage.catalog_path)
        self.addCleanup(other.close)
        restarted = ProxyStore(other, self.storage)
        result = restarted.recover(self.sid)
        self.assertEqual((result["recovered"], result["discarded"]), (1, 1))
        # Redelivery of what the producer never saw acknowledged.
        self.assertEqual(restarted.ingest_ack(meta, payload)["status"], "duplicate")
        self.assertEqual(
            restarted.row(self.sid, generation, 0)["ts_sha256"],
            sha256(payload).hexdigest(),
        )

    def test_no_ack_when_the_disk_refuses(self):
        meta, payload, generation = self.prepare()
        with mock.patch("dvr.proxy_store.os.fsync", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.store.ingest_ack(meta, payload)
        self.assertIsNone(self.store.row(self.sid, generation, 0))
        self.assertEqual(self.store.ingest_ack(meta, payload)["status"], "stored")


class DurationTest(V2Case):
    def test_strictly_at_most_eight_seconds(self):
        self.player.play(v2.original("half100"))
        announcement = self.observer.epochs[0]
        generation = self.generation(announcement)
        outcome = {}
        for name in ("half100", "half96", "half90"):
            fixture = v2.case(name)
            for segment in fixture["segments"]:
                meta, payload = self.pair(fixture, segment, announcement, generation)
                try:
                    outcome[(name, segment["sequence"])] = self.store.ingest(
                        meta, payload
                    )
                except Rejected as error:
                    outcome[(name, segment["sequence"])] = error.code
                generation = generation  # the same key is tried per case below
                self.catalog.db.execute(
                    "DELETE FROM proxy_segments WHERE session_id=?", (self.sid,)
                )
                shutil.rmtree(
                    self.store.pair_directory(
                        self.sid, generation, segment["sequence"]
                    ),
                    ignore_errors=True,
                )
        self.assertEqual(
            outcome[("half100", 0)], "segment_exceeds_target_duration"
        )  # 8.333 s
        self.assertEqual(outcome[("half96", 0)], "stored")  # exactly 720000 ticks
        self.assertEqual(outcome[("half90", 0)], "stored")  # 7.5 s
        self.assertEqual(outcome[("half100", 1)], "stored")

    def test_one_tick_over_and_rounding_are_both_refused(self):
        self.player.play(v2.original("half100"))
        announcement = self.observer.epochs[0]
        generation = self.generation(announcement)
        fixture = v2.case("half96")
        meta, payload = self.pair(
            fixture, fixture["segments"][0], announcement, generation
        )
        over = dict(meta, proxy_ticks=[meta["proxy_ticks"][0], meta["proxy_ticks"][1] + 1],
                    duration=720001 / 90000)  # fmt: skip
        with self.assertRaisesRegex(Rejected, "segment_exceeds_target_duration"):
            self.store.ingest(over, payload)
        # 8.4 s used to pass because round(8.4) == 8.
        rounded = dict(meta, proxy_ticks=[meta["proxy_ticks"][0], meta["proxy_ticks"][0] + 756000],
                       duration=8.4)  # fmt: skip
        with self.assertRaisesRegex(Rejected, "segment_exceeds_target_duration"):
            self.store.ingest(rounded, payload)
        # A reported duration that is not the mapped one.
        short = dict(meta, duration=7.5)
        with self.assertRaisesRegex(Rejected, "duration_does_not_match_map"):
            self.store.ingest(short, payload)
        self.assertEqual(self.store.ingest(meta, payload), "stored")


class IsolationTest(V2Case):
    def test_previous_sessions_are_preserved(self):
        self.player.play(v2.original("restart"))
        announcement = self.observer.epochs[0]
        generation, _ = self.ingest_case("restart", announcement)
        self.stop()
        before = {
            row["seq"]: (row["ts_sha256"], row["map_sha256"])
            for row in self.store.rows(self.sid)
        }
        first_session = self.sid
        # A new session on the same channel, with its own generations from 0.
        self.player.reconnect()
        self.sid = self.start()
        self.player.play(v2.original("wrap"))
        second = self.observer.epochs[-1]
        self.assertEqual(second["session"], self.sid)
        other, _ = self.ingest_case("wrap", second)
        self.assertEqual((generation, other), (0, 0))
        after = {
            row["seq"]: (row["ts_sha256"], row["map_sha256"])
            for row in self.store.rows(first_session)
        }
        self.assertEqual(before, after)
        found = self.store.resolve(first_session, 0, 0, 990000)
        self.assertEqual(found["original"]["status"], "READY")
        self.assertEqual(
            self.store.resolve(self.sid, 0, 0, 7200)["original"]["status"], "READY"
        )
        self.assertEqual(self.catalog.session(first_session)["state"], "completed")


class ArchiveAndLegacyTest(V2Case):
    def test_archive_keeps_v2_pairs_generations_and_unchanged_maps(self):
        from dvr.archiver import LocalArchive, run_once

        self.player.play(v2.original("wrap"))
        announcement = self.observer.epochs[0]
        generation = self.generation(announcement)
        empty = self.generation(announcement)
        self.stop()
        self.ingest_case("wrap", announcement, generation)
        self.store.finish_generation(
            self.sid,
            generation,
            status="COMPLETED",
            last_sequence=2,
            confirmed_end=True,
        )
        self.store.finish_generation(
            self.sid,
            empty,
            status="FAILED",
            failure="constructor_error",
            confirmed_end=True,
        )
        self.catalog.db.execute("UPDATE sessions SET archive_state='requested'")
        run_once(self.catalog, self.storage, LocalArchive(self.settings.archive_root))
        self.assertEqual(self.catalog.session(self.sid)["archive_state"], "archived")
        target = Path(self.settings.archive_root) / self.sid / "proxy"
        row = self.store.row(self.sid, generation, 1)
        self.assertEqual(
            sha256(
                (target / str(generation) / "000000001.json").read_bytes()
            ).hexdigest(),
            row["map_sha256"],
        )
        catalog = json.loads((target / "catalog.json").read_text())
        self.assertEqual(
            [(g["generation"], g["state"]) for g in catalog["generations"]],
            [(generation, "COMPLETED"), (empty, "FAILED")],
        )
        self.assertTrue(catalog["complete"])

    def test_old_finish_epoch_without_any_pair_is_recorded(self):
        self.player.play(v2.original("restart"))
        self.stop()
        self.store.finish_epoch(self.sid, 4, None, "constructor_error")
        row = self.store.generation(self.sid, 4)
        self.assertEqual((row["contract_version"], row["state"]), ("1.0", "FAILED"))
        self.assertEqual(
            [
                (g["discontinuity"], g["status"], g["reason"])
                for g in self.store.gaps(self.sid)
            ],
            [(4, "UNKNOWN", "constructor_error")],
        )

    def test_a_database_from_before_2_0_is_migrated_without_touching_maps(self):
        self.player.play(v2.original("restart"))
        announcement = self.observer.epochs[0]
        fixture = v2.case("restart")
        meta = v2.to_legacy(
            v2.compose(fixture, fixture["segments"][0], announcement, 0)
        )
        raw = json.dumps(meta).encode()
        self.store.ingest(raw, v2.segment_ts(fixture["segments"][0]))
        # Make it look like a database written by 2B.1.
        self.catalog.db.execute("DROP TABLE proxy_generations")
        self.catalog.db.execute(
            "ALTER TABLE proxy_segments DROP COLUMN contract_version"
        )
        self.catalog.db.execute(
            "ALTER TABLE proxy_segments DROP COLUMN original_timeline"
        )
        self.catalog.db.execute(
            "ALTER TABLE proxy_segments DROP COLUMN unlisted_reason"
        )
        other = Catalog(self.storage.catalog_path)
        self.addCleanup(other.close)
        migrated = ProxyStore(other, self.storage)
        row = migrated.row(self.sid, 0, 0)
        self.assertEqual(row["contract_version"], "1.0")
        self.assertEqual(migrated.read(row, "map.json"), raw)
        self.assertEqual(migrated.generation(self.sid, 0)["contract_version"], "1.0")
        found = migrated.resolve(self.sid, 0, 0, fixture["segments"][0]["frames"][0][2])
        self.assertNotEqual(found["original"]["status"], "UNVERIFIED")


class StalledStorageTest(V2Case):
    def test_a_stalled_proxy_store_never_blocks_the_original(self):
        announcement = None
        data = v2.original("restart")
        # Reserve before the first record would be better, but any epoch will do.
        gate, acks, rejects = threading.Event(), [], []
        other = Catalog(self.storage.catalog_path)
        self.addCleanup(other.close)
        inner = ProxyStore(other, self.storage)

        class Stalled:
            record_drop = staticmethod(inner.record_drop)
            record_loss = staticmethod(inner.record_loss)

            def ingest_ack(self, meta, payload):
                gate.wait(30)
                return inner.ingest_ack(meta, payload)

        worker = IngestWorker(
            Stalled(), acks.append, lambda key, code: rejects.append((key, code)),
            max_pairs=3, max_bytes=1 << 30,
        ).start()  # fmt: skip
        self.addCleanup(worker.stop)
        self.player.play(data)
        announcement = self.observer.epochs[0]
        generation = self.generation(announcement)
        fixture = v2.case("restart")
        pairs = [
            self.pair(fixture, segment, announcement, generation)
            for segment in fixture["segments"]
        ]
        # The recorder keeps writing while the consumer is stalled.
        started = now_us()
        before = len(self.catalog.segments(self.sid))
        self.player.reconnect()
        self.player.play(v2.original("wrap"))
        self.assertLess(now_us() - started, 20_000_000)
        self.assertGreater(len(self.catalog.segments(self.sid)), before)
        results = [worker.submit(meta, payload) for meta, payload in pairs * 3]
        self.assertEqual(results.count(True), 3)  # the one in progress counts
        self.assertEqual(results.count(False), len(pairs) * 3 - 3)
        started = now_us()
        for _ in range(500):
            worker.submit(*pairs[0])  # never waits
        self.assertLess(now_us() - started, 2_000_000)
        snapshot = worker.snapshot()
        self.assertEqual(snapshot["acknowledged"], 0)
        gate.set()
        for _ in range(100):  # "queued" leaves out the pair being written
            snap = worker.snapshot()
            if (
                snap["queued"] == 0
                and not snap["writing"]
                and snap["acknowledged"] == 3
            ):
                break
            threading.Event().wait(0.1)
        self.assertEqual(
            [a["sequence"] for a in acks if a["status"] == "stored"], [0, 1, 2]
        )
        self.assertEqual(rejects, [])
        worker.stop()
        # Every overflow is recorded with its key.
        self.assertTrue(self.store.losses(self.sid))
        self.assertEqual(
            {d["reason"] for d in self.store.losses(self.sid)}, {"queue_overflow"}
        )
        self.assertEqual(self.catalog.session(self.sid)["state"], "recording")


if __name__ == "__main__":
    unittest.main()
