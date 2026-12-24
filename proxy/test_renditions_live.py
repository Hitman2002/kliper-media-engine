"""PROXY-RENDITION-9: the Live window.

A2  the URI of an epoch never gets other bytes: not when its segment leaves the window and the name comes back with
    other content, not after a restart of the source; the same bytes under a reused name keep the epoch
B2  an interruption in any step of a window update in the same epoch is repaired by ONE `reap`: afterwards every
    playlist of the epoch lists the same window (sequence, durations, names) and every URI of it answers
R   randomised sequences of window moves, source restarts, track reorders, kills, cleanups and withdrawals with the
    invariants above; the seeds are fixed (`RENDITIONS_SEEDS`, e.g. `1-200` for a long run) and printed on failure
"""

import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from . import renditions
from .test_renditions_epochs import REPO, KILL
from .test_renditions_integrity import muxed

NAMES = ["Traka 1", "Traka 2"]
TRACKS = ("v", "a0", "a1")


def seeds():
    text = os.environ.get("RENDITIONS_SEEDS", "1,2,3,4,5,6")
    out = []
    for part in text.split(","):
        low, _, high = part.partition("-")
        out.extend(range(int(low), int(high or low) + 1))
    return out


class Fixture:
    """Two sets of muxed segments with the same layout: set 0 has 440 Hz first, set 1 has 880 Hz first."""

    sets = None

    @classmethod
    def load(cls):
        if cls.sets is None:
            cls.sets = []
            for first, second in ((440, 880), (880, 440)):
                with tempfile.TemporaryDirectory() as tmp:
                    muxed(tmp, "25/1", [], seconds=6, first_tone=first, second_tone=second)
                    cls.sets.append([p.read_bytes() for p in sorted(Path(tmp).glob("0*.ts"))])
        return cls.sets


def write_window(root, start, ids, variant, discontinuity=False, extra=None):
    """A Live index of the segments `ids`; the bytes of a segment are a function of (variant, id)."""
    sets = Fixture.load()
    root = Path(root)
    for i in ids:
        (root / f"{i:09}.ts").write_bytes(sets[variant(i) if callable(variant) else variant][i % len(sets[0])])
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:2", f"#EXT-X-MEDIA-SEQUENCE:{start}"]
    if discontinuity:
        lines.append("#EXT-X-DISCONTINUITY-SEQUENCE:1")
    for i in ids:
        lines += [f"#EXTINF:2.000,", f"{i:09}.ts"]
    (root / "index.m3u8").write_text("\n".join(lines) + "\n")
    for old in root.glob("0*.ts"):
        if int(old.stem) not in ids:
            old.unlink()


def sequence_of(text):
    found = re.search(r"#EXT-X-MEDIA-SEQUENCE:(\d+)", text)
    return int(found.group(1)) if found else 0


def view(root):
    """What a client sees through the master: {track: (media sequence, [(duration, name)])}; every URI is fetched."""
    master = renditions.serve(root, "master.m3u8")[0].decode()
    epoch = master.strip().splitlines()[-1].split("/")[0]
    out = {}
    for track in TRACKS:
        playlist, seen = renditions.serve(root, f"{epoch}/{track}.m3u8")
        assert seen == epoch
        lines = playlist.decode().splitlines()
        entries = [(lines[i - 1], line.split("/")[-1]) for i, line in enumerate(lines) if line.endswith(".ts")]
        for _, name in entries:
            data, got = renditions.serve(root, f"{epoch}/{track}/{name}")
            assert got == epoch
            renditions.validate(data, track)
        out[track] = (sequence_of(playlist.decode()), entries)
    return epoch, out


def assert_whole(case, root, label=""):
    epoch, seen = view(root)
    case.assertEqual(len({str(v) for v in seen.values()}), 1, f"{label}: the playlists list one window: {seen}")
    case.assertEqual(os.readlink(Path(root) / ".view"), epoch, label)
    for track in TRACKS:  # the root names agree with the epoch
        text = (Path(root) / f"{track}.m3u8").read_text()
        case.assertTrue(all(x.startswith(f"{epoch}/") for x in text.splitlines() if x.endswith(".ts")), label)
    case.assertEqual(sorted(p.name for p in Path(root).iterdir() if p.suffix in (".part", ".tmp") or p.name.startswith(".rend-stage-")), [], label)
    return epoch, seen


def snapshot(root):
    """{epoch-qualified URI: sha256} of everything served by every epoch present."""
    out = {}
    for epoch in sorted(Path(root).glob("ep-*")):
        for folder in TRACKS:
            if (epoch / folder).is_dir():
                for segment in (epoch / folder).iterdir():
                    try:
                        data, _ = renditions.serve(root, f"{epoch.name}/{folder}/{segment.name}")
                    except (FileNotFoundError, renditions.Expired):
                        continue
                    out[f"{epoch.name}/{folder}/{segment.name}"] = hashlib.sha256(data).hexdigest()
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def publish(self, **kwargs):
        return renditions.publish(self.root, names=NAMES, **kwargs)


# ---------------------------------------------------------------------------------------------------------------
# A2
# ---------------------------------------------------------------------------------------------------------------


class ImmutableUris(Base):
    def test_a_reused_name_with_other_bytes_never_changes_the_uri_of_the_epoch(self):
        write_window(self.root, 0, [0, 1], 0)
        self.assertEqual(self.publish(), 2)
        epoch, _ = view(self.root)
        uri = f"{epoch}/a0/000000000.ts"
        original = renditions.serve(self.root, uri)[0]
        write_window(self.root, 1, [1, 2], 0)
        self.assertEqual(self.publish(), 2)
        self.assertEqual(view(self.root)[0], epoch, "normal sliding keeps the epoch")
        with self.assertRaises(FileNotFoundError):
            renditions.serve(self.root, uri)
        # the name comes back with other bytes (restart of the source, tracks reordered)
        write_window(self.root, 3, [0], 1, discontinuity=True)
        self.assertEqual(self.publish(), 2)
        later, _ = view(self.root)
        self.assertNotEqual(later, epoch, "other bytes under a used name start another epoch")
        try:
            self.assertEqual(renditions.serve(self.root, uri)[0], original)
        except (FileNotFoundError, renditions.Expired):
            pass
        self.assertNotEqual(renditions.serve(self.root, f"{later}/a0/000000000.ts")[0], original)

    def test_the_same_bytes_under_a_reused_name_keep_the_epoch(self):
        write_window(self.root, 0, [0, 1], 0)
        self.publish()
        epoch, _ = view(self.root)
        original = renditions.serve(self.root, f"{epoch}/a0/000000000.ts")[0]
        write_window(self.root, 1, [1, 2], 0)
        self.publish()
        write_window(self.root, 3, [0, 1], 0)
        self.assertEqual(self.publish(), 2)
        self.assertEqual(view(self.root)[0], epoch)
        self.assertEqual(renditions.serve(self.root, f"{epoch}/a0/000000000.ts")[0], original)

    def test_a_long_normal_slide_never_starts_another_epoch(self):
        write_window(self.root, 0, [0, 1, 2], lambda i: 0)
        self.publish()
        epoch, _ = view(self.root)
        for start in range(1, 40):
            write_window(self.root, start, list(range(start, start + 3)), 0)
            self.assertEqual(self.publish(), 2)
            self.assertEqual(view(self.root)[0], epoch)
        _, seen = assert_whole(self, self.root)
        self.assertEqual(seen["v"][0], 39)

    def test_an_epoch_that_never_served_a_name_may_take_it_with_any_bytes(self):
        write_window(self.root, 0, [0, 1], 0)
        self.publish()
        epoch, _ = view(self.root)
        write_window(self.root, 2, [2, 3], 1)
        self.publish()
        self.assertEqual(view(self.root)[0], epoch, "new names with other content still slide inside the epoch")

    def test_the_ledger_is_bounded(self):
        write_window(self.root, 0, [0, 1], 0)
        self.publish()
        epoch, _ = view(self.root)
        with unittest.mock.patch.object(renditions, "MAX_LEDGER", 3):
            write_window(self.root, 1, [1, 2], 0)
            self.publish()
            self.assertEqual(view(self.root)[0], epoch)
            write_window(self.root, 2, [2, 3], 0)
            self.publish()
            self.assertNotEqual(view(self.root)[0], epoch, "past the limit the next window starts a new epoch")
        assert_whole(self, self.root)

    def test_a_missing_commit_record_starts_a_new_epoch_instead_of_trusting_the_directory(self):
        write_window(self.root, 0, [0, 1], 0)
        self.publish()
        epoch, _ = view(self.root)
        (self.root / epoch / renditions.WINDOW).unlink()
        write_window(self.root, 1, [1, 2], 0)
        self.assertEqual(self.publish(), 2)
        self.assertNotEqual(view(self.root)[0], epoch)
        assert_whole(self, self.root)


# ---------------------------------------------------------------------------------------------------------------
# B2
# ---------------------------------------------------------------------------------------------------------------


class InterruptedWindow(Base):
    def kill_at(self, target, number, when):
        run = subprocess.run([sys.executable, "-c", KILL.replace('names=["N1", "N2"], grace=0', 'names=["Traka 1", "Traka 2"]'),
                              str(self.root), target, str(number), when],
                             cwd=REPO, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REPO)})
        return run.returncode

    def test_every_interruption_of_a_window_update_is_repaired_by_one_reap(self):
        checked = 0
        for target in ("_replace_text", "_write", "_restore", "_commit"):
            for number in range(1, 40):
                finished = False
                for when in ("before", "after"):
                    label = f"{target} #{number} {when}"
                    with self.subTest(label):
                        self.setUp()
                        try:
                            write_window(self.root, 0, [0, 1], 0)
                            self.assertEqual(self.publish(), 2)
                            old_epoch, old = assert_whole(self, self.root)
                            write_window(self.root, 1, [1, 2], 0)
                            code = self.kill_at(target, number, when)
                            if code != 9:
                                finished = True
                                self.assertEqual(code, 0, label)
                                continue
                            renditions.reap(self.root)  # one reap, no publication
                            epoch, seen = assert_whole(self, self.root, label)
                            self.assertEqual(epoch, old_epoch, label)
                            self.assertIn(seen["v"][0], (0, 1), label)  # the old window or the new one, whole
                            self.assertEqual(seen["a0"][0], seen["v"][0], label)
                            self.assertEqual(self.publish(), 2, label)
                            self.assertEqual(assert_whole(self, self.root, label)[1]["v"][0], 1, label)
                            checked += 1
                        finally:
                            self.tearDown()
                if finished:
                    break
        self.assertGreater(checked, 20, "the update was interrupted in many distinct steps")

    def test_a_stale_commit_record_never_overwrites_a_newer_window(self):
        write_window(self.root, 0, [0, 1], 0)
        self.publish()
        write_window(self.root, 1, [1, 2], 0)
        self.publish()
        write_window(self.root, 2, [2, 3], 0)
        self.publish()
        for _ in range(3):
            renditions.reap(self.root)
        self.assertEqual(assert_whole(self, self.root)[1]["v"][0], 2)

    def test_an_interrupted_update_whose_segments_vanished_withdraws_nothing_it_can_repair(self):
        write_window(self.root, 0, [0, 1], 0)
        self.publish()
        epoch, _ = view(self.root)
        # a crash left the window in a state where the new playlists name segments that are gone: repair keeps the
        # window the commit record describes and removes what it does not list
        (self.root / epoch / "v" / "000000009.ts").write_bytes(b"x")
        renditions.reap(self.root)
        self.assertFalse((self.root / epoch / "v" / "000000009.ts").exists())
        assert_whole(self, self.root)


# ---------------------------------------------------------------------------------------------------------------
# Malformed indexes
# ---------------------------------------------------------------------------------------------------------------


class BadIndex(Base):
    CASES = {
        "a segment twice": lambda s: s + "#EXTINF:2.000,\n000000002.ts\n",
        "zero duration": lambda s: s.replace("#EXTINF:2.000,\n000000001.ts", "#EXTINF:0,\n000000001.ts"),
        "negative duration": lambda s: s.replace("#EXTINF:2.000,\n000000001.ts", "#EXTINF:-2,\n000000001.ts"),
        "garbage duration": lambda s: s.replace("#EXTINF:2.000,\n000000001.ts", "#EXTINF:abc,\n000000001.ts"),
        "nan duration": lambda s: s.replace("#EXTINF:2.000,\n000000001.ts", "#EXTINF:nan,\n000000001.ts"),
        "implausible duration": lambda s: s.replace("#EXTINF:2.000,\n000000001.ts", "#EXTINF:1e400,\n000000001.ts"),
        "garbage target": lambda s: s.replace("TARGETDURATION:2", "TARGETDURATION:x"),
        "target zero": lambda s: s.replace("TARGETDURATION:2", "TARGETDURATION:0"),
        "path traversal": lambda s: s.replace("000000001.ts", "../000000001.ts"),
        "absolute path": lambda s: s.replace("000000001.ts", "/etc/passwd"),
        "a url": lambda s: s.replace("000000001.ts", "http://x/000000001.ts"),
        "a sub directory": lambda s: s.replace("000000001.ts", "a0/000000001.ts"),
        "encryption": lambda s: s.replace("#EXTM3U", '#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="k"'),
        "byte ranges": lambda s: s.replace("#EXTM3U", "#EXTM3U\n#EXT-X-BYTERANGE:10@0"),
    }

    def test_each_malformed_index_is_refused_before_anything_is_published_and_the_release_is_kept(self):
        write_window(self.root, 0, [0, 1], 0)
        self.publish()
        before = {n: (self.root / n).read_bytes() for n in ("master.m3u8", "v.m3u8", "a0.m3u8", "a1.m3u8")}
        epoch = os.readlink(self.root / ".view")
        for label, mutate in self.CASES.items():
            with self.subTest(label):
                write_window(self.root, 1, [1, 2], 0)
                (self.root / "index.m3u8").write_text(mutate((self.root / "index.m3u8").read_text()))
                with self.assertRaises(renditions.SegmentError):
                    self.publish()
                self.assertEqual({n: (self.root / n).read_bytes() for n in before}, before)
                self.assertEqual(os.readlink(self.root / ".view"), epoch)
                assert_whole(self, self.root, label)

    def test_a_symlinked_index_or_segment_is_refused(self):
        write_window(self.root, 0, [0, 1], 0)
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside, True)
        shutil.move(self.root / "index.m3u8", outside / "index.m3u8")
        os.symlink(outside / "index.m3u8", self.root / "index.m3u8")
        with self.assertRaises(renditions.SegmentError):
            self.publish()

    def test_crlf_and_a_missing_media_sequence_are_accepted(self):
        write_window(self.root, 0, [0, 1], 0)
        text = (self.root / "index.m3u8").read_text().replace("#EXT-X-MEDIA-SEQUENCE:0\n", "").replace("\n", "\r\n")
        (self.root / "index.m3u8").write_text(text)
        self.assertEqual(self.publish(), 2)
        assert_whole(self, self.root)


# ---------------------------------------------------------------------------------------------------------------
# R: randomised
# ---------------------------------------------------------------------------------------------------------------


class Randomised(Base):
    def run_seed(self, seed):
        rnd = random.Random(seed)
        trail = []
        seen = {}
        generation = 0
        start = 0
        width = 2
        write_window(self.root, start, list(range(start, start + width)), generation)
        self.assertEqual(self.publish(), 2)

        def check(step):
            now = snapshot(self.root)
            for uri, digest in now.items():
                self.assertEqual(seen.setdefault(uri, digest), digest, f"seed {seed}: {uri} changed bytes after {trail}")
            if (self.root / "master.m3u8").exists():
                assert_whole(self, self.root, f"seed {seed} after {trail}")

        for step in range(24):
            op = rnd.choice(["slide", "slide", "slide", "restart", "reorder", "reap", "reap0", "kill", "corrupt", "withdraw", "reuse"])
            trail.append(op)
            if op == "slide":
                start += rnd.randint(1, 2)
                write_window(self.root, start, list(range(start, start + width)), generation)
                self.assertEqual(self.publish(grace=rnd.choice([0, 30])), 2)
            elif op == "restart":  # the source starts again from zero with other bytes under used names
                generation ^= 1
                start = rnd.randint(0, 1)
                write_window(self.root, start, list(range(start, start + width)), generation, discontinuity=True)
                self.assertEqual(self.publish(), 2)
            elif op == "reorder":  # tracks reordered for the names that stay
                generation ^= 1
                write_window(self.root, start, list(range(start, start + width)), generation)
                self.assertEqual(self.publish(), 2)
            elif op == "reuse":  # an older name comes back with the bytes it had
                start = max(0, start - rnd.randint(1, 2))
                write_window(self.root, start, list(range(start, start + width)), generation)
                self.assertEqual(self.publish(), 2)
            elif op == "reap":
                renditions.reap(self.root)
            elif op == "reap0":
                renditions.reap(self.root, grace=0)
            elif op == "kill":
                start += 1
                write_window(self.root, start, list(range(start, start + width)), generation)
                target = rnd.choice(["_replace_text", "_write", "_swap"])
                number = rnd.randint(1, 8)
                subprocess.run([sys.executable, "-c", KILL.replace('names=["N1", "N2"], grace=0', 'names=["Traka 1", "Traka 2"]'),
                                str(self.root), target, str(number), rnd.choice(["before", "after"])],
                               cwd=REPO, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REPO)})
                renditions.reap(self.root)
            elif op == "corrupt":
                good = (self.root / f"{start:09}.ts").read_bytes()
                (self.root / f"{start:09}.ts").write_bytes(good[:-100])
                with self.assertRaises(renditions.SegmentError):
                    self.publish()
                (self.root / f"{start:09}.ts").write_bytes(good)
            elif op == "withdraw":
                backup = (self.root / "index.m3u8").read_bytes()
                (self.root / "index.m3u8").unlink()
                self.assertEqual(self.publish(), 0)
                self.assertFalse((self.root / "master.m3u8").exists())
                (self.root / "index.m3u8").write_bytes(backup)
                self.assertEqual(self.publish(), 2)
            check(step)
        self.assertEqual(self.publish(), 2)
        renditions.reap(self.root)
        check(-1)

    def test_random_sequences(self):
        for seed in seeds():
            with self.subTest(seed=seed):
                self.setUp()
                try:
                    self.run_seed(seed)
                finally:
                    self.tearDown()


class RandomisedConcurrent(Base):
    def run_seed(self, seed):
        import threading
        rnd = random.Random(seed)
        stop = threading.Event()
        failures, seen = [], {}
        lock = threading.Lock()
        write_window(self.root, 0, [0, 1], 0)
        self.assertEqual(self.publish(), 2)

        def reader():
            while not stop.is_set():
                try:
                    master = renditions.serve(self.root, "master.m3u8")[0].decode()
                    epoch = master.strip().splitlines()[-1].split("/")[0]
                    for track in TRACKS:
                        playlist, _ = renditions.serve(self.root, f"{epoch}/{track}.m3u8")
                        for line in playlist.decode().splitlines():
                            if line.endswith(".ts"):
                                data, _ = renditions.serve(self.root, f"{epoch}/{track}/{line.split('/')[-1]}")
                                digest = hashlib.sha256(data).hexdigest()
                                with lock:
                                    if seen.setdefault((epoch, track, line), digest) != digest:
                                        failures.append(f"{epoch}/{track}/{line} changed bytes")
                except (FileNotFoundError, renditions.Expired):
                    pass
                except Exception as error:  # noqa: BLE001
                    failures.append(repr(error))

        def cleaner():
            local = random.Random(seed + 1)
            while not stop.is_set():
                renditions.reap(self.root, grace=local.choice([0, 0, 30]))

        threads = [threading.Thread(target=reader) for _ in range(3)] + [threading.Thread(target=cleaner)]
        for thread in threads:
            thread.start()
        try:
            generation, start = 0, 0
            for _ in range(14):
                op = rnd.choice(["slide", "slide", "slide", "restart", "reuse"])
                if op == "slide":
                    start += 1
                elif op == "restart":
                    generation ^= 1
                    start = rnd.randint(0, 1)
                else:
                    start = max(0, start - 1)
                write_window(self.root, start, [start, start + 1], generation, discontinuity=op == "restart")
                self.assertEqual(self.publish(grace=rnd.choice([0, 30])), 2)
        finally:
            stop.set()
            for thread in threads:
                thread.join()
        self.assertEqual(failures, [], f"seed {seed}")
        renditions.reap(self.root)
        assert_whole(self, self.root, f"seed {seed}")

    def test_random_concurrency(self):
        for seed in seeds():
            with self.subTest(seed=seed):
                self.setUp()
                try:
                    self.run_seed(seed)
                finally:
                    self.tearDown()


import unittest.mock  # noqa: E402,F401

if __name__ == "__main__":
    unittest.main()
