"""DVR-TAIL-1: the last segment of a Stop ends on whole PES packets (needs host ffmpeg)."""

from hashlib import sha256
from pathlib import Path
import random
import tempfile
import unittest
from unittest import mock

from dvr import mpegts, segmenter
from dvr.tests import tailcheck
from dvr.tests.tailrig import stop_and_inspect
from dvr.tests.test_dvr import make_ts

CLOCK = 90000


def judge(sid, rows, session, directory, catalog):
    """Everything a consumer relies on about the last segment of a stopped session."""
    last = rows[-1]
    path = directory / last["name"]
    data = path.read_bytes()
    report = tailcheck.pes_report(data)
    rc, lines = tailcheck.strict_decode(path)
    first = [p for p in (data[i : i + 188] for i in range(0, 188 * 8, 188))]
    timeline = [t for t in catalog.timelines(sid) if t["timeline"] == last["timeline"]][
        0
    ]
    return {
        "rows": rows,
        "state": session["state"],
        "bytes_row": last["bytes"],
        "bytes_file": len(data),
        "digest_ok": sha256(data).hexdigest() == last["sha256"],
        "session_bytes": session["bytes"],
        "total_rows": sum(r["bytes"] for r in rows),
        "cut": {p: r["cut"] for p, r in report.items() if r["cut"]},
        "adts": {
            p: r["adts_incomplete"] for p, r in report.items() if r["adts_incomplete"]
        },
        "lead": {
            p: r["continuation_first"]
            for p, r in report.items()
            if r["continuation_first"]
        },
        "pids": sorted(report),
        "rc": rc,
        "errors": lines,
        "frames": tailcheck.video_frames(path),
        "duration": last["duration"],
        "tables_first": [mpegts.pid_of(p) for p in first[:2]],
        "pts_row": last["pts_start"],
        "utc_row": last["utc_us"],
        "anchor": (timeline["anchor_utc_us"], timeline["anchor_pts"]),
        "first_pts": mpegts.pes_times(
            next(
                p
                for p in (data[i : i + 188] for i in range(0, len(data), 188))
                if mpegts.payload_start(p) and mpegts.pes_times(p)
            )
        )[0],
        "files": sorted(x.name for x in directory.iterdir()),
    }


class TailTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.media = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.media.cleanup)
        cls.stream = make_ts(
            Path(cls.media.name) / "a.ts", seconds=8, audio=2, size="320x240"
        )
        cls.packets = len(cls.stream) // 188

    def stop(self, packets):
        return stop_and_inspect(self.stream, packets * 188, judge)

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
        self.assertEqual(
            result["tables_first"], [0, result["tables_first"][1]]
        )  # PAT leads the segment
        # the duration the catalog states is the frames the file holds (25 fps)
        self.assertEqual(result["frames"], round(result["duration"] * 25))

    def test_stop_at_many_packet_boundaries_ends_on_whole_pes(self):
        cuts = sorted(
            random.Random(7).sample(range(self.packets // 4, self.packets - 5), 14)
        )
        for packets in cuts:
            with self.subTest(cut_packet=packets):
                result = self.stop(packets)
                self.assertWhole(result)
                if (
                    result["duration"] >= 0.3
                ):  # shorter ones may hold no audio frame yet
                    self.assertEqual(
                        len(result["pids"]),
                        3,
                        "video and both audio tracks stay in the segment",
                    )

    def test_pts_and_utc_mapping_of_the_last_segment_are_unchanged(self):
        result = self.stop(self.packets * 7 // 10)
        self.assertWhole(result)
        anchor_utc, anchor_pts = result["anchor"]
        # the stored PTS is the PTS of the first video unit in the file, and the UTC follows from the anchor
        self.assertEqual(result["pts_row"] % (1 << 33), result["first_pts"])
        self.assertEqual(
            result["utc_row"],
            anchor_utc + (result["pts_row"] - anchor_pts) * 1_000_000 // CLOCK,
        )

    def test_earlier_segments_are_not_touched(self):
        early = self.stop(self.packets * 9 // 10)
        late = self.stop(self.packets * 9 // 10)
        self.assertEqual(len(early["rows"]), len(late["rows"]))
        for a, b in zip(early["rows"][:-1], late["rows"][:-1]):
            self.assertEqual(
                a["sha256"], b["sha256"]
            )  # same input, same bytes: not trimmed

    def test_a_segment_without_one_whole_video_unit_is_set_aside_not_published(self):
        result = stop_and_inspect(
            self.stream,
            30 * 188,
            lambda sid, rows, session, directory, catalog: {
                "rows": rows,
                "state": session["state"],
                "error": session["error"],
                "files": sorted(x.name for x in directory.iterdir()),
            },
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
        """Without the trim the same cut points do damage the last segment: the checks find it."""
        original = segmenter.SessionWriter.close_segment

        def untrimmed(self, next_dts=None, stop=False):
            return original(self, next_dts, False)

        damaged = 0
        with mock.patch.object(segmenter.SessionWriter, "close_segment", untrimmed):
            for packets in range(self.packets // 3, self.packets // 3 + 8 * 11, 11):
                result = self.stop(packets)
                damaged += bool(
                    result["cut"] or result["adts"] or result["errors"] or result["rc"]
                )
        self.assertGreater(
            damaged,
            0,
            "the untrimmed tail never showed damage: the cut points are useless",
        )

    def test_follow_tracks_declared_lengths(self):
        def ts(start, payload, pid=0x101, pad=0):
            """One TS packet; ``pad`` bytes of adaptation field (stuffing) shorten the payload."""
            head = bytes([0x47, (0x40 if start else 0) | pid >> 8, pid & 0xFF])
            if pad:
                adaptation = bytes([pad - 1]) + (
                    b"\x00" + b"\xff" * (pad - 2) if pad > 1 else b""
                )
                return (
                    head + b"\x30" + adaptation + payload.ljust(188 - 4 - pad, b"\x00")
                )
            return head + b"\x10" + payload.ljust(184, b"\x00")

        segment = segmenter.Segment.__new__(segmenter.Segment)
        segment.open_pes = {}
        # declared length 200: 206 bytes with the 6-byte header; the first packet carries 184
        first = (
            b"\x00\x00\x01\xc0"
            + (200).to_bytes(2, "big")
            + b"\x80\x00\x00"
            + b"\x11" * 175
        )
        segment.follow(0x101, ts(True, first))
        self.assertEqual(segment.open_pes[0x101], [206, 184])
        self.assertFalse(segment.pes_whole())
        segment.follow(
            0x101, ts(False, b"\x22" * 21, pad=163)
        )  # 21 payload bytes: 205, one short
        self.assertFalse(segment.pes_whole())
        segment.follow(0x101, ts(False, b"\x22", pad=183))  # the last byte
        self.assertTrue(segment.pes_whole())
        # a video PES (no declared length) on another PID cannot be proven whole here
        segment.follow(
            0x102, ts(True, b"\x00\x00\x01\xe0\x00\x00\x80\x00\x00", pid=0x102)
        )
        self.assertFalse(segment.pes_whole())
        segment.open_pes.pop(0x102)
        self.assertTrue(segment.pes_whole())
        # a start packet that is not a PES start is not tracked
        segment.follow(0x103, ts(True, b"\x00\x01\x02", pid=0x103))
        self.assertNotIn(0x103, segment.open_pes)


if __name__ == "__main__":
    unittest.main()
