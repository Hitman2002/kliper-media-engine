"""Bounded pull delivery. No storage, timers or callbacks on the ingest thread."""
from bisect import bisect_left
from dataclasses import dataclass
from hashlib import sha256
import json
from threading import Lock
import time

from .contract import VERSION, identity, version

MIB = 1 << 20
MAX_LOSS_RANGES = 128  # DVR 2B.3 retention limit, below its 1024-entry wire limit.


def add_loss(ranges, start, stop, reason):
    """Maintain sorted half-open coverage, even for late timeouts inside a summary.

    At capacity, bridge the smallest gap. Only DVR can determine which
    sequences in a mixed range are genuinely missing from its catalog.
    """
    at = bisect_left(ranges, start, key=lambda item: item[0])
    if at:
        a, b, why = ranges[at - 1]
        if b > start or (b == start and why == reason):
            at -= 1
    end = at
    while end < len(ranges):
        a, b, why = ranges[end]
        if a > stop or (a == stop and why != reason):
            break
        start, stop = min(start, a), max(stop, b)
        if why != reason:
            reason = "mixed"
        end += 1
    ranges[at:end] = [[start, stop, reason]]
    if len(ranges) > MAX_LOSS_RANGES:
        i = min(range(len(ranges) - 1), key=lambda n: ranges[n + 1][0] - ranges[n][1])
        ranges[i:i + 2] = [[ranges[i][0], ranges[i + 1][1], "mixed"]]


def canonical(metadata):
    """Same normalized content bytes used by ProxyStore.content_sha256."""
    return json.dumps(metadata, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode()


class Budget:
    """Share one byte budget across all generations owned by a coordinator."""

    def __init__(self, limit=64 * MIB):
        if type(limit) is not int or limit <= 0:
            raise ValueError("invalid shared limit")
        self.limit = limit
        self.used = 0
        self.lock = Lock()

    def reserve(self, size):
        with self.lock:
            if self.used + size > self.limit:
                return False
            self.used += size
            return True

    def release(self, size):
        with self.lock:
            self.used -= size


SHARED = Budget()


@dataclass
class Pending:
    header: dict
    metadata: bytes
    payload: bytes
    original_range: list
    attempts: int = 0
    due: float = 0

    @property
    def size(self):
        return len(self.metadata) + len(self.payload)


class Outbox:
    """Single ordered DVR consumer. A leased item stays charged until settled."""

    def __init__(self, epoch, budget=SHARED, *, capacity=8, limit=32*MIB,
                 timeout=2.0, attempts=3, clock=time.monotonic):
        if not all(type(x) is int for x in (capacity, limit, attempts)):
            raise ValueError("integer limits required")
        if not (1 <= capacity <= 8 and 1 <= limit <= 32*MIB
                and 0 < timeout <= 60 and 1 <= attempts <= 10):
            raise ValueError("invalid outbox limits")
        self.key = identity(epoch)
        self.budget, self.capacity, self.limit = budget, capacity, limit
        self.timeout, self.attempts, self.clock = timeout, attempts, clock
        self.lock = Lock()
        self.pending = {}
        self.used = self.confirmed = 0
        self.expected = 0
        self.losses = []
        self.dropped = 0
        self.closed = False
        self.last_confirmed_range = None

    def _lost(self, seq, reason):
        # Each sequence is either refused at publication or settled once.
        # The width of a compacted range can include acknowledged sequences.
        self.dropped += 1
        add_loss(self.losses, seq, seq + 1, reason)

    def publish(self, meta, raw, payload):
        """Called only by the proxy publisher. Never wait for the DVR consumer."""
        seq = meta["sequence"]
        header = dict(contract_version=VERSION, session=self.key["session"], source="proxy",
                      proxy_generation=self.key["proxy_generation"],
                      sequence=seq, ts_sha256=sha256(payload).hexdigest(),
                      content_sha256=sha256(raw).hexdigest())
        item = Pending(header, raw, payload, list(meta["original_ticks"]))
        with self.lock:
            if self.closed or seq != self.expected:
                raise ValueError("closed or repeated publication")
            self.expected += 1
            if len(self.pending) >= self.capacity or self.used + item.size > self.limit:
                self._lost(seq, "branch_limit")
            elif not self.budget.reserve(item.size):
                self._lost(seq, "shared_limit")
            else:
                self.used += item.size
                self.pending[seq] = item

    def _settle(self, seq, reason=None):
        item = self.pending.pop(seq)
        self.budget.release(item.size)
        self.used -= item.size
        if reason:
            self._lost(seq, reason)
        else:
            self.confirmed += 1
            self.last_confirmed_range = item.original_range

    def poll(self):
        """Return (receipt fields, canonical JSON bytes, TS bytes) or None."""
        with self.lock:
            now = self.clock()
            while self.pending:
                seq = next(iter(self.pending))
                item = self.pending[seq]
                if now < item.due:
                    break
                if item.attempts >= self.attempts:
                    self._settle(seq, "ack_timeout")
                    continue
                item.attempts += 1
                item.due = now + self.timeout
                return item.header.copy(), item.metadata, item.payload
        return None

    def ack(self, message):
        """Only durable, matching stored/duplicate receipts confirm delivery."""
        if version(message) != VERSION or message.get("type") != "ack":
            raise ValueError("v2 ACK required")
        seq = message["sequence"]
        with self.lock:
            item = self.pending.get(seq)
            if not item or not item.attempts:
                return False
            if any(type(message.get(k)) is not type(v) or message[k] != v
                   for k, v in item.header.items()):
                return False
            result = message.get("status")
            if result in ("stored", "duplicate"):
                self._settle(seq)
            else:
                return False
            return True

    def reject(self, header, reason):
        """Final local refusal, not an ACK. Transient errors use the retry deadline."""
        if reason not in ("conflict", "rejected"):
            raise ValueError("not a permanent refusal")
        with self.lock:
            seq = header["sequence"]
            item = self.pending.get(seq)
            if not item or not item.attempts or item.header != header:
                return False
            self._settle(seq, reason)
            return True

    def close(self):
        """Coordinator deadline reached. Reconcile uncertain receipts with DVR."""
        with self.lock:
            self.closed = True
            for seq in list(self.pending):
                self._settle(seq, "drain_timeout")

    def summary(self):
        with self.lock:
            return dict(last_confirmed_range=self.last_confirmed_range,
                        pending=len(self.pending), pending_bytes=self.used,
                        confirmed=self.confirmed, losses=[x.copy() for x in self.losses],
                        dvr_missed=self.dropped)
