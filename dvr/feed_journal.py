"""Durable journal of what the Proxy feed did not get (ADAPTER-1, phase F1).

Design: docs/adapter1-corrected-design.md. The recorder thread only appends to a
bounded in-memory queue; one writer thread owns the file and does every disk
operation. Nothing here touches SQLite, so a lock held by another SQLite writer
(``busy_timeout`` bounds only the wait, not a lock already held) cannot stall the
recording because of feed events.

File: a 64-byte header, then 48-byte records, each chained to the previous one by
CRC-32. A reader therefore sees truncation and tampering, and never has to trust
a tail. "Complete" is never read from the journal alone: it needs the commit in
the original catalog (``sessions.feed_closed``), see ``evidence``.
"""

from array import array
import fcntl
import hashlib
import logging
import os
import struct
import threading
import time
import zlib
from pathlib import Path

from . import failpoint
from .storage import fsync_directory

log = logging.getLogger("kliper.dvr")

MAGIC = b"KFJ1"
VERSION = 1
HEADER_SIZE = 64
_HEADER = struct.Struct("<4sHH16s16sq")  # 48 bytes, then CRC-32, then zero padding
RECORD_SIZE = 48
# type kind reason aux timeline from to extra at_us (padding) crc
_RECORD = struct.Struct("<BBBBiqqQq4xI")
assert _RECORD.size == RECORD_SIZE and _HEADER.size + 4 <= HEADER_SIZE

T_OPEN, T_RANGE, T_ENVELOPE, T_FLAG, T_CLOSED = 1, 2, 3, 4, 5
KINDS = {"unconfirmed": 1}
REASONS = {
    "offer_refused": 1,
    "observer_failed": 2,
    "announce_timeout": 3,
    "detached_before_announce": 4,
}
OTHER = 255
KIND_NAMES = {v: k for k, v in KINDS.items()}
REASON_NAMES = {v: k for k, v in REASONS.items()}

FLAG_OVERFLOW = 1
FLAG_SHUTDOWN_TIMEOUT = 2
FLAG_PERSIST_FAILED = 4
FLAG_UNVERIFIED = 8
FLAG_NAMES = {
    FLAG_OVERFLOW: "overflow",
    FLAG_SHUTDOWN_TIMEOUT: "shutdown_timeout",
    FLAG_PERSIST_FAILED: "persist_failed",
    FLAG_UNVERIFIED: "unverified_events",
}

QUEUE_RECORDS = 1024  # in memory, per session; the writer's group has the same size
JOURNAL_LIMIT = 256 * 1024
RESERVE = 16 * 1024  # control records (flags, envelopes, closed) only
DATA_LIMIT = JOURNAL_LIMIT - RESERVE
MAX_TIMELINES = 256  # envelopes: one per timeline, never merged across timelines
BATCH_DELAY_S = 0.05  # coalesces records into one write + fdatasync
TAIL_HOLD_S = 1.0  # a still-growing range is written at most once a second


def session_hash(session_id: str) -> bytes:
    return hashlib.sha256(session_id.encode()).digest()[:16]


def _header(session_id: str, token: bytes, created_us: int):
    body = _HEADER.pack(MAGIC, VERSION, 0, session_hash(session_id), token, created_us)
    crc = zlib.crc32(body)
    return (body + struct.pack("<I", crc)).ljust(HEADER_SIZE, b"\0"), crc


def _pack(type_, kind=0, reason=0, aux=0, timeline=0, low=0, high=0, extra=0, at=0):
    return _RECORD.pack(type_, kind, reason, aux, timeline, low, high, extra, at, 0)


def _seal(raw, previous: int):
    """The record with its CRC (chained to ``previous``) and the new chain value."""
    crc = zlib.crc32(raw[: RECORD_SIZE - 4], previous)
    return bytes(raw[: RECORD_SIZE - 4]) + struct.pack("<I", crc), crc


class JournalWriter:
    """One session's journal. ``note`` is the only call the recorder thread makes
    on the hot path; it takes the lock for a few memory operations and never does
    I/O. The lock is never held across a write, an fsync or a wait."""

    def __init__(self, directory, session_id: str):
        self.directory = Path(directory)
        self.session_id = session_id
        self.token = os.urandom(16)
        self.name = f"feed-{self.token.hex()}.journal"
        self.path = self.directory / self.name
        self.cv = threading.Condition()
        self._queue = bytearray(QUEUE_RECORDS * RECORD_SIZE)  # preallocated
        self._group = bytearray(QUEUE_RECORDS * RECORD_SIZE)  # the writer's group
        self._count = 0
        self._tail = None  # [timeline, kind, reason, low, high, events, since]
        # Envelopes: preallocated arrays, one slot per timeline (a dict of lists
        # would cost four times as much and break the 128 KiB bound).
        self._env_n = 0
        self._env_timeline = array("i", bytes(4 * MAX_TIMELINES))
        self._env_low = array("q", bytes(8 * MAX_TIMELINES))
        self._env_high = array("q", bytes(8 * MAX_TIMELINES))
        self._env_events = array("Q", bytes(8 * MAX_TIMELINES))
        self.flags = 0
        self._flags_written = 0
        self.rejected_after_close = 0
        self.unrecorded = 0  # events with no room even for an envelope
        self.open_durable = self.open_failed = False
        self.intake_closed = self.close_requested = self.abandoned = False
        self.closed_durable = self.finished = self.broken = False
        self.final_crc = None
        self.records = 0
        self.size = 0
        self._crc = 0
        self._fd = None
        self.thread = None
        self.stats = {"batches": 0, "syncs": 0, "records_dropped_to_envelope": 0}

    # -- recorder thread -------------------------------------------------

    def start(self):
        """Begin steps S2-S4 on the writer thread; returns at once."""
        failpoint.hit("s1.token")
        self.thread = threading.Thread(
            target=self._run, name=f"feed-journal-{self.session_id[:8]}", daemon=True
        )
        self.thread.start()

    def wait_open(self, timeout: float) -> bool:
        """Test and start-up helper: wait for S2-S4 (the recorder never waits)."""
        deadline = time.monotonic() + timeout
        with self.cv:
            while not (self.open_durable or self.open_failed):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.cv.wait(remaining)
            return self.open_durable

    def note(self, timeline, kind, reason, low, high, merge=False) -> bool:
        """Record a range the observer did not get. O(1), memory only."""
        k, r = KINDS.get(kind, OTHER), REASONS.get(reason, OTHER)
        with self.cv:
            if self.intake_closed:
                self.rejected_after_close += 1
                return False
            tail = self._tail
            if (
                merge
                and tail is not None
                and self._count
                and tail[:3] == [timeline, k, r]
            ):
                tail[3], tail[4] = min(tail[3], low), max(tail[4], high)
                tail[5] += 1
                self._store(self._count - 1, tail)
            elif self._count < QUEUE_RECORDS:
                self._tail = [
                    timeline,
                    k,
                    r,
                    low,
                    high,
                    1,
                    time.monotonic(),
                    time.time_ns() // 1000,
                ]
                self._store(self._count, self._tail)
                self._count += 1
            else:
                self._spill(timeline, low, high, 1)
            return True

    def _store(self, index, rec):
        offset = index * RECORD_SIZE
        self._queue[offset : offset + RECORD_SIZE] = _pack(
            T_RANGE, rec[1], rec[2], 0, rec[0], rec[3], rec[4], rec[5], rec[7]
        )

    def _spill(self, timeline, low, high, events):
        """No room for a range: widen the envelope of the SAME timeline. Ranges of
        different timelines are never merged. Called with the lock held."""
        self.stats["records_dropped_to_envelope"] += 1
        self.flags |= FLAG_OVERFLOW
        try:
            i = self._env_timeline.index(timeline, 0, self._env_n)
        except ValueError:
            if self._env_n >= MAX_TIMELINES:
                self.flags |= FLAG_UNVERIFIED
                self.unrecorded += events
                return
            i, self._env_n = self._env_n, self._env_n + 1
            self._env_timeline[i] = timeline
            self._env_low[i], self._env_high[i], self._env_events[i] = low, high, 0
        self._env_low[i] = min(self._env_low[i], low)
        self._env_high[i] = max(self._env_high[i], high)
        self._env_events[i] += events

    @property
    def envelopes(self):
        """(timeline, (low, high, events)) pairs, ordered by timeline."""
        return sorted(
            (
                self._env_timeline[i],
                (self._env_low[i], self._env_high[i], self._env_events[i]),
            )
            for i in range(self._env_n)
        )

    def close(self, timeout: float):
        """E1-E4. Closes intake, then waits for the writer up to ``timeout``.
        Returns (durable, crc). The lock is released while waiting. After a
        timeout the writer may never write CLOSED (``abandoned``), and even a
        CLOSED that still becomes durable changes nothing: the recorder will not
        commit ``feed_closed`` (see ``confirm``)."""
        deadline = time.monotonic() + timeout
        with self.cv:
            self.intake_closed = self.close_requested = True
            self.cv.notify_all()
        failpoint.hit("e1.intake_closed")
        with self.cv:
            while not (self.closed_durable or self.finished):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.cv.wait(remaining)
            if self.closed_durable:
                return True, self.final_crc
            self.abandoned = True  # decision recorded in memory; the durable
            self.cv.notify_all()  # decision is the absence of feed_closed
            return False, None

    def confirm(self):
        """The input of E5: CLOSED is durable and nothing was refused after E1."""
        with self.cv:
            ok = self.closed_durable and not self.abandoned
            ok = ok and self.rejected_after_close == 0 and not self.broken
            return (True, self.final_crc) if ok else (False, None)

    def memory_bytes(self) -> int:
        """Preallocated buffers plus the envelope table (upper bound)."""
        return 2 * QUEUE_RECORDS * RECORD_SIZE + MAX_TIMELINES * 28 + 1024

    # -- writer thread ---------------------------------------------------

    def _create(self):
        """S2, S3, S4."""
        created = time.time_ns() // 1000
        head, crc = _header(self.session_id, self.token, created)
        fd = os.open(
            self.path,
            os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_APPEND | os.O_CLOEXEC,
            0o600,
        )
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            failpoint.hit("s2.created")
            opened, self._crc = _seal(_pack(T_OPEN, extra=created), crc)
            self._write_all(fd, head + opened)
            self.size, self.records = HEADER_SIZE + RECORD_SIZE, 1
            failpoint.hit("s2.header_written")
            self._sync(fd)  # S3
            failpoint.hit("s3.file_synced")
            fsync_directory(self.directory)  # S4
            failpoint.hit("s4.dir_synced")
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd

    @staticmethod
    def _write_all(fd, data):
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]

    def _sync(self, fd):  # a method so tests can stall or fail it
        os.fdatasync(fd)
        self.stats["syncs"] += 1

    def _run(self):
        try:
            self._create()
        except (
            Exception
        ):  # any failure: the evidence turns unverified, never the recorder
            log.warning("session %s: feed journal not created", self.session_id)
            with self.cv:
                self.open_failed = self.broken = self.finished = True
                self.cv.notify_all()
            return
        with self.cv:
            self.open_durable = True
            self.cv.notify_all()
        try:
            self._loop()
        except (
            Exception
        ):  # any failure: the evidence turns unverified, never the recorder
            log.warning("session %s: feed journal write failed", self.session_id)
            with self.cv:
                self.broken = True
                self.flags |= FLAG_PERSIST_FAILED
        finally:
            with self.cv:
                self.finished = True
                self.cv.notify_all()
            try:
                os.close(self._fd)
            except OSError:
                pass

    def _loop(self):
        while True:
            with self.cv:
                if not (self.close_requested or self.abandoned):
                    self.cv.wait(BATCH_DELAY_S)  # also the coalescing delay
                closing = self.close_requested or self.abandoned
                taken = self._take(closing)
                flag_bits = self.flags & ~self._flags_written
            out, spilled = self._seal_batch(taken, flag_bits)
            if out:  # no lock held: this is the disk
                self._write_all(self._fd, bytes(out))
                self._sync(self._fd)
                failpoint.hit("w.batch_durable")
            with self.cv:
                self._flags_written |= flag_bits
                for timeline, low, high, events in spilled:
                    self._spill(timeline, low, high, events)
                self.stats["batches"] += 1
                more = self.flags & ~self._flags_written
                done = closing and self._count == 0 and not more and not spilled
            if done:
                break
        self._finish()

    def _take(self, closing):
        """Move ready records to the group buffer (lock held, memory only). The
        newest range stays queued while it is still growing and young."""
        n = self._count
        if (
            n
            and not closing
            and self._tail is not None
            and time.monotonic() - self._tail[6] < TAIL_HOLD_S
        ):
            n -= 1
        if n <= 0:
            return 0
        self._group[: n * RECORD_SIZE] = self._queue[: n * RECORD_SIZE]
        rest = self._count - n
        if rest:
            self._queue[: rest * RECORD_SIZE] = self._queue[
                n * RECORD_SIZE : (n + rest) * RECORD_SIZE
            ]
        self._count = rest
        if not rest:
            self._tail = None
        return n

    def _seal_batch(self, n, flag_bits):
        """Chain-seal the group (no lock: the group is the writer's own)."""
        out, spilled = bytearray(), []
        for index in range(n):
            raw = self._group[index * RECORD_SIZE : (index + 1) * RECORD_SIZE]
            if self.size + len(out) + RECORD_SIZE > DATA_LIMIT:
                _, kind, reason, _, timeline, low, high, events, _, _ = _RECORD.unpack(
                    raw
                )
                spilled.append((timeline, low, high, events))
                continue
            sealed, self._crc = _seal(raw, self._crc)
            out += sealed
        for bit in (
            FLAG_OVERFLOW,
            FLAG_SHUTDOWN_TIMEOUT,
            FLAG_PERSIST_FAILED,
            FLAG_UNVERIFIED,
        ):
            if flag_bits & bit and self.size + len(out) + RECORD_SIZE <= JOURNAL_LIMIT:
                sealed, self._crc = _seal(_pack(T_FLAG, aux=bit), self._crc)
                out += sealed
        self.size += len(out)
        self.records += len(out) // RECORD_SIZE
        return out, spilled

    def _finish(self):
        """Envelopes, then CLOSED - or, after a timeout, only the timeout flag."""
        with self.cv:
            abandoned = self.abandoned
            envelopes = self.envelopes
            clean = (
                not abandoned
                and not self.flags
                and not envelopes
                and self.rejected_after_close == 0
                and not self.broken
            )
            if abandoned:
                self.flags |= FLAG_SHUTDOWN_TIMEOUT
        out = bytearray()
        for timeline, (low, high, events) in envelopes:
            sealed, self._crc = _seal(
                _pack(T_ENVELOPE, 0, 0, 0, timeline, low, high, events), self._crc
            )
            out += sealed
        if abandoned and not self._flags_written & FLAG_SHUTDOWN_TIMEOUT:
            sealed, self._crc = _seal(
                _pack(T_FLAG, aux=FLAG_SHUTDOWN_TIMEOUT), self._crc
            )
            out += sealed
        if clean:
            count = self.records + len(out) // RECORD_SIZE + 1
            sealed, self._crc = _seal(_pack(T_CLOSED, extra=count), self._crc)
            out += sealed
        if not out:
            return
        failpoint.hit("e3.before_closed_write")
        if clean:  # a real torn tail for the crash tests: half of CLOSED, then death
            self._write_all(self._fd, bytes(out[: -RECORD_SIZE // 2]))
            failpoint.hit("e3.closed_half")
            self._write_all(self._fd, bytes(out[-RECORD_SIZE // 2 :]))
        else:
            self._write_all(self._fd, bytes(out))
        failpoint.hit("e3.closed_written")
        self._sync(self._fd)
        failpoint.hit("e3.closed_durable")
        with self.cv:
            if clean:
                self.closed_durable = True
                self.final_crc = self._crc
            self.cv.notify_all()


# -- reader ---------------------------------------------------------------


class JournalRead:
    def __init__(self):
        self.header_ok = False
        self.session = self.token = None
        self.opened = self.closed = self.trailing = self.torn = False
        self.closed_crc = None
        self.flags = 0
        self.ranges, self.envelopes = [], []
        self.records = 0


def read_journal(path) -> JournalRead:
    """Parse a journal. Never writes. A broken chain ends the parse (``torn``)."""
    result = JournalRead()
    with open(path, "rb") as handle:
        data = handle.read(2 * JOURNAL_LIMIT)
    if len(data) < HEADER_SIZE:
        return result
    body = data[: _HEADER.size]
    (crc,) = struct.unpack("<I", data[_HEADER.size : _HEADER.size + 4])
    magic, version, _, who, token, _created = _HEADER.unpack(body)
    if magic != MAGIC or version != VERSION or zlib.crc32(body) != crc:
        return result
    result.header_ok, result.session, result.token = True, who, token
    previous, offset = crc, HEADER_SIZE
    while offset + RECORD_SIZE <= len(data):
        raw = data[offset : offset + RECORD_SIZE]
        (stored,) = struct.unpack("<I", raw[RECORD_SIZE - 4 :])
        expected = zlib.crc32(raw[: RECORD_SIZE - 4], previous)
        if stored != expected:
            if result.closed:
                result.trailing = True  # anything after CLOSED is a late write
            else:
                result.torn = True
            return result
        if result.closed:
            result.trailing = True  # keep reading: flags after CLOSED still count
        type_, kind, reason, aux, timeline, low, high, extra, at, _ = _RECORD.unpack(
            raw
        )
        previous = expected
        offset += RECORD_SIZE
        result.records += 1
        if result.records == 1:
            if type_ != T_OPEN:
                result.torn = True
                return result
            result.opened = True
        elif type_ == T_RANGE:
            result.ranges.append((timeline, kind, reason, low, high, extra, at))
        elif type_ == T_ENVELOPE:
            result.envelopes.append((timeline, low, high, extra))
        elif type_ == T_FLAG:
            result.flags |= aux
        elif type_ == T_CLOSED:
            if not result.closed:
                result.closed, result.closed_crc = True, expected
        else:
            result.torn = True
            return result
    if offset < len(data):
        if result.closed:
            result.trailing = True
        else:
            result.torn = True  # a partial record: the writer died mid-write
    return result


def evidence(session: dict, directory, legacy_events=()) -> dict:
    """The loss evidence of a session. Pure function of the original catalog row
    and the journal; it writes nothing. ``complete`` is produced in exactly one
    place, and only when every condition of design section 11 holds."""
    reasons, ranges = [], []
    expected = session.get("feed_expected")
    if expected is None:
        for e in legacy_events:
            ranges.append(
                {
                    "timeline": e["timeline"],
                    "from_pts": e["from_pts"],
                    "to_pts": e["to_pts"],
                    "kind": e["kind"],
                    "reason": e["reason"],
                }
            )
        return {"reliability": "unverified", "reasons": ["legacy"], "ranges": ranges}
    if expected == 0:
        return {"reliability": "not_applicable", "reasons": [], "ranges": []}
    name = session.get("feed_journal")
    token = session.get("feed_token")
    path = Path(directory) / name if name else None
    if not path or path.parent != Path(directory) or not path.is_file():
        reasons.append("journal_missing")
    else:
        try:
            read = read_journal(path)
        except OSError:
            read = None
            reasons.append("journal_missing")
        if read is not None:
            if (
                not read.header_ok
                or read.token != token
                or read.session != session_hash(session["id"])
            ):
                reasons.append("token_mismatch")
            else:
                ranges = [
                    {
                        "timeline": t,
                        "from_pts": lo,
                        "to_pts": hi,
                        "kind": KIND_NAMES.get(k, "other"),
                        "reason": REASON_NAMES.get(r, "other"),
                        "events": n,
                        "at_us": at,
                    }
                    for t, k, r, lo, hi, n, at in read.ranges
                ]
                ranges += [
                    {
                        "timeline": t,
                        "from_pts": lo,
                        "to_pts": hi,
                        "kind": "unconfirmed",
                        "reason": "coalesced",
                        "events": n,
                        "at_us": None,
                    }
                    for t, lo, hi, n in read.envelopes
                ]
                if not read.opened:
                    reasons.append("journal_corrupt")
                if read.torn:
                    reasons.append("torn_tail")
                for bit, label in FLAG_NAMES.items():
                    if read.flags & bit:
                        reasons.append(label)
                if read.envelopes and "overflow" not in reasons:
                    reasons.append("overflow")
                if not read.closed:
                    reasons.append("restart")
                elif session.get("feed_closed") != 1:
                    reasons.append("close_unconfirmed")
                elif session.get("feed_final_crc") != read.closed_crc or read.trailing:
                    reasons.append("late_write")
    if session.get("state") in ("pending", "waiting_signal", "recording", "stopping"):
        return {"reliability": "pending", "reasons": [], "ranges": ranges}
    return {
        "reliability": "unverified" if reasons else "complete",
        "reasons": reasons,
        "ranges": ranges,
    }
