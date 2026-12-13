"""Measured broadcast CI regression, independent of the low-rate SRT matrix."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


class BroadcastRegression(unittest.TestCase):
    def test_720p50_eight_mbps_sixty_seconds(self):
        probe = Path(__file__).with_name("broadcast_probe.py")
        image = os.environ.get("KLIPER_TEST_GATEWAY_IMAGE", "kliper-gateway:phase1a1-test")
        result = subprocess.run([sys.executable, str(probe), "--image", image,
                                 "--duration", "60", "--video-mbps", "8",
                                 "--queue-mib", "4", "--decode"],
                                capture_output=True, text=True, timeout=240)
        self.assertEqual(result.returncode, 0, result.stderr[-1000:])
        report = json.loads(next(x for x in result.stdout.splitlines() if x.startswith("{")))
        self.assertEqual(report["sender_rc"], 0, report)
        self.assertTrue(report["gateway_running"], report)
        self.assertGreater(report["measured_mbps"], 7.5, report)
        self.assertEqual(set(report["codecs"]), {"video", "audio"}, report)
        self.assertEqual(report["decode_rc"], 0, report)
        self.assertEqual(report["health"]["output_dropped_bytes"], 0, report)
        self.assertEqual(report["health"]["received_bytes"], report["output_bytes"], report)
        self.assertEqual(report["health"]["output_written_bytes"], report["output_bytes"], report)
        self.assertEqual(report["health"]["queue_occupancy_bytes"], 0, report)
        self.assertLess(report["cpu_cores"], 0.1, report)


if __name__ == "__main__":
    unittest.main()
