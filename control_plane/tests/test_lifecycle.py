"""Simulate database contracts with separate real logins, never OS processes."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4, UUID
import time

import psycopg
from test_api import DatabaseFixture
from control_plane.database import connect, check_readiness


class LifecycleTests(DatabaseFixture):
    def setUp(self):
        super().setUp()
        self.ch = UUID(
            self.create(enabled=True, passphrase="fixture-key-123").json()["id"]
        )
        self.boot = uuid4()
        self.register()

    def register(self):
        self.worker = connect(self.kl_supervisor)
        self.worker.autocommit = True
        self.addCleanup(self.worker.close)
        self.call("register_worker", self.boot)

    def call(self, name, *args):
        params = ",".join(["%s"] * len(args))
        return self.worker.execute(
            f"SELECT lifecycle.{name}({params}) AS value", args
        ).fetchone()["value"]

    def enqueue(self, cmd, rev=1, key=None):
        with connect(self.settings) as db:
            return db.execute(
                "SELECT lifecycle.enqueue_operation(%s,%s,'operator',%s,%s) AS id",
                (self.ch, cmd, key or uuid4(), rev),
            ).fetchone()["id"]

    def row(self, query):
        with connect(self.admin) as db:
            return db.execute(query).fetchone()

    def launch(self, op, prior=None):
        token = self.call("claim_operation", op)
        self.call("prepare_launch", op, token, prior)
        self.call("record_observation", op, token, "listening", "healthy", "absent")
        self.call("finish_operation", op, token, True, False)
        return token

    def test_real_privileges_and_readiness(self):
        check_readiness(self.settings)
        for login in (self.settings, self.kl_supervisor, self.kl_auditor):
            for query in (
                "CREATE TEMP TABLE channels(i int)",
                "SELECT passphrase_ciphertext FROM channels",
                "UPDATE channels SET enabled=false",
                "DELETE FROM lifecycle.events",
                "TRUNCATE channel_audit",
                "UPDATE channel_audit SET actor='x'",
                "UPDATE lifecycle.snapshots SET revision=4",
                "SET ROLE kl_owner",
                "SELECT lifecycle.set_enabled(NULL,false,'x')",
            ):
                with (
                    self.subTest(query=query),
                    self.assertRaises(psycopg.errors.InsufficientPrivilege),
                    connect(login) as db,
                ):
                    db.execute(query)
        for login, query in [
            (self.settings, "SELECT lifecycle.claim_operation(NULL)"),
            (
                self.kl_supervisor,
                "SELECT lifecycle.enqueue_operation(NULL,NULL,NULL,NULL,NULL)",
            ),
        ]:
            with (
                self.assertRaises(psycopg.errors.InsufficientPrivilege),
                connect(login) as db,
            ):
                db.execute(query)
        with connect(self.kl_auditor) as db:
            self.assertEqual(
                len(db.execute("SELECT * FROM lifecycle.config_history").fetchall()), 1
            )
        self.assertFalse(
            self.row(
                "SELECT bool_or(rolcanlogin) AS login FROM pg_roles WHERE rolname IN ('kl_config','kl_worker','kl_owner')"
            )["login"]
        )

    def test_duplicate_and_rollback(self):
        key = uuid4()
        op = self.enqueue("start", key=key)
        self.assertEqual(op, self.enqueue("start", key=key))
        with self.assertRaises(psycopg.Error):
            self.enqueue("start", rev=2, key=key)
        with self.assertRaises(psycopg.Error), connect(self.settings) as db:
            db.execute(
                "SELECT lifecycle.enqueue_operation(%s,'stop','operator',gen_random_uuid(),NULL)",
                (self.ch,),
            )
            db.execute("SELECT 1/0")
        self.assertEqual(self.row("SELECT count(*) n FROM lifecycle.events")["n"], 1)
        self.launch(op)

    def test_concurrent_start_stop(self):
        barrier = Barrier(2)

        def send(cmd):
            barrier.wait(timeout=5)
            try:
                return self.enqueue(cmd)
            except psycopg.errors.RaiseException:
                return None

        with ThreadPoolExecutor(2) as pool:
            _, stop = pool.map(send, ("start", "stop"))
        self.assertIsNotNone(stop)
        self.assertEqual(
            self.row("SELECT current_op FROM lifecycle.channel_intent")["current_op"],
            stop,
        )
        self.assertEqual(self.row("SELECT count(*) n FROM lifecycle.queue")["n"], 1)

    def test_stop_supersedes_restart_and_preserves_port(self):
        self.launch(self.enqueue("start"))
        self.assertEqual(self.replace(self.ch, bind_port=12021).status_code, 200)
        restart = self.enqueue("restart", 2)
        token = self.call("claim_operation", restart)
        stop = self.enqueue("stop", None)
        with self.assertRaises(psycopg.Error):
            self.call("prepare_launch", restart, token, 1)
        self.assertEqual(self.create(3, enabled=True, bind_port=12020).status_code, 409)
        token = self.call("claim_operation", stop)
        self.call("finish_operation", stop, token, True, True)
        self.assertEqual(self.create(3, enabled=True, bind_port=12020).status_code, 201)
        self.assertEqual(self.create(4, enabled=True, bind_port=12021).status_code, 409)

    def test_disable_requires_confirmation_and_explicit_enable(self):
        self.launch(self.enqueue("start"))
        self.assertEqual(self.replace(self.ch, enabled=False).status_code, 409)
        op = self.enqueue("disable")
        token = self.call("claim_operation", op)
        with self.assertRaises(psycopg.Error):
            self.call("finish_operation", op, token, True, False)
        self.assertTrue(self.row("SELECT enabled FROM channels")["enabled"])
        with self.assertRaises(psycopg.Error):
            self.enqueue("enable")
        self.call("finish_operation", op, token, True, True)
        self.assertFalse(self.row("SELECT enabled FROM channels")["enabled"])
        self.assertIsNone(self.row("SELECT * FROM lifecycle.port_reservations"))
        self.enqueue("enable", 2)
        self.assertTrue(self.row("SELECT enabled FROM channels")["enabled"])
        self.assertEqual(self.row("SELECT count(*) n FROM channel_audit")["n"], 3)

    def test_session_fence_and_boot(self):
        op = self.enqueue("start")
        old = self.call("claim_operation", op)
        self.worker.close()
        self.register()
        token = self.call("claim_operation", op)
        self.assertGreater(token, old)
        with self.assertRaises(psycopg.Error):
            self.call("read_launch_config", op, old)
        self.call("prepare_launch", op, token, None)
        self.worker.close()
        self.boot = uuid4()
        self.register()
        with self.assertRaises(psycopg.Error):
            self.call("begin_recovery", self.ch, 1, self.boot)
        with self.assertRaises(psycopg.Error):
            self.call("claim_operation", op)
        self.assertEqual(
            self.row("SELECT desired_state FROM lifecycle.channel_intent")[
                "desired_state"
            ],
            "stopped",
        )
        stop = self.enqueue("stop")
        self.call(
            "finish_operation", stop, self.call("claim_operation", stop), True, True
        )
        self.launch(self.enqueue("start"))

    def test_recovery_snapshot_and_budget(self):
        op = self.enqueue("start")
        token = self.launch(op)
        self.assertEqual(
            self.replace(self.ch, bind_port=12021, passphrase=None).status_code, 200
        )
        for gen in range(1, 5):
            self.call("record_observation", op, token, "failed", "exited", "absent", 1)
            if gen == 4:
                with self.assertRaisesRegex(psycopg.Error, "budget exhausted"):
                    self.call("begin_recovery", self.ch, gen, self.boot)
                break
            op = self.call("begin_recovery", self.ch, gen, self.boot)
            with self.assertRaises(psycopg.Error):
                self.call("claim_operation", op)
            time.sleep(2 ** (gen - 1))
            token = self.launch(op, gen)
            self.assertEqual(
                self.row(
                    "SELECT port FROM lifecycle.port_reservations WHERE runtime_generation IS NOT NULL"
                )["port"],
                12020,
            )
        self.assertEqual(
            self.row(
                "SELECT count(DISTINCT ciphertext) n FROM lifecycle.snapshots WHERE revision=1"
            )["n"],
            1,
        )
        self.enqueue("stop")
        with self.assertRaises(psycopg.Error):
            self.call("begin_recovery", self.ch, 4, self.boot)

    def test_restart_and_same_boot_adoption(self):
        op = self.enqueue("start")
        old = self.launch(op)
        self.worker.close()
        self.register()
        new = self.call("adopt_operation", op, 1)
        with self.assertRaises(psycopg.Error):
            self.call("record_observation", op, old, "streaming", "healthy", "present")
        self.call("record_observation", op, new, "streaming", "healthy", "present")
        self.assertEqual(self.replace(self.ch, bind_port=12021).status_code, 200)
        restart = self.enqueue("restart", 2)
        self.launch(restart, 1)
        self.assertEqual(
            self.row("SELECT applied_revision FROM lifecycle.status")[
                "applied_revision"
            ],
            2,
        )
        self.assertIsNone(
            self.row("SELECT * FROM lifecycle.port_reservations WHERE port=12020")
        )

    def test_snapshot_scope_and_no_recovery_after_host_restart(self):
        op = self.enqueue("start")
        token = self.call("claim_operation", op)
        cfg = self.worker.execute(
            "SELECT * FROM lifecycle.read_launch_config(%s,%s)", (op, token)
        ).fetchone()
        self.assertEqual(
            self.settings.cipher.decrypt(cfg["secret"]), b"fixture-key-123"
        )
        self.call("prepare_launch", op, token, None)
        self.call("record_observation", op, token, "streaming", "healthy", "present")
        self.call("finish_operation", op, token, True, False)
        self.call("record_observation", op, token, "failed", "exited", "absent", 1)
        self.worker.close()
        old = self.boot
        self.boot = uuid4()
        self.register()
        for boot in (old, self.boot):
            with self.assertRaises(psycopg.Error):
                self.call("begin_recovery", self.ch, 1, boot)
        with self.assertRaises(psycopg.Error):
            self.enqueue("restart")
        self.assertIsNone(self.row("SELECT * FROM lifecycle.queue"))
