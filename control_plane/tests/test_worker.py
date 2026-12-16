"""Exercise the simulator against a real restricted PostgreSQL session."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4, UUID
from unittest.mock import patch
import time

import psycopg
from test_api import DatabaseFixture
from control_plane.database import connect
from control_plane.simulation import SimulatedBackend
from control_plane.worker import Worker, validate_snapshot


class Interrupted(Exception):
    """Simulated abrupt exit between two durable steps."""


class WorkerTests(DatabaseFixture):
    def setUp(self):
        super().setUp()
        self.backend = SimulatedBackend()
        self.ch = UUID(
            self.create(enabled=True, passphrase="synthetic-fixture-key").json()["id"]
        )
        self.register()

    def register(self):
        self.worker = Worker(self.kl_supervisor, self.backend, evidence=self)
        self.addCleanup(self.worker.close)

    def enqueue(self, action="start", revision=1, key=None, ch=None):
        with connect(self.settings) as db:
            return db.execute(
                "SELECT lifecycle.enqueue_operation(%s,%s,'manager',%s,%s) AS id",
                (ch or self.ch, action, key or uuid4(), revision),
            ).fetchone()["id"]

    def status(self):
        return self.worker.db.execute(
            "SELECT * FROM lifecycle.status WHERE channel=%s", (self.ch,)
        ).fetchone()

    def start(self):
        op = self.enqueue()
        self.worker.poll()
        self.assertEqual(self.status()["observed_state"], "listening")
        return op

    def test_concurrent_replay_after_api_exit(self):
        key = uuid4()
        with ThreadPoolExecutor(4) as pool:
            ops = list(pool.map(lambda _: self.enqueue(key=key), range(8)))
            self.assertEqual(len(set(ops)), 1)
            self.client.close()
            list(pool.map(lambda _: self.worker.poll(), range(4)))
        self.assertEqual(len(self.backend.starts), 1)
        self.assertEqual(self.status()["runtime_state"], "succeeded")

    def test_restart_patch_stop_disable(self):
        self.start()
        first = self.backend.live[1]
        self.assertEqual(self.replace(self.ch, bind_port=12021).status_code, 200)
        self.worker.poll()
        self.assertEqual(self.backend.live[1], first)
        self.assertEqual(self.status()["applied_revision"], 1)
        self.enqueue("restart", 2)
        self.worker.poll()
        self.assertNotEqual(self.backend.live[1], first)
        self.assertEqual(self.status()["applied_revision"], 2)
        self.enqueue("stop", None)
        self.worker.poll()
        self.assertFalse(self.backend.live)
        self.enqueue("start", 2)
        self.worker.poll()
        self.enqueue("disable", 2)
        self.worker.poll()
        self.assertFalse(self.backend.live)
        self.assertIsNone(self.status()["runtime_generation"])
        with connect(self.admin) as db:
            self.assertFalse(
                db.execute("SELECT enabled FROM channels").fetchone()["enabled"]
            )

    def test_reject_before_stop_and_redact(self):
        self.start()
        old = self.backend.live[1]
        self.replace(self.ch)
        self.enqueue("restart", 2)
        with connect(self.admin) as db:
            db.execute(
                "UPDATE lifecycle.snapshots SET ciphertext='invalid-secret' WHERE generation=2"
            )
        with self.assertLogs("kliper.test_worker") as logs:
            self.worker.poll()
        self.assertNotIn("invalid-secret", str(logs.output))
        self.assertNotIn("synthetic-fixture-key", str(logs.output))
        self.worker.poll()
        self.assertEqual(self.backend.live[1], old)
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.assertEqual(self.status()["observed_state"], "listening")

    def test_stop_preempts_restart_between_actions(self):
        self.start()
        self.enqueue("restart")
        stop = self.backend.stop

        def interrupt(target):
            self.assertEqual(
                self.worker.db.info.transaction_status,
                psycopg.pq.TransactionStatus.IDLE,
            )
            stop(target)
            self.enqueue("stop", None)

        with patch.object(self.backend, "stop", interrupt):
            self.worker.poll()
        self.worker.poll()
        self.assertFalse(self.backend.live)
        self.assertEqual(len(self.backend.starts), 1)
        self.assertIsNone(self.status()["runtime_generation"])

    def interrupt_after(self, step):
        op = self.enqueue()
        call = self.worker._call

        def crash(name, *args):
            result = call(name, *args)
            if name == step:
                raise Interrupted
            return result

        with patch.object(self.worker, "_call", crash), self.assertRaises(Interrupted):
            self.worker.poll()
        token = self.worker.tokens.get(op)
        self.close_worker(self.worker)
        self.register()
        self.worker.poll()
        self.assertEqual(len(self.backend.starts), 1)
        self.assertEqual(self.status()["runtime_state"], "succeeded")
        if token:
            with self.assertRaises(psycopg.Error):
                self.worker._call(
                    "record_observation", op, token, "streaming", "healthy", "present"
                )

    def test_crash_after_claim(self):
        self.interrupt_after("claim_operation")

    def test_crash_after_prepare(self):
        self.interrupt_after("prepare_launch")

    def test_crash_after_launch_patch_and_adoption(self):
        self.enqueue()
        with (
            patch.object(self.worker, "_observe", side_effect=Interrupted),
            self.assertRaises(Interrupted),
        ):
            self.worker.poll()
        identity = self.backend.live[1]
        self.close_worker(self.worker)
        self.replace(self.ch, bind_port=12021)
        for _ in range(2):
            self.register()
            self.worker.poll()
            self.assertEqual(self.status()["applied_revision"], 1)
            self.assertEqual(self.backend.live[1], identity)
            self.close_worker(self.worker)
        self.assertEqual(len(self.backend.starts), 1)

    def test_session_loss_prevents_launch(self):
        self.enqueue()

        def lose(target):
            self.worker.db.close()
            return "vacant"

        with (
            patch.object(self.backend, "inspect", lose),
            self.assertRaises(psycopg.Error),
        ):
            self.worker.poll()
        self.assertFalse(self.backend.starts)

    def test_stale_orphan_and_unconfirmed_stop(self):
        self.start()
        self.backend.stale.add(1)
        self.worker.poll()
        self.assertEqual(self.status()["process_health"], "unknown")
        self.backend.stale.clear()
        self.backend.unconfirmed.add(1)
        self.enqueue("stop", None)
        self.worker.poll()
        self.assertEqual(self.status()["observed_state"], "unknown")
        self.backend.unconfirmed.clear()
        self.backend.live[1] = uuid4()
        self.enqueue("stop", None)
        self.worker.poll()
        self.assertEqual(self.status()["observed_state"], "orphaned")
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.assertIn(1, self.backend.live)
        with self.assertRaises(psycopg.Error):
            self.enqueue()

    def test_boot_change_and_wrong_role(self):
        self.start()
        self.close_worker(self.worker)
        with self.assertRaises(PermissionError):
            Worker(self.settings, self.backend)
        with patch("control_plane.worker.kernel_boot", return_value=uuid4()):
            self.register()
        self.worker.poll()
        self.assertEqual(self.status()["desired_state"], "stopped")
        self.assertEqual(len(self.backend.starts), 1)
        self.enqueue("stop", None)
        self.worker.poll()
        self.assertFalse(self.backend.live)

    def test_recovery_limit(self):
        self.start()
        for delay in (1, 2, 4):
            self.backend.crash(self.backend.starts[-1])
            self.worker.poll()
            self.assertFalse(self.backend.live)
            time.sleep(delay)
            self.worker.poll()
            self.assertIn(1, self.backend.live)
        self.backend.crash(self.backend.starts[-1])
        self.worker.poll()
        self.assertFalse(self.backend.live)
        self.assertEqual(len(self.backend.starts), 4)
        self.assertEqual(self.status()["process_health"], "exited")

    def test_ten_slots_busy_port_and_timeout_retry(self):
        self.backend.busy.add(12020)
        self.enqueue()
        for slot in range(2, 11):
            self.enqueue(ch=UUID(self.create(slot, enabled=True).json()["id"]))
        call = self.worker._call

        def timeout(name, *args):
            if (
                name == "claim_operation"
                and not self.backend.starts
                and not getattr(self, "retried", False)
            ):
                self.retried = True
                raise psycopg.errors.LockNotAvailable()
            return call(name, *args)

        with patch.object(self.worker, "_call", timeout):
            self.worker.poll()
        saved = self.backend.live.copy()
        self.assertEqual(set(saved), set(range(2, 11)))
        self.worker.poll()
        self.assertEqual(self.status()["runtime_state"], "failed")
        self.enqueue("stop", None)
        self.worker.poll()
        self.backend.busy.clear()
        self.start()
        self.assertEqual(len(self.backend.live), 10)
        self.enqueue("stop", None)
        self.worker.poll()
        self.assertEqual(self.backend.live, saved)

    def test_snapshot_policy(self):
        job = dict(slot=1, revision=1)
        with connect(self.admin) as db:
            cfg = db.execute("SELECT configuration FROM channels").fetchone()[
                "configuration"
            ]
        row = dict(config=cfg, secret=None, revision=1)
        for item in (
            {"allowed_cidrs": ["0.0.0.0/1", "128.0.0.0/1"]},
            {"allowed_cidrs": []},
            {"bind_port": 1},
            {"unknown": 1},
            {"enabled": False},
        ):
            with self.assertRaises(ValueError):
                validate_snapshot(
                    self.kl_supervisor, job, row | dict(config=cfg | item)
                )
        caller = cfg | dict(
            mode="caller", remote_host="127.0.0.1", remote_port=12025, allowed_cidrs=[]
        )
        self.assertEqual(
            validate_snapshot(self.kl_supervisor, job, row | dict(config=caller)),
            (12020, "caller"),
        )
        from control_plane.policy import InvalidConfiguration

        for host in ("example.test", "10.0.0.1"):
            with self.assertRaises(InvalidConfiguration):
                validate_snapshot(
                    self.kl_supervisor,
                    job,
                    row | dict(config=caller | dict(remote_host=host)),
                )
        with self.assertRaises(ValueError):
            validate_snapshot(
                replace(self.kl_supervisor, profile="production"), job, row
            )

    def test_lock_loss_between_inspection_and_start(self):
        self.enqueue()

        def release(target):
            self.worker.db.execute("SELECT pg_advisory_unlock_all()")
            return "vacant"

        with patch.object(self.backend, "inspect", release):
            self.worker.poll()
        self.assertFalse(self.backend.live)
        self.assertFalse(self.backend.starts)
        self.close_worker(self.worker)
        self.register()
        self.worker.poll()
        self.assertEqual(len(self.backend.starts), 1)

    def test_worker_restart_with_foreign_invocation(self):
        self.start()
        self.close_worker(self.worker)
        self.backend.live[1] = uuid4()
        self.register()
        with patch.object(self.worker, "_call", wraps=self.worker._call) as calls:
            self.worker.poll()
            self.assertFalse(
                any(c.args[0] == "adopt_operation" for c in calls.call_args_list)
            )
        self.assertIn(1, self.worker.quarantine)
        self.enqueue("stop", None)
        self.worker.poll()
        self.assertIn(1, self.backend.live)
        self.assertEqual(self.status()["observed_state"], "orphaned")

    def test_real_lock_timeout_and_retry(self):
        self.enqueue()
        with connect(self.admin) as db:
            db.execute("SELECT pg_advisory_xact_lock(1263292240,2)")
            with self.assertLogs("kliper.test_worker") as logs:
                self.worker.poll()
            self.assertIn("lock_retry", str(logs.output))
            self.assertFalse(self.backend.live)
        self.worker.poll()
        self.assertEqual(len(self.backend.starts), 1)

    def test_backend_failure_is_local(self):
        from control_plane.process_backend import BackendError

        self.enqueue()
        second = self.create(2, enabled=True).json()
        self.enqueue(ch=UUID(second["id"]))
        inspect = self.backend.inspect

        def unavailable(target):
            if target.slot == 1:
                raise BackendError
            return inspect(target)

        with patch.object(self.backend, "inspect", unavailable):
            self.worker.poll()
        self.assertEqual(set(self.backend.live), {2})
        self.assertEqual(self.worker.quarantine, {1})
