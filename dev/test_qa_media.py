"""Acceptance and negative controls against real, short MPEG-TS files."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from dev.qa_media.__main__ import MANIFEST, compare, run, verify_integrity
from dev.qa_media.validate import audio, digest, timing, video
from dev.soak.media import CLOCK, WRAP


class MediaFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.first = run(cls.root / "a")
        cls.second = run(cls.root / "b")
        cls.sources = json.loads(MANIFEST.read_text())["sources"]
        cls.source = cls.sources[0]
        cls.path = cls.root / "a" / cls.source["file"]

    def mutate(self, name, args):
        target = self.root / (name + ".ts")
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-threads", "1", "-filter_threads", "1",
            "-i", str(self.path), *args, "-muxdelay", "0", "-mpegts_copyts", "1",
            "-f", "mpegts", str(target),
        ], check=True, timeout=30)
        return target

    def test_all_channels_and_tracks(self):
        self.assertEqual(len(self.first["results"]), 10)
        self.assertEqual(len({r["sha256"] for r in self.first["results"]}), 10)
        for source, result in zip(self.sources, self.first["results"]):
            with self.subTest(channel=source["channel"]):
                self.assertEqual(result["video"]["markers"],
                                 [[source["slot"], n] for n in range(32)])
                self.assertEqual(len(result["audio"]), 2)
                self.assertTrue(all(t["frequency_windows_hz"] for t in result["audio"]))
                self.assertEqual(result["timing"]["pts"],
                                 [source["video"]["pts"], *(t["pts"] for t in source["audio"])])

    def test_repeat(self):
        # All content and timing validators have already run independently.
        # The raw decoded hashes and transport hashes are separate measurements.
        matches = compare(self.first, self.second)
        self.assertEqual(len(matches), 10)
        self.assertTrue(all(r["semantic_match"] for r in matches))
        self.assertTrue(all(r["artifact_bit_identical"] for r in matches))
        self.assertTrue(all(r["decoded_video_bit_identical"] and
                            all(r["decoded_audio_bit_identical"]) for r in matches))

    def test_checksum(self):
        verify_integrity(self.root / "a", self.first)
        changed = self.root / "changed"
        changed.mkdir()
        (changed / self.source["file"]).write_bytes(self.path.read_bytes() + b"changed")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            verify_integrity(changed, self.first)

    def test_wrong_channel(self):
        with self.assertRaisesRegex(ValueError, "video channel marker"):
            video(self.path, self.sources[1])

    def test_foreign_audio(self):
        with self.assertRaisesRegex(ValueError, "wrong tone"):
            audio(self.path, self.sources[1])

    def test_swapped_audio(self):
        target = self.mutate("swap", ["-map", "0:v", "-map", "0:a:1",
                                      "-map", "0:a:0", "-c", "copy"])
        with self.assertRaisesRegex(ValueError, "wrong tone"):
            audio(target, self.source)

    def test_wrong_second_audio(self):
        foreign = self.root / "a" / self.sources[1]["file"]
        target = self.mutate("foreign-second", [
            "-i", str(foreign), "-map", "0:v", "-map", "0:a:0",
            "-map", "1:a:1", "-c", "copy",
        ])
        with self.assertRaisesRegex(ValueError, "audio track 1: wrong tone"):
            audio(target, self.source)

    def test_missing_audio(self):
        target = self.mutate("missing", ["-map", "0:v", "-map", "0:a:0", "-c", "copy"])
        with self.assertRaisesRegex(ValueError, "stream layout"):
            timing(target, self.source)

    def test_short_video(self):
        target = self.mutate("short", ["-map", "0:v", "-c", "copy", "-frames:v", "31"])
        with self.assertRaisesRegex(ValueError, "frame count"):
            video(target, self.source)

    def test_corrupt_counter(self):
        target = self.mutate("counter", [
            "-map", "0:v", "-vf", "drawbox=x=8:y=32:w=16:h=16:color=black:t=fill",
            "-c:v", "libx264", "-threads", "1", "-preset", "ultrafast",
        ])
        with self.assertRaisesRegex(ValueError, "frame ordinal"):
            video(target, self.source)

    def test_retimed(self):
        target = self.mutate("retimed", [
            "-map", "0:v", "-map", "0:a", "-c", "copy", "-copyts",
            "-output_ts_offset", "1",
        ])
        # Content passes independently; timestamps must fail.
        video(target, self.source)
        audio(target, self.source)
        with self.assertRaisesRegex(ValueError, "PTS mismatch"):
            timing(target, self.source)


class ExistingDvrFixtures(unittest.TestCase):
    """Keep the older wrap/restart and half-rate references independently readable."""

    def test_reference_pts_and_checksums(self):
        root = Path(__file__).resolve().parents[1] / "dvr/tests/fixtures/dvr-2c1"
        manifest = json.loads((root / "fixtures.json").read_text())
        seen = set()

        def check(relative, checksum, expected):
            path = root / relative
            self.assertEqual(digest(path.read_bytes()), checksum, relative)
            probe = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "packet=pts", "-of", "json", str(path),
            ], timeout=30))
            actual = [int(packet["pts"]) % WRAP for packet in probe["packets"]]
            self.assertEqual(sorted(actual), sorted(pts % WRAP for pts in expected), relative)
            seen.add(relative)

        for case in manifest["cases"]:
            if case["original"] not in seen:
                num, den = map(int, case["fps"].split("/"))
                pts = [case["start_original_pts"] + i * CLOCK * den // num
                       for i in range(case["original_frames"])]
                check(case["original"], case["original_sha256"], pts)
            for segment in case["segments"]:
                check(segment["ts"], segment["ts_sha256"], [f[2] for f in segment["frames"]])
        self.assertEqual(len(seen), 19)


if __name__ == "__main__":
    unittest.main()
