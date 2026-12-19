"""Serialized reconciliation, with backend-specific evidence at the lease boundary."""

import ipaddress
import logging
from pathlib import Path
from threading import Lock
from uuid import UUID

import psycopg
from cryptography.fernet import InvalidToken
from psycopg.pq import TransactionStatus

from .database import connect
from .models import ConfigReplace
from .policy import enforce_profile, InvalidConfiguration, ProfileViolation
from .process_backend import (
    Backend,
    BackendError,
    IdentityMismatch,
    JobPending,
    Target,
    Unavailable,
)

log = logging.getLogger("kliper.test_worker")


def kernel_boot():
    """Read the kernel boot identity at registration time."""
    return UUID(Path("/proc/sys/kernel/random/boot_id").read_text().strip())


def validate_snapshot(settings, job, row):
    """Check the complete frozen input independently, returning only safe launch fields."""
    if (
        not row
        or settings.profile != "local"
        or not 1 <= job["slot"] <= 10
        or row["revision"] != job["revision"]
    ):
        raise ValueError("invalid snapshot")
    cfg = row["config"]
    if not isinstance(cfg, dict) or "passphrase" in cfg:
        raise ValueError("invalid configuration")
    candidate = cfg.copy()
    if row["secret"] is not None:
        candidate["passphrase"] = settings.cipher.decrypt(row["secret"]).decode()
    config = ConfigReplace.model_validate(candidate)
    networks = list(
        ipaddress.collapse_addresses(
            ipaddress.IPv4Network(n) for n in config.allowed_cidrs
        )
    )
    if not config.enabled or (
        config.mode == "listener" and (not networks or networks[0].prefixlen == 0)
    ):
        raise ValueError("source policy")
    enforce_profile(settings, config, config.bind_port)
    return config.bind_port, config.mode


class Worker:
    """One polling session. Each pass executes at most one operation per slot."""

    def __init__(
        self, settings, backend: Backend, *, evidence=None, auto_recovery=True
    ):
        """auto_recovery=False is the isolated laboratory profile: no gateway exit may
        schedule or run a second Start. Every other profile keeps the default."""
        self.settings = settings
        self.backend = backend
        self.evidence = evidence
        self.auto_recovery = auto_recovery
        self.tokens = {}
        self.prepared = set()
        self.quarantine = set()
        self.lock = Lock()
        self.db = connect(settings)
        try:
            self.db.autocommit = True
            self.db.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
            self.db.execute(
                "SET SESSION CHARACTERISTICS AS TRANSACTION ISOLATION LEVEL READ COMMITTED"
            )
            self.db.execute("SET lock_timeout='250ms'")
            if (
                self.db.execute("SELECT current_user AS role").fetchone()["role"]
                != "kl_supervisor"
            ):
                raise PermissionError("expected supervisor role")
            self.boot = kernel_boot()
            self.epoch = self._call("register_worker", self.boot)
        except Exception:
            self.close()
            raise

    def close(self):
        """Release the session lock. Registration after loss requires a new instance."""
        self.db.close()

    def _call(self, name, *args):
        marks = ",".join(["%s"] * len(args))
        return self.db.execute(
            f"SELECT lifecycle.{name}({marks}) AS result", args
        ).fetchone()["result"]

    def _guard(self, op, token):
        if not self._call("check_action", op, token):
            raise InvalidConfiguration
        if self.db.info.transaction_status != TransactionStatus.IDLE:
            raise RuntimeError("open transaction")

    def _observe(self, op, token, state):
        health = {
            "listening": "healthy",
            "connecting": "degraded",
            "exited": "exited",
        }.get(state, "unknown")
        self._call(
            "record_observation",
            op,
            token,
            "failed" if state == "exited" else state,
            health,
            "unknown" if health == "unknown" else "absent",
        )

    def _stop(self, target, op, token):
        self._guard(op, token)
        state = self.backend.inspect(target)
        if state in ("listening", "connecting", "unknown"):
            self._guard(op, token)
            self.backend.stop(target)
            state = self.backend.inspect(target)
        if state == "draining":
            raise JobPending
        if state == "vacant" and target.generation is not None and self.evidence:
            # An empty slot with a lease and no recorded exit. Only an independent proof of
            # the empty slot may release it, never the failure of an earlier call.
            state = "exited"
        if state == "exited" and target.generation is not None and self.evidence:
            self.evidence.certify(target, op, token)
        if state == "exited" or (state == "vacant" and target.generation is None):
            return True
        if target.generation is not None:
            self._observe(
                op, token, "orphaned" if state in ("orphaned", "vacant") else "unknown"
            )
        return False

    def _quarantine(self, status, reason):
        row = self.db.execute(
            "SELECT runtime_generation,current_op FROM lifecycle.runtime WHERE channel=%s",
            (status["channel"],),
        ).fetchone()
        if row["current_op"] != status["current_op"]:
            return
        if row["runtime_generation"] is not None:
            self._call(
                "record_quarantine",
                status["channel"],
                row["runtime_generation"],
                reason,
            )
        self.quarantine.add(status["slot"])

    def _execute(self, job, status):
        op = job["id"]
        if op not in self.tokens:
            self.tokens[op] = self._call("claim_operation", op)
        token = self.tokens[op]
        if job["action"] == "recover" and not self.auto_recovery:
            # Claimed only to be finished as failed. No evidence exchange, no snapshot read,
            # no prepare_launch, no previous-generation teardown and no Start. The lease
            # of the exited generation stays until an approved Stop releases it.
            log.warning("event=recover_refused slot=%d", job["slot"])
            self._call("finish_operation", op, token, False, False)
            return
        if self.evidence:
            self.evidence.command(job, token)
        target = Target(
            job["slot"],
            job["channel"],
            job["generation"],
            op,
            job["revision"],
            job["boot"],
        )
        previous = Target(
            target.slot,
            target.channel,
            job["target_generation"],
            status["runtime_op"],
            status["runtime_revision"],
            status["runtime_boot"],
        )
        if job["action"] in ("stop", "disable"):
            stopped = self._stop(previous, op, token)
            if stopped:
                self._call("finish_operation", op, token, True, True)
                self.quarantine.discard(target.slot)
            else:
                reason = (
                    "unconfirmed"
                    if self.backend.inspect(previous)
                    in ("listening", "connecting", "unknown")
                    else "identity"
                )
                with self.db.transaction():
                    self._call("finish_operation", op, token, False, False)
                    self._quarantine(status, reason)
            return
        try:
            row = self.db.execute(
                "SELECT * FROM lifecycle.read_launch_config(%s,%s)", (op, token)
            ).fetchone()
            port, mode = validate_snapshot(self.settings, job, row)
            self._guard(op, token)
            if self.evidence:
                self.evidence.validate(row)
        except (InvalidToken, ValueError, ProfileViolation, InvalidConfiguration):
            log.warning("event=snapshot_rejected slot=%d", target.slot)
            self._call("finish_operation", op, token, False, False)
            return

        if (
            status["runtime_generation"] != target.generation
            and previous.generation is not None
        ):
            if not self._stop(previous, op, token):
                self._quarantine(status, "identity")
                self._call("finish_operation", op, token, False, False)
                return
        if op not in self.prepared:
            self._call("prepare_launch", op, token, previous.generation)
            self.prepared.add(op)
        self._guard(op, token)
        state = self.backend.inspect(target)
        if state == "vacant":
            self._guard(op, token)
            self.backend.start(target, port, mode)
            state = self.backend.inspect(target)
        if state == "orphaned":
            self._quarantine(status, "identity")
            return
        self._observe(op, token, state)
        if state != "unknown":
            self._call(
                "finish_operation",
                op,
                token,
                state in ("listening", "connecting"),
                state == "exited",
            )

    def _monitor(self, status):
        op = status["runtime_op"]
        if (
            status["runtime_state"] != "succeeded"
            or status["desired_state"] != "running"
            or status["current_op"] != op
        ):
            return
        target = Target(
            status["slot"],
            status["channel"],
            status["runtime_generation"],
            op,
            status["runtime_revision"],
            status["runtime_boot"],
        )
        state = self.backend.inspect(target)
        if state == "vacant":
            state = "orphaned"
        if state == "orphaned":
            self._quarantine(status, "identity")
            return
        if op not in self.tokens:
            self.tokens[op] = self._call("adopt_operation", op, target.generation)
        self._observe(op, self.tokens[op], state)
        if state == "exited" and self.auto_recovery:
            self._call("begin_recovery", target.channel, target.generation, self.boot)

    def poll(self):
        """Drain due jobs and reconcile active slots. Timeouts retry on the next pass."""
        with self.lock:
            try:
                self._poll()
            except (psycopg.OperationalError, psycopg.InterfaceError):
                self.close()
                raise

    def _poll(self):
        jobs = {
            r["channel"]: r
            for r in self.db.execute(
                "SELECT * FROM lifecycle.queue WHERE due<=clock_timestamp()"
            )
        }
        statuses = self.db.execute(
            "SELECT * FROM lifecycle.runtime ORDER BY slot"
        ).fetchall()
        keep = {s[k] for s in statuses for k in ("current_op", "runtime_op")}
        self.tokens = {k: v for k, v in self.tokens.items() if k in keep}
        self.prepared.intersection_update(keep)
        for status in statuses:
            if self.evidence and not self.evidence.supports(status["slot"]):
                continue
            job = jobs.get(status["channel"])
            try:
                if status["quarantine_reason"]:
                    self.quarantine.add(status["slot"])
                elif (
                    status["runtime_generation"]
                    and status["runtime_boot"] != self.boot
                    and not job
                ):
                    self._quarantine(status, "boot")
                    continue
                if (
                    job
                    and job["id"] == status["current_op"]
                    and job["boot"] == self.boot
                    and job["slot"] == status["slot"]
                ):
                    if status["slot"] in self.quarantine and job["action"] not in (
                        "stop",
                        "disable",
                    ):
                        continue
                    self._execute(job, status)
                elif (
                    self.evidence
                    and not job
                    and status["desired_state"] == "stopped"
                    and status["runtime_generation"] is None
                    and not status["quarantine_reason"]
                ):
                    self.evidence.refresh(status["channel"])
                    self.quarantine.discard(status["slot"])
                elif (
                    status["boot"] == self.boot
                    and status["slot"] not in self.quarantine
                ):
                    self._monitor(status)
            except JobPending:
                continue
            except Unavailable:
                # Temporary lack of evidence. Keep the lease and the last confirmed state,
                # let freshness mark the status unreliable, and retry on the next pass.
                log.warning("event=evidence_unavailable slot=%d", status["slot"])
            except IdentityMismatch:
                if status["runtime_generation"] is not None or job:
                    self._quarantine(status, "identity")
                log.warning("event=identity_mismatch slot=%d", status["slot"])
            except BackendError:
                if status["runtime_generation"] is not None or job:
                    self._quarantine(status, "backend")
                log.warning("event=backend_unavailable slot=%d", status["slot"])
            except psycopg.errors.LockNotAvailable:
                log.warning("event=lock_retry slot=%d", status["slot"])
            except (
                psycopg.errors.NoDataFound,
                psycopg.errors.RaiseException,
                InvalidConfiguration,
            ):
                log.warning("event=reconcile_required slot=%d", status["slot"])
