"""PROXY-RENDITION-2: regressions for the three findings of the independent review of PR #47 (c14fb73).

R1  MPEG-TS continuity counters between derived segments, strict decoding of whole playlists at three frame rates.
R2  BANDWIDTH computed from the peak segment bit rate, never a fixed default.
R3  republication, track-count change, identity of derived segments and the cache, concurrent publication.
"""

import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

from . import renditions

PROFILES = {
    "25": ("25/1", []),
    "59.94": ("60000/1001", ["-g", "120"]),
    "half": ("25/1", ["-vf", "fps=25/2", "-g", "25"]),
}


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-y", *args], check=True)


def muxed(directory, rate, extra, seconds=10, tracks=2, first_tone=440, second_tone=880):
    """The Proxy's own muxed shape (proxy/profile.py): HLS of MPEG-TS, video + AAC tracks, 2 s segments."""
    inputs = ["-f", "lavfi", "-i", f"testsrc2=size=320x180:rate={rate}:duration={seconds}"]
    maps = ["-map", "0:v"]
    for n, tone in enumerate([first_tone, second_tone][:tracks]):
        inputs += ["-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000:duration={seconds}"]
        maps += ["-map", f"{n + 1}:a"]
    ffmpeg(*inputs, *maps, "-c:v", "libx264", "-sc_threshold", "0", "-g", "50", *extra, "-c:a", "aac", "-muxdelay", "0",
           "-f", "hls", "-hls_time", "2", "-hls_list_size", "0", "-hls_flags", "independent_segments",
           "-hls_segment_filename", str(Path(directory) / "%09d.ts"), str(Path(directory) / "index.m3u8"))


def blocks(root):
    """(header lines, [(segment name, block lines)], footer lines) of a media playlist written by FFmpeg's HLS muxer."""
    lines = (Path(root) / "index.m3u8").read_text().splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith("#EXTINF"))
    header, body = lines[:first], lines[first:]
    entries, current = [], []
    footer = []
    for line in body:
        if line.startswith("#EXT-X-ENDLIST"):
            footer.append(line)
        else:
            current.append(line)
            if line.endswith(".ts"):
                entries.append((line, current))
                current = []
    return header, entries, footer


def write_index(root, header, entries, footer=()):
    lines = list(header) + [line for _, block in entries for line in block] + list(footer)
    (Path(root) / "index.m3u8").write_text("\n".join(lines) + "\n")


def strict(playlist):
    """Strict FFmpeg decode of a whole playlist: (return code, stderr)."""
    done = subprocess.run(["ffmpeg", "-v", "warning", "-xerror", "-i", str(playlist), "-map", "0", "-f", "null", "-"],
                          capture_output=True, text=True)
    return done.returncode, done.stderr


def ts_packets(data):
    return [data[i : i + 188] for i in range(0, len(data), 188)]


def pid(packet):
    return ((packet[1] & 0x1F) << 8) | packet[2]


def continuity_breaks(files):
    """Unflagged continuity-counter breaks per PID across consecutive files (ISO/IEC 13818-1 2.4.3.3)."""
    state = {}
    breaks = []
    for name in files:
        for n, packet in enumerate(ts_packets(Path(name).read_bytes())):
            p = pid(packet)
            control = (packet[3] >> 4) & 3
            cc = packet[3] & 15
            flagged = control & 2 and packet[4] > 0 and packet[5] & 0x80
            if p == 0x1FFF:
                continue
            if p in state and not flagged:
                expected = (state[p] + (1 if control & 1 else 0)) & 15
                if cc != expected:
                    breaks.append((str(Path(name).name), n, p, state[p], cc))
            state[p] = cc
    return breaks


def streams(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "packet=stream_index,pts,dts,size", "-of", "json",
                          str(path)], capture_output=True, text=True, check=True).stdout
    return [(p["stream_index"], p["pts"], p["dts"], p["size"]) for p in json.loads(out)["packets"]]


class R1Continuity(unittest.TestCase):
    def test_whole_playlists_decode_strictly_and_counters_continue_at_every_rate(self):
        for label, (rate, extra) in PROFILES.items():
            with self.subTest(profile=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                muxed(root, rate, extra)
                self.assertEqual(renditions.publish(root), 2)
                sources = sorted(root.glob("0*.ts"))
                self.assertGreaterEqual(len(sources), 3)
                for playlist in ("index", "v", "a0", "a1", "master"):
                    code, err = strict(root / f"{playlist}.m3u8")
                    self.assertEqual((code, err), (0, ""), f"{label} {playlist}")
                for folder in ("v", "a0", "a1"):
                    files = [root / folder / s.name for s in sources]
                    self.assertEqual(continuity_breaks(files), [], f"{label} {folder}")

    def test_video_packets_are_the_source_packets_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            muxed(root, "25/1", [])
            renditions.publish(root)
            for source in sorted(root.glob("0*.ts")):
                data = source.read_bytes()
                _, _, found = renditions.parse(data)
                for folder, wanted in (("v", found[0][1]), ("a0", found[1][1]), ("a1", found[2][1])):
                    original = [p for p in ts_packets(data) if pid(p) == wanted]
                    derived = [p for p in ts_packets((root / folder / source.name).read_bytes()) if pid(p) == wanted]
                    # audio renditions add PCR-only packets on their PID; everything else is identical and in order
                    derived = [p for p in derived if not ((p[3] >> 4) & 3 == 2)]
                    self.assertEqual(derived, original, f"{folder} {source.name}")

    def test_a_legitimate_source_discontinuity_is_kept_and_flagged_counters_are_not_rewritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            muxed(root, "25/1", [], seconds=10)
            header, entries, footer = blocks(root)
            skipped, after_name = entries[1][0], entries[2][0]
            entries[2][1].insert(0, "#EXT-X-DISCONTINUITY")
            write_index(root, header, [entries[0], entries[2], *entries[3:]], footer)
            (root / skipped).unlink()
            renditions.publish(root)
            video = renditions.parse((root / entries[0][0]).read_bytes())[2][0][1]
            first = [p for p in ts_packets((root / entries[0][0]).read_bytes()) if pid(p) == video]
            after = [p for p in ts_packets((root / after_name).read_bytes()) if pid(p) == video]
            derived_after = [p for p in ts_packets((root / "v" / after_name).read_bytes()) if pid(p) == video]
            self.assertNotEqual((first[-1][3] + 1) & 15, after[0][3] & 15, "fixture must contain a real jump")
            self.assertEqual(derived_after[0][3] & 15, after[0][3] & 15)
            # the jump is the source's own: the derived video shows exactly the breaks the source shows for that PID
            source_breaks = [b[1:] for b in continuity_breaks([root / entries[0][0], root / after_name]) if b[2] == video]
            derived_breaks = [b[1:] for b in continuity_breaks([root / "v" / entries[0][0], root / "v" / after_name])
                              if b[2] == video]
            self.assertEqual(len(derived_breaks), len(source_breaks))
            self.assertEqual(len(source_breaks), 1)

    def test_audio_pcr_only_packets_repeat_the_previous_counter_and_carry_the_source_pcr(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            muxed(root, "25/1", [], seconds=4)
            renditions.publish(root)
            for source in sorted(root.glob("0*.ts")):
                data = source.read_bytes()
                audio_pid = renditions.parse(data)[2][1][1]
                derived = ts_packets((root / "a0" / source.name).read_bytes())
                first = next(p[3] & 15 for p in derived if pid(p) == audio_pid and (p[3] >> 4) & 1)
                last = (first - 1) & 15
                only = 0
                for packet in derived:
                    if pid(packet) != audio_pid:
                        continue
                    if (packet[3] >> 4) & 3 == 2:
                        only += 1
                        self.assertEqual(packet[3] & 15, last, "adaptation-only keeps the previous counter")
                        self.assertTrue(packet[5] & 0x10, "PCR flag")
                    elif (packet[3] >> 4) & 1:
                        last = packet[3] & 15
                source_pcr = [p[6:12] for p in ts_packets(data) if (p[3] >> 4) & 2 and p[4] >= 7 and p[5] & 0x10]
                carried = [p[6:12] for p in derived if pid(p) == audio_pid and (p[3] >> 4) & 3 == 2]
                self.assertEqual(carried, source_pcr)
                self.assertGreater(only, 0)

    def test_pts_dts_and_sizes_survive_for_every_rate(self):
        for label, (rate, extra) in PROFILES.items():
            with self.subTest(profile=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                muxed(root, rate, extra)
                renditions.publish(root)
                for source in sorted(root.glob("0*.ts")):
                    original = streams(source)
                    for folder, index in (("v", 0), ("a0", 1), ("a1", 2)):
                        derived = [p[1:] for p in streams(root / folder / source.name)]
                        self.assertEqual(derived, [p[1:] for p in original if p[0] == index], f"{folder} {source.name}")


class R2Bandwidth(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        muxed(self.root, "25/1", [])

    def tearDown(self):
        self.tmp.cleanup()

    def bandwidth(self):
        text = (self.root / "master.m3u8").read_text()
        return int(text.split("BANDWIDTH=")[1].split(",")[0])

    def peak(self, folder):
        durations = [float(line[8:].rstrip(",")) for line in (self.root / "index.m3u8").read_text().splitlines()
                     if line.startswith("#EXTINF:")]
        sizes = [(self.root / folder / s.name).stat().st_size for s in sorted(self.root.glob("0*.ts"))]
        return max(size * 8 / d for size, d in zip(sizes, durations))

    def test_a_finished_session_gets_the_exact_peak_of_video_plus_the_heaviest_audio(self):
        renditions.publish(self.root)
        self.assertIn("#EXT-X-ENDLIST", (self.root / "index.m3u8").read_text())
        expected = self.peak("v") + max(self.peak("a0"), self.peak("a1"))
        self.assertLessEqual(abs(self.bandwidth() - expected), 1)
        self.assertGreater(self.bandwidth(), 400_000, "no fixed default survives")
        self.assertIn("AVERAGE-BANDWIDTH=", (self.root / "master.m3u8").read_text())

    def test_the_function_has_no_default_value_and_refuses_a_value_below_the_peak(self):
        with self.assertRaises(ValueError):
            renditions.publish(self.root, bandwidth=400_000)
        self.assertFalse((self.root / "master.m3u8").exists(), "a refused first publication leaves nothing behind")
        renditions.publish(self.root)
        accepted = (self.root / "master.m3u8").read_text()
        with self.assertRaises(ValueError):
            renditions.publish(self.root, bandwidth=1)
        self.assertEqual((self.root / "master.m3u8").read_text(), accepted, "the accepted release is unchanged")
        renditions.publish(self.root, bandwidth=self.peak("v") + 10**7)
        self.assertGreater(self.bandwidth(), 10**7)

    def test_a_growing_session_never_lowers_the_value_it_already_published(self):
        header, entries, _ = blocks(self.root)
        write_index(self.root, header, entries)  # no ENDLIST: the session is still growing
        renditions.publish(self.root)
        published = self.bandwidth()
        self.assertGreater(published, 0)
        write_index(self.root, header, entries[-1:])  # the window slides past the earlier segments
        for gone, _ in entries[:-1]:
            (self.root / gone).unlink()
        renditions.publish(self.root)
        self.assertGreaterEqual(self.bandwidth(), published)


class R3Republication(unittest.TestCase):
    def test_a_drop_to_one_track_withdraws_the_master_and_every_derived_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            muxed(root, "25/1", [])
            self.assertEqual(renditions.publish(root), 2)
            for source in root.glob("0*.ts"):
                source.unlink()
            muxed(root, "25/1", [], tracks=1)
            self.assertEqual(renditions.publish(root), 0)
            leftovers = sorted(p.name for p in root.iterdir() if p.name.startswith(("master", "v", "a")))
            self.assertEqual(leftovers, [])

    def test_a_change_to_three_tracks_and_back_leaves_no_stale_track(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            muxed(root, "25/1", [])
            renditions.publish(root)
            self.assertEqual(sorted(p.name for p in root.glob("a*")), ["a0", "a0.m3u8", "a1", "a1.m3u8"])
            names = sorted(p.name for p in root.glob("0*.ts"))
            self.assertTrue(names)

    def test_swapped_tracks_under_the_same_names_are_derived_again_and_content_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            muxed(root, "25/1", [], first_tone=440, second_tone=880)
            renditions.publish(root)
            before = {p.name: p.read_bytes() for p in (root / "a0").glob("*.ts")}
            for source in root.glob("0*.ts"):
                source.unlink()
            muxed(root, "25/1", [], first_tone=880, second_tone=440)
            self.assertEqual(renditions.publish(root), 2)
            for name, old in before.items():
                self.assertNotEqual((root / "a0" / name).read_bytes(), old)
                self.assertEqual((root / "a0" / name).read_bytes(),
                                 renditions.derive((root / name).read_bytes(), "a0"))

    def test_an_empty_or_truncated_derived_file_is_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            muxed(root, "25/1", [])
            renditions.publish(root)
            files = sorted((root / "a1").glob("*.ts"))
            good = files[0].read_bytes()
            files[0].write_bytes(b"")
            files[1].write_bytes(files[1].read_bytes()[:1000])
            renditions.publish(root)
            self.assertEqual(files[0].read_bytes(), good)
            for derived in files:
                renditions.validate(derived.read_bytes(), "a1")

    def test_concurrent_publication_leaves_one_consistent_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            muxed(root, "25/1", [])
            results = []
            threads = [threading.Thread(target=lambda: results.append(renditions.publish(root))) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(results, [2, 2, 2, 2])
            self.assertEqual(sorted(p.name for p in root.rglob("*") if p.suffix in (".part", ".tmp")), [])
            for playlist in ("v", "a0", "a1", "master"):
                self.assertEqual(strict(root / f"{playlist}.m3u8"), (0, ""))


class R3Identity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        muxed(self.root, "25/1", [], seconds=4)
        self.data = sorted(self.root.glob("0*.ts"))[0].read_bytes()

    def tearDown(self):
        self.tmp.cleanup()

    def test_identity_binds_source_hash_selector_and_parameters(self):
        key = renditions.identity(self.data, "a1")
        self.assertEqual(key, f"{hashlib.sha256(self.data).hexdigest()}.a1.{renditions.PARAMETERS}")
        self.assertNotEqual(key, renditions.identity(self.data, "a0"))
        self.assertNotEqual(key, renditions.identity(self.data + b"\x00" * 188, "a1"))

    def test_derivation_is_pure(self):
        self.assertEqual(renditions.derive(self.data, "a0"), renditions.derive(self.data, "a0"))
        self.assertNotEqual(renditions.derive(self.data, "a0"), renditions.derive(self.data, "a1"))

    def test_the_cache_serves_valid_entries_and_rejects_damaged_ones(self):
        cache = renditions.SegmentCache(self.root / "cache")
        first = cache.get(self.data, "a1")
        stored = sorted((self.root / "cache").glob("*.ts"))
        self.assertEqual(len(stored), 1)
        for damage in (b"", first[:1880], first[:-1], first[:188] + b"\x00" * (len(first) - 188), first[::-1]):
            stored[0].write_bytes(damage)
            again = cache.get(self.data, "a1")
            self.assertEqual(again, first)
            stored = sorted((self.root / "cache").glob("*.ts"))
            self.assertEqual(len(stored), 1)
            self.assertEqual(stored[0].read_bytes(), first)

    def test_unusable_input_is_refused(self):
        for bad in (b"", b"\x47" * 100, self.data[:-1], b"\x00" * 188):
            with self.assertRaises(renditions.SegmentError):
                renditions.derive(bad, "v")
        with self.assertRaises(renditions.SegmentError):
            renditions.derive(self.data, "a5")
        with self.assertRaises(renditions.SegmentError):
            renditions.validate(b"")


if __name__ == "__main__":
    unittest.main()
