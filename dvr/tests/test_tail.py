"""DVR-TAIL-1/1.1: the last segment of a Stop, of a lost signal and of a shutdown ends on whole PES
packets, and a Stop keeps every unit that was completely received (needs host ffmpeg)."""

from hashlib import sha256
from pathlib import Path
import random
import tempfile
import unittest
from unittest import mock

from dvr import mpegts, segmenter
from dvr.tests import tailcheck
from dvr.tests.tailrig import break_and_inspect, stop_and_inspect
from dvr.tests.test_dvr import make_ts

CLOCK = 90000
AUDIO = (0x101, 0x102)


def judge(sid, rows, session, directory, catalog):
    """Everything a consumer relies on about the segments of a stopped session."""
    last = rows[-1] if rows else None
    chunks = [(directory / row["name"]).read_bytes() for row in rows]
    result = {
        "rows": rows,
        "state": session["state"],
        "error": session["error"],
        "session_bytes": session["bytes"],
        "total_rows": sum(row["bytes"] for row in rows),
        "events": [event["reason"] for event in catalog.events(sid)],
        "files": sorted(x.name for x in directory.iterdir()),
        "counts": tailcheck.pes_counts(chunks),
        "media": [p for data in chunks for p in tailcheck.media_packets(data)],
    }
    if not last:
        return result
    path = directory / last["name"]
    data = chunks[-1]
    report = tailcheck.pes_report(data)
    rc, lines = tailcheck.strict_decode(path)
    timeline = next(
        t for t in catalog.timelines(sid) if t["timeline"] == last["timeline"]
    )
    first = next(
        p
        for p in (data[i : i + 188] for i in range(0, len(data), 188))
        if mpegts.payload_start(p) and mpegts.pes_times(p)
    )
    whole = directory / "_session_for_decode.ts"
    whole.write_bytes(
        b"".join(chunks)
    )  # segments of one timeline concatenate into a valid stream
    try:
        session_streams = tailcheck.decode_streams(whole)
    finally:
        whole.unlink()
    result.update(
        last_streams=tailcheck.decode_streams(path),
        session_streams=session_streams,
        bytes_row=last["bytes"],
        bytes_file=len(data),
        digest_ok=sha256(data).hexdigest() == last["sha256"],
        cut={p: r["cut"] for p, r in report.items() if r["cut"]},
        adts={
            p: r["adts_incomplete"] for p, r in report.items() if r["adts_incomplete"]
        },
        pids=sorted(report),
        rc=rc,
        errors=lines,
        frames=tailcheck.video_frames(path),
        duration=last["duration"],
        tables_first=[mpegts.pid_of(data[i : i + 188]) for i in (0, 188)],
        pts_row=last["pts_start"],
        utc_row=last["utc_us"],
        anchor=(timeline["anchor_utc_us"], timeline["anchor_pts"]),
        first_pts=mpegts.pes_times(first)[0],
    )
    return result


class TailTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.media = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.media.cleanup)
        cls.stream = make_ts(
            Path(cls.media.name) / "a.ts", seconds=8, audio=2, size="320x240"
        )
        cls.packets = len(cls.stream) // 188
        cls.source = tailcheck.media_packets(cls.stream)

    def stop(self, packets, mode="continue", **settings):
        return stop_and_inspect(
            self.stream, packets * 188, judge, mode=mode, **settings
        )

    def assertWhole(self, result):
        self.assertEqual(result["state"], "completed")
        self.assertEqual(
            result["cut"], {}, "a PES packet with a declared length is cut"
        )
        self.assertEqual(result["adts"], {}, "an ADTS frame is incomplete")
        self.assertEqual(result["errors"], [], "strict -xerror decode reports errors")
        self.assertEqual(result["rc"], 0)
        self.assertTrue(result["digest_ok"], "catalog digest differs from the file")
        self.assertEqual(result["bytes_row"], result["bytes_file"])
        self.assertEqual(result["bytes_file"] % 188, 0)
        self.assertEqual(result["session_bytes"], result["total_rows"])
        self.assertEqual(result["tables_first"][0], 0)  # PAT leads the segment
        self.assertEqual(result["frames"], round(result["duration"] * 25))
        self.assertStreams(result)

    def assertStreams(self, result):
        """Video and EACH audio track decode on their own under -xerror. A last segment that holds
        no audio packet is legitimate only if no whole audio unit was lost (the oracle tests) and the
        session as a whole still decodes both tracks."""
        last, session = result["last_streams"], result["session_streams"]
        self.assertIsNotNone(last["video"])
        self.assertEqual(
            (last["video"]["rc"], last["video"]["errors"]), (0, 0), last["video"]
        )
        for track in last["audio"]:
            self.assertEqual((track["rc"], track["errors"]), (0, 0), track)
            if not track[
                "empty"
            ]:  # a track with no packet in this short segment is not damaged
                self.assertGreater(track["frames"] or 0, 0)
        self.assertEqual(len(session["audio"]), 2, session["streams"])
        for track in session["audio"]:
            self.assertEqual((track["rc"], track["errors"]), (0, 0), track)
            self.assertGreater(track["frames"] or 0, 0)
        self.assertEqual((session["video"]["rc"], session["video"]["errors"]), (0, 0))

    def assertSlice(self, result):
        """The recorded media packets are the source's, in order, without a gap."""
        media = result["media"]
        start = self.source.index(media[0])
        self.assertEqual(media, self.source[start : start + len(media)])
        return start, start + len(media)

    def assertNothingLost(self, result, packets, started):
        """Independent oracle on the source: every media unit that the Stop had provably received is
        in the recording. ``started``: a Stop that waited keeps every unit that had started."""
        begin = tailcheck.first_packet(self.stream, result["media"][0])
        if started:
            need = {
                pid: row["started"]
                for pid, row in tailcheck.source_units(
                    self.stream, packets, begin
                ).items()
            }
        else:
            need = tailcheck.provable_units(self.stream, packets, begin)
        for pid, count in need.items():
            self.assertGreaterEqual(
                result["counts"].get(pid, 0), count, f"pid {pid:#x}: units lost"
            )

    def test_a_stop_in_a_running_stream_keeps_every_unit_that_was_received(self):
        cuts = sorted(
            random.Random(7).sample(range(self.packets // 4, self.packets - 5), 14)
        )
        for packets in cuts:
            with self.subTest(cut_packet=packets):
                result = self.stop(packets)
                self.assertWhole(result)
                self.assertNotIn(
                    "tail_incomplete",
                    result["events"],
                    "nothing may be lost while the signal lives",
                )
                self.assertSlice(result)
                self.assertNothingLost(result, packets, started=True)

    def test_a_stop_when_the_signal_is_gone_keeps_every_whole_unit_and_says_what_it_lost(
        self,
    ):
        cuts = sorted(
            random.Random(8).sample(range(self.packets // 4, self.packets - 5), 12)
        )
        lost = 0
        for packets in cuts:
            with self.subTest(cut_packet=packets):
                result = self.stop(packets, mode="gone", stop_wait_seconds=0.4)
                self.assertWhole(result)
                self.assertNothingLost(result, packets, started=False)
                lost += "tail_incomplete" in result["events"]
        self.assertGreater(
            lost, 0, "no cut ever dropped a tail: the cut points are useless"
        )

    def test_a_short_last_segment_without_new_audio_is_legitimate_only_if_nothing_was_lost(
        self,
    ):
        """The cuts that earlier lost a whole video unit (12) and whole audio (8) in the 160 controls
        are in docs/evidence; here every cut of one stretch: a last segment that holds no audio packet
        is accepted only with the oracle satisfied and the session decoding both tracks."""
        for packets in range(self.packets // 3, self.packets // 3 + 24):
            with self.subTest(cut_packet=packets):
                result = self.stop(packets, mode="gone", stop_wait_seconds=0.3)
                self.assertWhole(result)
                self.assertNothingLost(result, packets, started=False)

    def test_a_last_segment_with_video_only_is_accepted_when_no_audio_unit_was_lost(
        self,
    ):
        """Cut 2653 ends in a 3-frame segment in which no audio packet arrived (the audio unit that
        would have come had not started): both modes must keep every unit, decode the video and the
        (empty) tracks strictly, and the session as a whole must still decode both tracks."""
        for mode in ("continue", "gone"):
            with self.subTest(mode=mode):
                result = self.stop(2653, mode=mode, stop_wait_seconds=0.3)
                self.assertWhole(result)
                self.assertNothingLost(result, 2653, started=mode == "continue")
                self.assertTrue(
                    all(track["empty"] for track in result["last_streams"]["audio"])
                )
                self.assertEqual(result["pids"], [0x100])

    def test_a_stop_at_a_clean_end_waits_for_nothing(self):
        result = stop_and_inspect(self.stream, len(self.stream), judge, mode="gone")
        self.assertWhole(result)
        self.assertLess(result["latency"], 0.2)
        self.assertEqual(result["events"], [])
        self.assertEqual(
            result["media"], self.source[self.source.index(result["media"][0]) :]
        )

    def test_stop_wait_zero_does_not_wait_and_the_wait_is_bounded(self):
        packets = self.packets * 6 // 10 + 3
        for seconds in (0, 0.3):
            with self.subTest(wait=seconds):
                result = self.stop(packets, mode="gone", stop_wait_seconds=seconds)
                self.assertWhole(result)
                self.assertLess(result["latency"], seconds + 0.6)

    def test_pts_and_utc_mapping_of_the_last_segment_are_unchanged(self):
        result = self.stop(self.packets * 7 // 10)
        self.assertWhole(result)
        anchor_utc, anchor_pts = result["anchor"]
        self.assertEqual(result["pts_row"] % (1 << 33), result["first_pts"])
        self.assertEqual(
            result["utc_row"],
            anchor_utc + (result["pts_row"] - anchor_pts) * 1_000_000 // CLOCK,
        )

    def test_a_segment_without_one_whole_video_unit_is_set_aside_not_published(self):
        result = stop_and_inspect(
            self.stream, 30 * 188, judge, mode="gone", stop_wait_seconds=0.3
        )
        self.assertEqual(result["rows"], [])
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["error"], "no_media_recorded")
        self.assertTrue(
            any(name.startswith("orphan0_") for name in result["files"]),
            result["files"],
        )
        self.assertFalse(
            any(
                name.endswith(".partial") and not name.startswith("orphan")
                for name in result["files"]
            )
        )

    def test_the_check_is_not_vacuous(self):
        """Without the seal the same cut points do damage the last segment: the checks find it."""
        original = segmenter.SessionWriter.close_segment

        def unsealed(self, next_dts=None, seal=False):
            return original(self, next_dts, False)

        damaged = 0
        with mock.patch.object(segmenter.SessionWriter, "close_segment", unsealed):
            for packets in range(self.packets // 3, self.packets // 3 + 8 * 11, 11):
                result = self.stop(packets, mode="gone", stop_wait_seconds=0)
                damaged += bool(
                    result["cut"] or result["adts"] or result["errors"] or result["rc"]
                )
        self.assertGreater(
            damaged,
            0,
            "the unsealed tail never showed damage: the cut points are useless",
        )

    def segments_clean(self, sid, rows, session, directory, catalog):
        """Every published segment alone: no cut PES, no incomplete ADTS frame, strict decode clean."""
        bad = []
        for row in rows:
            path = directory / row["name"]
            data = path.read_bytes()
            report = tailcheck.pes_report(data)
            rc, lines = tailcheck.strict_decode(path)
            if (
                any(r["cut"] or r["adts_incomplete"] for r in report.values())
                or rc
                or lines
            ):
                bad.append((row["seq"], rc, lines[:1]))
        return {
            "bad": bad,
            "segments": len(rows),
            "events": [e["reason"] for e in catalog.events(sid)],
            "state": session["state"],
            "digests": all(
                sha256((directory / r["name"]).read_bytes()).hexdigest() == r["sha256"]
                for r in rows
            ),
        }

    def test_the_other_ways_a_segment_ends_leave_whole_pes_packets_and_say_what_was_lost(
        self,
    ):
        cuts = sorted(
            random.Random(11).sample(range(self.packets // 4, self.packets // 2), 5)
        )
        for how in ("signal_lost", "data_loss", "source_reconnect", "shutdown"):
            lost = 0
            for packets in cuts:
                with self.subTest(how=how, cut_packet=packets):
                    result = break_and_inspect(
                        self.stream, packets * 188, how, self.segments_clean
                    )
                    self.assertEqual(
                        result["bad"], [], "a published segment is damaged"
                    )
                    self.assertTrue(result["digests"])
                    self.assertEqual(result["state"], "completed")
                    lost += "tail_incomplete" in result["events"]
            self.assertGreater(lost, 0, f"{how}: no cut ever dropped a tail")

    def test_the_other_ways_damage_the_tail_without_the_seal(self):
        original = segmenter.SessionWriter.close_segment

        def unsealed(self, next_dts=None, seal=False):
            return original(self, next_dts, False)

        cuts = sorted(
            random.Random(11).sample(range(self.packets // 4, self.packets // 2), 5)
        )
        damaged = 0
        with mock.patch.object(segmenter.SessionWriter, "close_segment", unsealed):
            for how in ("signal_lost", "data_loss"):
                for packets in cuts:
                    damaged += bool(
                        break_and_inspect(
                            self.stream, packets * 188, how, self.segments_clean
                        )["bad"]
                    )
        self.assertGreater(damaged, 0)

    def test_follow_tracks_declared_lengths_and_stuffing(self):
        def ts(start, payload, pid=0x101, pad=0, flags=0):
            segment.bytes += 188  # follow() is called after the packet was written
            """One TS packet; ``pad`` bytes of adaptation field shorten the payload."""
            head = bytes([0x47, (0x40 if start else 0) | pid >> 8, pid & 0xFF])
            if pad:
                adaptation = bytes([pad - 1]) + (
                    bytes([flags]) + b"\xff" * (pad - 2) if pad > 1 else b""
                )
                return (
                    head + b"\x30" + adaptation + payload.ljust(188 - 4 - pad, b"\x00")
                )
            return head + b"\x10" + payload.ljust(184, b"\x00")

        segment = segmenter.Segment.__new__(segmenter.Segment)
        segment.open_pes, segment.padding_broken, segment.bytes = {}, False, 0
        first = (
            b"\x00\x00\x01\xc0"
            + (394).to_bytes(2, "big")
            + b"\x80\x00\x00"
            + b"\x11" * 175
        )
        segment.follow(0x101, ts(True, first))
        self.assertEqual(segment.open_pes[0x101][:2], [400, 184])
        self.assertFalse(segment.pes_whole())
        segment.follow(0x101, ts(False, b"\x22" * 184))
        self.assertFalse(segment.pes_whole())  # 368 of 400
        segment.follow(0x101, ts(False, b"\x22" * 32, pad=152))
        self.assertTrue(segment.pes_whole())
        self.assertFalse(segment.padding_broken)
        # video: no declared length; whole only when its last packet is stuffing-only
        video = b"\x00\x00\x01\xe0\x00\x00\x80\x00\x00" + b"\x33" * 175
        segment.follow(0x100, ts(True, video, pid=0x100))
        self.assertFalse(segment.pes_whole())
        self.assertTrue(segment.pes_whole(ignore=0x100))
        segment.follow(0x100, ts(False, b"\x44" * 30, pid=0x100, pad=154))
        self.assertTrue(segment.pes_whole())
        # a start packet with a PCR or a random access indicator is not stuffing
        for flags in (0x10, 0x40):
            segment.follow(0x100, ts(True, video, pid=0x100, pad=8, flags=flags))
            self.assertFalse(segment.pes_whole())
            self.assertFalse(segment.padding_broken)
        # the evidence is withdrawn for good if a stuffed packet is followed by more of the same PES
        segment.follow(0x100, ts(False, b"\x44" * 30, pid=0x100, pad=154))
        self.assertTrue(segment.pes_whole())
        segment.follow(0x100, ts(False, b"\x44" * 184, pid=0x100))
        self.assertTrue(segment.padding_broken)
        segment.follow(0x100, ts(False, b"\x44" * 30, pid=0x100, pad=154))
        self.assertFalse(segment.pes_whole())
        # a start packet that is not a PES start is not tracked
        segment.follow(0x103, ts(True, b"\x00\x01\x02", pid=0x103))
        self.assertNotIn(0x103, segment.open_pes)


if __name__ == "__main__":
    unittest.main()


class ControlsVerdictTest(unittest.TestCase):
    """The 160-controls script must FAIL on any lost whole unit (negative control: the historical log
    with the 12 losses of DVR-TAIL-1.2) and pass on the accepted logs."""

    @classmethod
    def setUpClass(cls):
        import importlib.util

        base = Path(__file__).resolve().parents[2] / "docs" / "evidence" / "dvr-tail-1"
        spec = importlib.util.spec_from_file_location(
            "controls_160", base / "controls_160.py"
        )
        cls.controls = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.controls)
        cls.base = base

    def test_the_historical_log_with_twelve_losses_fails(self):
        log = self.base / "v1_1" / "controls-gone.t1-before-fix.log"
        self.assertEqual(self.controls.check_log(log), 1)

    def test_the_accepted_logs_pass(self):
        for name in ("controls-gone.log", "controls-continue.log"):
            self.assertEqual(self.controls.check_log(self.base / name), 0, name)

    def test_one_lost_unit_is_enough_to_fail(self):
        summary = {"mode": "continue", "damaged": 0, "units_short": 1}
        self.assertEqual(self.controls.verdict(summary), 1)
        self.assertEqual(self.controls.verdict({**summary, "units_short": 0}), 0)
