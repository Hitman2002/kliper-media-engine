"""Run on Python 3.12 from the exported candidate with PYTHONPATH=. python3 <file>."""
import errno
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from proxy import renditions as r
from proxy.test_renditions_live import write_window, view


def partial_restore(root, fault):
    write_window(root, 0, [0, 1], 0)
    assert r.publish(root) == 2
    epoch = view(root)[0]
    folder = root / epoch
    uri = f"{epoch}/a0/000000002.ts"
    window = folder / r.WINDOW
    ledger = folder / json.loads(window.read_bytes())["ledger"]["file"]
    mark = root / r.STATE
    snapshot = {p: p.read_bytes() for p in (window, ledger, mark)}
    write_window(root, 0, [0, 1, 2], 0)
    assert r.publish(root) == 2
    before = r.serve(root, uri)[0]
    for path, data in snapshot.items():
        path.write_bytes(data)
    assert (folder / ".ledger-2").is_file()
    scan = os.scandir
    hits = []

    def once(path):
        if fault and path == folder and not hits:
            hits.append(path)
            raise OSError(fault, "scandir")
        return scan(path)

    with patch.object(os, "scandir", once):
        try:
            r.reap(root)
            result = "success"
        except r.RecoveryError:
            result = "RecoveryError"
    assert len(hits) == int(bool(fault))
    print(errno.errorcode.get(fault, "control"), result, "newer ledger exists", (folder / ".ledger-2").exists())
    write_window(root, 0, [0, 1, 2], lambda i: int(i == 2))
    assert r.publish(root) == 2
    try:
        after = r.serve(root, uri)[0]
    except (FileNotFoundError, r.Expired):
        after = None
    print("same epoch", view(root)[0] == epoch, "same URI changed", after is not None and after != before)
    return after is not None and after != before


def concurrent_read(root):
    write_window(root, 0, [0, 1], 0)
    assert r.publish(root) == 2
    uri = view(root)[0] + "/a0/000000000.ts"
    before = r.serve(root, uri)[0]
    write_window(root, 0, [0, 1], 1)
    ready = threading.Event()
    resume = threading.Event()
    stat = os.stat
    retire = r._retire

    def wait_before(folder):
        ready.set()
        assert resume.wait(10)
        retire(folder)

    def pause(path, *args, **kwargs):
        try:
            return stat(path, *args, **kwargs)
        except FileNotFoundError:
            if path == r.RETIRED:
                resume.set()
                assert future.result(timeout=10) == 2
            raise

    with ThreadPoolExecutor(1) as executor, patch.object(r, "_retire", wait_before):
        future = executor.submit(r.publish, root)
        assert ready.wait(10)
        assert r.serve(root, uri)[0] == before
        with patch.object(os, "stat", pause):
            try:
                assert r.serve(root, uri)[0] == before
                failed = False
            except FileNotFoundError:
                failed = True
            finally:
                resume.set()
        assert future.result(timeout=10) == 2
        assert r.serve(root, uri)[0] == before
        print("read before and after OK, intermediate FileNotFoundError", failed)
        return failed


failures = []
for error in (0, errno.EIO, errno.EACCES):
    with TemporaryDirectory() as directory:
        failures.append(partial_restore(Path(directory), error))
for repeat in range(3):
    with TemporaryDirectory() as directory:
        failures.append(concurrent_read(Path(directory)))
raise SystemExit(int(any(failures)))
