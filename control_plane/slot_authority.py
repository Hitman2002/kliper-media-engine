"""Independent observer. Only this service holds the kl_authority login."""

from dataclasses import dataclass
from uuid import UUID
import time

from psycopg.types.json import Jsonb

from .process_backend import BackendError

UNIT = "kliper-gw@01.service"
LIMIT = 0.1


def require(ok):
    """Reject ambiguous state without logging requests or credentials."""
    if not ok:
        raise BackendError("unverified slot")


@dataclass(frozen=True)
class Observation:
    """One systemd sample from the fixed, verified service."""

    boot: str
    invocation: str | None = None
    active: bool = False
    empty: bool = True
    pending: int = 0
    pid: int = 0
    exit_status: int | None = None
    bound: bool = False

    def vacant(self):
        return (
            self.empty
            and not self.active
            and not self.pending
            and not self.pid
            and not self.bound
        )


class Ledger:
    """Capability-limited SQL reader and receipt issuer over a dedicated session."""

    def __init__(self, db):
        self.db = db
        db.autocommit = True
        require(db.execute("SELECT current_user").fetchone()[0] == "kl_authority")
        db.execute("SET statement_timeout='80ms'")

    def state(self, ch):
        return self.db.execute(
            "SELECT lifecycle.authority_state(%s)", (ch,)
        ).fetchone()[0]

    def pulse(self, state):
        self.db.execute(
            "SELECT lifecycle.authority_pulse(%s,%s)",
            (state["channel"], state["epoch"]),
        )

    def certify(self, state, invocation, nonce):
        self.db.execute(
            "SELECT lifecycle.certify_exit(%s,%s,%s)", (Jsonb(state), invocation, nonce)
        )

    def refresh(self, state):
        self.db.execute("SELECT lifecycle.confirm_empty(%s)", (Jsonb(state),))


class Authority:
    """Compare DB intent to a fresh systemd sample and a private invocation journal."""

    def __init__(self, ledger, system, records):
        self.ledger, self.system, self.records = ledger, system, records

    def check(self, request):
        start = time.monotonic()
        q = request["request"]
        stage = request["stage"]
        ch = q["channel"]
        artifact = self.system.artifact() if stage in ("start", "bind") else None
        obs = self.system.inspect()
        state = self.ledger.state(ch)
        require(
            state
            and state["slot"] == 1
            and state["channel"] == ch
            and state["boot"] == obs.boot
        )
        if stage in ("inspect", "bind", "certify"):
            self.ledger.pulse(state)
        if stage == "refresh":
            require(
                q["verb"] == "refresh"
                and obs.vacant()
                and time.monotonic() - start < LIMIT
            )
            self.ledger.pulse(state)
            self.ledger.refresh(state)
            return "vacant"
        target = q["target"]
        require(
            target
            == [
                state["runtime"],
                state["origin"],
                state["prior_boot"],
                state["revision"],
            ]
            and target[0]
        )
        origin = target[1]
        record = self.records.read(origin)
        if stage in ("start", "stop", "certify"):
            require(
                q["command"]
                == [state["operation"], state["generation"], state["fence"]]
                and state["fence"]
                and q["verb"] == stage
            )
        if stage == "start":
            require(
                state["state"] == "running"
                and state["action"] in ("start", "restart", "recover")
                and state["desired"] == "running"
                and state["generation"] == target[0]
                and state["operation"] == origin
                and state["eligible"]
                and not state["quarantine"]
                and obs.vacant()
                and not record
            )
            return artifact
        if stage == "bind":
            require(
                q["verb"] == "start"
                and artifact == request["artifact"]
                and obs.active
                and obs.invocation == request["invocation"]
                and obs.boot == target[2]
                and not record
                and obs.invocation
                and obs.pid > 0
                and not obs.empty
            )
            self.records.write(
                origin,
                dict(
                    target=target,
                    channel=ch,
                    invocation=obs.invocation,
                    unit=UNIT,
                    artifact=artifact,
                ),
            )
            return "recorded"
        inv = request["invocation"]
        require(
            inv
            and record
            and record
            == dict(
                target=target,
                channel=ch,
                invocation=inv,
                unit=UNIT,
                artifact=request["artifact"],
            )
        )
        if stage in ("certify", "stop"):
            require(
                state["target"] == target[0]
                and state["action"] in ("stop", "disable", "restart", "recover")
                and state["state"] == "claimed"
            )
        if obs.vacant():
            if obs.boot != target[2]:
                require(state["action"] == "stop" and state["desired"] == "stopped")
            else:
                require(obs.invocation in (None, inv) and obs.exit_status is not None)
            if stage == "certify":
                require(time.monotonic() - start < LIMIT)
                self.ledger.certify(state, inv, request["nonce"])
            else:
                require(stage == "inspect")
            return "exited"
        require(
            obs.boot == target[2]
            and obs.invocation == inv
            and obs.active
            and not obs.empty
            and obs.pid > 0
        )
        if stage == "stop":
            require(not obs.pending or obs.pending == request["job"])
            return "allowed"
        require(stage == "inspect")
        return "listening" if obs.bound and not obs.pending else "unknown"


def canonical_id(value):
    """Validate a nonzero canonical UUID before using it as an evidence key."""
    require(isinstance(value, str) and str(UUID(value)) == value and UUID(value).int)
    return value
