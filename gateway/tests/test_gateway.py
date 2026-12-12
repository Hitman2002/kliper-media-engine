"""Linux CI integration tests; Docker uses host networking only on the ephemeral runner."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "kliper-gateway:phase1a1-test"
MEDIA_IMAGE = "bluenviron/mediamtx:1.21.2-ffmpeg@sha256:c0feb4acc548d5f410d57d9046f62dfa355e2abc4098f5243de9e86430c77a95"
PORT = 11020


def run(cmd, timeout=15):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, timeout=timeout)


def ffmpeg_sender_cmd(port, streamid=None, passphrase=None, seconds=2):
    url = f"srt://127.0.0.1:{port}?mode=caller&latency=120000"
    if streamid is not None:
        url += f"&streamid={streamid}"
    if passphrase:
        url += f"&passphrase={passphrase}&pbkeylen=16"
    return ["docker", "run", "--rm", "--network", "host", "--entrypoint", "ffmpeg",
            MEDIA_IMAGE, "-hide_banner", "-loglevel", "error", "-re",
                "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=10",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                "-t", str(seconds), "-c:v", "mpeg2video", "-c:a", "mp2",
                "-f", "mpegts", url]


def ffmpeg_sender(port, streamid=None, passphrase=None, seconds=2):
    return run(ffmpeg_sender_cmd(port, streamid, passphrase, seconds), timeout=seconds + 12)


class GatewayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        os.chmod(self.path, 0o777)  # Ephemeral CI output mount for uid 20051.
        self.port = PORT
        self.proc = None
        self.config = {
            "channel_id": "ci-pilot", "enabled": True, "mode": "listener",
            "bind_host": "127.0.0.1", "bind_port": self.port,
            "remote_host": None, "remote_port": None,
            "stream_id_policy": "disabled", "expected_stream_id": None,
            "outgoing_stream_id": None, "latency_ms": 120,
            "encryption": False, "passphrase_file": None,
            "allowed_cidrs": ["127.0.0.1/32"],
            "reconnect_policy": {"initial_ms": 200, "max_ms": 1000},
            "configuration_revision": 1,
            "test_output_path": "/output/pilot.ts",
            "max_output_bytes": 33554432,
            "health_path": "/output/health.json"
        }

    def tearDown(self):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.communicate()
        self.tmp.cleanup()

    def start_gateway(self):
        (self.path / "config.json").write_text(json.dumps(self.config))
        self.proc = subprocess.Popen([
            "docker", "run", "--rm", "--network", "host", "--read-only",
            "--cap-drop", "ALL", "--memory", "256m", "--memory-swap", "256m",
            "--cpus", "0.5", "-v", f"{self.path}:/output",
            "-v", f"{self.path / 'config.json'}:/config/channel.json:ro",
            IMAGE, "--config", "/config/channel.json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(50):
            health = self.path / "health.json"
            if health.exists():
                try:
                    state = json.loads(health.read_text())["state"]
                except (json.JSONDecodeError, KeyError):
                    state = ""
                if state in ("Listening", "Connected", "Reconnecting"):
                    return
            if self.proc.poll() is not None:
                break
            time.sleep(.1)
        self.fail("gateway did not become ready")

    def health(self):
        return json.loads((self.path / "health.json").read_text())

    def assert_received(self):
        for _ in range(30):
            if (self.path / "pilot.ts").exists() and (self.path / "pilot.ts").stat().st_size > 10000:
                break
            time.sleep(.1)
        self.assertGreater((self.path / "pilot.ts").stat().st_size, 10000)
        self.assertGreater(self.health()["received_bytes"], 10000)
        self.assertGreater(self.health()["last_packet_epoch"], 0)
        probe = run(["docker", "run", "--rm", "-v", f"{self.path}:/probe:ro",
                     "--entrypoint", "ffprobe", MEDIA_IMAGE, "-v", "error",
                     "-show_entries", "stream=codec_type", "-of", "json", "/probe/pilot.ts"])
        self.assertEqual(probe.returncode, 0, probe.stderr)
        kinds = {s["codec_type"] for s in json.loads(probe.stdout)["streams"]}
        self.assertEqual(kinds, {"video", "audio"})

    def test_listener_id_matrix(self):
        for policy, expected, sent, accept in [
            ("disabled", None, None, True), ("disabled", None, "", True),
            ("disabled", None, "wrong", False),
            ("optional", "pilot-feed", None, True),
            ("optional", "pilot-feed", "", True),
            ("optional", "pilot-feed", "pilot-feed", True),
            ("optional", "pilot-feed", "wrong", False),
            ("required", "pilot-feed", None, False),
            ("required", "pilot-feed", "", False),
            ("required", "pilot-feed", "pilot-feed", True),
            ("required", "pilot-feed", "wrong", False),
        ]:
            with self.subTest(policy=policy, sent=sent, accept=accept):
                self.config["stream_id_policy"] = policy
                self.config["expected_stream_id"] = expected
                self.start_gateway()
                result = ffmpeg_sender(self.port, sent)
                if accept:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assert_received()
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse((self.path / "pilot.ts").exists())
                self.proc.terminate(); self.proc.communicate(timeout=5); self.proc = None
                for p in (self.path / "pilot.ts", self.path / "health.json"):
                    p.unlink(missing_ok=True)

    def test_cidr_denial(self):
        self.config["allowed_cidrs"] = ["192.0.2.0/24"]
        self.start_gateway()
        self.assertNotEqual(ffmpeg_sender(self.port).returncode, 0)
        self.assertGreaterEqual(self.health()["rejected"], 1)

    def test_wrong_passphrase_and_secret_redaction(self):
        secret = "test-secret-12345"
        (self.path / "secret").write_text(secret + "\n")
        self.config.update(encryption=True, passphrase_file="/output/secret")
        self.start_gateway()
        self.assertNotEqual(ffmpeg_sender(self.port, passphrase="wrong-secret-123").returncode, 0)
        self.assertEqual(ffmpeg_sender(self.port, passphrase=secret).returncode, 0)
        self.assert_received()
        self.assertNotIn(secret, " ".join(self.proc.args))
        self.proc.terminate(); out, err = self.proc.communicate(timeout=5); self.proc = None
        self.assertNotIn(secret, out + err)

    def test_reconnect_port_and_shutdown(self):
        self.start_gateway()
        self.assertEqual(ffmpeg_sender(self.port, seconds=1).returncode, 0)
        self.assertEqual(ffmpeg_sender(self.port, seconds=1).returncode, 0)
        self.assert_received()
        self.proc.terminate(); self.proc.communicate(timeout=5); self.proc = None
        self.assertNotEqual(run(["docker", "run", "--rm", "--network", "host", IMAGE,
                                 "--check-health", "/absent"]).returncode, 0)
        for p in (self.path / "pilot.ts", self.path / "health.json"):
            p.unlink(missing_ok=True)
        self.start_gateway()

    def test_invalid_config(self):
        self.config["stream_id_policy"] = "required"
        (self.path / "config.json").write_text(json.dumps(self.config))
        result = run(["docker", "run", "--rm", "-v",
                      f"{self.path / 'config.json'}:/config/channel.json:ro", IMAGE,
                      "--config", "/config/channel.json"])
        self.assertEqual(result.returncode, 2)

    def test_second_caller_rejected(self):
        self.start_gateway()
        first = subprocess.Popen(ffmpeg_sender_cmd(self.port, seconds=5),
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            for _ in range(50):
                if self.health()["state"] == "Connected":
                    break
                time.sleep(.1)
            self.assertEqual(self.health()["state"], "Connected")
            second = ffmpeg_sender(self.port, seconds=1)
            self.assertNotEqual(second.returncode, 0)
            self.assertGreaterEqual(self.health()["rejected"], 1)
            self.assertEqual(first.wait(timeout=10), 0)
            first.communicate()
        finally:
            if first.poll() is None:
                first.terminate(); first.communicate(timeout=5)

    def test_caller_with_and_without_id(self):
        for outgoing in (None, "arbitrary-pilot-id"):
            with self.subTest(outgoing=outgoing):
                source = self.path / "source.ts"
                make = run(["docker", "run", "--rm", "-v", f"{self.path}:/output",
                            "--entrypoint", "ffmpeg", MEDIA_IMAGE, "-hide_banner",
                            "-loglevel", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=160x120:rate=10", "-f", "lavfi", "-i",
                            "sine=frequency=440", "-t", "2", "-c:v", "mpeg2video",
                            "-c:a", "mp2", "-f", "mpegts", "/output/source.ts"])
                self.assertEqual(make.returncode, 0, make.stderr)
                peer = subprocess.Popen(["docker", "run", "--rm", "--network", "host",
                                         "-v", f"{self.path}:/media:ro",
                                         "kliper-srt-peer:phase1a1-test", str(self.port),
                                         outgoing or "-", "/media/source.ts"],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                try:
                    self.assertIn("peer listening", peer.stdout.readline())
                    self.config.update(mode="caller", bind_port=0, remote_host="127.0.0.1",
                                       remote_port=self.port, allowed_cidrs=[], outgoing_stream_id=outgoing)
                    self.start_gateway()
                    out, err = peer.communicate(timeout=12)
                    self.assertEqual(peer.returncode, 0, out + err)
                    self.assert_received()
                    if outgoing is None:
                        first_size = (self.path / "pilot.ts").stat().st_size
                        for _ in range(50):
                            if self.health()["reconnect_attempts"] > 0:
                                break
                            time.sleep(.1)
                        self.assertGreater(self.health()["reconnect_attempts"], 0)
                        second = subprocess.Popen(["docker", "run", "--rm", "--network", "host",
                                                   "-v", f"{self.path}:/media:ro",
                                                   "kliper-srt-peer:phase1a1-test", str(self.port),
                                                   "-", "/media/source.ts"],
                                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                        self.assertIn("peer listening", second.stdout.readline())
                        out2, err2 = second.communicate(timeout=12)
                        self.assertEqual(second.returncode, 0, out2 + err2)
                        self.assertGreater((self.path / "pilot.ts").stat().st_size, first_size)
                finally:
                    if peer.poll() is None:
                        peer.terminate(); peer.communicate(timeout=5)
                    if self.proc:
                        self.proc.terminate(); self.proc.communicate(timeout=5); self.proc = None
                    for p in (self.path / "pilot.ts", self.path / "health.json", source):
                        p.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
