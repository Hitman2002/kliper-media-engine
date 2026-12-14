"""B5: a writer stopped while it owns its queue mutex must not block ingest.

Needs an image built with ENABLE_TEST_HOOKS=1: the writer then stops itself,
holding the mutex, when /output/fault-stop-<sink> appears. No case is retried.
"""
import os
import time
import unittest

import test_acceptance as acc
import test_gateway as gw

SINKS = ("file", "media")


def setUpModule():
    gw.setUpModule()


@unittest.skipUnless(os.environ.get("KLIPER_TEST_HOOKS") == "1", "requires test-only image")
class WriterLockTest(unittest.TestCase):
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
    check_health = acc.AcceptanceTest.check_health

    def start(self):
        self.with_media()
        self.start_gateway()
        self.pids = dict(zip(SINKS, self.writers()))
        self.assertEqual(len(self.pids), 2)

    def sink(self, name):
        return self.health()["sinks"][name]

    def progress(self, name):
        return self.sink(name)["written_bytes" if name == "file" else "sent_bytes"]

    def stop_holding_lock(self, name):
        trigger = self.path / f"fault-stop-{name}"
        trigger.touch()
        self.wait(lambda: not trigger.exists(), 3, "writer did not reach the fault point")
        self.wait(lambda: "State:\tT" in self.exec("cat", f"/proc/{self.pids[name]}/status").stdout,
                  3, "writer is not stopped")

    def signal(self, name, signal_name):
        self.assertEqual(self.exec("kill", f"-{signal_name}", self.pids[name]).returncode, 0)

    def longest_health_gap(self, seconds):
        path = self.path / "health.json"
        last, changed, longest = path.stat().st_mtime_ns, time.monotonic(), 0.0
        end = changed + seconds
        while time.monotonic() < end:
            time.sleep(.05)
            now, current = time.monotonic(), path.stat().st_mtime_ns
            longest = max(longest, now - changed)
            if current != last:
                last, changed = current, now
        return longest

    def finish_source(self, sender):
        out, err = sender.communicate(timeout=60)
        self.assertEqual(sender.returncode, 0, out + err)
        self.wait(lambda: self.health()["state"] == "Listening", 10, "source did not end")
        self.wait(lambda: all(self.sink(n)["queue_occupancy_bytes"] == 0 and
                              not self.sink(n)["lock"]["blocked"] for n in SINKS), 10, "queues not drained")
        time.sleep(1)

    def assert_every_byte_accounted(self):
        health = self.health()
        file, media = health["sinks"]["file"], health["sinks"]["media"]
        self.assertEqual(file["written_bytes"] + file["dropped_bytes"], health["received_bytes"], health)
        self.assertEqual((self.path / "pilot.ts").stat().st_size, file["written_bytes"])
        self.assertEqual(media["offered_bytes"], health["received_bytes"], health)
        self.assertEqual(media["srt_accepted_bytes"] + media["dropped_bytes"],
                         health["received_bytes"], health)
        for sink in (file, media):
            self.assertLessEqual(sink["lock"]["dropped_bytes"], sink["dropped_bytes"])
        self.assertEqual(health["srt_transport"]["runtime_session_unrecoverable_drop_packets"], 0)

    def stop_and_recover(self, stopped):
        self.start()
        sender = self.send(16)
        self.wait(lambda: all(self.progress(n) > 100000 for n in SINKS), 10, "sinks did not start")
        self.assertTrue(self.health()["continuity_ok"])
        for name in stopped:
            self.stop_holding_lock(name)
        self.wait(lambda: all(self.sink(n)["lock"]["blocked"] for n in stopped), 2, "lock wait not reported")
        before = self.health()
        healthy = {n: self.progress(n) for n in SINKS if n not in stopped}
        self.assertLess(self.longest_health_gap(5), 1.5)
        health = self.health()
        self.assertEqual(health["state"], "Connected")
        # 4 Mb/s is 500 kB/s; require most of it over the five seconds.
        self.assertGreater(health["received_bytes"] - before["received_bytes"], 1_500_000)
        for name, value in healthy.items():
            self.assertGreater(self.progress(name) - value, 1_500_000, name)
            self.assertEqual(self.sink(name)["dropped_bytes"], 0, name)
            self.assertEqual(self.sink(name)["lock"]["timeouts"], 0, name)
        for name in stopped:
            sink = self.sink(name)
            self.assertEqual(sink["health"], "Stalled", sink)
            self.assertEqual(sink["lock"]["timeouts"], 1, "more than one bounded wait")
            lock = sink["lock"]
            self.assertIs(lock["blocked"], True, lock)
            # The first stuck queue of a step gets the whole 20 ms, a second one
            # only the 2 ms floor. Time above that is scheduling delay.
            self.assertGreaterEqual(lock["wait_max_us"], 2000)
            self.assertLessEqual(lock["wait_max_us"] - lock["wait_overrun_max_us"], 20000, lock)
            self.assertLess(lock["wait_overrun_max_us"], 500000, lock)
            self.assertGreater(sink["lock"]["dropped_bytes"], 1_500_000)
        self.assertFalse(health["overall_ready"])
        self.assertFalse(health["continuity_ok"])
        self.assertEqual(self.check_health(), 1)
        resumed = {n: self.progress(n) for n in stopped}
        for name in stopped:
            self.signal(name, "CONT")
        self.wait(lambda: all(not self.sink(n)["lock"]["blocked"] and self.progress(n) > resumed[n] + 100000
                              for n in stopped), 5, "writer did not recover")
        self.assertTrue(self.health()["overall_ready"])
        self.finish_source(sender)
        self.assert_every_byte_accounted()
        self.assertFalse(self.health()["continuity_ok"])

    def test_file_writer_stopped_holding_lock(self):
        self.stop_and_recover(("file",))

    def test_media_writer_stopped_holding_lock(self):
        self.stop_and_recover(("media",))

    def test_both_writers_stopped_holding_lock(self):
        self.stop_and_recover(SINKS)

    def test_source_reconnects_while_both_queues_are_locked(self):
        self.start()
        for name in SINKS:
            self.stop_holding_lock(name)
        received = 0
        for _ in range(2):
            sender = self.send(3)
            self.wait(lambda: self.health()["received_bytes"] > received + 100000, 8, "ingest blocked")
            self.assertLess(self.longest_health_gap(1), 1.5)
            out, err = sender.communicate(timeout=30)
            self.assertEqual(sender.returncode, 0, out + err)
            self.wait(lambda: self.health()["state"] == "Listening", 10, "source did not end")
            received = self.health()["received_bytes"]
        for name in SINKS:
            self.signal(name, "CONT")
        self.wait(lambda: all(not self.sink(n)["lock"]["blocked"] for n in SINKS), 5, "lock not released")
        self.finish_source(self.send(3))
        self.assert_every_byte_accounted()
        self.assertFalse(self.health()["continuity_ok"])

    def test_shutdown_while_both_queues_are_locked(self):
        self.start()
        self.send(20)
        self.wait(lambda: all(self.progress(n) > 100000 for n in SINKS), 10, "sinks did not start")
        for name in SINKS:
            self.stop_holding_lock(name)
        time.sleep(1)
        start = time.monotonic()
        stopped = gw.run(["docker", "stop", "-t", "20", self.container_name], timeout=30)
        self.assertEqual(stopped.returncode, 0, stopped.stderr)
        out, err = self.proc.communicate(timeout=10)
        self.assertLess(time.monotonic() - start, 10, "shutdown waited on a locked queue")
        self.assertEqual(self.proc.returncode, 3, out + err)
        self.proc = None
        health = self.health()
        file, media = health["sinks"]["file"], health["sinks"]["media"]
        self.assertFalse(health["continuity_ok"])
        self.assertEqual(file["written_bytes"] + file["dropped_bytes"], health["received_bytes"], health)
        self.assertEqual(media["srt_accepted_bytes"] + media["dropped_bytes"],
                         health["received_bytes"], health)

    def kill_holding_lock(self, name):
        other = "media" if name == "file" else "file"
        self.start()
        sender = self.send(10)
        self.wait(lambda: all(self.progress(n) > 100000 for n in SINKS), 10, "sinks did not start")
        self.stop_holding_lock(name)
        self.wait(lambda: self.sink(name)["lock"]["blocked"], 2, "lock wait not reported")
        self.signal(name, "KILL")
        self.wait(lambda: self.sink(name)["health"] == "Error" and not self.sink(name)["process_alive"]
                  and not self.sink(name)["lock"]["blocked"], 3, "robust mutex not recovered")
        before = self.progress(other)
        self.assertLess(self.longest_health_gap(2), 1.5)
        self.assertGreater(self.progress(other), before + 500000)
        self.assertIsNone(self.proc.poll())
        out, err = sender.communicate(timeout=30)
        self.assertEqual(sender.returncode, 0, out + err)
        self.wait(lambda: self.health()["state"] == "Listening", 10, "source did not end")
        self.wait(lambda: self.sink(other)["queue_occupancy_bytes"] == 0, 5, "healthy queue not drained")
        self.assertEqual(self.sink(other)["dropped_bytes"], 0)
        self.assertEqual(self.progress(other), self.health()["received_bytes"])
        self.assertFalse(self.health()["continuity_ok"])

    def test_media_writer_killed_holding_lock(self):
        self.kill_holding_lock("media")

    def test_optional_file_writer_killed_holding_lock(self):
        self.config["file_sink_required"] = False
        self.kill_holding_lock("file")

    def test_required_file_writer_killed_holding_lock_stops_gateway(self):
        self.start()
        self.send(10)
        self.wait(lambda: all(self.progress(n) > 100000 for n in SINKS), 10, "sinks did not start")
        self.stop_holding_lock("file")
        self.wait(lambda: self.sink("file")["lock"]["blocked"], 2, "lock wait not reported")
        self.signal("file", "KILL")
        out, err = self.proc.communicate(timeout=10)
        self.assertEqual(self.proc.returncode, 3, out + err)
        self.proc = None
        health = self.health()
        file = health["sinks"]["file"]
        self.assertEqual(health["state"], "Error")
        self.assertEqual(file["written_bytes"] + file["dropped_bytes"], health["received_bytes"], health)
        self.assertFalse(health["continuity_ok"])


if __name__ == "__main__":
    unittest.main()
