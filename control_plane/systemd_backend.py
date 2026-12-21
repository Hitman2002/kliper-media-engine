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
CALLER_TEMPLATE = Path("/opt/kliper-lab/gateway-01-caller.json")
PERIOD = 5
CALLER_PEER_PORT = 12021
# The one approved Caller installation profile. lab/review/caller/gateway-01-caller.json must equal
# this plus the variable keys (a test compares them), and the guest template must equal it too.
CALLER_VARIABLE = frozenset({"channel_id", "configuration_revision", "latency_ms"})
CALLER_PROFILE = {
    "enabled": True,
    "mode": "caller",
    "bind_host": "127.0.0.1",
    "bind_port": 12020,
    "remote_host": "127.0.0.1",
    "remote_port": CALLER_PEER_PORT,
    "stream_id_policy": "disabled",
    "expected_stream_id": None,
    "outgoing_stream_id": None,
    "encryption": False,
    "passphrase_file": None,
    "allowed_cidrs": [],
    "allow_public_cidr": False,
    "reconnect_policy": {"initial_ms": 200, "max_ms": 1000, "max_attempts": 1},
    "test_output_path": "/output/unused.ts",
    "max_output_bytes": 1048576,
    "min_free_bytes": 10485760,
    "output_queue_bytes": 4194304,
    "file_sink_enabled": False,
    "file_sink_required": False,
    "media_sink": {
        "enabled": True,
        "required": True,
        "host": "10.63.1.1",
        "port": 8890,
        "path": "ch01",
        "user": "publish01",
        "password_file": "/config/publish",
        "queue_bytes": 4194304,
    },
    "health_path": "/output/health.json",
}


def same(a, b):
    """Equality that also compares types, so True never matches 1 and 1.0 never matches 1."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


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

    def __init__(
        self,
        exchange,
        publisher=publish,
        template=TEMPLATE,
        caller_template=CALLER_TEMPLATE,
    ):
        self.exchange = exchange
        self.publisher = publisher
        self.template = template
        self.caller_template = caller_template
        self.claim = None
        self.config = None

    def supports(self, slot):
        return slot == 1

    def validate(self, row):
        """Reject unsupported snapshots before tearing down an earlier generation.

        Two fixed lab profiles exist. The Listener path is the accepted one and is unchanged.
        The Caller path dials one fixed loopback source exactly once and never retries.
        """
        cfg = row["config"]
        if row["secret"] is None and cfg["mode"] == "caller":
            return self._validate_caller(row, cfg)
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

    def _validate_caller(self, row, cfg):
        """The snapshot and the installed template must both be the one reviewed Caller profile."""
        if (
            cfg["bind_port"] != 12020
            or cfg["bind_host"] != "127.0.0.1"
            or cfg["remote_host"] != "127.0.0.1"
            or cfg["remote_port"] != CALLER_PEER_PORT
            or cfg["allowed_cidrs"] != []
            or cfg["stream_id_policy"] != "disabled"
            or cfg.get("expected_stream_id") is not None
            or cfg.get("outgoing_stream_id") is not None
        ):
            raise ValueError("slot 01 requires lab caller")
        template = json.loads(self.caller_template.read_text())
        # Every field of the installed template is pinned except the three the snapshot supplies.
        # An unknown key, a missing key or any changed value, in type as well as value, is refused.
        if (
            not isinstance(template, dict)
            or set(template) != set(CALLER_PROFILE) | CALLER_VARIABLE
            or not same(
                {k: v for k, v in template.items() if k not in CALLER_VARIABLE},
                CALLER_PROFILE,
            )
        ):
            raise ValueError("slot 01 caller template is not the reviewed profile")
        self.config = template | dict(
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
            and mode in ("listener", "caller")
            and self.config
            and self.config["mode"] == mode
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
