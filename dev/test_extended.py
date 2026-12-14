"""Regression tests for the ten-minute gate. Never start a live workload."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent/"soak"))
import monitor
import project
import resources
import results
import run
from stability import DURATIONS, EXTENDED, MIB, analyze, parse_metrics, slope, verify_evidence, check_peak, CEILING


def history(rate=0):
    out = []
    peak = 0
    for i in range(122):
        current = int((1300+rate*i/12+(-40 if i%2 else 40))*MIB)
        peak = max(peak, current)
        out.append(dict(s=i*5, bytes=current, anon=current-1000, file=10,
                        peak=peak, cpu_us=i*500000))
    return out


def observed(points):
    paths = sorted(monitor.channels())
    for point in points:
        point.update(NextGC=2*point["bytes"]//3, NumGC=int(point["s"]),
                     NumForcedGC=0, hls_sessions=10, hls_muxers=10,
                     hls_sessions_paths=paths, hls_muxers_paths=paths)
    return points


class Extended(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.marker = self.root/"calibration.json"

    def test_fixed_durations(self):
        self.assertEqual(DURATIONS, {"calibrate":30,"calibrate-extended":600,"soak":3600})
        self.assertEqual(run.DURATIONS, results.DURATIONS)

    def test_extended_cannot_unlock_or_replace_short(self):
        with patch.object(run, "ROOT", self.root):
            run.persist_result(self.root, EXTENDED, {"status":"PASS"}, "rev", {})
            self.assertFalse(self.marker.exists())
            self.assertEqual(json.loads((self.root/"extended-result.json").read_text())["status"], "PASS")
            run.persist_result(self.root, "calibrate", {"status":"PASS"}, "short", {})
            before = self.marker.read_bytes()
            for status in ["PASS", "FAIL", "NO-GO"]:
                run.persist_result(self.root, EXTENDED, {"status":status}, "rev", {})
                self.assertEqual(before, self.marker.read_bytes())

    def test_no_go_before_docker_create(self):
        src = self.root/"sources"
        src.mkdir(mode=0o700)
        (src/"sources.json").write_text("{}")
        self.marker.write_text("untouched")
        snap = dict(problems=["RAM"],memory={"MemAvailable:":0},cpu_busy_percent=0,free=0,required=150)
        with patch.object(run, "ROOT", self.root), patch.object(run, "SOURCES", src), \
             patch.object(run, "preflight", return_value=snap), patch.object(run.signal, "signal"), \
             patch.object(project.Project, "prepare") as create, patch.object(run, "monitor") as start:
            self.assertEqual(run.run(EXTENDED), 2)
            start.assert_not_called()
            create.assert_not_called()
        self.assertEqual(self.marker.read_text(), "untouched")
        self.assertEqual(json.loads(next(self.root.glob("*/extended-result.json")).read_text())["status"], "NO-GO")

    def test_limits_and_abort(self):
        self.assertEqual(resources.RAM, 7936*MIB)
        self.assertEqual(resources.LIMITS["media"], 2176)
        self.assertEqual(resources.CAP*10, 80*1024*MIB)
        self.assertEqual(resources.MARGIN, 2048*MIB)
        self.assertTrue(resources.gate(9984*MIB-1, 150*1024*MIB, 1)[1])
        self.assertTrue(resources.gate(9984*MIB, 150*1024*MIB-1, 1)[1])
        row = dict(memory={"MemAvailable:":resources.MARGIN-1},ram=0,free=resources.G*151,
                   channels={},resources={"media":{"oom":1}})
        with self.assertRaisesRegex(ValueError, "RAM"):
            monitor.validate(row, None, {})
        row["memory"]["MemAvailable:"] += 1
        with self.assertRaisesRegex(ValueError, "OOM"):
            monitor.validate(row, None, {})

    def test_gc_and_trend(self):
        stats = analyze(history())
        self.assertTrue(stats["stable"])
        self.assertAlmostEqual(stats["trend_mib_min"], 0)
        self.assertAlmostEqual(stats["mean_cpu"], .1)
        self.assertEqual(slope([10, 30, 50, 70, 90]), 20)
        self.assertAlmostEqual(analyze(history(20))["trend_mib_min"],20,places=5)
        for drift in [2,20]:
            self.assertFalse(analyze(history(drift))["stable"])

    def test_kernel_peak_and_missing_samples(self):
        points = history()
        points[-1]["peak"] = 1844*MIB
        self.assertFalse(analyze(points)["stable"])
        for bad in [points[:120], points[:10]+points[11:], []]:
            with self.assertRaises(ValueError):
                analyze(bad)

    def test_bad_memory_blocks_pass(self):
        for series in [[], observed(history()[:7]), observed(history(18))]:
            r = dict(mode=EXTENDED, status="PASS", seconds=605, samples=122, media_samples=series)
            outcomes = results.summarize(self.root, r)
            self.assertEqual(r["status"], "FAIL")
            self.assertNotIn("PASS", [ch["status"] for ch in outcomes.values()])
            self.assertRegex(r["reason"], "inconsistent memory|stability criterion")

    def test_asymmetric_growth_with_gc(self):
        for rate, expected in [(0, True), (6, False), (20, False), (-20, True)]:
            with self.subTest(rate=rate):
                self.assertEqual(verify_evidence(observed(history(rate)), 600)["stable"], expected)

    def test_heap_rise_and_sudden_step(self):
        for shift in (lambda i: 3*i/12, lambda i: 70 if i >= 62 else 0):
            points = observed(history())
            for i, point in enumerate(points):
                point["NextGC"] = int(2*MIB*(450+shift(i)))
            self.assertFalse(verify_evidence(points, 600)["stable"])

    def test_session_muxer_path_and_missing_metrics(self):
        for change in [dict(hls_sessions=9), dict(hls_muxers=9),
                       dict(hls_sessions_paths=["ch01"]), {"9998_error": 503},
                       dict(NextGC=0)]:
            points = observed(history())
            points[3].update(change)
            with self.assertRaisesRegex(ValueError, "expected one|NOT VERIFIED"):
                verify_evidence(points, 600)

    def test_kernel_peak_abort_even_when_current_is_low(self):
        for peak in (int(CEILING)+1, int(CEILING)+500*MIB):
            with self.assertRaisesRegex(ValueError, "preventive threshold"):
                check_peak(1500*MIB, peak)
        points = observed(history())
        points[-1]["peak"] = int(CEILING)+1
        with self.assertRaisesRegex(ValueError, "preventive threshold"):
            verify_evidence(points, 600)

    def test_confirmed_abort_stops_sources_drains_and_saves_health(self):
        from unittest.mock import Mock
        instance = Mock(root=self.root)
        calls = []
        instance.stop.side_effect = calls.append
        with patch.object(monitor, "drained", side_effect=lambda p: calls.append("drain") or True), \
             patch.object(monitor, "health", return_value={}):
            monitor.finish(instance, False, {})
        self.assertEqual(calls, ["tx-", "drain", "gw-", "media"])
        self.assertEqual(len(json.loads((self.root/"final-health.json").read_text())), 10)

    def test_bare_soak_refused_before_create(self):
        with patch.object(project.Project, "prepare") as create, patch.object(run, "ROOT", self.root):
            self.assertEqual(run.run("soak"), 2)
            create.assert_not_called()
            self.assertEqual(list(self.root.iterdir()), [])

    def test_diagnostics_only_internal(self):
        root = self.root/("kliper-soak-"+"b"*16)
        root.mkdir()
        p = project.Project(root)
        with patch.object(project, "docker", side_effect=[f"{i:064x}" for i in range(22)]) as d:
            p.prepare("gateway", self.root, extended=True)
        self.assertIn("--internal",d.call_args_list[0].args)
        for c in d.call_args_list:
            self.assertNotIn("-p",c.args)
            self.assertNotIn("--publish",c.args)
            self.assertNotIn(p.observer, str(c))
        config = (root/"media.yml").read_text()
        self.assertNotIn(p.observer, config)
        cfg = json.loads(config)
        self.assertTrue(cfg["metrics"] and cfg["pprof"] and not cfg["api"])
        self.assertEqual(cfg["authInternalUsers"][-1]["permissions"], [{"action":"read"}])

    def test_metrics_count_no_identifiers(self):
        value = parse_metrics('hls_sessions{id="private",path="ch01",remoteAddr="secret"} 1\n'
                              'hls_muxers{name="ch01"} 1\nhls_muxers_bytes_sent{name="ch01"} 1000')
        self.assertEqual(value["hls_sessions"], 1)
        self.assertEqual(value["hls_muxers_paths"], ["ch01"])
        self.assertNotIn("secret", str(value))
