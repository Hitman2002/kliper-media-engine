"""In-memory slot model for tests. No host operations or network connections."""

from uuid import uuid4
from .process_backend import BackendError


class SimulatedBackend:
    """Keep simulated manifests across worker instances, separate from live IDs."""

    def __init__(self):
        self.manifests = {}
        self.live = {}
        self.exits = set()
        self.busy = set()
        self.unconfirmed = set()
        self.stale = set()
        self.starts = []

    def inspect(self, target):
        """Require the recorded invocation and an empty slot for exit proof."""
        manifest = self.manifests.get(target)
        actual = self.live.get(target.slot)
        if actual is None:
            if manifest is None:
                return "vacant"
            return "exited" if target in self.exits else "orphaned"
        if not manifest or manifest[0] != actual:
            return "orphaned"
        if target.slot in self.stale:
            return "unknown"
        return "listening" if manifest[2] == "listener" else "connecting"

    def start(self, target, port, mode):
        """Simulate a launch attempt, including a deterministic bind failure."""
        if self.inspect(target) != "vacant" or target.generation is None:
            raise BackendError("slot occupied")
        invocation = uuid4()
        self.manifests[target] = (invocation, port, mode)
        self.starts.append(target)
        if port in self.busy:
            self.exits.add(target)
        else:
            self.live[target.slot] = invocation

    def stop(self, target):
        """An unconfirmed stop leaves the simulated slot occupied."""
        if target.slot not in self.unconfirmed and self.inspect(target) in (
            "listening",
            "connecting",
            "unknown",
        ):
            self.crash(target)

    def crash(self, target):
        """Record exit of exactly the expected invocation."""
        if (
            target.slot not in self.live
            or self.live[target.slot] != self.manifests[target][0]
        ):
            raise BackendError("identity mismatch")
        del self.live[target.slot]
        self.exits.add(target)
