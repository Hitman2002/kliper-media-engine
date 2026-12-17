"""Turn one channel's received stream into the segments of one session.

A timeline is a run of media with continuous timestamps. Its UTC anchor is the
gateway receive time of its first keyframe, paired with that frame's PTS. Any
loss, source change, timestamp jump or restart ends the timeline, so a gap is
always visible as a new timeline and an EXT-X-DISCONTINUITY.
"""

from fractions import Fraction
import hashlib
import logging
import math
import os
import sqlite3

from . import mpegts
from .catalog import now_us
from .storage import publish, write_atomic
from .playlist import render

log = logging.getLogger("kliper.dvr")

CLOCK = 90000
WRAP = 1 << 33
MAX_FORWARD_JUMP = 10 * CLOCK
MAX_BACKWARD_JUMP = CLOCK
RETRY_AFTER_ERROR_US = 1_000_000
SPACE_CHECK_BYTES = 1 << 20


def unwrap(previous: int, raw: int) -> int:
    """Continue an unwrapped 90 kHz time with the next 33-bit value."""
    delta = (raw - previous) % WRAP
    return previous + (delta - WRAP if delta >= WRAP // 2 else delta)


class Segment:
    def __init__(self, seq, path, partial, pts, dts, utc_us, ingest_us, independent):
        self.seq, self.path, self.partial = seq, path, partial
        self.pts, self.dts = pts, dts
        self.utc_us, self.ingest_us = utc_us, ingest_us
        self.independent = independent
        self.handle = open(partial, "xb", buffering=1 << 16)
        self.digest = hashlib.sha256()
        self.bytes = 0
        self.frames = 0  # video access units

    def write(self, data: bytes):
        self.handle.write(data)
        self.digest.update(data)
        self.bytes += len(data)


class SessionWriter:
    """Writes one session. Its directory and catalog rows belong to it alone."""

    def __init__(self, catalog, storage, settings, session: dict):
        self.catalog, self.storage, self.settings = catalog, storage, settings
        self.id = session["id"]
        self.directory = storage.session_directory(self.id)
        self.directory.mkdir(exist_ok=True, mode=0o700)
        self.target = session["target_duration"]
        self.health = session["health"]
        previous = catalog.segments(self.id)
        self.next_seq = previous[-1]["seq"] + 1 if previous else 0
        self.used = 0  # all sessions, refreshed at every segment start
        self.end_us = (
            previous[-1]["utc_us"] + int(previous[-1]["duration"] * 1e6)
            if previous
            else 0
        )
        timelines = catalog.timelines(self.id)
        self.timeline = timelines[-1]["timeline"] if timelines else -1
        self.anchor = None  # (utc_us, unwrapped pts) of the current timeline
        self.segment = None
        self.pending_breaks = set()  # why the next segment does not follow
        self.last_dts = None
        self.max_dts = None
        self.frame = CLOCK // 25
        self.retry_after_us = 0
        self.unchecked = 0
        self.discarded_bytes = 0
        self._set_aside_leftovers()
        if previous:
            self.break_timeline("recorder_restart")

    def _set_aside_leftovers(self):
        """Files without a catalog row are unfinished. Keep them, never reuse them."""
        known = {segment["name"] for segment in self.catalog.segments(self.id)}
        for path in sorted(self.directory.iterdir()):
            unfinished = path.name.endswith(".partial") or (
                path.name.startswith("seg_")
                and path.suffix == ".ts"
                and path.name not in known
            )
            if unfinished:
                number = 0
                while (self.directory / f"orphan{number}_{path.name}").exists():
                    number += 1
                os.rename(path, self.directory / f"orphan{number}_{path.name}")

    def set_health(self, health: str):
        if health != self.health:
            self.health = health
            self.catalog.db.execute(
                "UPDATE sessions SET health=? WHERE id=?", (health, self.id)
            )

    def break_timeline(self, reason: str):
        """Publish what is complete and remember why the next segment does not follow."""
        self.close_segment()
        self.anchor = None
        self.last_dts = self.max_dts = None
        if self.next_seq and reason not in self.pending_breaks:
            self.pending_breaks.add(reason)
            self.catalog.db.execute(
                "INSERT INTO events (session_id,next_seq,reason,at_us) VALUES (?,?,?,?)",
                (self.id, self.next_seq, reason, now_us()),
            )

    def _fail(self, health: str):
        """Storage refused media. The unfinished file is kept aside for inspection."""
        segment, self.segment = self.segment, None
        if segment:
            try:
                segment.handle.close()
            except OSError:
                pass
        self.retry_after_us = now_us() + RETRY_AFTER_ERROR_US
        log.warning("session %s: %s", self.id, health)
        try:
            self.set_health(health)
            self.break_timeline(health)
            self._set_aside_leftovers()
        except (OSError, sqlite3.Error):
            log.warning("session %s: failure not fully recorded", self.id)

    def packet(self, packet: bytes, program, received_us: int):
        """Add one packet; segments begin on video keyframes."""
        video = mpegts.pid_of(packet) == program.video_pid
        if video and mpegts.payload_start(packet):
            self._video_unit(packet, program, received_us)
        if not self.segment:
            self.discarded_bytes += len(packet)
            return
        if video and mpegts.payload_start(packet):
            self.segment.frames += 1
        if program.is_table(mpegts.pid_of(packet)):
            packet = program.renumber(packet)
        try:
            self.segment.write(packet)
            self.unchecked += len(packet)
            if self.unchecked >= SPACE_CHECK_BYTES:
                self.unchecked = 0
                refusal = self.storage.refusal(self.used + self.segment.bytes)
                if refusal:
                    self._fail(refusal)
        except OSError:
            self._fail("write_error")

    def _video_unit(self, packet, program, received_us):
        times = mpegts.pes_times(packet)
        if not times:
            return
        raw_pts, raw_dts = times
        if self.last_dts is None:
            dts = raw_dts
        else:
            dts = unwrap(self.last_dts, raw_dts)
            step = dts - self.last_dts
            if step < -MAX_BACKWARD_JUMP or step > MAX_FORWARD_JUMP:
                self.break_timeline("timestamp_jump")
                dts = raw_dts
            elif 0 < step < CLOCK:
                self.frame = step
        pts = unwrap(dts, raw_pts)
        self.last_dts = dts
        self.max_dts = dts if self.max_dts is None else max(self.max_dts, dts)
        keyframe = mpegts.is_keyframe(packet, program.video_codec)
        if self.segment:
            elapsed = (dts - self.segment.dts) / CLOCK
            # EXTINF rounded to an integer must never exceed TARGETDURATION.
            limit = (
                self.target + 0.45 if self.target else self.settings.max_segment_seconds
            )
            forced = elapsed + self.frame / CLOCK > limit
            if not forced and not (
                keyframe and elapsed >= self.settings.segment_seconds - 0.05
            ):
                return
            self.close_segment(next_dts=dts)
            if now_us() >= self.retry_after_us:
                self._open(program, pts, dts, received_us, keyframe)
        elif keyframe and now_us() >= self.retry_after_us:
            self._open(program, pts, dts, received_us, True)

    def _open(self, program, pts, dts, received_us, independent):
        self.used = self.catalog.used_bytes()
        refusal = self.storage.refusal(self.used)
        if refusal:
            self._fail(refusal)
            return
        if self.anchor is None:
            # Never earlier than what the session already covers.
            self.anchor = (max(received_us, self.end_us), pts)
        utc_us = self.anchor[0] + (pts - self.anchor[1]) * 1_000_000 // CLOCK
        name = f"seg_{self.next_seq:08d}.ts"
        try:
            self.segment = Segment(
                self.next_seq,
                self.directory / name,
                self.directory / f".{name}.partial",
                pts,
                dts,
                utc_us,
                received_us,
                independent,
            )
            self.segment.write(program.tables())
        except OSError:
            self._fail("write_error")

    def close_segment(self, next_dts=None):
        """Make the current segment durable, then list it."""
        segment, self.segment = self.segment, None
        if not segment:
            return
        end = next_dts if next_dts is not None else self.max_dts + self.frame
        duration = round(max(end - segment.dts, self.frame) / CLOCK, 3)
        try:
            segment.handle.flush()
            os.fsync(segment.handle.fileno())
            segment.handle.close()
            publish(segment.partial, segment.path)
        except OSError:
            self.segment = segment
            self._fail("write_error")
            return
        discontinuity = bool(self.pending_breaks)
        target = self.target or max(
            math.floor(duration + 0.5), math.floor(self.settings.segment_seconds + 0.5)
        )
        timeline = self.timeline + (discontinuity or self.timeline < 0)
        rate = Fraction(segment.frames * CLOCK, max(end - segment.dts, self.frame))
        rate = rate.limit_denominator(1001)
        try:
            with self.catalog.transaction():
                if timeline != self.timeline:
                    self.catalog.db.execute(
                        "INSERT INTO timelines VALUES (?,?,?,?,?)",
                        (
                            self.id,
                            timeline,
                            *self.anchor,
                            f"{rate.numerator}/{rate.denominator}",
                        ),
                    )
                self.catalog.db.execute(
                    "INSERT INTO segments VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        self.id,
                        segment.seq,
                        timeline,
                        segment.path.name,
                        segment.bytes,
                        segment.digest.hexdigest(),
                        duration,
                        segment.pts,
                        segment.dts,
                        segment.utc_us,
                        segment.ingest_us,
                        discontinuity,
                        segment.independent,
                    ),
                )
                self.catalog.db.execute(
                    "UPDATE sessions SET bytes=bytes+?, target_duration=?, "
                    "started_us=COALESCE(started_us,?), "
                    "state=CASE state WHEN 'waiting_signal' THEN 'recording' ELSE state END "
                    "WHERE id=?",
                    (segment.bytes, target, segment.utc_us, self.id),
                )
        except sqlite3.Error:
            self._fail("catalog_error")
            return
        self.timeline, self.target = timeline, target
        self.pending_breaks.clear()
        self.next_seq += 1
        self.end_us = segment.utc_us + int(duration * 1e6)
        self.set_health("ok")
        self.write_playlist()

    def write_playlist(self):
        """Keep a copy next to the segments, for archive and offline use."""
        session = self.catalog.session(self.id)
        if not session["target_duration"]:
            return
        try:
            write_atomic(
                self.directory / "index.m3u8",
                render(session, self.catalog.segments(self.id)),
            )
        except OSError:
            log.warning("session %s: playlist copy not written", self.id)

    def finalize(self):
        """Publish the last segment and end the session."""
        self.close_segment()
        state = "completed" if self.next_seq else "failed"
        with self.catalog.transaction():
            self.catalog.db.execute(
                "UPDATE sessions SET state=?, ended_us=?, error=? WHERE id=?",
                (
                    state,
                    now_us(),
                    None if self.next_seq else "no_media_recorded",
                    self.id,
                ),
            )
            self.catalog.finish_operations(self.id, "start")
            self.catalog.finish_operations(self.id, "stop")
        self.write_playlist()
