"""PROXY-RENDITION-11: the commit point of a publication and the recovery of an epoch.

N1  the commit record `.window` is validated strictly (version, identity, checksum, one whole window, ledger); an
    empty, altered, stale or incomplete record or ledger never allows a used URI to get other bytes
N2  a failure in any step before the commit, with or without a failing undo, restores every file byte for byte and
    leaves the committed record untouched (late binding of the saved bytes)
N3  a withdrawal that was recorded is finished by recovery, never undone: the master does not come back
N4  an I/O error in recovery is a `RecoveryError`; nothing uncommitted is served meanwhile; the next call repairs
N5  `serve` shows only committed content: not segments added by a publication that has not committed or that failed,
    not half-replaced playlists; an answered URI never answers with other bytes
N6  recovery and cleanup touch only what this module created (`.rend-` names), never the Proxy's own temporary files
"""

import errno
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from unittest import mock

from . import renditions
from .test_renditions_epochs import REPO
from .test_renditions_live import NAMES, Base, assert_whole, view, write_window


def window_path(root):
    return Path(root) / os.readlink(Path(root) / ".view") / ".window"


def epoch_of(root):
    return os.readlink(Path(root) / ".view")


def files_of(root):
    """Every regular file and symlink target of the session directory and of the current epoch, as bytes."""
    root = Path(root)
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            out[str(path.relative_to(root))] = ("link", os.readlink(path))
        elif path.is_file():
            out[str(path.relative_to(root))] = path.read_bytes()
    return out


class Published(Base):
    """A Live epoch with the windows [0,1] -> [1,2] -> [2,3] already published inside it."""

    def setUp(self):
        super().setUp()
        write_window(self.root, 0, [0, 1], 0)
        self.assertEqual(self.publish(), 2)
        self.epoch = epoch_of(self.root)

    def slide(self, start, variant=0, **kwargs):
        write_window(self.root, start, [start, start + 1], variant)
        return self.publish(**kwargs)


# ---------------------------------------------------------------------------------------------------------------
# N1
# ---------------------------------------------------------------------------------------------------------------


def rewrite(path, change):
    record = json.loads(Path(path).read_text())
    change(record)
    body = {k: v for k, v in record.items() if k != "sha256"}
    record["sha256"] = renditions._sha(renditions._canonical(body))
    Path(path).write_text(renditions._canonical(record))


class RecordIntegrity(Published):
    def damage_cases(self):
        """label -> function(root) that damages the commit record or its ledger of the current epoch."""
        def window(root):
            return window_path(root)

        def ledger(root):
            return window(root).parent / json.loads(window(root).read_text())["ledger"]["file"]

        def other_window(root):  # a record that is valid in itself but belongs to another epoch
            clone = window(root).parent.with_name("ep-1-1")
            shutil.copytree(window(root).parent, clone)
            window(root).write_bytes((clone / ".window").read_bytes())

        return {
            "empty record": lambda r: window(r).write_bytes(b""),
            "not json": lambda r: window(r).write_bytes(b"{not json"),
            "wrong checksum": lambda r: window(r).write_text(window(r).read_text().replace('"seq":2', '"seq":3')),
            "unknown version": lambda r: rewrite(window(r), lambda x: x.update(version=2)),
            "missing field": lambda r: rewrite(window(r), lambda x: x.pop("meta")),
            "extra field": lambda r: rewrite(window(r), lambda x: x.update(extra=1)),
            "another epoch's record": other_window,
            "playlists of different windows": lambda r: rewrite(
                window(r), lambda x: x["files"].update({"a0.m3u8": x["files"]["a0.m3u8"].replace("000000001", "000000007")})
            ),
            "master of another epoch": lambda r: rewrite(
                window(r), lambda x: x["files"].update({"master.m3u8": x["files"]["master.m3u8"].replace("ep-", "ep-9")})
            ),
            "bad ledger hash": lambda r: rewrite(window(r), lambda x: x["ledger"].update(sha256="0" * 64)),
            "ledger deleted": lambda r: ledger(r).unlink(),
            "ledger emptied": lambda r: ledger(r).write_bytes(b"{}"),
            "ledger altered": lambda r: ledger(r).write_text(ledger(r).read_text().replace("0", "1", 3)),
            "ledger names not hex": lambda r: ledger(r).write_text(json.dumps({"000000001.ts": "zz"})),
        }

    def test_a_damaged_record_or_ledger_never_lets_a_used_uri_get_other_bytes(self):
        for label, damage in self.damage_cases().items():
            with self.subTest(label):
                self.tearDown()
                self.setUp()
                self.slide(1)
                self.slide(2)
                uri = f"{self.epoch}/a0/000000002.ts"
                original = renditions.serve(self.root, uri)[0]
                damage(self.root)
                # the name 2 comes back with other bytes (and the epoch's evidence is damaged)
                write_window(self.root, 2, [2, 3], 1)
                try:
                    self.publish()
                except (renditions.SegmentError, renditions.RecoveryError):
                    pass
                for _ in range(2):
                    try:
                        self.assertEqual(renditions.serve(self.root, uri)[0], original, label)
                    except (FileNotFoundError, renditions.Expired):
                        pass
                if (self.root / ".view").exists():
                    assert_whole(self, self.root, label)

    def test_a_stale_record_is_refused_even_with_its_own_ledger(self):
        old_window = window_path(self.root).read_bytes()
        old_ledger = (window_path(self.root).parent / json.loads(old_window)["ledger"]["file"]).read_bytes()
        old_name = json.loads(old_window)["ledger"]["file"]
        self.slide(1)
        self.slide(2)
        epoch = self.epoch
        uri = f"{epoch}/a0/000000002.ts"
        original = renditions.serve(self.root, uri)[0]
        # a backup restore: the first record and its ledger come back, the epoch directory is otherwise current
        window_path(self.root).write_bytes(old_window)
        (window_path(self.root).parent / old_name).write_bytes(old_ledger)
        with self.assertRaises(FileNotFoundError):
            renditions.serve(self.root, uri)  # the stale evidence is not trusted
        write_window(self.root, 2, [2, 3], 1)
        self.assertEqual(self.publish(), 2)
        later = epoch_of(self.root)
        self.assertNotEqual(later, epoch, "no publication continues inside an epoch whose history is not confirmed")
        self.assertNotEqual(renditions.serve(self.root, f"{later}/a0/000000002.ts")[0], original)
        assert_whole(self, self.root)

    def test_recovery_withdraws_a_view_whose_record_is_invalid_instead_of_mirroring_it(self):
        window_path(self.root).write_bytes(b"{}")
        renditions.reap(self.root)
        self.assertFalse((self.root / "master.m3u8").exists())
        self.assertFalse((self.root / ".view").exists())
        with self.assertRaises(FileNotFoundError):
            renditions.serve(self.root, "master.m3u8")
        self.assertEqual(self.publish(), 2)
        assert_whole(self, self.root)

    def test_repair_never_uses_an_unvalidated_record(self):
        before = files_of(self.root)
        with mock.patch.object(renditions, "_valid_body", return_value=False):
            hit = renditions._committed(self.root)
        self.assertIsNone(hit)
        self.assertEqual(files_of(self.root), before)


# ---------------------------------------------------------------------------------------------------------------
# N2
# ---------------------------------------------------------------------------------------------------------------


class FailureBeforeCommit(Published):
    def test_every_failure_before_the_commit_restores_every_file_byte_for_byte(self):
        window = window_path(self.root).read_bytes()
        calls = 0
        # count the mirror writes of one in-place publication
        write_window(self.root, 1, [1, 2], 0)
        real = renditions._replace_text

        def counting(path, text):
            nonlocal calls
            calls += 1
            real(path, text)

        with mock.patch.object(renditions, "_replace_text", counting):
            self.assertEqual(self.publish(), 2)
        self.assertGreaterEqual(calls, 4)
        self.tearDown()
        self.setUp()
        for undo_fails in (False, True):
            for n in range(1, calls + 1):
                with self.subTest(failing_write=n, undo_fails=undo_fails):
                    self.tearDown()
                    self.setUp()
                    window = window_path(self.root).read_bytes()
                    before = files_of(self.root)
                    write_window(self.root, 1, [1, 2], 0)
                    index = (self.root / "index.m3u8").read_bytes()
                    segments = {p.name: p.read_bytes() for p in self.root.glob("0*.ts")}
                    seen = 0

                    def failing(path, text, real=real):
                        nonlocal seen
                        seen += 1
                        if seen == n:
                            raise OSError(errno.EIO, "boom")
                        real(path, text)

                    patches = [mock.patch.object(renditions, "_replace_text", failing)]
                    if undo_fails:
                        patches.append(mock.patch.object(renditions, "_restore", side_effect=OSError(errno.EIO, "undo")))
                    with patches[0]:
                        if undo_fails:
                            with patches[1]:
                                with self.assertRaises(OSError):
                                    self.publish()
                        else:
                            with self.assertRaises(OSError):
                                self.publish()
                    self.assertEqual(window_path_withdrawn(self.root, self.epoch).read_bytes(), window)
                    if not undo_fails:
                        after = {k: v for k, v in files_of(self.root).items() if not k.startswith("0") and k != "index.m3u8"}
                        expected = {k: v for k, v in before.items() if not k.startswith("0") and k != "index.m3u8"}
                        self.assertEqual({k: v for k, v in after.items() if "/.rend-" not in k}, expected)
                    self.assertEqual((self.root / "index.m3u8").read_bytes(), index)
                    self.assertEqual({p.name: p.read_bytes() for p in self.root.glob("0*.ts")}, segments)
                    # whatever the failure was, the next publication succeeds and the old URIs never change
                    self.assertEqual(self.publish(), 2)
                    assert_whole(self, self.root)

    def test_a_failing_commit_leaves_the_old_record_byte_for_byte(self):
        window = window_path(self.root).read_bytes()
        write_window(self.root, 1, [1, 2], 0)
        with mock.patch.object(renditions, "_commit", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaises(OSError):
                self.publish()
        self.assertEqual(window_path(self.root).read_bytes(), window)
        self.assertEqual(sorted(p.name for p in (window_path(self.root).parent).glob(".ledger-*")), [json.loads(window)["ledger"]["file"]])
        assert_whole(self, self.root)

    def test_a_read_error_is_an_error_not_an_absent_file(self):
        write_window(self.root, 1, [1, 2], 0)
        window = window_path(self.root).read_bytes()
        real = renditions._read_bytes

        def broken(path):
            if Path(path).name == "master.m3u8":
                raise OSError(errno.EIO, "read")
            return real(path)

        with mock.patch.object(renditions, "_read_bytes", broken):
            with self.assertRaises((OSError, renditions.RecoveryError)):
                self.publish()
        self.assertEqual(window_path(self.root).read_bytes(), window)
        self.assertEqual(self.publish(), 2)


def window_path_withdrawn(root, epoch):
    return Path(root) / epoch / ".window"


# ---------------------------------------------------------------------------------------------------------------
# N3
# ---------------------------------------------------------------------------------------------------------------

KILL_WITHDRAW = textwrap.dedent(
    """
    import os, sys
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
    renditions.withdraw(root)
    """
)


class Withdrawal(Published):
    def kill(self, target, number, when):
        run = subprocess.run([sys.executable, "-c", KILL_WITHDRAW, str(self.root), target, str(number), when], cwd=REPO,
                             capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REPO)})
        return run.returncode

    def test_an_interrupted_withdrawal_is_finished_and_the_master_never_comes_back(self):
        reached = 0
        for target in ("_commit", "_remove_entry", "_retire", "_fsync_dir"):
            for number in range(1, 14):
                done = False
                for when in ("before", "after"):
                    label = f"{target} #{number} {when}"
                    with self.subTest(label):
                        self.tearDown()
                        self.setUp()
                        uri = f"{self.epoch}/a0/000000000.ts"
                        original = renditions.serve(self.root, uri)[0]
                        code = self.kill(target, number, when)
                        if code != 9:
                            done = True
                            continue
                        reached += 1
                        # the intent was recorded, or nothing was done: either way no mirror of the view is served
                        marker = (self.root / renditions.WITHDRAWING).exists()
                        if not (self.root / "master.m3u8").exists():
                            self.assertTrue(
                                marker or not (self.root / ".view").exists(),
                                f"{label}: the master is gone but the withdrawal was neither recorded nor complete",
                            )
                        if marker:
                            with self.assertRaises(FileNotFoundError):
                                renditions.serve(self.root, "master.m3u8")
                        renditions.reap(self.root)
                        if marker or not (self.root / "master.m3u8").exists():
                            self.assertFalse((self.root / "master.m3u8").exists(), label)
                            self.assertFalse((self.root / ".view").exists(), label)
                            self.assertFalse((self.root / renditions.WITHDRAWING).exists(), label)
                            with self.assertRaises(FileNotFoundError):
                                renditions.serve(self.root, "master.m3u8")
                            try:  # an existing client keeps its retention
                                self.assertEqual(renditions.serve(self.root, uri)[0], original)
                            except renditions.Expired:
                                self.fail(f"{label}: the epoch was removed before its retention")
                        else:  # killed before the intent: the view is whole and published
                            assert_whole(self, self.root, label)
                        self.assertEqual(self.publish(), 2)
                        assert_whole(self, self.root, label)
                if done:
                    break
        self.assertGreater(reached, 8)

    def test_a_withdrawal_in_progress_is_not_mirrored_back_by_a_repair_or_a_publication_that_fails(self):
        marker = {"epoch": self.epoch, "at": 1}
        (self.root / renditions.WITHDRAWING).write_text(json.dumps(marker))
        renditions.reap(self.root)
        self.assertFalse((self.root / "master.m3u8").exists())
        self.assertFalse((self.root / ".view").exists())
        (self.root / "index.m3u8").unlink()
        self.assertEqual(self.publish(), 0)
        self.assertFalse((self.root / "master.m3u8").exists())

    def test_the_retention_of_a_withdrawn_epoch_counts_from_the_recorded_withdrawal(self):
        (self.root / renditions.WITHDRAWING).write_text(json.dumps({"epoch": self.epoch, "at": 10**18}))
        with mock.patch.object(renditions.time, "time_ns", return_value=10**18 + 5_000_000_000):
            renditions.reap(self.root, grace=30)
            self.assertTrue((self.root / self.epoch).exists())
        with mock.patch.object(renditions.time, "time_ns", return_value=10**18 + 31_000_000_000):
            renditions.reap(self.root, grace=30)
        self.assertFalse((self.root / self.epoch).exists())


# ---------------------------------------------------------------------------------------------------------------
# N4
# ---------------------------------------------------------------------------------------------------------------


class RecoveryErrors(Published):
    def damage_the_mirror(self):
        (self.root / "v.m3u8").write_text("garbage\n")
        (self.root / self.epoch / "a0.m3u8").write_text("garbage\n")

    def test_an_io_error_in_recovery_is_reported_serves_only_committed_content_and_the_next_call_repairs(self):
        self.damage_the_mirror()
        committed = renditions.serve(self.root, "v.m3u8")[0]
        self.assertNotIn(b"garbage", committed)
        real = renditions._write_text
        with mock.patch.object(renditions, "_write_text", side_effect=OSError(errno.EIO, "io")):
            with self.assertRaises(renditions.RecoveryError):
                renditions.reap(self.root)
            with self.assertRaises(renditions.RecoveryError):
                self.publish()
            # while the repair is failing, the view that is served is the committed one, whole
            self.assertEqual(renditions.serve(self.root, "v.m3u8")[0], committed)
            epoch, seen = view(self.root)
            self.assertEqual(len({str(v) for v in seen.values()}), 1)
        del real
        renditions.reap(self.root)  # the next call repairs
        self.assertEqual((self.root / "v.m3u8").read_bytes(), committed)
        assert_whole(self, self.root)
        before = files_of(self.root)
        renditions.reap(self.root)  # idempotent
        self.assertEqual(files_of(self.root), before)

    def test_a_failing_repair_does_not_destroy_what_the_next_one_needs(self):
        self.damage_the_mirror()
        (self.root / ".rend-stage-1-1").mkdir()
        window = window_path(self.root).read_bytes()
        for target in ("_write_text", "_ensure_links", "_prune"):
            with mock.patch.object(renditions, target, side_effect=OSError(errno.EIO, "io")):
                try:
                    renditions.reap(self.root)
                except renditions.RecoveryError:
                    pass
            self.assertEqual(window_path(self.root).read_bytes(), window, target)
            self.assertTrue(any(self.root.glob(f"{self.epoch}/.ledger-*")), target)
        renditions.reap(self.root)
        assert_whole(self, self.root)

    def test_an_io_error_reading_the_record_is_not_taken_for_an_invalid_view_and_does_not_withdraw_it(self):
        real = renditions._read_regular

        def broken(path, limit, dir_fd=None):
            if path == renditions.WINDOW:
                raise OSError(errno.EIO, "read")
            return real(path, limit, dir_fd=dir_fd)

        with mock.patch.object(renditions, "_read_regular", broken):
            with self.assertRaises(renditions.RecoveryError):
                renditions.reap(self.root)
        self.assertTrue((self.root / "master.m3u8").exists())
        self.assertTrue((self.root / ".view").exists())
        assert_whole(self, self.root)

    def test_an_unreadable_mirror_is_a_recovery_error_not_an_absent_file(self):
        real = renditions._read_bytes

        def broken(path):
            if Path(path).name == "v.m3u8":
                raise OSError(errno.EIO, "read")
            return real(path)

        with mock.patch.object(renditions, "_read_bytes", broken):
            with self.assertRaises(renditions.RecoveryError):
                renditions.reap(self.root)
        renditions.reap(self.root)
        assert_whole(self, self.root)


# ---------------------------------------------------------------------------------------------------------------
# N5
# ---------------------------------------------------------------------------------------------------------------


class ReaderIsolation(Published):
    def probe(self, uris):
        """What a reader gets right now for each URI: bytes' digest, or the name of the error."""
        out = {}
        for uri in uris:
            try:
                out[uri] = renditions._sha(renditions.serve(self.root, uri)[0])
            except (FileNotFoundError, renditions.Expired) as error:
                out[uri] = type(error).__name__
        return out

    def test_a_reader_during_a_publication_sees_only_the_committed_window(self):
        old = self.probe([f"{self.epoch}/a0.m3u8", f"{self.epoch}/v.m3u8", "master.m3u8", "a0.m3u8", f"{self.epoch}/a0/000000000.ts"])
        new_uris = [f"{self.epoch}/{t}/000000002.ts" for t in ("v", "a0", "a1")] + ["a0/000000002.ts"]
        write_window(self.root, 1, [1, 2], 0)
        observed = []
        real = renditions._replace_text

        def spying(path, text):
            observed.append(
                (
                    self.probe(new_uris),
                    self.probe([f"{self.epoch}/a0.m3u8", f"{self.epoch}/v.m3u8", "master.m3u8", "a0.m3u8"]),
                    (self.root / self.epoch / "a0" / "000000002.ts").exists(),
                )
            )
            real(path, text)

        with mock.patch.object(renditions, "_replace_text", spying):
            self.assertEqual(self.publish(), 2)
        self.assertGreaterEqual(len(observed), 4)
        for segments, playlists, physically_there in observed:
            self.assertTrue(physically_there, "the staged segment is on disk during the transaction")
            self.assertTrue(all(v == "FileNotFoundError" for v in segments.values()), segments)
            for uri, digest in playlists.items():
                self.assertEqual(digest, old[uri], f"{uri}: a playlist answers with the old committed window until the commit")
        after = self.probe(new_uris)
        self.assertTrue(all(v not in ("FileNotFoundError", "Expired") for v in after.values()), after)

    def test_a_failed_publication_leaves_no_trace_in_what_a_reader_can_get_and_the_name_may_be_reused(self):
        write_window(self.root, 1, [1, 2], 0)  # name 2 would be new
        seen = {}
        real = renditions._replace_text

        def spying_then_failing(path, text):
            for track in ("v", "a0", "a1"):
                try:
                    seen[track] = renditions.serve(self.root, f"{self.epoch}/{track}/000000002.ts")[0]
                except FileNotFoundError:
                    pass
            raise OSError(errno.EIO, "boom")

        with mock.patch.object(renditions, "_replace_text", spying_then_failing):
            with self.assertRaises(OSError):
                self.publish()
        self.assertEqual(seen, {}, "a reader got nothing of the uncommitted segment")
        # the same name now comes back with OTHER bytes: it was never served, so the epoch may take it
        write_window(self.root, 1, [1, 2], lambda i: 1 if i == 2 else 0)
        self.assertEqual(self.publish(), 2)
        data = renditions.serve(self.root, f"{epoch_of(self.root)}/a0/000000002.ts")[0]
        self.assertEqual(data, renditions.derive(Path(self.root / "000000002.ts").read_bytes(), "a0"))

    def test_an_uri_that_answered_never_answers_with_other_bytes_after_a_failure_and_a_reuse(self):
        self.slide(1)
        uri = f"{self.epoch}/a0/000000001.ts"
        original = renditions.serve(self.root, uri)[0]
        # name 1 returns with other bytes and the publication fails at the commit
        write_window(self.root, 1, [1, 2], lambda i: 1)
        with mock.patch.object(renditions, "_swap", side_effect=OSError(errno.EIO, "io")):  # other bytes: a new epoch
            with self.assertRaises(OSError):
                self.publish()
        self.assertEqual(renditions.serve(self.root, uri)[0], original)
        self.assertEqual(self.publish(), 2)  # the retry commits: the epoch changes because name 1 was used
        self.assertNotEqual(epoch_of(self.root), self.epoch)
        try:
            self.assertEqual(renditions.serve(self.root, uri)[0], original)
        except (FileNotFoundError, renditions.Expired):
            pass

    def test_parallel_readers_never_see_an_uncommitted_segment_or_a_changed_uri(self):
        seen, problems = {}, []
        stop = threading.Event()

        def reader():
            while not stop.is_set():
                try:
                    epoch, window = view(self.root)
                except (FileNotFoundError, renditions.Expired):
                    continue
                except Exception as error:  # noqa: BLE001
                    problems.append(repr(error))
                    continue
                for track, (_, entries) in window.items():
                    for _, name in entries:
                        try:
                            digest = renditions._sha(renditions.serve(self.root, f"{epoch}/{track}/{name}")[0])
                        except (FileNotFoundError, renditions.Expired):
                            continue
                        if seen.setdefault((epoch, track, name), digest) != digest:
                            problems.append(f"{epoch}/{track}/{name} changed")

        threads = [threading.Thread(target=reader) for _ in range(3)]
        for thread in threads:
            thread.start()
        try:
            for start in range(1, 10):
                write_window(self.root, start, [start, start + 1], 0)
                if start % 3 == 0:
                    with mock.patch.object(renditions, "_commit", side_effect=OSError(errno.EIO, "io")):
                        with self.assertRaises(OSError):
                            self.publish()
                self.assertEqual(self.publish(), 2)
        finally:
            stop.set()
            for thread in threads:
                thread.join()
        self.assertEqual(problems, [])


# ---------------------------------------------------------------------------------------------------------------
# N6
# ---------------------------------------------------------------------------------------------------------------

PROXY_FILES = {
    "index.tmp": b"proxy playlist in progress",
    "private.m3u8.tmp": b"private playlist",
    "000000009.ts.tmp": b"ffmpeg temp_file segment",
    "index.m3u8.tmp": b"ffmpeg playlist temp",
    "000000010.ts.part": b"a partial segment",
    "frames.json.tmp": b"frame map",
    "notes.part": b"anything",
    ".hidden.tmp": b"hidden",
}


class OnlyOurTemporaryFiles(Published):
    def put(self):
        for name, data in PROXY_FILES.items():
            (self.root / name).write_bytes(data)
        (self.root / "sub").mkdir(exist_ok=True)
        (self.root / "sub" / "x.part").write_bytes(b"x")

    def check(self, label):
        for name, data in PROXY_FILES.items():
            self.assertEqual((self.root / name).read_bytes(), data, f"{label}: {name}")
        self.assertEqual((self.root / "sub" / "x.part").read_bytes(), b"x", label)

    def test_reap_publish_and_withdraw_leave_the_proxy_temporary_files_alone(self):
        self.put()
        renditions.reap(self.root)
        self.check("reap")
        renditions.reap(self.root, grace=0)
        self.check("reap grace 0")
        self.assertEqual(self.slide(1), 2)
        self.check("publish in place")
        write_window(self.root, 3, [3, 4], 1)
        self.assertEqual(self.publish(), 2)
        self.check("publish new epoch")
        renditions.withdraw(self.root)
        self.check("withdraw")
        self.assertEqual(self.publish(), 2)
        self.check("publish again")
        (self.root / "index.m3u8").unlink()
        self.assertEqual(self.publish(), 0)
        self.check("index vanished")

    def test_the_files_of_this_module_are_namespaced_and_are_cleaned(self):
        ours = [".rend-index.m3u8.abc.part", ".rend-view-1.tmp", ".rend-x.tmp"]
        for name in ours:
            (self.root / name).write_bytes(b"x")
        (self.root / ".rend-stage-1-1").mkdir()
        self.put()
        renditions.reap(self.root)
        for name in ours:
            self.assertFalse((self.root / name).exists(), name)
        self.assertFalse((self.root / ".rend-stage-1-1").exists())
        self.check("namespaced cleanup")

    def test_a_killed_publication_leaves_only_namespaced_leftovers(self):
        from .test_renditions_epochs import KILL

        self.put()
        for number in range(1, 8):
            write_window(self.root, number, [number, number + 1], 0)
            subprocess.run([sys.executable, "-c", KILL.replace('names=["N1", "N2"], grace=0', 'names=["Traka 1", "Traka 2"]'),
                            str(self.root), "_write", str(number), "before"], cwd=REPO, capture_output=True,
                           env={**os.environ, "PYTHONPATH": str(REPO)})
            leftovers = [p.name for p in self.root.iterdir() if p.suffix in (".part", ".tmp") and p.name not in PROXY_FILES]
            self.assertTrue(all(name.startswith(".rend-") for name in leftovers), leftovers)
            renditions.reap(self.root)
            self.check(f"after kill {number}")
            self.assertEqual([p.name for p in self.root.iterdir() if p.name.startswith(".rend-")], [])


if __name__ == "__main__":
    unittest.main()
