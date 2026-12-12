import unittest

from poc.srt_poc import available, run_case


@unittest.skipUnless(available(), "FFmpeg/ffprobe with libsrt unavailable")
class SrtTransportTests(unittest.TestCase):
    def test_engine_listener_without_stream_id(self):
        result = run_case("listener", None)
        self.assertFalse(result["with_stream_id"])

    def test_engine_listener_with_stream_id(self):
        result = run_case("listener", "phase0-listener")
        self.assertTrue(result["with_stream_id"])

    def test_engine_caller_without_stream_id(self):
        result = run_case("caller", None)
        self.assertFalse(result["with_stream_id"])

    def test_engine_caller_with_stream_id(self):
        result = run_case("caller", "phase0-caller")
        self.assertTrue(result["with_stream_id"])


if __name__ == "__main__":
    unittest.main()
