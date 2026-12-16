"""Real PostgreSQL regression tests for the channel configuration API."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import time
import unittest

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import httpx
import psycopg
from psycopg.conninfo import conninfo_to_dict

from control_plane.app import create_app
from control_plane.database import connect, migrate
from control_plane.settings import Credential, Settings

API = "/api/v1/channels"
MONITOR = "monitor-test-token"
MANAGE = "manage-test-token"


def auth(token=MANAGE):
    return {"Authorization": f"Bearer {token}"}


FIXTURE_KEY = Fernet.generate_key()


class DatabaseFixture(unittest.TestCase):
    def close_worker(self, worker):
        """Close and wait until PostgreSQL has released the session lock.

        close() returns before the server backend has exited. Authority is bound to
        the lock, so asserting or registering again straight away can race.
        """
        db = getattr(worker, "db", worker)  # a Worker or a raw supervisor session
        if db.closed:
            return worker.close()
        pid = db.info.backend_pid
        worker.close()
        held = "SELECT 1 FROM pg_locks WHERE pid=%s AND locktype='advisory'"
        deadline = time.monotonic() + 10
        with connect(self.admin) as db:
            while db.execute(held, (pid,)).fetchone():
                self.assertLess(time.monotonic(), deadline, "session lock not released")
                time.sleep(0.01)

    @classmethod
    def setUpClass(cls):
        container = os.environ["KLIPER_TEST_PG_CONTAINER"]
        if len(container) != 64 or any(c not in "0123456789abcdef" for c in container):
            raise RuntimeError("expected test container ID")
        cls.docker = ["docker", "-H", "unix:///var/run/docker.sock"]
        cls.container = container
        metadata = json.loads(
            subprocess.check_output([*cls.docker, "inspect", container])
        )[0]
        bindings = metadata["NetworkSettings"]["Ports"]["5432/tcp"]
        dsn = conninfo_to_dict(os.environ["KLIPER_TEST_DSN"])
        expected = {"HostIp": "127.0.0.1", "HostPort": dsn.get("port")}
        if (
            metadata["Config"]["Labels"].get("io.kliper.control-test") != "true"
            or expected not in bindings
            or dsn.get("host") != "127.0.0.1"
            or dsn.get("dbname") != "kliper"
            or dsn.keys() - {"host", "port", "dbname", "user", "password"}
        ):
            raise RuntimeError(
                "test database must belong to the labeled loopback fixture"
            )
        cls.key = FIXTURE_KEY
        cls.settings = Settings(
            os.environ["KLIPER_TEST_DSN"],
            Fernet(cls.key),
            tuple(
                Credential(role, role, sha256(token.encode()).hexdigest())
                for role, token in (("monitor", MONITOR), ("manage", MANAGE))
            ),
        )
        from dataclasses import replace
        from secrets import token_hex
        from psycopg import sql
        from psycopg.conninfo import make_conninfo

        cls.admin = cls.settings
        with connect(cls.admin) as db:
            db.execute("SELECT pg_advisory_xact_lock(1263292240, 4)")
            if not db.execute(
                "SELECT 1 FROM pg_roles WHERE rolname='kl_owner'"
            ).fetchone():
                db.execute(Path("control_plane/bootstrap.sql").read_text())
                db.execute(Path("control_plane/database_acl.sql").read_text())
            for role in (
                "kl_migrator",
                "kl_api",
                "kl_supervisor",
                "kl_authority",
                "kl_auditor",
            ):
                password = token_hex(24)
                db.execute(
                    sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(password)
                    )
                )
                setattr(
                    cls,
                    role,
                    replace(
                        cls.admin,
                        dsn=make_conninfo(cls.admin.dsn, user=role, password=password),
                    ),
                )
        cls.settings = cls.kl_api
        migrate(cls.kl_migrator)
        migrate(cls.kl_migrator)

    def setUp(self):
        with connect(self.admin) as db:
            db.execute("TRUNCATE channels, lifecycle.host CASCADE")
        self.client = TestClient(create_app(self.settings))
        self.addCleanup(self.client.close)

    def certify(self, target=None, op=None, token=None):
        """Independent fixture login models the already observed simulated exit."""
        from psycopg.types.json import Jsonb

        with connect(self.kl_authority) as db:
            snapshot = db.execute(
                "SELECT lifecycle.authority_state(%s) s",
                (target.channel if target else self.ch,),
            ).fetchone()["s"]
            if snapshot["runtime"] is not None:
                db.execute(
                    "SELECT lifecycle.certify_exit(%s,gen_random_uuid(),gen_random_uuid())",
                    (Jsonb(snapshot),),
                )

    def supports(self, slot):
        return True

    def command(self, job, token):
        pass

    def validate(self, row):
        pass

    def refresh(self, channel):
        pass

    def create(self, slot=1, **kwargs):
        return self.client.post(
            API,
            json={"slot": slot, "name": f"Channel {slot}", **kwargs},
            headers=auth(),
        )

    def replace(self, channel, revision=1, **kwargs):
        return self.client.patch(
            f"{API}/{channel}/configuration",
            json={"name": "Changed", **kwargs},
            headers={**auth(), "If-Match": f'"{revision}"'},
        )


class ChannelApiTests(DatabaseFixture):
    def test_ten_slots_and_default_ports(self):
        for slot in range(1, 11):
            response = self.create(slot, enabled=True)
            self.assertEqual(response.status_code, 201)
            self.assertEqual(
                response.json()["configuration"]["bind_port"], 12019 + slot
            )
            self.assertEqual(response.headers["etag"], '"1"')
        self.assertEqual(self.create(11).status_code, 422)
        self.assertEqual(self.create(1).status_code, 409)
        result = self.client.get(API, headers=auth(MONITOR)).json()
        self.assertEqual([c["slot"] for c in result], list(range(1, 11)))

    def test_production_defaults_and_wildcard_conflicts(self):
        with TestClient(
            create_app(
                Settings(
                    self.settings.dsn,
                    self.settings.cipher,
                    self.settings.credentials,
                    "production",
                )
            )
        ) as client:
            for slot in range(1, 11):
                response = client.post(
                    API,
                    headers=auth(),
                    json={
                        "slot": slot,
                        "name": "Channel",
                        "enabled": True,
                        "bind_host": "0.0.0.0",
                    },
                )
                self.assertEqual(response.status_code, 201)
                self.assertEqual(
                    response.json()["configuration"]["bind_port"], 10019 + slot
                )
            first = client.get(API, headers=auth()).json()[0]
            response = client.patch(
                f"{API}/{first['id']}/configuration",
                headers={**auth(), "If-Match": '"1"'},
                json={"name": "conflict", "enabled": True, "bind_port": 10021},
            )
            self.assertEqual(response.status_code, 409)

    def test_caller_rename_preserves_config_and_explicit_null(self):
        created = self.create(
            enabled=True,
            mode="caller",
            remote_host="127.0.0.1",
            remote_port=40100,
            outgoing_stream_id="source",
            latency_ms=2000,
            bind_port=12026,
            passphrase="synthetic-passphrase",
        )
        self.assertEqual(created.status_code, 201, created.text)
        old = created.json()
        updated = self.replace(old["id"])
        self.assertEqual(updated.status_code, 200, updated.text)
        expected = old["configuration"] | {"name": "Changed"}
        self.assertEqual(updated.json()["configuration"], expected)
        self.assertTrue(updated.json()["passphrase_configured"])
        self.assertEqual(
            self.replace(old["id"], revision=2, remote_host=None).status_code, 422
        )
        cleared = self.replace(
            old["id"], revision=2, outgoing_stream_id=None, passphrase=None
        )
        self.assertIsNone(cleared.json()["configuration"]["outgoing_stream_id"])
        self.assertFalse(cleared.json()["passphrase_configured"])
        self.assertEqual(
            self.replace(old["id"], revision=3, bind_port=None).status_code, 422
        )
        self.assertEqual(
            self.replace(old["id"], revision=3, enabled="true").status_code, 422
        )

    def test_put_complete_and_state_not_writable(self):
        old = self.create(enabled=True).json()
        path = f"{API}/{old['id']}/configuration"
        headers = {**auth(), "If-Match": '"1"'}
        self.assertEqual(
            self.client.put(
                path, headers=headers, json={"name": "name only"}
            ).status_code,
            422,
        )
        for desired in ("running", "stopped"):
            self.assertEqual(self.create(2, desired_state=desired).status_code, 422)
            self.assertEqual(
                self.client.patch(
                    path, headers=headers, json={"desired_state": desired}
                ).status_code,
                422,
            )
            self.assertEqual(
                self.client.put(
                    path,
                    headers=headers,
                    json=old["configuration"] | {"desired_state": desired},
                ).status_code,
                422,
            )
        after = self.client.put(
            path, headers=headers, json=old["configuration"] | {"name": "Full"}
        )
        self.assertEqual(after.status_code, 200, after.text)
        self.assertEqual(after.json()["status"]["desired_state"], "stopped")
        self.assertEqual(
            self.client.put(
                path, headers=headers, json=old["configuration"]
            ).status_code,
            412,
        )

    def test_cidr_and_egress_policy(self):
        for changes in (
            {"allowed_cidrs": ["::1/128"]},
            {"allowed_cidrs": ["127.0.0.1/033"]},
            {"allowed_cidrs": ["127.0.0.1"]},
            {"bind_host": 2130706433},
            {"allowed_cidrs": ["0.0.0.0/0"]},
            {"allowed_cidrs": ["::/0"]},
            {"allowed_cidrs": ["0.0.0.0/0"], "allow_public_cidr": True},
            {"allowed_cidrs": ["127.0.0.1/32"] * 33},
            *(
                {"mode": "caller", "remote_host": host, "remote_port": 9000}
                for host in (
                    "0x7f.1",
                    "127.1",
                    "0177.0.0.1",
                    "127.0.0.1.",
                    "0.0.0.0",
                    "camera.example.test",
                )
            ),
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self.create(**changes).status_code, 422)
        self.assertEqual(
            self.create(1, allowed_cidrs=["127.4.5.6/8"]).json()["configuration"][
                "allowed_cidrs"
            ],
            ["127.0.0.0/8"],
        )
        from ipaddress import IPv4Network

        with TestClient(
            create_app(
                Settings(
                    self.settings.dsn,
                    self.settings.cipher,
                    self.settings.credentials,
                    "production",
                    (IPv4Network("10.18.0.0/16"),),
                )
            )
        ) as client:

            def create(slot, **changes):
                return client.post(
                    API, headers=auth(), json={"slot": slot, "name": "P", **changes}
                )

            self.assertEqual(
                create(
                    2, allowed_cidrs=["0.0.0.0/0"], allow_public_cidr=True
                ).status_code,
                201,
            )
            for slot, host, code in [
                (3, "10.18.2.1", 201),
                (4, "10.19.2.1", 422),
                (5, "camera.example.test", 201),
            ]:
                self.assertEqual(
                    create(
                        slot, mode="caller", remote_host=host, remote_port=9000
                    ).status_code,
                    code,
                )
            self.assertEqual(
                create(
                    6,
                    mode="caller",
                    remote_host="10.18.1.2",
                    remote_port=9000,
                    allowed_cidrs=["10.18.0.0/16"],
                ).status_code,
                422,
            )

    def test_port_swap_cannot_deadlock_or_mutate(self):
        a = self.create(1, enabled=True).json()
        b = self.create(2, enabled=True).json()

        def swap(old, other, barrier):
            barrier.wait(timeout=5)
            return self.replace(
                old["id"], bind_port=other["configuration"]["bind_port"]
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            for _ in range(12):
                barrier = Barrier(2)
                r1 = pool.submit(swap, a, b, barrier)
                r2 = pool.submit(swap, b, a, barrier)
                self.assertEqual([r1.result(), r2.result()], [409, 409])
        self.assertEqual(self.client.get(API, headers=auth()).json(), [a, b])
        with connect(self.admin) as db:
            self.assertEqual(
                db.execute("SELECT count(*) AS n FROM channel_audit").fetchone()["n"], 2
            )

    def test_legacy_migration_fences_running_and_appends_audit(self):
        from control_plane.database import migration_files
        from control_plane import database
        from unittest.mock import patch
        from uuid import uuid4
        from psycopg.types.json import Jsonb

        from dataclasses import replace
        from psycopg.conninfo import make_conninfo

        name = "legacy_" + uuid4().hex
        with psycopg.connect(self.admin.dsn, autocommit=True) as db:
            db.execute(f"CREATE DATABASE {name} OWNER kl_owner")
        legacy = replace(self.admin, dsn=make_conninfo(self.admin.dsn, dbname=name))
        versions = migration_files()
        config = self.create().json()["configuration"]
        with patch.object(
            database,
            "migration_files",
            return_value={"001_channels.sql": versions["001_channels.sql"]},
        ):
            migrate(legacy)
        channel_id = uuid4()
        config.pop("allowed_cidrs")
        config.pop("allow_public_cidr")
        config.update(enabled=True, desired_state="running")
        with connect(legacy) as db:
            db.execute(
                "INSERT INTO channels (id,slot,configuration,bind_port,enabled) VALUES (%s,1,%s,12020,true)",
                (channel_id, Jsonb(config)),
            )
            db.execute(
                "INSERT INTO channel_audit (channel_id,revision,actor,configuration,passphrase_action)"
                " VALUES (%s,1,'legacy',%s,'unchanged')",
                (channel_id, Jsonb(config)),
            )
        with patch.object(
            database, "migration_files", return_value=dict(list(versions.items())[:2])
        ):
            migrate(legacy)
        with connect(legacy) as db:
            db.execute(
                "UPDATE channels SET desired_state='running', passphrase_ciphertext=%s",
                (legacy.cipher.encrypt(b"fixture-legacy"),),
            )
        with self.assertRaises(database.InvalidStoredConfiguration):
            migrate(replace(legacy, cipher=Fernet(Fernet.generate_key())))
        migrate(legacy)
        with connect(legacy) as db:
            self.assertEqual(
                db.execute("SELECT port FROM lifecycle.port_reservations").fetchone()[
                    "port"
                ],
                12020,
            )
            self.assertEqual(
                legacy.cipher.decrypt(
                    db.execute("SELECT passphrase_ciphertext FROM channels").fetchone()[
                        "passphrase_ciphertext"
                    ]
                ),
                b"fixture-legacy",
            )
        migrated = database.get_channel(legacy, channel_id)
        self.assertEqual(migrated.status.desired_state, "stopped")
        self.assertEqual(migrated.revision, 2)
        self.assertEqual(migrated.configuration.allowed_cidrs, ["127.0.0.1/32"])
        with connect(legacy) as db:
            rows = db.execute(
                "SELECT configuration FROM channel_audit ORDER BY revision"
            ).fetchall()
            self.assertEqual(rows[0]["configuration"]["desired_state"], "running")
            self.assertNotIn("desired_state", rows[1]["configuration"])

    def test_audit_failure_and_stored_state_redaction(self):
        original = self.create().json()

        with connect(self.admin) as db:
            db.execute(
                "ALTER TABLE channel_audit ADD CONSTRAINT audit_fault CHECK(false) NOT VALID"
            )
        try:
            with self.assertLogs("kliper.control", level="WARNING") as logs:
                response = self.replace(
                    original["id"], passphrase="sensitive-test-phrase"
                )
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("sensitive-test-phrase", str(logs.output) + response.text)
        finally:
            with connect(self.admin) as db:
                db.execute("ALTER TABLE channel_audit DROP CONSTRAINT audit_fault")
        self.assertEqual(self.client.get(API, headers=auth()).json(), [original])
        with connect(self.admin) as db:
            self.assertEqual(
                db.execute("SELECT count(*) AS n FROM channel_audit").fetchone()["n"], 1
            )
            db.execute("UPDATE channels SET configuration = configuration - 'name'")
        result = self.client.get(API, headers=auth())
        self.assertEqual(result.status_code, 503)
        self.assertNotIn("configuration.", result.text)

    def test_readiness_migration_and_wrong_key(self):
        from control_plane import database
        from unittest.mock import patch

        self.assertEqual(self.create(passphrase="secret-probe-only").status_code, 201)
        with TestClient(
            create_app(
                Settings(
                    self.settings.dsn,
                    Fernet(Fernet.generate_key()),
                    self.settings.credentials,
                )
            )
        ) as client:
            self.assertEqual(client.get("/health/ready").status_code, 503)
            self.assertEqual(client.get("/health/live").status_code, 200)
        versions = database.migration_files()
        with patch.object(
            database,
            "migration_files",
            return_value=versions
            | {
                "003_fail.sql": (
                    "CREATE TABLE rollback_probe (id int); SELECT 1/0;",
                    "test",
                )
            },
        ):
            self.assertEqual(self.client.get("/health/ready").status_code, 503)
            with self.assertRaises(psycopg.Error):
                migrate(self.kl_migrator)
        with connect(self.admin) as db:
            self.assertIsNone(
                db.execute("SELECT to_regclass('rollback_probe') AS name").fetchone()[
                    "name"
                ]
            )
        name = "002_lifecycle_and_acl.sql"
        with patch.object(
            database,
            "migration_files",
            return_value=versions | {name: ("unused", "mismatch")},
        ):
            with self.assertRaisesRegex(RuntimeError, "migration"):
                migrate(self.kl_migrator)
        with patch.object(database, "connect", side_effect=psycopg.OperationalError):
            self.assertEqual(self.client.get("/health/ready").status_code, 503)
            self.assertEqual(self.client.get(API, headers=auth()).status_code, 503)
        self.assertEqual(self.client.get("/health/ready").status_code, 200)

    def test_validation_preserves_previous_configuration(self):
        old = self.create(enabled=True).json()
        for changes in [
            {"bind_port": 0},
            {"bind_port": 65536},
            {"bind_port": "12029"},
            {"bind_port": 10020},
            {"bind_host": "0.0.0.0"},
            {"remote_port": 9},
            {"mode": "caller"},
            {"mode": "caller", "remote_host": "a/b", "remote_port": 9000},
            {"mode": "caller", "remote_host": "example.test", "remote_port": 0},
            {"stream_id_policy": "required"},
            {"stream_id_policy": "optional", "expected_stream_id": ""},
            {"stream_id_policy": "disabled", "expected_stream_id": "x"},
            {"stream_id_policy": "required", "expected_stream_id": "ž" * 257},
            {"outgoing_stream_id": "x"},
            {"latency_ms": 19},
            {"desired_state": "running"},
        ]:
            with self.subTest(changes=changes):
                self.assertEqual(self.replace(old["id"], **changes).status_code, 422)
        self.assertEqual(
            self.client.get(f"{API}/{old['id']}", headers=auth()).json(), old
        )
        with connect(self.admin) as db:
            self.assertEqual(
                db.execute("SELECT count(*) AS n FROM channel_audit").fetchone()["n"], 1
            )

    def test_caller_and_listener_models(self):
        for slot, changes in enumerate(
            [
                {
                    "mode": "caller",
                    "remote_host": "127.0.0.1",
                    "remote_port": 9100,
                    "outgoing_stream_id": "camera-a",
                },
                {"stream_id_policy": "optional", "expected_stream_id": "camera-b"},
                {"stream_id_policy": "required", "expected_stream_id": "camera-c"},
            ],
            1,
        ):
            response = self.create(slot, enabled=True, **changes)
            self.assertEqual(response.status_code, 201, response.text)

    def test_concurrent_updates_and_port_reservation(self):
        first, second = [self.create(slot).json()["id"] for slot in (1, 2)]

        def race(ids, port):
            barrier = Barrier(2)

            def update(channel_id):
                barrier.wait(timeout=5)
                return self.replace(
                    channel_id, bind_port=port, enabled=True
                ).status_code

            with ThreadPoolExecutor(max_workers=2) as pool:
                return sorted(pool.map(update, ids))

        self.assertEqual(race([first, second], 12028), [200, 409])
        channels = self.client.get(API, headers=auth()).json()
        loser = next(c for c in channels if c["revision"] == 1)
        self.assertEqual(loser["configuration"]["name"], f"Channel {loser['slot']}")
        self.assertEqual(race([loser["id"], loser["id"]], 12029), [200, 412])
        with connect(self.admin) as db:
            self.assertEqual(
                db.execute("SELECT count(*) AS n FROM channel_audit").fetchone()["n"], 4
            )

    def test_roles_and_deferred_operations(self):
        channel = self.create().json()
        path = f"{API}/{channel['id']}"
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.get(path, headers=auth("wrong")).status_code, 401)
        self.assertEqual(
            self.client.post(
                API, json={"slot": 2, "name": "B"}, headers=auth(MONITOR)
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                path + "/configuration", json={"name": "x"}, headers=auth(MONITOR)
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                path + "/configuration", json={"name": "x"}, headers=auth()
            ).status_code,
            428,
        )
        for operation in ("start", "stop", "restart"):
            self.assertEqual(
                self.client.post(f"{path}/{operation}", headers=auth()).status_code, 501
            )
        self.assertEqual(self.client.get(path, headers=auth()).json(), channel)
        self.assertEqual(
            self.client.get(path + "/telemetry", headers=auth(MONITOR)).json()[
                "available"
            ],
            False,
        )
        self.assertEqual(
            self.client.get(path + "/status", headers=auth(MONITOR)).json()[
                "process_health"
            ],
            "unknown",
        )

    def test_secrets_encrypted_and_redacted(self):
        secret = "synthetic-srt-secret"
        response = self.create(passphrase=secret)
        self.assertEqual(response.status_code, 201)
        channel = response.json()["id"]
        bad = self.replace(channel, bind_port=0, passphrase=secret)
        for result in (response, self.client.get(API, headers=auth()), bad):
            self.assertNotIn(secret, result.text)
            self.assertNotIn("passphrase_ciphertext", result.text)
        self.assertEqual(bad.status_code, 422)
        self.assertTrue(self.replace(channel).json()["passphrase_configured"])
        with connect(self.admin) as db:
            row = db.execute("SELECT passphrase_ciphertext FROM channels").fetchone()
            self.assertNotIn(secret.encode(), row["passphrase_ciphertext"])
            self.assertEqual(
                self.settings.cipher.decrypt(row["passphrase_ciphertext"]).decode(),
                secret,
            )
            audit = db.execute(
                "SELECT configuration, passphrase_action FROM channel_audit ORDER BY revision"
            ).fetchall()
            self.assertNotIn(secret, json.dumps(audit))
            self.assertEqual(
                [a["passphrase_action"] for a in audit], ["set", "unchanged"]
            )
        self.assertFalse(
            self.replace(channel, revision=2, passphrase=None).json()[
                "passphrase_configured"
            ]
        )

    def test_persists_through_api_and_database_process_restart(self):
        secret = "restart-synthetic-secret"
        with TemporaryDirectory() as temp:
            env = dict(os.environ)
            for name, value in {
                "DATABASE": self.settings.dsn,
                "FERNET": self.key.decode(),
                "CREDENTIALS": json.dumps([vars(c) for c in self.settings.credentials]),
            }.items():
                path = Path(temp) / name
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write(value)
                env[f"KLIPER_{name}_FILE"] = str(path)
            env["KLIPER_PROFILE"] = "local"
            with closing(socket.socket()) as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen()
                url = f"http://127.0.0.1:{listener.getsockname()[1]}"
                first = self._api_process(listener, env, url, secret)
                subprocess.run(
                    [*self.docker, "restart", self.container],
                    check=True,
                    stdout=subprocess.DEVNULL,
                )
                for attempt in range(30):
                    try:
                        migrate(self.kl_migrator)
                        break
                    except psycopg.OperationalError:
                        if attempt == 29:
                            raise
                        time.sleep(0.2)
                self.assertEqual(
                    self._api_process(listener, env, url, secret, first["id"]), first
                )

    def _api_process(self, listener, env, url, secret, channel_id=None):
        cmd = [
            sys.executable,
            "-m",
            "uvicorn",
            "control_plane.app:create_app",
            "--factory",
            "--fd",
            str(listener.fileno()),
            "--no-access-log",
        ]
        process = subprocess.Popen(
            cmd,
            env=env,
            pass_fds=(listener.fileno(),),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            for attempt in range(50):
                try:
                    if httpx.get(url + "/health/ready", timeout=0.5).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if process.poll() is not None or attempt == 49:
                    self.fail("API process did not become ready")
                time.sleep(0.1)
            if channel_id:
                response = httpx.get(url + API + "/" + channel_id, headers=auth())
                self.assertEqual(response.status_code, 200)
            else:
                large = b"x" * (16 * 1024 + 1)
                unauth = httpx.post(url + API, content=large)
                self.assertEqual(unauth.status_code, 401)
                oversized = httpx.post(url + API, headers=auth(), content=large)
                self.assertEqual(oversized.status_code, 413)
                chunked = httpx.post(
                    url + API,
                    headers=auth(),
                    content=iter([large[:9000], large[9000:]]),
                )
                self.assertEqual(chunked.status_code, 413)
                response = httpx.post(
                    url + API,
                    headers=auth(),
                    json={
                        "slot": 1,
                        "name": "Persistent",
                        "bind_port": 12020,
                        "enabled": True,
                        "passphrase": secret,
                    },
                )
                self.assertEqual(response.status_code, 201)
                invalid = httpx.patch(
                    url + API + "/" + response.json()["id"] + "/configuration",
                    headers={**auth(), "If-Match": '"1"'},
                    json={"name": "Invalid", "bind_port": 0, "passphrase": secret},
                )
                self.assertEqual(invalid.status_code, 422)
                self.assertNotIn(secret, invalid.text)
            self.assertNotIn(secret, response.text)
            return response.json()
        finally:
            process.terminate()
            logs, _ = process.communicate(timeout=10)
            self.assertNotIn(secret, logs)
            self.assertNotIn(MANAGE, logs)
