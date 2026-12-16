"""Read-only validation of our fixed local two-file qcow2 chain before QEMU."""

from pathlib import Path
import json
import subprocess
import sys


def check(directory):
    """Reject foreign backing files before walking the chain."""
    if directory.resolve() != directory:
        raise ValueError("indirect disk path")
    base = directory / "base.qcow2"
    for disk in (base, directory / "lab01.qcow2"):
        if disk.is_symlink() or not disk.is_file():
            raise ValueError("invalid disk")
        info = json.loads(
            subprocess.check_output(
                ["qemu-img", "info", "-f", "qcow2", "--output=json", disk]
            )
        )
        if (
            info["virtual-size"] != 20 * 1024**3
            or info["dirty-flag"]
            or info["format-specific"]["data"].get("corrupt")
            or "data-file" in info["format-specific"]["data"]
        ):
            raise ValueError("unexpected disk")
        expected = None if disk == base else str(base)
        if (
            info.get("backing-filename") != expected
            or info.get("full-backing-filename") != expected
        ):
            raise ValueError("wrong backing chain")
        if expected and info.get("backing-filename-format") != "qcow2":
            raise ValueError("wrong format")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
