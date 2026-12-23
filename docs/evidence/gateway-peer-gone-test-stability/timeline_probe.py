"""Timeline of the end of the sender, the closing of the connection and the return to Listening.

Same steps as test_peer_gone_after_accept_keeps_the_listener, but instead of asserting the state
right after the media check it samples health.json every 20 ms (for at most 8 s) and records when
each state is first seen, relative to the moment the sender process returned. Read-only probe: it
changes no Gateway behavior. usage (from the repository root, test image built with ENABLE_TEST_HOOKS=1):
  KLIPER_TEST_HOOKS=1 KLIPER_TEST_GATEWAY_IMAGE=<image> python3 timeline_probe.py <runs>
"""
import json, sys, time, unittest
from pathlib import Path
sys.path.insert(0, str(Path("gateway/tests").resolve()))
import test_gateway as tg

class Timeline(tg.GatewayTest):
    def runTest(self):
        self.config["test_accept_delay_ms"] = 800
        host = self.start_race_gateway()
        code, out, err = self.run_race_peer(host, "linger", "gone-0")
        self.assertEqual(code, 0, f"{out}{err}")
        time.sleep(1.5)
        self.assertEqual(self.health()["state"], "Listening")  # before the valid client: as in the test
        sender = tg.ffmpeg_sender(self.port, self.network, seconds=1, host=host)
        ended = time.monotonic()
        ended_wall = time.time()
        seen, last = [], None  # sampled BEFORE the media check, which itself takes ~0.27 s (docker ffprobe)
        while time.monotonic() - ended < 8:
            state = self.health()["state"]
            if state != last:
                seen.append([state, round(time.monotonic() - ended, 3)]); last = state
            if state == "Listening":
                break
            time.sleep(.005)
        self.assert_received()
        received = time.monotonic() - ended
        logs = tg.run(["docker", "logs", "--timestamps", self.container_name]).stdout
        from datetime import datetime
        events = []
        for l in logs.splitlines():
            stamp, _, body = l.partition(" ")
            if body.startswith("{"):
                e = json.loads(body)
                t = datetime.fromisoformat(stamp[:26] + "+00:00").timestamp() - ended_wall
                events.append({"event": e["event"], "reason": e["reason"], "t_rel_sender_end": round(t, 3)})
        print(json.dumps({"sender_rc": sender.returncode, "assert_received_returned_at": round(received, 3),
                          "state_changes_after_sender_returned": seen,
                          "events": events[-4:],
                          "load1": __import__("os").getloadavg()[0]}), flush=True)

if __name__ == "__main__":
    for _ in range(int(sys.argv[1])):
        result = unittest.TextTestRunner(stream=open("/dev/null", "w")).run(Timeline())
        if not result.wasSuccessful():
            print(json.dumps({"probe_failed": [str(e[1])[-300:] for e in result.errors + result.failures]}), flush=True)
