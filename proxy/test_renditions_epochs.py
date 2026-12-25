"""PROXY-RENDITION-6: regression matrix for the findings of the independent review of PR #47 (1421ed6).

A  a client that follows the URIs of one master stays in one epoch however many requests it makes, across any
   number of publications; after the retention it gets `Expired`, never another release's content
B  `reap` shares the lock with `publish`; retention counts from retirement; the current epoch is never removed;
   an interrupted process (every publication phase) leaves a state that one `reap` or one `publish` repairs
C  every repetition of the PAT and the PMT is validated; a valid repetition is allowed
S  the safe reader refuses everything but the served shapes and never follows a symlink out of the directory
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest import mock

from . import renditions
from .test_renditions_integrity import muxed, ts_packets
from .test_renditions_release import pat_section, pmt_section, psi_packet, rebuilt, tone

REPO = Path(__file__).resolve().parent.parent


def swap(root, first, second, seconds=6):
    for item in Path(root).glob("0*.ts"):
        item.unlink()
    muxed(root, "25/1", [], seconds=seconds, first_tone=first, second_tone=second)


def session(root, track="a0", between=None):
    """What a client does with the URIs of one master: master, then the playlist the master names, then every segment
    the playlist names (resolved against the playlist). `between` runs after each request. Returns (epoch, tones)."""
    master = renditions.serve(root, "master.m3u8")[0].decode()
    uri = next(
        line.split('URI="')[1].split('"')[0] if line.startswith("#EXT-X-MEDIA") else line
        for line in master.splitlines()
        if (line.startswith("#EXT-X-MEDIA") and f'/{track}.m3u8"' in line) or (not line.startswith("#") and line.endswith(f"/{track}.m3u8"))
    )
    if between:
        between()
    playlist, epoch = renditions.serve(root, uri)
    base = uri.rsplit("/", 1)[0]
    tones = []
    for line in playlist.decode().splitlines():
        if line.endswith(".ts"):
            data, seen = renditions.serve(root, f"{base}/{line}")
            assert seen == epoch, (seen, epoch)
            tones.append(data)
            if between:
                between()
    return epoch, tones


def tone_of(data):
    with tempfile.NamedTemporaryFile(suffix=".ts") as handle:
        handle.write(data)
        handle.flush()
        return tone(handle.name)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        muxed(self.root, "25/1", [], seconds=6, first_tone=440, second_tone=880)
        self.assertEqual(renditions.publish(self.root), 2)

    def tearDown(self):
        self.tmp.cleanup()

    def republish(self, first, second, **kwargs):
        swap(self.root, first, second)
        self.assertEqual(renditions.publish(self.root, **kwargs), 2)


# ---------------------------------------------------------------------------------------------------------------
# A: one session, one release
# ---------------------------------------------------------------------------------------------------------------


class SessionConsistency(Base):
    def test_a_session_started_before_a_publication_finishes_on_the_old_release(self):
        epoch, _ = session(self.root)  # warm
        seen = []

        def publish_once(done=[]):  # noqa: B006
            if not done:
                done.append(1)
                self.republish(880, 440)  # the track order is swapped under the reader's feet

        started, tones = session(self.root, between=publish_once)
        self.assertEqual(started, epoch)
        self.assertEqual({round(tone_of(t), -1) // 10 * 10 for t in tones[:1]} | {440}, {440})
        for data in tones:
            self.assertAlmostEqual(tone_of(data), 440, delta=25)
        newer, tones = session(self.root)
        self.assertNotEqual(newer, started)
        for data in tones:
            self.assertAlmostEqual(tone_of(data), 880, delta=25)
        del seen

    def test_a_session_survives_several_publications_inside_the_retention(self):
        first, _ = session(self.root)
        calls = []

        def publish_often():
            if len(calls) < 3:
                calls.append(1)
                self.republish(880 if len(calls) % 2 else 440, 440 if len(calls) % 2 else 880)

        epoch, tones = session(self.root, between=publish_often)
        self.assertEqual(epoch, first)
        for data in tones:
            self.assertAlmostEqual(tone_of(data), 440, delta=25)

    def test_after_the_retention_the_old_epoch_is_expired_and_never_replaced_by_other_content(self):
        epoch, _ = session(self.root)
        self.republish(880, 440, grace=0)
        for relative in (f"{epoch}/a0.m3u8", f"{epoch}/a0/{sorted(p.name for p in self.root.glob('0*.ts'))[0]}"):
            with self.assertRaises(renditions.Expired):
                renditions.serve(self.root, relative)

    def test_the_root_playlists_carry_the_epoch_and_agree_with_the_master(self):
        master = (self.root / "master.m3u8").read_text()
        epoch = os.readlink(self.root / ".view")
        self.assertIn(f'URI="{epoch}/a0.m3u8"', master)
        self.assertIn(f"{epoch}/v.m3u8", master)
        for track in ("v", "a0", "a1"):
            uris = [x for x in (self.root / f"{track}.m3u8").read_text().splitlines() if x.endswith(".ts")]
            self.assertTrue(uris and all(u.startswith(f"{epoch}/{track}/") for u in uris), track)

    def test_many_parallel_sessions_never_mix_releases_while_publications_alternate(self):
        problems, counts = [], []
        stop = threading.Event()

        def reader():
            while not stop.is_set():
                try:
                    epoch, tones = session(self.root)
                    values = {round(tone_of(t) / 100) for t in tones}
                    counts.append(len(values))
                    if len(values) != 1:
                        problems.append(("mixed", epoch, values))
                except renditions.Expired:
                    problems.append("expired inside the retention")
                except Exception as error:  # noqa: BLE001
                    problems.append(repr(error))

        threads = [threading.Thread(target=reader) for _ in range(4)]
        for thread in threads:
            thread.start()
        try:
            for n in range(4):
                self.republish(*((880, 440) if n % 2 == 0 else (440, 880)))
        finally:
            stop.set()
            for thread in threads:
                thread.join()
        self.assertEqual(problems, [])
        self.assertTrue(counts)

    def test_a_growing_session_keeps_the_epoch_and_never_changes_a_published_uri(self):
        epoch = os.readlink(self.root / ".view")
        names = sorted(p.name for p in self.root.glob("0*.ts"))
        before = {n: renditions.serve(self.root, f"a0/{n}")[0] for n in names}
        index = (self.root / "index.m3u8").read_text().splitlines()
        shorter = []
        for line in index:
            if line == names[-1]:
                shorter.pop()  # its EXTINF
                continue
            if line != "#EXT-X-ENDLIST":
                shorter.append(line)
        (self.root / "index.m3u8").write_text("\n".join(shorter) + "\n")
        self.assertEqual(renditions.publish(self.root), 2)  # the window before the last segment existed
        (self.root / "index.m3u8").write_text("\n".join(index) + "\n")
        self.assertEqual(renditions.publish(self.root), 2)  # the window grows back
        self.assertEqual(os.readlink(self.root / ".view"), epoch)
        for name in names:
            self.assertEqual(renditions.serve(self.root, f"a0/{name}")[0], before[name])

    def test_a_segment_that_left_the_window_leaves_with_it_and_the_rest_keeps_its_bytes(self):
        names = sorted(p.name for p in self.root.glob("0*.ts"))
        kept = {n: renditions.serve(self.root, f"a0/{n}")[0] for n in names[1:]}
        index = (self.root / "index.m3u8").read_text().splitlines()
        out = []
        for line in index:
            if line == names[0]:
                out.pop()
                continue
            out.append(line)
        (self.root / "index.m3u8").write_text("\n".join(out) + "\n")
        epoch = os.readlink(self.root / ".view")
        self.assertEqual(renditions.publish(self.root), 2)
        self.assertEqual(os.readlink(self.root / ".view"), epoch)
        with self.assertRaises(FileNotFoundError):
            renditions.serve(self.root, f"a0/{names[0]}")
        for name, data in kept.items():
            self.assertEqual(renditions.serve(self.root, f"a0/{name}")[0], data)


# ---------------------------------------------------------------------------------------------------------------
# B: retention and concurrency of cleanup and publication
# ---------------------------------------------------------------------------------------------------------------


class Retention(Base):
    def epochs(self):
        return sorted(p.name for p in self.root.glob("ep-*"))

    def test_the_retention_counts_from_the_retirement_not_from_the_creation(self):
        old = self.epochs()[0]
        now = time.time_ns()
        with mock.patch.object(renditions.time, "time_ns", return_value=now + 31_000_000_000):
            self.republish(880, 440, grace=30)  # the old epoch is 31 s old but retired just now
            self.assertIn(old, self.epochs())
        with mock.patch.object(renditions.time, "time_ns", return_value=now + 31_000_000_000 + 29_000_000_000):
            renditions.reap(self.root, grace=30)
            self.assertIn(old, self.epochs())
        with mock.patch.object(renditions.time, "time_ns", return_value=now + 31_000_000_000 + 31_000_000_000):
            renditions.reap(self.root, grace=30)
            self.assertNotIn(old, self.epochs())

    def test_the_retention_after_a_withdrawal_counts_from_the_withdrawal(self):
        old = self.epochs()[0]
        now = time.time_ns()
        (self.root / "index.m3u8").unlink()
        with mock.patch.object(renditions.time, "time_ns", return_value=now + 100_000_000_000):
            self.assertEqual(renditions.publish(self.root, grace=30), 0)
            self.assertIn(old, self.epochs(), "an hour-old epoch is retired now and kept for the retention")
            with self.assertRaises(FileNotFoundError):
                renditions.serve(self.root, "master.m3u8")
        with mock.patch.object(renditions.time, "time_ns", return_value=now + 131_000_000_000):
            renditions.reap(self.root, grace=30)
        self.assertEqual(self.epochs(), [])

    def test_reap_never_removes_the_current_epoch(self):
        for _ in range(3):
            renditions.reap(self.root, grace=0)
        self.assertEqual(len(self.epochs()), 1)
        self.assertEqual(os.readlink(self.root / ".view"), self.epochs()[0])
        self.assertEqual(session(self.root)[0], self.epochs()[0])

    def test_a_cleaner_paused_in_the_middle_cannot_delete_what_a_publication_installs(self):
        old = os.readlink(self.root / ".view")
        paused, resume = threading.Event(), threading.Event()
        cleaner = []
        real = renditions._current

        def snapshot(root):
            result = real(root)
            if threading.get_ident() in cleaner:
                paused.set()
                self.assertTrue(resume.wait(10))
            return result

        def clean():
            cleaner.append(threading.get_ident())
            renditions.reap(self.root, grace=0)

        swap(self.root, 880, 440)
        with mock.patch.object(renditions, "_current", snapshot):
            thread = threading.Thread(target=clean)
            thread.start()
            self.assertTrue(paused.wait(5))
            result = []
            publisher = threading.Thread(target=lambda: result.append(renditions.publish(self.root, names=["A", "B"])))
            publisher.start()
            time.sleep(0.5)
            self.assertTrue(publisher.is_alive(), "the publication waits for the cleaner")
            resume.set()
            thread.join()
            publisher.join()
        self.assertEqual(result, [2])
        current = os.readlink(self.root / ".view")
        self.assertNotEqual(current, old)
        self.assertTrue((self.root / current).is_dir())
        self.assertTrue((self.root / old).is_dir(), "the previous epoch keeps its whole retention")
        self.assertEqual(session(self.root)[0], current)

    def test_publications_and_cleaners_running_together_never_lose_the_published_view(self):
        problems = []
        stop = threading.Event()

        def cleaner():
            while not stop.is_set():
                renditions.reap(self.root, grace=0)

        def watcher():
            while not stop.is_set():
                try:
                    epoch, tones = session(self.root)
                    if not tones:
                        problems.append("empty")
                except renditions.Expired:
                    pass  # grace 0 is allowed to expire an old epoch; a master read later must work
                except Exception as error:  # noqa: BLE001
                    problems.append(repr(error))

        threads = [threading.Thread(target=cleaner) for _ in range(2)] + [threading.Thread(target=watcher)]
        for thread in threads:
            thread.start()
        try:
            for n in range(4):
                self.republish(*((880, 440) if n % 2 == 0 else (440, 880)), grace=0)
        finally:
            stop.set()
            for thread in threads:
                thread.join()
        self.assertEqual(problems, [])
        self.assertTrue((self.root / ".view").resolve().is_dir())
        self.assertTrue((self.root / "master.m3u8").is_file())
        self.assertEqual(len(self.epochs()), 1)

    def test_two_publishers_are_serialised_and_leave_one_consistent_release(self):
        results = []

        def publisher(names):
            results.append(renditions.publish(self.root, names=names))

        threads = [threading.Thread(target=publisher, args=(["A", "B"],)), threading.Thread(target=publisher, args=(["C", "D"],))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(results, [2, 2])
        master = (self.root / "master.m3u8").read_text()
        epoch = os.readlink(self.root / ".view")
        self.assertIn(f"{epoch}/v.m3u8", master)
        self.assertEqual(session(self.root)[0], epoch)


# ---------------------------------------------------------------------------------------------------------------
# B: an interrupted process, in every phase
# ---------------------------------------------------------------------------------------------------------------

KILL = textwrap.dedent(
    """
    import os, sys
    from pathlib import Path
    from proxy import renditions
    root, target, number, when = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
    real = getattr(renditions, target)
    calls = [0]
    def hook(*args, **kwargs):
        calls[0] += 1
        if calls[0] == number and when == "before":
            os._exit(9)
        result = real(*args, **kwargs)
        if calls[0] == number and when == "after":
            os._exit(9)
        return result
    setattr(renditions, target, hook)
    renditions.publish(root, names=["N1", "N2"], grace=0)
    sys.exit(0)
    """
)


class Interrupted(Base):
    def killed(self, target, number, when):
        swap(self.root, 880, 440)
        run = subprocess.run([sys.executable, "-c", KILL, str(self.root), target, str(number), when], cwd=REPO,
                             capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REPO)})
        return run.returncode

    def assert_consistent(self, label):
        """After recovery every public name belongs to one epoch and a whole session works."""
        epoch = os.readlink(self.root / ".view")
        master = (self.root / "master.m3u8").read_text()
        self.assertIn(f"{epoch}/v.m3u8", master, label)
        for track in ("v", "a0", "a1"):
            text = (self.root / f"{track}.m3u8").read_text()
            self.assertTrue(all(x.startswith(f"{epoch}/") for x in text.splitlines() if x.endswith(".ts")), label)
        self.assertEqual(session(self.root)[0], epoch, label)
        stray = [p.name for p in self.root.iterdir() if p.name.startswith(".rend-stage-") or p.suffix in (".part", ".tmp")]
        self.assertEqual(stray, [], label)

    def test_a_process_killed_in_any_phase_leaves_a_state_one_reap_repairs(self):
        phases = [("_write", n, w) for n in (1, 5, 9) for w in ("before", "after")]
        phases += [("_swap", 1, "before"), ("_swap", 1, "after")]
        phases += [("_replace_text", n, w) for n in (1, 2, 3, 4) for w in ("before", "after")]
        phases += [("derive", 3, "before"), ("validate", 3, "before")]
        for target, number, when in phases:
            label = f"{target} #{number} {when}"
            with self.subTest(label):
                self.setUp()
                try:
                    code = self.killed(target, number, when)
                    self.assertEqual(code, 9, f"{label}: the process was killed")
                    renditions.reap(self.root, grace=0)
                    self.assert_consistent(label)
                    self.assertEqual(renditions.publish(self.root, names=["P", "Q"], grace=0), 2, label)
                    self.assert_consistent(label)
                    self.assertEqual(len(list(self.root.glob("ep-*"))), 1, label)
                finally:
                    self.tearDown()

    def test_leftovers_of_a_dead_process_are_removed_and_an_epoch_that_was_never_committed_goes_with_them(self):
        (self.root / ".rend-stage-1-99999").mkdir()
        (self.root / ".rend-stage-1-99999" / "x.part").write_bytes(b"x")
        (self.root / ".rend-view-99999.tmp").symlink_to("ep-1-1")
        (self.root / ".rend-orphan.m3u8.abc.part").write_bytes(b"x")
        orphan = self.root / "ep-1-99999"
        shutil.copytree(self.root / os.readlink(self.root / ".view"), orphan)
        with self.assertRaises(FileNotFoundError):  # never current: not readable by its URI before the clean-up either
            renditions.serve(self.root, "ep-1-99999/v.m3u8")
        renditions.reap(self.root)  # an epoch that never was current was never served: no retention
        self.assertFalse((self.root / ".rend-stage-1-99999").exists())
        self.assertFalse(os.path.lexists(self.root / ".rend-view-99999.tmp"))
        self.assertFalse((self.root / ".rend-orphan.m3u8.abc.part").exists())
        self.assertFalse(orphan.exists())
        self.assertEqual(len(list(self.root.glob("ep-*"))), 1)


# ---------------------------------------------------------------------------------------------------------------
# C: every repetition of the PAT and the PMT
# ---------------------------------------------------------------------------------------------------------------


def repeat(data, pid, where, how):
    """`data` with one more PSI packet of `pid` at the first/middle/last position, taken from the existing one."""
    packets = ts_packets(data)
    indexes = [i for i, p in enumerate(packets) if ((p[1] & 0x1F) << 8 | p[2]) == pid]
    source = bytearray(packets[indexes[0]])
    section_length = ((source[6] & 0x0F) << 8) | source[7]
    end = 5 + 3 + section_length
    if how == "bad-crc":
        source[end - 1] ^= 0xFF
    elif how == "other-program":
        source = bytearray(psi_packet(pid, pat_section([(1, 4096), (2, 4200)]), source[3] & 15))
    elif how == "other-streams":
        source = bytearray(psi_packet(pid, pmt_section(1, 256, [(0x1B, 256), (0x0F, 257)]), source[3] & 15))
    source[3] = (source[3] & 0xF0) | ((packets[indexes[0]][3] + 1) & 15)
    position = {"first": indexes[0] + 1, "middle": len(packets) // 2, "last": len(packets)}[where]
    return b"".join(packets[:position] + [bytes(source)] + packets[position:])


class EveryRepetition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        muxed(cls.root, "25/1", [], seconds=6)
        cls.names = sorted(p.name for p in cls.root.glob("0*.ts"))
        cls.data = (cls.root / cls.names[0]).read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_parse_refuses_a_bad_repetition_at_any_position_of_either_table(self):
        for pid, kind in ((0, "PAT"), (4096, "PMT")):
            for where in ("first", "middle", "last"):
                for how in ("bad-crc",):
                    with self.subTest(kind=kind, where=where, how=how):
                        with self.assertRaises(renditions.SegmentError):
                            renditions.parse(repeat(self.data, pid, where, how))

    def test_parse_refuses_a_valid_repetition_that_disagrees(self):
        for pid, how in ((0, "other-program"), (4096, "other-streams")):
            for where in ("first", "last"):
                with self.subTest(pid=pid, where=where):
                    with self.assertRaises(renditions.SegmentError):
                        renditions.parse(repeat(self.data, pid, where, how))

    def test_a_valid_repetition_is_allowed_and_derives(self):
        for pid in (0, 4096):
            for where in ("first", "middle", "last"):
                with self.subTest(pid=pid, where=where):
                    data = repeat(self.data, pid, where, "same")
                    renditions.parse(data)
                    renditions.validate(renditions.derive(data, "a1"), "a1")

    def test_publish_refuses_every_bad_repetition_and_keeps_the_previous_release(self):
        for pid in (0, 4096):
            for where in ("first", "middle", "last"):
                with self.subTest(pid=pid, where=where), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    for item in [*self.root.glob("0*.ts"), self.root / "index.m3u8"]:
                        shutil.copy(item, root)
                    self.assertEqual(renditions.publish(root), 2)
                    before = [(p.name, p.read_bytes()) for p in sorted(root.glob("*.m3u8"))]
                    epoch = os.readlink(root / ".view")
                    (root / self.names[1]).write_bytes(repeat(self.data, pid, where, "bad-crc"))
                    with self.assertRaises(renditions.SegmentError):
                        renditions.publish(root)
                    self.assertEqual(os.readlink(root / ".view"), epoch)
                    self.assertEqual([(p.name, p.read_bytes()) for p in sorted(root.glob("*.m3u8"))], before)

    def test_inconsistent_program_structure_is_refused(self):
        cases = {
            "PMT names another program": rebuilt(self.data, pmt=pmt_section(2, 256, [(0x1B, 256), (0x0F, 257), (0x0F, 258)])),
            "PCR PID outside the streams": rebuilt(self.data, pmt=pmt_section(1, 300, [(0x1B, 256), (0x0F, 257), (0x0F, 258)])),
            "PAT without a program": rebuilt(self.data, pat=pat_section([])),
        }
        for label, data in cases.items():
            with self.subTest(label), self.assertRaises(renditions.SegmentError):
                renditions.parse(data)


# ---------------------------------------------------------------------------------------------------------------
# S: the safe reader
# ---------------------------------------------------------------------------------------------------------------


class SafeReader(Base):
    def test_only_the_served_shapes_exist(self):
        name = sorted(p.name for p in self.root.glob("0*.ts"))[0]
        for relative in ("index.m3u8", name, "../x", "a0/../index.m3u8", "/etc/passwd", ".view/master.m3u8", "ep-1-1/../index.m3u8",
                         "a0/", "a0/x.ts", "a9/" + name + "/", "master.m3u8/", "", ".", ".renditions.lock"):
            with self.subTest(relative), self.assertRaises(FileNotFoundError):
                renditions.serve(self.root, relative)

    def test_a_symlink_inside_the_directory_cannot_lead_out_of_it(self):
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / "secret.m3u8").write_text("secret")
        (outside / "000000000.ts").write_bytes(b"secret")
        epoch = os.readlink(self.root / ".view")
        # a symlinked epoch, a symlinked track folder, a symlinked segment, a symlinked playlist, a hijacked pointer
        shutil.move(self.root / epoch / "a0", outside / "a0")
        os.symlink(outside / "a0", self.root / epoch / "a0")
        with self.assertRaises(FileNotFoundError):
            renditions.serve(self.root, f"{epoch}/a0/000000000.ts")
        # playlists and masters come from the committed record, never from a (hijackable) mirror file
        committed = renditions.serve(self.root, f"{epoch}/v.m3u8")[0]
        (self.root / epoch / "v.m3u8").unlink()
        os.symlink(outside / "secret.m3u8", self.root / epoch / "v.m3u8")
        self.assertEqual(renditions.serve(self.root, f"{epoch}/v.m3u8")[0], committed)
        committed_master = renditions.serve(self.root, "master.m3u8")[0]
        (self.root / "master.m3u8").unlink()
        os.symlink(outside / "secret.m3u8", self.root / "master.m3u8")
        self.assertEqual(renditions.serve(self.root, "master.m3u8")[0], committed_master)
        self.assertNotIn(b"secret", committed + committed_master)
        (self.root / ".view").unlink()
        os.symlink(outside, self.root / ".view")
        with self.assertRaises(FileNotFoundError):
            renditions.serve(self.root, "a0/000000000.ts")
        (self.root / ".view").unlink()
        os.symlink("../" + outside.name, self.root / ".view")
        with self.assertRaises(FileNotFoundError):
            renditions.serve(self.root, "a0/000000000.ts")
        shutil.rmtree(self.root / epoch)
        os.symlink(outside, self.root / epoch)
        with self.assertRaises(FileNotFoundError):
            renditions.serve(self.root, f"{epoch}/v.m3u8")

    def test_a_directory_or_a_special_file_is_not_served(self):
        epoch = os.readlink(self.root / ".view")
        os.mkfifo(self.root / epoch / "a0" / "000000099.ts")
        with self.assertRaises(FileNotFoundError):
            renditions.serve(self.root, f"{epoch}/a0/000000099.ts")

    def test_a_published_name_that_was_a_real_directory_is_replaced_by_a_link(self):
        (self.root / "a0").unlink()
        (self.root / "a0").mkdir()
        (self.root / "a0" / "stale.ts").write_bytes(b"x")
        self.republish(440, 880)
        self.assertTrue((self.root / "a0").is_symlink())
        self.assertEqual(session(self.root)[0], os.readlink(self.root / ".view"))

    def test_the_source_is_never_followed_through_a_symlink(self):
        name = sorted(p.name for p in self.root.glob("0*.ts"))[1]
        data = (self.root / name).read_bytes()
        (self.root / name).unlink()
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / "x.ts").write_bytes(data)
        os.symlink(outside / "x.ts", self.root / name)
        with self.assertRaises(renditions.SegmentError):
            renditions.publish(self.root)


# ---------------------------------------------------------------------------------------------------------------
# Limits and unusual inputs
# ---------------------------------------------------------------------------------------------------------------


class Limits(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        muxed(self.root, "25/1", [], seconds=6)

    def tearDown(self):
        self.tmp.cleanup()

    def test_an_oversized_index_or_segment_or_window_is_refused(self):
        with mock.patch.object(renditions, "MAX_INDEX_BYTES", 10):
            with self.assertRaises(renditions.SegmentError):
                renditions.publish(self.root)
        with mock.patch.object(renditions, "MAX_SEGMENT_BYTES", 100):
            with self.assertRaises(renditions.SegmentError):
                renditions.publish(self.root)
        with mock.patch.object(renditions, "MAX_SEGMENTS", 1):
            with self.assertRaises(renditions.SegmentError):
                renditions.publish(self.root)
        self.assertFalse((self.root / "master.m3u8").exists())

    def test_empty_truncated_and_foreign_inputs_are_refused_and_nothing_is_published(self):
        names = sorted(p.name for p in self.root.glob("0*.ts"))
        good = (self.root / names[0]).read_bytes()
        for label, data in (("empty", b""), ("truncated", good[:-100]), ("garbage", b"\x00" * 188), ("one packet", good[:188])):
            with self.subTest(label):
                (self.root / names[0]).write_bytes(data)
                with self.assertRaises(renditions.SegmentError):
                    renditions.publish(self.root)
                self.assertFalse((self.root / ".view").exists())
                self.assertFalse((self.root / "master.m3u8").exists())
                self.assertEqual([p.name for p in self.root.glob(".stage-*")], [])
        (self.root / names[0]).write_bytes(good)
        self.assertEqual(renditions.publish(self.root), 2)

    def test_the_cache_is_bounded_and_survives_truncation(self):
        data = sorted(self.root.glob("0*.ts"))[0].read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            cache = renditions.SegmentCache(tmp, max_bytes=len(data) // 2)
            first = cache.get(data, "a0")
            cache.get(data, "a1")
            self.assertLessEqual(len(list(Path(tmp).glob("*.ts"))), 1)
            cache = renditions.SegmentCache(tmp)
            kept = next(Path(tmp).glob("*.ts"))
            kept.write_bytes(kept.read_bytes()[:-188])
            self.assertEqual(cache.get(data, "a1"), renditions.derive(data, "a1"))
            self.assertEqual(first, renditions.derive(data, "a0"))


if __name__ == "__main__":
    unittest.main()
