"""PROXY-RENDITION-4: regressions for the open findings of the independent review of PR #47 (7989b2f).

R2    BANDWIDTH from the continuous time windows of RFC 8216 4.1, exact on seven samples including short final segments
R3-A  a release is published whole or not at all: a failure in any phase leaves the previous release untouched
R3-B  a vanished source index withdraws the view; cleanup is safe for readers that are still reading
TS    unsupported inputs (several programs, a repeated PID, a wrong PSI CRC) are refused before anything is published
"""

from fractions import Fraction
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

from . import renditions
from .test_renditions_integrity import PROFILES, blocks, muxed, strict, ts_packets, write_index


def tone(path, track=0):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a", "-ac", "1", "-ar", "8000", "-t", "1",
                          "-f", "s16le", "-"], capture_output=True, check=True).stdout
    samples = [int.from_bytes(raw[i : i + 2], "little", signed=True) for i in range(0, len(raw) - 1, 2)]
    return round(sum(1 for a, b in zip(samples, samples[1:]) if a < 0 <= b) * 8000 / len(samples))


def served(root):
    """Everything a route can serve, by the paths a route uses: {relative path: bytes}, and which generation."""
    root = Path(root)
    files = {}
    for name in ("master.m3u8", "v.m3u8", "a0.m3u8", "a1.m3u8"):
        if (root / name).exists():
            files[name] = (root / name).read_bytes()
    for folder in ("v", "a0", "a1"):
        if (root / folder).is_dir():
            for segment in sorted((root / folder).iterdir()):
                files[f"{folder}/{segment.name}"] = segment.read_bytes()
    pointer = os.readlink(root / ".view") if (root / ".view").is_symlink() else None
    return files, pointer


def generations(root):
    return sorted(p.name for p in Path(root).glob("ep-*"))


def leftovers(root):
    return sorted(str(p.relative_to(root)) for p in Path(root).rglob("*") if p.suffix in (".part", ".tmp"))


def expected_rates(root):
    """Independent RFC 8216 4.1 / 4.3.4.2 calculation in exact arithmetic: (BANDWIDTH, AVERAGE-BANDWIDTH)."""
    root = Path(root)
    lines = (root / "index.m3u8").read_text().splitlines()
    target = next(int(x.split(":")[1]) for x in lines if x.startswith("#EXT-X-TARGETDURATION:"))
    durations = [Fraction(x[8:].split(",")[0]) for x in lines if x.startswith("#EXTINF:")]
    names = [x for x in lines if x.endswith(".ts")]
    peaks, means = [], []
    for folder in ("v", "a0", "a1"):
        sizes = [8 * (root / folder / n).stat().st_size for n in names]
        runs = [sum(sizes[a:b]) / sum(durations[a:b]) for a in range(len(sizes)) for b in range(a + 1, len(sizes) + 1)
                if target <= 2 * sum(durations[a:b]) <= 3 * target]
        peaks.append(max(runs))
        means.append(Fraction(sum(sizes)) / sum(durations))
    return math.ceil(peaks[0] + max(peaks[1:])), math.ceil(means[0] + max(means[1:]))


def published_rates(root):
    text = (Path(root) / "master.m3u8").read_text()
    found = re.search(r"BANDWIDTH=(\d+),AVERAGE-BANDWIDTH=(\d+)", text)
    return int(found.group(1)), int(found.group(2))


def short_ending(root, seconds):
    """The first `seconds` of a muxed session as a finished playlist of 2 s segments (a short final segment)."""
    out = Path(tempfile.mkdtemp(dir=root))
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-y", "-i", str(Path(root) / "index.m3u8"), "-t", str(seconds),
                    "-map", "0", "-c", "copy", "-muxdelay", "0", "-f", "hls", "-hls_time", "2", "-hls_list_size", "0",
                    "-hls_segment_filename", str(out / "%09d.ts"), str(out / "index.m3u8")], check=True)
    return out


class R2ContinuousWindows(unittest.TestCase):
    def test_seven_samples_match_the_independent_calculation(self):
        samples = []
        with tempfile.TemporaryDirectory() as tmp:
            for label, (rate, extra) in PROFILES.items():
                root = Path(tmp) / label
                root.mkdir()
                muxed(root, rate, extra, seconds=6)
                samples.append((label, root))
            base = Path(tmp) / "short"
            base.mkdir()
            muxed(base, "25/1", [], seconds=6)
            for seconds in (4.36, 4.52, 4.72, 4.88):
                samples.append((f"short{seconds}", short_ending(base, seconds)))
            self.assertEqual(len(samples), 7)
            for label, root in samples:
                with self.subTest(sample=label):
                    self.assertEqual(renditions.publish(root), 2)
                    self.assertEqual(published_rates(root), expected_rates(root))
                    self.assertEqual(strict(root / "master.m3u8"), (0, ""))

    def test_a_short_final_segment_is_not_measured_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            muxed(base, "25/1", [], seconds=6)
            root = short_ending(base, 4.36)
            renditions.publish(root)
            durations = [Fraction(x[8:].split(",")[0]) for x in (root / "index.m3u8").read_text().splitlines()
                         if x.startswith("#EXTINF:")]
            self.assertLess(durations[-1], 1)  # 0.44 s: below the 0.5 x target lower bound of a run
            naive = max(
                8 * (root / "v" / n.name).stat().st_size / d
                for n, d in zip(sorted(root.glob("0*.ts")), durations)
            ) + max(
                8 * (root / f"a{k}" / n.name).stat().st_size / d
                for k in (0, 1) for n, d in zip(sorted(root.glob("0*.ts")), durations)
            )
            self.assertLess(published_rates(root)[0], math.ceil(naive), "the 0.44 s tail must not set the peak")

    def test_the_uniform_finished_case_is_unchanged_and_an_explicit_value_must_cover_the_peak(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            muxed(root, "25/1", [], seconds=6)
            renditions.publish(root)
            peak, _ = published_rates(root)
            self.assertEqual((peak, published_rates(root)[1]), expected_rates(root))
            renditions.publish(root, bandwidth=peak + 1000)
            self.assertEqual(published_rates(root)[0], peak + 1000)
            with self.assertRaises(ValueError):
                renditions.publish(root, bandwidth=peak - 1)

    def test_a_growing_playlist_keeps_its_floor_when_the_window_slides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            muxed(root, "25/1", [], seconds=8)
            header, entries, _ = blocks(root)
            write_index(root, header, entries)  # no ENDLIST
            renditions.publish(root)
            first = published_rates(root)[0]
            write_index(root, header, entries[-2:])
            for gone, _ in entries[:-2]:
                (root / gone).unlink()
            renditions.publish(root)
            self.assertGreaterEqual(published_rates(root)[0], first)


class Release(unittest.TestCase):
    """Two releases of the same session: A (440 Hz first) is published, B (tones swapped) is the one that fails."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        muxed(self.root, "25/1", [], seconds=6, first_tone=440, second_tone=880)
        self.assertEqual(renditions.publish(self.root, grace=0), 2)
        self.names = sorted(p.name for p in self.root.glob("0*.ts"))
        self.release_a = served(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def source_b(self):
        for name in self.names:
            (self.root / name).unlink()
        muxed(self.root, "25/1", [], seconds=6, first_tone=880, second_tone=440)

    def assert_untouched(self, label):
        self.assertEqual(served(self.root), self.release_a, label)
        self.assertEqual(leftovers(self.root), [], label)
        self.assertEqual(len(generations(self.root)), 1, f"{label}: only the published generation remains")
        self.assertAlmostEqual(tone(self.root / "a0" / self.names[0]), 440, delta=25, msg=label)
        self.assertAlmostEqual(tone(self.root / "a1" / self.names[0]), 880, delta=25, msg=label)

    def recover(self, label):
        self.assertEqual(renditions.publish(self.root, grace=0), 2, label)
        self.assertAlmostEqual(tone(self.root / "a0" / self.names[0]), 880, delta=25, msg=label)
        self.assertAlmostEqual(tone(self.root / "a1" / self.names[0]), 440, delta=25, msg=label)
        self.assertEqual(strict(self.root / "master.m3u8"), (0, ""), label)
        self.assertEqual(len(generations(self.root)), 1, label)

    def fail_at(self, label, attribute, error, after=0):
        """Make `attribute` of the module raise on call number `after` + 1, run a publication of release B."""
        self.source_b()
        original = getattr(renditions, attribute)
        calls = []

        def broken(*args, **kwargs):
            calls.append(1)
            if len(calls) > after:
                raise error
            return original(*args, **kwargs)

        with mock.patch.object(renditions, attribute, broken):
            with self.assertRaises(type(error)):
                renditions.publish(self.root, grace=0)
        self.assertGreater(len(calls), after, f"{label}: the failure point was reached")
        self.assert_untouched(label)
        self.recover(label)

    def test_a_failure_in_every_phase_before_the_switch_leaves_the_published_release_untouched(self):
        phases = [
            ("derive first segment", "derive", SegmentErrorFor("boom"), 0),
            ("derive a middle segment", "derive", SegmentErrorFor("boom"), 5),
            ("derive the last segment", "derive", SegmentErrorFor("boom"), 8),
            ("validate a derived segment", "validate", SegmentErrorFor("boom"), 4),
            ("write a segment", "_write", OSError("disk full"), 3),
            ("write the last segment", "_write", OSError("disk full"), 5),
            ("write a rendition playlist", "_rendition_playlist", OSError("disk full"), 1),
            ("write the master", "master", OSError("disk full"), 0),
            ("read the stage back", "_verify", SegmentErrorFor("boom"), 0),
            ("create the stable names", "_ensure_links", OSError("denied"), 0),
            ("the atomic switch", "_swap", OSError("denied"), 0),
        ]
        for label, attribute, error, after in phases:
            with self.subTest(phase=label):
                self.fail_at(label, attribute, error, after)  # recovers: release B is published
                self.swap_tones()  # back to release A, the starting point of the next phase

    def swap_tones(self, grace=0):
        """Publish release A again (440 Hz first): the starting point of the next phase."""
        for name in self.names:
            (self.root / name).unlink()
        muxed(self.root, "25/1", [], seconds=6, first_tone=440, second_tone=880)
        self.assertEqual(renditions.publish(self.root, grace=grace), 2)
        self.names = sorted(p.name for p in self.root.glob("0*.ts"))
        self.release_a = served(self.root)

    def test_a_failure_while_reusing_unchanged_segments_leaves_the_release_untouched(self):
        self.source_b()
        with mock.patch.object(renditions.os, "link", side_effect=OSError("denied")):
            with self.assertRaises(OSError):
                renditions.publish(self.root, grace=0)
        self.assert_untouched("hard link of an unchanged segment")
        self.recover("hard link of an unchanged segment")

    def test_a_refused_bandwidth_a_bad_segment_and_a_missing_segment_do_not_touch_the_release(self):
        self.source_b()
        with self.assertRaises(ValueError):
            renditions.publish(self.root, bandwidth=1, grace=0)
        self.assert_untouched("low bandwidth")
        data = (self.root / self.names[1]).read_bytes()
        _, _, found = renditions.parse(data)
        second_audio = found[2][1]
        stripped = b"".join(data[i : i + 188] for i in range(0, len(data), 188)
                            if ((data[i + 1] & 0x1F) << 8 | data[i + 2]) != second_audio)
        (self.root / self.names[1]).write_bytes(stripped)
        with self.assertRaises(renditions.SegmentError):
            renditions.publish(self.root, grace=0)
        self.assert_untouched("a segment without the payload of the second track")
        (self.root / self.names[2]).unlink()
        with self.assertRaises(renditions.SegmentError):
            renditions.publish(self.root, grace=0)
        self.assert_untouched("a listed segment that cannot be read")

    def test_a_failure_after_the_switch_leaves_no_half_installed_view_and_recovery_is_clean(self):
        # a first-time publication: nothing is published yet, the master is the last file written after the switch
        fresh = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, fresh, True)
        for item in self.root.glob("0*.ts"):
            shutil.copy(item, fresh)
        shutil.copy(self.root / "index.m3u8", fresh)
        original = renditions._replace_text

        def fail_on_the_master_only(path, text):
            if Path(path).name == "master.m3u8":
                raise OSError("denied")
            return original(path, text)

        with mock.patch.object(renditions, "_replace_text", fail_on_the_master_only):
            with self.assertRaises(OSError):
                renditions.publish(fresh, grace=0)
        self.assertFalse(os.path.lexists(fresh / "master.m3u8"))
        self.assertFalse(os.path.lexists(fresh / ".view"))
        self.assertEqual(generations(fresh), [])
        self.assertEqual(leftovers(fresh), [])
        self.assertEqual(renditions.publish(fresh, grace=0), 2, "a later publication succeeds")

    def test_readers_never_see_a_mixed_or_partial_view_while_releases_alternate(self):
        stop = threading.Event()
        problems = []
        seen = set()

        def reader():
            while not stop.is_set():
                try:
                    master = (self.root / "master.m3u8").read_text()
                    segment = (self.root / "a0" / self.names[0]).read_bytes()
                    renditions.validate(segment, "a0")
                    playlist = (self.root / "a0.m3u8").read_text()
                    if "a0/" not in playlist or "#EXT-X-MEDIA" not in master:
                        problems.append("incomplete playlist")
                    seen.add(len(segment))
                except FileNotFoundError:
                    problems.append("a served name disappeared")
                except Exception as error:  # noqa: BLE001
                    problems.append(repr(error))

        thread = threading.Thread(target=reader)
        thread.start()
        try:
            for _ in range(3):
                self.source_b()
                renditions.publish(self.root)
                self.swap_tones(grace=None)
        finally:
            stop.set()
            thread.join()
        self.assertEqual(problems, [])
        self.assertTrue(seen)
        renditions.reap(self.root, grace=0)
        self.assertEqual(len(generations(self.root)), 1)

    def test_a_reader_that_already_opened_a_file_finishes_after_a_publication_and_a_withdrawal(self):
        opened = open(self.root / "a0" / self.names[0], "rb")
        expected = (self.root / "a0" / self.names[0]).read_bytes()
        self.source_b()
        renditions.publish(self.root, grace=0)
        (self.root / "index.m3u8").unlink()
        self.assertEqual(renditions.publish(self.root, grace=0), 0)
        self.assertEqual(opened.read(), expected)
        opened.close()


class R3BVanishedIndex(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        muxed(self.root, "25/1", [], seconds=6)
        renditions.publish(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_view_is_withdrawn_at_once_and_the_files_are_reaped_after_the_grace(self):
        before = (self.root / "index.m3u8").read_bytes()
        names = sorted(p.name for p in self.root.glob("0*.ts"))
        (self.root / "index.m3u8").unlink()
        self.assertEqual(renditions.publish(self.root), 0)
        for name in ("master.m3u8", "v.m3u8", "a0.m3u8", "a1.m3u8", "v", "a0", "a1", ".view"):
            self.assertFalse(os.path.lexists(self.root / name), name)
        self.assertTrue(all((self.root / n).exists() for n in names), "the muxed segments are never touched")
        self.assertEqual(len(generations(self.root)), 1, "kept for readers that are mid-request")
        renditions.reap(self.root, grace=0)
        self.assertEqual(generations(self.root), [])
        self.assertTrue(before)

    def test_an_empty_playlist_withdraws_too_and_a_later_index_publishes_again(self):
        original = (self.root / "index.m3u8").read_text()
        (self.root / "index.m3u8").write_text("#EXTM3U\n")
        self.assertEqual(renditions.publish(self.root, grace=0), 0)
        self.assertFalse(os.path.lexists(self.root / "master.m3u8"))
        (self.root / "index.m3u8").write_text(original)
        self.assertEqual(renditions.publish(self.root, grace=0), 2)
        self.assertEqual(strict(self.root / "master.m3u8"), (0, ""))

    def test_a_missing_directory_is_not_an_error(self):
        self.assertEqual(renditions.publish(self.root / "nowhere"), 0)


# ---------------------------------------------------------------------------------------------------------------
# Unsupported MPEG-TS
# ---------------------------------------------------------------------------------------------------------------


def SegmentErrorFor(text):
    return renditions.SegmentError(text)


def psi_packet(pid, section, counter, start=True):
    body = bytes([0]) + section
    head = bytes([0x47, (0x40 if start else 0) | (pid >> 8), pid & 0xFF, 0x10 | counter])
    return head + body + bytes([0xFF]) * (188 - len(head) - len(body))


def with_crc(section):
    return section + renditions._crc32(section).to_bytes(4, "big")


def pat_section(programs):
    entries = b"".join(number.to_bytes(2, "big") + (0xE000 | pid).to_bytes(2, "big") for number, pid in programs)
    length = 5 + len(entries) + 4
    return with_crc(bytes([0x00, 0xB0 | (length >> 8), length & 0xFF, 0x00, 0x01, 0xC1, 0x00, 0x00]) + entries)


def pmt_section(number, pcr, streams):
    entries = b"".join(bytes([kind, 0xE0 | (pid >> 8), pid & 0xFF, 0xF0, 0]) for kind, pid in streams)
    length = 9 + len(entries) + 4
    return with_crc(bytes([0x02, 0xB0 | (length >> 8), length & 0xFF, number >> 8, number & 0xFF, 0xC1, 0, 0,
                           0xE0 | (pcr >> 8), pcr & 0xFF, 0xF0, 0]) + entries)


def rebuilt(data, pat=None, pmt=None, extra_pmt=None, corrupt=None):
    """`data` with its PAT and/or PMT packets replaced (same counters), an extra PMT packet added, or a CRC spoiled."""
    out = []
    for packet in ts_packets(data):
        pid = ((packet[1] & 0x1F) << 8) | packet[2]
        if pid == 0 and pat is not None:
            packet = psi_packet(0, pat, packet[3] & 15)
        elif pid == 4096 and pmt is not None:
            packet = psi_packet(4096, pmt, packet[3] & 15)
        elif pid == 4096 and corrupt:
            packet = bytearray(packet)
            length = ((packet[6] & 0x0F) << 8) | packet[7]
            packet[5 + 3 + length - 1] ^= 0xFF  # the last CRC byte of the PMT section
            packet = bytes(packet)
        out.append(packet)
        if pid == 4096 and extra_pmt is not None:
            out.append(psi_packet(4097, extra_pmt, packet[3] & 15))
    return b"".join(out)


class UnsupportedInput(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        muxed(cls.root, "25/1", [], seconds=6)
        cls.data = sorted(cls.root.glob("0*.ts"))[0].read_bytes()
        _, cls.pcr, streams = renditions.parse(cls.data)
        cls.streams = [(s[2], s[1]) for s in streams]
        cls.video, cls.a0, cls.a1 = (pid for _, pid in cls.streams)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def cases(self):
        two_programs = rebuilt(self.data, pat=pat_section([(1, 4096), (2, 4097)]),
                               extra_pmt=pmt_section(2, self.video, self.streams))
        duplicate = rebuilt(self.data, pmt=pmt_section(1, self.pcr, [self.streams[0], self.streams[1],
                                                                       (self.streams[2][0], self.a0)]))
        bad_pmt = rebuilt(self.data, corrupt=True)
        bad_pat = bytearray(self.data)
        for i in range(0, len(bad_pat), 188):
            if bad_pat[i + 1] & 0x1F == 0 and bad_pat[i + 2] == 0:
                length = ((bad_pat[i + 6] & 0x0F) << 8) | bad_pat[i + 7]
                bad_pat[i + 5 + 3 + length - 1] ^= 0xFF  # the last CRC byte of the PAT section
                break
        return {"two programs": two_programs, "repeated audio PID": duplicate, "wrong PMT CRC": bad_pmt,
                "wrong PAT CRC": bytes(bad_pat)}

    def test_every_entry_point_refuses_the_unsupported_inputs(self):
        for label, data in self.cases().items():
            with self.subTest(case=label):
                for call in (lambda: renditions.parse(data), lambda: renditions.audio_count(data),
                             lambda: renditions.derive(data, "a1"), lambda: renditions.derive(data, "v")):
                    with self.assertRaises(renditions.SegmentError):
                        call()
                with tempfile.TemporaryDirectory() as tmp:
                    with self.assertRaises(renditions.SegmentError):
                        renditions.SegmentCache(tmp).get(data, "a0")
                    self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_publish_refuses_before_publishing_anything_and_keeps_an_earlier_release(self):
        for label, data in self.cases().items():
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                muxed(root, "25/1", [], seconds=6)
                names = sorted(p.name for p in root.glob("0*.ts"))
                (root / names[1]).write_bytes(data)
                with self.assertRaises(renditions.SegmentError):
                    renditions.publish(root, grace=0)
                self.assertEqual(generations(root), [])
                self.assertFalse(os.path.lexists(root / "master.m3u8"))
                # and with a release already published, the release stays as it was
                muxed(root, "25/1", [], seconds=6)
                renditions.publish(root, grace=0)
                before = served(root)
                (root / names[1]).write_bytes(data)
                with self.assertRaises(renditions.SegmentError):
                    renditions.publish(root, grace=0)
                self.assertEqual(served(root), before)
                self.assertEqual(len(generations(root)), 1)
                self.assertEqual(leftovers(root), [])

    def test_the_positive_controls_still_work(self):
        self.assertEqual(renditions.audio_count(self.data), 2)
        for selector in ("v", "a0", "a1"):
            renditions.validate(renditions.derive(self.data, selector), selector)
        self.assertEqual(len({renditions.derive(self.data, s) for s in ("a0", "a1")}), 2)
        rebuilt_pmt = rebuilt(self.data, pmt=pmt_section(1, self.pcr, self.streams))
        self.assertEqual(renditions.audio_count(rebuilt_pmt), 2)


if __name__ == "__main__":
    unittest.main()
