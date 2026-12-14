"""Preflight for local test files: per-file cap, total budget and free space.

The gateway enforces the per-file cap and free-space reserve while running. The
total budget holds because every channel's cap is admitted here up front. Free
space is checked per filesystem. This is a preflight, not a reservation: only a
filesystem quota limits other writers.
"""
import shutil

MAX_FILE_BYTES = 16 << 30  # Same upper bound as the gateway configuration.


def check(files, per_file, budget, reserve):
    """`files` are the planned outputs, one per channel; existing sizes count."""
    if not 188 <= per_file <= MAX_FILE_BYTES:
        raise SystemExit(f"test file limit must be 188..{MAX_FILE_BYTES} bytes")
    if not files or reserve < 0:
        raise SystemExit("invalid test file budget request")
    sizes = [path.stat().st_size if path.exists() else 0 for path in files]
    total = sum(max(per_file, size) for size in sizes)
    if total > budget:
        raise SystemExit(f"test files may reach {total} bytes, over the {budget} byte budget")
    filesystems = {}  # device: [directory, bytes still to be written]
    for path, size in zip(files, sizes):
        entry = filesystems.setdefault(path.parent.stat().st_dev, [path.parent, 0])
        entry[1] += max(per_file - size, 0)
    for directory, growth in filesystems.values():
        free = shutil.disk_usage(directory).free
        if free < growth + reserve:
            raise SystemExit(f"not enough free space for test files on {directory}: "
                             f"need {growth + reserve} bytes, have {free}")
