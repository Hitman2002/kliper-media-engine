"""Persistent simulator restart, quarantine and status integration tests."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4, UUID
import time

from fastapi.testclient import TestClient
import psycopg
from test_api import DatabaseFixture, auth, API
from control_plane.app import create_app
from control_plane.database import connect
from control_plane.persistent_simulation import DiskSimulation
from control_plane.worker import Worker


class RuntimeTests(DatabaseFixture):
    def setUp(self):
        super().setUp()
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("manifest", "observer"):
            (self.root / name).mkdir(mode=0o700)
        self.ch = UUID(
            self.create(enabled=True, passphrase="hidden-fixture-secret").json()["id"]
        )
        self.path = self.root / "manifest/1-1.json"
        self.unit = self.root / "observer/1.json"
        self.worker = None

    def new(self):
        if self.worker:
            self.close_worker(self.worker)
        self.worker = Worker(
            self.kl_supervisor,
            DiskSimulation(self.root / "manifest", self.root / "observer"),
            evidence=self,
        )
        self.addCleanup(self.worker.close)

    def enqueue(self, action="start", ch=None, rev=1):
        with connect(self.settings) as db:
            return db.execute(
                "SELECT lifecycle.enqueue_operation(%s,%s,'tester',gen_random_uuid(),%s) id",
                (ch or self.ch, action, rev),
            ).fetchone()["id"]

    def status(self):
        with TestClient(create_app(self.settings)) as client:
            url = f"{API}/{self.ch}/status"
            self.assertEqual(client.get(url).status_code, 401)
            result = client.get(url, headers=auth())
            self.assertEqual(result.status_code, 200)
            return result.json()

    def start(self):
        self.new()
        op = self.enqueue()
        self.worker.poll()
        self.assertTrue(self.status()["reliable"])
        return op

    def test_new_interpreter_after_patch(self):
        op = self.start()
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("hidden-fixture-secret", self.path.read_text())
        self.assertEqual(json.loads(self.path.read_text())["operation"], str(op))
        previous = self.unit.read_bytes()
        self.close_worker(self.worker)
        self.worker = None
        self.replace(self.ch, bind_port=12021)
        script = """
from pathlib import Path
from cryptography.fernet import Fernet
from control_plane.settings import Settings
from control_plane.persistent_simulation import DiskSimulation
from control_plane.worker import Worker
root=Path(input())
worker=Worker(Settings(input(),Fernet(input().encode()),()),DiskSimulation(root/'manifest',root/'observer'))
worker.poll()
worker.close()
"""
        subprocess.run(
            [sys.executable, "-c", script],
            input=f"{self.root}\n{self.kl_supervisor.dsn}\n{self.key.decode()}\n",
            text=True,
            check=True,
        )
        self.assertEqual(self.unit.read_bytes(), previous)
        self.assertEqual(self.status()["applied_revision"], 1)
        self.assertTrue(self.status()["reliable"])

    def test_crash_after_manifest(self):
        self.new()
        self.enqueue()
        with (
            patch.object(
                self.worker.backend, "_activate", side_effect=InterruptedError
            ),
            self.assertRaises(InterruptedError),
        ):
            self.worker.poll()
        before = self.path.read_bytes()
        self.new()
        self.worker.poll()
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(self.status()["observed_state"], "listening")

    def test_crash_after_activation_then_patch(self):
        self.new()
        op = self.enqueue()
        with (
            patch.object(self.worker, "_observe", side_effect=InterruptedError),
            self.assertRaises(InterruptedError),
        ):
            self.worker.poll()
        old = self.worker.tokens[op]
        before = self.unit.read_bytes()
        self.replace(self.ch, bind_port=12021)
        self.new()
        self.worker.poll()
        self.assertEqual(before, self.unit.read_bytes())
        self.assertEqual(self.status()["applied_revision"], 1)
        with self.assertRaises(psycopg.Error):
            self.worker._call(
                "record_observation", op, old, "streaming", "healthy", "present"
            )
        self.assertEqual(self.status()["observed_state"], "listening")

    def test_quarantine_restart_and_safe_stop(self):
        self.start()
        saved = self.path.read_bytes()
        self.path.unlink()
        self.new()
        self.worker.poll()
        self.new()
        self.worker.poll()
        state = self.status()
        self.assertTrue(state["quarantined"])
        self.assertEqual(state["runtime_generation"], 1)
        self.assertEqual(state["observed_state"], "orphaned")
        self.assertEqual(state["process_health"], "unknown")
        self.assertEqual(state["last_confirmed_state"], "listening")
        self.assertFalse(state["reliable"])
        self.assertIsNotNone(state["quarantine_since"])
        for action in ("start", "restart"):
            with self.assertRaises(psycopg.Error):
                self.enqueue(action)
        with self.assertRaises(psycopg.Error):
            self.worker._call("begin_recovery", self.ch, 1, self.worker.boot)
        self.replace(self.ch, bind_port=12021)
        self.assertEqual(self.create(2, enabled=True, bind_port=12020).status_code, 409)
        self.enqueue("stop", rev=None)
        self.worker.poll()
        self.assertTrue(self.status()["quarantined"])
        self.path.write_bytes(saved)
        self.path.chmod(0o600)
        self.enqueue("stop", rev=None)
        self.worker.poll()
        end = self.status()
        self.assertFalse(end["quarantined"])
        self.assertTrue(end["exit_confirmed"])
        self.assertIsNone(end["runtime_generation"])

    def test_invalid_manifests_isolate_ten(self):
        self.new()
        self.enqueue()
        ids = [self.ch]
        for slot in range(2, 11):
            ch = UUID(self.create(slot, enabled=True).json()["id"])
            ids.append(ch)
            self.enqueue(ch=ch)
        self.worker.poll()
        files = [self.root / f"manifest/{n}-1.json" for n in range(1, 11)]
        files[0].write_text("{")
        files[1].write_bytes(b"invalid")
        files[2].unlink()
        files[2].symlink_to(files[9])
        for path, field, value in zip(
            files[3:7],
            ["generation", "revision", "boot", "artifact"],
            [2, 99, str(uuid4()), "x"],
        ):
            path.write_text(
                json.dumps(
                    json.loads(path.read_text()) | {field: value}, sort_keys=True
                )
            )
        files[7].chmod(0o644)
        other = self.root / "observer/9.json"
        body = json.loads(other.read_text())
        body["identity"]["invocation"] = str(uuid4())
        other.write_text(json.dumps(body, sort_keys=True))
        self.new()
        self.worker.poll()
        self.assertEqual(self.worker.quarantine, set(range(1, 10)))
        self.assertEqual(
            self.worker.db.execute(
                "SELECT count(*) n FROM lifecycle.runtime WHERE runtime_generation=1"
            ).fetchone()["n"],
            10,
        )
        self.assertEqual(
            self.worker.db.execute(
                "SELECT observed_state FROM lifecycle.runtime WHERE slot=10"
            ).fetchone()["observed_state"],
            "listening",
        )

    def test_recovery_uses_authorized_port(self):
        self.start()
        self.replace(self.ch, bind_port=12021)
        self.worker.backend.observer.write(
            "1.json", json.loads(self.unit.read_text()) | dict(state="exited")
        )
        self.new()
        self.worker.poll()
        time.sleep(1.1)
        self.worker.poll()
        self.assertEqual(self.status()["runtime_generation"], 2)
        self.assertEqual(json.loads(self.unit.read_text())["identity"]["port"], 12020)

    def test_boot_and_stale_generation(self):
        self.start()
        with self.assertRaises(psycopg.Error):
            self.worker._call("record_quarantine", self.ch, 0, "identity")
        self.close_worker(self.worker)
        with patch("control_plane.worker.kernel_boot", return_value=uuid4()):
            self.new()
        self.worker.poll()
        self.assertEqual(self.status()["quarantine_reason"], "boot")
        self.assertFalse(self.status()["reliable"])
        self.assertEqual(self.status()["desired_state"], "stopped")

    def test_stale_and_permissions(self):
        op = self.start()
        with connect(self.admin) as db:
            with self.assertRaises(psycopg.Error), db.transaction():
                db.execute(
                    "UPDATE lifecycle.channel_observations SET observed_at=observed_at-interval '1 minute'"
                )
        with (
            self.assertRaises(psycopg.errors.InsufficientPrivilege),
            connect(self.settings) as db,
        ):
            db.execute(
                "SELECT lifecycle.record_quarantine(%s,1,'identity')", (self.ch,)
            )
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.worker.db.execute("DELETE FROM lifecycle.quarantine")
        self.worker._call(
            "record_observation",
            op,
            self.worker.tokens[op],
            "failed",
            "exited",
            "absent",
        )
        with self.assertRaises(psycopg.Error):
            self.worker._call(
                "record_observation",
                op,
                self.worker.tokens[op],
                "listening",
                "healthy",
                "absent",
            )
        self.assertTrue(self.status()["exit_confirmed"])

    def test_telemetry_ages_out(self):
        self.start()
        time.sleep(15.1)
        stale = self.status()
        self.assertGreater(stale["age_seconds"], 15)
        self.assertEqual(stale["observed_state"], "unknown")
        self.assertEqual(stale["last_confirmed_state"], "listening")
        self.assertFalse(stale["reliable"])

    def test_upgrade_003_keeps_audit(self):
        from dataclasses import replace
        from psycopg.conninfo import make_conninfo
        from control_plane import database
        from psycopg.types.json import Jsonb

        name = "upgrade_" + uuid4().hex
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute(f"CREATE DATABASE {name} OWNER kl_owner")
        legacy = replace(self.admin, dsn=make_conninfo(self.admin.dsn, dbname=name))
        with patch.object(
            database,
            "migration_files",
            return_value=dict(list(database.migration_files().items())[:3]),
        ):
            database.migrate(legacy)
        with connect(legacy) as db:
            db.execute(
                "SELECT lifecycle.save_config(%s,1,NULL,%s,false,NULL,'fixture')",
                (self.ch, Jsonb(dict(enabled=True, bind_port=12020))),
            )
            before = db.execute("SELECT * FROM channel_audit").fetchall()
        database.migrate(legacy)
        database.migrate(legacy)
        with connect(legacy) as db:
            self.assertEqual(
                db.execute("SELECT * FROM channel_audit").fetchall(), before
            )
            self.assertEqual(len(database.schema_versions(db)), 7)
            self.assertEqual(
                db.execute("SELECT count(*) n FROM lifecycle.quarantine").fetchone()[
                    "n"
                ],
                0,
            )

    def test_confirmed_stop_in_new_epoch(self):
        self.start()
        self.new()
        self.enqueue("stop", rev=None)
        self.worker.poll()
        self.assertTrue(self.status()["exit_confirmed"])
        self.assertEqual(self.status()["observed_state"], "stopped")

    def test_parent_link_rejected(self):
        self.start()
        private = self.root / "manifest"
        private.rename(self.root / "actual")
        private.symlink_to(self.root / "actual", target_is_directory=True)
        self.new()
        self.worker.poll()
        self.assertTrue(self.status()["quarantined"])
        self.assertEqual(self.status()["quarantine_reason"], "backend")
