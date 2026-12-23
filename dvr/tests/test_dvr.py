"""Recorder, playlist and API behaviour on locally generated MPEG-TS (needs host ffmpeg)."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import uuid

from fastapi.testclient import TestClient

from dvr import mpegts
from dvr.api import create_app
from dvr.archiver import LocalArchive, run_once
from dvr.catalog import Catalog, now_us
from dvr.recorder import Channel
from dvr.settings import Settings
from dvr.storage import Storage
from dvr.wire import Decoder, Record, pack

CHANNEL_A = "11111111-1111-4111-8111-111111111111"
CHANNEL_B = "22222222-2222-4222-8222-222222222222"
TOKEN = "test-token-manage"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def make_ts(path, seconds=8, *, gop=25, offset=0, audio=1, size="160x120"):
    """H.264 (25 fps, keyframe every `gop` frames) with `audio` AAC tracks."""
    command = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={size}:rate=25",
    ]
    for track in range(audio):
        command += [
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={440 * (track + 1)}:sample_rate=48000",
        ]
    command += ["-map", "0:v"] + [
        x for t in range(audio) for x in ("-map", f"{t + 1}:a")
    ]
    command += [
        "-t",
        str(seconds),
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-g",
        str(gop),
        "-keyint_min",
        str(gop),
        "-sc_threshold",
        "0",
        "-c:a",
        "aac",
        "-output_ts_offset",
        str(offset),
        "-f",
        "mpegts",
        str(path),
    ]
    subprocess.run(command, check=True, timeout=60)
    return Path(path).read_bytes()


class Feed:
    """Plays a TS file into a Channel as the gateway would, with receive times."""

    def __init__(self, channel):
        self.channel, self.sequence, self.generation = channel, 0, 0
        self.clock_us = now_us()

    def send(self, data, *, skip=0, seconds=8, control=True):
        self.channel.feed_wait()  # the feed gate (S5-S7) is open before media flows
        self.sequence += skip
        chunks = [data[i : i + 1316] for i in range(0, len(data), 1316)]
        for number, chunk in enumerate(chunks):
            self.channel.record(
                Record(
                    self.generation,
                    self.sequence,
                    self.clock_us + int(number * seconds * 1e6 / len(chunks)),
                    chunk,
                )
            )
            self.sequence += 1
        self.clock_us += int(seconds * 1e6)
        if control:
            self.channel.control()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.media = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.media.cleanup)
        cls.first = make_ts(Path(cls.media.name) / "a.ts", audio=2)
        cls.second = make_ts(Path(cls.media.name) / "b.ts", offset=300)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.settings = Settings(
            root=str(self.root / "dvr"),
            channels={CHANNEL_A: {}, CHANNEL_B: {}},
            quota_bytes=1 << 30,
            min_free_bytes=0,
            archive_root=str(self.root / "archive"),
            public_base_url="http://testserver",
            credentials=(
                {
                    "actor": "t",
                    "role": "manage",
                    "digest": sha256(TOKEN.encode()).hexdigest(),
                },
            ),
        )
        self.api = TestClient(create_app(self.settings))
        self.storage = Storage(self.settings.root, 1 << 30, 0)
        self.catalog = Catalog(self.storage.catalog_path)
        self.addCleanup(self.catalog.close)

    def channel(self, channel_id=CHANNEL_A):
        return Channel(channel_id, self.catalog, self.storage, self.settings)

    def start(self, channel, key=None, **body):
        response = self.api.post(
            f"/api/v1/channels/{channel.id}/recording/start",
            json=body,
            headers={**AUTH, "Idempotency-Key": key or str(uuid.uuid4())},
        )
        self.assertEqual(response.status_code, 202, response.text)
        channel.control()
        return response.json()["session_id"]

    def stop(self, channel, session_id):
        response = self.api.post(
            f"/api/v1/channels/{channel.id}/recording/stop",
            json={"session_id": session_id},
            headers={**AUTH, "Idempotency-Key": str(uuid.uuid4())},
        )
        self.assertEqual(response.status_code, 202, response.text)
        channel.control()
        return response.json()

    def playlist(self, session_id):
        response = self.api.get(f"/dvr/{session_id}/index.m3u8", headers=AUTH)
        self.assertEqual(response.status_code, 200, response.text)
        return response.text

    def reasons(self, session_id):
        return [event["reason"] for event in self.catalog.events(session_id)]

    def snapshot(self, session_id):
        directory = self.storage.session_directory(session_id)
        return {p.name: sha256(p.read_bytes()).hexdigest() for p in directory.iterdir()}


class RecordingTest(Base):
    def test_active_playlist_grows_and_ends_only_after_stop(self):
        channel = self.channel()
        session = self.start(channel)
        self.assertEqual(
            self.api.get(f"/dvr/{session}/index.m3u8", headers=AUTH).status_code, 409
        )
        feed = Feed(channel)
        feed.send(self.first[: len(self.first) // 2 // 188 * 188], seconds=4)
        early = self.playlist(session)
        self.assertNotIn("#EXT-X-ENDLIST", early)
        self.assertIn("#EXT-X-PLAYLIST-TYPE:EVENT", early)
        self.assertIn("#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:0", early)
        feed.send(self.first[len(self.first) // 2 // 188 * 188 :], seconds=4)
        later = self.playlist(session)
        self.assertTrue(later.startswith(early), "published entries must not change")
        self.assertEqual(self.catalog.session(session)["state"], "recording")
        self.stop(channel, session)
        final = self.playlist(session)
        self.assertTrue(final.startswith(later) and final.endswith("#EXT-X-ENDLIST\n"))
        self.assertNotIn("DISCONTINUITY", final)
        durations = [s["duration"] for s in self.catalog.segments(session)]
        # DVR-TAIL-1: a Stop ends the last segment before the video unit that cannot be proven
        # whole (its PES packet has no declared length): one frame (0.04 s at 25 fps) is not kept.
        self.assertEqual(durations, [2.0, 2.0, 2.0, 1.96])

    def test_media_packets_are_original_and_both_audio_tracks_kept(self):
        channel = self.channel()
        session = self.start(channel)
        Feed(channel).send(self.first)
        self.stop(channel, session)
        directory = self.storage.session_directory(session)
        recorded = b"".join(
            (directory / s["name"]).read_bytes() for s in self.catalog.segments(session)
        )

        def media(data):
            packets = [data[i : i + 188] for i in range(0, len(data), 188)]
            return [p for p in packets if mpegts.pid_of(p) in (0x100, 0x101, 0x102)]

        # Media packets are the original ones, in order, from the first keyframe up to the last
        # whole video unit (DVR-TAIL-1: a Stop does not keep a unit that cannot be proven whole).
        original, kept = media(self.first), media(recorded)
        start = original.index(kept[0])
        self.assertEqual(kept, original[start : start + len(kept)])
        self.assertGreater(len(kept), 0.98 * len(original))
        self.assertLess(
            len(original) - start - len(kept), 80
        )  # less than one video unit and its audio
        probe = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_name",
                "-of",
                "csv=p=0",
                str(directory / "seg_00000001.ts"),
            ],
            text=True,
        ).split()
        self.assertEqual(sorted(set(probe)), ["aac", "h264"])
        self.assertEqual(probe.count("aac") % 2, 0)

    def test_loss_reconnect_and_timestamp_jump_stay_in_one_session(self):
        channel = self.channel()
        session = self.start(channel)
        feed = Feed(channel)
        feed.send(self.first)
        feed.send(self.first, skip=5)  # lost gateway messages
        feed.generation += 1
        feed.send(self.second)  # new source connection
        feed.send(self.first)  # same connection, timestamps jump back
        self.stop(channel, session)
        self.assertEqual(
            self.reasons(session), ["data_loss", "source_reconnect", "timestamp_jump"]
        )
        text = self.playlist(session)
        self.assertEqual(text.count("#EXT-X-DISCONTINUITY"), 3)
        segments = self.catalog.segments(session)
        self.assertEqual(
            [s["timeline"] for s in segments], sorted(s["timeline"] for s in segments)
        )
        self.assertEqual(len(self.catalog.timelines(session)), 4)
        times = [s["utc_us"] for s in segments]
        self.assertEqual(times, sorted(times), "UTC must not run backwards")
        self.assertEqual([s["seq"] for s in segments], list(range(len(segments))))

    def test_signal_loss_publishes_the_open_segment(self):
        channel = self.channel()
        session = self.start(channel)
        Feed(channel).send(self.first, control=False)
        before = len(self.catalog.segments(session))
        channel.last_data_us -= 6_000_000
        channel.control()
        self.assertEqual(len(self.catalog.segments(session)), before + 1)
        self.assertEqual(self.reasons(session), ["signal_lost"])

    def test_recorder_restart_resumes_the_session_without_overwriting(self):
        channel = self.channel()
        session = self.start(channel)
        Feed(channel).send(self.first)
        before = self.snapshot(
            session
        )  # includes the unfinished file of a killed process
        channel.writer.segment.handle.flush()
        restarted = self.channel()
        restarted.control()
        Feed(restarted).send(self.first)
        self.stop(restarted, session)
        after = self.snapshot(session)
        for name, digest in before.items():
            if name.startswith("seg_"):
                self.assertEqual(after[name], digest)
        self.assertTrue(any(name.startswith("orphan0_.seg_") for name in after))
        self.assertEqual(self.reasons(session), ["recorder_restart"])
        self.assertIn("#EXT-X-DISCONTINUITY", self.playlist(session))

    def test_missing_segment_is_visible_and_keeps_its_place(self):
        channel = self.channel()
        session = self.start(channel)
        Feed(channel).send(self.first)
        self.stop(channel, session)
        os.unlink(self.storage.session_directory(session) / "seg_00000001.ts")
        text = self.playlist(session)
        self.assertIn("#EXT-X-VERSION:8", text)
        self.assertIn("#EXT-X-GAP\n#EXTINF:2.000,\nseg_00000001.ts", text)
        self.assertEqual(
            self.api.get(f"/dvr/{session}/seg_00000001.ts", headers=AUTH).status_code,
            410,
        )

    def test_long_gop_never_breaks_target_duration(self):
        data = make_ts(self.root / "gop.ts", seconds=12, gop=100)  # 4 s GOP
        channel = self.channel()
        session = self.start(channel)
        Feed(channel).send(data, seconds=12)
        self.stop(channel, session)
        target = self.catalog.session(session)["target_duration"]
        self.assertEqual(target, 4)
        self.assertTrue(
            all(round(s["duration"]) <= target for s in self.catalog.segments(session))
        )

    def test_new_session_leaves_the_previous_one_unchanged(self):
        channel = self.channel()
        first = self.start(channel, external_event_id="match-a")
        feed = Feed(channel)
        feed.send(self.first)
        self.stop(channel, first)
        frozen, text = self.snapshot(first), self.playlist(first)
        second = self.start(channel, external_event_id="match-b")
        feed.send(self.first)
        self.stop(channel, second)
        self.assertNotEqual(first, second)
        self.assertEqual(self.snapshot(first), frozen)
        self.assertEqual(self.playlist(first), text)
        listed = self.api.get(
            "/api/v1/sessions", params={"external_event_id": "match-a"}, headers=AUTH
        ).json()["sessions"]
        self.assertEqual([s["recording_session_id"] for s in listed], [first])

    def test_low_disk_space_is_reported_and_recording_resumes(self):
        channel = self.channel()
        session = self.start(channel)
        feed = Feed(channel)
        feed.send(self.first)
        with mock.patch.object(Storage, "free_bytes", return_value=0):
            self.storage.min_free_bytes = 1
            feed.send(self.first)
        self.assertEqual(self.catalog.session(session)["health"], "low_disk_space")
        published = len(self.catalog.segments(session))
        channel.writer.retry_after_us = 0
        feed.send(self.first)
        self.stop(channel, session)
        self.assertGreater(len(self.catalog.segments(session)), published)
        self.assertEqual(self.catalog.session(session)["health"], "ok")
        self.assertIn("low_disk_space", self.reasons(session))

    def test_really_full_disk_keeps_the_session_and_recovers(self):
        probe = subprocess.run(["unshare", "-Urm", "true"], capture_output=True)
        if probe.returncode:
            self.skipTest("unprivileged mount namespaces are not available")
        source = self.root / "full.ts"
        source.write_bytes(self.first)
        mount = self.root / "tmpfs"
        mount.mkdir()
        output = subprocess.check_output(
            [
                "unshare",
                "-Urm",
                sys.executable,
                "-m",
                "dvr.tests.full_disk",
                str(mount),
                str(source),
            ],
            text=True,
            timeout=60,
            cwd=Path(__file__).resolve().parents[2],
        )
        result = json.loads(output.splitlines()[-1])
        self.assertIn(result["full"]["health"], ("write_error", "catalog_error"))
        self.assertEqual((result["state"], result["health"]), ("completed", "ok"))
        self.assertGreater(result["segments"], result["full"]["segments"])
        self.assertTrue(result["reasons"])

    def test_write_error_does_not_stop_the_recorder(self):
        channel = self.channel()
        session = self.start(channel)
        feed = Feed(channel)
        with mock.patch("dvr.segmenter.publish", side_effect=OSError(5, "EIO")):
            feed.send(self.first)
        self.assertEqual(self.catalog.session(session)["health"], "write_error")
        self.assertEqual(self.catalog.segments(session), [])
        channel.writer.retry_after_us = 0
        feed.send(self.first)
        self.stop(channel, session)
        self.assertEqual(self.catalog.session(session)["state"], "completed")

    def test_two_channels_are_independent(self):
        a, b = self.channel(CHANNEL_A), self.channel(CHANNEL_B)
        first, second = self.start(a), self.start(b)
        Feed(a).send(self.first)
        Feed(b).send(self.second)
        self.stop(a, first)
        self.assertEqual(self.catalog.session(second)["state"], "recording")
        self.stop(b, second)
        self.assertEqual(
            len(self.catalog.segments(first)), len(self.catalog.segments(second))
        )


class ApiTest(Base):
    def test_idempotency_conflicts_and_authorization(self):
        url = f"/api/v1/channels/{CHANNEL_A}/recording/start"
        key = {**AUTH, "Idempotency-Key": str(uuid.uuid4())}
        first = self.api.post(url, json={}, headers=key).json()
        self.assertEqual(first["status"], "pending")
        self.assertEqual(self.api.post(url, json={}, headers=key).json(), first)
        reused = self.api.post(url, json={"external_event_id": "x"}, headers=key)
        self.assertEqual(reused.json()["detail"]["code"], "idempotency_key_reused")
        other = self.api.post(
            url, json={}, headers={**AUTH, "Idempotency-Key": str(uuid.uuid4())}
        )
        self.assertEqual(other.status_code, 409)
        self.assertEqual(self.api.post(url, json={}).status_code, 401)
        self.assertEqual(
            self.api.get(f"/dvr/{first['session_id']}/index.m3u8").status_code, 401
        )
        self.assertEqual(
            self.api.get(f"/dvr/{first['session_id']}/seg_00000000.ts").status_code, 401
        )
        unknown = f"/api/v1/channels/{uuid.uuid4()}/recording/start"
        self.assertEqual(self.api.post(unknown, json={}, headers=key).status_code, 404)

    def test_clipper_reads_only_the_completed_segments_it_needs(self):
        channel = self.channel()
        session = self.start(channel)
        Feed(channel).send(self.first)
        every = self.api.get(
            f"/api/v1/sessions/{session}/segments", headers=AUTH
        ).json()
        third = every["segments"][2]
        window = self.api.get(
            f"/api/v1/sessions/{session}/segments",
            headers=AUTH,
            params={
                "start": third["utc_start"],
                "end": third["utc_start"].replace("Z", "+00:00"),
            },
        ).json()
        self.assertLessEqual(len(window["segments"]), 2)
        epoch = window["timelines"][0]
        self.assertEqual(
            (epoch["original_pts"], epoch["elapsed_us"], epoch["fps"]),
            (every["segments"][0]["pts_start"], 0, "25/1"),
        )
        # The proxy contract: UTC follows from the anchor and the original PTS.
        ticks = third["pts_start"] - epoch["original_pts"]
        self.assertEqual(
            third["utc_start_us"] - every["segments"][0]["utc_start_us"],
            ticks * 100 // 9,
        )
        body = self.api.get(third["url"], headers=AUTH).content
        self.assertEqual(sha256(body).hexdigest(), third["sha256"])
        self.assertEqual(self.catalog.session(session)["state"], "recording")

    def test_archive_copies_verifies_and_keeps_the_source(self):
        channel = self.channel()
        session = self.start(channel)
        Feed(channel).send(self.first)
        url = f"/api/v1/sessions/{session}/archive"
        key = {**AUTH, "Idempotency-Key": str(uuid.uuid4())}
        self.assertEqual(
            self.api.post(url, headers=key).json()["detail"]["code"], "recording_active"
        )
        self.stop(channel, session)
        source = self.snapshot(session)
        operation = self.api.post(url, headers=key).json()
        run_once(self.catalog, self.storage, LocalArchive(self.settings.archive_root))
        self.assertEqual(
            self.api.get(operation["status_url"], headers=AUTH).json()["status"],
            "succeeded",
        )
        self.assertEqual(self.api.get(url, headers=AUTH).json()["state"], "archived")
        self.assertEqual(self.snapshot(session), source)
        copied = Path(self.settings.archive_root) / session
        self.assertEqual(
            sorted(p.name for p in copied.glob("*.ts")),
            sorted(n for n in source if n.endswith(".ts")),
        )


class WireTest(unittest.TestCase):
    def test_fragmented_and_corrupt_input(self):
        records = [Record(1, n, 2, bytes([n]) * 188) for n in range(3)]
        stream = b"".join(map(pack, records))
        decoder, seen = Decoder(), []
        for i in range(0, len(stream), 7):
            seen += decoder.feed(stream[i : i + 7])
        self.assertEqual(seen, records)
        with self.assertRaises(ValueError):
            list(Decoder().feed(b"x" * 64))


if __name__ == "__main__":
    unittest.main()
