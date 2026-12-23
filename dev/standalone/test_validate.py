import unittest

from dev.standalone import inventory, validate as v


class Validators(unittest.TestCase):
    def test_two_audio_tracks_one_video(self):
        streams = [{"codec_type": "video", "codec_name": "h264"}] + [{"codec_type": "audio", "codec_name": "aac"}] * 2
        self.assertTrue(v.audio_tracks(streams)["pass"])
        self.assertFalse(v.audio_tracks(streams[:2])["pass"])  # one audio track only
        self.assertFalse(v.audio_tracks([])["pass"])

    def test_continuity_detects_a_gap_and_a_backwards_pts(self):
        good = [{"name": f"s{i}", "start_pts_s": i * 2.0, "duration_s": 2.0} for i in range(5)]
        self.assertTrue(v.segment_continuity(good)["pass"])
        gap = good[:2] + [{"name": "s9", "start_pts_s": 9.0, "duration_s": 2.0}]
        self.assertEqual(v.segment_continuity(gap)["detail"]["breaks"][0]["gap_s"], 5.0)
        back = good[:3] + [{"name": "b", "start_pts_s": 1.0, "duration_s": 2.0}]
        self.assertFalse(v.segment_continuity(back)["pass"])
        self.assertEqual(v.segment_continuity([])["detail"], "no data")

    def test_discontinuities_must_match_the_injected_ones(self):
        self.assertTrue(v.expected_discontinuities([{"reason": "source_reconnect"}], ["source_reconnect"])["pass"])
        self.assertFalse(v.expected_discontinuities([], ["source_reconnect"])["pass"])
        self.assertFalse(v.expected_discontinuities([{"reason": "recorder_restart"}], [])["pass"])

    def test_bitrate_window(self):
        self.assertTrue(v.bitrate([(0, 0), (10, 10_000_000)], 8_000_000)["pass"])
        self.assertFalse(v.bitrate([(0, 0), (10, 5_000_000)], 8_000_000)["pass"])
        self.assertFalse(v.bitrate([(0, 0)], 8_000_000)["pass"])

    def test_resources_and_growth(self):
        flat = [{"cpu_percent": 20, "memory_bytes": 100} for _ in range(40)]
        self.assertTrue(v.resources(flat, 50, 200, "gw")["pass"])
        self.assertFalse(v.resources(flat, 10, 200, "gw")["pass"])
        self.assertFalse(v.resources([], 50, 200, "gw")["pass"])
        self.assertTrue(v.memory_growth(flat)["pass"])
        leak = [{"cpu_percent": 1, "memory_bytes": 100 + i * 10} for i in range(40)]
        self.assertFalse(v.memory_growth(leak)["pass"])

    def test_counters_and_proxy_and_api(self):
        self.assertTrue(v.counters_agree(100, 100)["pass"])
        self.assertFalse(v.counters_agree(100, 90)["pass"])
        self.assertFalse(v.counters_agree(None, 1)["pass"])
        ok = {"segments": 3, "mapped_frames": 150, "mapped_frames_absent_from_original_dvr": 0, "conflicts": 0}
        self.assertTrue(v.proxy_coverage(ok)["pass"])
        self.assertFalse(v.proxy_coverage({**ok, "conflicts": 1})["pass"])
        self.assertFalse(v.proxy_coverage({})["pass"])
        self.assertTrue(v.api_truth({"available": False, "reason": "no_endpoint"})["pass"])
        self.assertFalse(v.api_truth({"available": True, "value": 5})["pass"])

    def test_summary_never_passes_without_checks(self):
        self.assertEqual(v.run_summary([])["overall"], "FAIL")
        self.assertEqual(v.run_summary([v.verdict(True, "a", {}), v.verdict(False, "b", {})])["failed"], ["b"])

    def test_an_observation_is_listed_but_does_not_decide(self):
        summary = v.run_summary([v.verdict(True, "a", {}), v.observation(False, "tail", {})])
        self.assertEqual(summary["overall"], "PASS")
        self.assertEqual(summary["observations_not_passing"], ["tail"])
        self.assertEqual(v.run_summary([v.observation(True, "only", {})])["overall"], "FAIL")  # nothing blocking was checked


class Integrity(unittest.TestCase):
    def test_hashes_and_sequences(self):
        rows = [{"name": f"s{i}", "sequence": i, "sha256": "a", "disk_sha256": "a", "discontinuity_index": 0} for i in range(3)]
        self.assertTrue(v.segment_integrity(rows)["pass"])
        rows[1]["disk_sha256"] = "b"
        self.assertEqual(v.segment_integrity(rows)["detail"]["hash_mismatch"], ["s1"])
        self.assertEqual(v.segment_integrity([rows[0], rows[2]])["detail"]["missing_sequences"], [1])
        self.assertFalse(v.segment_integrity([])["pass"])

    def test_grouping(self):
        rows = [{"sequence": 2, "discontinuity_index": 1}, {"sequence": 1, "discontinuity_index": 0}, {"sequence": 3, "discontinuity_index": 1}]
        self.assertEqual({k: [s["sequence"] for s in g] for k, g in v.by_timeline(rows).items()}, {0: [1], 1: [2, 3]})


class Inventory(unittest.TestCase):
    def test_advisory_ranges(self):
        self.assertEqual(len(inventory.affected("1.5.3")), 3)
        self.assertEqual(inventory.affected("1.5.5"), ["GHSA-m96h-3rc9-xx6h", "CVE-2026-55869", "CVE-2026-55868"])
        self.assertEqual(inventory.affected("1.5.6"), ["GHSA-m96h-3rc9-xx6h"])
        self.assertEqual(inventory.affected("1.5.7"), [])

    def test_version_from_bytes_and_go_module(self):
        self.assertEqual(inventory.libsrt_version_from_bytes(b"\0libsrt\0 x 1.5.3\0"), "1.5.3")
        self.assertIsNone(inventory.libsrt_version_from_bytes(b"nothing here"))
        blob = b"dep\tgithub.com/datarhei/gosrt\tv0.12.0\th1:abc\n"
        self.assertEqual(inventory.go_module_version(blob, "github.com/datarhei/gosrt"), "v0.12.0")
        self.assertIsNone(inventory.go_module_version(b"", "github.com/datarhei/gosrt"))


if __name__ == "__main__":
    unittest.main()


class SamplerParsing(unittest.TestCase):
    def test_docker_stats_lines(self):
        from dev.standalone import sampler
        line = '{"Name":"kliper-standalone-lab-gateway-1","CPUPerc":"12.50%","MemUsage":"20.5MiB / 256MiB"}'
        parsed = sampler.parse_docker_stats([line, ""])
        self.assertEqual(parsed["kliper-standalone-lab-gateway-1"]["cpu_percent"], 12.5)
        self.assertEqual(parsed["kliper-standalone-lab-gateway-1"]["memory_bytes"], int(20.5 * (1 << 20)))
        self.assertEqual(sampler.to_bytes("1.5GiB / 4GiB"), int(1.5 * (1 << 30)))

    def test_own_process_is_readable(self):
        import os
        from dev.standalone import sampler
        seconds, rss = sampler.process_times(os.getpid())
        self.assertGreaterEqual(seconds, 0)
        self.assertGreater(rss, 0)


class ComposeFile(unittest.TestCase):
    def test_the_compose_file_is_valid_and_isolated(self):
        import json, shutil, subprocess
        from pathlib import Path
        if not shutil.which("docker"):
            self.skipTest("docker not available")
        env = dict(LAB_ROOT="/x", LAB_UID="1", LAB_GID="1", LAB_GATEWAY_IMAGE="g", LAB_FFMPEG_IMAGE="f",
                   LAB_SUBNET="172.30.77.0/24", LAB_PG_PORT="1", LAB_PG_PASSWORD="p", PATH=__import__("os").environ["PATH"])
        out = subprocess.run(["docker", "compose", "-f", str(Path(__file__).parent / "compose.yaml"), "config", "--format", "json"],
                             capture_output=True, text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        config = json.loads(out.stdout)
        self.assertTrue(config["networks"]["lab"]["internal"])
        for name, service in config["services"].items():
            published = [p for p in service.get("ports", [])]
            self.assertTrue(all(p.get("host_ip") == "127.0.0.1" for p in published), name)
            self.assertNotEqual(service.get("network_mode"), "host", name)
            self.assertNotIn("privileged", service)
        self.assertEqual([n for n, s in config["services"].items() if s.get("ports")], ["postgres"])
