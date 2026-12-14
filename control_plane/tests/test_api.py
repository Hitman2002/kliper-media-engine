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


class ChannelApiTests(unittest.TestCase):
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
        cls.key = Fernet.generate_key()
        cls.settings = Settings(
            os.environ["KLIPER_TEST_DSN"],
            Fernet(cls.key),
            tuple(
                Credential(role, role, sha256(token.encode()).hexdigest())
                for role, token in (("monitor", MONITOR), ("manage", MANAGE))
            ),
        )
        migrate(cls.settings)
        migrate(cls.settings)

    def setUp(self):
        with connect(self.settings) as db:
            db.execute("TRUNCATE channel_audit, channels")
        self.client = TestClient(create_app(self.settings))
        self.addCleanup(self.client.close)

    def create(self, slot=1, **kwargs):
        return self.client.post(
            API,
            json={"slot": slot, "name": f"Channel {slot}", **kwargs},
            headers=auth(),
        )

    def replace(self, channel, revision=1, **kwargs):
        return self.client.put(
            f"{API}/{channel}/configuration",
            json={"name": "Changed", **kwargs},
            headers={**auth(), "If-Match": f'"{revision}"'},
        )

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
            response = client.put(
                f"{API}/{first['id']}/configuration",
                headers={**auth(), "If-Match": '"1"'},
                json={"name": "conflict", "enabled": True, "bind_port": 10021},
            )
            self.assertEqual(response.status_code, 409)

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
        with connect(self.settings) as db:
            self.assertEqual(
                db.execute("SELECT count(*) AS n FROM channel_audit").fetchone()["n"], 1
            )

    def test_caller_and_listener_models(self):
        for slot, changes in enumerate(
            [
                {
                    "mode": "caller",
                    "remote_host": "camera.example.test",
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
        with connect(self.settings) as db:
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
            self.client.put(
                path + "/configuration", json={"name": "x"}, headers=auth(MONITOR)
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.put(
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
        with connect(self.settings) as db:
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
                        migrate(self.settings)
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
                invalid = httpx.put(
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
