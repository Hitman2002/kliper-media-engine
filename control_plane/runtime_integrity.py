"""Bind the approval to the mounted SquashFS and its executable inventory."""

from hashlib import sha256
import json
import os
from pathlib import Path
import stat

from .slot_authority import require


def mounted_image(root, image):
    """Accept one read-only SquashFS loop mount, with no overlaid subtrees."""
    mount = str(root)
    rows = [
        line.split() for line in Path("/proc/self/mountinfo").read_text().splitlines()
    ]
    matches = [r for r in rows if r[4] == mount or r[4].startswith(mount + "/")]
    require(len(matches) == 1)
    row = matches[0]
    require(
        row[3] == "/"
        and "ro" in row[5].split(",")
        and row[row.index("-") + 1] == "squashfs"
    )
    loop = Path("/sys/dev/block") / row[2] / "loop"
    require((loop / "backing_file").read_text().strip() == str(image))
    require(int((loop / "offset").read_text()) == 0)


def verify_runtime(root, approval, trusted):
    """Rehash the complete image and check actual mounted loader, links, libraries and executables."""
    image = root.with_name("runtime.sqfs")
    mounted_image(root, image)
    require(sha256(trusted(image)).hexdigest() == approval["squashfs_sha256"])
    records = json.loads(trusted(root.with_name("runtime.json")))
    digest = sha256()
    for record in sorted(records, key=lambda r: os.fsencode(r[0])):
        digest.update(json.dumps(record, sort_keys=True).encode() + b"\n")
    require(records and digest.hexdigest() == approval["runtime_rootfs"])
    for name, mode, uid, gid, _, content in records:
        if not name.startswith(
            (
                "lib/",
                "usr/lib/",
                "usr/local/lib/",
                "bin/",
                "sbin/",
                "usr/bin/",
                "usr/sbin/",
                "usr/local/bin/",
            )
        ):
            continue
        path = root / name
        st = path.lstat()
        require((st.st_mode, st.st_uid, st.st_gid) == (mode, uid, gid))
        if stat.S_ISLNK(mode):
            require(os.readlink(path) == content)
        elif stat.S_ISREG(mode) and (mode & 0o111 or ".so" in name):
            require(sha256(path.read_bytes()).hexdigest() == content)
