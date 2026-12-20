"""Bounded, non-blocking hand-over of proxy pairs to the durable store.

The recorder's callback never waits here: ``submit`` either queues a pair or
refuses it at once, and a refusal is recorded as a loss. One worker thread
writes in order and acknowledges a pair only after ``ProxyStore.ingest_ack``
returned, which is after the TS, the map and the catalog row are durable. A
stalled disk therefore fills this queue, never the Original DVR. The queue
lives in memory and does not survive a crash.

Memory is bounded in three places, all reachable from ``submit``:

* the pairs: at most ``max_pairs`` unconfirmed pairs and ``max_bytes`` per
  queue, charged with their real size (payload and map, plus a fixed overhead);
* one ``Budget`` that several queues may share, so the sum over all branches of
  a process is bounded too (``SHARED_BYTES``);
* the loss ledger: refused pairs are merged into ranges, at most
  ``LEDGER_RANGES`` of them, and stored the same way, so a long stall cannot
  grow memory or the database with the number of refusals.

``submit`` takes its lock only for counters; no database or file access and no
callback runs under it.
"""

import collections
import json
import logging
import sqlite3
import threading
import time

from .proxy_store import Rejected

log = logging.getLogger("kliper.dvr")

MAX_PAIRS = 8
MAX_BYTES = 32 << 20
SHARED_BYTES = 64 << 20
OVERHEAD = 2048  # the queue entry, the parsed map objects and the callbacks
LEDGER_RANGES = 256
RETRY_DEADLINE_SECONDS = 30.0
RETRY_PAUSE_SECONDS = 0.2
# A refusal that repeating the same bytes cannot fix.
FINAL = ("conflict",)


class Budget:
    """Bytes that a number of queues share. Never blocks."""

    def __init__(self, total=SHARED_BYTES):
        self.total, self.used, self.peak = total, 0, 0
        self.lock = threading.Lock()

    def take(self, size: int) -> bool:
        with self.lock:
            if self.used + size > self.total:
                return False
            self.used += size
            self.peak = max(self.peak, self.used)
            return True

    def give(self, size: int) -> None:
        with self.lock:
            self.used -= size


class IngestWorker:
    LEDGER_RANGES = LEDGER_RANGES
    OVERHEAD = OVERHEAD

    def __init__(
        self,
        store,
        acknowledge=lambda ack: None,
        reject=lambda key, code: None,
        *,
        max_pairs=MAX_PAIRS,
        max_bytes=MAX_BYTES,
        budget=None,
        deadline=RETRY_DEADLINE_SECONDS,
        pause=RETRY_PAUSE_SECONDS,
    ):
        self.store, self.acknowledge, self.reject = store, acknowledge, reject
        self.max_pairs, self.max_bytes = max_pairs, max_bytes
        self.budget = budget or Budget(max_bytes)
        self.deadline, self.pause = deadline, pause
        self.queue = collections.deque()
        self.ledger = []  # [session, generation, from, to, reason, low, high]
        self.bytes = 0  # queued and in progress
        self.condition = threading.Condition()
        self.stopping = False
        self.stats = {
            "submitted": 0,
            "acknowledged": 0,
            "overflowed": 0,
            "rejected": 0,
            "retries": 0,
            "gave_up": 0,
            "ledger_lost": 0,
            "stop_timeouts": 0,
        }
        self.active = None  # the pair being written: (metadata, size)
        self.flushing = False  # a thread is writing loss records
        self.flush_failed = False  # the last attempt did not reach the store
        self.stop_confirmed = False
        self.latencies = []
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self, timeout=5.0) -> bool:
        """Ask the worker to end; return within ``timeout`` seconds, always.

        The one deadline covers everything this call does: waiting for the
        worker, and writing the loss records. True: the worker has ended, every
        pair is settled and every loss is stored. False: something is still
        running (a write, or a loss record blocked in the database); that is
        *not* a confirmed end. Nothing is freed early: the waiting pairs are
        owed as ``stopped`` and released here, once, because no thread holds
        them; the pair being written keeps its budget until the worker really
        finishes it, and its outcome (stored or failed) is whatever the write
        turns out to be, never ``stopped``. Loss records are written by a
        helper thread, never by the caller, so a locked database cannot hold
        this call; what it has not stored yet stays in the ledger or in the
        helper's hands and is stored when the database answers. Calling stop
        again is safe and can only confirm the end later.
        """
        deadline = time.monotonic() + timeout
        with self.condition:
            self.stopping = True
            self.condition.notify_all()
        if self.thread.is_alive():  # a worker never started has nothing to join
            self.thread.join(max(0.0, deadline - time.monotonic()))
        with self.condition:
            left, self.queue = list(self.queue), collections.deque()
            for metadata, _, size, _ in left:
                self._owe(metadata, "stopped")
                self._release(size)
        with self.condition:
            self.flush_failed = False
        self._flush_in_background()
        with self.condition:
            while (
                self.flushing or (self.ledger and not self.flush_failed)
            ) and time.monotonic() < deadline:
                self.condition.wait(max(0.0, deadline - time.monotonic()))
            self.stop_confirmed = (
                not self.thread.is_alive() and not self.ledger and not self.flushing
            )
            if not self.stop_confirmed:
                self.stats["stop_timeouts"] += 1
            return self.stop_confirmed

    def _flush_in_background(self):
        with self.condition:
            if not self.ledger or self.flushing:
                return
        threading.Thread(target=self._flush_ledger, daemon=True).start()

    @staticmethod
    def charge(metadata: dict, payload: bytes) -> int:
        """What a pair costs: its real bytes, not an estimate."""
        try:
            mapped = len(json.dumps(metadata, separators=(",", ":")))
        except (TypeError, ValueError):
            mapped = 0
        return len(payload) + mapped + OVERHEAD

    def submit(self, metadata: dict, payload: bytes) -> bool:
        """Never blocks. False means the pair was not queued and was recorded."""
        size = self.charge(metadata, payload)
        taken = False
        with self.condition:
            # max_pairs counts every pair that is not confirmed yet: the ones
            # waiting and the one being written.
            fits = (
                len(self.queue) + (self.active is not None) < self.max_pairs
                and self.bytes + size <= self.max_bytes
                and not self.stopping
            )
            if fits and self.budget.take(size):
                taken = True
                self.queue.append((metadata, payload, size, time.monotonic()))
                self.bytes += size
                self.stats["submitted"] += 1
            else:
                self.stats["overflowed"] += 1
                self._owe(metadata, "queue_overflow")
            self.condition.notify()
        return taken

    def _release(self, size):
        self.bytes -= size
        self.budget.give(size)

    # The ledger: ranges of refused pairs, bounded.

    def _owe(self, metadata, reason):
        """Remember a refused pair. Called with the lock held; no I/O here."""
        try:
            session = metadata["session"]
            generation = metadata["discontinuity"]
            seq = metadata["sequence"]
            low, high = (metadata.get("original_ticks") or (None, None))[:2]
        except (KeyError, TypeError, ValueError):
            return
        if not (
            isinstance(session, str)
            and all(
                isinstance(v, int) and not isinstance(v, bool)
                for v in (generation, seq)
            )
        ):
            return
        self._insert([session, generation, seq, seq + 1, reason, low, high])

    def _insert(self, entry):
        """Put a range into the ledger, which stays sorted by (session,
        generation, from), with no two ranges of one generation overlapping, so
        the order refusals arrive in never matters. Bounded by LEDGER_RANGES."""
        ledger = self.ledger
        index = 0
        while index < len(ledger) and ledger[index][:3] <= entry[:3]:
            index += 1
        ledger.insert(index, entry)
        changed = True
        while changed:
            changed = False
            if index > 0 and self._touching(ledger[index - 1], ledger[index]):
                self._join(ledger[index - 1], ledger.pop(index))
                index -= 1
                changed = True
            if index + 1 < len(ledger) and self._touching(
                ledger[index], ledger[index + 1]
            ):
                self._join(ledger[index], ledger.pop(index + 1))
                changed = True
        while len(ledger) > LEDGER_RANGES:
            self._coalesce()

    @staticmethod
    def _touching(a, b):
        """Same generation and overlapping, or adjacent with one reason."""
        return a[:2] == b[:2] and (b[2] < a[3] or (b[2] == a[3] and a[4] == b[4]))

    @staticmethod
    def _join(a, b):
        gap = b[2] - a[3]
        a[3] = max(a[3], b[3])
        if gap > 0 or "coalesced" in (a[4], b[4]):  # unreported sequences inside
            a[4] = "coalesced"
        else:
            a[4] = a[4] if a[4] == b[4] else "mixed"
        lows = [v for v in (a[5], b[5]) if v is not None]
        highs = [v for v in (a[6], b[6]) if v is not None]
        a[5], a[6] = (min(lows) if lows else None), (max(highs) if highs else None)

    def _coalesce(self):
        """Merge the two neighbours of one generation with the smallest gap. The
        merged range covers both, so no refused sequence loses its record; it is
        marked ``coalesced`` when it spans sequences that were not refused, and
        the store only applies it to sequences that are in fact missing."""
        best, where = None, None
        for index in range(len(self.ledger) - 1):
            a, b = self.ledger[index], self.ledger[index + 1]
            if a[:2] != b[:2]:
                continue
            gap = b[2] - a[3]
            if best is None or gap < best:
                best, where = gap, index
        if where is None:
            # More generations than ranges: nothing can be merged. The oldest
            # detail goes, and this is counted, never silent.
            del self.ledger[0]
            self.stats["ledger_lost"] += 1
            return
        self._join(self.ledger[where], self.ledger.pop(where + 1))

    def ledger_snapshot(self) -> list:
        with self.condition:
            return [list(entry) for entry in self.ledger]

    def _flush_ledger(self):
        """Store the recorded losses. One thread at a time; it keeps going
        until the ledger is empty, so losses added meanwhile are not left."""
        with self.condition:
            if self.flushing:
                return
            self.flushing = True
        try:
            while True:
                with self.condition:
                    entries, self.ledger = self.ledger, []
                if not entries:
                    return
                for index, entry in enumerate(entries):
                    session, generation, seq_from, seq_to, reason, low, high = entry
                    try:
                        self.store.record_loss(
                            session,
                            generation,
                            seq_from,
                            seq_to,
                            (low, high)
                            if low is not None and high is not None
                            else None,
                            reason,
                        )
                    except (TypeError, sqlite3.Error, OSError):
                        log.exception("proxy loss not recorded")
                        with self.condition:  # keep the rest, bounded
                            self.flush_failed = True
                            for left in entries[index:]:
                                self._insert(left)
                        return
        finally:
            with self.condition:
                self.flushing = False
                self.condition.notify_all()

    def snapshot(self) -> dict:
        with self.condition:
            oldest = time.monotonic() - self.queue[0][3] if self.queue else 0.0
            ordered = sorted(self.latencies)
            return dict(
                self.stats,
                queued=len(self.queue),
                queued_bytes=self.bytes,
                oldest_seconds=oldest,
                writing=self.active is not None,
                stop_confirmed=self.stop_confirmed,
                ledger=len(self.ledger),
                p95_seconds=ordered[int(len(ordered) * 0.95)] if ordered else None,
            )

    def _run(self):
        try:
            while True:
                self._flush_ledger()
                with self.condition:
                    while not self.queue and not self.stopping and not self.ledger:
                        self.condition.wait()
                    if not self.queue:
                        if self.ledger and not self.stopping:
                            self.condition.wait(self.pause)  # a failing store
                            continue
                        return
                    # The pair leaves the queue but keeps its bytes charged until
                    # its write has really ended, so stop() cannot free them.
                    metadata, payload, size, queued_at = self.queue.popleft()
                    self.active = (metadata, size)
                try:
                    self._deliver(metadata, payload, queued_at)
                finally:
                    with self.condition:
                        self.active = None
                        self._release(size)  # the one place an active pair ends
        finally:
            self._flush_ledger()  # also the late ledger of a stop that timed out

    def _deliver(self, metadata, payload, queued_at):
        deadline = time.monotonic() + self.deadline
        while True:
            try:
                ack = self.store.ingest_ack(metadata, payload)
            except Rejected as error:
                # A refusal of the content, or a full quota, is not repeated.
                self.stats["rejected"] += 1
                self._call(self.reject, self._key(metadata), error.code)
                return
            except (OSError, sqlite3.Error):
                # Transient: the same bytes again, within the deadline.
                self.stats["retries"] += 1
                with self.condition:
                    stop = self.stopping or time.monotonic() >= deadline
                    if stop:
                        self.stats["gave_up"] += 1
                        self._owe(metadata, "storage_unavailable")
                    else:
                        self.condition.wait(self.pause)
                if stop:  # the callback runs outside the lock
                    self._call(self.reject, self._key(metadata), "storage_unavailable")
                    return
                continue
            self.stats["acknowledged"] += 1
            self.latencies = (self.latencies + [time.monotonic() - queued_at])[-512:]
            self._call(self.acknowledge, ack)
            return

    @staticmethod
    def _call(callback, *args):
        """A callback of the owner (it may already be gone after a stop) never
        takes the worker down or leaves a pair's resources held."""
        try:
            callback(*args)
        except Exception:  # noqa: BLE001
            log.exception("proxy ingest callback failed")

    @staticmethod
    def _key(metadata):
        return (
            metadata.get("session"),
            metadata.get("discontinuity"),
            metadata.get("sequence"),
        )
