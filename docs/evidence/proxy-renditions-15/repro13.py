"""PROXY-RENDITION-13: reproductions of N1, N4, N5 and the time consistency, runnable on the previous candidate
(c432846) and on this one. Run from the repository root: `PYTHONPATH=. python3 repro13.py`.
Every line is one observed fact; `PROBLEM` marks behaviour the review asked to remove."""
import errno
import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from proxy import renditions as r
from proxy.test_renditions_live import NAMES, write_window


def get(d, uri):
    try:
        return hashlib.sha256(r.serve(d, uri)[0]).hexdigest()[:12]
    except (FileNotFoundError, r.Expired) as error:
        return type(error).__name__


def epoch_of(d):
    return os.readlink(Path(d) / ".view")


def publish(d):
    return r.publish(d, names=NAMES)


CHILD = """
import os, sys
from proxy import renditions as r
from proxy.test_renditions_live import NAMES
root, target, when = sys.argv[1:4]
real = getattr(r, target)
def hook(*a, **k):
    if when == 'before': os._exit(92)
    v = real(*a, **k); os._exit(92)
setattr(r, target, hook)
r.publish(root, names=NAMES)
"""


def killed(d, target, when):
    return subprocess.run([sys.executable, "-c", CHILD, str(d), target, when], capture_output=True,
                          env={**os.environ, "PYTHONPATH": os.getcwd()}).returncode


def fresh(start_ids=(0, 1)):
    t = TemporaryDirectory()
    d = Path(t.name)
    write_window(d, 0, list(start_ids), 0)
    assert publish(d) == 2
    return t, d


print("== N1: interruption around the commit, then a partial restore of the old record, then the name 2 returns with other bytes")
for target, when in (("_mark", "before"), ("_mark", "after"), ("_commit", "before"), ("_commit", "after")):
    t, d = fresh()
    with t:
        e = epoch_of(d)
        w = d / e / ".window"
        old = w.read_bytes()
        lname = json.loads(old)["ledger"]["file"]
        ledger = (d / e / lname).read_bytes()
        uri = f"{e}/a0/000000002.ts"
        write_window(d, 1, [1, 2], 0)
        rc = killed(d, target, when)
        if target == "_mark" and rc != 92:  # the previous candidate raised the mark after the commit
            rc = rc
        try:
            r.reap(d)
        except r.RecoveryError as error:
            print("  reap:", error)
        first = get(d, uri)
        w.write_bytes(old)
        (d / e / lname).write_bytes(ledger)
        write_window(d, 1, [1, 2], lambda i: int(i == 2))
        try:
            publish(d)
        except Exception as error:  # noqa: BLE001
            print("  publish:", type(error).__name__)
        second = get(d, uri)
        # only a URI that has answered is protected: it must answer with the same bytes or not at all
        problem = first not in ("FileNotFoundError", "Expired") and second not in ("FileNotFoundError", "Expired") and first != second
        print(f"  kill {when:6} {target:8} rc={rc} before restore {first} after restore+republish {second} same epoch {epoch_of(d) == e}",
              "PROBLEM" if problem else "ok")

print("== N5: an epoch that was never committed, read by its explicit URI")
for scenario in ("first publication, swap refused", "first publication, killed before the swap, after reap",
                 "replacement, swap refused", "replacement, killed before the swap, after reap"):
    with TemporaryDirectory() as tmp:
        d = Path(tmp)
        write_window(d, 0, [0, 1], 0)
        if scenario.startswith("replacement"):
            assert publish(d) == 2
            old = epoch_of(d)
            write_window(d, 0, [0, 1], 1)
        seen = []
        real = r._swap

        def probe(root, epoch):
            seen.append((get(root, f"{epoch.name}/v.m3u8"), get(root, f"{epoch.name}/a0/000000000.ts")))
            raise OSError(errno.EIO, "swap refused")

        if "refused" in scenario:
            with mock.patch.object(r, "_swap", probe):
                try:
                    publish(d)
                except OSError:
                    pass
            cand = [p.name for p in d.glob("ep-*") if not scenario.startswith("replacement") or p.name != old]
            after = [(get(d, f"{c}/v.m3u8"), get(d, f"{c}/a0/000000000.ts")) for c in cand]
            print(f"  {scenario}: before the swap {seen} after the failure {after}",
                  "PROBLEM" if any(x != "FileNotFoundError" for pair in seen + after for x in pair) else "ok")
        else:
            rc = killed(d, "_swap", "before")
            cand = [p.name for p in d.glob("ep-*") if not scenario.startswith("replacement") or p.name != old]
            before_reap = [(get(d, f"{c}/v.m3u8"), get(d, f"{c}/a0/000000000.ts")) for c in cand]
            r.reap(d)
            after_reap = [(get(d, f"{c}/v.m3u8"), get(d, f"{c}/a0/000000000.ts")) for c in cand]
            bad = any(x not in ("FileNotFoundError", "Expired") for pair in before_reap + after_reap for x in pair)
            print(f"  {scenario}: rc={rc} kept dirs {len(cand)} before reap {before_reap} after reap {after_reap}", "PROBLEM" if bad else "ok")
        if scenario.startswith("replacement"):
            print("    committed previous epoch still answers:", get(d, f"{old}/v.m3u8"), get(d, f"{old}/a0/000000000.ts"))

print("== N5: previous epoch during its retention (kill after the swap, before it is retired)")
t, d = fresh()
with t:
    old = epoch_of(d)
    before = get(d, f"{old}/a0/000000000.ts")
    write_window(d, 0, [0, 1], 1)
    rc = killed(d, "_retire", "before")
    r.reap(d)
    print(f"  rc={rc} new epoch current {epoch_of(d) != old}; replaced epoch answers {get(d, f'{old}/a0/000000000.ts')} (before {before})")

print("== N4: a failed fsync of a directory")
real_fsync = os.fsync
for kind in ("in place", "new epoch", "withdrawal"):
    t, d = fresh()
    with t:
        count = [0]

        def counting(fd, real=real_fsync):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                count[0] += 1
            return real(fd)

        def change():
            if kind == "in place":
                write_window(d, 1, [1, 2], 0)
            elif kind == "new epoch":
                write_window(d, 0, [0, 1], 1)

        change()
        with mock.patch.object(os, "fsync", counting):
            publish(d) if kind != "withdrawal" else r.withdraw(d)
        total = count[0]
    outcomes = []
    for n in range(1, total + 1):
        t, d = fresh()
        with t:
            change()
            calls = [0]

            def failing(fd, real=real_fsync, n=n):
                if stat.S_ISDIR(os.fstat(fd).st_mode):
                    calls[0] += 1
                    if calls[0] == n:
                        raise OSError(errno.EIO, "injected")
                return real(fd)

            try:
                with mock.patch.object(os, "fsync", failing):
                    publish(d) if kind != "withdrawal" else r.withdraw(d)
                outcomes.append("returned normally")
            except Exception as error:  # noqa: BLE001
                outcomes.append(type(error).__name__)
    swallowed = outcomes.count("returned normally")
    print(f"  {kind}: {total} directory fsyncs, outcome when #n fails: {outcomes}", f"PROBLEM ({swallowed} swallowed)" if swallowed else "ok")

print("== time consistency of the playlists of one record (checksum recomputed, so only the meaning is tested)")
t, d = fresh()
with t:
    e = epoch_of(d)
    path = d / e / ".window"
    original = path.read_text()
    for label, track, change in (
        ("media sequence", "a0", lambda x: x.replace("#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-MEDIA-SEQUENCE:8")),
        ("EXTINF", "a1", lambda x: x.replace("#EXTINF:2.000", "#EXTINF:1.000", 1)),
        ("discontinuity", "a0", lambda x: x.replace("#EXTINF", "#EXT-X-DISCONTINUITY\n#EXTINF", 1)),
    ):
        record = json.loads(original)
        record["files"][f"{track}.m3u8"] = change(record["files"][f"{track}.m3u8"])
        record.pop("sha256")
        record["sha256"] = r._sha(r._canonical(record))
        path.write_text(r._canonical(record))
        answer = get(d, f"{e}/{track}.m3u8")
        print(f"  {label}: served {answer}", "PROBLEM" if answer not in ("FileNotFoundError", "Expired") else "ok")
    path.write_text(original)

print("== ledger damaged: serve and recovery")
t, d = fresh()
with t:
    e = epoch_of(d)
    name = json.loads((d / e / ".window").read_text())["ledger"]["file"]
    (d / e / name).write_text("{}")
    print("  serve after the ledger was emptied:", get(d, "master.m3u8"), get(d, f"{e}/a0.m3u8"))
    r.reap(d)
    print("  after reap the view is", "withdrawn" if not (d / ".view").exists() else "still published")
