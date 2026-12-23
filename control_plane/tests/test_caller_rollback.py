"""Coordinated rollback of migration 007 to the 006 schema, and its refusals.

The problem this closes was reproduced independently: 006 code on a 007 database is NOT READY,
because check_readiness requires exactly the migrations the code knows. The rollback restores
the 005 function body and removes the 007 registry row, only when the slot is quiet.
"""

from pathlib import Path
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb
from test_api import DatabaseFixture
from control_plane import database
from control_plane.simulation import SimulatedBackend
from control_plane.worker import Worker
from control_plane.database import (
    connect,
    InvalidStoredConfiguration,
    check_readiness,
    migrate,
)

REPO = Path(__file__).resolve().parents[2]
QUIET = (REPO / "lab/upgrade/caller/quiet-check.sql").read_text()
DOWN = (REPO / "lab/upgrade/caller/rollback-007.sql").read_text()
M005 = (REPO / "control_plane/migrations/005_authority.sql").read_text()


def body_005():
    start = M005.index("CREATE FUNCTION lifecycle.authority_state")
    first = M005.index("$$", start) + 2
    return M005[first : M005.index("$$", first)]


def only_006():
    files = dict(list(database.migration_files().items())[:6])
    return patch.object(database, "migration_files", return_value=files)


class Rollback007(DatabaseFixture):
    def sql(self, text, ack=None):
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            if ack is not None:
                db.execute(f"SET kliper.rollback_007_ack = '{ack}'")
            db.execute(text)

    def test_read_committed_is_requested_and_asserted(self):
        self.addCleanup(self.restore)
        self.assertIn("BEGIN ISOLATION LEVEL READ COMMITTED;", DOWN)
        # A session whose default is stricter must not change the outcome ...
        with psycopg.connect(
            self.admin.dsn,
            autocommit=True,
            options="-c default_transaction_isolation=serializable",
        ) as db:
            db.execute(DOWN)
        self.assertEqual(len(self.versions()), 6)
        migrate(self.kl_migrator)
        # ... and a transaction forced into a snapshot isolation level is refused.
        strict = DOWN.replace(
            "BEGIN ISOLATION LEVEL READ COMMITTED;",
            "BEGIN ISOLATION LEVEL REPEATABLE READ;",
        )
        with self.assertRaisesRegex(psycopg.Error, "must run in READ COMMITTED"):
            self.sql(strict)
        self.assertEqual(len(self.versions()), 7)
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute("ROLLBACK")  # the refused transaction was not left open

    def versions(self):
        with psycopg.connect(self.admin.dsn) as db:
            return [
                r[0]
                for r in db.execute("SELECT version FROM schema_migrations ORDER BY 1")
            ]

    def prosrc(self):
        with psycopg.connect(self.admin.dsn) as db:
            return db.execute(
                "SELECT prosrc FROM pg_proc WHERE proname='authority_state'"
            ).fetchone()[0]

    def restore(self):
        migrate(self.kl_migrator)
        # The guard stays dormant after a roll-forward. Remove it here so that other test
        # classes (restore ACL comparison) see a pristine schema.
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute(
                "DROP TRIGGER IF EXISTS caller_profile_guard ON lifecycle.snapshots"
            )
            db.execute("DROP FUNCTION IF EXISTS lifecycle.caller_profile_guard()")

    def test_not_ready_problem_is_reproduced_and_rollback_fixes_it(self):
        self.addCleanup(self.restore)
        self.assertEqual(len(self.versions()), 7)
        with only_006(), self.assertRaises(InvalidStoredConfiguration):
            check_readiness(self.settings)  # 006 code on a 007 database
        check_readiness(self.settings)  # 007 code on 007 is ready
        self.sql(DOWN)
        self.assertEqual(len(self.versions()), 6)
        self.assertNotIn("007_caller_profile.sql", self.versions())
        self.assertEqual(self.prosrc(), body_005())
        with only_006():
            check_readiness(self.settings)  # 006/006 READY again
        with self.assertRaises(InvalidStoredConfiguration):
            check_readiness(
                self.settings
            )  # and 007 code on 006 is not ready until migrated
        migrate(self.kl_migrator)  # roll forward again works
        self.assertEqual(len(self.versions()), 7)
        check_readiness(self.settings)

    def test_n1_ready_is_200_on_006_even_with_a_leftover_caller_network_profile(self):
        """N-1: API readiness proves neither the network profile nor a complete rollback.

        The real 006 code on the real 006 database answers HTTP 200 on /health/ready. In the same state the
        slot namespace still holds the Caller profile, and the independent profile gate refuses to continue.
        """
        import os
        import sys
        import tempfile

        from test_caller_network import LAB, MODE, UNSHARE

        if MODE not in UNSHARE:
            self.skipTest("KLIPER_TEST_NETNS is not set")
        self.addCleanup(self.restore)
        self.sql(DOWN)
        with only_006():
            self.assertEqual(self.client.get("/health/ready").status_code, 200)
            check_readiness(self.settings)
            with tempfile.TemporaryDirectory() as temp:
                for args in (("scratch", "caller"), ("listener",)):
                    subprocess.run(
                        [sys.executable, str(LAB / "render.py"), *args],
                        cwd=temp,
                        check=True,
                    )
                tool = REPO / "lab/upgrade/caller/profile_check.py"
                script = (
                    "ip link set lo up && nft -f scratch/gateway-caller.nft && "
                    f"{sys.executable} -I {tool} --expect listener --listener listener/gateway.nft "
                    "--caller scratch/gateway-caller.nft"
                )
                done = subprocess.run(
                    [*UNSHARE[MODE], "sh", "-c", script], cwd=temp, capture_output=True, text=True, timeout=60
                )  # fmt: skip
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn("matches=caller expected=listener", done.stdout)
            self.assertEqual(
                self.client.get("/health/ready").status_code, 200
            )  # still READY
        self.assertTrue(os.path.exists(tool))

    def test_rollback_is_not_a_migration(self):
        self.assertNotIn("rollback", " ".join(database.migration_files()))

    def test_refused_with_a_caller_snapshot_unless_the_exact_count_is_acknowledged(
        self,
    ):
        self.addCleanup(self.restore)
        channel = UUID(
            self.create(enabled=True, allowed_cidrs=["127.0.0.1/32"]).json()["id"]
        )
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute(
                "INSERT INTO lifecycle.snapshots(channel, generation, revision, configuration)"
                " VALUES (%s, 1, 1, %s)",
                (channel, Jsonb({"mode": "caller", "remote_port": 12021})),
            )
        for ack in (None, "0", "2", "x"):
            with self.subTest(ack=ack), self.assertRaises(psycopg.Error):
                self.sql(DOWN, ack)
            self.assertEqual(len(self.versions()), 7)
            self.assertNotEqual(self.prosrc(), body_005())
        self.sql(DOWN, "1")
        self.assertEqual(len(self.versions()), 6)
        with psycopg.connect(self.admin.dsn) as db:  # history is kept, never deleted
            n = db.execute(
                "SELECT count(*) FROM lifecycle.snapshots WHERE configuration->>'mode'='caller'"
            ).fetchone()[0]
        self.assertEqual(n, 1)

    def test_refused_while_an_operation_is_unfinished(self):
        self.addCleanup(self.restore)
        channel = UUID(
            self.create(enabled=True, allowed_cidrs=["127.0.0.1/32"]).json()["id"]
        )
        worker = Worker(
            self.kl_supervisor, SimulatedBackend()
        )  # registers the host row
        self.addCleanup(worker.close)
        with connect(self.settings) as db:
            db.execute(
                "SELECT lifecycle.enqueue_operation(%s,'start','test',gen_random_uuid(),1)",
                (channel,),
            )
        with self.assertRaisesRegex(psycopg.Error, "operation is not finished"):
            self.sql(DOWN)
        self.assertEqual(len(self.versions()), 7)

    def test_refused_when_007_is_not_installed(self):
        self.addCleanup(self.restore)
        self.sql(DOWN)
        with self.assertRaisesRegex(psycopg.Error, "not installed"):
            self.sql(DOWN)


class Concurrency007(DatabaseFixture):
    """R-24: rollback, migrate and lifecycle writers share one lock order (1 then 2)."""

    sql = Rollback007.sql
    versions = Rollback007.versions
    prosrc = Rollback007.prosrc
    restore = Rollback007.restore
    LOCK_WAIT = (
        "SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND NOT granted "
        "AND classid=1263292240 AND objid=%s"
    )

    def waiting(self, lock):
        with psycopg.connect(self.admin.dsn) as db:
            return db.execute(self.LOCK_WAIT, (lock,)).fetchone()[0]

    def wait_blocked(self, lock):
        for _ in range(100):
            if self.waiting(lock):
                return
            time.sleep(0.05)
        self.fail(f"nobody is waiting for lock {lock}")

    def run_in_thread(self, call):
        box = {}

        def target():
            try:
                call()
            except Exception as error:  # noqa: BLE001 - the test inspects it
                box["error"] = error

        thread = threading.Thread(target=target)
        thread.start()
        return thread, box

    def register_host(self):
        worker = Worker(
            self.kl_supervisor, SimulatedBackend()
        )  # registers the host row
        self.addCleanup(worker.close)

    def create_channel(self, **changes):
        return UUID(self.create(enabled=True, **changes).json()["id"])

    def caller_channel(self):
        return self.create_channel(
            mode="caller",
            bind_host="127.0.0.1",
            bind_port=12020,
            remote_host="127.0.0.1",
            remote_port=12021,
            allowed_cidrs=[],
        )

    def enqueue(self, channel, action="start", conn=None):
        db = conn or connect(self.settings)
        self.addCleanup(db.close)
        db.execute(
            "SELECT lifecycle.enqueue_operation(%s,%s,'test',gen_random_uuid(),1)",
            (channel, action),
        )
        return db

    def hold_rollback_open(self):
        """Run the whole script except its COMMIT: both locks stay held."""
        head = DOWN[: DOWN.rindex("COMMIT;")]
        db = psycopg.connect(self.admin.dsn, autocommit=True)
        self.addCleanup(db.close)
        db.execute(head)
        return db

    def test_rollback_waits_for_an_inflight_enqueue_and_then_sees_it(self):
        self.addCleanup(self.restore)
        self.register_host()
        channel = self.create_channel(allowed_cidrs=["127.0.0.1/32"])
        pending = connect(self.settings)
        pending.autocommit = False
        self.enqueue(channel, conn=pending)  # holds lock 2 until commit
        thread, box = self.run_in_thread(lambda: self.sql(DOWN))
        self.wait_blocked(2)
        self.assertEqual(len(self.versions()), 7)  # nothing happened while it waits
        pending.commit()
        pending.close()
        thread.join(10)
        self.assertIn("operation is not finished", str(box["error"]))
        self.assertEqual(len(self.versions()), 7)

    def test_waiting_caller_start_is_refused_after_the_rollback(self):
        self.addCleanup(self.restore)
        self.register_host()
        channel = self.caller_channel()
        held = self.hold_rollback_open()
        thread, box = self.run_in_thread(lambda: self.enqueue(channel))
        self.wait_blocked(2)
        held.execute("COMMIT")
        thread.join(10)
        self.assertIn("caller profile is not installed", str(box["error"]))
        self.assertEqual(len(self.versions()), 6)
        with psycopg.connect(self.admin.dsn) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM lifecycle.snapshots WHERE configuration->>'mode'='caller'"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute("SELECT count(*) FROM lifecycle.operations").fetchone()[0], 0
            )
        migrate(self.kl_migrator)  # roll forward: the same request is valid again
        self.enqueue(channel).commit()

    def test_waiting_ordinary_start_proceeds_on_006(self):
        self.addCleanup(self.restore)
        self.register_host()
        channel = self.create_channel(allowed_cidrs=["127.0.0.1/32"])
        held = self.hold_rollback_open()
        thread, box = self.run_in_thread(lambda: self.enqueue(channel).commit())
        self.wait_blocked(2)
        held.execute("COMMIT")
        thread.join(10)
        self.assertNotIn("error", box)
        self.assertEqual(len(self.versions()), 6)
        with psycopg.connect(self.admin.dsn) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM lifecycle.operations").fetchone()[0], 1
            )

    def test_migrate_waits_for_rollback_then_reapplies(self):
        self.addCleanup(self.restore)
        held = self.hold_rollback_open()
        thread, box = self.run_in_thread(lambda: migrate(self.kl_migrator))
        self.wait_blocked(1)
        held.execute("COMMIT")
        thread.join(10)
        self.assertNotIn("error", box)
        self.assertEqual(len(self.versions()), 7)

    def test_migrate_waits_for_an_inflight_lifecycle_write(self):
        self.addCleanup(self.restore)
        self.register_host()
        channel = self.create_channel(allowed_cidrs=["127.0.0.1/32"])
        pending = connect(self.settings)
        pending.autocommit = False
        self.enqueue(channel, conn=pending)
        thread, box = self.run_in_thread(lambda: migrate(self.kl_migrator))
        self.wait_blocked(2)
        self.assertTrue(thread.is_alive())
        pending.commit()
        pending.close()
        thread.join(10)
        self.assertNotIn("error", box)

    def test_repeatable_read_writer_is_refused_after_the_rollback(self):
        """R-24 original reproduction: the snapshot predates the wait, so 007 still looks installed."""
        self.addCleanup(self.restore)
        self.register_host()
        channel = self.caller_channel()
        stale = connect(self.settings)
        self.addCleanup(stale.close)
        stale.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        stale.execute(
            "SELECT count(*) FROM public.schema_migrations"
        )  # snapshot taken, 007 visible
        self.sql(DOWN)
        self.assertEqual(len(self.versions()), 6)
        with self.assertRaisesRegex(psycopg.Error, "require.* READ COMMITTED"):
            self.enqueue(channel, conn=stale)
        stale.rollback()
        with psycopg.connect(self.admin.dsn) as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM lifecycle.snapshots WHERE configuration->>'mode'='caller'"
                ).fetchone()[0],
                0,
            )

    def test_every_connection_and_the_migration_run_read_committed(self):
        self.addCleanup(self.restore)
        for role in ("kl_api", "kl_supervisor", "kl_migrator"):
            self.addCleanup(self.reset_role_isolation, role)
            with psycopg.connect(self.admin.dsn, autocommit=True) as db:
                db.execute(
                    f"ALTER ROLE {role} SET default_transaction_isolation = 'serializable'"
                )
        for settings in (self.settings, self.kl_supervisor, self.kl_migrator):
            with connect(settings) as db:
                level = db.execute("SHOW transaction_isolation").fetchone()
                self.assertEqual(level["transaction_isolation"], "read committed")
        migrate(self.kl_migrator)  # would raise if it ran under the role default
        self.register_host()  # the Worker (register_worker) also demands READ COMMITTED
        self.sql(DOWN)
        migrate(self.kl_migrator)
        self.assertEqual(len(self.versions()), 7)

    def reset_role_isolation(self, role):
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute(f"ALTER ROLE {role} RESET default_transaction_isolation")

    def test_no_deadlock_under_mixed_concurrent_use(self):
        self.addCleanup(self.restore)
        self.register_host()
        channel = self.create_channel(allowed_cidrs=["127.0.0.1/32"])
        errors = []

        def attempt(call):
            try:
                call()
            except psycopg.Error as error:
                errors.append(error)

        for _ in range(6):
            calls = [
                lambda: self.enqueue(channel).commit(),
                lambda: migrate(self.kl_migrator),
                lambda: self.sql(DOWN),
                lambda: migrate(self.kl_migrator),
            ]
            threads = [threading.Thread(target=attempt, args=(c,)) for c in calls]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
                self.assertFalse(t.is_alive(), "a worker is stuck")
        self.assertEqual(
            [e for e in errors if getattr(e, "sqlstate", None) == "40P01"], []
        )
        migrate(self.kl_migrator)
        check_readiness(self.settings)

    def disabled_authority(self):
        """An open Authority transaction whose activity is not tracked: pg_stat_activity says 'disabled'."""
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute("ALTER ROLE kl_authority SET track_activities = off")
        self.addCleanup(self.reset_track_activities)
        session = psycopg.connect(self.kl_authority.dsn, autocommit=False)
        self.addCleanup(session.close)
        session.execute("SELECT 1")  # open transaction, nothing finished
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            row = db.execute(
                "SELECT state FROM pg_stat_activity WHERE usename = 'kl_authority' AND pid <> pg_backend_pid()"
            ).fetchone()
        self.assertEqual(
            row[0], "disabled", "the reproduction needs the real disabled state"
        )
        return session

    def reset_track_activities(self):
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute("ALTER ROLE kl_authority RESET track_activities")


class PsqlInvocation(Concurrency007):
    """F-3: the exact psql invocation of the procedure, run with the real psql inside the test container."""

    FLAGS = ["-X", "-At", "-U", "postgres", "-d", "kliper", "-v", "ON_ERROR_STOP=1"]

    def psql(self, script, *settings, on_error_stop=True):
        flags = list(self.FLAGS)
        if not on_error_stop:
            flags = [f for f in flags if f not in ("-v", "ON_ERROR_STOP=1")]
        args = [
            *self.docker, "exec", "-i", self.container, "psql", *flags,
            *[a for line in settings for a in ("-c", line)], "-f", "-",
        ]  # fmt: skip
        return subprocess.run(
            args, input=script, capture_output=True, text=True, timeout=60
        )

    def test_quiet_check_exit_codes(self):
        done = self.psql(QUIET)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("quiet", done.stdout)
        done = self.psql(QUIET, "SET kliper.quiet_mode='running'")
        self.assertEqual(done.returncode, 0, done.stderr)
        done = self.psql(
            QUIET, "SET kliper.quiet_mode='lenient'"
        )  # proves -c reaches the -f session
        self.assertEqual(done.returncode, 3)
        self.assertIn("quiet_mode must be", done.stderr)
        self.register_host()
        channel = self.create_channel(allowed_cidrs=["127.0.0.1/32"])
        self.enqueue(channel).commit()
        done = self.psql(QUIET, "SET kliper.quiet_mode='running'")
        self.assertEqual(done.returncode, 3)
        self.assertIn("operation is not finished", done.stderr)

    def test_q1_the_same_through_psql_exits_non_zero_without_the_quiet_row(self):
        self.disabled_authority()
        for setting in (None, "SET kliper.quiet_mode='running'"):
            done = self.psql(QUIET, setting) if setting else self.psql(QUIET)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("not reliably known", done.stderr)
            self.assertNotIn("quiet", done.stdout)

    def test_without_on_error_stop_a_refusal_still_exits_zero(self):
        """Why the flag is mandatory: the status alone would hide the refusal."""
        self.register_host()
        channel = self.create_channel(allowed_cidrs=["127.0.0.1/32"])
        self.enqueue(channel).commit()
        done = self.psql(QUIET, on_error_stop=False)
        self.assertEqual(
            done.returncode, 0
        )  # exit status 0 although the check was refused
        self.assertIn("ERROR:", done.stderr)
        self.assertNotIn("quiet", done.stdout)

    def test_rollback_refusal_is_exit_3_and_changes_nothing_then_success(self):
        self.addCleanup(self.restore)
        self.register_host()
        channel = self.create_channel(allowed_cidrs=["127.0.0.1/32"])
        self.enqueue(channel).commit()  # unfinished operation
        done = self.psql(DOWN)
        self.assertEqual(done.returncode, 3)
        self.assertIn("operation is not finished", done.stderr)
        self.assertEqual(len(self.versions()), 7)
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute(
                "TRUNCATE channels, lifecycle.host CASCADE"
            )  # fixture reset only
        done = self.psql(DOWN)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(self.versions()), 6)


class QuietCheck(Concurrency007):
    """The read-only check used before package 3 and before the rollback, independent of the API."""

    def quiet(self, mode=None, role=None):
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            if role:
                db.execute(f"SET ROLE {role}")
            if mode:
                db.execute(f"SET kliper.quiet_mode = '{mode}'")
            cur = db.execute(QUIET)
            while cur.description is None and cur.nextset():
                pass
            while (
                cur.description
                and cur.description[0].name != "result"
                and cur.nextset()
            ):
                pass
            return cur.fetchall()

    def test_quiet_when_nothing_is_running(self):
        self.assertEqual(self.quiet(), [("quiet",)])

    def test_unfinished_operation_is_refused(self):
        self.register_host()
        channel = self.create_channel(allowed_cidrs=["127.0.0.1/32"])
        self.enqueue(channel).commit()
        with self.assertRaisesRegex(
            psycopg.Error, "operation is not finished|writer session"
        ):
            self.quiet()
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute("ROLLBACK")

    def test_connected_writer_and_held_lifecycle_lock_are_refused(self):
        pending = connect(self.settings)  # kl_api session, still connected
        self.addCleanup(pending.close)
        with self.assertRaisesRegex(psycopg.Error, "writer session"):
            self.quiet()
        pending.close()
        held = psycopg.connect(self.admin.dsn)
        self.addCleanup(held.close)
        held.execute("SELECT pg_advisory_xact_lock(1263292240, 2)")
        with self.assertRaisesRegex(
            psycopg.Error, "advisory lock|writer session|idle in a transaction"
        ):
            self.quiet()

    def test_running_mode_accepts_the_expected_supervisor_and_strict_mode_does_not(
        self,
    ):
        self.register_host()  # the one expected supervisor session, holding its session lock 3
        self.assertEqual(self.quiet("running"), [("quiet",)])
        with self.assertRaisesRegex(psycopg.Error, "writer session"):
            self.quiet()
        with self.assertRaisesRegex(psycopg.Error, "writer session"):
            self.quiet("strict")

    def test_running_mode_still_refuses_what_would_be_unsafe(self):
        self.register_host()
        api = connect(self.settings)
        self.addCleanup(api.close)
        api.autocommit = False
        api.execute("SELECT 1")  # idle in transaction
        with self.assertRaisesRegex(psycopg.Error, "idle in a transaction"):
            self.quiet("running")
        api.rollback()
        held = psycopg.connect(self.admin.dsn, autocommit=True)
        self.addCleanup(held.close)
        held.execute(
            "SELECT pg_advisory_lock(1263292240, 2)"
        )  # not idle in a transaction
        with self.assertRaisesRegex(psycopg.Error, "advisory lock"):
            self.quiet("running")
        held.execute("SELECT pg_advisory_unlock(1263292240, 2)")
        with self.assertRaisesRegex(psycopg.Error, "quiet_mode"):
            self.quiet("lenient")
        with connect(self.kl_migrator) as migrator:
            migrator.autocommit = True
            migrator.execute("SELECT 1")
            with self.assertRaisesRegex(psycopg.Error, "writer session"):
                self.quiet("running")

    def test_running_mode_refuses_an_unfinished_operation(self):
        self.register_host()
        channel = self.create_channel(allowed_cidrs=["127.0.0.1/32"])
        self.enqueue(channel).commit()
        with self.assertRaisesRegex(psycopg.Error, "operation is not finished"):
            self.quiet("running")

    def test_a_role_that_cannot_see_session_states_is_refused_not_passed(self):
        """F-2: as kl_owner (the role the rollback uses internally) the idle state is hidden."""
        api = connect(self.settings)
        self.addCleanup(api.close)
        api.autocommit = False
        api.execute(
            "SELECT 1"
        )  # idle in a transaction, exactly what the check must catch
        for role in ("kl_owner", "kl_api"):
            with psycopg.connect(self.admin.dsn, autocommit=True) as db:
                db.execute(f"SET ROLE {role}")
                with self.assertRaisesRegex(psycopg.Error, "pg_read_all_stats"):
                    db.execute(QUIET)

    def test_a_pg_read_all_stats_member_sees_everything_and_is_accepted_or_refused_correctly(
        self,
    ):
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute("CREATE ROLE rv_probe NOLOGIN")
            db.execute("GRANT pg_read_all_stats TO rv_probe")
            db.execute("GRANT USAGE ON SCHEMA lifecycle TO rv_probe")
            db.execute(
                "GRANT SELECT ON lifecycle.runtime, lifecycle.operations TO rv_probe"
            )
        self.addCleanup(self.drop_probe_role)
        self.assertEqual(self.quiet(role="rv_probe"), [("quiet",)])
        api = connect(self.settings)
        self.addCleanup(api.close)
        api.autocommit = False
        api.execute("SELECT 1")
        with self.assertRaisesRegex(psycopg.Error, "idle in a transaction"):
            self.quiet(role="rv_probe")

    # ---- Q-1: a session whose state PostgreSQL does not report ("disabled" and the like) ----

    def test_q1_open_authority_transaction_with_disabled_state_is_refused_in_both_modes(
        self,
    ):
        self.disabled_authority()
        for mode in (None, "strict", "running"):
            with (
                self.subTest(mode=mode),
                self.assertRaisesRegex(psycopg.Error, "not reliably known"),
            ):
                self.quiet(mode)

    def test_q1_every_state_outside_the_known_good_set_is_refused(self):
        """NULL, unknown and forbidden states, driven through a stand-in for pg_stat_activity."""
        for state in (None, "disabled", "fastpath function call", "something new", ""):
            with self.subTest(state=state):
                self.assertIn("not reliably known", self.quiet_with_fake_state(state))
        for state in ("idle", "active"):
            with self.subTest(state=state):
                self.assertEqual(self.quiet_with_fake_state(state), "quiet")

    def quiet_with_fake_state(self, state):
        """Run the real script with pg_stat_activity shadowed by the real rows plus one foreign session."""
        literal = "NULL" if state is None else "'" + state + "'"
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute(
                "CREATE TEMP VIEW pg_stat_activity AS "
                "SELECT datname, pid, usename, backend_type, state FROM pg_catalog.pg_stat_activity "
                "UNION ALL SELECT current_database(), 999999, 'kl_authority'::name, 'client backend', "
                + literal
            )
            db.execute("SET search_path = pg_temp, pg_catalog, public")
            try:
                cur = db.execute(QUIET)
                while cur.description is None or cur.description[0].name != "result":
                    cur.nextset()
                return cur.fetchone()[0]
            except psycopg.Error as error:
                return str(error)

    def test_q1_legitimate_authority_and_broker_sessions_are_still_accepted(self):
        """Idle and active kl_authority sessions (the Authority and the Broker) are not writers."""
        authority = connect(self.kl_authority)  # the Authority session is autocommit
        self.addCleanup(authority.close)
        authority.autocommit = True
        authority.execute("SELECT 1")
        self.assertEqual(self.quiet(), [("quiet",)])
        self.assertEqual(self.quiet("running"), [("quiet",)])
        self.register_host()
        self.assertEqual(self.quiet("running"), [("quiet",)])

    def test_q1_a_hidden_state_is_not_cleared_by_closing_the_other_checks(self):
        session = self.disabled_authority()
        session.rollback()
        session.close()
        self.assertEqual(self.quiet(), [("quiet",)])

    def drop_probe_role(self):
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute("DROP OWNED BY rv_probe")
            db.execute("DROP ROLE rv_probe")

    def test_it_changes_nothing(self):
        self.assertIn("READ ONLY", QUIET)
        before = self.versions()
        self.quiet()
        self.assertEqual(self.versions(), before)


if __name__ == "__main__":
    unittest.main()
