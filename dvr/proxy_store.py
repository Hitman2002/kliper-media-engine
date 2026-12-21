"""Durable Proxy DVR: closed proxy segments with their frame maps.

Key: (recording_session_id, source, epoch, sequence); ``epoch`` is the proxy
message's ``discontinuity``. The TS file and its map are written into a private
directory, fsynced and published with one rename, so they appear together or not
at all. A pair is READY only once the catalog row exists; ``recover`` finishes
or discards what an interrupted write left behind. Nothing is ever overwritten.

The proxy encoder is not here: ``ingest(metadata, payload)`` takes the pairs of
the proxy branch (PR #14) as they come from its queue.
"""

import collections
import contextlib
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import heapq
import json
import os
from pathlib import Path
import re
import shutil
import threading
import uuid

from . import feed_journal, mpegts
from .catalog import ENDED, Conflict, now_us
from .playlist import utc_text
from .storage import fsync_directory
from .timebase import CLOCK, INT64, WRAP, AmbiguousClock, lift_stream

SOURCE = "proxy"
MAX_TS_BYTES = 16 << 20
MAX_MAP_BYTES = 4 << 20
PTS_WRAP = WRAP
CONTRACT = "2.0"
BACKENDS = ("cpu", "nvenc")  # never "auto": the choice is the coordinator's
CAPABILITIES = (
    "unwrapped_pts",
    "generation_identity",
    "start_original_pts",
    "explicit_backend",
    "ack",
    "end_status",
)
TERMINAL = ("COMPLETED", "FAILED", "UNKNOWN")
LEASE_SECONDS = 60
PRESENCE_CACHE = 8
VERIFIED_ENTRIES = 4096
MAX_SEGMENT_SECONDS = 8  # contract v2.0: a pair spans at most 8 s in each domain
ABSOLUTE_MAX_TICKS = MAX_SEGMENT_SECONDS * 90_000
LOSS_RANGES = 128  # per generation, stored
MAX_END_LOSSES = 1024  # one end message: the Proxy contract v2.0 schema limit
# The proxy may start or end this much inside the original's span.
EDGE_US = 1_000_000
# After the session ends the producer may still drain its queue.
DRAIN_US = 120_000_000
# The original branch keeps this part of the quota for itself.
QUOTA_SHARE = 0.95

SCHEMA = """
CREATE TABLE IF NOT EXISTS proxy_epochs (
  session_id TEXT NOT NULL REFERENCES sessions(id), epoch INTEGER NOT NULL,
  fps TEXT NOT NULL, original_pts INTEGER NOT NULL, elapsed_us INTEGER NOT NULL,
  frame_step INTEGER NOT NULL, mux_offset INTEGER NOT NULL,
  finished INTEGER NOT NULL DEFAULT 0, last_sequence INTEGER, failure TEXT,
  PRIMARY KEY (session_id, epoch));
CREATE TABLE IF NOT EXISTS proxy_segments (
  session_id TEXT NOT NULL REFERENCES sessions(id), epoch INTEGER NOT NULL,
  seq INTEGER NOT NULL, ts_bytes INTEGER NOT NULL, ts_sha256 TEXT NOT NULL,
  map_bytes INTEGER NOT NULL, map_sha256 TEXT NOT NULL, content_sha256 TEXT NOT NULL,
  utc_us INTEGER NOT NULL, utc_end_us INTEGER NOT NULL, duration REAL NOT NULL,
  proxy_start INTEGER NOT NULL, proxy_end INTEGER NOT NULL,
  original_start INTEGER NOT NULL, original_end INTEGER NOT NULL,
  listed INTEGER NOT NULL, created_us INTEGER NOT NULL,
  PRIMARY KEY (session_id, epoch, seq));
CREATE TABLE IF NOT EXISTS proxy_conflicts (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL, epoch INTEGER NOT NULL,
  seq INTEGER NOT NULL, ts_sha256 TEXT NOT NULL, content_sha256 TEXT NOT NULL,
  at_us INTEGER NOT NULL);
"""


MIGRATION = """
CREATE TABLE IF NOT EXISTS proxy_generations (
  session_id TEXT NOT NULL REFERENCES sessions(id), generation INTEGER NOT NULL,
  contract_version TEXT NOT NULL, original_timeline INTEGER,
  start_original_pts INTEGER, backend TEXT, active_backend TEXT, device TEXT,
  profile TEXT, fps TEXT, owner TEXT, state TEXT NOT NULL, lease_until_us INTEGER,
  reserved_us INTEGER NOT NULL, started_us INTEGER, finished_us INTEGER,
  last_sequence INTEGER, dropped INTEGER NOT NULL DEFAULT 0, last_range TEXT,
  exit_code INTEGER, failure TEXT, confirmed_end INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (session_id, generation));
CREATE TABLE IF NOT EXISTS proxy_losses (
  session_id TEXT NOT NULL, generation INTEGER NOT NULL, seq_from INTEGER NOT NULL,
  seq_to INTEGER NOT NULL, original_start INTEGER, original_end INTEGER,
  reason TEXT NOT NULL, at_us INTEGER NOT NULL,
  PRIMARY KEY (session_id, generation, seq_from));
CREATE TABLE IF NOT EXISTS proxy_drops (
  session_id TEXT NOT NULL, generation INTEGER NOT NULL, seq INTEGER NOT NULL,
  original_start INTEGER, original_end INTEGER, reason TEXT NOT NULL,
  at_us INTEGER NOT NULL, PRIMARY KEY (session_id, generation, seq));
"""

COLUMNS = (
    ("contract_version", "TEXT NOT NULL DEFAULT '1.0'"),
    ("original_timeline", "INTEGER"),
    ("unlisted_reason", "TEXT"),
)


class Rejected(ValueError):
    """The pair is not stored; `code` is stable."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def utc_us(text: str) -> int:
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise ValueError("time zone required")
    delta = moment - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def iso_us(us: int) -> str:
    """UTC with an explicit offset, as ``datetime.isoformat`` writes it (the
    Proxy's format): ``2026-01-01T00:00:00+00:00``, microseconds only when they
    are not zero. Exact for any integer."""
    return (_EPOCH + timedelta(microseconds=us)).isoformat()


_verified = collections.OrderedDict()
_verified_lock = threading.Lock()


def verified_sha256(path: Path, size: int):
    """SHA-256 of a file, or None when its size is not the expected one.

    The result is remembered per (path, size, mtime, inode): a file that was
    replaced or rewritten is read again, one that is untouched is not.
    """
    status = path.stat()  # FileNotFoundError and OSError are the caller's
    if status.st_size != size:
        return None
    key = (str(path), status.st_size, status.st_mtime_ns, status.st_ino)
    with _verified_lock:
        found = _verified.get(key)
        if found:
            _verified.move_to_end(key)
            return found
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    with _verified_lock:
        _verified[key] = digest.hexdigest()
        while len(_verified) > VERIFIED_ENTRIES:
            _verified.popitem(last=False)
    return digest.hexdigest()


def content_sha256(metadata: dict) -> str:
    """Comparison hash of a map, independent of how it was serialized."""
    text = json.dumps(
        metadata,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(text.encode()).hexdigest()


def video_units(payload: bytes):
    """Raw (pts, dts) of the video PES packets in packet order, and whether the
    first one starts on a keyframe. Nothing is sorted or de-duplicated."""
    program, units, keyframe = mpegts.Program(), [], False
    splitter = mpegts.Splitter()
    for packet in splitter.feed(payload):
        pid = mpegts.pid_of(packet)
        if program.is_table(pid):
            program.observe(packet)
        elif pid == program.video_pid and mpegts.payload_start(packet):
            found = mpegts.pes_times(packet)
            if found:
                if not units:
                    keyframe = mpegts.is_keyframe(packet, program.video_codec)
                units.append(found)
    if splitter.skipped or splitter.rest:
        raise Rejected("invalid_transport_stream")
    return units, keyframe


def video_times(payload: bytes):
    """Raw video PTS of a proxy segment and whether it starts on a keyframe."""
    units, keyframe = video_units(payload)
    return [pts for pts, _ in units], keyframe


def contract_of(metadata: dict):
    """None for the unlabelled 1.0 format, else (major, minor) of a 2.x message."""
    value = metadata.get("contract_version")
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}", value):
        raise Rejected("invalid_contract_version")
    major, minor = (int(part) for part in value.split("."))
    if major == 1:
        return None
    if major != 2:
        raise Rejected("unsupported_contract_version")
    required = metadata.get("required_capabilities", [])
    if not isinstance(required, list) or any(
        item not in CAPABILITIES for item in required
    ):
        raise Rejected("unsupported_capability")
    return major, minor


def negotiate(offer: dict) -> dict:
    """Before the first generation: agree the major version and capabilities."""
    contract_of(offer)
    if contract_of(offer) is None:
        raise Rejected("unsupported_contract_version")
    return {"contract_version": CONTRACT, "capabilities": list(CAPABILITIES)}


def _integer(value, low=0, high=INT64):
    return type(value) is int and low <= value < high


def _frames(metadata):
    frames = metadata["frames"]
    if not frames or not isinstance(frames, list):
        raise Rejected("invalid_map")
    if any(
        not isinstance(f, list) or len(f) != 3 or any(type(v) is not int for v in f)
        for f in frames
    ):
        raise Rejected("invalid_map")
    return frames


def _check_duration(metadata, span, max_ticks):
    """Strict: at most `max_ticks` of reported, mapped and media duration."""
    duration = metadata["duration"]
    if isinstance(duration, bool) or not isinstance(duration, (int, float)):
        raise Rejected("invalid_map")
    reported = round(duration * CLOCK)
    if not 0 < span <= max_ticks or not 0 < reported <= max_ticks:
        if span > 0 and reported > 0:
            raise Rejected("segment_exceeds_target_duration")
        raise Rejected("invalid_map")
    if abs(reported - span) > 1:  # one tick: the end of a rational rate is estimated
        raise Rejected("duration_does_not_match_map")


def validate_legacy(metadata: dict, payload: bytes, max_ticks: int) -> None:
    """Contract 1.0: the map must describe exactly the video in the payload."""
    try:
        if metadata["source"] != SOURCE or metadata["closed"] is not True:
            raise Rejected("not_a_closed_proxy_segment")
        for name in ("discontinuity", "sequence", "elapsed_us", "frame_step"):
            if type(metadata[name]) is not int or metadata[name] < 0:
                raise Rejected("invalid_map")
        frames, step = _frames(metadata), metadata["frame_step"]
        offset = metadata["mux_offset_ticks"]
        if not step or not str(metadata["fps"]):
            raise Rejected("invalid_map")
        for before, after in zip(frames, frames[1:]):
            if after[0] - before[0] != step or after[1] <= before[1]:
                raise Rejected("frames_not_continuous")
        if any(proxy - original != offset for _, original, proxy in frames):
            raise Rejected("mux_offset_not_constant")
        if (
            frames[0][1] != metadata["original_ticks"][0]
            or frames[0][2] != metadata["proxy_ticks"][0]
            or metadata["original_ticks"][1] <= frames[-1][1]
        ):
            raise Rejected("range_does_not_match_frames")
        _check_duration(
            metadata, metadata["proxy_ticks"][1] - metadata["proxy_ticks"][0], max_ticks
        )
        if utc_us(metadata["utc_end"]) <= utc_us(metadata["program_date_time"]):
            raise Rejected("invalid_map")
    except (KeyError, TypeError, IndexError):
        raise Rejected("invalid_map") from None
    if not 0 < len(payload) <= MAX_TS_BYTES:
        raise Rejected("invalid_transport_stream")
    times, keyframe = video_times(payload)
    if not keyframe:
        raise Rejected("no_leading_keyframe")
    if sorted(times) != [proxy % WRAP for _, _, proxy in frames]:
        raise Rejected("video_does_not_match_map")


def expected_us(metadata: dict, original_pts: int) -> int:
    """UTC of an original frame: the one formula used on both branches."""
    return (
        metadata["utc_anchor_us"]
        + metadata["elapsed_us"]
        + round((original_pts - metadata["original_pts"]) * 100 / 9)
    )


def validate_v2(metadata: dict, payload: bytes, max_ticks: int) -> None:
    """Contract 2.0: unwrapped PTS in both domains, identity, strict duration."""
    try:
        if metadata["source"] != SOURCE or metadata["closed"] is not True:
            raise Rejected("not_a_closed_proxy_segment")
        for name in (
            "discontinuity",
            "proxy_generation",
            "sequence",
            "original_timeline_id",
            "elapsed_us",
            "frame_step",
            "utc_anchor_us",
        ):
            if not _integer(metadata[name]):
                raise Rejected("invalid_map")
        for name in ("start_original_pts", "original_pts", "mux_offset_ticks"):
            if not _integer(metadata[name], -INT64, INT64):
                raise Rejected("invalid_map")
        if metadata["discontinuity"] != metadata["proxy_generation"]:
            raise Rejected("generation_identity_mismatch")
        if metadata["backend"] not in BACKENDS:
            raise Rejected("backend_not_explicit")
        if utc_us(metadata["utc_anchor"]) != metadata["utc_anchor_us"]:
            raise Rejected("utc_anchor_inconsistent")
        frames, step = _frames(metadata), metadata["frame_step"]
        offset = metadata["mux_offset_ticks"]
        if not step or not str(metadata["fps"]):
            raise Rejected("invalid_map")
        if any(not _integer(v, -INT64, INT64) for f in frames for v in f):
            raise Rejected("invalid_map")
        for before, after in zip(frames, frames[1:]):
            if after[0] - before[0] != step:
                raise Rejected("frames_not_continuous")
            if after[1] <= before[1] or after[2] <= before[2]:
                raise Rejected("frames_not_continuous")
        if any(proxy - original != offset for _, original, proxy in frames):
            raise Rejected("mux_offset_not_constant")
        original_ticks, proxy_ticks = (
            metadata["original_ticks"],
            metadata["proxy_ticks"],
        )
        if len(original_ticks) != 2 or len(proxy_ticks) != 2:
            raise Rejected("invalid_map")
        if any(not _integer(v, -INT64, INT64) for v in (*original_ticks, *proxy_ticks)):
            raise Rejected("invalid_map")
        if (
            frames[0][1] != original_ticks[0]
            or frames[0][2] != proxy_ticks[0]
            or original_ticks[1] <= frames[-1][1]
            or proxy_ticks[1] <= frames[-1][2]
        ):
            raise Rejected("range_does_not_match_frames")
        start = metadata["start_original_pts"]
        if frames[0][1] < start or (
            metadata["sequence"] == 0 and frames[0][1] != start
        ):
            raise Rejected("original_pts_domain_mismatch")
        span = proxy_ticks[1] - proxy_ticks[0]
        # Each domain is limited by itself: a valid proxy range does not make
        # an overlong original range valid, or the other way round.
        original_span = original_ticks[1] - original_ticks[0]
        if original_span > max_ticks:
            raise Rejected("segment_exceeds_target_duration")
        _check_duration(metadata, span, max_ticks)
        # The same mux offset at both ends: the two half-open ranges describe the
        # same frames. The Proxy derives both ends from one rounded step, so no
        # tolerance is needed for constant frame rates.
        if proxy_ticks[1] - original_ticks[1] != offset:
            raise Rejected("mux_offset_not_constant")
        begin = utc_us(metadata["program_date_time"])
        finish = utc_us(metadata["utc_end"])
        if abs(begin - expected_us(metadata, frames[0][1])) > 1:
            raise Rejected("utc_does_not_match_reference")
        if abs(finish - expected_us(metadata, original_ticks[1])) > 1:
            raise Rejected("utc_does_not_match_reference")
    except (KeyError, TypeError, IndexError):
        raise Rejected("invalid_map") from None
    if not 0 < len(payload) <= MAX_TS_BYTES:
        raise Rejected("invalid_transport_stream")
    units, keyframe = video_units(payload)
    if not keyframe:
        raise Rejected("no_leading_keyframe")
    try:
        lifted = [pts for pts, _ in lift_stream(units, frames[0][2])]
    except (AmbiguousClock, ValueError):
        raise Rejected("pts_domain_ambiguous") from None
    if sorted(lifted) != [proxy for _, _, proxy in frames]:
        raise Rejected("video_does_not_match_map")
    ordered = sorted(lifted)
    media = (
        ordered[-1]
        - ordered[0]
        + (ordered[-1] - ordered[-2] if len(ordered) > 1 else span)
    )
    if media > max_ticks:
        raise Rejected("segment_exceeds_target_duration")
    if abs(media - span) > 1:
        raise Rejected("duration_does_not_match_media")


def validate(metadata: dict, payload: bytes, max_ticks: int = 8 * CLOCK) -> None:
    """The map must describe exactly the video in the payload (either version).

    The contract's bound is absolute: whatever the caller passes, no domain may
    exceed ``MAX_SEGMENT_SECONDS``; a configuration can only be stricter."""
    max_ticks = min(max_ticks, ABSOLUTE_MAX_TICKS)
    if not isinstance(metadata, dict):
        raise Rejected("invalid_map")
    if contract_of(metadata) is None:
        validate_legacy(metadata, payload, max_ticks)
    else:
        validate_v2(metadata, payload, max_ticks)


def _join_ranges(into, other):
    """Widen ``into`` to cover ``other``. A gap between them means sequences
    nobody reported lost are inside now: ``coalesced`` (and it stays so)."""
    gap = other[0] - into[1]
    into[1] = max(into[1], other[1])
    if gap > 0 or "coalesced" in (into[2], other[2]):
        into[2] = "coalesced"
    else:
        into[2] = into[2] if into[2] == other[2] else "mixed"
    lows = [v for v in (into[3], other[3]) if v is not None]
    highs = [v for v in (into[4], other[4]) if v is not None]
    into[3], into[4] = (
        (min(lows) if lows else None),
        (max(highs) if highs else None),
    )


def reported_losses(items):
    """The loss ranges of one final message as validated and ordered, nothing
    merged or compacted: this, not the stored summary, is the report's identity.
    Sorted by (from, to, reason, low, high); exact duplicates count once."""
    out = set()
    for a, b, reason, low, high in items:
        if not (
            _integer(a)
            and _integer(b)
            and a < b
            and isinstance(reason, str)
            and 0 < len(reason) <= 64
        ):
            raise Rejected("invalid_status")
        out.add((a, b, reason, low, high))
    return sorted(out, key=lambda r: (r[0], r[1], r[2], str(r[3]), str(r[4])))


DIGEST_V2 = "v2:"


def end_digest(values, reported, version=2):
    """Identity of an accepted final report. v2 hashes the ranges exactly as
    sent; v1 (9d78bca, only for rows written then) hashed them after merging
    overlapping ranges, which lost differing reasons."""
    if version == 2:
        body = [values, [list(r) for r in reported]]
    else:
        body = [
            values,
            normalize_losses(reported, limit=MAX_END_LOSSES, validate=False),
        ]
    digest = hashlib.sha256(
        json.dumps(body, separators=(",", ":")).encode()
    ).hexdigest()
    return DIGEST_V2 + digest if version == 2 else digest


def normalize_losses(items, limit=LOSS_RANGES, validate=True):
    """Loss ranges ``(from, to, reason, low, high)`` as at most ``limit``
    sorted, non-overlapping ranges that cover every reported sequence.

    Touching ranges with one reason are merged first. Past the limit the two
    closest neighbours are merged until it holds, always the smallest gap first
    (a heap over a linked list: O(n log n), never quadratic). The result does
    not depend on the order of ``items``.
    """
    ranges = []
    for item in items:
        a, b, reason, low, high = item
        if validate and not (
            _integer(a)
            and _integer(b)
            and a < b
            and isinstance(reason, str)
            and 0 < len(reason) <= 64
        ):
            raise Rejected("invalid_status")
        ranges.append([a, b, reason, low, high])
    ranges.sort(key=lambda r: (r[0], r[1]))
    merged = []
    for item in ranges:
        last = merged[-1] if merged else None
        if last and (item[0] < last[1] or (item[0] == last[1] and item[2] == last[2])):
            _join_ranges(last, item)
        else:
            merged.append(item)
    count = len(merged)
    if count <= limit:
        return merged
    after = list(range(1, count)) + [-1]
    before = [-1] + list(range(count - 1))
    version = [0] * count
    alive = [True] * count
    heap = [(merged[i + 1][0] - merged[i][1], i, 0, i + 1, 0) for i in range(count - 1)]
    heapq.heapify(heap)
    while count > limit and heap:
        _, left, left_version, right, right_version = heapq.heappop(heap)
        if not (
            alive[left]
            and alive[right]
            and after[left] == right
            and version[left] == left_version
            and version[right] == right_version
        ):
            continue
        _join_ranges(merged[left], merged[right])
        alive[right] = False
        version[left] += 1
        after[left] = after[right]
        if after[left] != -1:
            before[after[left]] = left
            heapq.heappush(
                heap,
                (
                    merged[after[left]][0] - merged[left][1],
                    left,
                    version[left],
                    after[left],
                    version[after[left]],
                ),
            )
        if before[left] != -1:
            heapq.heappush(
                heap,
                (
                    merged[left][0] - merged[before[left]][1],
                    before[left],
                    version[before[left]],
                    left,
                    version[left],
                ),
            )
        count -= 1
    return [r for r, keep in zip(merged, alive) if keep]


class ProxyStore:
    """Uses the DVR catalog and session directories; one instance per process."""

    def __init__(
        self,
        catalog,
        storage,
        target_seconds=8,
        lease_seconds=LEASE_SECONDS,
        clock=now_us,
    ):
        self.catalog, self.storage, self.clock = catalog, storage, clock
        if (
            isinstance(target_seconds, bool)
            or not isinstance(target_seconds, int)
            or not 1 <= target_seconds <= MAX_SEGMENT_SECONDS
        ):
            raise ValueError(
                f"proxy target duration must be 1..{MAX_SEGMENT_SECONDS} seconds"
            )
        self.target_seconds = target_seconds
        self.max_ticks = target_seconds * CLOCK
        self.lease_us = lease_seconds * 1_000_000
        self.presence = collections.OrderedDict()
        catalog.db.executescript(SCHEMA + MIGRATION)
        if "end_digest" not in {
            r["name"]
            for r in catalog.db.execute("PRAGMA table_info(proxy_generations)")
        }:
            catalog.db.execute(
                "ALTER TABLE proxy_generations ADD COLUMN end_digest TEXT"
            )
        have = {
            r["name"] for r in catalog.db.execute("PRAGMA table_info(proxy_segments)")
        }
        for name, definition in COLUMNS:
            if name not in have:
                catalog.db.execute(
                    f"ALTER TABLE proxy_segments ADD COLUMN {name} {definition}"
                )
        # Archives written before 2.0: every epoch becomes a legacy generation.
        catalog.db.execute(
            "INSERT OR IGNORE INTO proxy_generations (session_id,generation,"
            "contract_version,fps,state,reserved_us,last_sequence,failure,confirmed_end) "
            "SELECT session_id,epoch,'1.0',fps,CASE WHEN finished=0 THEN 'RUNNING' "
            "WHEN failure IS NULL THEN 'COMPLETED' ELSE 'FAILED' END,?,last_sequence,"
            "failure,finished FROM proxy_epochs",
            (now_us(),),
        )

    def directory(self, session_id: str) -> Path:
        return self.storage.session_directory(session_id) / "proxy"

    def pair_directory(self, session_id: str, epoch: int, seq: int) -> Path:
        return self.directory(session_id) / str(epoch) / f"{seq:09d}"

    def _session(self, session_id: str) -> dict:
        session = self.catalog.session(session_id)
        if not session:
            raise Rejected("session_not_found")
        return session

    def _directories(self, *parts) -> Path:
        """Create the directories below a session durably."""
        path = self.storage.session_directory(parts[0])
        path.mkdir(exist_ok=True, mode=0o700)
        for part in parts[1:]:
            child = path / part
            if not child.is_dir():
                child.mkdir(exist_ok=True, mode=0o700)
                fsync_directory(path)
            path = child
        return path

    @contextlib.contextmanager
    def _lock(self, session_id: str):
        root = self._directories(session_id, "proxy")
        with open(root / ".lock", "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield root

    def _write_pair(self, parent: Path, name: str, payload: bytes, raw: bytes):
        temporary = parent / f".tmp-{uuid.uuid4().hex}"
        temporary.mkdir(mode=0o700)
        try:
            for filename, data in (("segment.ts", payload), ("map.json", raw)):
                with open(temporary / filename, "xb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
            fsync_directory(temporary)
            os.rename(temporary, parent / name)  # both files or neither
            fsync_directory(parent)
        except OSError:
            shutil.rmtree(temporary, ignore_errors=True)
            raise

    # Generations: registered durably before any encoder is started.

    def generation(self, session_id, generation):
        return self.catalog.one(
            "SELECT * FROM proxy_generations WHERE session_id=? AND generation=?",
            session_id,
            generation,
        )

    def generations(self, session_id):
        return self.catalog.all(
            "SELECT * FROM proxy_generations WHERE session_id=? ORDER BY generation",
            session_id,
        )

    def reserve_generation(
        self,
        session_id,
        *,
        original_timeline_id,
        start_original_pts,
        backend,
        fps=None,
        owner=None,
    ) -> int:
        """Reserve the next generation number; state STARTING. Never reused."""
        if backend not in BACKENDS:
            raise Rejected("backend_not_explicit")
        session = self._session(session_id)
        if session["state"] in ENDED:
            raise Rejected("session_not_active")
        timeline = {t["timeline"]: t for t in self.catalog.timelines(session_id)}.get(
            original_timeline_id
        )
        if not timeline:
            raise Rejected("original_timeline_unknown")
        if not _integer(start_original_pts, -INT64, INT64) or (
            start_original_pts < timeline["anchor_pts"]
        ):
            raise Rejected("start_before_original_timeline")
        with self.catalog.transaction():
            highest = self.catalog.db.execute(
                "SELECT MAX(m) FROM (SELECT MAX(generation) m FROM proxy_generations "
                "WHERE session_id=? UNION ALL SELECT MAX(epoch) FROM proxy_epochs "
                "WHERE session_id=? UNION ALL SELECT MAX(epoch) FROM proxy_segments "
                "WHERE session_id=?)",
                (session_id, session_id, session_id),
            ).fetchone()[0]
            generation = 0 if highest is None else highest + 1
            self.catalog.db.execute(
                "INSERT INTO proxy_generations (session_id,generation,contract_version,"
                "original_timeline,start_original_pts,backend,fps,owner,state,"
                "lease_until_us,reserved_us) VALUES (?,?,?,?,?,?,?,?,'STARTING',?,?)",
                (
                    session_id,
                    generation,
                    CONTRACT,
                    original_timeline_id,
                    start_original_pts,
                    backend,
                    fps or timeline["fps"] or None,
                    owner,
                    self.clock() + self.lease_us,
                    self.clock(),
                ),
            )
        return generation

    def _touch(self, session_id, generation, *, running=False, **fields):
        """The one place where a lease is checked and extended, atomically.

        Allowed only for a generation that is STARTING or RUNNING *and* whose
        lease has not run out, decided inside one immediate transaction, so a
        concurrent expiry (``recover_generations``) and a renewal cannot both
        win. Anything else raises and changes nothing, except that an expired
        lease is closed here as UNKNOWN (owner_lost) and is never extended
        retroactively. UNKNOWN, FAILED and COMPLETED never become RUNNING.
        """
        expired = False
        with self.catalog.transaction():
            row = self.generation(session_id, generation)
            if not row:
                raise Rejected("generation_not_registered")
            if row["state"] not in ("STARTING", "RUNNING"):
                raise Conflict("generation_not_active")
            now = self.clock()
            if row["lease_until_us"] is not None and row["lease_until_us"] <= now:
                self.catalog.db.execute(
                    "UPDATE proxy_generations SET state='UNKNOWN', "
                    "failure=COALESCE(failure,'owner_lost'), finished_us=?, "
                    "lease_until_us=NULL WHERE session_id=? AND generation=?",
                    (now, session_id, generation),
                )
                expired = True
            elif fields.get("active_backend") not in (None, row["backend"]):
                # The same identity check for running and renew, made before
                # anything is written: a contradicting backend changes neither
                # the lease nor the state.
                raise Rejected("backend_changed_in_generation")
            elif running:
                profile = fields["profile"]
                self.catalog.db.execute(
                    "UPDATE proxy_generations SET state='RUNNING', active_backend=?, "
                    "device=?, profile=?, started_us=COALESCE(started_us,?), "
                    "lease_until_us=? WHERE session_id=? AND generation=?",
                    (
                        fields["active_backend"] or row["active_backend"],
                        fields["device"] or row["device"],
                        json.dumps(profile, sort_keys=True)
                        if profile
                        else row["profile"],
                        now,
                        now + self.lease_us,
                        session_id,
                        generation,
                    ),
                )
            else:
                self.catalog.db.execute(
                    "UPDATE proxy_generations SET lease_until_us=? "
                    "WHERE session_id=? AND generation=?",
                    (now + self.lease_us, session_id, generation),
                )
        if expired:
            raise Conflict("lease_expired")
        return row

    def generation_running(
        self, session_id, generation, *, active_backend=None, device=None, profile=None
    ):
        """The encoder started: STARTING -> RUNNING. Repeating it while the
        generation is RUNNING and its lease is valid is only a renewal."""
        self._touch(
            session_id,
            generation,
            running=True,
            active_backend=active_backend,
            device=device,
            profile=profile,
        )

    def renew_generation(self, session_id, generation, *, active_backend=None):
        """The owner is alive; extends the lease of the active generation. A
        ``active_backend`` that contradicts the generation is refused."""
        self._touch(session_id, generation, active_backend=active_backend)

    def finish_generation(
        self,
        session_id,
        generation,
        *,
        status,
        last_sequence=None,
        dropped=0,
        last_range=None,
        exit_code=None,
        failure=None,
        confirmed_end=False,
        losses=None,
    ) -> dict:
        """Final status of a generation; possible with no pair ever stored.

        ``losses`` (ranges ``(from, to, reason, low, high)``) are stored in the
        same transaction as the state: a reader sees both or neither, and a
        refused end (conflict) stores no losses.

        Idempotent: the same status again changes nothing, a different one after
        COMPLETED or FAILED is a conflict. UNKNOWN may later become definite.
        """
        if status not in TERMINAL:
            raise Rejected("invalid_status")
        if last_sequence is not None and not _integer(last_sequence):
            raise Rejected("invalid_status")
        if not _integer(dropped) or (last_range is not None and not (
            isinstance(last_range, list)
            and len(last_range) == 2
            and all(type(v) is int for v in last_range)
        )):  # fmt: skip
            raise Rejected("invalid_status")
        if status == "COMPLETED" and not confirmed_end:
            raise Rejected("completed_requires_confirmed_end")
        self._session(session_id)
        # Before any lock is taken. ``reported`` is the message as sent
        # (validated and ordered, nothing merged): its digest is the identity of
        # the accepted report. ``prepared`` is the lossy summary for storage.
        if len(losses or []) > MAX_END_LOSSES:
            raise Rejected("invalid_status")
        reported = reported_losses(losses or [])
        prepared = normalize_losses(reported, validate=False)
        values = (
            status,
            last_sequence,
            dropped,
            json.dumps(last_range) if last_range else None,
            exit_code,
            failure,
            int(bool(confirmed_end)),
        )
        digest = end_digest(values, reported)
        with self.catalog.transaction():
            row = self.generation(session_id, generation)
            if not row:
                # A generation that never started anything (and a legacy epoch).
                self.catalog.db.execute(
                    "INSERT INTO proxy_generations (session_id,generation,"
                    "contract_version,state,reserved_us) VALUES (?,?,'1.0','RUNNING',?)",
                    (session_id, generation, now_us()),
                )
                row = self.generation(session_id, generation)
            current = (
                row["state"],
                row["last_sequence"],
                row["dropped"],
                row["last_range"],
                row["exit_code"],
                row["failure"],
                row["confirmed_end"],
            )
            if row["state"] in ("COMPLETED", "FAILED"):
                # A final report is accepted once. The same one again changes
                # nothing (no loss is rewritten); any other, including the same
                # state with other loss reasons or coverage, is a conflict. A
                # generation finished before the digest existed has none: it
                # accepts only a repeat that carries no losses.
                stored = row["end_digest"]
                if stored is not None and not stored.startswith(DIGEST_V2):
                    # Written by 9d78bca (lossy identity): compared the way it
                    # was made; the lost original is not reconstructed.
                    digest = end_digest(values, reported, version=1)
                if current != values or (
                    stored != digest if stored is not None else bool(reported)
                ):
                    raise Conflict("generation_already_finished")
                return row
            self.catalog.db.execute(
                "UPDATE proxy_generations SET state=?, last_sequence=?, dropped=?, "
                "last_range=?, exit_code=?, failure=?, confirmed_end=?, "
                "finished_us=?, lease_until_us=NULL, end_digest=? "
                "WHERE session_id=? AND generation=?",
                (*values, now_us(), digest, session_id, generation),
            )
            if prepared:
                self._store_losses(session_id, generation, prepared)
        return self.generation(session_id, generation)

    def finish_epoch(self, session_id, epoch, last_sequence, failure=None):
        """Contract 1.0 form: the producer's final status of an epoch."""
        self.finish_generation(
            session_id,
            epoch,
            status="FAILED" if failure else "COMPLETED",
            last_sequence=last_sequence,
            failure=failure,
            confirmed_end=last_sequence is not None,
        )

    def recover_generations(self, session_id, at_us=None) -> list:
        """After the owner is lost: complete pairs are catalogued, a generation
        whose lease ran out becomes UNKNOWN. Returns the generations changed."""
        self.recover(session_id)
        at_us = self.clock() if at_us is None else at_us
        changed = []
        with self.catalog.transaction():
            # Decided by the row as it is inside this transaction: a renewal
            # that committed first has moved the lease and is not overridden.
            for row in self.generations(session_id):
                if row["state"] not in ("STARTING", "RUNNING"):
                    continue
                done = self.catalog.db.execute(
                    "UPDATE proxy_generations SET state='UNKNOWN', "
                    "failure=COALESCE(failure,'owner_lost'), finished_us=?, "
                    "lease_until_us=NULL WHERE session_id=? AND generation=? "
                    "AND state IN ('STARTING','RUNNING') "
                    "AND lease_until_us IS NOT NULL AND lease_until_us<=?",
                    (at_us, session_id, row["generation"], at_us),
                )
                if done.rowcount:
                    changed.append(row["generation"])
        return changed

    def record_drop(self, session_id, generation, seq, original_range, reason):
        """A pair the producer could not deliver: its key and range are kept."""
        self.record_loss(session_id, generation, seq, seq + 1, original_range, reason)

    def record_loss(
        self, session_id, generation, seq_from, seq_to, original_range, reason
    ):
        """Sequences [seq_from, seq_to) that did not reach the store, and why."""
        low, high = original_range or (None, None)
        self.record_losses(
            session_id, generation, [(seq_from, seq_to, reason, low, high)]
        )

    def record_losses(self, session_id, generation, items):
        """Many loss ranges ``(from, to, reason, low, high)`` in one transaction.

        Stored as ranges, at most LOSS_RANGES per generation, whatever the
        number of items or the order they arrive in. See ``normalize_losses``.
        """
        prepared = normalize_losses(items)  # CPU only, before the write lock
        with self.catalog.transaction():
            self._store_losses(session_id, generation, prepared)

    def _store_losses(self, session_id, generation, prepared):
        """Inside a transaction: merge the prepared ranges (at most
        LOSS_RANGES) with the stored ones (at most LOSS_RANGES): a few hundred
        entries, so the lock is held for a bounded, short time."""
        stored = [
            [
                r["seq_from"],
                r["seq_to"],
                r["reason"],
                r["original_start"],
                r["original_end"],
            ]
            for r in self.catalog.all(
                "SELECT * FROM proxy_losses WHERE session_id=? AND generation=? "
                "ORDER BY seq_from",
                session_id,
                generation,
            )
        ]
        merged = normalize_losses([*stored, *prepared], validate=False)
        now = now_us()
        self.catalog.db.execute(
            "DELETE FROM proxy_losses WHERE session_id=? AND generation=?",
            (session_id, generation),
        )
        self.catalog.db.executemany(
            "INSERT INTO proxy_losses VALUES (?,?,?,?,?,?,?,?)",
            [
                (session_id, generation, a, b, lo, hi, why, now)
                for a, b, why, lo, hi in merged
            ],
        )

    def losses(self, session_id):
        """The recorded losses; single drops of earlier versions are included."""
        rows = self.catalog.all(
            "SELECT * FROM proxy_losses WHERE session_id=? ORDER BY generation, seq_from",
            session_id,
        )
        known = {(r["generation"], r["seq_from"]) for r in rows}
        for d in self.drops(session_id):
            if (d["generation"], d["seq"]) not in known:
                rows.append(
                    {
                        "session_id": session_id,
                        "generation": d["generation"],
                        "seq_from": d["seq"],
                        "seq_to": d["seq"] + 1,
                        "original_start": d["original_start"],
                        "original_end": d["original_end"],
                        "reason": d["reason"],
                        "at_us": d["at_us"],
                    }
                )
        return sorted(rows, key=lambda r: (r["generation"], r["seq_from"]))

    def drops(self, session_id):
        return self.catalog.all(
            "SELECT * FROM proxy_drops WHERE session_id=? ORDER BY generation, seq",
            session_id,
        )

    def feed_events(self, session_id):
        """What the recorder could not hand to the proxy branch: the legacy table
        (sessions before the feed journal) and the journal of a newer session."""
        rows = self.catalog.all(
            "SELECT * FROM proxy_feed_events WHERE session_id=? ORDER BY id",
            session_id,
        )
        session = self.catalog.session(session_id)
        if session and session.get("feed_expected") == 1:
            found = feed_journal.evidence(
                session, self.storage.session_directory(session_id)
            )
            rows += [
                {
                    "id": None,
                    "session_id": session_id,
                    "timeline": r["timeline"],
                    "kind": r["kind"],
                    "reason": r["reason"],
                    "from_pts": r["from_pts"],
                    "to_pts": r["to_pts"],
                    "at_us": r["at_us"],
                }
                for r in found["ranges"]
            ]
        return rows

    def handle(self, message: dict) -> dict:
        """The lifecycle messages of contract 2.0 (pairs go through `ingest`).

        ``open``: reserve a generation and return the authoritative reference.
        ``running``: the encoder started. ``renew``: the owner is alive.
        ``end``: final status. Both ``running`` and ``renew`` only extend the
        lease of a generation that is still active; see ``_touch``.
        """
        contract_of(message)
        if contract_of(message) is None:
            raise Rejected("unsupported_contract_version")
        kind, sid = message.get("type"), str(message.get("session"))
        if kind == "open":
            generation = self.reserve_generation(
                sid,
                original_timeline_id=message.get("original_timeline_id"),
                start_original_pts=message.get("start_original_pts"),
                backend=message.get("backend"),
                fps=message.get("fps"),
                owner=message.get("owner"),
            )
            return self.open_message(sid, generation)
        generation = message.get("proxy_generation")
        if not _integer(generation):
            raise Rejected("generation_identity_mismatch")
        row = self.generation(sid, generation)
        if not row or row["contract_version"] != CONTRACT:
            raise Rejected("generation_not_registered")
        if message.get("original_timeline_id") != row["original_timeline"]:
            raise Rejected("generation_identity_mismatch")
        if kind == "running":
            self.generation_running(
                sid,
                generation,
                active_backend=message.get("active_backend"),
                device=message.get("device"),
                profile=message.get("profile"),
            )
        elif kind == "renew":
            self.renew_generation(
                sid, generation, active_backend=message.get("active_backend")
            )
        elif kind == "end":
            losses = message.get("losses") or []
            # Bounded before anything is copied or sorted: the Proxy contract
            # v2.0 schema allows MAX_END_LOSSES ranges and the producer sends
            # at most LOSS_RANGES. A longer list is refused with no change at
            # all (the generation stays as it was); the producer recovers by
            # sending the same end with the ranges merged (see section 15).
            if not isinstance(losses, list) or len(losses) > MAX_END_LOSSES:
                raise Rejected("invalid_status")
            for item in losses:
                if not (
                    isinstance(item, list)
                    and len(item) == 3
                    and _integer(item[0])
                    and _integer(item[1])
                    and item[0] < item[1]
                    and isinstance(item[2], str)
                    and 0 < len(item[2]) <= 64
                ):
                    raise Rejected("invalid_status")
            self.finish_generation(
                sid,
                generation,
                status=message.get("status"),
                last_sequence=message.get("last_sequence"),
                dropped=message.get("dropped", 0),
                last_range=message.get("last_confirmed_range"),
                exit_code=message.get("exit_code"),
                failure=message.get("failure"),
                confirmed_end=message.get("confirmed_end", False),
                losses=[(a, b, why, None, None) for a, b, why in losses],
            )
        else:
            raise Rejected("unknown_message_type")
        return self.state_message(sid, generation)

    def open_message(self, session_id, generation) -> dict:
        row = self.generation(session_id, generation)
        timelines = self.catalog.timelines(session_id)
        timeline = {t["timeline"]: t for t in timelines}[row["original_timeline"]]
        first = timelines[0]["anchor_utc_us"]
        return {
            "contract_version": CONTRACT,
            "type": "open",
            "session": session_id,
            "proxy_generation": generation,
            "original_timeline_id": row["original_timeline"],
            "utc_anchor_us": first,
            "utc_anchor": iso_us(first),
            "original_pts": timeline["anchor_pts"],
            "elapsed_us": timeline["anchor_utc_us"] - first,
            "start_original_pts": row["start_original_pts"],
            "fps": row["fps"] or timeline["fps"],
            "backend": row["backend"],
            "state": row["state"],
        }

    def state_message(self, session_id, generation) -> dict:
        row = self.generation(session_id, generation)
        return {
            "contract_version": CONTRACT,
            "type": "state",
            "session": session_id,
            "proxy_generation": generation,
            "original_timeline_id": row["original_timeline"],
            "state": row["state"],
            "last_sequence": row["last_sequence"],
            "confirmed_end": bool(row["confirmed_end"]),
            "failure": row["failure"],
        }

    # Pairs.

    def ingest(self, metadata, payload: bytes) -> str:
        """Store one pair. Returns "stored", "duplicate" or "conflict".

        `metadata` is the proxy message (dict) or its JSON bytes, which are then
        kept unchanged. Raises Rejected, or OSError/sqlite3.Error from storage;
        in every such case the pair is not READY and shows as a gap.
        """
        return self._ingest(metadata, payload)[0]

    def ingest_ack(self, metadata, payload: bytes) -> dict:
        """Like `ingest`, but returns the acknowledgement of contract 2.0.

        It exists only once the TS, the map and the catalog row are durable; for
        a duplicate it repeats the same values. A conflict raises Rejected.
        """
        status, key, ts_hash, content, version = self._ingest(metadata, payload)
        if status == "conflict":
            raise Rejected("conflict")
        return {
            "contract_version": version,
            "type": "ack",
            "session": key[0],
            "source": SOURCE,
            "proxy_generation": key[1],
            "sequence": key[2],
            "ts_sha256": ts_hash,
            "content_sha256": content,
            "status": status,
        }

    def _ingest(self, metadata, payload: bytes):
        if isinstance(metadata, (bytes, bytearray)):
            raw = bytes(metadata)
            try:
                metadata = json.loads(raw)
            except ValueError:
                raise Rejected("invalid_map") from None
        else:
            raw = json.dumps(metadata, allow_nan=False).encode()
        if len(raw) > MAX_MAP_BYTES or not isinstance(metadata, dict):
            raise Rejected("invalid_map")
        session = self._session(str(metadata.get("session")))
        version = contract_of(metadata)
        validate(metadata, payload, self.max_ticks)
        sid = session["id"]
        epoch, seq = metadata["discontinuity"], metadata["sequence"]
        timelines = self.catalog.timelines(sid)
        if not timelines:
            raise Rejected("session_has_no_time_anchor")
        if utc_us(metadata["utc_anchor"]) != timelines[0]["anchor_utc_us"]:
            raise Rejected("utc_anchor_differs_from_session")
        if version:
            self._check_original(metadata, timelines)
        ts_hash = hashlib.sha256(payload).hexdigest()
        content = content_sha256(metadata)
        key = (sid, epoch, seq)
        label = f"{version[0]}.0" if version else "1.0"
        with self._lock(sid) as root:
            self._check_generation(sid, metadata, version)
            previous = self.row(sid, epoch, seq)
            if previous:
                if (previous["ts_sha256"], previous["content_sha256"]) != (
                    ts_hash,
                    content,
                ):
                    self._conflict(
                        root, sid, epoch, seq, payload, raw, ts_hash, content
                    )
                    return "conflict", key, ts_hash, content, label
                # The same pair again. The acknowledgement says "durable and
                # identical", so both files are proven first; if they are not
                # intact, this delivery is the proof that restores them.
                if self.status(previous) != "READY":
                    self._restore(previous, payload, raw)
                return "duplicate", key, ts_hash, content, label
            self._check_epoch(sid, metadata)
            used = self.catalog.used_bytes() + len(payload) + len(raw)
            refusal = self.storage.refusal(used)
            if not refusal and used > self.storage.quota_bytes * QUOTA_SHARE:
                refusal = "quota_exceeded"
            if refusal:
                raise Rejected(refusal)
            parent = self._directories(sid, "proxy", str(epoch))
            final = self.pair_directory(sid, epoch, seq)
            if final.exists():
                # Published but never catalogued, by an interrupted write. If it
                # is a valid pair it is the first delivery of this key and it
                # stays, whatever the retry says; otherwise it is set aside.
                first = self._leftover(sid, final)
                if first is None:
                    os.rename(final, parent / f".orphan-{uuid.uuid4().hex}")
                    fsync_directory(parent)
                    self._write_pair(parent, final.name, payload, raw)
                else:
                    stored_ts, stored_raw, stored_meta = first
                    stored_hash = hashlib.sha256(stored_ts).hexdigest()
                    stored_content = content_sha256(stored_meta)
                    self._commit(
                        stored_meta, stored_ts, stored_raw, stored_hash, stored_content
                    )
                    if (stored_hash, stored_content) != (ts_hash, content):
                        self._conflict(
                            root, sid, epoch, seq, payload, raw, ts_hash, content
                        )
                        return "conflict", key, ts_hash, content, label
                    return "stored", key, ts_hash, content, label
            else:
                self._write_pair(parent, final.name, payload, raw)
            self._commit(metadata, payload, raw, ts_hash, content)
        return "stored", key, ts_hash, content, label

    def _leftover(self, sid, directory: Path):
        """A pair that an interrupted write published without a catalog row:
        its bytes and map if it is complete and valid, else None."""
        found = self._read_pair(directory)
        if not found:
            return None
        payload, raw = found
        try:
            metadata = json.loads(raw)
            validate(metadata, payload, self.max_ticks)
            if (
                metadata["session"],
                metadata["discontinuity"],
                metadata["sequence"],
            ) != (
                sid,
                int(directory.parent.name),
                int(directory.name),
            ):
                return None
            self._check_epoch(sid, metadata)
            version = contract_of(metadata)
            if version:
                self._check_original(metadata, self.catalog.timelines(sid))
            self._check_generation(sid, metadata, version)
        except (ValueError, TypeError, KeyError):
            return None
        return payload, raw, metadata

    def _restore(self, row, payload: bytes, raw: bytes) -> None:
        """Identical redelivery of a catalogued pair whose files are damaged or
        gone. The damaged copy is kept aside; the catalog row follows the new
        map bytes (same content, possibly other formatting)."""
        sid, epoch, seq = row["session_id"], row["epoch"], row["seq"]
        parent = self._directories(sid, "proxy", str(epoch))
        final = self.pair_directory(sid, epoch, seq)
        if final.exists():
            os.rename(final, parent / f".damaged-{uuid.uuid4().hex}")
            fsync_directory(parent)
        self._write_pair(parent, final.name, payload, raw)
        self.catalog.db.execute(
            "UPDATE proxy_segments SET map_bytes=?, map_sha256=? "
            "WHERE session_id=? AND epoch=? AND seq=?",
            (len(raw), hashlib.sha256(raw).hexdigest(), sid, epoch, seq),
        )

    def _check_original(self, metadata, timelines):
        """The reference must be the recorder's own, and the frames inside it."""
        found = {t["timeline"]: t for t in timelines}.get(
            metadata["original_timeline_id"]
        )
        if not found:
            raise Rejected("original_timeline_unknown")
        if metadata["utc_anchor_us"] != timelines[0]["anchor_utc_us"]:
            raise Rejected("utc_anchor_differs_from_session")
        if (
            found["anchor_pts"] != metadata["original_pts"]
            or found["anchor_utc_us"] - timelines[0]["anchor_utc_us"]
            != metadata["elapsed_us"]
        ):
            raise Rejected("original_reference_mismatch")
        if found["fps"] and found["fps"] != metadata["fps"]:
            raise Rejected("fps_differs_from_timeline")
        if metadata["start_original_pts"] < found["anchor_pts"]:
            raise Rejected("start_before_original_timeline")
        last = metadata["frames"][-1][1]
        if any(t["timeline"] > found["timeline"] for t in timelines):
            end = self.catalog.one(
                "SELECT MAX(pts_start + CAST(duration*? AS INTEGER)) AS end FROM segments "
                "WHERE session_id=? AND timeline=?",
                CLOCK,
                metadata["session"],
                found["timeline"],
            )["end"]
            if end is not None and last >= end + CLOCK:
                raise Rejected("frame_after_original_timeline_end")

    def _check_generation(self, sid, metadata, version):
        row = self.generation(sid, metadata["discontinuity"])
        if not version:
            if row and row["contract_version"] != "1.0":
                raise Rejected("contract_version_mixed")
            return
        if not row:
            raise Rejected("generation_not_registered")
        if row["contract_version"] != CONTRACT:
            raise Rejected("contract_version_mixed")
        if (
            row["original_timeline"],
            row["start_original_pts"],
            row["backend"],
        ) != (
            metadata["original_timeline_id"],
            metadata["start_original_pts"],
            metadata["backend"],
        ):
            raise Rejected("generation_identity_mismatch")

    def _check_epoch(self, sid: str, metadata: dict) -> None:
        row = self.epoch(sid, metadata["discontinuity"])
        if row and any(
            row[column] != metadata[name]
            for column, name in (
                ("fps", "fps"),
                ("original_pts", "original_pts"),
                ("elapsed_us", "elapsed_us"),
                ("frame_step", "frame_step"),
                ("mux_offset", "mux_offset_ticks"),
            )
        ):
            raise Rejected("epoch_reference_changed")

    def _commit(self, metadata, payload, raw, ts_hash, content) -> None:
        sid, epoch, seq = (
            metadata["session"],
            metadata["discontinuity"],
            metadata["sequence"],
        )
        version = CONTRACT if contract_of(metadata) else "1.0"
        timeline = metadata.get("original_timeline_id")
        with self.catalog.transaction():
            last = self.catalog.one(
                "SELECT epoch, seq, original_timeline, original_end FROM proxy_segments "
                "WHERE session_id=? AND listed=1 ORDER BY epoch DESC, seq DESC LIMIT 1",
                sid,
            )
            # The EVENT playlist only grows at its end; late pairs stay out of it.
            reason = None
            if last and (epoch, seq) <= (last["epoch"], last["seq"]):
                reason = "late"
            elif self.final(self.catalog.session(sid)):
                reason = "playlist_closed"
            elif (
                last
                and version == CONTRACT
                and last["epoch"] != epoch
                and last["original_timeline"] == timeline
                and last["original_end"] > metadata["original_ticks"][0]
            ):
                reason = "overlaps_previous_generation"
            self.catalog.db.execute(
                "INSERT OR IGNORE INTO proxy_epochs (session_id,epoch,fps,original_pts,"
                "elapsed_us,frame_step,mux_offset) VALUES (?,?,?,?,?,?,?)",
                (
                    sid,
                    epoch,
                    metadata["fps"],
                    metadata["original_pts"],
                    metadata["elapsed_us"],
                    metadata["frame_step"],
                    metadata["mux_offset_ticks"],
                ),
            )
            self.catalog.db.execute(
                "INSERT OR IGNORE INTO proxy_generations (session_id,generation,"
                "contract_version,fps,state,reserved_us) VALUES (?,?,'1.0',?,'RUNNING',?)",
                (sid, epoch, metadata["fps"], now_us()),
            )
            self.catalog.db.execute(
                "UPDATE proxy_generations SET state='RUNNING', "
                "started_us=COALESCE(started_us,?) WHERE session_id=? AND generation=? "
                "AND state='STARTING'",
                (now_us(), sid, epoch),
            )
            self.catalog.db.execute(
                "INSERT INTO proxy_segments (session_id,epoch,seq,ts_bytes,ts_sha256,"
                "map_bytes,map_sha256,content_sha256,utc_us,utc_end_us,duration,"
                "proxy_start,proxy_end,original_start,original_end,listed,created_us,"
                "contract_version,original_timeline,unlisted_reason) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    sid,
                    epoch,
                    seq,
                    len(payload),
                    ts_hash,
                    len(raw),
                    hashlib.sha256(raw).hexdigest(),
                    content,
                    utc_us(metadata["program_date_time"]),
                    utc_us(metadata["utc_end"]),
                    metadata["duration"],
                    *metadata["proxy_ticks"],
                    *metadata["original_ticks"],
                    int(reason is None),
                    now_us(),
                    version,
                    timeline,
                    reason,
                ),
            )
            # A session archived earlier has to be copied again.
            self.catalog.db.execute(
                "UPDATE sessions SET bytes=bytes+?, archive_state=CASE archive_state "
                "WHEN 'archived' THEN 'requested' ELSE archive_state END WHERE id=?",
                (len(payload) + len(raw), sid),
            )

    def _conflict(self, root, sid, epoch, seq, payload, raw, ts_hash, content):
        known = self.catalog.one(
            "SELECT 1 FROM proxy_conflicts WHERE session_id=? AND epoch=? AND seq=? "
            "AND ts_sha256=? AND content_sha256=?",
            sid,
            epoch,
            seq,
            ts_hash,
            content,
        )
        if known:
            return
        conflict = uuid.uuid4().hex
        # Keep the rejected attempt for inspection, a few per session at most.
        if len(self.conflicts(sid)) < 8:
            self._write_pair(
                self._directories(sid, "proxy", "conflicts"), conflict, payload, raw
            )
        self.catalog.db.execute(
            "INSERT INTO proxy_conflicts VALUES (?,?,?,?,?,?,?)",
            (conflict, sid, epoch, seq, ts_hash, content, now_us()),
        )

    def final(self, session: dict) -> bool:
        """No more pairs are expected, so the playlist may be closed. This is
        not completeness: see `gaps`."""
        if session["state"] not in ENDED:
            return False
        generations = self.generations(session["id"])
        return (
            bool(generations) and all(g["state"] in TERMINAL for g in generations)
        ) or (now_us() - session["ended_us"] > DRAIN_US)

    def _read_pair(self, directory: Path):
        try:
            return (
                (directory / "segment.ts").read_bytes(),
                (directory / "map.json").read_bytes(),
            )
        except FileNotFoundError:
            return None

    def recover(self, session_id: str) -> dict:
        """After a crash: catalog complete pairs, drop unfinished writes."""
        result = {"recovered": 0, "discarded": 0, "rejected": 0}
        with self._lock(session_id) as root:
            for epoch_directory in sorted(p for p in root.iterdir() if p.is_dir()):
                if epoch_directory.name == "conflicts":
                    continue
                for entry in sorted(epoch_directory.iterdir()):
                    if entry.name.startswith(".tmp-"):
                        shutil.rmtree(entry)
                        result["discarded"] += 1
                    elif entry.name.isdigit() and not self.row(
                        session_id, int(epoch_directory.name), int(entry.name)
                    ):
                        try:
                            payload, raw = self._read_pair(entry)
                            metadata = json.loads(raw)
                            validate(metadata, payload, self.max_ticks)
                            self._check_epoch(session_id, metadata)
                            version = contract_of(metadata)
                            if version:
                                self._check_original(
                                    metadata, self.catalog.timelines(session_id)
                                )
                            self._check_generation(session_id, metadata, version)
                            self._commit(
                                metadata,
                                payload,
                                raw,
                                hashlib.sha256(payload).hexdigest(),
                                content_sha256(metadata),
                            )
                            result["recovered"] += 1
                        except (ValueError, TypeError, KeyError):
                            result["rejected"] += 1
        return result

    # Reading.

    def row(self, session_id, epoch, seq):
        return self.catalog.one(
            "SELECT * FROM proxy_segments WHERE session_id=? AND epoch=? AND seq=?",
            session_id,
            epoch,
            seq,
        )

    def rows(self, session_id):
        return self.catalog.all(
            "SELECT * FROM proxy_segments WHERE session_id=? ORDER BY epoch, seq",
            session_id,
        )

    def epoch(self, session_id, epoch):
        return self.catalog.one(
            "SELECT * FROM proxy_epochs WHERE session_id=? AND epoch=?",
            session_id,
            epoch,
        )

    def epochs(self, session_id):
        return self.catalog.all(
            "SELECT * FROM proxy_epochs WHERE session_id=? ORDER BY epoch", session_id
        )

    def conflicts(self, session_id):
        return self.catalog.all(
            "SELECT * FROM proxy_conflicts WHERE session_id=? ORDER BY at_us",
            session_id,
        )

    def status(self, row: dict) -> str:
        """READY only when both files exist and are the bytes that were
        acknowledged: size and SHA-256 are checked (a file that was not touched
        since it was last verified is not read again)."""
        directory = self.pair_directory(row["session_id"], row["epoch"], row["seq"])
        for name, size, digest, missing, damaged in (
            ("segment.ts", "ts_bytes", "ts_sha256", "MEDIA_MISSING", "MEDIA_CORRUPT"),
            ("map.json", "map_bytes", "map_sha256", "MAP_MISSING", "MAP_CORRUPT"),
        ):
            try:
                found = verified_sha256(directory / name, row[size])
            except OSError:
                return missing
            if found != row[digest]:
                return damaged
        return "READY"

    def read(self, row: dict, name: str) -> bytes:
        """ "segment.ts" or "map.json" of a catalogued pair, verified."""
        expected = row["ts_sha256" if name == "segment.ts" else "map_sha256"]
        directory = self.pair_directory(row["session_id"], row["epoch"], row["seq"])
        try:
            data = (directory / name).read_bytes()
        except FileNotFoundError:
            data = None
        if data is None or hashlib.sha256(data).hexdigest() != expected:
            raise Conflict("media_missing" if name == "segment.ts" else "map_missing")
        return data

    def resolve(self, session_id, epoch, seq, proxy_pts) -> dict:
        """The exact original frame shown at `proxy_pts`; never a nearest one."""
        row = self.row(session_id, epoch, seq)
        if not row:
            raise Conflict("segment_not_found")
        metadata = json.loads(self.read(row, "map.json"))
        for index, original, proxy in metadata["frames"]:
            if proxy == proxy_pts:
                time_us = (
                    utc_us(metadata["utc_anchor"])
                    + metadata["elapsed_us"]
                    + round((original - metadata["original_pts"]) * 100 / 9)
                )
                return {
                    "input_frame": index,
                    "original_pts": original,
                    "utc": utc_text(time_us),
                    "utc_us": time_us,
                    "contract_version": row["contract_version"],
                    "proxy_generation": epoch,
                    "original_timeline_id": row["original_timeline"],
                    "original": self.original_coverage(row, metadata, original),
                }
        raise Conflict("frame_unavailable")

    def linked_timeline(self, session_id, epoch_row) -> int | None:
        """The original timeline with the same PTS and UTC reference, if any."""
        timelines = self.catalog.timelines(session_id)
        for timeline in timelines:
            if (
                timeline["anchor_pts"] == epoch_row["original_pts"]
                and timeline["anchor_utc_us"] - timelines[0]["anchor_utc_us"]
                == epoch_row["elapsed_us"]
            ):
                return timeline["timeline"]
        return None

    def timeline_of(self, session_id, epoch_row) -> int | None:
        """Original timeline of an epoch: the recorded identity for 2.0, which
        must still carry the same reference; a matching reference for 1.0."""
        generation = self.generation(session_id, epoch_row["epoch"])
        if generation and generation["contract_version"] == CONTRACT:
            timelines = self.catalog.timelines(session_id)
            found = {t["timeline"]: t for t in timelines}.get(
                generation["original_timeline"]
            )
            if (
                found
                and found["anchor_pts"] == epoch_row["original_pts"]
                and found["anchor_utc_us"] - timelines[0]["anchor_utc_us"]
                == epoch_row["elapsed_us"]
            ):
                return found["timeline"]
            return None
        return self.linked_timeline(session_id, epoch_row)

    def original_frames(self, session_id, segment):
        """(unwrapped video PTS in an original segment, None), or (None, why).

        Remembered per file signature (size, mtime, inode): a removed, replaced
        or damaged file is noticed at the next lookup, an untouched one costs
        a stat. The segment must also be the bytes the recorder catalogued.
        """
        key = (session_id, segment["seq"])
        path = self.storage.session_directory(session_id) / segment["name"]
        try:
            status = path.stat()
        except OSError:
            self.presence.pop(key, None)
            return None, "original_media_missing"
        signature = (status.st_size, status.st_mtime_ns, status.st_ino)
        hit = self.presence.get(key)
        if hit and hit[0] == signature:
            self.presence.move_to_end(key)
            return hit[1], hit[2]
        found, problem = None, None
        try:
            data = path.read_bytes()
            if len(data) != segment["bytes"] or (
                hashlib.sha256(data).hexdigest() != segment["sha256"]
            ):
                problem = "original_media_damaged"
            else:
                units, _ = video_units(data)
                found = frozenset(
                    pts for pts, _ in lift_stream(units, segment["dts_start"])
                )
        except FileNotFoundError:
            problem = "original_media_missing"
        except (OSError, Rejected, ValueError):
            problem = "original_media_damaged"
        self.presence[key] = (signature, found, problem)
        if len(self.presence) > PRESENCE_CACHE:
            self.presence.popitem(last=False)
        return found, problem

    def original_coverage(self, row, metadata, original_pts) -> dict:
        """READY only when the timeline, the unwrapped PTS and the UTC reference
        are confirmed and the frame is in an Original DVR segment."""
        sid = row["session_id"]
        legacy = row["contract_version"] == "1.0"
        epoch = self.epoch(sid, row["epoch"])
        timeline = self.timeline_of(sid, epoch)

        def answer(status, reason, sequence=None, verification=None):
            return {
                "status": status,
                "discontinuity": timeline,
                "sequence": sequence,
                "reason": reason,
                "verification": verification,
            }

        if timeline is None:
            return answer("UNVERIFIED", "original_timeline_not_confirmed")
        covered = False
        for segment in self.catalog.all(
            "SELECT * FROM segments WHERE session_id=? AND timeline=? ORDER BY seq",
            sid,
            timeline,
        ):
            start = segment["pts_start"]
            end = start + round(segment["duration"] * CLOCK)
            if not start - CLOCK <= original_pts < end + CLOCK:
                continue  # the unwrapped values are compared as they are
            covered = True
            found, problem = self.original_frames(sid, segment)
            if found is None:
                return answer("NOT_AVAILABLE", problem, segment["seq"])
            if original_pts in found:
                return answer(
                    "READY",
                    None,
                    segment["seq"],
                    "LEGACY_CONFIRMED_BY_PRESENCE" if legacy else "CONFIRMED",
                )
        if covered:
            return answer("UNVERIFIED", "frame_not_found_in_original_segment")
        session = self.catalog.session(sid)
        later = any(t["timeline"] > timeline for t in self.catalog.timelines(sid))
        if session["state"] in ENDED or later:
            return answer("NOT_AVAILABLE", "outside_original_range")
        return answer("PENDING", "original_not_recorded_yet")

    def gaps(self, session_id) -> list:
        """Sequences [from, to) that are not stored; `to` is None if unknown.

        COMPLETED or FAILED with a confirmed end makes the sequences known: a
        missing one is a GAP, and a generation that produced nothing has none.
        UNKNOWN, and anything without a confirmed end after the session
        ended, leaves an UNKNOWN tail. Legacy 1.0 keeps its old reading.
        """
        rows = every = self.rows(session_id)
        # A pair whose files are gone or damaged is not stored for this purpose.
        damage = {}
        readable = []
        for r in rows:
            problem = self.status(r)
            if problem == "READY":
                readable.append(r)
            else:
                damage[(r["epoch"], r["seq"])] = problem.lower()
        rows = readable
        lost = collections.defaultdict(list)
        for item in self.losses(session_id):
            lost[item["generation"]].append(item)
        ended = self.catalog.session(session_id)["state"] in ENDED
        result = []

        def explain(number, low, high, default):
            """[low, high) split by the reasons the producer gave."""
            pieces, at = [], low
            for item in lost[number]:
                a, b = max(item["seq_from"], at), min(item["seq_to"], high)
                if a >= b:
                    continue
                if a > at:
                    pieces.append((at, a, default))
                pieces.append((a, b, item["reason"]))
                at = b
            if at < high:
                pieces.append((at, high, default))
            return pieces

        for generation in self.generations(session_id):
            number, state = generation["generation"], generation["state"]
            stored = [r["seq"] for r in rows if r["epoch"] == number]
            expected = 0
            for seq in stored:
                if seq > expected:
                    for missing in range(expected, seq):
                        reason = damage.get((number, missing)) or next(
                            (
                                x[2]
                                for x in explain(number, missing, missing + 1, None)
                                if x[2]
                            ),
                            None,
                        )
                        result.append(
                            (
                                number,
                                missing,
                                missing + 1,
                                "GAP",
                                reason or "not_received",
                            )
                        )
                expected = seq + 1
            last = generation["last_sequence"]
            legacy = generation["contract_version"] == "1.0"
            terminal = state in TERMINAL
            sure = self._sure(
                generation, any(r["epoch"] == number for r in every), number in lost
            )
            if last is not None and terminal and last >= expected:
                for low, high, reason in explain(
                    number,
                    expected,
                    last + 1,
                    generation["failure"] or "not_received",
                ):
                    at = low
                    for bad in sorted(
                        k for (g, k) in damage if g == number and low <= k < high
                    ):  # a damaged pair is named as such
                        if bad > at:
                            result.append((number, at, bad, "GAP", reason))
                        result.append(
                            (number, bad, bad + 1, "GAP", damage[(number, bad)])
                        )
                        at = bad + 1
                    if at < high:
                        result.append((number, at, high, "GAP", reason))
                expected = last + 1
            if legacy:
                tail = not (terminal and last is not None) and (ended or terminal)
            else:
                tail = not sure and (ended or terminal)
            if tail:
                result.append(
                    (number, expected, None, "UNKNOWN",
                     generation["failure"] or "no_final_status")
                )  # fmt: skip
        return [
            dict(zip(("discontinuity", "from_sequence", "to_sequence", "status",
                      "reason"), gap))
            for gap in result
        ]  # fmt: skip

    @staticmethod
    def _sure(generation, has_rows, has_losses) -> bool:
        """The producer's end is known: a confirmed end, or a generation that
        failed before its encoder was ever started and produced nothing (the
        producer's ``start_*`` failure with no ``running``, pair or loss)."""
        if (
            generation["state"] in ("COMPLETED", "FAILED")
            and generation["confirmed_end"]
        ):
            return True
        return (
            generation["state"] == "FAILED"
            and generation["started_us"] is None
            and generation["last_sequence"] is None
            and not has_rows
            and not has_losses
            and str(generation["failure"] or "").startswith("start_")
        )

    def proof(self, generation: dict) -> str:
        """What is known about the end of a generation.

        ACTIVE: still open. EMPTY_CONFIRMED: ended with a confirmed end, no last
        sequence, nothing stored and nothing lost, so it produced nothing.
        EMPTY_NEVER_STARTED: failed at start before any encoder ran, no end
        message needed. CONFIRMED_END / LOSSES_REPORTED: the producer's final
        word, without or with lost sequences. UNKNOWN_END: ended or lost without
        a confirmed end.
        """
        if generation["state"] in ("STARTING", "RUNNING"):
            return "ACTIVE"
        number, sid = generation["generation"], generation["session_id"]
        lost = any(r["generation"] == number for r in self.losses(sid))
        stored = any(r["epoch"] == number for r in self.rows(sid))
        if not self._sure(generation, stored, lost):
            return "UNKNOWN_END"
        if not generation["confirmed_end"]:
            return "EMPTY_NEVER_STARTED"
        if lost or generation["dropped"]:
            return "LOSSES_REPORTED"
        if generation["last_sequence"] is None and not stored:
            return "EMPTY_CONFIRMED"
        return "CONFIRMED_END"

    def time_gaps(self, session_id) -> list:
        """Original time with no readable proxy pair, in UTC microseconds.

        Numerically orderly sequences do not hide a lost interval: the distance
        between consecutive pairs is measured, also across generations.
        """
        # Every stored pair counts, listed in the playlist or not.
        rows = sorted(
            (r for r in self.rows(session_id) if self.status(r) == "READY"),
            key=lambda r: (r["utc_us"], r["epoch"], r["seq"]),
        )
        result, reach = [], None
        for row in rows:
            if reach and row["utc_us"] - reach[0] > 2000:
                result.append(
                    {
                        "from_us": reach[0],
                        "to_us": row["utc_us"],
                        "after": [reach[1], reach[2]],
                        "before": [row["epoch"], row["seq"]],
                        "same_generation": reach[1] == row["epoch"],
                    }
                )
            if not reach or row["utc_end_us"] > reach[0]:
                reach = (row["utc_end_us"], row["epoch"], row["seq"])
        # Once the session has ended, the original's own span must be covered too.
        if self.catalog.session(session_id)["state"] in ENDED:
            totals = self.catalog.totals(session_id)
            if totals["segments"]:
                low, high = totals["first_us"], totals["end_us"]
                if not rows:
                    result.append(self._edge(low, high, None, None))
                else:
                    if rows[0]["utc_us"] - low > EDGE_US:
                        result.append(self._edge(low, rows[0]["utc_us"], None, rows[0]))
                    if high - reach[0] > EDGE_US:
                        result.append(self._edge(reach[0], high, rows[-1], None))
        return result

    @staticmethod
    def _edge(low, high, before, after):
        return {
            "from_us": low,
            "to_us": high,
            "after": [before["epoch"], before["seq"]] if before else None,
            "before": [after["epoch"], after["seq"]] if after else None,
            "same_generation": False,
        }

    def complete(self, session_id) -> bool:
        """The session ended, every generation reported a confirmed end, and
        neither missing sequences, original time without proxy, nor conflicts
        remain. A closed playlist does not imply this."""
        session = self.catalog.session(session_id)
        generations = self.generations(session_id)
        return bool(
            session["state"] in ENDED
            and generations
            and all(
                self.proof(g)
                in (
                    "EMPTY_NEVER_STARTED",
                    "EMPTY_CONFIRMED",
                    "CONFIRMED_END",
                    "LOSSES_REPORTED",
                )
                for g in generations
            )
            and all(self.status(r) == "READY" for r in self.rows(session_id))
            and not self.gaps(session_id)
            and not self.time_gaps(session_id)
            and not self.conflicts(session_id)
        )
