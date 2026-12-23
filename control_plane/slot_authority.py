"""Independent observer. Only this service holds the kl_authority login."""

from dataclasses import dataclass
from uuid import UUID
import time

import psycopg
from psycopg.types.json import Jsonb

from .process_backend import BackendError, Unavailable

UNIT = "kliper-gw@01.service"
LIMIT = 0.1


def require(ok):
    """Reject ambiguous state without logging requests or credentials."""
    if not ok:
        raise BackendError("unverified slot")


def in_time(start, limit=LIMIT):
    """A late answer carries no authority. Report it as temporary, not as a mismatch."""
    if time.monotonic() - start >= limit:
        raise Unavailable("slow exchange")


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
    """Capability-limited SQL reader and receipt issuer over a dedicated session.

    A lost or cancelled session is a temporary condition. The next request reconnects
    through the supplied factory. The role and timeout are checked on every new session.
    """

    def __init__(self, db, reconnect=None):
        self.reconnect = reconnect
        self.db = None
        self._adopt(db)

    def _adopt(self, db):
        db.autocommit = True
        require(db.execute("SELECT current_user").fetchone()[0] == "kl_authority")
        db.execute("SET statement_timeout='80ms'")
        # Every statement of this session is tiny and must answer inside the 100 ms budget.
        # Until autovacuum has analysed the lifecycle tables the planner prices them at its
        # defaults, far above jit_above_cost, and PostgreSQL then compiles the plan with
        # LLVM first: 30 to 50 ms per exchange that no query this small can ever win back.
        db.execute("SET jit=off")
        # The functions the Authority calls (certify_exit, confirm_empty, certify_vacant) wait for lifecycle
        # lock 2 inside one statement. They must see what the previous lock holder committed, which only
        # READ COMMITTED guarantees. The session asks for it and refuses to continue if it did not get it,
        # whatever default the role or the server carries. Two statements at adoption, none per request.
        db.execute("SET default_transaction_isolation='read committed'")
        require(
            db.execute("SELECT current_setting('transaction_isolation')").fetchone()[0]
            == "read committed"
        )
        self.db = db

    def _run(self, sql, params):
        if self.db is None or self.db.closed:
            if self.reconnect is None:
                raise Unavailable("database session closed")
            try:
                self._adopt(self.reconnect())
            except psycopg.Error:
                self.db = None
                raise Unavailable("database unavailable") from None
        try:
            return self.db.execute(sql, params)
        except (psycopg.OperationalError, psycopg.InterfaceError):
            try:
                self.db.close()
            except psycopg.Error:
                pass
            self.db = None
            raise Unavailable("database session lost") from None
        except psycopg.errors.QueryCanceled:
            raise Unavailable("database timeout") from None

    def state(self, ch):
        return self._run("SELECT lifecycle.authority_state(%s)", (ch,)).fetchone()[0]

    def pulse(self, state):
        self._run(
            "SELECT lifecycle.authority_pulse(%s,%s)",
            (state["channel"], state["epoch"]),
        )

    def certify(self, state, invocation, nonce):
        self._run(
            "SELECT lifecycle.certify_exit(%s,%s,%s)", (Jsonb(state), invocation, nonce)
        )

    def certify_vacant(self, state, invocation, nonce):
        self._run(
            "SELECT lifecycle.certify_vacant(%s,%s,%s)",
            (Jsonb(state), invocation, nonce),
        )

    def refresh(self, state):
        self._run("SELECT lifecycle.confirm_empty(%s)", (Jsonb(state),))


class Authority:
    """Compare DB intent to a fresh systemd sample and a private invocation journal."""

    def __init__(self, ledger, system, records, *, auto_recovery=True):
        """auto_recovery=False refuses the start stage of a recover operation, so the broker
        cannot launch a recovery even if the worker were to ask for one."""
        self.ledger, self.system, self.records = ledger, system, records
        self.auto_recovery = auto_recovery

    def check(self, request):
        start = time.monotonic()
        q = request["request"]
        stage = request["stage"]
        ch = q["channel"]
        artifact = (
            self.system.artifact() if stage in ("start", "bind", "adopt") else None
        )
        obs = self.system.inspect()
        state = self.ledger.state(ch)
        require(
            state
            and state["slot"] == 1
            and state["channel"] == ch
            and state["boot"] == obs.boot
        )
        if stage in ("inspect", "bind", "certify", "adopt"):
            self.ledger.pulse(state)
        if stage == "refresh":
            require(q["verb"] == "refresh" and obs.vacant())
            in_time(start)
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
                and state["action"]
                in ("start", "restart") + (("recover",) if self.auto_recovery else ())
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
                q["verb"] in ("start", "inspect")
                and artifact == request["artifact"]
                and obs.active
                and obs.invocation == request["invocation"]
                and obs.boot == target[2]
                and obs.invocation
                and obs.pid > 0
                and not obs.empty
            )
            wanted = dict(
                target=target,
                channel=ch,
                invocation=obs.invocation,
                unit=UNIT,
                artifact=artifact,
            )
            # A repeated bind after a lost reply must confirm the same record, never replace it.
            require(record is None or record == wanted)
            if record is None:
                self.records.write(origin, wanted)
            return "recorded"
        if stage == "adopt":
            return self._adopt(q, request, state, target, origin, obs, artifact, record)
        inv = request["invocation"]
        if stage == "certify" and (record is None or inv is None):
            if record is not None:
                require(
                    record["target"] == target
                    and record["channel"] == ch
                    and record["unit"] == UNIT
                )
                inv = canonical_id(record["invocation"])
            return self._vacant(request, state, target, obs, start, inv)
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
        if (
            stage in ("inspect", "certify")
            and obs.vacant()
            and obs.exit_status is None
            and obs.boot == target[2]
        ):
            require(obs.invocation in (None, inv))
            if stage == "inspect":
                return "vacant"
            return self._vacant(request, state, target, obs, start, inv)
        if obs.vacant():
            if obs.boot != target[2]:
                require(state["action"] == "stop" and state["desired"] == "stopped")
            else:
                require(obs.invocation in (None, inv) and obs.exit_status is not None)
            if stage == "certify":
                in_time(start)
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

    def _vacant(self, request, state, target, obs, start, inv):
        """Prove an empty slot for a Start that never produced a recorded invocation.

        Nothing is released on the strength of a failed call. The kernel and systemd must
        both show an empty slot, and the database must hold a claimed stop-class operation.
        """
        require(
            state["state"] == "claimed"
            and state["action"] in ("stop", "disable", "restart", "recover")
            and state["target"] == target[0]
            and obs.vacant()
        )
        if obs.boot != target[2]:
            require(state["action"] == "stop" and state["desired"] == "stopped")
        if inv is not None:
            canonical_id(inv)
            require(obs.invocation in (None, inv))
        if obs.invocation is not None:
            canonical_id(obs.invocation)
        in_time(start)
        self.ledger.certify_vacant(state, inv or obs.invocation, request["nonce"])
        return "exited"

    def _adopt(self, q, request, state, target, origin, obs, artifact, record):
        """Bind an already running, never recorded invocation of the fixed unit.

        Adoption only enables Stop or confirmation. It never starts anything and it never
        accepts an invocation the broker cannot name from the current systemd sample.
        """
        require(
            q["verb"] == "inspect"
            and artifact == request["artifact"]
            and obs.active
            and obs.invocation
            and obs.invocation == request["invocation"]
            and obs.pid > 0
            and not obs.empty
            and obs.boot == target[2]
        )
        if state["state"] == "claimed":
            require(
                state["action"] in ("stop", "disable", "restart", "recover")
                and state["target"] == target[0]
            )
        else:
            require(
                state["state"] == "running"
                and state["action"] in ("start", "restart", "recover")
                and state["desired"] == "running"
                and state["generation"] == target[0]
                and state["operation"] == origin
                and state["eligible"]
            )
        wanted = dict(
            target=target,
            channel=q["channel"],
            invocation=obs.invocation,
            unit=UNIT,
            artifact=artifact,
        )
        require(record is None or record == wanted)
        if record is None:
            self.records.write(origin, wanted)
        return "adopted"


def canonical_id(value):
    """Validate a nonzero canonical UUID before using it as an evidence key."""
    require(isinstance(value, str) and str(UUID(value)) == value and UUID(value).int)
    return value
