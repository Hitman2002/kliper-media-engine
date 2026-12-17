"""Acceptance tests of the durable Proxy DVR with the Phase 2C handoff samples.

The 14 frame maps of the handoff are in fixtures/dvr-2c. Their TS files are not
committed: by default each is replaced by a minimal stream with the same video
PTS. Set KLIPER_DVR_2C_ZIP to Clipper-2C.zip to use the delivered TS bytes.
"""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
import zipfile

from fastapi.testclient import TestClient

from dvr.api import create_app
from dvr.archiver import LocalArchive, run_once
from dvr.catalog import Catalog, Conflict, now_us
from dvr.proxy_store import ProxyStore, Rejected, utc_us
from dvr.recorder import Channel
from dvr.settings import Settings
from dvr.storage import Storage
from dvr.tests.test_dvr import AUTH, CHANNEL_A, TOKEN, Feed, make_ts

FIXTURES = Path(__file__).parent / "fixtures" / "dvr-2c"
INDEX = json.loads((FIXTURES / "fixtures.json").read_text())


def packet(pid, payload, *, start=True, keyframe=False):
    adaptation = bytes([1, 0x40]) if keyframe else b""
    room = 184 - len(adaptation)
    assert len(payload) <= room
    stuffing = room - len(payload)
    if stuffing:
        if adaptation:
            adaptation = bytes([1 + stuffing, 0x40]) + b"\xff" * stuffing
        elif stuffing == 1:
            adaptation = b"\x00"
        else:
            adaptation = bytes([stuffing - 1, 0]) + b"\xff" * (stuffing - 2)
    control = 0x30 if adaptation else 0x10
    head = bytes([0x47, (0x40 if start else 0) | pid >> 8, pid & 0xFF, control])
    return head + adaptation + payload


def synthetic_ts(frames):
    """PAT, PMT and one video PES header per mapped frame, with its proxy PTS."""
    pat = bytes([0, 0, 0xB0, 13, 0, 1, 0xC1, 0, 0, 0, 1, 0xF0, 0, 0, 0, 0, 0])
    pmt = bytes([0, 2, 0xB0, 18, 0, 1, 0xC1, 0, 0, 0xE1, 0, 0xF0, 0,
                 0x1B, 0xE1, 0, 0xF0, 0, 0, 0, 0, 0])  # fmt: skip
    packets = [packet(0, pat), packet(0x1000, pmt)]
    for number, (_, _, pts) in enumerate(frames):
        stamp = bytes([
            0x21 | (pts >> 29 & 0x0E), pts >> 22 & 0xFF, 1 | (pts >> 14 & 0xFE),
            pts >> 7 & 0xFF, 1 | (pts << 1 & 0xFE),
        ])  # fmt: skip
        pes = b"\x00\x00\x01\xe0\x00\x00\x80\x80\x05" + stamp
        packets.append(packet(0x100, pes, keyframe=number == 0))
    return b"".join(packets)


def load_pairs():
    """(key, map bytes, TS bytes) of the 14 handoff segments."""
    archive = os.environ.get("KLIPER_DVR_2C_ZIP")
    zipped = zipfile.ZipFile(archive) if archive else None
    pairs = []
    for item in INDEX["segments"]:
        raw = (FIXTURES / item["map_path"]).read_bytes()
        assert sha256(raw).hexdigest() == item["map_file_sha256"]
        if zipped:
            payload = zipped.read(item["ts"])
            assert sha256(payload).hexdigest() == item["ts_sha256"]
        else:
            payload = synthetic_ts(json.loads(raw)["frames"])
        pairs.append((tuple(item["key"]), raw, payload))
    return pairs


class ProxyStoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dvr", dir="/tmp")
        self.base = Path(self.tmp.name)
        self.settings = Settings(
            root=str(self.base / "root"),
            channels={CHANNEL_A: "Court 1"},
            quota_bytes=1 << 30,
            min_free_bytes=0,
            archive_root=str(self.base / "archive"),
            credentials=(
                {
                    "actor": "clipper",
                    "role": "manage",
                    "digest": sha256(TOKEN.encode()).hexdigest(),
                },
            ),
        )
        self.storage = Storage(
            self.settings.root, self.settings.quota_bytes, self.settings.min_free_bytes
        )
        self.catalog = Catalog(self.storage.catalog_path)
        self.store = ProxyStore(self.catalog, self.storage)
        self.app = TestClient(create_app(self.settings))
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.catalog.close)

    def session(self, session_id="match", anchor="2026-01-01T00:00:00+00:00"):
        """A recording session with its time anchor, as the recorder creates it."""
        self.catalog.db.execute(
            "INSERT INTO sessions (id,channel_id,state,created_us) "
            "VALUES (?,?,'recording',?)",
            (session_id, CHANNEL_A, now_us()),
        )
        self.catalog.db.execute(
            "INSERT INTO timelines VALUES (?,0,?,900000,'25/1')",
            (session_id, utc_us(anchor)),
        )

    def end(self, session_id="match"):
        self.catalog.db.execute(
            "UPDATE sessions SET state='completed', ended_us=? WHERE id=?",
            (now_us(), session_id),
        )

    def ingest_all(self):
        pairs = load_pairs()
        for _, raw, payload in pairs:
            self.assertEqual(self.store.ingest(raw, payload), "stored")
        return pairs

    def check_queries(self, store):
        for query in INDEX["lookup_tests"]:
            session, _, epoch, seq = query["key"]
            found = store.resolve(session, epoch, seq, query["proxy_pts"])
            self.assertEqual(
                (found["input_frame"], found["original_pts"]),
                (query["expected_input_frame"], query["expected_original_pts"]),
                query["key"],
            )


class AcceptanceTest(ProxyStoreCase):
    def test_all_frames_and_the_five_control_queries(self):
        self.session()
        pairs = self.ingest_all()
        frames = 0
        for (_, _, epoch, seq), raw, payload in pairs:
            row = self.store.row("match", epoch, seq)
            self.assertEqual(self.store.read(row, "map.json"), raw)
            self.assertEqual(self.store.read(row, "segment.ts"), payload)
            for index, original, proxy in json.loads(raw)["frames"]:
                found = self.store.resolve("match", epoch, seq, proxy)
                self.assertEqual(
                    (found["input_frame"], found["original_pts"]), (index, original)
                )
                frames += 1
        self.assertEqual((len(pairs), frames), (14, 1065))
        self.check_queries(self.store)
        first = self.store.resolve("match", 0, 0, 1008000)
        self.assertEqual(first["utc"], "2026-01-01T00:00:01.200Z")
        # Never the nearest frame.
        with self.assertRaisesRegex(Conflict, "frame_unavailable"):
            self.store.resolve("match", 0, 0, 1008001)

    def test_first_map_stays_available_through_the_whole_life_of_the_session(self):
        self.session()
        pairs = load_pairs()
        key, raw, payload = pairs[0]
        url = "/api/v1/sessions/{}/proxy/segments/0/0"
        self.store.ingest(raw, payload)

        def check(session_id="match"):
            client = TestClient(create_app(self.settings))  # a restarted reader
            response = client.get(url.format(session_id) + "/map", headers=AUTH)
            self.assertEqual(response.content, raw)
            catalog = Catalog(self.storage.catalog_path)
            try:
                self.check_queries_partial(ProxyStore(catalog, self.storage))
            finally:
                catalog.close()

        check()  # while recording
        for _, later_raw, later_payload in pairs[1:]:
            self.store.ingest(later_raw, later_payload)
        check()  # long after it left any five-segment live window
        self.check_queries(self.store)
        self.end()
        for epoch in self.store.epochs("match"):
            last = max(
                r["seq"]
                for r in self.store.rows("match")
                if r["epoch"] == epoch["epoch"]
            )
            self.store.finish_epoch("match", epoch["epoch"], last)
        check()  # after finalization
        self.catalog.db.execute(
            "INSERT INTO sessions (id,channel_id,state,created_us) "
            "VALUES ('next',?,'recording',?)",
            (CHANNEL_A, now_us()),
        )
        check()  # after a new session on the same channel
        self.assertEqual(self.store.rows("next"), [])

    def check_queries_partial(self, store):
        query = INDEX["lookup_tests"][0]
        found = store.resolve("match", 0, 0, query["proxy_pts"])
        self.assertEqual(found["input_frame"], query["expected_input_frame"])

    def test_duplicate_and_conflict_never_replace_a_stored_pair(self):
        self.session()
        _, raw, payload = load_pairs()[0]
        self.assertEqual(self.store.ingest(raw, payload), "stored")
        # The same content serialized differently is the same pair.
        self.assertEqual(self.store.ingest(json.loads(raw), payload), "duplicate")
        used = self.catalog.used_bytes()
        changed = json.loads(raw)
        changed["tracks"] = []
        for _ in range(2):
            self.assertEqual(self.store.ingest(changed, payload), "conflict")
        self.assertEqual(len(self.store.conflicts("match")), 1)
        self.assertEqual(self.catalog.used_bytes(), used)
        self.assertEqual(
            self.store.read(self.store.row("match", 0, 0), "map.json"), raw
        )

    def test_invalid_pairs_are_not_stored(self):
        self.session()
        pairs = load_pairs()
        _, raw, payload = pairs[0]
        cases = {
            "frames_not_continuous": lambda m: m["frames"].pop(3),
            "mux_offset_not_constant": lambda m: m["frames"][3].__setitem__(2, 1),
            "utc_anchor_differs_from_session": lambda m: m.update(
                utc_anchor="2026-01-01T00:00:01+00:00"
            ),
            "not_a_closed_proxy_segment": lambda m: m.update(closed=False),
            "invalid_map": lambda m: m.pop("frames"),
            "session_not_found": lambda m: m.update(session="../etc"),
        }
        for code, change in cases.items():
            metadata = json.loads(raw)
            change(metadata)
            with self.subTest(code), self.assertRaises(Rejected) as caught:
                self.store.ingest(metadata, payload)
            self.assertEqual(caught.exception.code, code)
        for bad in (pairs[1][2], payload[:-100], b""):
            with self.subTest(size=len(bad)), self.assertRaises(Rejected):
                self.store.ingest(raw, bad)
        self.assertEqual(self.store.rows("match"), [])

    def test_interrupted_write_leaves_no_half_pair_and_recovers(self):
        self.session()
        (_, raw, payload), (_, raw1, payload1) = load_pairs()[:2]
        # Dies between the TS and the map: only a private directory is left.
        real_fsync, calls = os.fsync, []

        def fail_second(descriptor):
            calls.append(descriptor)
            if len(calls) == 2:
                raise KeyboardInterrupt
            real_fsync(descriptor)

        self.store._directories("match", "proxy", "0")
        with mock.patch("os.fsync", fail_second), self.assertRaises(KeyboardInterrupt):
            self.store.ingest(raw, payload)
        self.assertEqual(self.store.rows("match"), [])
        self.assertFalse(self.store.pair_directory("match", 0, 0).exists())
        self.assertEqual(self.store.recover("match")["discarded"], 1)
        # Dies after publication, before the catalog: recovery completes it.
        with mock.patch.object(ProxyStore, "_commit", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.store.ingest(raw, payload)
        self.assertEqual(self.store.rows("match"), [])
        self.assertEqual(self.store.recover("match")["recovered"], 1)
        self.assertEqual(self.store.ingest(raw, payload), "duplicate")
        # A damaged, uncatalogued pair is not accepted.
        with mock.patch.object(ProxyStore, "_commit", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.store.ingest(raw1, payload1)
        (self.store.pair_directory("match", 0, 1) / "map.json").write_text("{")
        self.assertEqual(self.store.recover("match")["rejected"], 1)
        self.assertIsNone(self.store.row("match", 0, 1))
        self.assertEqual(self.store.ingest(raw1, payload1), "stored")

    def test_gaps_tail_late_pairs_and_playlist(self):
        self.session()
        pairs = {(k[2], k[3]): (raw, ts) for k, raw, ts in load_pairs()}
        for key in ((1, 0), (1, 2), (2, 0)):
            self.store.ingest(*pairs[key])
        gap = {
            "discontinuity": 1,
            "from_sequence": 1,
            "to_sequence": 2,
            "status": "GAP",
            "reason": "not_received",
        }
        self.assertIn(gap, self.store.gaps("match"))
        app = TestClient(create_app(self.settings))
        playlist = app.get("/proxy/match/index.m3u8", headers=AUTH).text
        self.assertEqual(playlist.count("#EXT-X-DISCONTINUITY"), 2)
        self.assertEqual(playlist.count("#EXTINF"), 3)
        self.assertIn("#EXT-X-TARGETDURATION:8", playlist)
        self.assertNotIn("ENDLIST", playlist)
        media = app.get("/proxy/match/2/000000000.ts", headers=AUTH)
        self.assertEqual(media.content, pairs[(2, 0)][1])
        self.assertEqual(app.get("/proxy/match/index.m3u8").status_code, 401)
        ready = app.get("/api/v1/sessions/match/availability", headers=AUTH).json()
        self.assertEqual(ready["proxy_gaps"], [gap])
        self.assertEqual(len(ready["proxy"]), 3)
        self.store.ingest(*pairs[(1, 1)])  # late: stored, not inserted into EVENT
        self.assertEqual(
            [(r["epoch"], r["seq"]) for r in self.store.rows("match") if r["listed"]],
            [(1, 0), (1, 2), (2, 0)],
        )
        self.assertNotIn(gap, self.store.gaps("match"))
        self.store.finish_epoch("match", 1, 4, "input_overflow")
        self.assertIn(
            (1, 3, 5, "GAP", "input_overflow"),
            [tuple(g.values()) for g in self.store.gaps("match")],
        )
        self.end()
        unknown = [g for g in self.store.gaps("match") if g["discontinuity"] == 2]
        self.assertEqual(unknown[0]["status"], "UNKNOWN")
        self.assertFalse(self.store.final(self.catalog.session("match")))
        self.store.finish_epoch("match", 2, 0)
        self.assertTrue(self.store.final(self.catalog.session("match")))

    def test_quota_keeps_room_for_the_original_and_damage_is_reported(self):
        self.session()
        _, raw, payload = load_pairs()[0]
        self.storage.quota_bytes = len(payload) + len(raw)
        with self.assertRaisesRegex(Rejected, "quota_exceeded"):
            self.store.ingest(raw, payload)
        self.storage.quota_bytes = 1 << 30
        self.store.ingest(raw, payload)
        row = self.store.row("match", 0, 0)
        directory = self.store.pair_directory("match", 0, 0)
        (directory / "map.json").write_bytes(raw.replace(b"srp", b"xxx"))
        with self.assertRaisesRegex(Conflict, "map_missing"):
            self.store.resolve("match", 0, 0, 1008000)
        (directory / "segment.ts").unlink()
        self.assertEqual(self.store.status(row), "MEDIA_MISSING")

    def test_archive_keeps_every_map_and_epoch_reference(self):
        self.session()
        self.ingest_all()
        self.end()
        self.catalog.db.execute("UPDATE sessions SET archive_state='requested'")
        run_once(self.catalog, self.storage, LocalArchive(self.settings.archive_root))
        self.assertEqual(self.catalog.session("match")["archive_state"], "archived")
        target = Path(self.settings.archive_root) / "match"
        for item in INDEX["segments"]:
            _, _, epoch, seq = item["key"]
            data = (target / "proxy" / str(epoch) / f"{seq:09d}.json").read_bytes()
            self.assertEqual(sha256(data).hexdigest(), item["map_file_sha256"])
        catalog = json.loads((target / "proxy" / "catalog.json").read_text())
        self.assertEqual(len(catalog["epochs"]), 5)
        self.assertEqual(json.loads((target / "session.json").read_text())["timelines"][0]["anchor_pts"], 900000)  # fmt: skip
        shutil.rmtree(target)


class Observer:
    def __init__(self, fail=False):
        self.events, self.fail = [], fail

    def epoch(self, value):
        if self.fail:
            raise RuntimeError("proxy died")
        self.events.append(("epoch", value))

    def data(self, value):
        self.events.append(("data", value))

    def end(self, value):
        self.events.append(("end", value))


class EarlyAnchorTest(ProxyStoreCase):
    """The recorder announces the epoch before the first segment closes."""

    def record(self, observer):
        channel = Channel(
            CHANNEL_A, self.catalog, self.storage, self.settings, observer
        )
        response = self.app.post(
            f"/api/v1/channels/{CHANNEL_A}/recording/start",
            headers={
                **AUTH,
                "Idempotency-Key": "c" * 8 + "-0000-4000-8000-" + "0" * 12,
            },
            json={},
        )
        session_id = response.json()["session_id"]
        channel.control()
        return channel, session_id

    def test_anchor_is_the_first_frame_and_exists_before_any_segment(self):
        # Large frames: what is buffered before the announcement exceeds 64 KiB.
        data = make_ts(self.base / "a.ts", 4, offset=1000, size="1280x720")
        observer = Observer()
        channel, session_id = self.record(observer)
        feed = Feed(channel)
        started = feed.clock_us
        feed.send(data[: len(data) // 4], seconds=1, control=False)
        self.assertEqual(self.catalog.segments(session_id), [])
        epochs = self.app.get(
            f"/api/v1/sessions/{session_id}/epochs", headers=AUTH
        ).json()
        self.assertEqual(epochs["epochs"][0]["fps"], "25/1")
        self.assertEqual(epochs["epochs"][0]["elapsed_us"], 0)
        self.assertLess(epochs["utc_anchor_us"] - started, 200_000)
        kind, epoch = observer.events[0]
        self.assertEqual(kind, "epoch")
        self.assertEqual(epoch["utc_anchor_us"], epochs["utc_anchor_us"])
        self.assertGreaterEqual(epoch["original_pts"], 90000 * 1000)

        feed.send(data[len(data) // 4 :], seconds=3, control=False)
        channel.writer.break_timeline("signal_lost")
        segments = self.catalog.segments(session_id)
        # The observer got exactly the recorded packets of the epoch, in order.
        sent = b"".join(v for k, v in observer.events if k == "data")
        recorded = b"".join(
            (self.storage.session_directory(session_id) / s["name"]).read_bytes()
            for s in segments
        )
        pid = channel.program.video_pid

        def video(blob):
            packets = (blob[i : i + 188] for i in range(0, len(blob), 188))
            return [p for p in packets if (p[1] & 0x1F) << 8 | p[2] == pid]

        self.assertEqual(video(sent), video(recorded))
        self.assertEqual(observer.events[-1], ("end", 0))
        self.assertTrue(all(len(v) <= 65536 for k, v in observer.events if k == "data"))
        self.assertEqual(segments[0]["pts_start"], epoch["original_pts"])

    def test_failing_observer_never_stops_the_original(self):
        data = make_ts(self.base / "a.ts", 6)
        channel, session_id = self.record(Observer(fail=True))
        with self.assertLogs("kliper.dvr", "ERROR"):
            Feed(channel).send(data, seconds=6, control=False)
        channel.writer.close_segment()
        self.assertGreaterEqual(len(self.catalog.segments(session_id)), 3)


if __name__ == "__main__":
    unittest.main()
