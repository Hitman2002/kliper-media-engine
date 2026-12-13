"""Pilot-only Compose operations must not touch simulated staging resources."""
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
import uuid

ALPINE = "alpine:3.20.3@sha256:1e42bbe2508154c9126d48c2b8a75420c3544343bf86fd041fb7527e017a4b4a"
PILOT = "kliper-engine-gateway-pilot"
STAGING = "kliper-engine-staging"
CTL = Path(__file__).resolve().parents[1] / "kliper-pilot-ctl.sh"


def docker(*args, timeout=40):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise AssertionError(f"docker {args[:3]} failed: {result.stderr[-500:]}")
    return result.stdout.strip()


class PilotIsolation(unittest.TestCase):
    def test_pilot_operations_preserve_staging_fixture(self):
        engine = docker("info", "--format", "{{.Name}}")
        if not os.environ.get("GITHUB_ACTIONS") and engine != "docker-desktop":
            self.fail("isolation test requires local Docker Desktop or GitHub runner")
        self.assertFalse(docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={STAGING}"),
                         "refusing to overlap an existing local staging project")
        self.assertFalse(docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={PILOT}"),
                         "refusing to overlap an existing pilot project")
        suffix = uuid.uuid4().hex[:10]
        media = f"kliper-fixture-media-{suffix}"
        db = f"kliper-fixture-db-{suffix}"
        volume = f"kliper-fixture-db-{suffix}"
        root = tempfile.TemporaryDirectory()
        path = Path(root.name)
        (path / "config").mkdir(); (path / "output").mkdir()
        os.chmod(path, 0o755); os.chmod(path / "output", 0o777)
        cfg = {
            "channel_id": "local-isolation", "enabled": True, "mode": "listener",
            "bind_host": "0.0.0.0", "bind_port": 11020,
            "remote_host": None, "remote_port": None,
            "stream_id_policy": "disabled", "expected_stream_id": None,
            "outgoing_stream_id": None, "latency_ms": 120,
            "encryption": False, "passphrase_file": None,
            "allowed_cidrs": ["0.0.0.0/0"],
            "reconnect_policy": {"initial_ms": 500, "max_ms": 5000},
            "configuration_revision": 1,
            "test_output_path": "/output/pilot.ts", "max_output_bytes": 1048576,
            "health_path": "/run/kliper/health.json"
        }
        (path / "config" / "channel.json").write_text(json.dumps(cfg))
        with socket.socket() as port_socket:
            port_socket.bind(("127.0.0.1", 0))
            port = port_socket.getsockname()[1]
        env = dict(os.environ, KLIPER_GATEWAY_PILOT_ROOT=str(path),
                   KLIPER_GATEWAY_IMAGE=os.environ.get("KLIPER_TEST_GATEWAY_IMAGE", "kliper-gateway:phase1a1-test"),
                   KLIPER_PILOT_HOST_PORT=str(port))

        def pilot(action):
            result = subprocess.run(["sh", str(CTL), action], env=env,
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, f"pilot {action}: {result.stdout[-400:]} {result.stderr[-400:]}")

        def snapshot():
            details = json.loads(docker("inspect", media, db))
            return {c["Name"]: (c["Id"], c["State"]["StartedAt"], c["RestartCount"])
                    for c in details}

        try:
            docker("volume", "create", volume)
            docker("run", "--rm", "-v", f"{volume}:/data", "--entrypoint", "sh",
                   ALPINE, "-c", "printf retained > /data/marker")
            for name, mounts in ((media, []), (db, ["-v", f"{volume}:/data"])):
                docker("run", "-d", "--name", name, "--label",
                       f"com.docker.compose.project={STAGING}", *mounts,
                       ALPINE, "sleep", "600")
            before = snapshot()
            for action in ("up", "stop", "start", "restart", "recreate", "down", "up", "rollback"):
                pilot(action)
                self.assertEqual(snapshot(), before, action)
                self.assertEqual(docker("run", "--rm", "-v", f"{volume}:/data:ro",
                                        "--entrypoint", "cat", ALPINE, "/data/marker"), "retained")
            print("ISOLATION_EVIDENCE: 8 pilot operations preserved staging fixture IDs, StartedAt, RestartCount, persistent data")
        finally:
            subprocess.run(["sh", str(CTL), "down"], env=env, capture_output=True, timeout=30)
            subprocess.run(["docker", "rm", "-f", media, db], capture_output=True, timeout=30)
            subprocess.run(["docker", "volume", "rm", volume], capture_output=True, timeout=30)
            root.cleanup()


if __name__ == "__main__":
    unittest.main()
