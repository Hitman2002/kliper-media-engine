"""The failure diagnostics must explain a failure without ever echoing a secret or changing a test."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import ci_diagnostics as diag


def packet(pid, cc, payload=True, sync=0x47):
    header = bytes([sync, (pid >> 8) & 0x1F, pid & 0xFF, (0x10 if payload else 0x20) | cc])
    return header + bytes(184)


class ScrubTests(unittest.TestCase):
    def test_secret_assignments_are_redacted(self):
        text = "srt://h:1?passphrase=hunter2xyz&streamid=live/abc token: abcdef Authorization=Bearer-x api_key=K1"
        cleaned = diag.scrub(text)
        for leaked in ("hunter2xyz", "live/abc", "abcdef", "Bearer-x", "K1"):
            self.assertNotIn(leaked, cleaned)
        self.assertIn("[redacted]", cleaned)

    def test_control_characters_and_length_are_bounded(self):
        cleaned = diag.scrub("a\x1b[31mred\x00" + "x" * 5000, 100)
        self.assertNotIn("\x1b", cleaned)
        self.assertNotIn("\x00", cleaned)
        self.assertLessEqual(len(cleaned), 101)


    def test_authorization_schemes_and_quoted_values_are_redacted(self):
        # D1: values the first version let through (synthetic placeholders only).
        samples = {
            "authorization: Bearer SYNTHETIC_REVIEW_TOKEN": "SYNTHETIC_REVIEW_TOKEN",
            "Authorization: Basic U1lOVEhFVElD": "U1lOVEhFVElD",
            'passphrase="SYNTHETIC_REVIEW_VALUE"': "SYNTHETIC_REVIEW_VALUE",
            "password='synthetic two words'": "two words",
            'passphrase="synthetic multi word value" next=1': "multi word value",
            '{"token": "SYNTHETIC_JSON_TOKEN", "x": 1}': "SYNTHETIC_JSON_TOKEN",
            "{'api_key': 'SYNTHETIC_PY_KEY'}": "SYNTHETIC_PY_KEY",
            "srt://h:1?streamid=\"live/synthetic key\"&x=1": "synthetic key",
        }
        for text, leaked in samples.items():
            with self.subTest(text=text):
                cleaned = diag.scrub(text)
                self.assertNotIn(leaked, cleaned)
                self.assertIn("[redacted]", cleaned)

    def test_redaction_keeps_unrelated_text(self):
        cleaned = diag.scrub('passphrase="synthetic value" connect failed code=2001 host=10.0.0.1')
        self.assertIn("connect failed code=2001 host=10.0.0.1", cleaned)
        self.assertNotIn("synthetic value", cleaned)


class HealthTests(unittest.TestCase):
    def test_only_allowlisted_fields_are_copied(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "health.json"
            path.write_text(json.dumps({
                "state": "Listening", "rejected": 3, "last_reject_reason": "handshake_failed_or_timeout",
                "passphrase": "hunter2xyz", "expected_stream_id": "live/abc",
                "srt_transport": {"active": False, "peer_address": "10.0.0.9", "connection_index": 2}}))
            subset = diag.health_subset(path)
        self.assertEqual(subset["rejected"], 3)
        self.assertEqual(subset["srt_transport"], {"active": False, "connection_index": 2})
        self.assertNotIn("hunter2xyz", json.dumps(subset))
        self.assertNotIn("live/abc", json.dumps(subset))
        self.assertNotIn("10.0.0.9", json.dumps(subset))

    def test_missing_or_broken_health_is_reported_not_raised(self):
        self.assertIn("health_error", diag.health_subset("/nonexistent/health.json"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "health.json"
            path.write_text("{half")
            self.assertEqual(diag.health_subset(path)["health_error"], "JSONDecodeError")


class TransportStreamTests(unittest.TestCase):
    def write(self, tmp, packets, extra=b""):
        path = Path(tmp) / "x.ts"
        path.write_bytes(b"".join(packets) + extra)
        return path

    def test_clean_stream_has_no_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = diag.ts_report(self.write(tmp, [packet(0x100, i % 16) for i in range(40)] + [packet(0x1FFF, 0)]))
        self.assertEqual((report["sync_errors"], report["cc_errors"], report["size_mod_188"]), (0, 0, 0))
        self.assertEqual(report["packets"], 41)

    def test_continuity_break_sync_loss_and_truncation_are_reported(self):
        packets = [packet(0x100, 0), packet(0x100, 1), packet(0x100, 5), packet(0x100, 6, sync=0x00)]
        with tempfile.TemporaryDirectory() as tmp:
            report = diag.ts_report(self.write(tmp, packets, extra=b"\x47\x00"))
        self.assertEqual(report["cc_errors"], 1)
        self.assertEqual(report["first_cc_errors"][0], {"packet": 2, "pid": 0x100, "expected": 2, "got": 5})
        self.assertEqual(report["sync_errors"], 1)
        self.assertEqual(report["size_mod_188"], 2)

    def test_a_duplicate_packet_is_not_a_break(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = diag.ts_report(self.write(tmp, [packet(0x100, 3), packet(0x100, 3), packet(0x100, 4)]))
        self.assertEqual(report["cc_errors"], 0)


class SampleTests(unittest.TestCase):
    def test_nothing_is_written_without_a_directory(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(diag.DIAG_DIR_ENV, None)
            source = Path(tmp) / "s.ts"
            source.write_bytes(b"x")
            self.assertIsNone(diag.save_sample(source, "s"))
            self.assertIsNone(diag.save_json("j", {"a": 1}))

    def test_sample_and_report_are_copied_when_configured(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out:
            source = Path(tmp) / "s.ts"
            source.write_bytes(b"synthetic")
            with mock.patch.dict(os.environ, {diag.DIAG_DIR_ENV: out}):
                sample = diag.save_sample(source, "pilot")
                report = diag.save_json("rep", {"a": 1})
            self.assertEqual(Path(sample).read_bytes(), b"synthetic")
            self.assertEqual(json.loads(Path(report).read_text()), {"a": 1})

    def test_unusable_destination_never_raises_and_saves_nothing(self):
        # D2: an existing plain file as the diagnostics directory used to raise FileExistsError.
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "existing-file"
            blocker.touch()
            source = Path(tmp) / "s.ts"
            source.write_bytes(b"synthetic")
            with mock.patch.dict(os.environ, {diag.DIAG_DIR_ENV: str(blocker)}):
                self.assertIsNone(diag.save_json("j", {"a": 1}))
                self.assertIsNone(diag.save_sample(source, "s"))
            self.assertEqual(diag.last_error, "FileExistsError")

    def test_unserializable_report_never_raises(self):
        with tempfile.TemporaryDirectory() as out, mock.patch.dict(os.environ, {diag.DIAG_DIR_ENV: out}):
            self.assertIsNotNone(diag.save_json("j", {"x": object()}))

    def test_incomplete_copy_is_removed_not_reported(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out:
            source = Path(tmp) / "s.ts"
            source.write_bytes(b"synthetic")

            def short_copy(src, dst):
                Path(dst).write_bytes(b"syn")

            with mock.patch.dict(os.environ, {diag.DIAG_DIR_ENV: out}), \
                    mock.patch.object(diag.shutil, "copyfile", short_copy):
                self.assertIsNone(diag.save_sample(source, "pilot"))
            self.assertEqual(list(Path(out).iterdir()), [])


class FailureEvidencePreservesTheFailureTests(unittest.TestCase):
    """The test's own assertion must still be what fails, with a broken diagnostics destination."""

    def test_failure_evidence_survives_an_unusable_directory(self):
        import test_gateway
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "existing-file"
            blocker.touch()
            fake = mock.Mock(spec=["path", "proc", "container_name"])
            fake.path = Path(tmp)
            fake.proc = None
            fake.container_name = "synthetic"
            with mock.patch.dict(os.environ, {diag.DIAG_DIR_ENV: str(blocker)}):
                text = test_gateway.GatewayTest.failure_evidence(fake, "abort", 1, [])
        self.assertIn("EVIDENCE=", text)
        self.assertNotIn("saved=", text)


if __name__ == "__main__":
    unittest.main()
