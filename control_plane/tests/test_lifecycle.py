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
        if prior is not None:
            self.certify()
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
        self.certify()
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
        self.certify()
        self.call("finish_operation", op, token, True, True)
        self.assertFalse(self.row("SELECT enabled FROM channels")["enabled"])
        self.assertIsNone(self.row("SELECT * FROM lifecycle.port_reservations"))
        self.enqueue("enable", 2)
        self.assertTrue(self.row("SELECT enabled FROM channels")["enabled"])
        self.assertEqual(self.row("SELECT count(*) n FROM channel_audit")["n"], 3)

    def test_session_fence_and_boot(self):
        op = self.enqueue("start")
        old = self.call("claim_operation", op)
        self.close_worker(self.worker)
        self.register()
        token = self.call("claim_operation", op)
        self.assertGreater(token, old)
        with self.assertRaises(psycopg.Error):
            self.call("read_launch_config", op, old)
        self.call("prepare_launch", op, token, None)
        self.close_worker(self.worker)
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
        token = self.call("claim_operation", stop)
        self.certify()
        self.call("finish_operation", stop, token, True, True)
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
        self.close_worker(self.worker)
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
        self.close_worker(self.worker)
        old = self.boot
        self.boot = uuid4()
        self.register()
        for boot in (old, self.boot):
            with self.assertRaises(psycopg.Error):
                self.call("begin_recovery", self.ch, 1, boot)
        with self.assertRaises(psycopg.Error):
            self.enqueue("restart")
        self.assertIsNone(self.row("SELECT * FROM lifecycle.queue"))

    def test_rejected_restart_preserves_owner(self):
        op = self.enqueue("start")
        token = self.launch(op)
        self.replace(self.ch, bind_port=12021)
        restart = self.enqueue("restart", 2)
        self.call("record_observation", op, token, "streaming", "healthy", "present")
        rejected = self.call("claim_operation", restart)
        self.call("finish_operation", restart, rejected, False, False)
        self.call("record_observation", op, token, "listening", "healthy", "absent")
        self.close_worker(self.worker)
        self.register()
        token = self.call("adopt_operation", op, 1)
        self.call("record_observation", op, token, "failed", "exited", "absent")
        self.call("begin_recovery", self.ch, 1, self.boot)
        self.assertEqual(
            self.row("SELECT generation,revision FROM lifecycle.queue"),
            dict(generation=3, revision=1),
        )

    def test_unconfirmed_stop_and_slot(self):
        self.launch(self.enqueue("start"))
        stop = self.enqueue("stop", None)
        token = self.call("claim_operation", stop)
        self.assertEqual(
            self.worker.execute("SELECT slot,channel FROM lifecycle.queue").fetchone(),
            dict(slot=1, channel=self.ch),
        )
        for state in ("unknown", "orphaned"):
            self.call("record_observation", stop, token, state, "unknown", "unknown")
        self.call("finish_operation", stop, token, False, False)
        self.assertEqual(
            self.worker.execute(
                "SELECT slot,channel,runtime_generation,observed_state,process_health FROM lifecycle.status"
            ).fetchone(),
            dict(
                slot=1,
                channel=self.ch,
                runtime_generation=1,
                observed_state="orphaned",
                process_health="unknown",
            ),
        )
        with self.assertRaises(psycopg.Error):
            self.enqueue("start")

    def test_takeover_after_patch_needs_new_observation(self):
        op = self.enqueue("start")
        t = self.call("claim_operation", op)
        self.call("prepare_launch", op, t, None)
        self.call("record_observation", op, t, "listening", "healthy", "absent")
        self.close_worker(self.worker)
        self.assertEqual(self.replace(self.ch, bind_port=12021).status_code, 200)
        self.register()
        t = self.call("claim_operation", op)
        self.call("prepare_launch", op, t, None)
        with self.assertRaises(psycopg.Error):
            self.call("finish_operation", op, t, True, False)
        self.call("record_observation", op, t, "listening", "healthy", "absent")
        self.call("finish_operation", op, t, True, False)
        self.assertEqual(
            self.row("SELECT applied_revision FROM lifecycle.status")[
                "applied_revision"
            ],
            1,
        )

    def test_no_ciphertext_detail(self):
        from psycopg.types.json import Jsonb

        for cfg in (
            {"enabled": False},
            {"bind_port": 12020},
            {"bind_port": 0, "enabled": True},
        ):
            with (
                self.assertRaises(psycopg.Error) as error,
                connect(self.settings) as db,
            ):
                db.execute(
                    "SELECT lifecycle.save_config(%s,1,1,%s,false,NULL,'x')",
                    (self.ch, Jsonb(cfg)),
                )
            self.assertIsNone(error.exception.diag.message_detail)
            self.assertNotIn("Failing row", str(error.exception))

    def test_auditor_cannot_block_worker_or_writer(self):
        self.close_worker(self.worker)
        with connect(self.kl_auditor) as auditor:
            auditor.autocommit = True
            for key in (2, 3):
                for fn in ("pg_advisory_lock", "pg_try_advisory_xact_lock_shared"):
                    with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                        auditor.execute(f"SELECT {fn}(1263292240,{key})")
            self.register()
            self.assertEqual(self.replace(self.ch).status_code, 200)
            self.launch(self.enqueue("start", 2))

    def test_repeatable_read_cannot_use_stale_snapshot(self):
        op = self.enqueue("start")
        t = self.launch(op)
        self.worker.autocommit = False
        self.worker.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        self.worker.execute("SELECT 1")
        self.enqueue("stop", None)
        with self.assertRaisesRegex(psycopg.Error, "require read committed"):
            self.call("record_observation", op, t, "streaming", "healthy", "present")

    def test_restore_runtime_acl(self):
        from pathlib import Path
        import subprocess
        from psycopg.conninfo import make_conninfo

        name = "restore_" + uuid4().hex
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute(f"CREATE DATABASE {name}")
        cmd = [*self.docker, "exec", "-i", self.container]
        dump = subprocess.check_output(
            [*cmd, "pg_dump", "-U", "postgres", "-Fc", "kliper"]
        )
        subprocess.run(
            [*cmd, "pg_restore", "-U", "postgres", "-e", "-d", name],
            input=dump,
            check=True,
        )
        grants = """
            SELECT rolname, has_database_privilege(rolname,current_database(),'CONNECT') AS conn,
                has_database_privilege(rolname,current_database(),'TEMP') AS temp,
                has_database_privilege(rolname,current_database(),'CREATE') AS create_db_objects,
                ARRAY(SELECT concat_ws('.',table_schema,table_name,privilege_type)
                    FROM information_schema.table_privileges WHERE grantee=rolname ORDER BY 1) AS tables,
                ARRAY(SELECT concat_ws('.',table_schema,table_name,column_name,privilege_type)
                    FROM information_schema.column_privileges WHERE grantee=rolname ORDER BY 1) AS cols,
                ARRAY(SELECT oid::regprocedure::text FROM pg_proc
                    WHERE (pronamespace='lifecycle'::regnamespace OR proname LIKE 'pg%advisory%lock%')
                    AND has_function_privilege(rolname,oid,'execute') ORDER BY 1) AS routines,
                has_sequence_privilege(rolname,'lifecycle.fence','USAGE') AS seq,
                has_schema_privilege(rolname,'lifecycle','CREATE') AS ddl,
                has_schema_privilege(rolname,'lifecycle','USAGE') AS usage
            FROM pg_roles WHERE rolname IN ('kl_api','kl_supervisor','kl_auditor','kl_migrator','kl_authority')
            ORDER BY rolname
        """
        with (
            psycopg.connect(self.admin.dsn) as source,
            psycopg.connect(make_conninfo(self.admin.dsn, dbname=name)) as restored,
        ):
            restored.execute(Path("control_plane/database_acl.sql").read_text())
            self.assertEqual(
                source.execute(grants).fetchall(), restored.execute(grants).fetchall()
            )
            rows = {r[0]: r for r in restored.execute(grants).fetchall()}
            self.assertEqual(len(rows), 5)
            self.assertEqual(rows["kl_authority"][4], [])
            authority = {
                r.split("(")[0]
                for r in rows["kl_authority"][6]
                if r.startswith("lifecycle.")
            }
            self.assertEqual(
                authority,
                {
                    "lifecycle.authority_state",
                    "lifecycle.authority_pulse",
                    "lifecycle.certify_exit",
                    "lifecycle.certify_vacant",
                    "lifecycle.confirm_empty",
                },
            )
            self.assertFalse(
                restored.execute(
                    "SELECT has_database_privilege('kl_api',current_database(),'TEMP')"
                ).fetchone()[0]
            )
