"""Focused QA-2 oracle controls. Run the ten-channel workload separately."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from dev.qa_media.__main__ import MANIFEST
from dev.qa2_media import actual_packets, generate_source, picture, source_spec, validate_input


class ConcurrentMediaOracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.base = json.loads(MANIFEST.read_text())["sources"][0]
        cls.spec = source_spec(cls.base, 80, 180000, 320)
        cls.path = Path(cls.temp.name) / "recovery.ts"
        generate_source(cls.path, cls.spec)

    def test_recovery_fixture(self):
        result = validate_input(self.path, self.spec)
        self.assertEqual(result["picture"]["frames"], 80)
        self.assertEqual(result["picture"]["ordinal_start"], 320)
        self.assertEqual([len(x) for x in result["packets"]["audio_payload_hashes"]], [151, 151])
        self.assertEqual(len(result["audio"]), 2)

    def test_wrong_channel_and_ordinal(self):
        for key, value, message in (("slot", 15, "channel marker"), ("ordinal_start", 319, "ordinal")):
            with self.subTest(key=key):
                bad = {**self.spec, key: value}
                with self.assertRaisesRegex(ValueError, message):
                    picture(self.path, bad)

    def test_single_tick_video_or_audio_error(self):
        bad = copy.deepcopy(self.spec)
        bad["video"]["pts"][15] += 1
        with self.assertRaisesRegex(ValueError, "video PTS continuity"):
            actual_packets(self.path, bad)
        bad = copy.deepcopy(self.spec)
        bad["audio"][1]["pts"][15] += 1
        with self.assertRaisesRegex(ValueError, "audio track 1 PTS continuity"):
            actual_packets(self.path, bad)
