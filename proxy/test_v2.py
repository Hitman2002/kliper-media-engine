"""Cross-cycle, process-boundary and bounded delivery regression tests."""
import base64
from dataclasses import replace
from hashlib import sha256
import json
import multiprocessing
import os
import random
import struct
import time
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from .branch import Profile
from .contract import WRAP, check_span, lift, packet_pts, segment_target
from .coordinator import Generation, terminal, watch_worker
from .delivery import Budget, Outbox, canonical
from .timeline import RecorderEpoch, locate

CPU = Profile(backend="cpu", height=144, kbps=300, gop=50)
FIXTURES = Path(__file__).parent / "fixtures"


def epoch(start=900000, generation=0, timeline=0, reference=900000):
    return RecorderEpoch.from_observer({
        "session": "match", "utc_anchor_us": 1767225600000000,
        "discontinuity": timeline, "elapsed_us": timeline * 20000000,
        "original_pts": reference, "fps": "25/1"
    }, generation, start)


def source(pts, seconds=2, fps=25):
    return subprocess.check_output([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
        f"testsrc2=s=256x144:r={fps}:d={seconds}", "-an", "-c:v", "libx264",
        "-threads", "2", "-g", str(fps), "-bf", "0", "-sc_threshold", "0",
        "-output_ts_offset", f"{(pts % WRAP)/90000:.6f}", "-muxdelay", "0",
        "-mpegts_copyts", "1", "-f", "mpegts", "pipe:1"])


def produce(root, ep, data, profile=CPU):
    generation = Generation(ep)
    assert generation.start(root, profile)["state"] == "RUNNING"
    for i in range(0, len(data), 32712):
        assert generation.offer(data[i:i+32712])
    status = generation.branch.finish()
    assert not status["failure"], status
    return generation


class ClockTests(unittest.TestCase):
    def test_wrap_restarts_reconnect(self):
        ref = WRAP - 360000
        events = [epoch(ref, 0, 0, ref), epoch(WRAP-90000, 1, 0, ref),
                  epoch(WRAP+90000, 2, 0, ref), epoch(2*WRAP+90000, 3, 0, ref),
                  epoch(180000, 4, 1, 180000)]
        with tempfile.TemporaryDirectory() as root:
            for ep in events:
                start = ep.start_original_pts
                job = produce(root, ep, source(start, 6))
                ticks = []
                while packet := job.outbox.poll():
                    key, raw, payload = packet
                    m = json.loads(raw)
                    self.assertEqual(m["backend"], "cpu")
                    self.assertEqual(m["original_pts"], ep.original_pts)
                    self.assertEqual(m["program_date_time"], ep.utc(m["frames"][0][1]))
                    self.assertEqual(key["proxy_generation"], ep.proxy_generation)
                    self.assertEqual(m["original_timeline_id"], ep.original_timeline_id)
                    self.assertEqual(key["ts_sha256"], sha256(payload).hexdigest())
                    self.assertEqual(key["content_sha256"], sha256(raw).hexdigest())
                    ticks.extend(f[1] for f in m["frames"])
                    self.assertTrue(job.outbox.ack(dict(key, type="ack", status="stored")))
                self.assertEqual(ticks, [start + n*3600 for n in range(150)])
                self.assertEqual(job.finish(0)["confirmed"], 3)

    def test_restart_in_timeline(self):
        with tempfile.TemporaryDirectory() as root:
            job = produce(root, epoch(990000, 2), source(990000))
            m = json.loads(job.outbox.poll()[1])
            self.assertEqual(m["program_date_time"], "2026-01-01T00:00:01.000000+00:00")
            self.assertEqual(job.finish(0)["losses"], [[0, 1, "drain_timeout"]])

    def test_b_frames_across_wrap(self):
        video = [{"pts": (WRAP + p) % WRAP, "dts": (WRAP + d) % WRAP}
                 for p, d in [(-2, -4), (1, -3), (-1, -2), (0, -1)]]
        self.assertEqual(packet_pts(video, WRAP-2), list(range(WRAP-2, WRAP+2)))
        with self.assertRaises(ValueError):
            lift(WRAP // 2, 0)
        with self.assertRaises(ValueError):
            lift(0, (1 << 63) - 1)

    def test_limits(self):
        self.assertEqual(segment_target(96, 2, "24/1"), 8)
        check_span(900000, 1620000)
        for end in [720001, 720720, 750000]:
            with self.assertRaises(ValueError):
                check_span(0, end)
        for gop, fps in [(96, "24000/1001"), (100, "24/1")]:
            with self.assertRaises(ValueError):
                segment_target(gop, 2, fps)
        with tempfile.TemporaryDirectory() as root:
            job = produce(root, replace(epoch(), fps="24/1"), source(900000, 9, 24),
                          replace(CPU, fps="half", gop=96))
            self.assertEqual(json.loads(job.outbox.poll()[1])["duration"], 8)
            job.finish(0)

    def test_version(self):
        with self.assertRaises(ValueError):
            replace(epoch(), contract_version="3.0")
        with self.assertRaises(ValueError):
            locate({"contract_version": "3.0"}, "match", 0, 0)


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.box = Outbox(epoch(), timeout=1, clock=lambda: self.now)

    def publish(self, n, box=None):
        (box or self.box).publish({"sequence": n, "original_ticks": [n, n+1]}, b"{}", b"TS")

    def test_retry(self):
        self.publish(0)
        first = self.box.poll()
        self.assertIsNone(self.box.poll())
        self.assertFalse(self.box.ack(dict(first[0], type="ack", status="stored", ts_sha256="bad")))
        with self.assertRaises(ValueError):
            self.box.ack(dict(first[0], type="ack", status="stored", contract_version="3.0"))
        self.now = 1
        self.assertEqual(first, self.box.poll())
        self.assertTrue(self.box.ack(dict(first[0], type="ack", status="duplicate")))
        self.assertEqual(self.box.summary()["pending_bytes"], 0)
        self.assertFalse(self.box.ack(dict(first[0], type="ack", status="duplicate")))

    def test_deadline_and_conflict(self):
        self.publish(0)
        self.publish(1)
        for n in range(3):
            self.now = n
            self.assertEqual(self.box.poll()[0]["sequence"], 0)
        self.now = 3
        self.box.reject(self.box.poll()[0], "conflict")
        self.assertEqual(self.box.summary()["losses"],
                         [[0, 1, "ack_timeout"], [1, 2, "conflict"]])

    def test_stall_and_memory(self):
        for i in range(12):
            self.publish(i)
        self.assertEqual(self.box.summary()["pending"], 8)
        self.assertEqual(self.box.summary()["losses"], [[8, 12, "branch_limit"]])
        self.box.close()
        budget = Budget(5)
        a, b = Outbox(epoch(), budget), Outbox(epoch(generation=1), budget)
        self.publish(0, a)
        a.poll()
        self.publish(0, b)
        self.assertEqual(b.summary()["losses"], [[0, 1, "shared_limit"]])
        a.close()
        self.assertEqual(budget.used, 0)
        c = Outbox(epoch(), budget, limit=3)
        self.publish(0, c)
        self.assertEqual(c.summary()["losses"], [[0, 1, "branch_limit"]])

    def test_sparse_losses_out_of_order(self):
        # Each sequence has exactly one outcome, in arbitrary discovery order.
        seqs = list(range(0, 8192, 2))
        random.Random(42).shuffle(seqs)
        for seq in seqs:
            self.box._lost(seq, "ack_timeout" if seq % 4 else "rejected")
            self.assertLessEqual(len(self.box.losses), 128)
        result = self.box.summary()
        covered = {n for a, b, _ in result["losses"] for n in range(a, b)}
        self.assertTrue(set(seqs) <= covered)
        self.assertGreater(len(covered), len(seqs))
        self.assertEqual(result["dvr_missed"], len(seqs))
        spans = result["losses"]
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])))

    def test_sparse_ack_count_and_long_stall(self):
        job = Generation(epoch())
        for i in range(2052):
            self.publish(i, job.outbox)
            header, _, _ = job.outbox.poll()
            if i % 2:
                self.assertTrue(job.outbox.ack(dict(header, type="ack", status="stored")))
            else:
                self.assertTrue(job.outbox.reject(header, "conflict"))
        # Older pending entries settle after 100,000 newer overflows.
        for i in range(2052, 102060):
            self.publish(i, job.outbox)
        job.branch = Mock()
        job.branch.finish.return_value = dict(sequence=i, exit=0, failure=None)
        end = job.finish(0)
        self.assertEqual(end["confirmed"], 1026)
        self.assertEqual(end["dropped"], 102060 - 1026)
        self.assertLessEqual(len(end["losses"]), 128)
        covered = {n for a, b, _ in end["losses"] for n in range(a, b)}
        self.assertTrue(set(range(0, 2052, 2)) <= covered)
        self.assertTrue(set(range(2052, 102060)) <= covered)
        self.assertGreater(len(covered), end["dropped"])
        self.assertEqual(job.finish(), end)

    def test_real_consumer_stall(self):
        with tempfile.TemporaryDirectory() as root:
            job = produce(root, epoch(), source(900000, 20))
            self.assertEqual(job.status()["sequence"], 9)
            self.assertEqual(job.status()["losses"], [[8, 10, "branch_limit"]])
            self.assertEqual(job.status()["pending"], 8)
            self.assertTrue((job.branch.directory / "index.m3u8").exists())
            job.finish(0)


def _send_parts(sender, prefix, remainder, delay):
    os.write(sender.fileno(), prefix)
    time.sleep(delay)
    if remainder:
        os.write(sender.fileno(), remainder)
    sender.close()


class WatchdogTests(unittest.TestCase):
    def framed_event(self):
        event = terminal(Generation(epoch()).key, "COMPLETED", None, 0, 0, 1)
        payload = bytes(multiprocessing.reduction.ForkingPickler.dumps(event))
        return struct.pack("!i", len(payload)) + payload

    def receive(self, prefix, remainder, delay, timeout):
        ctx = multiprocessing.get_context("spawn")
        receiver, sender = ctx.Pipe(False)
        child = ctx.Process(target=_send_parts, args=(sender, prefix, remainder, delay))
        child.start()
        sender.close()
        try:
            self.assertTrue(receiver.poll(5))
            started = time.monotonic()
            event = watch_worker(child, receiver, epoch(), timeout)
            elapsed = time.monotonic() - started
            self.assertTrue(os.get_blocking(receiver.fileno()))
            return event, elapsed
        finally:
            child.join(2)
            receiver.close()
            if child.is_alive():
                child.kill()
                child.join()
            child.close()

    def test_partial_header_and_body_do_not_extend_deadline(self):
        frame = self.framed_event()
        for cut in (2, 5):
            with self.subTest(cut=cut):
                result, elapsed = self.receive(frame[:cut], frame[cut:], .600, .050)
                self.assertEqual((result["state"], result["failure"]),
                                 ("UNKNOWN", "worker_timeout"))
                self.assertFalse(result["confirmed_end"])
                # Allow scheduling jitter, but not a wait for the delayed write.
                self.assertLess(elapsed, .250)

    def test_fragmented_complete_frame_and_truncated_exit(self):
        frame = self.framed_event()
        event, _ = self.receive(frame[:5], frame[5:], .010, 2)
        self.assertEqual(event["state"], "COMPLETED")
        for bad in (frame[:5], struct.pack("!i", 65537)):
            event, _ = self.receive(bad, b"", 0, 2)
            self.assertEqual((event["state"], event["failure"]), ("UNKNOWN", "worker_lost"))


class LifecycleTests(unittest.TestCase):
    def test_start_failure_and_backend(self):
        with tempfile.TemporaryDirectory() as root, patch("subprocess.run") as probe:
            self.assertEqual(Generation(epoch()).start(root, Profile())["state"], "FAILED")
            with patch("subprocess.Popen", side_effect=FileNotFoundError) as spawn:
                status = Generation(epoch()).start(root, replace(CPU, backend="nvenc"))
                self.assertEqual(status["failure"], "start_FileNotFoundError")
                self.assertIn("h264_nvenc", spawn.call_args.args[0])
            probe.assert_not_called()
            status = Generation(epoch()).start(root, CPU)
            self.assertEqual(status["failure"], "start_FileExistsError")
            self.assertIsNone(status["last_sequence"])

    def test_killed_empty_wrong_start(self):
        with tempfile.TemporaryDirectory() as root:
            for n in range(3):
                g = Generation(epoch(generation=n))
                g.start(root, CPU)
                if n == 0:
                    g.branch.process.kill()
                if n == 2:
                    g.offer(source(990000, 1)[:65536])
                final = g.finish(0)
                self.assertEqual(final["state"], "FAILED")
                self.assertIsNone(final["last_sequence"])
                self.assertEqual(final, g.finish())
                if n == 0:
                    self.assertEqual(final["exit_code"], -9)
                if n == 2:
                    self.assertEqual(final["failure"], "start_pts_mismatch")

    def test_parent_detects_worker_death(self):
        ctx = multiprocessing.get_context("spawn")
        receiver, sender = ctx.Pipe(False)
        process = ctx.Process(target=os._exit, args=(17,))
        process.start()
        process.join(5)
        status = watch_worker(process, receiver, epoch(), 1)
        sender.close()
        receiver.close()
        self.assertEqual((status["state"], status["exit_code"]), ("UNKNOWN", 17))
        self.assertFalse(status["confirmed_end"])


class FixtureTests(unittest.TestCase):
    def test_schema_and_bytes(self):
        from jsonschema import Draft202012Validator
        schema = json.loads((FIXTURES.parent / "contract-v2.schema.json").read_bytes())
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        for name in ("wrap", "restart", "reconnect"):
            messages = json.loads((FIXTURES / (name + ".json")).read_bytes())
            for msg in messages.values():
                validator.validate(msg)
            meta = (FIXTURES / (name + ".map.json")).read_bytes()
            data = base64.b64decode((FIXTURES / (name + ".ts.b64")).read_bytes())
            m = json.loads(meta)
            validator.validate(m)
            self.assertFalse(validator.is_valid(dict(m, contract_version="3.0")))
            self.assertEqual(canonical(m), meta)
            self.assertEqual(sha256(data).hexdigest(), messages["delivery"]["ts_sha256"])
            self.assertEqual(sha256(meta).hexdigest(), messages["ack"]["content_sha256"])
            packets = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "packet=pts,dts", "-of", "json", "pipe:0"
            ], input=data))["packets"]
            self.assertEqual(packet_pts(packets, m["proxy_ticks"][0]),
                             [x[2] for x in m["frames"]])
            self.assertEqual(m["frames"][0][1], m["start_original_pts"])
        edges = json.loads((FIXTURES / "edge-cases.json").read_bytes())
        for msg in edges["final"]:
            validator.validate(msg)
        for raw, anchor, pts in edges["original_wrap"]:
            self.assertEqual(lift(raw, anchor), pts)

    def test_external_final_event(self):
        from .coordinator import run_worker
        ctx = multiprocessing.get_context("spawn")
        receiver, sender = ctx.Pipe(False)
        with tempfile.TemporaryDirectory() as root:
            process = ctx.Process(target=run_worker, args=(sender, root, epoch(), CPU, bool))
            process.start()
            sender.close()
            status = watch_worker(process, receiver, epoch(), 10)
            process.join(5)
            receiver.close()
            self.assertEqual(status["state"], "FAILED")
            self.assertEqual(status["failure"], "encoder_exit")
            self.assertEqual(process.exitcode, 0)

    @unittest.skipUnless(os.environ.get("KLIPER_DVR_2C_ZIP"), "external legacy samples")
    def test_legacy_archive(self):
        import zipfile
        count = 0
        with zipfile.ZipFile(os.environ["KLIPER_DVR_2C_ZIP"]) as archive:
            for name in archive.namelist():
                if name.startswith("match/") and name.endswith(".json"):
                    m = json.loads(archive.read(name))
                    for i, original, proxy in m["frames"]:
                        self.assertEqual(locate(m, m["session"], m["discontinuity"], proxy),
                                         (i, original))
                        count += 1
        self.assertEqual(count, 1065)

    def test_reservation_matches_recorder(self):
        from .contract import open_request
        messages = json.loads((FIXTURES / "restart.json").read_bytes())
        opened = messages["opened"]
        event = dict(opened, discontinuity=0)
        request = open_request(event, CPU, "coordinator-1", messages["negotiated"])
        self.assertEqual(request, messages["opening"])
        ep = RecorderEpoch.from_open(event, opened, CPU)
        self.assertEqual((ep.discontinuity, ep.original_timeline_id), (1, 0))
        with self.assertRaises(ValueError):
            RecorderEpoch.from_open(event, dict(opened, start_original_pts=1), CPU)
        with self.assertRaises(ValueError):
            open_request(event, CPU, "owner", dict(messages["negotiated"], capabilities=[]))
