"""One disposable, nonblocking MPEG-TS subscriber per continuity epoch."""
from pathlib import Path
from queue import Queue, Empty, Full
import re
import subprocess
from threading import BoundedSemaphore, Event, Thread
import time

from .profile import Profile
from .contract import identity, lift, segment_target, start_message
from .delivery import Outbox, canonical
from .timeline import RecorderEpoch

_slots = BoundedSemaphore(2)


class Branch:
    """Start off the ingest thread. Only offer() belongs on the input path."""

    def __init__(self, root, epoch, profile=Profile(), record=False, *, outbox=None):
        self.epoch = epoch
        self.directory = Path(root) / epoch.session / str(epoch.discontinuity)
        self.input = Queue(128)
        self.frames = Queue(4096)
        self.integrated = isinstance(epoch, RecorderEpoch)
        if self.integrated:
            self.opening = start_message(epoch, profile)
            self.dvr = (outbox or Outbox(epoch)) if record else None
            if self.dvr and self.dvr.key != identity(epoch):
                raise ValueError("wrong outbox generation")
        else:
            self.dvr = Queue(3) if record else None
        self.missed = 0
        self.failure = None
        self.done = Event()
        self.step = 2 if profile.fps == "half" else 1
        self.target = segment_target(profile.gop, self.step, epoch.fps)
        if not _slots.acquire(False):
            raise RuntimeError("proxy slots exhausted")
        try:
            self.backend = profile.backend if self.integrated else profile.resolve()
            self.directory.mkdir(parents=True, exist_ok=False)
            self.process = subprocess.Popen(profile.command(self.backend), cwd=self.directory,
                                            stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        except Exception:
            _slots.release()
            raise
        self.started = time.monotonic()
        self.last_segment = None
        self.window = []
        self.previous_manifest = None
        self.offset = None
        self.reader = Thread(target=self._read)
        self.writer = Thread(target=self._write)
        try:
            self.reader.start()
            self.writer.start()
            Thread(target=self._monitor).start()
        except Exception:
            self.process.kill()
            self.process.wait()
            for thread in (self.reader, self.writer):
                if thread.is_alive():
                    thread.join()
            self.process.stdin.close()
            self.process.stderr.close()
            _slots.release()
            raise

    def offer(self, data):
        """Accept immutable chunks up to 64 KiB. Overflow invalidates continuity."""
        if self.done.is_set() or self.failure:
            return False
        try:
            if not isinstance(data, bytes) or not 0 < len(data) <= 65536:
                raise ValueError
            self.input.put_nowait(data)
            return True
        except (Full, ValueError):
            self.failure = "input_overflow_or_invalid_chunk"
            return False

    def finish(self):
        """Drain a finite source on the control thread."""
        while not self.done.is_set():
            try:
                self.input.put(None, timeout=.1)
                break
            except Full:
                continue
        self.done.wait()
        return self.status()

    def status(self):
        """Observed process state and handoff health."""
        state = dict(backend=self.backend, pid=self.process.pid, exit=self.process.poll(),
                    failure=self.failure, depth=self.input.qsize(), dvr_missed=self.missed,
                    sequence=self.last_segment, done=self.done.is_set())

        if isinstance(self.dvr, Outbox):
            state.update(self.dvr.summary())
        return state

    def _write(self):
        try:
            with self.process.stdin as pipe:
                while self.process.poll() is None:
                    try:
                        chunk = self.input.get(timeout=.1)
                    except Empty:
                        continue
                    if chunk is None:
                        return
                    pipe.write(chunk)
        except OSError:
            self.failure = self.failure or "broken_pipe"

    def _read(self):
        try:
            self._read_clock()
        except (ValueError, OverflowError):
            self.failure = "invalid_clock"

    def _read_clock(self):
        previous = None
        expected_index = 0
        with self.process.stderr as log:
            for line in log:
                match = re.search(rb"Parsed_showinfo_.*? n:\s*(\d+)\s+pts:\s*(-?\d+)", line)
                if not match:
                    continue
                index, pts = map(int, match.groups())
                if index != expected_index:
                    self.failure = "discontinuity"
                    return
                expected_index += 1
                if previous is None:
                    start = self.epoch.start_original_pts if self.integrated else self.epoch.original_pts
                    pts = lift(pts, start)
                    if self.integrated and pts != start:
                        self.failure = "start_pts_mismatch"
                        return
                else:
                    pts = lift(pts, previous)
                if previous is not None and (pts <= previous or pts - previous > 90000):
                    self.failure = "discontinuity"
                    return
                previous = pts
                if index % self.step == 0:
                    try:
                        self.frames.put_nowait((index, pts))
                    except Full:
                        self.failure = "timeline_overflow"
                        return

    def _monitor(self):
        try:
            while not self.failure:
                code = self.process.poll()
                if code is not None:
                    self.reader.join()
                    if code:
                        self.failure = self.failure or "encoder_exit"
                        break
                self._publish()
                if code is not None:
                    if not self.frames.empty() or not self.window:
                        self.failure = self.failure or "incomplete_output"
                    break
                if time.monotonic() - self.started > 30:
                    self.failure = "stalled"
                    break
                time.sleep(.05)
        except Exception as exc:
            self.failure = "publish_" + type(exc).__name__
        finally:
            self.process.kill()
            self.process.wait()
            self.writer.join()
            self.reader.join()
            _slots.release()
            self.done.set()

    def _publish(self):
        manifest = self.directory / "private.m3u8"
        if not manifest.exists():
            return
        raw = manifest.read_text()
        if raw == self.previous_manifest:
            return
        self.previous_manifest = raw
        for _, name in re.findall(r"#EXTINF:([\d.]+),\n(\d+\.ts)", raw):
            path = self.directory / name
            seq = int(path.stem)
            expected = 0 if self.last_segment is None else self.last_segment + 1
            if seq < expected:
                continue
            if seq != expected or path.stat().st_size > 16 * 1024**2:
                raise ValueError("missing or oversized segment")
            meta = self.epoch.measure(path, self.frames, self.step, self.offset)
            self.offset = meta["mux_offset_ticks"]
            if meta["original_ticks"][1] - meta["original_ticks"][0] > self.target * 90000:
                raise ValueError("segment exceeds fixed HLS target")
            duration = f'{meta["duration"]:.6f}'
            if self.integrated:
                meta["backend"] = self.backend
                meta["utc_anchor_us"] = self.opening["utc_anchor_us"]
            raw_map = canonical(meta)
            path.with_suffix(".json").write_bytes(raw_map)
            if isinstance(self.dvr, Outbox):
                self.dvr.publish(meta, raw_map, path.read_bytes())
            elif self.dvr is not None:
                try:
                    self.dvr.put_nowait((meta, path.read_bytes()))
                except Full:
                    self.missed += 1
            self.last_segment = seq
            self.window.append((name, duration, meta["program_date_time"]))
            if len(self.window) > 5:
                old, _, _ = self.window.pop(0)
                (self.directory / old).with_suffix(".json").unlink(missing_ok=True)
            self.started = time.monotonic()
        if not self.window:
            return
        target = f"#EXT-X-TARGETDURATION:{self.target}"
        first = int(Path(self.window[0][0]).stem)
        lines = ["#EXTM3U", "#EXT-X-VERSION:6", "#EXT-X-INDEPENDENT-SEGMENTS", target,
                 f"#EXT-X-MEDIA-SEQUENCE:{first}",
                 f"#EXT-X-DISCONTINUITY-SEQUENCE:{self.epoch.discontinuity + bool(first)}"]
        if not first:
            lines.append("#EXT-X-DISCONTINUITY")
        for name, duration, utc in self.window:
            lines.extend([f"#EXT-X-PROGRAM-DATE-TIME:{utc}", f"#EXTINF:{duration},", name])
        if "#EXT-X-ENDLIST" in raw:
            lines.append("#EXT-X-ENDLIST")
        temp = self.directory / "index.tmp"
        temp.write_text("\n".join(lines) + "\n")
        temp.replace(self.directory / "index.m3u8")
