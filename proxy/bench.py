"""Linux synthetic Proxy v2 benchmark. No network, recorder or GPU discovery."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from itertools import product
import json
import math
import multiprocessing
import os
from pathlib import Path
import re
import subprocess as sp
import tempfile
import threading
import time

from proxy.branch import Branch
from proxy.contract import check_span, segment_target
from proxy.profile import Profile
from proxy.timeline import RecorderEpoch

CLOCK = time.monotonic
ANCHOR = datetime(2026, 1, 1, tzinfo=timezone.utc)
RATES = ("25/1", "30/1", "50/1", "60000/1001")


class Instrumented(Profile):
    def command(self, backend):
        args = super().command(backend)
        return [args[0], "-debug_ts", "-benchmark", *args[1:]]


class Trace:
    """Observe FFmpeg encoder boundary messages while Branch consumes showinfo."""
    marker = re.compile(rb"encoder (?:<- type:video frame|-> type:video pkt)_pts:(-?\d+)")

    def __init__(self, stream):
        self.stream = stream
        self.pending = {}
        self.total = self.count = self.peak = 0
        self.cpu = None
        self.errors = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.stream.close()

    def __iter__(self):
        for line in self.stream:
            match = self.marker.search(line)
            if match:
                pts = int(match[1])
                if b"encoder <-" in line:
                    if len(self.pending) >= 4096:
                        self.pending.clear()
                    self.pending[pts] = CLOCK()
                elif pts in self.pending:
                    ms = (CLOCK() - self.pending.pop(pts)) * 1000
                    self.total += ms
                    self.peak = max(self.peak, ms)
                    self.count += 1
            elif b"bench:" in line:
                cpu = re.search(rb"utime=([\d.]+)s stime=([\d.]+)s", line)
                if cpu:
                    self.cpu = float(cpu[1]) + float(cpu[2])
            elif b"error" in line.lower() or b"failed" in line.lower():
                self.errors = (self.errors + [line.decode(errors="replace").strip()[:300]])[-3:]
            yield line


class Measured(Branch):
    def _read_clock(self):
        self.trace = Trace(self.process.stderr)
        self.process.stderr = self.trace
        super()._read_clock()


def fixture(path, codec, fps, size):
    # Finite, loopable elementary picture sequence. No reordered input packets.
    enc = (["libx264"] if codec == "h264" else
           ["libx265", "-x265-params", "pools=1:frame-threads=1:log-level=error"])
    sp.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
            f"testsrc2=s={size}:r={fps}", "-frames:v", str(2 * round(Fraction(fps))),
            "-c:v", *enc, "-preset", "ultrafast", "-threads", "2", "-bf", "0",
            "-muxdelay", "0", "-f", "mpegts", path], check=True, timeout=120)


def source(path, fps, frames, start, speed):
    # Define the synthetic recorder clock once, independent of loop duration rounding.
    stamp = f"round(N*90000*{fps.denominator}/{fps.numerator})+{start}"
    return ["ffmpeg", "-v", "error", "-readrate", str(speed), "-stream_loop", "-1",
            "-i", path, "-frames:v", str(frames), "-c", "copy", "-bsf:v",
            "setts=ts=" + stamp, "-muxdelay", "0", "-f", "mpegts", "pipe:1"]


def feed(proc, branch):
    with proc.stdout:
        while chunk := proc.stdout.read(188 * 174):
            if not branch.offer(chunk):
                proc.kill()
                break
    proc.wait()
    branch.finish()


class Metrics:
    def __init__(self):
        self.frames = self.size = self.ticks = self.max_ticks = 0
        self.pts_error = self.frame_utc_error = self.utc_error = self.rss = self.depth = 0
        self.first = None

    def collect(self, branch, started):
        if self.first is None and (branch.directory / "index.m3u8").exists():
            self.first = (CLOCK() - started) * 1000
        self.depth = max(self.depth, branch.input.qsize())
        try:
            stat = Path(f"/proc/{branch.process.pid}/statm").read_text().split()
            self.rss = max(self.rss, int(stat[1]) * os.sysconf("SC_PAGE_SIZE"))
        except (OSError, IndexError):
            pass
        while item := branch.dvr.poll():
            header, raw, data = item
            meta = json.loads(raw)
            lo, hi = meta["original_ticks"]
            check_span(lo, hi)
            self.max_ticks = max(self.max_ticks, hi - lo)
            self.ticks += hi - lo
            self.size += len(data)
            ep = branch.epoch
            for index, pts, proxy in meta["frames"]:
                if index != self.frames * branch.step:
                    raise ValueError("noncontiguous source index")
                expected = ep.start_original_pts + math.floor(index * 90000 / Fraction(ep.fps) + Fraction(1, 2))
                self.pts_error = max(self.pts_error, abs(expected - pts),
                                     abs(proxy - meta["mux_offset_ticks"] - expected))
                reference = ANCHOR + timedelta(
                    microseconds=round(Fraction((expected - ep.original_pts) * 100, 9)))
                delta = datetime.fromisoformat(ep.utc(pts)) - reference
                self.frame_utc_error = max(self.frame_utc_error, abs(delta // timedelta(microseconds=1)))
                if pts == lo:
                    delta = datetime.fromisoformat(meta["program_date_time"]) - reference
                    self.utc_error = max(self.utc_error, abs(delta // timedelta(microseconds=1)))
                self.frames += 1
            # In-memory receipt only. No storage or durability claim.
            if not branch.dvr.ack(dict(header, type="ack", status="stored")):
                raise ValueError("mock receipt rejected")


def channel(root, cfg, number, generation):
    with tempfile.TemporaryDirectory(dir=root) as live:
        return measure(root, live, cfg, number, generation)


def measure(root, live, cfg, number, generation):
    fps = Fraction(cfg["fps"])
    frames = round(cfg["seconds"] * fps)
    start = 90000 + generation * round(frames * 90000 / fps)
    ep = RecorderEpoch(f"bench-{number}", ANCHOR, generation, 90000, 0,
                       cfg["fps"], 0, generation, start)
    profile = Instrumented(**cfg["profile"])
    metrics = Metrics()
    started = CLOCK()
    branch = Measured(live, ep, profile, record=True)
    proc = None
    try:
        cmd = source(root / "source.ts", fps, frames, start, cfg["speed"])
        proc = sp.Popen(cmd, stdout=sp.PIPE)
        worker = threading.Thread(target=feed, args=(proc, branch))
        worker.start()
        deadline = started + frames / fps / cfg["speed"] + 45
        while worker.is_alive():
            metrics.collect(branch, started)
            if CLOCK() > deadline:
                raise TimeoutError("channel watchdog")
            worker.join(.02)
        metrics.collect(branch, started)
    finally:
        if proc and proc.poll() is None:
            proc.kill()
            proc.wait()
        if not branch.done.is_set():
            branch.process.kill()
            branch.done.wait(10)
    wall = CLOCK() - started
    expected = math.ceil(frames / branch.step)
    trace = branch.trace
    missing = expected - metrics.frames
    failure = branch.failure or ("source_exit" if proc.returncode else None)
    if not failure and (missing or metrics.pts_error or metrics.utc_error or metrics.frame_utc_error
                        or metrics.first is None or branch.dvr.dropped):
        failure = "measurement_mismatch"
    media = metrics.ticks / 90000
    return dict(channel=number, generation=generation, start_pts=start,
                failure=failure, errors=trace.errors if failure else [],
                delivery_speed=media / wall, wall_s=wall, cpu_s=trace.cpu,
                cpu_pct=100 * trace.cpu / wall if trace.cpu is not None else None,
                peak_rss_bytes=metrics.rss or None, max_input_depth=metrics.depth,
                media_s=media, ts_kbps=metrics.size * .008 / media if media else None,
                fps_wall=metrics.frames / wall, frames=metrics.frames,
                expected=expected, dropped=max(0, missing), extra=max(0, -missing),
                latency_samples=trace.count, encode_mean_ms=trace.total / trace.count if trace.count else None,
                encode_peak_ms=trace.peak if trace.count else None,
                first_live_ms=metrics.first, max_segment_ticks=metrics.max_ticks,
                max_pts_error_ticks=metrics.pts_error if metrics.frames else None,
                max_frame_utc_error_us=metrics.frame_utc_error if metrics.frames else None,
                max_pdt_error_us=metrics.utc_error if metrics.frames else None,
                mock_acks=branch.dvr.confirmed, missed_pairs=branch.dvr.dropped)


def gpu_sample():
    query = "memory.used,utilization.encoder,utilization.decoder"
    try:
        row = sp.check_output(["nvidia-smi", "-i", "0", "--query-gpu=" + query,
                               "--format=csv,noheader,nounits"], text=True, timeout=3,
                              stderr=sp.DEVNULL)
        values = [int(x) if x.strip().isdigit() else None for x in row.strip().split(",")]
        if len(values) == 3:
            return values
    except (OSError, sp.SubprocessError):
        pass
    return [None] * 3


def run_case(cfg):
    result = dict(version="1.0", config=cfg, generations=[], status="ok")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        fixture(root / "source.ts", cfg["codec"], cfg["fps"], cfg["size"])
        count = cfg["channels"]
        with ProcessPoolExecutor(count, mp_context=multiprocessing.get_context("spawn")) as pool:
            for gen in range(cfg["restarts"] + 1):
                started = CLOCK()
                futures = [pool.submit(channel, root, cfg, i, gen) for i in range(count)]
                peaks = [None] * 3
                while not all(f.done() for f in futures):
                    if cfg["profile"]["backend"] == "nvenc":
                        for i, value in enumerate(gpu_sample()):
                            if value is not None:
                                peaks[i] = max(peaks[i] or 0, value)
                    time.sleep(.2)
                wall = CLOCK() - started
                rows = [f.result() for f in futures]
                cpu = [r["cpu_s"] for r in rows]
                rss = [r["peak_rss_bytes"] for r in rows]
                result["generations"].append(dict(
                    wall_s=wall, channels=rows,
                    cpu_pct=None if None in cpu else sum(cpu) * 100 / wall,
                    sum_peak_rss_bytes=None if None in rss else sum(rss),
                    peak_vram_mib=peaks[0], peak_enc_pct=peaks[1], peak_dec_pct=peaks[2]))
                if any(r["failure"] for r in rows):
                    result["status"] = "failed"
    return result


def cases(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--backend", required=True, choices=["cpu", "nvenc"])
    p.add_argument("--allow-gpu", action="store_true")
    p.add_argument("--nvdec", action="store_true")
    p.add_argument("--channels", nargs="+", type=int, choices=[1, 2, 5, 10], default=[1])
    p.add_argument("--fps", nargs="+", choices=RATES, default=["25/1"])
    p.add_argument("--policy", nargs="+", choices=["source", "half"], default=["source"])
    p.add_argument("--codec", nargs="+", choices=["h264", "hevc"], default=["h264"])
    p.add_argument("--size", default="1280x720")
    p.add_argument("--height", type=int, default=360)
    p.add_argument("--kbps", type=int, default=1000)
    p.add_argument("--gop", type=int, default=50)
    p.add_argument("--seconds", type=int, default=10)
    p.add_argument("--restarts", type=int, default=0)
    p.add_argument("--speed", type=float, default=1)
    args = p.parse_args(argv)
    if (args.backend == "nvenc") != args.allow_gpu or (args.nvdec and not args.allow_gpu):
        p.error("GPU requires both --backend nvenc and --allow-gpu")
    if not (1 <= args.seconds <= 86400 and 0 <= args.restarts <= 100 and .5 <= args.speed <= 100):
        p.error("invalid duration, restart count or speed")
    if not re.fullmatch(r"[1-9]\d{1,3}x[1-9]\d{1,3}", args.size):
        p.error("expected WIDTHxHEIGHT")
    for count, fps, policy, codec in product(args.channels, args.fps, args.policy, args.codec):
        profile = Profile(height=args.height, kbps=args.kbps, gop=args.gop, fps=policy,
                          audio="none", backend=args.backend, nvdec=args.nvdec)
        segment_target(profile.gop, 2 if policy == "half" else 1, fps)
        yield dict(channels=count, fps=fps, codec=codec, profile=vars(profile),
                   size=args.size, seconds=args.seconds, restarts=args.restarts, speed=args.speed)


def main():
    matrix = list(cases())
    version = sp.check_output(["ffmpeg", "-version"], text=True).splitlines()[0]
    failed = False
    for cfg in matrix:
        try:
            result = run_case(cfg)
        except (OSError, sp.SubprocessError, RuntimeError, ValueError, TimeoutError) as exc:
            result = dict(version="1.0", config=cfg, status="error", error=str(exc), generations=[])
        failed |= result["status"] != "ok"
        print(json.dumps(dict(result, ffmpeg=version), allow_nan=False), flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
