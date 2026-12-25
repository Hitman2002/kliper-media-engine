"""Audio renditions must keep every packet, every timestamp and the track identity of the muxed segments."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from . import renditions


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-y", *args], check=True)


def packets(path, selector):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", selector, "-show_entries", "packet=pts,dts,size",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    return [(p["pts"], p["dts"], p["size"]) for p in json.loads(out)["packets"]]


def tone(path, selector="a:0"):
    """Dominant frequency by zero crossings of the decoded track."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:{selector}", "-ac", "1", "-ar", "8000",
                          "-t", "1", "-f", "s16le", "-"], capture_output=True, check=True).stdout
    samples = [int.from_bytes(raw[i:i + 2], "little", signed=True) for i in range(0, len(raw) - 1, 2)]
    crossings = sum(1 for a, b in zip(samples, samples[1:]) if a < 0 <= b)
    return crossings * 8000 / len(samples)


class Renditions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        # The Proxy's own muxed shape: private HLS, MPEG-TS, video + two AAC tracks, timestamps kept.
        ffmpeg("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=8",
               "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=8",
               "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=8",
               "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-g", "50", "-sc_threshold", "0",
               "-c:a", "aac", "-muxdelay", "0", "-f", "hls", "-hls_time", "2", "-hls_list_size", "0",
               "-hls_segment_filename", str(cls.dir / "%09d.ts"), str(cls.dir / "index.m3u8"))
        cls.count = renditions.publish(cls.dir)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_two_tracks_are_offered_as_alternate_renditions(self):
        self.assertEqual(self.count, 2)
        text = (self.dir / "master.m3u8").read_text()
        self.assertEqual(text.count("#EXT-X-MEDIA:TYPE=AUDIO"), 2)
        self.assertIn('NAME="Traka 1",DEFAULT=YES', text)
        self.assertIn('NAME="Traka 2",DEFAULT=NO', text)
        self.assertIn('AUDIO="audio"', text)

    def test_the_muxed_playlist_is_not_touched(self):
        self.assertNotIn("/", (self.dir / "index.m3u8").read_text().replace("#", ""))

    def test_every_packet_and_timestamp_is_preserved_per_track(self):
        for segment in sorted(self.dir.glob("0*.ts")):
            for folder, selector in (("v", "v:0"), ("a0", "a:0"), ("a1", "a:1")):
                derived = self.dir / folder / segment.name
                self.assertEqual(packets(derived, "a:0" if folder != "v" else "v:0"), packets(segment, selector),
                                 f"{folder}/{segment.name}")

    def test_tracks_keep_their_identity(self):
        first = sorted(self.dir.glob("0*.ts"))[0].name
        self.assertAlmostEqual(tone(self.dir / "a0" / first), 440, delta=25)
        self.assertAlmostEqual(tone(self.dir / "a1" / first), 880, delta=25)

    def test_renditions_have_one_stream_each_and_equal_playlists(self):
        indexes = (self.dir / "index.m3u8").read_text().count("#EXTINF")
        for folder in ("v", "a0", "a1"):
            self.assertEqual((self.dir / f"{folder}.m3u8").read_text().count("#EXTINF"), indexes)
        for segment in (self.dir / "a1").glob("*.ts"):
            kinds = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=index,codec_type", "-of", "csv=p=0",
                                    str(segment)], capture_output=True, text=True, check=True).stdout.split()
            self.assertEqual(sorted(set(kinds)), ["0,audio"], segment.name)  # ffprobe prints each stream twice in csv mode

    def test_publish_is_idempotent_and_drops_segments_that_left_the_window(self):
        before = {p.name: p.stat().st_mtime_ns for p in (self.dir / "a0").glob("*.ts")}
        self.assertEqual(renditions.publish(self.dir), 2)
        self.assertEqual(before, {p.name: p.stat().st_mtime_ns for p in (self.dir / "a0").glob("*.ts")})
        window = Path(self.tmp.name + "-w")
        window.mkdir()
        try:
            for item in self.dir.glob("0*.ts"):
                (window / item.name).write_bytes(item.read_bytes())
            lines = (self.dir / "index.m3u8").read_text().splitlines()
            (window / "index.m3u8").write_text("\n".join(lines) + "\n")
            renditions.publish(window)
            names = sorted(p.name for p in window.glob("0*.ts"))
            kept = names[2:]
            text = (window / "index.m3u8").read_text()
            for gone in names[:2]:
                text = text.replace(gone + "\n", "").replace(f"#EXTINF:2.000000,\n", "", 1)
            (window / "index.m3u8").write_text(text)
            for gone in names[:2]:
                (window / gone).unlink()
            renditions.publish(window)
            self.assertEqual(sorted(p.name for p in (window / "a1").glob("*.ts")), kept)
        finally:
            import shutil
            shutil.rmtree(window)

    def test_a_single_audio_track_gets_no_view(self):
        with tempfile.TemporaryDirectory() as one:
            ffmpeg("-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25:duration=4",
                   "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-c:v", "libx264", "-c:a", "aac",
                   "-f", "hls", "-hls_time", "2", "-hls_list_size", "0",
                   "-hls_segment_filename", f"{one}/%09d.ts", f"{one}/index.m3u8")
            self.assertEqual(renditions.publish(one), 0)
            self.assertFalse((Path(one) / "master.m3u8").exists())

    def test_track_names_must_match_the_track_count(self):
        with self.assertRaises(ValueError):
            renditions.publish(self.dir, names=["only one"])


if __name__ == "__main__":
    unittest.main()
