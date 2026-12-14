"""Phase 1A.2.1: sink lifecycle, publish loss, idle stall and file capacity."""
import base64
import hashlib
import json
import os
import subprocess
import time
import unittest

import test_gateway as gw

SERVER_IMAGE = ("bluenviron/mediamtx:1.21.2@sha256:"
                "c7540465f868a02652118bea5a0daab12a29ac0f6cb8485abd535939ecddf886")
PASSWORD = "acceptance0publish0password"


def setUpModule():
    gw.setUpModule()


class AcceptanceTest(unittest.TestCase):
    start_gateway = gw.GatewayTest.start_gateway
    stop_gateway = gw.GatewayTest.stop_gateway
    health = gw.GatewayTest.health

    def setUp(self):
        gw.GatewayTest.setUp(self)
        self.media_name = self.network + "-media"
        self.senders = []
        (self.path / "publish").write_text(PASSWORD)
        os.chmod(self.path / "publish", 0o644)
        hashed = "sha256:" + base64.b64encode(hashlib.sha256(PASSWORD.encode()).digest()).decode()
        (self.path / "mediamtx.yml").write_text(
            "authMethod: internal\nauthInternalUsers:\n"
            f"  - user: gateway_publish\n    pass: {hashed}\n    ips: []\n"
            "    permissions:\n      - action: publish\n        path: pilot\n"
            "api: no\nrtsp: no\nrtmp: no\nwebrtc: no\nmoq: no\nhls: yes\nhlsAlwaysRemux: yes\n"
            "hlsVariant: mpegts\nsrt: yes\nsrtAddress: :8890\npaths:\n  pilot:\n    source: publisher\n")
        os.chmod(self.path / "mediamtx.yml", 0o644)

    def tearDown(self):
        for sender in self.senders:
            if sender.poll() is None:
                sender.kill()
            sender.communicate(timeout=10)
        gw.run(["docker", "rm", "-f", self.media_name])
        gw.GatewayTest.tearDown(self)

    def with_media(self):
        started = gw.run(["docker", "run", "-d", "--name", self.media_name, "--network", self.network,
                          "--network-alias", "mediamtx", "--memory", "768m",
                          "-v", f"{self.path / 'mediamtx.yml'}:/mediamtx.yml:ro",
                          SERVER_IMAGE, "/mediamtx.yml"], timeout=120)
        self.assertEqual(started.returncode, 0, started.stderr)
        self.wait(lambda: "[SRT] started with listener" in gw.run(["docker", "logs", self.media_name]).stdout,
                  15, "MediaMTX did not start")
        self.config["media_sink"] = {
            "enabled": True, "required": True, "host": "mediamtx", "port": 8890, "path": "pilot",
            "user": "gateway_publish", "password_file": "/output/publish", "queue_bytes": 4194304}

    def wait(self, predicate, timeout, message):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.1)
        self.fail(message + ": " + json.dumps(self.health() if (self.path / "health.json").exists() else {}))

    def send(self, seconds):
        sender = subprocess.Popen(gw.broadcast_sender_cmd(self.port, self.network, seconds=seconds, mbps=4),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.senders.append(sender)
        return sender

    def send_all(self, seconds):
        sender = self.send(seconds)
        out, err = sender.communicate(timeout=seconds + 20)
        self.assertEqual(sender.returncode, 0, out + err)
        self.wait(lambda: self.health()["state"] == "Listening", 10, "source did not end")

    def exec(self, *command):
        return gw.run(["docker", "exec", self.container_name, *command])

    def writers(self):
        return self.exec("cat", "/proc/1/task/1/children").stdout.split()

    def check_health(self):
        return self.exec("/usr/local/bin/kliper-gateway", "--check-health", "/output/health.json").returncode

    def media(self):
        return self.health()["sinks"]["media"]

    def kill_media_writer(self):
        pid = self.writers()[1]
        self.assertEqual(self.exec("kill", "-KILL", pid).returncode, 0)
        start = time.monotonic()
        self.wait(lambda: self.media()["health"] == "Error", 3, "media writer death not reported")
        self.assertLess(time.monotonic() - start, 3)
        health = self.health()
        self.assertFalse(health["sinks"]["media"]["process_alive"])
        self.assertTrue(health["sinks"]["media"]["writer_failed"])
        self.assertFalse(health["overall_ready"])
        self.assertFalse(health["continuity_ok"])
        self.assertEqual(self.check_health(), 1)
        self.assertNotEqual(self.exec("test", "-e", f"/proc/{pid}").returncode, 0, "zombie writer")
        self.assertIsNone(self.proc.poll(), "media writer death stopped the gateway")

    def test_media_writer_killed_while_listening(self):
        self.with_media()
        self.start_gateway()
        self.send_all(2)
        self.kill_media_writer()
        before = (self.path / "pilot.ts").stat().st_size
        self.send_all(2)
        self.assertGreater((self.path / "pilot.ts").stat().st_size, before)

    def test_media_writer_killed_while_connected(self):
        self.with_media()
        self.start_gateway()
        self.send(10)
        self.wait(lambda: self.media()["sent_bytes"] > 100000, 10, "no media before kill")
        self.kill_media_writer()
        before = (self.path / "pilot.ts").stat().st_size
        self.wait(lambda: (self.path / "pilot.ts").stat().st_size > before + 500000, 6, "file sink stopped")
        self.assertEqual(self.health()["state"], "Connected")

    def test_clean_stream_is_confirmed_and_drains_on_shutdown(self):
        self.with_media()
        self.start_gateway()
        self.send_all(5)
        stopped = gw.run(["docker", "stop", "-t", "10", self.container_name], timeout=15)
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        out, err = self.proc.communicate(timeout=10)
        self.assertEqual(self.proc.returncode, 0, out + err)
        self.proc = None
        health = self.health()
        media = health["sinks"]["media"]
        self.assertEqual(media["srt_accepted_bytes"], health["received_bytes"])
        self.assertEqual(media["dropped_bytes"], 0)
        self.assertEqual(media["transport"]["sender_drop_events"], 0)
        self.assertEqual(media["transport"]["incomplete_closes"], 0)
        self.assertGreater(media["transport"]["confirmed_closes"], 0)
        self.assertGreater(media["transport"]["sent_packets"], 0)
        self.assertTrue(health["continuity_ok"])

    def test_paused_media_server_reports_sender_drops(self):
        self.with_media()
        self.start_gateway()
        sender = self.send(12)
        self.wait(lambda: self.media()["sent_bytes"] > 1000000, 10, "no media before pause")
        self.assertEqual(gw.run(["docker", "pause", self.media_name]).returncode, 0)
        time.sleep(2.8)
        self.assertEqual(gw.run(["docker", "unpause", self.media_name]).returncode, 0)
        out, err = sender.communicate(timeout=30)
        self.assertEqual(sender.returncode, 0, out + err)
        self.wait(lambda: self.media()["transport"]["sender_drop_events"] > 0, 3, "sender drop hidden")
        self.assertGreater(self.media()["transport"]["sender_dropped_bytes"], 100000)
        self.assertFalse(self.health()["continuity_ok"])
        self.assertEqual(self.media()["health"], "Degraded")

    def test_stall_persists_after_source_is_lost(self):
        self.with_media()
        self.start_gateway()
        sender = self.send(6)
        self.wait(lambda: self.media()["sent_bytes"] > 100000, 10, "no media before stall")
        pids = self.writers()
        self.assertEqual(len(pids), 2)
        try:
            self.stop_writers_outside_queue_lock(pids)
            sender.communicate(timeout=25)
            time.sleep(15)
            health = self.health()
            for name in ("file", "media"):
                self.assertGreater(health["sinks"][name]["queue_occupancy_bytes"], 0, health)
                self.assertTrue(health["sinks"][name]["stalled"], health)
                self.assertEqual(health["sinks"][name]["health"], "Stalled", health)
            self.assertFalse(health["overall_ready"])
            self.assertEqual(self.check_health(), 1)
        finally:
            for pid in pids:
                self.exec("kill", "-CONT", pid)

    def stop_writers_outside_queue_lock(self, pids):
        # Known limitation (docs/phase1a2.1-results.md): a writer stopped while it holds its
        # queue mutex blocks the main thread, which freezes health.json. That is not the
        # stall under test, so resume and stop again.
        for _ in range(5):
            for pid in pids:
                self.exec("kill", "-STOP", pid)
            written = (self.path / "health.json").stat().st_mtime_ns
            time.sleep(.8)
            if (self.path / "health.json").stat().st_mtime_ns != written:
                return
            for pid in pids:
                self.exec("kill", "-CONT", pid)
            time.sleep(.2)
        self.fail("health stayed frozen after stopping the writers five times")

    def test_writers_do_not_outlive_a_killed_parent(self):
        (self.path / "config.json").write_text(json.dumps(self.config | {
            "media_sink": {"enabled": True, "required": True, "host": "127.0.0.1", "port": 8890,
                           "path": "pilot", "user": "gateway_publish",
                           "password_file": "/output/publish", "queue_bytes": 1048576}}))
        started = gw.run(["docker", "run", "-d", "--name", self.container_name, "--network", self.network,
                          "--no-healthcheck", "-v", f"{self.path}:/output",
                          "-v", f"{self.path / 'config.json'}:/config/channel.json:ro",
                          "--entrypoint", "/bin/sh", gw.IMAGE, "-c",
                          "/usr/local/bin/kliper-gateway --config /config/channel.json & exec sleep 60"])
        self.assertEqual(started.returncode, 0, started.stderr)
        self.wait(lambda: (self.path / "health.json").exists(), 10, "gateway did not start")
        parent = self.writers()[0]
        children = self.exec("cat", f"/proc/{parent}/task/{parent}/children").stdout.split()
        self.assertEqual(len(children), 2)
        self.assertEqual(self.exec("kill", "-KILL", parent).returncode, 0)
        time.sleep(1)
        for pid in children:  # A zombie is dead; only the test's PID 1 does not reap it.
            status = self.exec("cat", f"/proc/{pid}/status").stdout
            self.assertTrue(not status or "State:\tZ" in status, status)

    def assert_file_stopped_but_media_runs(self, reason):
        self.with_media()
        self.start_gateway()
        self.send_all(5)
        health = self.health()
        self.assertEqual(health["sinks"]["file"]["stop_reason"], reason)
        self.assertEqual(health["sinks"]["file"]["health"], "Error")
        self.assertFalse(health["overall_ready"])
        self.assertIsNone(self.proc.poll(), "file capacity stopped the gateway")
        sent = self.media()["sent_bytes"]
        self.assertEqual(sent, health["received_bytes"])
        self.send_all(2)
        self.assertGreater(self.media()["sent_bytes"], sent)
        self.assertEqual(self.media()["dropped_bytes"], 0)

    def test_file_limit_keeps_ingest_and_media(self):
        self.config["max_output_bytes"] = 200000
        self.assert_file_stopped_but_media_runs("output_limit")
        self.assertLessEqual((self.path / "pilot.ts").stat().st_size, 200000)

    def test_missing_free_space_keeps_ingest_and_media(self):
        self.config["min_free_bytes"] = 1 << 40
        self.assert_file_stopped_but_media_runs("output_no_space")
        self.assertEqual((self.path / "pilot.ts").stat().st_size, 0)

    def test_file_sink_writes_past_two_gib(self):
        output = self.path / "pilot.ts"
        prefill = (1 << 31) - 524288
        with output.open("wb") as handle:
            handle.truncate(prefill)  # Sparse; the bytes across 2 GiB are written for real.
        os.chmod(output, 0o666)
        self.config["max_output_bytes"] = 8 << 30
        self.start_gateway()
        self.send_all(4)
        health = self.health()
        self.assertGreater(output.stat().st_size, 1 << 31)
        self.assertEqual(health["sinks"]["file"]["stop_reason"], "none")
        self.assertEqual(health["output_written_bytes"], health["received_bytes"])
        self.assertEqual(output.stat().st_size, prefill + health["output_written_bytes"])

    def test_capacity_configuration_bounds(self):
        for changes, code in [({"max_output_bytes": 8 << 30}, 0), ({"max_output_bytes": 16 << 30}, 0),
                              ({"max_output_bytes": (16 << 30) + 1}, 2), ({"min_free_bytes": 0}, 0),
                              ({"min_free_bytes": -1}, 2), ({"min_free_bytes": "1"}, 2),
                              ({"min_free_bytes": (1 << 40) + 1}, 2)]:
            with self.subTest(changes=changes):
                (self.path / "config.json").write_text(json.dumps(self.config | changes | {"enabled": False}))
                result = gw.run(["docker", "run", "--rm", "-v",
                                 f"{self.path / 'config.json'}:/config/channel.json:ro",
                                 gw.IMAGE, "--config", "/config/channel.json"])
                self.assertEqual(result.returncode, code, result.stderr)


if __name__ == "__main__":
    unittest.main()
