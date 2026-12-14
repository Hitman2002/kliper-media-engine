"""Phase 1A.3 regression tests. Never contact Docker or start a live sender."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent/"soak"))
import media
import monitor
import project
import resources as r
import run


class Soak(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/("kliper-soak-"+"a"*16)
        self.root.mkdir()

    def test_thresholds(self):
        self.assertEqual(r.RAM, 7936*r.M)
        self.assertEqual(r.CAP*10, 80*r.G)
        minimum = 9984*r.M
        for ram, free, passed in [(minimum, 150*r.G, True), (minimum-1, 150*r.G, False),
                                  (minimum, 150*r.G-1, False)]:
            self.assertEqual(not r.gate(ram, free, 100*r.M)[1], passed)

    def test_observer_is_charged_once(self):
        (self.root/"memory.max").write_text(str(r.OBSERVER))
        (self.root/"memory.swap.max").write_text("0")
        with patch.object(r, "allowance") as check:
            for live in [False, True]:
                r.observer_limits(self.root, live)
                check.assert_called_with(self.root.parent, r.OBSERVER)
        (self.root/"memory.max").write_text("max")
        with self.assertRaises(ValueError):
            r.observer_limits(self.root, True)

    def test_channels(self):
        project.setup(self.root)
        ports, paths, keys = set(), set(), set()
        for n in media.channels():
            cfg = json.loads((self.root/n/"config.json").read_text())
            ports.add(cfg["bind_port"])
            paths.add(cfg["media_sink"]["path"])
            keys.add((self.root/n/"key").read_text())
            self.assertEqual(cfg["max_output_bytes"], 8*r.G)
        self.assertEqual((len(keys), len(ports), len(paths)), (10, 10, 10))

    def test_launch_contract(self):
        p = project.Project(self.root)
        fake_ids = [f"{i:064x}" for i in range(1, 23)]
        with patch.object(project, "docker", side_effect=fake_ids) as docker:
            p.prepare("gateway", self.root)
        self.assertEqual(len(p.containers()), 21)
        calls = [c.args for c in docker.call_args_list]
        self.assertIn("--internal", calls[0])
        self.assertTrue(all("-p" not in c for c in calls))
        self.assertEqual(sum("--health-cmd" in c for c in calls), 10)
        for c in calls:
            if "--health-cmd" in c:
                self.assertIn("/output/health.json", c[c.index("--health-cmd")+1])
            if "-c" in c:
                self.assertEqual(c[c.index("-c")+1], "copy")
        self.assertEqual(sum("copy" in c for c in calls), 10)

    def test_balance(self):
        sink = dict(queue_occupancy_bytes=1, in_flight_bytes=1, unobserved_bytes=0,
                    dropped_bytes=0, unknown_bytes=0, errors=0, process_alive=True, stalled=False)
        tr = dict(sender_drop_events=0, sender_dropped_bytes=0, incomplete_closes=0,
                  unconfirmed_packets=0, confirmed_closes=1)
        h = dict(received_bytes=12, overall_ready=True, state="Connected", continuity_ok=True,
                 srt_transport=dict(connection_index=1, runtime_session_unrecoverable_drop_packets=0),
                 sinks=dict(file=dict(sink, written_bytes=10),
                            media=dict(sink, srt_accepted_bytes=10, transport=tr)))
        monitor.balance(h)
        with self.assertRaises(ValueError):
            monitor.balance(h, True)
        for s in h["sinks"].values():
            s["queue_occupancy_bytes"] = 0
            with self.assertRaises(ValueError):
                monitor.balance(h)
            s["unknown_bytes"] = 1
            with self.assertRaises(ValueError):
                monitor.balance(h)
            s.update(queue_occupancy_bytes=1, unknown_bytes=0)
        tr["unconfirmed_packets"] = 1
        with self.assertRaises(ValueError):
            monitor.balance(h)

    def test_track_mixing(self):
        catalog = [{"v": {"a"}}, {"x": {"b"}, "y": {"a"}}]
        media.identify([["v"]*10, ["y"]*10], catalog, "a")
        with self.assertRaises(ValueError):
            media.identify([["v"]*10, ["y"]*9+["x"]], catalog, "a")

    def test_hls_gap(self):
        h = media.HLS("unused", "a", {})
        h.url, h.last = "media.m3u8", 1
        h.get = lambda uri: b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:3\n#EXTINF:2,\na.ts"
        with self.assertRaisesRegex(ValueError, "gap"):
            h.update()
        with self.assertRaises(ValueError):
            media.playlist("#EXTM3U\n#EXT-X-DISCONTINUITY")

    def test_remote_hls_rejected(self):
        with self.assertRaises(ValueError):
            media.HLS("unused", "a", {}).get("http://other.invalid/segment.ts")

    def test_foreign_network_and_changed_id(self):
        p = project.Project(self.root)
        labels = {project.LABEL: p.owner, project.PROJECT: p.project}
        row = dict(Id="abc", Name=p.project+"-net", Labels=labels)
        project.verify(row, p.project, p.owner, "net", "abc")
        for owner, ident in [("other", "abc"), (p.owner, "xyz")]:
            with self.assertRaises(ValueError):
                project.verify(row, p.project, owner, "net", ident)

    def test_abort_order(self):
        p = project.Project(self.root)
        changes = []
        p.stop = changes.append
        with patch.object(monitor, "drained", return_value=True), patch.object(monitor, "health", return_value={}):
            monitor.finish(p, False)
        self.assertEqual(changes, ["tx-", "gw-", "media"])

    def test_cleanup_refuses_foreign_endpoint(self):
        p = project.Project(self.root)
        p.ids["net"] = "test"
        row = dict(Id="test", Name=p.project+"-net", Containers={"other": {}},
                   Labels={project.LABEL: p.owner, project.PROJECT: p.project})
        with patch.object(project, "docker", side_effect=["", "test", json.dumps([row])]) as d:
            with self.assertRaisesRegex(ValueError, "foreign"):
                p.cleanup()
            self.assertFalse(any("rm" in c.args for c in d.call_args_list))

    def test_no_go_never_starts(self):
        src = self.root/"sources"
        src.mkdir(mode=0o700)
        (src/"sources.json").write_text("{}")
        with patch.object(run, "ROOT", self.root), patch.object(run, "SOURCES", src), \
             patch.object(run, "preflight", return_value={"problems": ["RAM"], "memory": {"MemAvailable:": 0},
                                                       "cpu_busy_percent": 0, "free": 1, "required": 2}), \
             patch.object(run, "docker") as docker, patch.object(run.signal, "signal"), \
             patch.object(project.Project, "prepare") as prepare:
            self.assertEqual(run.run("calibrate"), 2)
            docker.assert_not_called()
            prepare.assert_not_called()
        report = next(self.root.glob("kliper-soak-*/report.md")).read_text()
        self.assertIn("Reason RAM", report)
        self.assertNotIn("Peak", report)
