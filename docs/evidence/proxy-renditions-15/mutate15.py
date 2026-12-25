import shutil, subprocess, sys, os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
SRC = Path("/home/stankovic/Projects/kliper-wt-rend")
OUT = Path(sys.argv[1])
M = [
 ("candidate not validated before commit", "if (len(window_text.encode()) > MAX_RECORD", "if False and (len(window_text.encode()) > MAX_RECORD"),
 ("record without mark accepted / mark far above accepted", "marks is None or marks.get(name) not in (body[\"seq\"], body[\"seq\"] + 1)", "marks is None or marks.get(name, 0) > body[\"seq\"] + 1"),
 ("window completeness not checked by recovery/publish", "if record is not None and not _window_complete(epoch_fd, record):", "if False:"),
 ("window completeness not checked by serve", "if not _window_complete(epoch_fd, record, None if inner == \"master.m3u8\" else inner[:-5]):", "if False:"),
 ("newer ledger not recorded before prune", "if later and not record[\"ambiguous\"]:", "if False:"),
 ("retention counted from the announcement", "_write_text(retired, str(time.time_ns()))\n            _fsync_dir(epoch)", "_write_text(retired, (_read_bytes(marker) or str(time.time_ns()).encode()).decode())\n            _fsync_dir(epoch)"),
 ("retired marker not durable before announcement removal", "_write_text(retired, str(time.time_ns()))\n            _fsync_dir(epoch)", "_write_text(retired, str(time.time_ns()))"),
 ("announcement not durable before the pointer moves", "_sync_first(epoch)  # durable before `.view` can move", "pass  # durable before `.view` can move"),
 ("stage directories not durable before rename", "    for folder in folders:  # the entries of every directory of the epoch are durable before it can become current\n        _sync_first(stage / folder)\n    _sync_first(stage)\n", ""),
 ("new names not durable before the record", "    for folder in folders:  # the new names are durable before the record that lists them can be\n        _sync_first(current / folder)\n", ""),
 ("first epoch without mark", "transaction.do(lambda: _mark(root, epoch_dir.name, 1)", "transaction.do(lambda: None"),
 ("unreadable retired marker read as absent", "retired = int((entry / RETIRED).read_text())\n                if retired < 0:", "retired = int((entry / RETIRED).read_text()) if False else 0\n                if retired < 0:"),
 ("view removed before the epoch is retired", "    if epoch is not None:\n        _retire(root / epoch)\n    (root / VIEW).unlink(missing_ok=True)", "    (root / VIEW).unlink(missing_ok=True)\n    if epoch is not None:\n        _retire(root / epoch)"),
 ("reap errors swallowed", "shutil.rmtree(entry)\n        except (OSError, ValueError) as error:\n            raise RecoveryError", "shutil.rmtree(entry, ignore_errors=True)\n        except (ValueError,) as error:\n            raise RecoveryError"),
 ("ENDLIST twice accepted", "if ended or line != \"#EXT-X-ENDLIST\" or extinf is not None or discontinuity:", "if False:"),
]
TESTS = ["proxy.test_renditions_commit", "proxy.test_renditions_epochs"]
def run(i):
    label, old, new = M[i]
    d = OUT / f"m{i}"
    if d.exists(): shutil.rmtree(d)
    shutil.copytree(SRC / "proxy", d / "proxy", ignore=shutil.ignore_patterns("__pycache__", "browser"))
    shutil.copytree(SRC / ".github", d / ".github")
    p = d / "proxy" / "renditions.py"
    s = p.read_text()
    if s.count(old) != 1:
        return i, label, f"PATTERN COUNT {s.count(old)}"
    p.write_text(s.replace(old, new))
    r = subprocess.run([sys.executable, "-m", "unittest", "-f", *TESTS], cwd=d, capture_output=True, text=True, timeout=1500,
                       env={**os.environ, "PYTHONPATH": str(d)})
    tail = [l for l in r.stderr.splitlines() if l.startswith(("FAIL:", "ERROR:", "FAILED", "OK"))]
    return i, label, ("KILLED " if r.returncode else "SURVIVED ") + (tail[0] if tail else "")
ONLY = [int(x) for x in sys.argv[2:]] or range(len(M))
with ThreadPoolExecutor(4) as ex:
    for i, label, res in ex.map(run, ONLY):
        print(f"{i:2} {label}: {res}", flush=True)
