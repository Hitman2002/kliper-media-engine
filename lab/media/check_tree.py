"""Recompute inventory directly from unsquashfs pseudo output, without root or mounting."""

import hashlib
import json
from pathlib import Path
import stat
import sys

from lab.review.artifact_check import canonical


def inventory(pseudo):
    """Understand only the three entry types found in this Alpine candidate."""
    meta, data = pseudo.read_bytes().split(
        b"#\n# START OF DATA - DO NOT MODIFY\n#\n", 1
    )
    lines = meta.decode().splitlines()
    if lines[0] != "/ D 0 755 0 0":
        raise ValueError("root metadata")
    records = []
    for line in lines[1:]:
        path, kind, _, mode, uid, gid, *more = line.split()
        content = None
        if kind == "R":
            size, offset, _ = map(int, more)
            content = hashlib.sha256(data[offset : offset + size]).hexdigest()
        elif kind == "S":
            content = more[0]
        flags = dict(R=stat.S_IFREG, D=stat.S_IFDIR, S=stat.S_IFLNK)[kind]
        records.append([path, int(mode, 8) | flags, int(uid), int(gid), {}, content])
    return canonical(records)


if __name__ == "__main__":
    digest = inventory(Path(sys.argv[1]))
    if digest != json.loads(Path(sys.argv[2]).read_text())["runtime_rootfs"]:
        raise SystemExit("different rootfs inventory")
    print(digest)
