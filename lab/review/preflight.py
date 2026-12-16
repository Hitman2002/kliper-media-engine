"""Read-only VM candidate inventory. Never installs packages or contacts a daemon."""

import json
import os
from pathlib import Path
import shutil


def inventory():
    """Report only resources visible in this namespace, without host identifiers."""
    flags = set(Path("/proc/cpuinfo").read_text().split())
    available = next(
        int(line.split()[1])
        for line in Path("/proc/meminfo").read_text().splitlines()
        if line.startswith("MemAvailable:")
    )
    return dict(
        cpu_threads=len(os.sched_getaffinity(0)),
        virtualization=sorted(flags & {"svm", "vmx"}),
        kvm=os.access("/dev/kvm", os.R_OK | os.W_OK),
        mem_available_mib=available // 1024,
        disk_free_gib=shutil.disk_usage(Path.home()).free // 2**30,
        tools={
            name: bool(shutil.which(name))
            for name in ("qemu-system-x86_64", "virsh", "virt-install", "qemu-img")
        },
    )


if __name__ == "__main__":
    print(json.dumps(inventory(), indent=2))
