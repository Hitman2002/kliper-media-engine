"""Offline candidate checks. Never execute, extract, approve or install an image."""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


def digest(path):
    """Stream a SHA-256 digest of one regular file."""
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("regular file required")
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def descriptor(layout, desc):
    """Verify content, algorithm and length before parsing."""
    name = desc["digest"]
    if not re.fullmatch("sha256:[0-9a-f]{64}", name):
        raise ValueError("unexpected digest")
    path = layout / "blobs" / "sha256" / name[7:]
    if path.stat().st_size != desc["size"] or digest(path) != name[7:]:
        raise ValueError("OCI digest or size mismatch")
    return path


def inventory(root):
    """Hash sorted metadata without following links. Reject privileged regular files."""
    h = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda p: os.fsencode(p.relative_to(root))):
        st = path.lstat()
        mode = st.st_mode
        attrs = {
            name: os.getxattr(path, name, follow_symlinks=False).hex()
            for name in os.listxattr(path, follow_symlinks=False)
        }
        if "security.capability" in attrs:
            raise ValueError("capability")
        if stat.S_ISREG(mode):
            if mode & 0o6000 or (mode & 0o111 and mode & 0o022):
                raise ValueError("privileged or writable executable")
            content = digest(path)
        elif stat.S_ISLNK(mode):
            content = os.readlink(path)
            if not path.resolve().is_relative_to(root.resolve()):
                raise ValueError("outside root")
        elif stat.S_ISDIR(mode):
            content = None
        else:
            raise ValueError("unexpected inode")
        h.update(
            json.dumps(
                [
                    str(path.relative_to(root)),
                    mode,
                    st.st_uid,
                    st.st_gid,
                    attrs,
                    content,
                ],
                sort_keys=True,
            ).encode()
            + b"\n"
        )
    return h.hexdigest()


def candidate(layout, root, second, media, source):
    """Collect evidence only. Signed policy and provenance comparison remain external."""
    if root.samefile(second) or not re.fullmatch("[0-9a-f]{40}", source):
        raise ValueError("independent roots and SHA required")
    entries = json.loads((layout / "index.json").read_text())["manifests"]
    (entry,) = [
        e
        for e in entries
        if e.get("platform", {}).get("architecture") == "amd64"
        and e["platform"]["os"] == "linux"
    ]
    manifest = json.loads(descriptor(layout, entry).read_bytes())
    config = json.loads(descriptor(layout, manifest["config"]).read_bytes())
    for layer in manifest["layers"]:
        descriptor(layout, layer)
    labels = config["config"]["Labels"]
    if (
        labels["io.kliper.source-sha"] != source
        or labels["io.kliper.test-hooks"] != "0"
    ):
        raise ValueError("untrusted labels")
    tree = inventory(root)
    if tree != inventory(second):
        raise ValueError("rootfs mismatch")
    elf = root / "usr/local/bin/kliper-gateway"
    if (
        not elf.resolve().is_relative_to(root.resolve())
        or elf.stat().st_uid != 0
        or not elf.stat().st_mode & 0o111
    ):
        raise ValueError("untrusted executable")
    binary = digest(elf)
    headers = subprocess.check_output(
        ["readelf", "-l", "-d", str(elf.resolve())], text=True
    )
    for name in ("/lib/ld-musl-x86_64.so.1", "libsrt.so.1.5", "libjansson.so.4"):
        if name not in headers or not any(
            p.is_file() for p in root.rglob(Path(name).name)
        ):
            raise ValueError("loader or dependency absent")
    return dict(
        decision="NO-GO",
        source=source,
        manifest=entry["digest"],
        config=manifest["config"]["digest"],
        layers=[x["digest"] for x in manifest["layers"]],
        rootfs=tree,
        elf=binary,
        mediamtx=digest(media),
    )


if __name__ == "__main__":
    print(json.dumps(candidate(*map(Path, sys.argv[1:5]), sys.argv[5]), indent=2))
