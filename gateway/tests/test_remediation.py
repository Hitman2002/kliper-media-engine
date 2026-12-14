"""Phase 1A.2.2: live byte accounting (R02) and the disk reserve (R03).

Every accounting check runs while the gateway is still up. No case is retried.
"""
import json
import os
import subprocess
import time
import unittest
import uuid

import test_acceptance as acc
import test_gateway as gw

HOOKS = os.environ.get("KLIPER_TEST_HOOKS") == "1"
RESERVE = 10 << 20


def setUpModule():
    gw.setUpModule()


class Live(unittest.TestCase):
    start_gateway = gw.GatewayTest.start_gateway
    stop_gateway = gw.GatewayTest.stop_gateway
    health = gw.GatewayTest.health
    setUp = acc.AcceptanceTest.setUp
    tearDown = acc.AcceptanceTest.tearDown
    with_media = acc.AcceptanceTest.with_media
    wait = acc.AcceptanceTest.wait
    send = acc.AcceptanceTest.send
    exec = acc.AcceptanceTest.exec
    writers = acc.AcceptanceTest.writers

    def sink(self, name):
        return self.health()["sinks"][name]

    def assert_balanced(self, health=None):
        """received = handed over + queued + in flight + dropped + unknown + unobserved."""
        health = health or self.health()
        for name, done in (("file", "written_bytes"), ("media", "srt_accepted_bytes")):
            sink = health["sinks"][name]
            if not sink["enabled"]:
                continue
            total = sum(sink[key] for key in (done, "queue_occupancy_bytes", "in_flight_bytes",
                                              "dropped_bytes", "unknown_bytes", "unobserved_bytes"))
            self.assertEqual(total, health["received_bytes"], (name, health))
            if not sink["lock"]["blocked"]:
                self.assertEqual(sink["unobserved_bytes"], 0, (name, health))
        return health

    def finish(self, sender, min_samples=6):
        """Check every new health snapshot until the source ends."""
        samples, deadline = 0, time.monotonic() + 60
        while sender.poll() is None or self.health()["state"] != "Listening":
            self.assertLess(time.monotonic(), deadline, "source did not end")
            self.assert_balanced()
            samples += 1
            time.sleep(.1)
        out, err = sender.communicate(timeout=10)
        self.assertEqual(sender.returncode, 0, out + err)
        self.assertGreaterEqual(samples, min_samples)
        time.sleep(1)
        return self.assert_balanced()

    def assert_stable_through_shutdown(self):
        before = self.health()
        self.assertEqual(gw.run(["docker", "stop", "-t", "10", self.container_name], 20).returncode, 0)
        self.proc.communicate(timeout=10)
        self.proc = None
        after = self.assert_balanced()
        for name, keys in (("file", ("written_bytes", "dropped_bytes", "unknown_bytes")),
                           ("media", ("srt_accepted_bytes", "dropped_bytes", "unknown_bytes"))):
            for key in keys:  # Shutdown must not count anything a second time.
                self.assertEqual(after["sinks"][name][key], before["sinks"][name][key], (name, key))


class AccountingTest(Live):
    def assert_settled(self, name):
        sink = self.sink(name)
        self.assertEqual((sink["queue_occupancy_bytes"], sink["in_flight_bytes"]), (0, 0), sink)
        self.assertFalse(sink["process_alive"])
        self.assertFalse(self.health()["continuity_ok"])

    def test_output_limit_is_accounted_while_running(self):
        self.config.update(max_output_bytes=200000, file_sink_required=False)
        self.with_media()
        self.start_gateway()
        self.finish(self.send(5))
        self.assert_settled("file")
        self.assertEqual(self.sink("file")["stop_reason"], "output_limit")
        self.finish(self.send(3))
        self.assert_settled("file")
        self.assertEqual(self.sink("file")["unknown_bytes"], 0)
        self.assertEqual((self.path / "pilot.ts").stat().st_size, self.sink("file")["written_bytes"])
        self.assert_stable_through_shutdown()

    def kill_stopped_writer(self, name, index):
        self.with_media()
        self.start_gateway()
        sender = self.send(9)
        self.wait(lambda: self.health()["received_bytes"] > 500000, 10, "no source")
        pid = self.writers()[index]
        self.assertEqual(self.exec("kill", "-STOP", pid).returncode, 0)
        time.sleep(1.5)
        self.assertEqual(self.exec("kill", "-KILL", pid).returncode, 0)
        self.wait(lambda: self.sink(name)["health"] == "Error" and
                  not self.sink(name)["queue_occupancy_bytes"], 3, "dead queue not settled")
        health = self.assert_balanced()
        self.assert_settled(name)
        # 1.5 s at 4 Mb/s was waiting behind the stopped writer.
        self.assertGreater(health["sinks"][name]["dropped_bytes"], 300000)
        self.finish(sender)
        self.finish(self.send(2))
        self.assert_settled(name)
        self.assert_stable_through_shutdown()

    def test_killed_media_writer_backlog_is_accounted_while_running(self):
        self.kill_stopped_writer("media", 1)

    def test_killed_file_writer_backlog_is_accounted_while_running(self):
        self.config["file_sink_required"] = False
        self.kill_stopped_writer("file", 0)

    @unittest.skipUnless(HOOKS, "requires test-only image")
    def test_block_in_flight_at_a_kill_is_unknown_not_dropped(self):
        self.config["file_sink_required"] = False
        self.with_media()
        self.start_gateway()
        sender = self.send(12)
        self.wait(lambda: self.health()["received_bytes"] > 500000, 10, "no source")
        for name, pid in dict(zip(("file", "media"), self.writers())).items():
            trigger = self.path / f"fault-stop-{name}-inflight"
            trigger.touch()
            self.wait(lambda: not trigger.exists(), 3, "writer did not reach the fault point")
            time.sleep(.5)
            sink = self.assert_balanced()["sinks"][name]
            block = sink["in_flight_bytes"]
            self.assertTrue(0 < block <= 1456, sink)
            self.assertEqual(sink["unknown_bytes"], 0)
            self.assertEqual(self.exec("kill", "-KILL", pid).returncode, 0)
            self.wait(lambda: self.sink(name)["health"] == "Error" and
                      not self.sink(name)["in_flight_bytes"], 3, "block not settled")
            self.assertEqual(self.sink(name)["unknown_bytes"], block, self.health())
            self.assert_balanced()
        self.finish(sender)
        self.assert_stable_through_shutdown()

    def test_publisher_outage_is_accounted_while_running(self):
        self.with_media()
        self.config["media_sink"]["queue_bytes"] = 1048576
        self.start_gateway()
        sender = self.send(12)
        self.wait(lambda: self.sink("media")["sent_bytes"] > 500000, 10, "no media")
        self.assertEqual(gw.run(["docker", "stop", "-t", "1", self.media_name], 15).returncode, 0)
        health = self.finish(sender)
        media = health["sinks"]["media"]
        self.assertTrue(media["process_alive"])
        self.assertGreater(media["dropped_bytes"], 0, media)
        self.assertEqual(media["unknown_bytes"], 0, media)
        self.assertEqual(health["sinks"]["file"]["dropped_bytes"], 0)
        self.assertFalse(health["continuity_ok"])


class DiskReserveTest(Live):
    """The output directory is a small private tmpfs; no real disk is filled."""

    def start_on(self, *mount, name="pilot.ts", reserve=RESERVE):
        self.config.update(health_path="/health/health.json", test_output_path=f"/output/{name}",
                           min_free_bytes=reserve)
        (self.path / "config.json").write_text(json.dumps(self.config))
        self.proc = subprocess.Popen([
            "docker", "run", "--rm", "--name", self.container_name, "--network", self.network,
            "--network-alias", "gateway", "--no-healthcheck", "--read-only", "--cap-drop", "ALL",
            "--memory", "256m", "--cpus", "0.5", *mount, "-v", f"{self.path}:/health",
            "-v", f"{self.path / 'config.json'}:/config/channel.json:ro",
            gw.IMAGE, "--config", "/config/channel.json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.wait(lambda: (self.path / "health.json").exists(), 10, "gateway did not start")

    def available(self):
        lines = self.exec("df", "-k", "/output").stdout.split("\n")
        return int(lines[1].split()[3]) * 1024

    def assert_stopped_above_reserve(self, tolerance=0):
        health = self.health()
        file = health["sinks"]["file"]
        self.assertEqual((file["health"], file["stop_reason"]), ("Error", "output_reserve"), file)
        self.assertGreaterEqual(self.available(), RESERVE - tolerance)
        self.assertEqual(file["queue_occupancy_bytes"], 0, file)

    def test_reserve_holds_from_the_first_write(self):
        self.start_on("--tmpfs", "/output:rw,size=12m,mode=1777")
        health = self.finish(self.send(6))
        self.assert_stopped_above_reserve()
        written = health["sinks"]["file"]["written_bytes"]
        self.assertGreater(written, 1 << 20)  # It does use the space above the reserve.
        self.assertLessEqual(written, 2 << 20)
        self.assertEqual(health["sinks"]["file"]["min_free_bytes"], RESERVE)
        self.assertIsNone(self.proc.poll(), "reserve stopped the gateway")

    def test_reserve_holds_when_free_space_shrinks(self):
        self.start_on("--tmpfs", "/output:rw,size=32m,mode=1777")
        sender = self.send(8)
        self.wait(lambda: self.sink("file")["written_bytes"] > 500000, 10, "no file")
        filler = self.available() // 1024 - (RESERVE >> 10) - 512  # Leave 0.5 MiB of headroom.
        self.assertEqual(self.exec("dd", "if=/dev/zero", "of=/output/filler", "bs=1024",
                                   f"count={filler}").returncode, 0)
        self.finish(sender)
        self.assert_stopped_above_reserve()

    def test_two_writers_sharing_a_filesystem_keep_the_reserve(self):
        volume = "kliper-gateway-test-tmpfs-" + uuid.uuid4().hex[:12]
        created = gw.run(["docker", "volume", "create", "--driver", "local", "--opt", "type=tmpfs",
                          "--opt", "device=tmpfs", "--opt", "o=size=12m,mode=1777", volume])
        self.assertEqual(created.returncode, 0, created.stderr)
        self.addCleanup(gw.run, ["docker", "volume", "rm", volume])
        other = type(self)("test_two_writers_sharing_a_filesystem_keep_the_reserve")
        other.setUp()
        self.addCleanup(other.tearDown)  # Runs before the volume is removed.
        self.addCleanup(self.stop_gateway)
        self.start_on("-v", f"{volume}:/output", name="a.ts")
        other.start_on("-v", f"{volume}:/output", name="b.ts")
        senders = [self.send(6), other.send(6)]
        self.finish(senders[0])
        other.finish(senders[1], min_samples=0)  # It ran alongside the first.
        # Each writer can overshoot by at most one block between check and write.
        for channel in (self, other):
            channel.assert_stopped_above_reserve(tolerance=2 * 4096)


if __name__ == "__main__":
    unittest.main()
