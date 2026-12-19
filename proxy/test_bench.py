"""No device access. Smoke uses real CPU encoding and mock receipts."""
from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError

from . import bench
from .contract import lift
from .timeline import RecorderEpoch

ROOT = Path(__file__).parent / "prep"


def read(name):
    return json.loads((ROOT / name).read_bytes())


class Preparation(unittest.TestCase):
    def test_matrix_and_gpu_gate(self):
        args = ["--backend", "cpu", "--channels", "1", "2", "5", "10",
                "--fps", *bench.RATES, "--policy", "source", "half",
                "--codec", "h264", "hevc"]
        with patch("subprocess.Popen") as popen, redirect_stderr(StringIO()):
            self.assertEqual(len(list(bench.cases(args))), 64)
            for options in (["--backend", "nvenc"], ["--backend", "cpu", "--nvdec"],
                            ["--backend", "auto"], ["--backend", "nvenc", "--allow"]):
                with self.assertRaises(SystemExit):
                    list(bench.cases(options))
            popen.assert_not_called()
        with self.assertRaises(ValueError):
            list(bench.cases(args + ["--gop", "101"]))

    def test_mock_gpu(self):
        with patch("subprocess.check_output", return_value="320, 21, N/A\n"):
            self.assertEqual(bench.gpu_sample(), [320, 21, None])
        with patch("subprocess.check_output", side_effect=FileNotFoundError):
            self.assertEqual(bench.gpu_sample(), [None] * 3)

    def test_monitor(self):
        schema = read("monitor.schema.json")
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        msg = read("monitor.json")
        validator.validate(msg)
        for change in (dict(queue=dict(msg["queue"], pending=9)),
                       dict(losses=msg["losses"] * 129), dict(backend="auto")):
            with self.assertRaises(ValidationError):
                validator.validate(dict(msg, **change))

    def test_recorder_references(self):
        fixture = read("observer.json")
        epochs = []
        for item in fixture["generations"]:
            event = dict(contract_version="2.0", session=fixture["session"],
                         utc_anchor_us=fixture["anchor_us"], fps=fixture["fps"],
                         discontinuity=item["timeline"], original_timeline_id=item["timeline"],
                         elapsed_us=item["elapsed_us"], original_pts=item["reference"],
                         start_original_pts=item["start"])
            ep = RecorderEpoch.from_observer(event, item["generation"], item["start"])
            self.assertEqual(lift(item["start"] % (1 << 33), ep.start_original_pts), item["start"])
            epochs.append(ep)
        first, restart, reconnect = epochs
        self.assertEqual(first.utc(restart.start_original_pts), restart.utc(restart.start_original_pts))
        self.assertEqual([e.original_timeline_id for e in epochs], [0, 0, 1])
        self.assertEqual([e.proxy_generation for e in epochs], [0, 1, 2])
        self.assertEqual(reconnect.utc(reconnect.start_original_pts), "2026-01-01T00:00:05.000000+00:00")

    def test_cpu(self):
        schema = read("result.schema.json")
        Draft202012Validator.check_schema(schema)
        cfg = next(bench.cases("--backend cpu --seconds 2 --size 320x180 --height 144".split()))
        result = bench.run_case(cfg)
        Draft202012Validator(schema).validate(dict(result, ffmpeg="test"))
        self.assertEqual(result["status"], "ok", result)
        row = result["generations"][0]["channels"][0]
        self.assertEqual((row["frames"], row["mock_acks"]), (50, 1))
