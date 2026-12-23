"""Acceptance of actual Proxy output and mutations of its media and maps."""
import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from dev.qa_media.__main__ import MANIFEST
from dev.qa_proxy import probe, run, validate_case, validate_playlist


class ProxyReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name) / "qa12"
        cls.evidence = run(cls.root)
        cls.sources = json.loads(MANIFEST.read_text())["sources"]
        cls.source = cls.sources[0]
        cls.original = cls.root / "input" / cls.source["file"]
        cls.path = cls.root / cls.evidence["results"][0]["segment"]
        cls.metadata = json.loads(cls.path.with_suffix(".json").read_text())

    def test_all_channels_both_fps_policies(self):
        for policy, expected_frames in (("source", 32), ("half", 16)):
            results = [r for r in self.evidence["results"] if r["policy"] == policy]
            self.assertEqual([r["channel"] for r in results], [s["channel"] for s in self.sources])
            self.assertEqual(len({r["session"] for r in results}), 10)
            for source, result in zip(self.sources, results):
                with self.subTest(policy=policy, channel=source["channel"]):
                    self.assertEqual(len(result["frames"]), expected_frames)
                    self.assertEqual([p["ordinal"] for p in result["pictures"]],
                                     list(range(0, 32, 32//expected_frames)))
                    self.assertEqual(len(result["audio"]), 2)
                    self.assertTrue(all(len(t["pts"]) == 61 for t in result["audio"]))
                    self.assertEqual(result["original_ticks"], [900000, 1015200])
                    self.assertEqual(result["final"]["state"], "COMPLETED")
                    self.assertNotEqual(result["decoded_video_sha256"],
                                        result["selected_original_video_sha256"])

    def validate(self, path=None, metadata=None):
        return validate_case(path or self.path, metadata or self.metadata,
                             self.original, self.source, "source")

    def mutate(self, name, args):
        target = self.root / (name + ".ts")
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-copyts", "-filter_threads", "1",
            "-i", str(self.path), *args, "-muxdelay", "0", "-mpegts_copyts", "1", str(target),
        ], check=True, timeout=30)
        return target

    def test_wrong_channel(self):
        other = self.root / self.evidence["results"][1]["segment"]
        with self.assertRaisesRegex(ValueError, "Proxy channel marker"):
            self.validate(other)

    def test_wrong_frame_map(self):
        for mutation in ("original_pts", "proxy_pts", "missing_frame"):
            with self.subTest(mutation=mutation):
                wrong = copy.deepcopy(self.metadata)
                if mutation == "missing_frame":
                    wrong["frames"].pop(5)
                else:
                    wrong["frames"][5][1 if mutation == "original_pts" else 2] += 1
                with self.assertRaisesRegex(ValueError, "Proxy exact frame map"):
                    self.validate(metadata=wrong)

    def test_wrong_utc_and_playlist(self):
        metadata = copy.deepcopy(self.metadata)
        metadata["program_date_time"] = "2026-01-01T00:00:01.000000+00:00"
        with self.assertRaisesRegex(ValueError, "Proxy UTC/duration map"):
            self.validate(metadata=metadata)
        playlist = self.path.parent / "index.m3u8"
        bad = self.root / "bad-pdt.m3u8"
        bad.write_text(playlist.read_text().replace(self.metadata["program_date_time"],
                                                   metadata["program_date_time"]))
        with self.assertRaisesRegex(ValueError, "Proxy playlist PDT"):
            validate_playlist(bad, self.metadata, self.path.name)

    def test_swapped_audio(self):
        target = self.mutate("swap", ["-map", "0:v", "-map", "0:a:1", "-map", "0:a:0", "-c", "copy"])
        with self.assertRaisesRegex(ValueError, "audio track 0: wrong tone"):
            self.validate(target)

    def test_wrong_visual_content(self):
        target = self.mutate("black", [
            "-map", "0:v", "-map", "0:a", "-vf", "drawbox=x=0:y=56:w=256:h=88:color=black:t=fill",
            "-c:v", "libx264", "-threads:v", "1", "-crf", "18", "-bf", "0", "-c:a", "copy",
            "-fps_mode", "passthrough", "-enc_time_base:v", "1:90000",
        ])
        with self.assertRaisesRegex(ValueError, "Proxy reference picture"):
            self.validate(target)

    def test_frozen_visual_content(self):
        target = self.mutate("frozen", [
            "-map", "0:v", "-map", "0:a", "-vf", "split[base][region];"
            "[region]crop=256:88:0:56,trim=end_frame=1,tpad=stop_mode=clone:stop=31[frozen];"
            "[base][frozen]overlay=0:56", "-c:v", "libx264", "-threads:v", "1", "-crf", "18",
            "-bf", "0", "-c:a", "copy", "-fps_mode", "passthrough", "-enc_time_base:v", "1:90000",
        ])
        with self.assertRaisesRegex(ValueError, "Proxy (motion|reference picture)"):
            self.validate(target)

    def test_missing_segment_and_frame(self):
        with self.assertRaisesRegex(ValueError, "missing Proxy segment"):
            self.validate(self.root / "absent.ts")
        target = self.mutate("missing-frame", [
            "-map", "0:v", "-map", "0:a", "-vf", "select='not(eq(n,17))'",
            "-c:v", "libx264", "-threads:v", "1", "-crf", "18", "-bf", "0", "-c:a", "copy",
            "-fps_mode", "passthrough", "-enc_time_base:v", "1:90000",
        ])
        self.assertEqual(len(probe(target, "-select_streams", "v:0", "-show_frames",
                                   "-show_entries", "frame=pts")["frames"]), 31)
        with self.assertRaisesRegex(ValueError, "Proxy frame count"):
            self.validate(target)

    def test_retimed_media(self):
        target = self.mutate("retimed", ["-map", "0", "-c", "copy", "-output_ts_offset", "1"])
        with self.assertRaisesRegex(ValueError, "Proxy exact frame map"):
            self.validate(target)


if __name__ == "__main__":
    unittest.main()
