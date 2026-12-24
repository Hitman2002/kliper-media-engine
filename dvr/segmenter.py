"""Turn one channel's received stream into the segments of one session.

A timeline (the proxy contract's epoch) is a run of media with continuous
timestamps. Its UTC anchor is the gateway receive time of its first keyframe,
paired with that frame's PTS, and is stored when that frame arrives, not when
the segment closes. Any loss, source change, timestamp jump or restart ends the
timeline, so a gap is always visible as a new timeline and an
EXT-X-DISCONTINUITY. Timeline numbers are never reused.

An optional observer (the future proxy branch) sees the same packets in the same
time domain: ``epoch(dict)``, then ``data(bytes)`` chunks, then ``end(number)``.
It must not block; if it raises, it is dropped and recording continues.
"""

from fractions import Fraction
import hashlib
import logging
import math
import os
import sqlite3

from . import failpoint, feed_journal, mpegts
from .catalog import now_us
from .storage import publish, write_atomic
from .playlist import render

log = logging.getLogger("kliper.dvr")

CLOCK = 90000
WRAP = 1 << 33
MAX_FORWARD_JUMP = 10 * CLOCK
MAX_BACKWARD_JUMP = CLOCK
RETRY_AFTER_ERROR_US = 1_000_000
STOP_IDLE_US = 250_000  # no packet for this long (or 3 frames): the signal is gone, a Stop stops waiting
SPACE_CHECK_BYTES = 1 << 20
TAP_CHUNK_BYTES = 188 * 174  # whole packets, half of the proxy's chunk limit
FPS_SAMPLES = 8
# Before the frame rate is known nothing can be handed to the observer. The
# buffer for it is bounded; past the bound the observer is isolated, not the
# recording.
PRE_ANNOUNCE_BYTES = 4 << 20
PRE_ANNOUNCE_US = 20_000_000
FEED_CLOSE_SECONDS = 2.0  # one deadline for the whole of stop() on the feed
STANDARD_RATES = [
    Fraction(value)
    for value in (
        "24000/1001",
        "24",
        "25",
        "30000/1001",
        "30",
        "50",
        "60000/1001",
        "60",
    )
]


def frame_rate(steps: list) -> str:
    """Rate from a few DTS steps of 90 kHz, snapped to a broadcast rate."""
    if steps:
        rate = Fraction(CLOCK * len(steps), sum(steps))
    else:
        rate = Fraction(25)
    nearest = min(STANDARD_RATES, key=lambda standard: abs(standard - rate))
    rate = nearest if abs(nearest - rate) <= nearest / 2000 else rate
    rate = rate.limit_denominator(1001)
    return f"{rate.numerator}/{rate.denominator}"


def unwrap(previous: int, raw: int) -> int:
    """Continue an unwrapped 90 kHz time with the next 33-bit value."""
    delta = (raw - previous) % WRAP
    return previous + (delta - WRAP if delta >= WRAP // 2 else delta)


class Segment:
    def __init__(
        self,
        seq,
        path,
        partial,
        pts,
        dts,
        utc_us,
        ingest_us,
        independent,
        padding_broken=False,
    ):
        self.seq, self.path, self.partial = seq, path, partial
        self.padding_broken = padding_broken
        self.pts, self.dts = pts, dts
        self.utc_us, self.ingest_us = utc_us, ingest_us
        self.independent = independent
        self.handle = open(partial, "xb", buffering=1 << 16)
        self.digest = hashlib.sha256()
        self.bytes = 0
        # PES packets in flight: pid -> [declared size or 0, bytes received, ended by stuffing].
        self.open_pes = {}
        # (offset, dts) of the start of the latest video unit: where a dropped last unit ended the video.
        self.unit_start = None
        self.video_pid = None

    def write(self, data: bytes):
        self.handle.write(data)
        self.digest.update(data)
        self.bytes += len(data)

    def follow(self, pid: int, packet: bytes):
        """Track the PES packet that ``packet`` belongs to.

        A PES packet is known to be whole when its declared length has arrived, or, if it declares
        none (video), when its last TS packet is a stuffing-only packet: a muxer pads only the
        packet that ends a PES. That is evidence, not a proof, so it is checked as the stream goes:
        a stuffed packet that is followed by more of the same PES sets ``padding_broken`` and the
        evidence is not used again for the session. Tested with the ffmpeg mpegts muxer, H.264 and
        AAC only (docs/dvr-tail-1.md)."""
        control = packet[3] >> 4 & 3
        if control == 1:
            start, stuffed = 4, False
        elif control == 3:
            start = 5 + packet[4]
            # an adaptation field that is only stuffing: no flag set (no PCR, no random access
            # indicator, no private data), as muxers write it to end a PES packet
            stuffed = packet[5] == 0 if packet[4] else True
        else:
            return
        if start >= 188:
            return
        stuffed = stuffed and start > 4
        if packet[1] & 0x40:
            body = packet[start:]
            if len(body) >= 6 and body[:3] == b"\x00\x00\x01":
                declared = body[4] << 8 | body[5]
                # size 0: no declared length, so only the stuffing evidence can end it
                self.open_pes[pid] = [
                    declared + 6 if declared else 0,
                    len(body),
                    stuffed,
                    self.bytes - 188,  # where this PES packet starts in the segment
                ]
            else:
                self.open_pes.pop(pid, None)  # not a PES start: nothing to prove
        elif pid in self.open_pes:
            entry = self.open_pes[pid]
            if entry[2]:
                self.padding_broken = True  # a stuffed packet in the middle of a PES
            entry[1] += 188 - start
            entry[2] = stuffed

    def pes_whole(self, ignore=None) -> bool:
        """Every tracked PES packet (except PID ``ignore``) is whole: its declared length has
        arrived, or it ended on a stuffing-only packet while that evidence has held."""
        return not self.unfinished(ignore)

    def unfinished(self, ignore=None) -> dict:
        """{pid: offset where its last PES packet starts} for every PES packet that is not whole."""
        return {
            pid: entry[3]
            for pid, entry in self.open_pes.items()
            if pid != ignore
            and not (
                entry[1] >= entry[0]
                if entry[0]
                else entry[2] and not self.padding_broken
            )
        }


class SessionWriter:
    """Writes one session. Its directory and catalog rows belong to it alone."""

    def __init__(self, catalog, storage, settings, session: dict, observer=None):
        self.catalog, self.storage, self.settings = catalog, storage, settings
        self.observer = None  # set by _switch, only when the feed journal is active
        self.tapping = False  # packets are collected for it
        self.attach_pending = False  # observer joins at the next keyframe
        # The feed journal (docs/adapter1-corrected-design.md): None until an
        # observer asks for it; phases off -> opening -> active -> closed|refused.
        self.feed = None
        self.feed_phase = "off"
        self.feed_expected = session.get("feed_expected")  # NULL: legacy session
        self.feed_close_seconds = getattr(
            settings, "feed_close_seconds", FEED_CLOSE_SECONDS
        )
        self.unit = (0, False)  # (unwrapped PTS, keyframe) of the last video unit
        self.tap = bytearray()
        # PTS cover of the bytes not yet handed over: the MINIMUM and MAXIMUM PTS of
        # every access unit that contributed to ``tap`` (decode order is not PTS
        # order with B-frames). Four numbers, whatever the block's length.
        self.tap_from = None  # lowest PTS in the buffer (None: buffer is empty)
        self.tap_high = None  # highest PTS in the buffer
        self.tap_exact = True  # False: a unit of the buffer had no readable PTS
        self.unit_known = False  # the last video unit carried a PTS
        self.tap_since = 0
        self.handover = None  # (observer,) waiting for a frame boundary
        self.steps = []  # first DTS steps of the current timeline
        self.fps = None  # set when the current epoch has been announced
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
        self.padding_broken = (
            False  # stuffing evidence of a whole PES failed (Segment.follow)
        )
        self.stopping_since = None  # a Stop is waiting for the unit in flight to end
        self.stop_boundary = (
            False  # the segment ended on a whole boundary; nothing more is kept
        )
        self._set_aside_leftovers()
        if previous:
            self.break_timeline("recorder_restart")
        if observer is not None:
            self._switch(observer)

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
        self.close_segment(seal=True)
        self._end_epoch()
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
        if (
            self.stop_boundary
        ):  # the Stop's boundary is reached: later packets are not kept
            self.discarded_bytes += len(packet)
            return
        if self.feed_phase == "opening":
            self.feed_advance()  # S5-S7; never waits
        video = mpegts.pid_of(packet) == program.video_pid
        if video and mpegts.payload_start(packet):
            if self.handover:  # the frame boundary: whole access units are behind
                self._handover()
            self._video_unit(packet, program, received_us)
            if self.attach_pending:
                self._try_attach(program)
        if not self.segment:
            self.discarded_bytes += len(packet)
            return
        if program.is_table(mpegts.pid_of(packet)):
            packet = program.renumber(packet)
        try:
            self.segment.write(packet)
            number = mpegts.pid_of(packet)
            if number in program.streams:
                self.segment.follow(number, packet)
            if self.tapping:
                self._tap(packet)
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
            # A unit whose PTS cannot be read: what is buffered (and what follows
            # until the next unit) has no provable PTS cover.
            self.unit_known = False
            if self.tap:
                self.tap_exact = False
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
                if self.anchor and not self.fps:
                    self.steps.append(step)
                    if len(self.steps) >= FPS_SAMPLES:
                        self._announce()
        pts = unwrap(dts, raw_pts)
        self.last_dts = dts
        self.max_dts = dts if self.max_dts is None else max(self.max_dts, dts)
        keyframe = mpegts.is_keyframe(packet, program.video_codec)
        self.unit = (pts, keyframe)
        self.unit_known = True
        if self.tap and self.tap_from is not None:
            self.tap_from = min(self.tap_from, pts)
            self.tap_high = max(self.tap_high, pts)
        if self.segment:
            self.segment.unit_start = (self.segment.bytes, dts)
            if self.segment.pes_whole(ignore=program.video_pid):
                # Everything before this unit is whole PES packets (the unit before it is
                # closed by this one); a Stop may end the segment exactly here.
                if self.stopping_since is not None:
                    # The Stop waited for this: the unit in flight is complete, this one is not kept.
                    self.close_segment(next_dts=dts)
                    self.stop_boundary = True
                    return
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
            anchor = (max(received_us, self.end_us), pts)
            try:
                self.catalog.db.execute(
                    "INSERT INTO timelines VALUES (?,?,?,?,'')",
                    (self.id, self.timeline + 1, *anchor),
                )
            except sqlite3.Error:
                self._fail("catalog_error")
                return
            self.timeline += 1
            self.anchor, self.steps = anchor, []
            if self.attach_pending and self.feed_phase == "active":
                # a new timeline: the normal start applies (never before the gate)
                self.attach_pending, self.tapping = False, True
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
                self.padding_broken,
            )
            self.segment.video_pid = program.video_pid
            tables = program.tables()
            self.segment.write(tables)
            if self.tapping:
                self._tap(tables)
        except OSError:
            self._fail("write_error")

    def _announce(self):
        """The epoch is known: store its frame rate and give it to the observer."""
        self.fps = frame_rate(self.steps)
        try:
            self.catalog.db.execute(
                "UPDATE timelines SET fps=? WHERE session_id=? AND timeline=?",
                (self.fps, self.id, self.timeline),
            )
        except sqlite3.Error:
            log.warning("session %s: frame rate not stored", self.id)
        if self.observer and not self.attach_pending:
            self._epoch_message(self.anchor[1])
            self.flush_tap()

    def _epoch_message(self, start_pts: int):
        """The reference every proxy generation of this timeline is built on.

        ``original_pts``, ``elapsed_us`` and ``utc_anchor_us`` are the timeline's
        unchanged anchor pair, ``start_original_pts`` the unwrapped PTS of the
        first keyframe handed over. All PTS are the recorder's unwrapped values.
        """
        first = self.catalog.timelines(self.id)[0]["anchor_utc_us"]
        self._observe(
            "epoch",
            {
                "contract_version": "2.0",
                "session": self.id,
                "utc_anchor_us": first,
                "discontinuity": self.timeline,
                "original_timeline_id": self.timeline,
                "original_pts": self.anchor[1],
                "elapsed_us": self.anchor[0] - first,
                "start_original_pts": start_pts,
                "fps": self.fps,
            },
        )

    def attach_observer(self, observer):
        """Replace the observer while recording; the new one joins at a keyframe.

        Call it on the recorder thread. The original recording is not touched:
        no segment is closed and no timeline is started. The outgoing observer
        gets everything accepted so far: at the next frame boundary the buffered
        packets are handed over while it is still attached, then it is told the
        epoch ended. Nothing here waits for the consumer. The new observer gets
        an ``epoch`` message with the keyframe's ``start_original_pts``, then
        PAT/PMT and the stream from that keyframe on.
        """
        if self.handover:  # a second request before the boundary: the latest wins
            self.handover = (observer,)
            return
        if self.observer and self.tapping and self.fps and self.segment:
            self.handover = (observer,)  # executed at the next video access unit
            return
        if self.observer and self.tap:
            self._feed_event("unconfirmed", "detached_before_announce")
        self._switch(observer)

    def _handover(self):
        """The outgoing observer is complete up to here; replace it."""
        (observer,) = self.handover
        self.handover = None
        old = self.observer
        if old and self.tapping and self.fps:
            self.flush_tap()  # still attached; refused blocks are recorded
            if self.observer is old:
                self._observe("end", self.timeline)
        elif old and self.tap:
            self._feed_event("unconfirmed", "detached_before_announce")
        self._switch(observer)

    def _switch(self, observer):
        if observer is not None and not self._feedable():
            # Legacy session (no journal ever), a session that already had a
            # feed in an earlier recorder run, or a refused/closed feed: the
            # observer gets nothing, and the evidence says why (never complete).
            log.warning("session %s: no proxy feed (%s)", self.id, self.feed_phase)
            observer = None
        self.observer = observer
        self.tap.clear()
        self._tap_forget()
        if observer is not None and self.feed_phase == "off":
            self._feed_begin()
        self._gate()

    def _gate(self):
        """The observer is offered media only after S7: journal and mark durable."""
        if self.observer is None:
            self.tapping = self.attach_pending = False
        elif self.feed_phase != "active":
            self.tapping, self.attach_pending = False, True
        elif self.anchor is None:
            self.tapping, self.attach_pending = True, False  # normal start follows
        else:
            self.tapping, self.attach_pending = False, True

    def _feedable(self):
        return self.feed_phase in ("opening", "active") or (
            self.feed_phase == "off" and self.feed_expected == 0
        )

    def _feed_begin(self):
        """S1-S2 start on the journal's own thread; the recorder does not wait."""
        self.feed = feed_journal.JournalWriter(self.directory, self.id)
        self.feed.start()
        self.feed_phase = "opening"

    def feed_advance(self, wait=0.0):
        """S5 and the explicit S6/S7 of start-up and tests (``wait`` > 0).

        On the packet path (wait=0) this only notices a journal that could not be
        created. The mark (S6) is then written by ``close_segment`` inside the
        segment's own transaction (design section 10): the recorder never adds a
        commit of its own, so attaching an observer mid-segment cannot stall it."""
        if self.feed_phase != "opening":
            return self.feed_phase
        feed = self.feed
        if wait:
            feed.wait_open(wait)
        if feed.open_failed:
            return self._feed_refuse("journal_not_created")
        if not feed.open_durable or not wait:
            return self.feed_phase
        try:  # start-up / tests only: nothing is recording yet
            with self.catalog.transaction():
                self._feed_mark()
        except sqlite3.Error:
            return self._feed_refuse("mark_not_committed")
        return self._feed_open()

    def _feed_mark(self):
        """S6 inside the caller's transaction."""
        failpoint.hit("s6.before_mark")
        done = self.catalog.db.execute(
            "UPDATE sessions SET feed_expected=1, feed_token=?, feed_journal=? "
            "WHERE id=? AND feed_expected=0",
            (self.feed.token, self.feed.name, self.id),
        )
        if done.rowcount != 1:
            raise sqlite3.IntegrityError("feed already activated")

    def _feed_open(self):
        """S7: the mark is committed, the gate opens."""
        failpoint.hit("s6.mark_committed")
        self.feed_phase = "active"
        self._gate()
        return self.feed_phase

    def _feed_refuse(self, why):
        """The feed could not be activated: nothing was offered, nothing is owed."""
        log.warning("session %s: proxy feed refused (%s)", self.id, why)
        self.feed_phase = "refused"
        self.observer = None
        self.tapping = self.attach_pending = False
        self.tap.clear()
        self.feed.close(0.0)
        return self.feed_phase

    def feed_finish(self, confirm: bool):
        """Controlled detach, then E1-E4. Returns the CRC for ``feed_closed`` (E5,
        committed by the caller) or None. Called after ``_end_epoch`` has flushed
        and ended the observer's epoch, so no event can follow."""
        self.observer = None
        self.tapping = self.attach_pending = False
        self.tap.clear()
        self._tap_forget()
        self.handover = None
        if self.feed is None or self.feed_phase not in ("opening", "active"):
            return None
        was_active, self.feed_phase = self.feed_phase == "active", "closed"
        durable, _ = self.feed.close(self.feed_close_seconds)
        if not (confirm and was_active and durable):
            return None
        ok, crc = self.feed.confirm()
        return crc if ok else None

    def _try_attach(self, program):
        pts, keyframe = self.unit
        if not (
            self.segment
            and self.fps
            and keyframe
            and self.observer
            and self.feed_phase == "active"
        ):
            return
        self.attach_pending, self.tapping = False, True
        self.tap.clear()
        self.tap_from = self.tap_high = pts
        self.tap_exact = self.unit_known
        self.tap += program.tables(advance=False)
        self._epoch_message(pts)
        self.flush_tap()

    def _tap(self, data: bytes):
        """Collect packets for the observer within a hard bound."""
        if not self.tap:
            self.tap_from = self.tap_high = self.unit[0]
            self.tap_exact = self.unit_known
            self.tap_since = now_us()
        self.tap += data
        if self.fps:
            if len(self.tap) >= TAP_CHUNK_BYTES:
                self.flush_tap()
        elif (
            len(self.tap) > PRE_ANNOUNCE_BYTES
            or now_us() - self.tap_since > PRE_ANNOUNCE_US
        ):
            # No frame rate yet, so nothing can be sent: isolate the observer
            # (a later attach starts a new generation) and keep recording.
            self._feed_event("unconfirmed", "announce_timeout")
            self.observer = None
            self.tapping = self.attach_pending = False
            self.tap = bytearray()
            self._tap_forget()

    def _observe(self, method, value, span=None):
        """Call the observer. An exception isolates it without a flush; a False
        from ``data`` means the block was not accepted and is recorded."""
        if not self.observer:
            return None
        feed = self.feed if self.feed_phase == "active" else None
        entered = feed.enter() if feed else False  # in flight until the event is noted
        span = span or (self._span() if entered else None)  # fixed before the call
        try:
            try:
                accepted = getattr(self.observer, method)(value)
            except Exception:
                log.exception("session %s: observer failed and was removed", self.id)
                self._feed_event(
                    "unconfirmed", "observer_failed", span=span, admitted=entered
                )
                self.observer = None
                self.tapping = self.attach_pending = False
                self.tap.clear()
                self._tap_forget()
                return False
            if method == "data" and accepted is False:
                self._feed_event(
                    "unconfirmed",
                    "offer_refused",
                    merge=True,
                    span=span,
                    admitted=entered,
                )
            return accepted
        finally:
            if entered:
                feed.leave()

    def flush_tap(self):
        """Hand over buffered packets; nothing is sent before the epoch.

        What is owed if a chunk is refused, raises, or is never attempted is the
        WHOLE block: its timeline and PTS span are fixed here, before the buffer
        is reset, and every outcome that is not a full acceptance records that
        span (several refused chunks merge into one range). The guard keeps the
        fence open for the whole flush, so a concurrent finish waits for it."""
        if not (self.observer and self.fps and self.tap):
            return
        feed = self.feed if self.feed_phase == "active" else None
        held = feed.enter() if feed else False
        span = self._span()  # (timeline, tap_from, last unit): before the reset
        data, self.tap = bytes(self.tap), bytearray()
        self._tap_forget()
        last = None
        try:
            for offset in range(0, len(data), TAP_CHUNK_BYTES):
                if not self.observer:
                    # Removed meanwhile (a failure already recorded the span, or
                    # a concurrent detach did not): the undelivered rest is owed.
                    if last is not False:
                        self._feed_event(
                            "unconfirmed",
                            "detached_before_announce",
                            merge=True,
                            span=span,
                            admitted=held,
                        )
                    break
                last = self._observe(
                    "data", data[offset : offset + TAP_CHUNK_BYTES], span=span
                )
        finally:
            if held:
                feed.leave()

    def _tap_forget(self):
        self.tap_from = self.tap_high = None
        self.tap_exact = True

    def _span(self):
        """(timeline, low, high, exact) of what is being offered now: the lowest and
        highest PTS of the buffered units, whatever their decode order."""
        if self.tap_from is None:
            return self.timeline, self.unit[0], self.unit[0], self.unit_known
        return self.timeline, self.tap_from, self.tap_high, self.tap_exact

    def _feed_event(self, kind, reason, merge=False, span=None, admitted=False):
        """What the proxy branch did not get: one in-memory append, no I/O.
        ``admitted``: the caller is an in-flight producer; its result is kept
        although the feed was closed meanwhile (``span`` is what it was offering)."""
        if self.feed is None or self.feed_phase in ("off", "opening", "refused"):
            return  # nothing was ever offered: nothing is owed
        # "closed": the producer is behind the fence, the journal counts it
        # (rejected_after_close / stale) - a loss is never dropped silently.
        timeline, low, high, exact = span or self._span()
        self.feed.note(timeline, kind, reason, low, high, merge, admitted, exact)

    def _end_epoch(self):
        if self.handover:  # the stream ends: the boundary is now
            self._handover()
        if self.anchor is None:
            return
        if self.attach_pending:  # the observer never saw this epoch
            self.fps = None
            self.tap.clear()
            return
        if not self.fps:
            self._announce()
        self.flush_tap()
        self._observe("end", self.timeline)
        self.tap.clear()
        self.fps = None

    def _trim_tail(self, segment):
        """The stream ends under the segment (Stop that could not wait, lost signal, lost data, new
        source, recorder shutdown), between two TS packets, so the last PES packet of a stream may be
        cut. Keep every media unit that is provably whole, of every stream, and drop only the packets
        of the PES packet that is not: the last one of its PID, so the packets of the other PIDs and
        all earlier units stay as they were and the continuity counters stay consecutive.

        A PES packet is whole when its declared length arrived, when it ended on a stuffing-only packet
        (evidence that is checked as the stream goes), or when the next PES packet of its PID has
        started (the unit before it is closed by it).

        Returns ``(publish, dts, lost)``: ``dts`` ends the segment when its last video unit was dropped
        (None: after the last unit); ``publish`` is False if no whole video unit is left (the unfinished
        file is then set aside like any unfinished file); ``lost`` says that received bytes were
        dropped. Raises OSError."""
        segment.handle.flush()
        drop = segment.unfinished()
        if not drop:
            return True, None, False
        with open(segment.partial, "rb") as written:
            data = written.read()
        kept, videos = bytearray(), 0
        for offset in range(0, len(data) - 187, 188):
            packet = data[offset : offset + 188]
            pid = mpegts.pid_of(packet)
            if pid in drop and offset >= drop[pid]:
                continue
            kept += packet
            videos += pid == segment.video_pid and mpegts.payload_start(packet)
        if not videos:
            log.warning(
                "session %s: no whole video unit in the last segment, set aside",
                self.id,
            )
            segment.handle.close()
            return False, None, True
        dropped = len(data) - len(kept)
        segment.handle.seek(0)
        segment.handle.write(bytes(kept))
        segment.handle.truncate(len(kept))
        segment.handle.flush()
        segment.digest, segment.bytes = hashlib.sha256(kept), len(kept)
        log.info(
            "session %s: %d bytes of unfinished PES packets dropped", self.id, dropped
        )
        end = None
        if segment.video_pid in drop:
            start = segment.unit_start
            end = (
                start[1]
                if start and start[0] == drop[segment.video_pid]
                else self.max_dts
            )
        return True, end, True

    def _note_tail_loss(self):
        """Say, in the catalog, that bytes after the last published segment were not kept."""
        if not self.next_seq:
            return
        try:
            self.catalog.db.execute(
                "INSERT INTO events (session_id,next_seq,reason,at_us) VALUES (?,?,?,?)",
                (self.id, self.next_seq, "tail_incomplete", now_us()),
            )
        except sqlite3.Error:
            log.warning("session %s: tail loss not recorded", self.id)

    def stop_wait(self, now: int, last_data_us: int, wait_us: int) -> bool:
        """A Stop was requested: True while it is worth waiting for the unit in flight to end.

        Not worth waiting when nothing is open, when everything in flight is already whole, when the
        boundary was reached, after ``wait_us``, or when the signal is gone (no packet for a few
        frame intervals): the segment is then ended by ``close_segment(seal=True)``."""
        if self.stopping_since is None:
            self.stopping_since = now
        if self.stop_boundary or self.segment is None or self.segment.pes_whole():
            return False
        if wait_us <= 0 or now - self.stopping_since >= wait_us:
            return False
        idle = max(STOP_IDLE_US, 3 * self.frame * 1_000_000 // CLOCK)
        return now - last_data_us < idle

    def close_segment(self, next_dts=None, seal=False):
        """Make the current segment durable, then list it. ``seal``: the stream ends under the
        segment, so it ends on a whole PES boundary (``_trim_tail``)."""
        segment, self.segment = self.segment, None
        if not segment:
            return
        self.padding_broken = self.padding_broken or segment.padding_broken
        lost = False
        if seal:
            try:
                publish_it, next_dts, lost = self._trim_tail(segment)
            except OSError:
                self.segment = segment
                self._fail("write_error")
                return
            if not publish_it:
                self._set_aside_leftovers()
                self._note_tail_loss()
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
        if not self.fps:
            self._announce()
        mark = (
            self.feed_phase == "opening"
            and self.feed is not None
            and self.feed.open_durable
        )
        try:
            with self.catalog.transaction():
                if mark:  # S6 rides the segment's commit; no commit of its own
                    try:
                        self._feed_mark()
                    except sqlite3.IntegrityError:
                        mark = False
                        self._feed_refuse("mark_not_committed")
                self.catalog.db.execute(
                    "INSERT INTO segments VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        self.id,
                        segment.seq,
                        self.timeline,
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
        if mark:
            self._feed_open()
        self.target = target
        self.pending_breaks.clear()
        self.next_seq += 1
        self.end_us = segment.utc_us + int(duration * 1e6)
        self.set_health("ok")
        self.write_playlist()
        if lost:
            self._note_tail_loss()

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
        self.close_segment(seal=True)
        self._end_epoch()
        crc = self.feed_finish(confirm=True)  # E1-E4; None unless CLOSED is durable
        state = "completed" if self.next_seq else "failed"
        failpoint.hit("e5.before_commit")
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
            if crc is not None:
                # E5, decided again NOW and sealed: the write lock may have been
                # awaited for seconds. This is the final fence (pure memory); the
                # COMMIT below follows it and nothing later can change the verdict.
                ok, crc = self.feed.confirm(seal=True)
                if ok:
                    self.catalog.db.execute(
                        "UPDATE sessions SET feed_closed=1, feed_final_crc=? "
                        "WHERE id=? AND feed_expected=1 AND feed_closed=0",
                        (crc, self.id),
                    )
            self.catalog.finish_operations(self.id, "start")
            self.catalog.finish_operations(self.id, "stop")
        failpoint.hit("e5.committed")
        self.write_playlist()

    def release_feed(self):
        """The session goes on (recorder shutdown or hand-over to another writer):
        close the journal without E5. The evidence then reads ``close_unconfirmed``
        and never ``complete``: only ``finalize`` may confirm."""
        self.feed_finish(confirm=False)
