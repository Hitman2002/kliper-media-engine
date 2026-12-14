"""Preflight for local test files: per-file cap, total budget and free space.

The gateway enforces the per-file cap and free-space reserve while running. The
total budget holds because every channel's cap is admitted here up front.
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
    needed = sum(max(per_file - size, 0) for size in sizes) + reserve
    free = shutil.disk_usage(files[0].parent).free
    if free < needed:
        raise SystemExit(f"not enough free space for test files: need {needed} bytes, have {free}")
