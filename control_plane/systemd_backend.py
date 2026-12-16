"""Slot 01 Backend and controlled channel configuration handoff."""

import json
import logging
import os
from pathlib import Path
import stat
import time
from uuid import uuid4

from .slot_authority import require

log = logging.getLogger("kliper.supervisor")
BACKOFF = 30

INPUT = Path("/run/kliper-lab/ch01/input")
TEMPLATE = Path("/opt/kliper-lab/gateway-01.json")
PERIOD = 5


def publish(config, directory=INPUT, gid=24201):
    """Publish one fsynced 0640 file in an existing supervisor-owned slot directory."""
    d = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(d)
        require(
            info.st_uid == os.getuid()
            and info.st_gid == gid
            and stat.S_IMODE(info.st_mode) == 0o750
        )
        tmp = uuid4().hex
        fd = os.open(
            tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=d
        )
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(config, stream)
                stream.flush()
                os.fchown(fd, -1, gid)
                os.fchmod(fd, 0o640)
                os.fsync(fd)
            os.replace(tmp, "channel.json", src_dir_fd=d, dst_dir_fd=d)
            os.fsync(d)
        finally:
            try:
                os.unlink(tmp, dir_fd=d)
            except FileNotFoundError:
                pass
    finally:
        os.close(d)


class SystemdBackend:
    """The supervisor can request specific transitions, never name executable resources."""

    def __init__(self, exchange, publisher=publish, template=TEMPLATE):
        self.exchange = exchange
        self.publisher = publisher
        self.template = template
        self.claim = None
        self.config = None

    def supports(self, slot):
        return slot == 1

    def validate(self, row):
        """Reject unsupported snapshots before tearing down an earlier generation."""
        cfg = row["config"]
        if (
            row["secret"] is not None
            or cfg["mode"] != "listener"
            or cfg["bind_port"] != 12020
            or cfg["bind_host"] != "127.0.0.1"
            or cfg["allowed_cidrs"] != ["127.0.0.1/32"]
            or cfg["stream_id_policy"] != "disabled"
        ):
            raise ValueError("slot 01 requires lab listener")
        self.config = json.loads(self.template.read_text()) | dict(
            configuration_revision=row["revision"], latency_ms=cfg["latency_ms"]
        )

    def command(self, job, token):
        self.claim = [str(job["id"]), job["generation"], token]
        self.config = None

    def _request(self, verb, ch, target=None):
        require(target is None or target.slot == 1)
        identity = (
            None
            if target is None
            else [
                target.generation,
                str(target.operation),
                str(target.boot),
                target.revision,
            ]
        )
        return self.exchange(
            dict(
                version=1,
                slot=1,
                channel=str(ch),
                request_id=str(uuid4()),
                verb=verb,
                target=identity,
                command=None if verb in ("inspect", "refresh") else self.claim,
            )
        )

    def inspect(self, target):
        """Adopt only the invocation matching the broker and authority records."""
        if target.generation is None:
            return self._request("refresh", target.channel)
        return self._request("inspect", target.channel, target)

    def start(self, target, port, mode):
        require(
            port == 12020
            and mode == "listener"
            and self.config
            and self.config["configuration_revision"] == target.revision
        )
        require(self.inspect(target) == "vacant")
        self.publisher(self.config | {"channel_id": str(target.channel)})
        require(self._request("start", target.channel, target) == "submitted")

    def stop(self, target):
        require(self._request("stop", target.channel, target) == "submitted")

    def certify(self, target, op, token):
        require(self.claim[0] == str(op) and self.claim[2] == token)
        require(self._request("certify", target.channel, target) == "exited")

    def refresh(self, channel):
        require(self._request("refresh", channel) == "vacant")


def poll_loop(worker, stop, rebuild=None):
    """Monotonic five-second start cadence. Do not replay missed ticks.

    A failed pass never ends the loop. A lost database session needs a new registration,
    so `rebuild` creates a fresh worker with bounded, growing waits. The service itself is
    not restarted, and nothing here repeats a Start.
    """
    failures = 0
    while not stop.is_set():
        started = time.monotonic()
        try:
            if worker is None:
                worker = rebuild()
            worker.poll()
            failures = 0
        except Exception as error:  # noqa: BLE001 - classified by type name only
            failures += 1
            log.warning("event=poll_failed type=%s", type(error).__name__)
            if worker is not None and worker.db.closed:
                worker = None
                if rebuild is None:
                    return
            stop.wait(min(BACKOFF, 2 ** min(failures, 5)))
            continue
        stop.wait(max(0.1, PERIOD - (time.monotonic() - started)))
