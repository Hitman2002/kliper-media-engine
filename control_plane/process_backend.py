"""Slot identity and process verification contract."""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True)
class Target:
    """Stable slot and authorized generation of one channel."""

    slot: int
    channel: UUID
    generation: int | None
    operation: UUID | None = None
    revision: int | None = None
    boot: UUID | None = None


class Backend(Protocol):
    """Implementations must compare ownership again at mutation time."""

    def inspect(self, target: Target) -> str:
        """Return vacant, exited, orphaned, unknown, listening or connecting."""
        ...

    def start(self, target: Target, port: int, mode: str) -> None:
        """Create only in a proven vacant slot, never replace an invocation."""
        ...

    def stop(self, target: Target) -> None:
        """Stop only the exact invocation recorded for this generation."""
        ...


class JobPending(Exception):
    """A known Stop job is draining. Retain authorization and the lease."""


class BackendError(Exception):
    """One slot cannot provide trustworthy process evidence."""


class Unavailable(BackendError):
    """Evidence could not be obtained in time. Retry later, never quarantine, never repeat a Start."""


class IdentityMismatch(BackendError):
    """The observed process provably differs from the recorded identity."""
