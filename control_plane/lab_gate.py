"""Lab lifecycle gate. An environment flag only requests the lab. It never enables it.

Every independent condition must hold on every check: the request flag, a root-owned guest
identity marker bound to this machine id, a hypervisor-virtualised QEMU guest, and the
signed-off artifact marker with a read-only verified root. Failing any one keeps public HTTP 501.
"""

from hashlib import sha256
import json
from pathlib import Path

from .process_backend import BackendError
from .systemd_slot import verify_artifact, trusted

GUEST = Path("/etc/kliper-lab/guest.json")
MACHINE_ID = Path("/etc/machine-id")
CPUINFO = Path("/proc/cpuinfo")
VENDOR = Path("/sys/class/dmi/id/sys_vendor")


def guest_identity():
    """The marker must name exactly this machine, and must not be writable by non-root."""
    marker = json.loads(trusted(GUEST))
    machine = MACHINE_ID.read_text().strip()
    return (
        marker.get("lab") is True
        and marker.get("slot") == 1
        and bool(machine)
        and marker.get("machine_id_sha256") == sha256(machine.encode()).hexdigest()
    )


def virtualised():
    """A QEMU guest under a hypervisor. Bare metal, including this development host, fails."""
    flags = [
        line for line in CPUINFO.read_text().splitlines() if line.startswith("flags")
    ]
    return (
        bool(flags)
        and all(" hypervisor" in line for line in flags)
        and VENDOR.read_text().strip() == "QEMU"
    )


def artifact():
    return bool(verify_artifact())


class LabGate:
    """Evaluate every probe on each call. A probe that raises counts as a refusal."""

    PROBES = (guest_identity, virtualised, artifact)

    def __init__(self, requested, probes=None):
        self.requested = bool(requested)
        self.probes = tuple(probes) if probes is not None else self.PROBES

    def active(self):
        if not self.requested:
            return False
        for probe in self.probes:
            try:
                if not probe():
                    return False
            except (BackendError, OSError, ValueError, KeyError, TypeError):
                return False
        return True
