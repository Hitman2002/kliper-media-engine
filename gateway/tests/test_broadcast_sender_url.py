"""The synthetic broadcast sender drains its SRT buffer before closing; nothing else about it changes."""
import unittest
from urllib.parse import parse_qs, urlsplit

import broadcast_probe


class SenderUrlTest(unittest.TestCase):
    def test_sender_lingers_five_seconds_and_keeps_the_existing_parameters(self):
        parts = urlsplit(broadcast_probe.sender_url())
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        self.assertEqual((parts.scheme, parts.hostname, parts.port), ("srt", "gateway", 11020))
        self.assertEqual(query, {"mode": "caller", "latency": "120000", "linger": "5"})

    def test_the_probe_uses_the_helper_and_keeps_strict_decoding(self):
        source = open(broadcast_probe.__file__).read()
        self.assertIn("url = sender_url()", source)
        self.assertIn('"-v", "error", "-xerror"', source)


if __name__ == "__main__":
    unittest.main()
