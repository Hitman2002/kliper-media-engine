"""Two independent disk stores model worker intent and an external slot observer."""

from pathlib import Path
from hashlib import sha256
from uuid import UUID, uuid4
from .manifest import Records
from .process_backend import BackendError

ARTIFACT = sha256(b"kliper-simulation-v1").hexdigest()


def identity(target):
    """Derive nonsecret identity exclusively from the authorized database tuple."""
    return dict(
        slot=target.slot,
        channel=str(target.channel),
        generation=target.generation,
        revision=target.revision,
        operation=str(target.operation),
        boot=str(target.boot),
        unit=f"sim-{target.slot:02d}",
        backend="simulation-v1",
        artifact=ARTIFACT,
    )


class DiskSimulation:
    """Persist the simulated observer separately from the supervisor manifest."""

    def __init__(self, manifests, observer):
        if manifests.samefile(observer):
            raise BackendError("separate stores required")
        self.manifests = Records(manifests)
        self.observer = Records(observer)

    @staticmethod
    def name(target):
        """Keep old generation manifests available for exit evidence."""
        return f"{target.slot}-{target.generation}.json"

    def _records(self, target):
        manifest = self.manifests.read(self.name(target))
        unit = self.observer.read(f"{target.slot}.json")
        if manifest is not None:
            try:
                invocation = str(UUID(str(manifest.get("invocation"))))
            except ValueError:
                raise BackendError("invalid invocation") from None
            expected = identity(target) | dict(
                invocation=invocation,
                mode=manifest.get("mode"),
                port=manifest.get("port"),
            )
            if (
                manifest != expected
                or manifest["mode"] not in ("listener", "caller")
                or type(manifest["port"]) is not int
                or not 12020 <= manifest["port"] <= 12029
            ):
                raise BackendError("invalid manifest")
        return manifest, unit

    def inspect(self, target):
        """Only an independently matching observer can prove life or death."""
        if target.generation is not None and target.boot != UUID(
            Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        ):
            return "orphaned"
        manifest, unit = self._records(target)
        if unit is not None and not isinstance(unit.get("identity"), dict):
            return "orphaned"
        if unit is None:
            return "vacant" if not manifest else "orphaned"
        if (
            unit.get("state") == "exited"
            and unit.get("identity", {}).get("generation") != target.generation
        ):
            return "vacant" if not manifest else "orphaned"
        if not manifest or unit.get("identity") != manifest:
            return "orphaned"
        state = unit.get("state")
        if state == "prepared":
            return "vacant"
        if state == "exited":
            return "exited"
        if state != "live":
            return "orphaned"
        return "listening" if manifest["mode"] == "listener" else "connecting"

    def _activate(self, target, record):
        self.observer.write(f"{target.slot}.json", dict(identity=record, state="live"))

    def start(self, target, port, mode):
        """Reserve an invocation, publish the manifest, then simulate activation."""
        if self.inspect(target) != "vacant" or None in (
            target.operation,
            target.revision,
            target.boot,
            target.generation,
        ):
            raise BackendError("slot not launchable")
        manifest, _ = self._records(target)
        if not manifest:
            manifest = identity(target) | dict(
                invocation=str(uuid4()), port=port, mode=mode
            )
            self.observer.write(
                f"{target.slot}.json", dict(identity=manifest, state="prepared")
            )
            self.manifests.write(self.name(target), manifest)
        if manifest["port"] != port or manifest["mode"] != mode:
            raise BackendError("snapshot mismatch")
        self._activate(target, manifest)

    def stop(self, target):
        """Publish an exit only after matching the full simulated identity."""
        if self.inspect(target) not in ("listening", "connecting"):
            raise BackendError("unverified stop")
        manifest, _ = self._records(target)
        self.observer.write(
            f"{target.slot}.json", dict(identity=manifest, state="exited")
        )
