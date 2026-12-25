"""PROXY-RENDITION-13 and -15: self-audit of every state transition. A child process publishes (or withdraws) and is killed
before/after the n-th call of every primitive that changes state; then the directory is examined WITHOUT recovery, again
after `reap`, and after one more `publish`. Invariants (checked at all three points):
  I1  what a reader gets through the master is one whole window (all playlists the same, every segment present);
  I2  a segment URI that answered once answers with the same bytes or not at all, for the whole run (playlists slide
      with the Live window by design and are checked by I1 instead);
  I3  an epoch that was never current answers nothing by its explicit URI;
  I4  the mirror of the root names is never the authority: `serve` only returns what the commit record names.
After the kill a stale record (the one before the publication) and its ledger are put back, the name 2 returns with
other bytes and `publish` runs again: I2 must still hold. Run from the repository root:
`PYTHONPATH=. python3 transitions17.py`. Exit code 0 only if every check holds."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from proxy import renditions as r
from proxy.test_renditions_live import NAMES, TRACKS, view, write_window

TARGETS = ("_write", "_replace_text", "_restore", "_commit", "_mark", "_swap", "_retire", "_announce_retirement",
           "_fsync_dir", "_sync_first", "_remove_entry", "_ensure_links", "_finish_withdrawal")
CHILD = """
import os, sys
from proxy import renditions as r
from proxy.test_renditions_live import NAMES
root, target, number, when, action = sys.argv[1:6]
real = getattr(r, target)
calls = [0]
def hook(*a, **k):
    calls[0] += 1
    if calls[0] == int(number) and when == 'before': os._exit(9)
    v = real(*a, **k)
    if calls[0] == int(number) and when == 'after': os._exit(9)
    return v
setattr(r, target, hook)
(r.withdraw(root) if action == 'withdraw' else r.publish(root, names=NAMES))
"""


def sha(d, uri):
    try:
        return hashlib.sha256(r.serve(d, uri)[0]).hexdigest()
    except (FileNotFoundError, r.Expired) as error:
        return type(error).__name__


class Run:
    problems = []
    checks = 0


def seen_uris(d):
    """Every explicit URI an epoch directory could be asked for."""
    out = []
    for epoch in sorted(Path(d).glob("ep-*")):
        out += [f"{epoch.name}/{t}.m3u8" for t in TRACKS]
        for t in TRACKS:
            if (epoch / t).is_dir():
                out += [f"{epoch.name}/{t}/{p.name}" for p in sorted((epoch / t).iterdir())]
    return out


def record(d, answered):
    """I2: remember every URI that answers; fail if a remembered one answers with other bytes."""
    for uri in seen_uris(d) + list(answered):
        if not uri.endswith(".ts"):
            continue
        now = sha(d, uri)
        if now in ("FileNotFoundError", "Expired"):
            continue
        old = answered.setdefault(uri, now)
        Run.checks += 1
        if old != now:
            Run.problems.append(f"I2 {uri} changed")


def invariants(d, label, answered, current_before):
    record(d, answered)
    try:
        epoch, window = view(d)
    except (FileNotFoundError, r.Expired):
        epoch, window = None, None
    Run.checks += 1
    if window is not None and len({str(v) for v in window.values()}) != 1:
        Run.problems.append(f"I1 {label}: playlists of different windows {window}")
    current = os.readlink(d / ".view") if (d / ".view").is_symlink() else None
    for e in sorted(d.glob("ep-*")):
        if e.name == current or (e / getattr(r, "RETIRED", ".retired")).exists() or (e / getattr(r, "RETIRING", ".retiring")).exists():
            continue
        for uri in (f"{e.name}/v.m3u8", f"{e.name}/a0.m3u8", f"{e.name}/master.m3u8"):
            Run.checks += 1
            if sha(d, uri) not in ("FileNotFoundError", "Expired"):
                Run.problems.append(f"I3 {label}: {uri} of an epoch that never was current answers")
    # I4: poison EVERY mirror file (the playlists and the master of each epoch, and the root names) and ask for each of
    # them through `serve`; whatever is answered must not be the poison. (The earlier control poisoned only one file
    # and then asked for another, so it could not fail.)
    poisoned = [p for e in sorted(d.glob("ep-*")) for p in e.glob("*.m3u8")] + list(d.glob("*.m3u8"))
    poisoned = [p for p in poisoned if p.name != "index.m3u8" and p.is_file() and not p.is_symlink()]
    for path in poisoned:
        if path.is_file() and not path.is_symlink() and path.name != "index.m3u8":
            path.write_text("poisoned mirror\n")
    for e in sorted(d.glob("ep-*")):
        for name in ("master.m3u8", "v.m3u8", "a0.m3u8", "a1.m3u8"):
            for uri in (f"{e.name}/{name}", name):
                Run.checks += 1
                try:
                    body = r.serve(d, uri)[0]
                except (FileNotFoundError, r.Expired):
                    continue
                if b"poisoned" in body:
                    Run.problems.append(f"I4 {label}: the mirror of {uri} is served")
    Run.checks += 1  # the control itself: the poison really is on disk
    if poisoned and not any(p.is_file() and p.read_text() == "poisoned mirror\n" for p in poisoned):
        Run.problems.append(f"I4 {label}: the control did not poison anything")


def scenario(kind):
    t = TemporaryDirectory()
    d = Path(t.name)
    write_window(d, 0, [0, 1], 0)
    if kind == "first publication":
        return t, d, "publish", lambda: write_window(d, 0, [0, 1], 0)
    assert r.publish(d, names=NAMES) == 2
    if kind == "in place":
        return t, d, "publish", lambda: write_window(d, 1, [1, 2], 0)
    if kind == "new epoch":
        return t, d, "publish", lambda: write_window(d, 0, [0, 1], 1)
    return t, d, "withdraw", lambda: None


total = 0
for kind in ("first publication", "in place", "new epoch", "withdrawal"):
    reached = 0
    for target in TARGETS:
        for number in range(1, 40):
            finished = False
            for when in ("before", "after"):
                t, d, action, change = scenario(kind)
                with t:
                    answered = {}
                    record(d, answered)
                    epoch0 = os.readlink(d / ".view") if (d / ".view").is_symlink() else None
                    old_window = ledger = lname = None
                    if epoch0 and (d / epoch0 / getattr(r, "WINDOW", ".window")).exists():
                        old_window = (d / epoch0 / getattr(r, "WINDOW", ".window")).read_bytes()
                        lname = json.loads(old_window)["ledger"]["file"]
                        ledger = (d / epoch0 / lname).read_bytes()
                    change()
                    code = subprocess.run([sys.executable, "-c", CHILD, str(d), target, str(number), when, action],
                                          capture_output=True, env={**os.environ, "PYTHONPATH": os.getcwd()}).returncode
                    if code != 9:
                        finished = True
                        continue
                    reached += 1
                    label = f"{kind}: kill {when} {target} #{number}"
                    invariants(d, label + " (no recovery)", answered, epoch0)
                    try:
                        r.reap(d)
                    except r.RecoveryError as error:
                        Run.problems.append(f"{label}: reap failed {error}")
                    invariants(d, label + " (after reap)", answered, epoch0)
                    if old_window is not None and (d / epoch0).is_dir() and (d / epoch0 / getattr(r, "WINDOW", ".window")).exists():
                        (d / epoch0 / getattr(r, "WINDOW", ".window")).write_bytes(old_window)  # a partial restore of the older record
                        (d / epoch0 / lname).write_bytes(ledger)
                        write_window(d, 1, [1, 2], lambda i: int(i == 2))  # the name 2 returns with other bytes
                    try:
                        r.publish(d, names=NAMES)
                    except (r.RecoveryError, r.SegmentError) as error:
                        pass
                    invariants(d, label + " (restore + publish)", answered, epoch0)
            if finished and number > 1:
                break
    total += reached
    print(f"{kind:18} kill points reached {reached}")
print(f"total kill points {total}, checks {Run.checks}, problems {len(Run.problems)}")
for p in Run.problems[:20]:
    print("PROBLEM", p)
sys.exit(1 if Run.problems else 0)
