"""Isolated laboratory profile: a gateway exit never leads to a second Start.

Real SQL roles and wire protocol, fake system manager only. Never use the host bus.
"""

from pathlib import Path
import os
import tempfile
import threading
import time
from unittest.mock import ANY, patch
from uuid import UUID

import psycopg
from test_api import DatabaseFixture, API, auth
from test_systemd import Manager, TEMPLATE
from control_plane import lab_service
from control_plane.database import connect
from control_plane.manifest import Records
from control_plane.process_backend import BackendError, Target, Unavailable
from control_plane.slot_authority import LIMIT, Authority, Ledger, Observation
from control_plane.systemd_backend import SystemdBackend
from control_plane.unit_broker import Broker
from control_plane.worker import Worker
from control_plane.lab_service import answer, result_of


EX = []
STALLS = []
_STOP = []


def _stall_probe():
    """Diagnostic: how long does a 5 ms sleep really take on this runner?"""
    while not _STOP:
        began = time.monotonic()
        time.sleep(0.005)
        over = time.monotonic() - began - 0.005
        if over > 0.03:
            STALLS.append((round(time.time() % 1000, 2), round(1000 * over)))


PROBE = []
PARAM = []
WAITS = []
LEDGER = []


def _commit_probe():
    """Diagnostic: latency of a read, of a durable commit and of an asynchronous commit."""
    with psycopg.connect(os.environ["KLIPER_TEST_DSN"], autocommit=True) as db:
        db.execute("LOAD 'auto_explain'")
        db.execute("SET auto_explain.log_min_duration=15")
        db.execute("SET auto_explain.log_nested_statements=on")
        db.execute("SET auto_explain.log_analyze=on")
        db.execute("SET auto_explain.log_buffers=on")
        while not _STOP:
            a = time.monotonic()
            db.execute("SELECT 1").fetchone()
            b = time.monotonic()
            db.execute("SELECT txid_current()").fetchone()
            c = time.monotonic()
            db.execute("SET synchronous_commit=off")
            db.execute("SELECT txid_current()").fetchone()
            d = time.monotonic()
            db.execute("SET synchronous_commit=on")
            e = time.monotonic()
            locks = db.execute(
                "SELECT count(*) FROM pg_catalog.pg_locks WHERE locktype='advisory'"
            ).fetchone()[0]
            f = time.monotonic()
            backends = db.execute(
                "SELECT count(*) FROM pg_catalog.pg_stat_activity"
            ).fetchone()[0]
            g = time.monotonic()
            db.execute("SELECT %s::int", (1,)).fetchone()
            h = time.monotonic()
            row = db.execute("SELECT channel FROM lifecycle.runtime LIMIT 1").fetchone()
            i = time.monotonic()
            if row:
                db.execute("SELECT lifecycle.authority_state(%s)", (row[0],)).fetchone()
            j = time.monotonic()
            if row and 1000 * (j - i) >= 20 and len(WAITS) < 3:
                WAITS.append(
                    db.execute(
                        "SELECT pid,usename,state,wait_event_type,wait_event,"
                        "left(query,70) FROM pg_stat_activity WHERE pid<>pg_backend_pid()"
                        " AND backend_type='client backend' ORDER BY state"
                    ).fetchall()
                )
            PARAM.append(
                (
                    round(time.time() % 1000, 2),
                    round(1000 * (h - g), 1),
                    round(1000 * (i - h), 1),
                    round(1000 * (j - i), 1) if row else None,
                )
            )
            PROBE.append(
                (
                    round(time.time() % 1000, 2),
                    round(1000 * (b - a), 1),
                    round(1000 * (c - b), 1),
                    round(1000 * (d - c), 1),
                    round(1000 * (f - e), 1),
                    locks,
                    backends,
                )
            )
            time.sleep(0.02)


def db_settings():
    with psycopg.connect(os.environ["KLIPER_TEST_DSN"], autocommit=True) as db:
        return db.execute(
            "SELECT current_setting('jit'), current_setting('jit_above_cost'),"
            " pg_jit_available()"
        ).fetchone()


def _timed_ledger():
    for name in ("state", "pulse", "certify"):
        real = getattr(Ledger, name)

        def timed(self, *args, _real=real, _name=name):
            began = time.monotonic()
            try:
                return _real(self, *args)
            finally:
                LEDGER.append(
                    (
                        _name,
                        round(time.time() % 1000, 2),
                        round(1000 * (time.monotonic() - began), 1),
                    )
                )

        setattr(Ledger, name, timed)


def setUpModule():
    _timed_ledger()
    threading.Thread(target=_stall_probe, daemon=True).start()
    threading.Thread(target=_commit_probe, daemon=True).start()


def tearDownModule():
    _STOP.append(1)
    slow = [e for e in EX if e[4] >= 30]
    print(f"diag-all exchanges={len(EX)} max_ms={max(e[4] for e in EX)} slow={slow}")
    print(f"diag-all stalls(over 30 ms)={STALLS}")
    slow_ledger = [e for e in LEDGER if e[2] >= 30]
    print(f"diag-all ledger calls={len(LEDGER)} slow={slow_ledger}")
    reads, syncs, asyncs, scans = (sorted(x[i] for x in PROBE) for i in (1, 2, 3, 4))
    mid = len(PROBE) // 2
    print(
        f"diag-all probe samples={len(PROBE)} median_ms read={reads[mid]}"
        f" durable_commit={syncs[mid]} async_commit={asyncs[mid]}"
        f" pg_locks_scan={scans[mid]} max_ms read={reads[-1]} durable_commit={syncs[-1]}"
        f" async_commit={asyncs[-1]} pg_locks_scan={scans[-1]}"
        f" backends min/max={min(x[6] for x in PROBE)}/{max(x[6] for x in PROBE)}"
        f" advisory locks max={max(x[5] for x in PROBE)}"
    )
    print(f"diag-all probe slow={[x for x in PROBE if max(x[1:5]) >= 20]}")
    for snapshot in WAITS:
        print("diag-all activity during a slow authority_state:")
        for line in snapshot:
            print("diag-all   ", line)
    try:
        import subprocess

        logs = subprocess.run(
            ["docker", "logs", os.environ["KLIPER_TEST_PG_CONTAINER"]],
            capture_output=True,
            text=True,
            check=False,
        )
        text = (logs.stdout + logs.stderr).splitlines()
        marks = [
            n for n, line in enumerate(text) if "plan:" in line and "duration" in line
        ]
        print(f"diag-all auto_explain plans={len(marks)}")
        jit = [
            line
            for line in text
            if any(
                w in line for w in ("JIT:", "Functions:", "Timing: Generation", "jit")
            )
        ]
        print(f"diag-all jit lines={len(jit)}")
        for line in jit[:12]:
            print("diag-all jit|", line[:200])
        print("diag-all settings:", db_settings())
    except Exception as error:  # noqa: BLE001 - diagnostic only
        print("diag-all logs unavailable", type(error).__name__)
    state = [x for x in PARAM if x[3] is not None]
    print(
        f"diag-all other-session: param_query max={max(x[1] for x in PARAM)}"
        f" runtime_view max={max(x[2] for x in PARAM)} authority_state samples={len(state)}"
        f" max={max((x[3] for x in state), default=None)}"
        f" slow={[x for x in PARAM if max(x[1], x[2], x[3] or 0) >= 20]}"
    )


class LabRecoveryTests(DatabaseFixture):
    def setUp(self):
        super().setUp()
        self.ch = UUID(
            self.create(enabled=True, allowed_cidrs=["127.0.0.1/32"]).json()["id"]
        )
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for folder in ("a", "b", "c", "d"):
            (self.root / folder).mkdir(mode=0o700)
        db = psycopg.connect(self.kl_authority.dsn)
        self.addCleanup(db.close)
        self.ledger = Ledger(db)
        self.system = Manager()
        self.stack(False, "a", "b")
        self.register(False)

    def _watched(self, real):
        name = self.id().split(".")[-1]

        def watched(packet):
            began = time.monotonic()
            outcome = "answered"
            try:
                return real(packet)
            except Exception as error:  # noqa: BLE001 - recorded, then raised again
                outcome = f"{type(error).__name__}:{str(error)[:50]}"
                raise
            finally:
                EX.append(
                    (
                        name,
                        packet["stage"],
                        outcome,
                        round(time.time() % 1000, 2),
                        round(1000 * (time.monotonic() - began), 1),
                    )
                )

        return watched

    def stack(self, auto_recovery, authority_dir, broker_dir):
        """Authority, broker and backend over the same ledger, system and database."""
        self.authority = Authority(
            self.ledger,
            self.system,
            Records(self.root / authority_dir),
            auto_recovery=auto_recovery,
        )
        self.broker = Broker(
            self.system,
            self._watched(self.authority.check),
            Records(self.root / broker_dir),
        )
        self.backend = SystemdBackend(
            lambda packet: result_of(answer(self.broker.handle, packet, "d")),
            lambda config: None,
            TEMPLATE,
        )

    def record_exchanges(self):
        """Log (stage, action, outcome class, milliseconds) of every authority exchange.

        The 100 ms budget of the authority is never changed: a late answer is Unavailable,
        and a test must tell that apart from a refusal on policy grounds.
        """
        self.exchanges = []
        self.reasons = []
        real = self.broker.authority

        def logged(packet):
            start = time.monotonic()
            outcome = "answered"
            try:
                return real(packet)
            except Exception as error:  # noqa: BLE001 - recorded, then raised again
                outcome = type(error).__name__
                self.reasons.append((packet["stage"], outcome, str(error)[:60]))
                raise
            finally:
                self.exchanges.append(
                    (
                        packet["stage"],
                        outcome,
                        round(1000 * (time.monotonic() - start), 1),
                    )
                )

        self.broker.authority = logged

    def register(self, auto_recovery):
        self.worker = Worker(
            self.kl_supervisor,
            self.backend,
            evidence=self.backend,
            auto_recovery=auto_recovery,
        )
        self.addCleanup(self.worker.close)

    def restart_supervisor(self, auto_recovery=False):
        """A new worker, broker and authority object. Only the database and the disk persist."""
        self.close_worker(self.worker)
        self.stack(auto_recovery, "a", "b")
        self.register(auto_recovery)

    def op(self, action):
        with connect(self.settings) as db:
            return db.execute(
                "SELECT lifecycle.enqueue_operation(%s,%s,'test',gen_random_uuid(),%s) id",
                (self.ch, action, None if action == "stop" else 1),
            ).fetchone()["id"]

    def status(self):
        return self.client.get(f"{API}/{self.ch}/status", headers=auth()).json()

    def count(self, sql, *args):
        with connect(self.admin) as db:
            return db.execute(sql, args).fetchone()["n"]

    def recovers(self):
        return self.count(
            "SELECT count(*) n FROM lifecycle.operations WHERE action='recover'"
        )

    def start(self):
        first = self.op("start")
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(self.status()["observed_state"], "listening")
        return first

    def gateway_exits(self, code=1):
        self.system.obs = Observation(
            self.system.obs.boot, self.system.obs.invocation, exit_status=code
        )

    def polls(self, count=3, wait=1.2):
        """Several passes, the last ones after every backoff that begin_recovery would use."""
        for _ in range(count):
            self.worker.poll()
            time.sleep(wait)
        self.worker.poll()

    def stop_and_settle(self):
        self.op("stop")
        self.worker.poll()
        state = self.status()
        self.assertEqual(state["desired_state"], "stopped")
        self.assertIsNone(state["runtime_generation"])
        self.assertEqual(state["observed_state"], "stopped")
        self.assertFalse(state["quarantined"])

    def prime(self, job, token):
        self.backend.command(job, token)
        self.backend.validate(
            self.worker.db.execute(
                "SELECT * FROM lifecycle.read_launch_config(%s,%s)", (job["id"], token)
            ).fetchone()
        )

    def queue_recover(self):
        """The row a default-profile worker would have written before the policy existed."""
        self.gateway_exits()
        self.worker.poll()
        self.assertEqual(self.recovers(), 0)
        return self.worker._call("begin_recovery", self.ch, 1, self.worker.boot)

    # 1 and 5
    def test_exit_after_listening_never_starts_again(self):
        self.start()
        self.gateway_exits()
        self.polls()
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(self.recovers(), 0)
        state = self.status()
        self.assertEqual(state["process_health"], "exited")
        self.assertEqual(state["runtime_generation"], 1)
        self.assertEqual(
            self.count("SELECT count(*) n FROM lifecycle.operations"),
            1,
        )

    def test_no_second_start_after_exit_with_any_status_or_a_clean_exit(self):
        self.start()
        self.gateway_exits(0)
        self.polls(2)
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(self.recovers(), 0)

    # 6
    def test_no_second_start_after_supervisor_and_broker_restarts(self):
        self.start()
        self.gateway_exits()
        self.worker.poll()
        for _ in range(2):
            self.restart_supervisor()
            self.polls(2)
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(self.recovers(), 0)
        self.assertEqual(self.status()["runtime_generation"], 1)

    def test_restart_with_a_live_gateway_adopts_and_never_starts(self):
        self.start()
        self.restart_supervisor()
        self.polls(2)
        self.assertEqual(self.system.calls, ["start"])
        self.gateway_exits()
        self.restart_supervisor()
        self.polls(2)
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(self.recovers(), 0)

    # 2, 3 and 6: a recover row that exists already
    def test_queued_recover_is_refused_without_a_start_and_stop_releases_it(self):
        self.start()
        op = self.queue_recover()
        time.sleep(1.2)
        self.worker.poll()
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        row = self.count(
            "SELECT count(*) n FROM lifecycle.operations WHERE id=%s AND state='failed'",
            op,
        )
        self.assertEqual(row, 1)
        self.assertEqual(
            self.count(
                "SELECT count(*) n FROM lifecycle.events WHERE operation=%s"
                " AND event='launch_pending'",
                op,
            ),
            0,
        )
        self.assertEqual(self.recovers(), 1)
        # The refused row moved the intent to the new generation. The lease did not move.
        state = self.status()
        self.assertEqual(state["runtime_generation"], 1)
        self.assertEqual(state["process_health"], "exited")
        self.assertEqual(
            self.count(
                "SELECT count(*) n FROM lifecycle.port_reservations"
                " WHERE runtime_generation=1"
            ),
            1,
        )
        self.polls(2)
        self.assertEqual(self.system.calls, ["start"])
        self.stop_and_settle()
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(
            self.count(
                "SELECT count(*) n FROM lifecycle.port_reservations"
                " WHERE runtime_generation IS NOT NULL"
            ),
            0,
        )
        self.assertEqual(
            self.count(
                "SELECT count(*) n FROM lifecycle.operations"
                " WHERE state IN ('queued','claimed','running')"
            ),
            0,
        )

    def test_queued_recover_after_restart_is_refused_and_stop_releases_it(self):
        self.start()
        op = self.queue_recover()
        self.restart_supervisor()
        time.sleep(1.2)
        self.polls(2)
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(
            self.count(
                "SELECT count(*) n FROM lifecycle.operations WHERE id=%s"
                " AND state='failed'",
                op,
            ),
            1,
        )
        self.stop_and_settle()
        self.assertEqual(self.system.calls, ["start"])

    def test_explicit_start_after_a_refused_recover_is_still_possible(self):
        self.start()
        self.queue_recover()
        time.sleep(1.2)
        self.polls(1)
        self.stop_and_settle()
        self.system.obs = Observation(self.system.obs.boot)
        self.op("start")
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start", "start"])
        self.assertEqual(self.status()["observed_state"], "listening")

    # 3: the independent barrier
    def test_authority_refuses_the_start_stage_of_a_recover(self):
        first = self.start()
        op = self.queue_recover()
        time.sleep(1.2)
        token = self.worker._call("claim_operation", op)
        job = dict(id=op, generation=2)
        self.backend.command(job, token)
        # What a default worker does before it launches: independent proof of the exit.
        # A slow runner can miss the 100 ms budget (Unavailable); the next pass retries.
        previous = Target(1, self.ch, 1, first, 1, self.worker.boot)
        self.record_exchanges()
        for attempt in range(5):
            try:
                began = time.monotonic()
                self.assertTrue(self.worker._stop(previous, op, token))
                print(
                    f"diag attempt={attempt} ok stop_ms={1000 * (time.monotonic() - began):.1f}"
                )
                break
            except Unavailable as error:
                print(
                    f"diag attempt={attempt} unavailable stop_ms={1000 * (time.monotonic() - began):.1f}"
                    f" error={error} exchanges={self.exchanges} reasons={self.reasons}"
                )
                if attempt == 4:
                    raise AssertionError(f"certify never in time: {self.exchanges}")
                time.sleep(0.2)
        print(f"diag exchanges={self.exchanges}")
        self.worker._call("prepare_launch", op, token, 1)
        target = Target(1, self.ch, 2, op, 1, self.worker.boot)
        self.prime(job, token)
        # Every other condition of the start stage holds, so only the action can refuse it.
        state = self.ledger.state(self.ch)
        self.assertEqual(
            (state["state"], state["action"], state["desired"], state["eligible"]),
            ("running", "recover", "running", True),
        )
        self.assertEqual(state["generation"], 2)
        self.assertEqual(state["operation"], str(op))
        self.assertFalse(state["quarantine"])
        self.assertTrue(self.system.inspect().vacant())
        self.assertIsNone(self.authority.records.read(str(op)))
        self.exchanges.clear()
        with self.assertRaises(BackendError) as refused:
            self.backend.start(target, 12020, "listener")
        # Refused on policy, not late and not for identity: the exact class, never a subclass.
        self.assertIs(type(refused.exception), BackendError)
        starts = [e for e in self.exchanges if e[0] == "start"]
        self.assertTrue(starts, self.exchanges)
        self.assertEqual({e[1] for e in starts}, {"BackendError"}, self.exchanges)
        self.assertEqual(self.system.calls, ["start"])
        self.assertIsNone(self.broker.records.read(str(op)))
        self.assertIsNone(self.authority.records.read(str(op)))
        # Same database row, same system and a default-profile authority: accepted, in time.
        self.stack(True, "c", "d")
        self.record_exchanges()
        self.prime(job, token)
        self.backend.start(target, 12020, "listener")
        self.assertEqual(self.system.calls, ["start", "start"])
        accepted = [e for e in self.exchanges if e[0] == "start"]
        self.assertTrue(accepted, self.exchanges)
        self.assertEqual({e[1] for e in accepted}, {"answered"}, self.exchanges)
        # Durations are kept for the record. The limit itself is the authority's, unchanged.
        self.assertEqual(LIMIT, 0.1)

    def test_authority_still_accepts_an_ordinary_start(self):
        self.start()
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(self.status()["observed_state"], "listening")

    # 4: default behaviour outside the laboratory profile
    def test_default_worker_still_recovers_once_per_exit(self):
        self.restart_supervisor(auto_recovery=True)
        self.op("start")
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        self.gateway_exits()
        self.worker.poll()
        self.assertEqual(self.recovers(), 1)
        time.sleep(1.2)
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start", "start"])

    def test_defaults_are_unchanged(self):
        self.assertTrue(Worker.__init__.__kwdefaults__["auto_recovery"])
        self.assertTrue(Authority.__init__.__kwdefaults__["auto_recovery"])

    # The laboratory services pass the policy as code.
    def test_lab_services_pass_the_policy(self):
        self.assertIs(lab_service.AUTO_RECOVERY, False)
        with (
            patch.object(lab_service.os, "getuid", return_value=24102),
            patch.object(lab_service, "credential", return_value="x"),
            patch.object(lab_service, "Settings"),
            patch.object(lab_service, "Fernet"),
            patch.object(lab_service, "SystemdBackend"),
            patch.object(lab_service, "poll_loop") as loop,
            patch.object(lab_service, "Worker") as worker,
        ):
            lab_service.supervisor()
            loop.call_args.args[2]()
            built = [c for c in worker.call_args_list if c.args]
            self.assertEqual(
                len(built), 2
            )  # first build and the rebuild after a failure
            for call in built:
                self.assertEqual(call.kwargs["auto_recovery"], False)
        with (
            patch.object(lab_service.os, "getuid", return_value=24105),
            patch.object(lab_service, "credential", return_value="x"),
            patch.object(lab_service.psycopg, "connect"),
            patch.object(lab_service, "Ledger"),
            patch.object(lab_service, "SystemdSlot"),
            patch.object(lab_service, "Records"),
            patch.object(lab_service, "serve"),
            patch.object(lab_service, "Authority") as authority,
        ):
            lab_service.authority()
            authority.assert_called_once_with(ANY, ANY, ANY, auto_recovery=False)
