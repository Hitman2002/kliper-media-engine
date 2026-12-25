import shutil, subprocess, sys, os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
SRC = Path("/home/stankovic/Projects/kliper-wt-rend")
OUT = Path(sys.argv[1])
M = [
 ("listing errors suppressed again (glob semantics)", "    with os.scandir(directory) as entries:\n        return sorted(", "    try:\n        entries = os.scandir(directory)\n    except OSError:\n        return []\n    with entries:\n        return sorted("),
 ("markers looked up in the old order", "for marker in (RETIRING, RETIRED):\n        try:\n            os.stat(marker, dir_fd=epoch_fd", "for marker in (RETIRED, RETIRING):\n        try:\n            os.stat(marker, dir_fd=epoch_fd"),
 ("prune deletes before the ledger listing", "    doomed = []\n", "    doomed = []\n    for folder in _link_names(record['tracks']):\n        d0 = epoch / folder\n        if d0.is_dir() and not d0.is_symlink():\n            for n0 in _listing(d0):\n                if n0 not in listed:\n                    (d0 / n0).unlink(missing_ok=True)\n"),
]
TESTS = ["proxy.test_renditions_commit.ListingsAndMarkers"]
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
