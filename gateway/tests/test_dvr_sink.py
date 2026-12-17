"""The gateway DVR branch: framing, byte identity and isolation from ingest."""

import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
import uuid

from test_gateway import IMAGE, broadcast_sender_cmd, run

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from dvr.wire import Decoder  # noqa: E402


def setUpModule():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dev"))
    import local_docker

    local_docker.require_test_host()


class Recorder(threading.Thread):
    """A minimal peer for the gateway's Unix socket."""

    def __init__(self, path):
        super().__init__(daemon=True)
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        os.chmod(path, 0o666)
        self.server.listen(1)
        self.records, self.reading = [], threading.Event()
        self.reading.set()

    def run(self):
        try:
            with self.server, self.server.accept()[0] as connection:
                decoder = Decoder()
                while True:
                    self.reading.wait()
                    data = connection.recv(65536)
                    if not data:
                        return
                    self.records += decoder.feed(data)
        except OSError:
            pass


class DvrSinkTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.root.chmod(0o755)
        for name in ("config", "output", "run"):
            (self.root / name).mkdir()
        (self.root / "output").chmod(0o777)
        (self.root / "run").chmod(0o777)
        self.name = f"kliper-dvrsink-{uuid.uuid4().hex[:10]}"
        self.network = self.name + "-net"
        run(["docker", "network", "create", self.network])
        self.addCleanup(run, ["docker", "network", "rm", self.network])

    def start(self, queue_bytes=1048576):
        config = {
            "channel_id": "dvr-test",
            "enabled": True,
            "mode": "listener",
            "bind_host": "0.0.0.0",
            "bind_port": 11020,
            "remote_host": None,
            "remote_port": None,
            "stream_id_policy": "disabled",
            "expected_stream_id": None,
            "outgoing_stream_id": None,
            "latency_ms": 120,
            "encryption": False,
            "passphrase_file": None,
            "allowed_cidrs": ["0.0.0.0/0"],
            "allow_public_cidr": True,
            "reconnect_policy": {"initial_ms": 200, "max_ms": 1000},
            "configuration_revision": 1,
            "test_output_path": "/output/received.ts",
            "max_output_bytes": 1 << 28,
            "min_free_bytes": 0,
            "health_path": "/output/health.json",
            "dvr_sink": {
                "enabled": True,
                "socket_path": "/run/dvr/ch.sock",
                "queue_bytes": queue_bytes,
            },
        }
        (self.root / "config" / "channel.json").write_text(json.dumps(config))
        result = run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                self.name,
                "--network",
                self.network,
                "--network-alias",
                "gateway",
                "--user",
                f"{os.getuid()}:{os.getgid()}",
                "-v",
                f"{self.root}/config:/config:ro",
                "-v",
                f"{self.root}/output:/output",
                "-v",
                f"{self.root}/run:/run/dvr",
                IMAGE,
                "--config",
                "/config/channel.json",
            ],
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.addCleanup(run, ["docker", "rm", "-f", self.name])
        self.wait(lambda h: h["state"] == "Listening")

    def health(self):
        return json.loads((self.root / "output" / "health.json").read_text())

    def wait(self, ready, seconds=20):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                if ready(self.health()):
                    return self.health()
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(0.2)
        self.fail("gateway did not reach the expected state")

    def send(self, seconds=6):
        result = run(
            broadcast_sender_cmd(11020, self.network, seconds=seconds), timeout=60
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        time.sleep(1)

    def stop(self):
        result = run(["docker", "stop", "-t", "8", self.name], timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        code = run(
            ["docker", "inspect", "-f", "{{.State.ExitCode}}", self.name]
        ).stdout.strip()
        self.assertEqual(code, "0", run(["docker", "logs", self.name]).stdout[-2000:])
        return self.health()

    def assert_balanced(self, dvr, received):
        self.assertEqual(dvr["offered_bytes"], received)
        self.assertEqual(dvr["offered_bytes"], dvr["sent_bytes"] + dvr["dropped_bytes"])

    def test_original_bytes_reach_the_recorder(self):
        recorder = Recorder(self.root / "run" / "ch.sock")
        recorder.start()
        self.start(queue_bytes=8388608)
        self.send()
        health = self.stop()
        recorder.join(5)
        self.assert_balanced(health["sinks"]["dvr"], health["received_bytes"])
        self.assertEqual(health["sinks"]["dvr"]["dropped_bytes"], 0)
        self.assertEqual(
            [r.sequence for r in recorder.records], list(range(len(recorder.records)))
        )
        self.assertEqual(
            b"".join(r.payload for r in recorder.records),
            (self.root / "output" / "received.ts").read_bytes(),
        )

    def test_absent_recorder_does_not_affect_ingest(self):
        self.start()
        self.send()
        health = self.wait(lambda h: h["sinks"]["dvr"]["dropped_bytes"] > 0)
        self.assertEqual(
            (health["overall_ready"], health["sinks"]["dvr"]["health"]),
            (True, "Degraded"),
        )
        final = self.stop()
        self.assertEqual(final["sinks"]["file"]["dropped_bytes"], 0)
        self.assertEqual(
            final["sinks"]["file"]["written_bytes"], final["received_bytes"]
        )
        self.assert_balanced(final["sinks"]["dvr"], final["received_bytes"])

    def test_stalled_recorder_drops_only_its_own_branch(self):
        recorder = Recorder(self.root / "run" / "ch.sock")
        recorder.reading.clear()
        recorder.start()
        self.addCleanup(recorder.reading.set)
        self.start()
        self.send()
        health = self.health()
        self.assertGreater(health["sinks"]["dvr"]["dropped_bytes"], 0)
        self.assertEqual(
            health["sinks"]["file"]["written_bytes"], health["received_bytes"]
        )
        final = self.stop()  # must also stop promptly while the recorder is stalled
        self.assert_balanced(final["sinks"]["dvr"], final["received_bytes"])

    def test_invalid_dvr_configuration_is_rejected(self):
        for value in (
            {"enabled": True},
            {"enabled": True, "socket_path": "relative"},
            {"enabled": True, "socket_path": "/x", "extra": 1},
            {"enabled": "yes"},
        ):
            self.start_invalid(value)

    def start_invalid(self, dvr_sink):
        config = json.loads(
            (Path(__file__).resolve().parents[1] / "channel.example.json").read_text()
        )
        config["dvr_sink"] = dvr_sink
        path = self.root / "config" / "bad.json"
        path.write_text(json.dumps(config))
        result = run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "-v",
                f"{self.root}/config:/config:ro",
                IMAGE,
                "--config",
                "/config/bad.json",
            ],
            timeout=30,
        )
        self.assertEqual(result.returncode, 2, f"{dvr_sink}: {result.stderr}")


if __name__ == "__main__":
    unittest.main()
