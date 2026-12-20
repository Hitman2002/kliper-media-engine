"""Coordinated rollback of migration 007 to the 006 schema, and its refusals.

The problem this closes was reproduced independently: 006 code on a 007 database is NOT READY,
because check_readiness requires exactly the migrations the code knows. The rollback restores
the 005 function body and removes the 007 registry row, only when the slot is quiet.
"""

from pathlib import Path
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


if __name__ == "__main__":
    unittest.main()
