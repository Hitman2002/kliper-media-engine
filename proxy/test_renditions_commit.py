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

PROXY-RENDITION-13 (see `Closure` at the end): the sequence mark is raised before the record is committed and an
interruption in between is never continued (N1); an epoch that was never current is unreadable by its URI before the
move of `.view`, after a failure and after a kill (N5); a failed directory fsync is visible and the committed state is
neither undone nor served as other than what is committed (N4); every playlist of a record describes the same time
(media sequence, EXTINF, discontinuities).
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


def ledger_bytes(root):
    path = window_path(root)
    try:
        name = json.loads(path.read_text())["ledger"]["file"]
        return (path.parent / name).read_bytes()
    except (OSError, ValueError, KeyError):
        return None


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

        def other_window(root):  # a record that is valid in itself (own checksum) but belongs to another epoch
            rewrite(window(root), lambda x: x.update(epoch="ep-1-1"))

        def wrong_checksum(root):
            record = json.loads(window(root).read_text())
            record["seq"] += 1  # the content changes, the checksum does not
            window(root).write_text(renditions._canonical(record))

        def different_windows(root):  # one rendition lists a name that is not in the window of the others
            def change(x):
                text = x["files"]["a0.m3u8"]
                first = renditions._window_lines(text)[0].split("/")[1]
                x["files"]["a0.m3u8"] = text.replace(first, "000000777.ts")

            rewrite(window(root), change)

        return {
            "empty record": lambda r: window(r).write_bytes(b""),
            "not json": lambda r: window(r).write_bytes(b"{not json"),
            "wrong checksum": wrong_checksum,
            "unknown version": lambda r: rewrite(window(r), lambda x: x.update(version=2)),
            "missing field": lambda r: rewrite(window(r), lambda x: x.pop("meta")),
            "extra field": lambda r: rewrite(window(r), lambda x: x.update(extra=1)),
            "another epoch's record": other_window,
            "playlists of different windows": different_windows,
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
                left = f"{self.epoch}/a0/000000000.ts"  # a name that has long left the window
                left_original = renditions.serve(self.root, left)[0]
                self.slide(1)
                self.slide(2)
                uri = f"{self.epoch}/a0/000000002.ts"
                original = renditions.serve(self.root, uri)[0]
                before = (window_path(self.root).read_bytes(), ledger_bytes(self.root))
                damage(self.root)
                self.assertNotEqual(
                    (window_path(self.root).read_bytes() if window_path(self.root).exists() else None, ledger_bytes(self.root)),
                    before,
                    f"{label}: the damage changed nothing, the case would test nothing",
                )
                self.assertIsNone(renditions._committed(self.root), f"{label}: the damaged evidence is still trusted")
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
                # and the name that left the window long ago comes back with other bytes
                write_window(self.root, 0, [0, 1], 1)
                try:
                    self.publish()
                except (renditions.SegmentError, renditions.RecoveryError):
                    pass
                try:
                    self.assertEqual(renditions.serve(self.root, left)[0], left_original, label)
                except (FileNotFoundError, renditions.Expired):
                    pass
                if (self.root / ".view").exists():
                    assert_whole(self, self.root, label)

    def test_a_name_that_left_the_window_does_not_come_back_with_other_bytes_in_the_same_epoch(self):
        left = f"{self.epoch}/a0/000000000.ts"
        self.slide(1)
        self.slide(2)
        with self.assertRaises(FileNotFoundError):
            renditions.serve(self.root, left)
        write_window(self.root, 0, [0, 1], 1)  # name 0 again, other bytes: it was served by this epoch before
        self.assertEqual(self.publish(), 2)
        self.assertNotEqual(epoch_of(self.root), self.epoch, "the history of the epoch forces a new epoch")
        with self.assertRaises((FileNotFoundError, renditions.Expired)):
            renditions.serve(self.root, left)

    def test_a_record_one_below_its_mark_is_served_but_never_continued(self):
        """The state an interruption between raising the mark and committing leaves: the window it names is still
        whole (segments are only pruned AFTER a commit), so it is served, but the epoch is never continued."""
        self.assertEqual(child(self.root, "_commit", 1, "before").returncode, 9)
        hit = renditions._committed(self.root)
        self.assertIsNotNone(hit)
        self.assertTrue(hit[1]["ambiguous"])
        self.assertIn(b"000000000.ts", renditions.serve(self.root, f"{self.epoch}/a0.m3u8")[0])
        write_window(self.root, 1, [1, 2], 0)
        self.assertEqual(self.publish(), 2)
        self.assertNotEqual(epoch_of(self.root), self.epoch)

    def test_an_old_record_whose_segments_are_gone_is_not_served(self):
        """An old record put back after a later commit pruned its segments is an incomplete window: refused, never
        advertised (the earlier version of this test fabricated exactly that state and expected it served)."""
        old_window = window_path(self.root).read_bytes()
        ledger_name = json.loads(old_window)["ledger"]["file"]
        old_ledger = (window_path(self.root).parent / ledger_name).read_bytes()
        self.slide(1)
        window_path(self.root).write_bytes(old_window)
        (window_path(self.root).parent / ledger_name).write_bytes(old_ledger)
        self.assertIsNone(renditions._committed(self.root))
        for relative in ("master.m3u8", "v.m3u8", f"{self.epoch}/a0.m3u8"):
            self.assertEqual(answer(self.root, relative), "FileNotFoundError", relative)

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
        for name in ("master.m3u8", f"{epoch}/a0.m3u8", f"{epoch}/v.m3u8"):  # nor are its playlists
            with self.assertRaises(FileNotFoundError, msg=name):
                renditions.serve(self.root, name)
        self.assertIsNone(renditions._committed(self.root))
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
        reached_targets = set()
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
                        reached_targets.add(target)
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
        self.assertEqual(reached_targets, {"_commit", "_remove_entry", "_retire", "_fsync_dir"})

    def test_a_withdrawal_in_progress_is_not_mirrored_back_by_a_repair_or_a_publication_that_fails(self):
        marker = {"epoch": self.epoch, "at": 1}
        (self.root / renditions.WITHDRAWING).write_text(json.dumps(marker))
        renditions.reap(self.root)
        self.assertFalse((self.root / "master.m3u8").exists())
        self.assertFalse((self.root / ".view").exists())
        (self.root / "index.m3u8").unlink()
        self.assertEqual(self.publish(), 0)
        self.assertFalse((self.root / "master.m3u8").exists())

    def test_the_retention_of_a_withdrawn_epoch_counts_from_its_retirement_not_from_the_intent(self):
        """Decision: retention counts from the moment `.retired` is written (the recovery or the withdrawal itself).
        Later than the recorded intent after an interruption (conservative: a reader is promised at least `grace`
        seconds from the retirement), never earlier, and written once: a repeated recovery does not extend it."""
        (self.root / renditions.WITHDRAWING).write_text(json.dumps({"epoch": self.epoch, "at": 10**18}))
        start = 10**18 + 5_000_000_000
        for offset, exists in ((0, True), (29, True), (31, False)):
            with mock.patch.object(renditions.time, "time_ns", return_value=start + offset * 10**9):
                renditions.reap(self.root, grace=30)
            self.assertEqual((self.root / self.epoch).exists(), exists, offset)

    def test_an_intent_with_a_negative_time_is_an_unreadable_intent(self):
        (self.root / renditions.WITHDRAWING).write_text(json.dumps({"epoch": self.epoch, "at": -1}))
        renditions.reap(self.root, grace=30)
        self.assertFalse((self.root / ".view").exists())
        self.assertTrue((self.root / self.epoch / renditions.RETIRED).is_file())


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
            (self.root / "v").unlink(missing_ok=True)  # a repair has to recreate the link, so `_ensure_links` is reached
            with mock.patch.object(renditions, target, side_effect=OSError(errno.EIO, "io")) as hook:
                with self.assertRaises(renditions.RecoveryError, msg=target):
                    renditions.reap(self.root)
            self.assertTrue(hook.called, f"{target} was never reached: the case tests nothing")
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
        reads = [0]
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
                        reads[0] += 1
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
        self.assertGreater(reads[0], 50, "the readers read next to nothing: the case tests nothing")
        self.assertGreater(len({key[0] for key in seen} | {key[2] for key in seen}), 3)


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
            run = subprocess.run([sys.executable, "-c", KILL.replace('names=["N1", "N2"], grace=0', 'names=["Traka 1", "Traka 2"]'),
                                  str(self.root), "_write", str(number), "before"], cwd=REPO, capture_output=True, text=True,
                                 env={**os.environ, "PYTHONPATH": str(REPO)})
            self.assertEqual(run.returncode, 9, f"the child was not killed at write #{number}: {run.stderr[-300:]}")
            leftovers = [p.name for p in self.root.iterdir() if p.suffix in (".part", ".tmp") and p.name not in PROXY_FILES]
            self.assertTrue(all(name.startswith(".rend-") for name in leftovers), leftovers)
            renditions.reap(self.root)
            self.check(f"after kill {number}")
            self.assertEqual([p.name for p in self.root.iterdir() if p.name.startswith(".rend-")], [])


# ---------------------------------------------------------------------------------------------------------------
# PROXY-RENDITION-13
# ---------------------------------------------------------------------------------------------------------------


def child(root, target, number, when, names=NAMES):
    """`publish` in a separate process that is killed (exit code 9) before/after the `number`-th call of `target`."""
    from .test_renditions_epochs import KILL

    code = KILL.replace('names=["N1", "N2"], grace=0', f"names={list(names)!r}")
    run = subprocess.run([sys.executable, "-c", code, str(root), target, str(number), when], cwd=REPO,
                         capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REPO)})
    return run


def answer(root, uri):
    """The bytes a reader gets for `uri`, or the name of the refusal."""
    try:
        return renditions.serve(root, uri)[0]
    except (FileNotFoundError, renditions.Expired) as error:
        return type(error).__name__


class dir_fsync_failing:
    """Make the n-th fsync of a DIRECTORY fail (n = 0: only count). Regular files are fsynced normally."""

    def __init__(self, n, errno_=errno.EIO):
        self.n, self.errno, self.calls, self.failed = n, errno_, 0, 0
        self.real = os.fsync

    def __enter__(self):
        def fsync(fd):
            import stat as _stat

            if _stat.S_ISDIR(os.fstat(fd).st_mode):
                self.calls += 1
                if self.n and self.calls == self.n:
                    self.failed += 1
                    raise OSError(self.errno, "injected directory fsync failure")
            return self.real(fd)

        self.patch = mock.patch.object(renditions.os, "fsync", fsync)
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()


class Closure(Published):
    # --- N1 -----------------------------------------------------------------------------------------------

    def test_an_interruption_around_the_commit_and_a_later_partial_restore_never_changes_a_used_uri(self):
        reached = set()
        for target, when in (("_mark", "before"), ("_mark", "after"), ("_commit", "before"), ("_commit", "after")):
            for reap_first in (True, False):
                label = f"kill {when} {target}, {'reap' if reap_first else 'no reap'} before the restore"
                with self.subTest(label):
                    self.tearDown()
                    self.setUp()
                    old_window = window_path(self.root).read_bytes()
                    ledger_name = json.loads(old_window)["ledger"]["file"]
                    old_ledger = (window_path(self.root).parent / ledger_name).read_bytes()
                    uris = [f"{self.epoch}/a0/{n:09}.ts" for n in (0, 1, 2)]
                    seen = {uri: answer(self.root, uri) for uri in uris}
                    write_window(self.root, 1, [1, 2], 0)
                    run = child(self.root, target, 1, when)
                    self.assertEqual(run.returncode, 9, run.stderr[-300:])
                    reached.add((target, when))
                    if reap_first:
                        renditions.reap(self.root)
                    for uri in uris:  # recovery or not, what a reader gets is what it got, or nothing
                        now = answer(self.root, uri)
                        if isinstance(seen[uri], bytes) and isinstance(now, bytes):
                            self.assertEqual(now, seen[uri], uri)
                        seen[uri] = seen[uri] if isinstance(seen[uri], bytes) else now
                    # an old record and its ledger come back (a partial restore) ...
                    window_path(self.root).write_bytes(old_window)
                    (window_path(self.root).parent / ledger_name).write_bytes(old_ledger)
                    # ... and the name 2 returns with other bytes
                    write_window(self.root, 1, [1, 2], lambda i: 1 if i == 2 else 0)
                    try:
                        self.publish()
                    except (renditions.RecoveryError, renditions.SegmentError):
                        pass
                    for uri in uris:
                        now = answer(self.root, uri)
                        if isinstance(seen[uri], bytes) and isinstance(now, bytes):
                            self.assertEqual(now, seen[uri], f"{uri} answers with other bytes")
                    if (self.root / ".view").exists():
                        assert_whole(self, self.root, label)
        self.assertEqual(len(reached), 4)

    def test_an_epoch_is_not_continued_from_a_record_whose_commit_is_unconfirmed(self):
        # Decision: a higher ledger left behind cannot be told from a coherent restore of an older record (window, ledger
        # and mark put back together), so the interruption before the mark is treated as uncertain too: the next
        # publication starts a new epoch (one change of URIs for readers) instead of risking one URI with two byte
        # strings. Only a commit that is known to have happened is continued.
        for target, when, continued in (("_commit", "before", False), ("_mark", "before", False), ("_commit", "after", True)):
            with self.subTest(f"{when} {target}"):
                self.tearDown()
                self.setUp()
                write_window(self.root, 1, [1, 2], 0)
                self.assertEqual(child(self.root, target, 1, when).returncode, 9)
                write_window(self.root, 2, [2, 3], 0)
                self.assertEqual(self.publish(), 2)
                self.assertEqual(epoch_of(self.root) == self.epoch, continued)
                assert_whole(self, self.root)

    def test_the_sequence_mark_is_never_below_a_committed_record(self):
        for step in range(1, 5):
            self.slide(step)
            marks = json.loads((self.root / renditions.STATE).read_text())
            self.assertEqual(marks[self.epoch], json.loads(window_path(self.root).read_text())["seq"])

    def test_a_failure_of_the_mark_is_an_ordinary_failure_before_the_commit(self):
        window = window_path(self.root).read_bytes()
        marks = (self.root / renditions.STATE).read_bytes() if (self.root / renditions.STATE).exists() else None
        write_window(self.root, 1, [1, 2], 0)
        real = renditions._mark

        def mark_without_durability(root, epoch, seq):
            with mock.patch.object(renditions, "_fsync_dir", side_effect=renditions.DurabilityError("mark")):
                real(root, epoch, seq)

        for label, injected in (
            ("mark", mock.patch.object(renditions, "_mark", side_effect=OSError(errno.EIO, "mark"))),
            ("mark durability", mock.patch.object(renditions, "_mark", mark_without_durability)),
        ):
            with self.subTest(label):
                with injected:
                    with self.assertRaises(OSError) as raised:
                        self.publish()
                self.assertNotIsInstance(raised.exception, renditions.DurabilityError)
                self.assertEqual(window_path(self.root).read_bytes(), window)
                state = (self.root / renditions.STATE)
                self.assertEqual(state.read_bytes() if state.exists() else None, marks)
                assert_whole(self, self.root)
        self.assertEqual(self.publish(), 2)
        self.assertEqual(epoch_of(self.root), self.epoch)

    def test_damaged_sequence_marks_withdraw_the_view_and_a_new_one_starts(self):
        (self.root / renditions.STATE).write_text("{broken")
        renditions.reap(self.root)
        self.assertFalse((self.root / ".view").exists())
        self.assertFalse((self.root / renditions.STATE).exists())
        self.assertEqual(self.publish(), 2)
        assert_whole(self, self.root)

    # --- time consistency ------------------------------------------------------------------------------

    def test_every_playlist_of_a_record_describes_the_same_time(self):
        path = window_path(self.root)
        self.assertIsNotNone(renditions._committed(self.root))
        original = path.read_text()

        def alter(track, change):
            def edit(x):
                x["files"][f"{track}.m3u8"] = change(x["files"][f"{track}.m3u8"])

            return lambda: rewrite(path, edit)

        cases = {
            "media sequence": alter("a0", lambda t: t.replace("#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-MEDIA-SEQUENCE:8")),
            "EXTINF": alter("a1", lambda t: t.replace("#EXTINF:2.000", "#EXTINF:1.000", 1)),
            "EXTINF of the last segment": alter("v", lambda t: "#EXTINF:3.000,".join(t.rsplit("#EXTINF:2.000,", 1))),
            "discontinuity": alter("a0", lambda t: t.replace("#EXTINF", "#EXT-X-DISCONTINUITY\n#EXTINF", 1)),
            "discontinuity sequence": alter("v", lambda t: t.replace("#EXT-X-MEDIA-SEQUENCE", "#EXT-X-DISCONTINUITY-SEQUENCE:1\n#EXT-X-MEDIA-SEQUENCE", 1)),
            "target duration": alter("a1", lambda t: t.replace("TARGETDURATION:2", "TARGETDURATION:3")),
            "end of list": alter("a0", lambda t: t + "#EXT-X-ENDLIST\n"),
            "repeated media sequence": alter("a0", lambda t: t.replace("#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-MEDIA-SEQUENCE:0\n#EXT-X-MEDIA-SEQUENCE:0")),
            "EXTINF without a segment": alter("a0", lambda t: t + "#EXTINF:2.000,\n"),
        }
        for label, damage in cases.items():
            with self.subTest(label):
                path.write_text(original)
                damage()
                self.assertNotEqual(path.read_text(), original, f"{label}: nothing was changed")
                self.assertIsNone(renditions._committed(self.root), label)
                with self.assertRaises(FileNotFoundError):
                    renditions.serve(self.root, f"{self.epoch}/a0.m3u8")
        path.write_text(original)
        self.assertIsNotNone(renditions._committed(self.root))

    def test_a_record_the_writer_makes_is_consistent_with_discontinuities_in_the_source(self):
        write_window(self.root, 1, [1, 2], 0, discontinuity=True)  # EXT-X-DISCONTINUITY-SEQUENCE:1
        lines = (self.root / "index.m3u8").read_text().splitlines()
        lines.insert(lines.index("000000002.ts") - 1, "#EXT-X-DISCONTINUITY")
        (self.root / "index.m3u8").write_text("\n".join(lines) + "\n")
        self.assertEqual(self.publish(), 2)
        hit = renditions._committed(self.root)
        self.assertIsNotNone(hit)
        for track in ("v", "a0", "a1"):
            self.assertIn("#EXT-X-DISCONTINUITY\n", hit[1]["files"][f"{track}.m3u8"])
            self.assertIn("#EXT-X-DISCONTINUITY-SEQUENCE:1\n", hit[1]["files"][f"{track}.m3u8"])

    def test_serve_and_recovery_refuse_a_damaged_ledger(self):
        ledger = window_path(self.root).parent / json.loads(window_path(self.root).read_text())["ledger"]["file"]
        ledger.write_text("{}")
        with self.assertRaises(FileNotFoundError):
            renditions.serve(self.root, "master.m3u8")
        with self.assertRaises(FileNotFoundError):
            renditions.serve(self.root, f"{self.epoch}/a0.m3u8")
        renditions.reap(self.root)
        self.assertFalse((self.root / ".view").exists())
        self.assertFalse((self.root / "master.m3u8").exists())

    # --- N5 ---------------------------------------------------------------------------------------------

    def new_uris(self, epoch):
        return [f"{epoch}/v.m3u8", f"{epoch}/a0.m3u8", f"{epoch}/v/000000000.ts", f"{epoch}/a0/000000000.ts"]

    def test_an_epoch_that_was_never_committed_is_not_readable_by_its_uri_first_publication(self):
        shutil.rmtree(self.root)
        self.root.mkdir()
        write_window(self.root, 0, [0, 1], 0)
        probes = []
        real = renditions._swap

        def probing(root, epoch):
            probes.append({u: answer(root, u) for u in self.new_uris(epoch.name)} | {"master": answer(root, "master.m3u8")})
            raise OSError(errno.EIO, "no swap")

        with mock.patch.object(renditions, "_swap", probing):
            with self.assertRaises(OSError):
                self.publish()
        self.assertEqual(len(probes), 1)
        self.assertTrue(all(v == "FileNotFoundError" for v in probes[0].values()), probes)
        self.assertEqual(list(self.root.glob("ep-*")), [])
        del real
        # killed just before the move: the directory is there, and still unreadable, and a reap removes it
        self.assertEqual(child(self.root, "_swap", 1, "before").returncode, 9)
        stray = [p.name for p in self.root.glob("ep-*")]
        self.assertEqual(len(stray), 1)
        for uri in self.new_uris(stray[0]):
            self.assertEqual(answer(self.root, uri), "FileNotFoundError", uri)
        renditions.reap(self.root)
        for uri in self.new_uris(stray[0]):
            self.assertIn(answer(self.root, uri), ("FileNotFoundError", "Expired"), uri)
        self.assertEqual(list(self.root.glob("ep-*")), [])
        self.assertEqual(self.publish(), 2)
        assert_whole(self, self.root)

    def test_a_replacement_keeps_the_committed_epoch_and_hides_the_new_one_until_the_move(self):
        old_uris = self.new_uris(self.epoch)
        old = {u: answer(self.root, u) for u in old_uris}
        self.assertTrue(all(isinstance(v, bytes) for v in old.values()))
        write_window(self.root, 0, [0, 1], 1)  # other bytes under used names: a new epoch
        observed = []

        def probing(root, epoch):
            observed.append(
                (
                    epoch.name,
                    {u: answer(root, u) for u in self.new_uris(epoch.name)},
                    {u: answer(root, u) for u in old_uris},
                )
            )
            raise OSError(errno.EIO, "no swap")

        with mock.patch.object(renditions, "_swap", probing):
            with self.assertRaises(OSError):
                self.publish()
        name, fresh, kept = observed[0]
        self.assertTrue(all(v == "FileNotFoundError" for v in fresh.values()), fresh)
        self.assertEqual(kept, old)
        self.assertEqual({u: answer(self.root, u) for u in old_uris}, old, "after the failure the committed epoch is whole")
        self.assertEqual(epoch_of(self.root), self.epoch)
        self.assertFalse((self.root / self.epoch / renditions.RETIRING).exists(), "the announcement was undone")
        renditions.reap(self.root, grace=0)
        for uri in self.new_uris(name):
            self.assertIn(answer(self.root, uri), ("FileNotFoundError", "Expired"))
        self.assertEqual({u: answer(self.root, u) for u in old_uris}, old, "the current epoch is never reaped")
        # the real replacement: the new epoch answers, the replaced one stays for its retention
        self.assertEqual(self.publish(), 2)
        later = epoch_of(self.root)
        self.assertNotEqual(later, self.epoch)
        self.assertTrue(all(isinstance(answer(self.root, u), bytes) for u in self.new_uris(later)))
        self.assertEqual({u: answer(self.root, u) for u in old_uris}, old, "the replaced epoch is retained")
        renditions.reap(self.root, grace=0)
        self.assertTrue(all(answer(self.root, u) == "Expired" for u in old_uris))

    def test_a_kill_between_the_move_and_the_retirement_keeps_the_replaced_epoch_for_its_retention(self):
        old_uris = self.new_uris(self.epoch)
        old = {u: answer(self.root, u) for u in old_uris}
        for target, when in (("_swap", "after"), ("_retire", "before")):
            with self.subTest(f"{when} {target}"):
                self.tearDown()
                self.setUp()
                old = {u: answer(self.root, u) for u in old_uris}
                write_window(self.root, 0, [0, 1], 1)
                self.assertEqual(child(self.root, target, 1, when).returncode, 9)
                later = epoch_of(self.root)
                self.assertNotEqual(later, self.epoch)
                self.assertTrue((self.root / self.epoch / renditions.RETIRING).exists())
                self.assertEqual({u: answer(self.root, u) for u in old_uris}, old, "committed and replaced: still answers")
                self.assertTrue(all(isinstance(answer(self.root, u), bytes) for u in self.new_uris(later)))
                renditions.reap(self.root)  # recovery turns the announcement into the retirement, nothing is removed
                self.assertTrue((self.root / self.epoch / renditions.RETIRED).exists())
                self.assertFalse((self.root / self.epoch / renditions.RETIRING).exists())
                self.assertEqual({u: answer(self.root, u) for u in old_uris}, old)
                renditions.reap(self.root, grace=0)
                self.assertTrue(all(answer(self.root, u) == "Expired" for u in old_uris))

    def test_an_announcement_on_the_current_epoch_is_removed_by_recovery(self):
        renditions._announce_retirement(self.root / self.epoch)
        renditions.reap(self.root)
        self.assertFalse((self.root / self.epoch / renditions.RETIRING).exists())
        self.assertFalse((self.root / self.epoch / renditions.RETIRED).exists())
        assert_whole(self, self.root)

    # --- N4 ---------------------------------------------------------------------------------------------

    def run_with_directory_fsync_failing(self, n, action):
        with dir_fsync_failing(n) as failing:
            try:
                action()
                outcome = "ok"
            except renditions.DurabilityError:
                outcome = "durability"
            except renditions.RecoveryError:
                outcome = "recovery"
            except OSError:
                outcome = "oserror"
        return outcome, failing

    def test_a_failed_directory_fsync_is_visible_and_never_undoes_or_hides_what_is_committed(self):
        for kind in ("in place", "new epoch"):
            counter = None
            outcomes = {}
            self.tearDown()
            self.setUp()
            with dir_fsync_failing(0) as counting:
                self.slide(1) if kind == "in place" else (write_window(self.root, 0, [0, 1], 1), self.publish())
            counter = counting.calls
            self.assertGreaterEqual(counter, 2, kind)
            for n in range(1, counter + 1):
                with self.subTest(f"{kind}: directory fsync #{n} fails"):
                    self.tearDown()
                    self.setUp()
                    old_window = window_path(self.root).read_bytes()
                    old_epoch = self.epoch
                    uri = f"{old_epoch}/a0/000000000.ts"
                    original = answer(self.root, uri)
                    if kind == "in place":
                        write_window(self.root, 1, [1, 2], 0)
                    else:
                        write_window(self.root, 0, [0, 1], 1)
                    outcome, failing = self.run_with_directory_fsync_failing(n, self.publish)
                    outcomes[n] = outcome
                    self.assertEqual(failing.failed, 1, "the injected failure was reached")
                    self.assertNotEqual(outcome, "ok", "the failure of a durability step is never swallowed")
                    epoch, seen = view(self.root)  # whatever the outcome, what is served is one whole committed window
                    self.assertEqual(len({str(v) for v in seen.values()}), 1)
                    media = next(iter(seen.values()))[0]
                    if outcome == "durability":  # the replacement was done: the new state is the committed one
                        self.assertTrue(media == 1 if kind == "in place" else epoch != old_epoch, (kind, n, media))
                    elif kind == "in place":
                        self.assertEqual(window_path(self.root).read_bytes(), old_window)
                        self.assertEqual(media, 0)
                    else:
                        self.assertEqual(epoch, old_epoch)
                    now = answer(self.root, uri)
                    if isinstance(now, bytes):  # a URI that answers still has its bytes
                        self.assertEqual(now, original)
                    renditions.reap(self.root)  # the next recovery brings the directory in line, durably
                    assert_whole(self, self.root)
                    self.assertEqual(self.publish(), 2)
                    assert_whole(self, self.root)
            self.assertIn("durability", outcomes.values(), f"{kind}: no step reported a durability error")

    def test_recovery_that_cannot_make_the_directory_durable_says_so_and_serves_the_committed_state(self):
        self.slide(1)
        committed = answer(self.root, "master.m3u8")
        for n in (1, 2):
            with dir_fsync_failing(n) as failing:
                with self.assertRaises(renditions.RecoveryError):
                    renditions.reap(self.root)
            self.assertEqual(failing.failed, 1)
            self.assertEqual(answer(self.root, "master.m3u8"), committed)
        renditions.reap(self.root)
        assert_whole(self, self.root)

    def test_an_interrupted_withdrawal_with_a_failed_fsync_is_finished_not_undone(self):
        uri = f"{self.epoch}/a0/000000000.ts"
        original = answer(self.root, uri)
        with dir_fsync_failing(1) as failing:
            with self.assertRaises(renditions.DurabilityError):
                renditions.withdraw(self.root)
        self.assertEqual(failing.failed, 1)
        self.assertTrue((self.root / renditions.WITHDRAWING).exists())
        self.assertEqual(answer(self.root, "master.m3u8"), "FileNotFoundError")
        renditions.reap(self.root)
        self.assertFalse((self.root / "master.m3u8").exists())
        self.assertFalse((self.root / ".view").exists())
        self.assertEqual(answer(self.root, uri), original)

    def test_the_ci_runs_this_module(self):
        workflow = (REPO / ".github" / "workflows" / "proxy-ci.yml").read_text()
        self.assertIn("proxy.test_renditions_commit", workflow)


class IndependentFindings(Published):
    """The independent controls of PROXY-RENDITION-15 (a reviewer's probes, kept as negative controls of the suite):
    one validation for writer and reader before the commit, URIs that never change their bytes, a complete window,
    retention counted from the real retirement, storage errors that are reported and never read as 'absent'."""

    def test_a_candidate_that_the_reader_would_refuse_is_never_committed(self):
        for bad in ("#EXTINF:2.0,\n", "#EXT-X-MEDIA-SEQUENCE:1\n", "#EXT-X-DISCONTINUITY\n", "#EXT-X-ENDLIST\n#EXT-X-ENDLIST\n",
                    "#EXT-X-DISCONTINUITY\n#EXT-X-DISCONTINUITY\n"):
            with self.subTest(bad=bad):
                before = window_path(self.root).read_bytes()
                master = answer(self.root, "master.m3u8")
                write_window(self.root, 1, [1, 2], 0)
                index = self.root / "index.m3u8"
                index.write_text(index.read_text() + bad)
                with self.assertRaises(renditions.SegmentError):
                    self.publish()
                self.assertEqual(window_path(self.root).read_bytes(), before)
                self.assertEqual(answer(self.root, "master.m3u8"), master)
                assert_whole(self, self.root)

    def test_the_first_epoch_has_its_mark_before_it_is_current(self):
        self.assertEqual(json.loads((self.root / renditions.STATE).read_text()).get(self.epoch), 1)

    def test_an_older_record_put_back_never_changes_a_uri_that_answered(self):
        for mode in ("intact", "missing", "lower", "empty"):
            with self.subTest(mode=mode):
                self.tearDown()
                self.setUp()
                old = window_path(self.root).read_bytes()
                ledger = window_path(self.root).parent / json.loads(old)["ledger"]["file"]
                old_ledger = ledger.read_bytes()
                self.slide(1)
                uri = f"{self.epoch}/a0/000000002.ts"
                before = answer(self.root, uri)
                window_path(self.root).write_bytes(old)
                ledger.write_bytes(old_ledger)
                if mode == "missing":
                    (self.root / renditions.STATE).unlink()
                elif mode == "lower":
                    (self.root / renditions.STATE).write_text(json.dumps({self.epoch: 1}))
                elif mode == "empty":
                    (self.root / renditions.STATE).write_text("{}")
                try:
                    renditions.reap(self.root)
                except renditions.RecoveryError:
                    pass
                master = answer(self.root, "master.m3u8")
                if master != "FileNotFoundError":  # a view that is served is a whole one
                    assert_whole(self, self.root)
                write_window(self.root, 1, [1, 2], lambda i: int(i == 2))
                try:
                    self.publish()
                except (renditions.RecoveryError, renditions.SegmentError):
                    pass
                after = answer(self.root, uri)
                self.assertIn(after, ("FileNotFoundError", "Expired", before), mode)

    def test_a_coherent_restore_that_leaves_a_newer_ledger_is_detected(self):
        write_window(self.root, 0, [0, 1, 2], 0)
        self.assertEqual(self.publish(), 2)
        old = window_path(self.root).read_bytes()
        ledger = window_path(self.root).parent / json.loads(old)["ledger"]["file"]
        old_ledger, old_mark = ledger.read_bytes(), (self.root / renditions.STATE).read_bytes()
        write_window(self.root, 0, [0, 1, 2, 3], 0)
        self.assertEqual(self.publish(), 2)
        uri = f"{self.epoch}/a0/000000002.ts"
        before = answer(self.root, uri)
        window_path(self.root).write_bytes(old)
        ledger.write_bytes(old_ledger)
        (self.root / renditions.STATE).write_bytes(old_mark)
        renditions.reap(self.root)
        write_window(self.root, 0, [0, 1, 2], lambda i: int(i == 2))
        self.publish()
        after = answer(self.root, uri)
        self.assertIn(after, ("FileNotFoundError", "Expired", before))

    def test_a_window_that_lost_a_segment_is_not_advertised(self):
        (self.root / self.epoch / "a0" / "000000001.ts").unlink()
        for relative in ("a0.m3u8", f"{self.epoch}/a0.m3u8"):
            self.assertEqual(answer(self.root, relative), "FileNotFoundError", relative)
        self.assertIsInstance(answer(self.root, "v.m3u8"), bytes)  # the other tracks are whole
        self.assertIsNone(renditions._committed(self.root))

    def test_a_storage_error_on_a_retention_marker_is_reported_and_removes_nothing(self):
        for fault in ("EIO", "EACCES", "invalid"):
            with self.subTest(fault=fault):
                self.tearDown()
                self.setUp()
                uri = f"{self.epoch}/a0/000000000.ts"
                before = answer(self.root, uri)
                write_window(self.root, 0, [0, 1], 1)
                self.assertEqual(self.publish(), 2)  # a new epoch: the first one is retired
                marker = self.root / self.epoch / renditions.RETIRED
                real = Path.read_text

                def read(path, *args, **kwargs):
                    if path == marker:
                        if fault == "invalid":
                            return "not-an-integer"
                        raise OSError(getattr(errno, fault), "injected read")
                    return real(path, *args, **kwargs)

                with mock.patch.object(Path, "read_text", read):
                    with self.assertRaises((renditions.RecoveryError, OSError)):
                        renditions.reap(self.root, grace=30)
                self.assertTrue((self.root / self.epoch).is_dir())
                self.assertEqual(answer(self.root, uri), before)

    def test_the_replaced_epoch_stays_readable_from_the_switch_even_when_the_switch_is_slow(self):
        uri = f"{self.epoch}/a0/000000000.ts"
        before = answer(self.root, uri)
        clock = [renditions.time.time_ns()]
        write_window(self.root, 0, [0, 1], 1)
        swap = renditions._swap

        def slow(root, epoch):
            clock[0] += 31 * 10**9  # the announcement is older than the retention when the pointer moves
            return swap(root, epoch)

        with mock.patch.object(renditions.time, "time_ns", side_effect=lambda: clock[0]), \
                mock.patch.object(renditions, "_swap", slow):
            self.assertEqual(self.publish(grace=30), 2)
            self.assertEqual(answer(self.root, uri), before)
            clock[0] += 29 * 10**9
            renditions.reap(self.root, grace=30)
            self.assertEqual(answer(self.root, uri), before)
            clock[0] += 2 * 10**9
            renditions.reap(self.root, grace=30)
            self.assertIn(answer(self.root, uri), ("FileNotFoundError", "Expired"))

    def test_the_old_epoch_is_readable_in_every_step_of_a_withdrawal(self):
        uri = f"{self.epoch}/a0/000000000.ts"
        before = answer(self.root, uri)
        real, seen = renditions._retire, []

        def probe(epoch):
            seen.append((answer(self.root, "master.m3u8"), answer(self.root, uri)))
            return real(epoch)

        with mock.patch.object(renditions, "_retire", probe):
            renditions.withdraw(self.root)
        self.assertEqual(seen, [("FileNotFoundError", before)])
        self.assertEqual(answer(self.root, uri), before)

    def test_the_directories_of_a_publication_are_durable_before_its_commit(self):
        """A committed record must never name an entry that a power loss could still take away: the track folders
        (of the staged epoch, or of the current one for a slide) are made durable before the commit step."""
        for label, change, commit in (("new epoch", lambda: write_window(self.root, 0, [0, 1], 1), "_swap"),
                                      ("slide", lambda: write_window(self.root, 1, [1, 2], 0), "_commit")):
            with self.subTest(label):
                self.tearDown()
                self.setUp()
                change()
                events = []
                real_sync, real_commit = renditions._fsync_dir, getattr(renditions, commit)

                def sync(path, real=real_sync):
                    events.append(("sync", Path(path).name))
                    return real(path)

                def commit_step(*args, real=real_commit, **kwargs):
                    if commit == "_swap" or Path(args[0]).name == ".window":
                        events.append(("commit", None))
                    return real(*args, **kwargs)

                with mock.patch.object(renditions, "_fsync_dir", sync), mock.patch.object(renditions, commit, commit_step):
                    self.assertEqual(self.publish(), 2)
                before = events[: events.index(("commit", None))]
                for folder in ("v", "a0", "a1"):
                    self.assertIn(("sync", folder), before, f"{label}: {folder} is made durable before the commit")

    def test_a_failed_fsync_of_a_track_folder_before_the_commit_is_an_ordinary_failure(self):
        before = window_path(self.root).read_bytes()
        master = answer(self.root, "master.m3u8")
        real = renditions._fsync_dir

        def sync(path):
            if Path(path).name == "a0":
                raise renditions.DurabilityError("injected")
            return real(path)

        write_window(self.root, 1, [1, 2], 0)
        with mock.patch.object(renditions, "_fsync_dir", sync):
            with self.assertRaises(OSError):
                self.publish()
        self.assertEqual(window_path(self.root).read_bytes(), before)
        self.assertEqual(answer(self.root, "master.m3u8"), master)
        assert_whole(self, self.root)

    def test_a_retired_epoch_that_cannot_be_removed_is_reported_not_forgotten(self):
        write_window(self.root, 0, [0, 1], 1)
        self.assertEqual(self.publish(), 2)  # the first epoch is retired now
        old = self.root / self.epoch
        with mock.patch.object(renditions.shutil, "rmtree", side_effect=OSError(errno.EACCES, "injected")):
            with self.assertRaises(renditions.RecoveryError):
                renditions.reap(self.root, grace=0)
        self.assertTrue(old.is_dir())
        renditions.reap(self.root, grace=0)
        self.assertFalse(old.exists())

    def test_the_retirement_is_durable_before_the_announcement_goes(self):
        write_window(self.root, 0, [0, 1], 1)
        order = []
        real = renditions._fsync_dir
        old = self.root / self.epoch

        def spy(path):
            if Path(path) == old and ((old / renditions.RETIRED).exists() or (old / renditions.RETIRING).exists()):
                order.append(((old / renditions.RETIRED).exists(), (old / renditions.RETIRING).exists()))
            return real(path)

        with mock.patch.object(renditions, "_fsync_dir", spy):
            self.assertEqual(self.publish(), 2)
        self.assertEqual(order[0], (False, True), "the announcement is durable before the pointer moves")
        self.assertIn((True, True), order, "`.retired` is durable while `.retiring` still exists")
        self.assertEqual(order[-1], (True, False), "and the removal of the announcement is made durable too")


class ListingsAndMarkers(Published):
    """PROXY-RENDITION-17: a directory listing that fails is never an empty directory (no evidence is deleted that
    the recovery could not see), and a reader never loses the proof that an epoch was committed while it is replaced."""

    def partial_restore(self):
        """The newer ledger `.ledger-2` is left behind while window, ledger and mark of the older state come back."""
        write_window(self.root, 0, [0, 1, 2], 0)
        self.assertEqual(self.publish(), 2)
        folder = self.root / self.epoch
        window = folder / renditions.WINDOW
        ledger = folder / json.loads(window.read_bytes())["ledger"]["file"]
        mark = self.root / renditions.STATE
        snapshot = {path: path.read_bytes() for path in (window, ledger, mark)}
        write_window(self.root, 0, [0, 1, 2, 3], 0)
        self.assertEqual(self.publish(), 2)
        uri = f"{self.epoch}/a0/000000002.ts"
        before = answer(self.root, uri)
        for path, data in snapshot.items():
            path.write_bytes(data)
        newer = sorted(p.name for p in folder.glob(".ledger-*") if p.name > ledger.name)
        self.assertTrue(newer)
        return folder, uri, before, newer

    def tree(self, folder):
        return sorted(str(p.relative_to(folder)) for p in folder.rglob("*"))

    def test_a_listing_that_fails_during_recovery_deletes_nothing_and_the_retry_is_safe(self):
        for where in ("epoch", "track", "root"):
            for fault in (errno.EIO, errno.EACCES):
                with self.subTest(where=where, errno=errno.errorcode[fault]):
                    self.tearDown()
                    self.setUp()
                    folder, uri, before, newer = self.partial_restore()
                    target = {"epoch": folder, "track": folder / "a0", "root": self.root}[where]
                    seen_before = self.tree(folder)
                    real, hits = os.scandir, []

                    def failing(path, target=target, fault=fault):
                        if isinstance(path, (str, os.PathLike)) and Path(path) == target and not hits:
                            hits.append(path)
                            raise OSError(fault, "injected listing failure")
                        return real(path)

                    with mock.patch.object(os, "scandir", failing):
                        with self.assertRaises(renditions.RecoveryError):
                            renditions.reap(self.root)
                    self.assertEqual(len(hits), 1, "the listing was reached")
                    if where == "root":
                        # the root is listed after the repair: the newer ledgers may be gone by then, but only because
                        # the uncertainty they stood for was already recorded durably in the mark
                        marks = json.loads((self.root / renditions.STATE).read_text())
                        self.assertGreaterEqual(marks[self.epoch], 3)
                    else:  # nothing may be removed before a listing that failed
                        for name in newer:
                            self.assertTrue((folder / name).is_file(), f"{name} is evidence and stays")
                        self.assertEqual(self.tree(folder), seen_before)
                    renditions.reap(self.root)  # the retry works and is idempotent
                    renditions.reap(self.root)
                    write_window(self.root, 0, [0, 1, 2], lambda i: int(i == 2))
                    self.assertEqual(self.publish(), 2)
                    self.assertNotEqual(epoch_of(self.root), self.epoch, "the uncertainty was recorded: a new epoch")
                    self.assertIn(answer(self.root, uri), ("FileNotFoundError", "Expired", before))

    def test_a_reap_whose_epoch_listing_fails_is_a_recovery_error(self):
        write_window(self.root, 0, [0, 1], 1)
        self.assertEqual(self.publish(), 2)
        old = self.root / self.epoch
        real = os.scandir
        failures = []

        def failing(path):
            frame, inside = sys._getframe(1), False
            while frame is not None:
                inside = inside or frame.f_code.co_name == "_reap"
                frame = frame.f_back
            if isinstance(path, (str, os.PathLike)) and Path(path) == self.root and inside and not failures:
                failures.append(path)
                raise OSError(errno.EIO, "injected")
            return real(path)

        with mock.patch.object(os, "scandir", failing):
            with self.assertRaises(renditions.RecoveryError):
                renditions._reap(self.root, 0)
        self.assertTrue(old.is_dir())

    def test_the_proof_of_a_commit_is_found_in_every_state_of_the_markers(self):
        epoch = self.root / "ep-1-1"
        epoch.mkdir()
        fd = os.open(epoch, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        for retiring, retired, expected in ((False, False, False), (True, False, True), (True, True, True),
                                            (False, True, True)):
            for name, present in ((renditions.RETIRING, retiring), (renditions.RETIRED, retired)):
                (epoch / name).unlink(missing_ok=True)
                if present:
                    (epoch / name).write_text("1")
            self.assertEqual(renditions._was_committed(fd, "ep-1-1", None), expected, (retiring, retired))

    def test_a_reader_never_loses_the_proof_between_the_two_markers(self):
        """The writer is stopped before it writes `.retired`; the reader is stopped when it looks for `.retired` and
        only then the writer goes on, so that `.retiring` disappears between the reader's two looks."""
        import threading
        from concurrent.futures import ThreadPoolExecutor

        uri = f"{self.epoch}/a0/000000000.ts"
        before = answer(self.root, uri)
        write_window(self.root, 0, [0, 1], 1)
        ready, resume = threading.Event(), threading.Event()
        real_stat, real_retire = os.stat, renditions._retire

        def wait_before(folder):
            ready.set()
            self.assertTrue(resume.wait(10))
            real_retire(folder)

        def pause(path, *args, **kwargs):
            try:
                return real_stat(path, *args, **kwargs)
            except FileNotFoundError:
                if path == renditions.RETIRED:  # the reader is looking for `.retired` right now: let the writer finish
                    resume.set()
                    self.assertEqual(future.result(timeout=10), 2)
                raise

        with ThreadPoolExecutor(1) as executor, mock.patch.object(renditions, "_retire", wait_before):
            future = executor.submit(self.publish)
            self.assertTrue(ready.wait(10))
            self.assertEqual(answer(self.root, uri), before)
            with mock.patch.object(os, "stat", pause):
                try:
                    self.assertEqual(answer(self.root, uri), before, "no gap between the two markers")
                finally:
                    resume.set()
            self.assertEqual(future.result(timeout=10), 2)
        self.assertEqual(answer(self.root, uri), before)

    def test_a_reader_is_refused_the_new_epoch_while_the_pointer_has_not_moved(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        write_window(self.root, 0, [0, 1], 1)
        ready, resume = threading.Event(), threading.Event()
        real_swap = renditions._swap

        def wait_before(root, epoch):
            ready.set()
            self.assertTrue(resume.wait(10))
            return real_swap(root, epoch)

        with ThreadPoolExecutor(1) as executor, mock.patch.object(renditions, "_swap", wait_before):
            future = executor.submit(self.publish)
            self.assertTrue(ready.wait(10))
            try:
                new = [p.name for p in self.root.iterdir() if p.name.startswith("ep-") and p.name != self.epoch]
                self.assertEqual(len(new), 1)
                for relative in (f"{new[0]}/v.m3u8", f"{new[0]}/a0/000000000.ts"):
                    self.assertEqual(answer(self.root, relative), "FileNotFoundError", relative)
                self.assertIsInstance(answer(self.root, "master.m3u8"), bytes)
            finally:
                resume.set()
            self.assertEqual(future.result(timeout=10), 2)
        self.assertEqual(epoch_of(self.root), new[0])


if __name__ == "__main__":
    unittest.main()
