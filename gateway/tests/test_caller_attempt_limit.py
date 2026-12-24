"""Caller dial limit for the isolated lab profile: at most max_attempts internal dial passes.

Without the limit the gateway keeps its long-standing endless retry, which the existing tests
cover. These tests prove that with the limit it dials once, never again, keeps the process alive
for the controlled Stop, and refuses nonsensical limits at load time.
"""
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_gateway as base  # noqa: E402

IMAGE, FFMPEG_IMAGE, PEER_IMAGE, run = base.IMAGE, base.FFMPEG_IMAGE, base.PEER_IMAGE, base.run
setUpModule = base.setUpModule


class CallerAttemptLimit(unittest.TestCase):
    # Reuse only the harness. Subclassing GatewayTest would also rerun its whole suite.
    setUp = base.GatewayTest.setUp
    tearDown = base.GatewayTest.tearDown
    stop_gateway = base.GatewayTest.stop_gateway
    health = base.GatewayTest.health

    def caller(self, remote_host, **policy):
        self.config.update(
            mode="caller", bind_host="0.0.0.0", bind_port=0, remote_host=remote_host,
            remote_port=self.port, allowed_cidrs=[], allow_public_cidr=False,
            reconnect_policy={"initial_ms": 200, "max_ms": 1000, **policy})

    def launch(self, netns=None):
        """Start without waiting for a Listening state, which a Caller never reports."""
        (self.path / "config.json").write_text(json.dumps(self.config))
        net = ["--network", netns or self.network] + ([] if netns else ["--network-alias", "gateway"])
        self.proc = subprocess.Popen([
            "docker", "run", "--rm", "--name", self.container_name, *net, "--no-healthcheck", "--read-only", "--cap-drop", "ALL",
            "--memory", "256m", "--memory-swap", "256m", "--cpus", "0.5", "-v", f"{self.path}:/output",
            "-v", f"{self.path / 'config.json'}:/config/channel.json:ro",
            IMAGE, "--config", "/config/channel.json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def wait_state(self, states, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                health = self.health()
            except (FileNotFoundError, json.JSONDecodeError, KeyError):
                health = None
            if health and health["state"] in states:
                return health
            if self.proc.poll() is not None:
                break
            time.sleep(.1)
        out, err = self.stop_gateway()
        self.fail(f"state {states} not reached: {out[-600:]} {err[-600:]}")

    def make_source(self):
        made = run(["docker", "run", "--rm", "-v", f"{self.path}:/output", "--entrypoint", "ffmpeg",
                    FFMPEG_IMAGE, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=160x120:rate=10", "-f", "lavfi", "-i", "sine=frequency=440",
                    "-t", "2", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                    "-f", "mpegts", "/output/source.ts"], timeout=40)
        self.assertEqual(made.returncode, 0, made.stderr)

    def peer(self):
        self.peer_count = getattr(self, "peer_count", 0) + 1
        name = f"{self.container_name}-peer{self.peer_count}"
        self.addCleanup(run, ["docker", "rm", "-f", name])
        return subprocess.Popen(
            ["docker", "run", "--rm", "--name", name, "--network", self.network, "--network-alias", "peer",
             "-v", f"{self.path}:/media:ro", PEER_IMAGE, str(self.port), "-", "/media/source.ts"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_unlimited_default_is_unchanged(self):
        self.caller("127.0.0.1")
        self.launch()
        health = self.wait_state(("Connecting", "Reconnecting"))
        self.assertEqual(health["connect_attempt_limit"], 0)
        time.sleep(3)
        later = self.health()
        self.assertEqual(later["state"] in ("Connecting", "Reconnecting"), True)
        self.assertGreater(later["connect_attempts"], 1, "unlimited retry must keep dialing")

    def test_one_dial_without_peer_then_exhausted_and_idle(self):
        self.caller("127.0.0.1", max_attempts=1)
        self.launch()
        health = self.wait_state(("Exhausted",))
        self.assertEqual(health["connect_attempts"], 1)
        self.assertEqual(health["bind_failures"], 0)
        self.assertEqual(health["connect_attempt_limit"], 1)
        self.assertEqual(health["reconnect_attempts"], 0)
        time.sleep(5)
        later = self.health()
        self.assertEqual(later["state"], "Exhausted")
        self.assertEqual(later["connect_attempts"], 1, "no second dial after exhaustion")
        self.assertTrue(later["process_alive"])
        self.assertLessEqual(time.time() - later["heartbeat_epoch"], 3)
        probe = run(["docker", "run", "--rm", "-v", f"{self.path}:/probe:ro", IMAGE,
                     "--check-health", "/probe/health.json"])
        self.assertNotEqual(probe.returncode, 0, "an exhausted gateway must not report healthy")
        self.assertIsNone(self.proc.poll(), "the process stays alive until SIGTERM")

    def test_one_connection_then_source_lost_then_no_second_dial(self):
        self.make_source()
        first = self.peer()
        try:
            self.assertIn("peer listening", first.stdout.readline())
            self.caller("peer", max_attempts=1)
            self.launch()
            out, err = first.communicate(timeout=20)
            self.assertEqual(first.returncode, 0, out + err)
            health = self.wait_state(("Exhausted",))
            self.assertEqual(health["connect_attempts"], 1)
            self.assertEqual(health["reconnect_attempts"], 0)
            self.assertGreater(health["received_bytes"], 0)
            # A new listener appears after the limit was spent. Nothing may dial it.
            second = self.peer()
            try:
                self.assertIn("peer listening", second.stdout.readline())
                time.sleep(6)
                self.assertIsNone(second.poll(), "the second peer must never be dialed")
                later = self.health()
                self.assertEqual(later["state"], "Exhausted")
                self.assertEqual(later["connect_attempts"], 1)
                self.assertEqual(later["received_bytes"], health["received_bytes"])
            finally:
                run(["docker", "rm", "-f", f"{self.container_name}-peer{self.peer_count}"])
                second.communicate(timeout=10)
        finally:
            if first.poll() is None:
                run(["docker", "rm", "-f", f"{self.container_name}-peer1"])
                first.communicate(timeout=10)

    def test_busy_local_port_is_a_bind_failure_not_an_attempt(self):
        """B-2: no srt_connect() is made, so it must not be reported or accepted as a dial."""
        holder = f"{self.container_name}-holder"
        self.addCleanup(run, ["docker", "rm", "-f", holder])
        # FFmpeg's UDP output binds without SO_REUSEADDR, so the port is really exclusive.
        started = run(["docker", "run", "-d", "--name", holder, "--network", self.network,
                       "--entrypoint", "ffmpeg", FFMPEG_IMAGE, "-nostdin", "-loglevel", "error",
                       "-re", "-f", "lavfi", "-i", "testsrc=size=64x48:rate=5", "-t", "120",
                       "-f", "mpegts", f"udp://127.0.0.1:9?localport={self.port}"])
        self.assertEqual(started.returncode, 0, started.stderr)
        time.sleep(2)
        table = run(["docker", "exec", holder, "cat", "/proc/net/udp"]).stdout
        self.assertIn(f":{self.port:04X}", table, "the occupying socket must really hold the port")
        self.caller("127.0.0.1", max_attempts=1)
        self.config.update(bind_host="127.0.0.1", bind_port=self.port, remote_port=self.port + 1)
        self.launch(netns=f"container:{holder}")
        out, err = self.proc.communicate(timeout=20)
        self.assertEqual(self.proc.returncode, 3, out + err)
        self.proc = None
        self.assertIn('"state":"BindFailed","event":"state","reason":"bind_failed"', out)
        self.assertNotIn('"reason":"dial"', out)
        self.assertNotIn("Exhausted", out)
        health = self.health()
        self.assertEqual(health["connect_attempts"], 0)
        self.assertEqual(health["bind_failures"], 1)
        self.assertEqual(health["state"], "Error")
        self.assertEqual(health["received_bytes"], 0)

    def test_exhausted_gateway_stops_cleanly_on_sigterm(self):
        self.caller("127.0.0.1", max_attempts=1)
        self.launch()
        self.wait_state(("Exhausted",))
        stopped = run(["docker", "stop", "-t", "5", self.container_name], timeout=15)
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        self.assertEqual(self.proc.wait(timeout=10), 0)
        self.proc.communicate()
        self.proc = None

    def test_invalid_limits_are_refused_at_load(self):
        for label, mode, value in (("zero", "caller", 0), ("negative", "caller", -1),
                                   ("too_large", "caller", 1001), ("string", "caller", "1"),
                                   ("listener", "listener", 1)):
            with self.subTest(label):
                self.config.update(mode=mode, reconnect_policy={
                    "initial_ms": 200, "max_ms": 1000, "max_attempts": value})
                if mode == "caller":
                    self.config.update(bind_host="0.0.0.0", bind_port=0, remote_host="peer",
                                       remote_port=self.port, allowed_cidrs=[], allow_public_cidr=False)
                (self.path / "config.json").write_text(json.dumps(self.config))
                result = run(["docker", "run", "--rm", "--network", self.network, "--read-only",
                              "--cap-drop", "ALL", "-v", f"{self.path}:/output",
                              "-v", f"{self.path / 'config.json'}:/config/channel.json:ro",
                              IMAGE, "--config", "/config/channel.json"], timeout=20)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("invalid gateway configuration", result.stderr)


if __name__ == "__main__":
    unittest.main()
