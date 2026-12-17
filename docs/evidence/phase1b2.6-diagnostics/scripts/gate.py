"""Read-only: the artifact checks of the first Start, with in-memory values and no marker file."""
from hashlib import sha256
from control_plane import systemd_slot
from control_plane.lab_gate import virtualised
from control_plane.runtime_integrity import verify_runtime

approval = {"squashfs_sha256": "b514f5fdcac0af9b3ffc1e911073c182e30c426562d317dc62d24c9c0f47e500", "runtime_rootfs": "7aff1ed1fb11a1802b41e4ea153d5405de92e805ff3340e8d05db0b32e5fa956"}
for name, check in {
    "virtualised": lambda: virtualised() or 1 / 0,
    "fragment": lambda: systemd_slot.trusted(systemd_slot.FRAGMENT),
    "binary": lambda: systemd_slot.trusted(systemd_slot.BINARY),
    "runtime": lambda: verify_runtime(systemd_slot.ROOT, approval, systemd_slot.trusted),
}.items():
    try:
        check()
        print(name, "ok")
    except Exception as error:
        print(name, "FAILED", type(error).__name__, getattr(error, "filename", "") or "")
