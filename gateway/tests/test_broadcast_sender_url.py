"""The synthetic broadcast sender holds its SRT link open past the latency; nothing else about it changes."""
import unittest

import broadcast_probe


class SenderCommandTest(unittest.TestCase):
    def test_ffmpeg_is_piped_into_the_relay_which_holds_longer_than_the_latency(self):
        argv = broadcast_probe.sender_command(["-t", "60"])
        self.assertEqual(argv[:2], ["sh", "-c"])
        self.assertEqual(argv[3:], ["sh", "-t", "60"])
        script = argv[2]
        self.assertIn("set -o pipefail", script)
        self.assertIn('ffmpeg "$@" -f mpegts pipe:1 | /usr/local/bin/srt-send gateway 11020 120 500', script)
        self.assertGreater(broadcast_probe.SENDER_HOLD_MS, broadcast_probe.LATENCY_MS)

    def test_the_probe_uses_the_helper_and_keeps_strict_decoding(self):
        source = open(broadcast_probe.__file__).read()
        self.assertIn("*sender_command([", source)
        self.assertNotIn("linger", source.split("def run(")[1])
        self.assertIn('"-v", "error", "-xerror"', source)


if __name__ == "__main__":
    unittest.main()
