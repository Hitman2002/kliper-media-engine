"""Bounded, non-blocking hand-over of proxy pairs to the durable store.

The recorder's callback never waits here: ``submit`` either queues a pair or
refuses it at once, and a refusal is recorded with its key and original range.
One worker thread writes in order and acknowledges a pair only after
``ProxyStore.ingest_ack`` returned, which is after the TS, the map and the
catalog row are durable. A stalled disk therefore fills this queue, never the
Original DVR. The queue lives in memory and does not survive a crash.
"""

import collections
import logging
import sqlite3
import threading
import time

from .proxy_store import Rejected

log = logging.getLogger("kliper.dvr")

MAX_PAIRS = 8
MAX_BYTES = 32 << 20
RETRY_DEADLINE_SECONDS = 30.0
RETRY_PAUSE_SECONDS = 0.2
# A refusal that repeating the same bytes cannot fix.
FINAL = ("conflict",)


class IngestWorker:
    def __init__(
        self,
        store,
        acknowledge=lambda ack: None,
        reject=lambda key, code: None,
        *,
        max_pairs=MAX_PAIRS,
        max_bytes=MAX_BYTES,
        deadline=RETRY_DEADLINE_SECONDS,
        pause=RETRY_PAUSE_SECONDS,
    ):
        self.store, self.acknowledge, self.reject = store, acknowledge, reject
        self.max_pairs, self.max_bytes = max_pairs, max_bytes
        self.deadline, self.pause = deadline, pause
        self.queue = collections.deque()
        self.pending_drops = collections.deque(maxlen=4096)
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
        }
        self.latencies = []
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self, timeout=5.0):
        with self.condition:
            self.stopping = True
            self.condition.notify_all()
        self.thread.join(timeout)
        self._flush_drops()

    def submit(self, metadata: dict, payload: bytes) -> bool:
        """Never blocks. False means the pair was not queued and was recorded."""
        size = len(payload) + 4096
        with self.condition:
            if len(self.queue) >= self.max_pairs or self.bytes + size > self.max_bytes:
                self.stats["overflowed"] += 1
                overflow = True
            else:
                self.queue.append((metadata, payload, size, time.monotonic()))
                self.bytes += size
                self.stats["submitted"] += 1
                self.condition.notify()
                overflow = False
        if overflow:
            # Written by the worker thread, which alone uses the database.
            with self.condition:
                self.pending_drops.append((metadata, "queue_overflow"))
                self.condition.notify()
        return not overflow

    def _record_drop(self, metadata, reason="queue_overflow"):
        try:
            self.store.record_drop(
                metadata["session"],
                metadata["discontinuity"],
                metadata["sequence"],
                metadata.get("original_ticks"),
                reason,
            )
        except (KeyError, TypeError, sqlite3.Error):
            log.exception("proxy drop not recorded")

    def _flush_drops(self):
        while True:
            with self.condition:
                if not self.pending_drops:
                    return
                metadata, reason = self.pending_drops.popleft()
            self._record_drop(metadata, reason)

    def snapshot(self) -> dict:
        with self.condition:
            oldest = time.monotonic() - self.queue[0][3] if self.queue else 0.0
            ordered = sorted(self.latencies)
            return dict(
                self.stats,
                queued=len(self.queue),
                queued_bytes=self.bytes,
                oldest_seconds=oldest,
                p95_seconds=ordered[int(len(ordered) * 0.95)] if ordered else None,
            )

    def _run(self):
        while True:
            self._flush_drops()
            with self.condition:
                while not self.queue and not self.stopping and not self.pending_drops:
                    self.condition.wait()
                if not self.queue:
                    if self.pending_drops:
                        continue
                    return
                metadata, payload, size, queued_at = self.queue[0]
            self._deliver(metadata, payload, queued_at)
            with self.condition:
                self.queue.popleft()
                self.bytes -= size
                if self.stopping and not self.queue:
                    return

    def _deliver(self, metadata, payload, queued_at):
        deadline = time.monotonic() + self.deadline
        while True:
            try:
                ack = self.store.ingest_ack(metadata, payload)
            except Rejected as error:
                # A refusal of the content, or a full quota, is not repeated.
                self.stats["rejected"] += 1
                self.reject(self._key(metadata), error.code)
                return
            except (OSError, sqlite3.Error):
                # Transient: the same bytes again, within the deadline.
                self.stats["retries"] += 1
                with self.condition:
                    if self.stopping or time.monotonic() >= deadline:
                        self.stats["gave_up"] += 1
                        self._record_drop(metadata, "storage_unavailable")
                        self.reject(self._key(metadata), "storage_unavailable")
                        return
                    self.condition.wait(self.pause)
                continue
            self.stats["acknowledged"] += 1
            self.latencies = (self.latencies + [time.monotonic() - queued_at])[-512:]
            self.acknowledge(ack)
            return

    @staticmethod
    def _key(metadata):
        return (
            metadata.get("session"),
            metadata.get("discontinuity"),
            metadata.get("sequence"),
        )
