"""Offline regressions plus real loopback HTTP. No live stream or Docker needed."""
import http.server
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent/"soak"))
import media
import resources
import results


class HTTP(unittest.TestCase):
    def setUp(self):
        self.loc = "?cookieCheck=1"
        self.visits = []
        test = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                test.visits.append((self.path, self.headers.get("Cookie")))
                if self.path == "/ch01/index.m3u8?cookieCheck=1":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"#EXTM3U")
                else:
                    self.send_response(302)
                    self.send_header("Location", test.loc)
                    self.send_header("Set-Cookie", "cookieCheck=1")
                    self.end_headers()

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.h = media.HLS("127.0.0.1", "ch01", {})
        self.h.port = server.server_port

    def test_cookie_redirect(self):
        self.assertEqual(self.h.get("index.m3u8"), b"#EXTM3U")
        self.assertEqual(self.visits, [("/ch01/index.m3u8", None),
                                       ("/ch01/index.m3u8?cookieCheck=1", None)])

    def test_refuse_redirect(self):
        for uri in ("https://other.invalid/a", "//other.invalid", "http://127.0.0.1:8889/",
                    "/ch02/index.m3u8", "../ch02/index.m3u8", "%2e%2e/ch02",
                    "/ch01/index.m3u8", "/ch01/different.ts"):
            with self.subTest(uri=uri), self.assertRaises(ValueError):
                self.loc = uri
                self.h.get("index.m3u8")
        self.assertEqual(len(self.visits), 8)


class Sequence(unittest.TestCase):
    def setUp(self):
        self.order = [[f"{i}.{j}" for j in range(size)] for i, size in enumerate((200, 376))]

    def part(self, track, start, stop):
        hashes = self.order[track]
        ticks = [media.Timeline.tick(track, n) % media.WRAP for n in range(start, stop)]
        return ([hashes[n % len(hashes)] for n in range(start, stop)],
                [(t, t, media.STEP[track]) for t in ticks])

    def segment(self, start=0, audio=0, count=94):
        v, vt = self.part(0, start, start+50)
        a, at = self.part(1, audio, audio+count)
        return [v, a], [vt, at]

    def test_real_batch_sizes_and_wrap(self):
        t = media.Timeline()
        audio = 0
        for i, count in enumerate([96, 88, 97, 96, 88, 96, 97]):
            t.accept(self.order, *self.segment(i*50, audio, count), 2.02133 if i == 3 else 2)
            audio += count
        self.assertEqual(t.total, [350, 658])

    def test_corrupt_access_units(self):
        for track in (0, 1):
            for fault in ("drop", "drop_two", "duplicate", "reorder", "foreign",
                          "pts", "dts", "duration", "retimed"):
                with self.subTest(track=track, fault=fault), self.assertRaises(ValueError):
                    units, clocks = self.segment()
                    u, c = units[track], clocks[track]
                    if fault.startswith("drop"):
                        end = 22 if fault == "drop_two" else 21
                        del u[20:end], c[20:end]
                    elif fault == "duplicate":
                        u.insert(20, u[20])
                        c.insert(20, c[20])
                    elif fault == "reorder":
                        u[20], u[21] = u[21], u[20]
                    elif fault == "foreign":
                        u[20] = "other channel"
                    elif fault == "retimed":
                        u[20] = u[19]
                    else:
                        values = list(c[20])
                        values[("pts", "dts", "duration").index(fault)] += 90
                        c[20] = tuple(values)
                    media.Timeline().accept(self.order, units, clocks, 2)

    def test_half_audio(self):
        with self.assertRaises(ValueError):
            media.Timeline().accept(self.order, *self.segment(count=47), 2)

    def test_audio_packet_missing_at_boundary(self):
        t = media.Timeline()
        t.accept(self.order, *self.segment(), 2)
        with self.assertRaisesRegex(ValueError, "audio"):
            t.accept(self.order, *self.segment(50, 95), 2)

    def test_video_tail_loss(self):
        with self.assertRaisesRegex(ValueError, "EXTINF"):
            u, c = self.segment()
            u[0].pop()
            c[0].pop()
            media.Timeline().accept(self.order, u, c, 2)


class Evidence(unittest.TestCase):
    def test_missing_io_distinct_from_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = Path(tmp)
            for name, value in {"cpu.stat": "usage_usec 0", "memory.current": "123",
                                "memory.events": "oom 0", "memory.swap.current": "0",
                                "pids.current": "1", "cgroup.controllers": "cpu memory pids"}.items():
                (g/name).write_text(value)
            self.assertIsNone(resources.stats(g)["io"])
            (g/"io.stat").write_text("8:0 rbytes=0 wbytes=0")
            self.assertIsNotNone(resources.stats(g)["io"])
            (g/"memory.events").unlink()
            with self.assertRaises(FileNotFoundError):
                resources.stats(g)

    def test_services(self):
        item = dict(status="running", health="healthy", restarts=0, oom_killed=False,
                    pid=10, started="initial", oom=0)
        base = {"dev": item}
        resources.check_inventory(base, base)
        for key, value in dict(status="exited", health="unhealthy", restarts=1, oom_killed=True,
                               oom=1, started="new", pid=11).items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                resources.check_inventory(base, {"dev": {**item, key: value}})
        with self.assertRaises(ValueError):
            resources.check_inventory(base, {"different": item})

    def test_no_pass_without_hls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = dict(mode="calibrate", samples=7, seconds=30, status="PASS",
                          cleanup="verified twice", environment_before={}, environment_after={},
                          load={n: dict(cpu_cores=.1) for n in media.channels()})
            (root/"final-health.json").write_text(json.dumps(
                {n: dict(received_bytes=0) for n in media.channels()}))
            for n in media.channels():
                (root/n/"out").mkdir(parents=True)
                (root/n/"out/record.ts").touch()
            with patch("monitor.balance"):
                rows = results.summarize(root, report)
            self.assertEqual(report["status"], "FAIL")
            self.assertEqual(len(rows), 10)
            self.assertFalse(any(x["status"] == "PASS" for x in rows.values()))
