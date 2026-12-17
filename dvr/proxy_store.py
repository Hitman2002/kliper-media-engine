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
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import uuid

from . import mpegts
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
        _check_duration(metadata, span, max_ticks)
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
    """The map must describe exactly the video in the payload (either version)."""
    if not isinstance(metadata, dict):
        raise Rejected("invalid_map")
    if contract_of(metadata) is None:
        validate_legacy(metadata, payload, max_ticks)
    else:
        validate_v2(metadata, payload, max_ticks)


class ProxyStore:
    """Uses the DVR catalog and session directories; one instance per process."""

    def __init__(self, catalog, storage, target_seconds=8, lease_seconds=LEASE_SECONDS):
        self.catalog, self.storage = catalog, storage
        self.target_seconds = target_seconds
        self.max_ticks = target_seconds * CLOCK
        self.lease_us = lease_seconds * 1_000_000
        self.presence = collections.OrderedDict()
        catalog.db.executescript(SCHEMA + MIGRATION)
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
                    now_us() + self.lease_us,
                    now_us(),
                ),
            )
        return generation

    def generation_running(
        self, session_id, generation, *, active_backend=None, device=None, profile=None
    ):
        """The encoder started: STARTING -> RUNNING (repeating it is harmless)."""
        row = self._open_generation(session_id, generation)
        if active_backend not in (None, row["backend"]):
            raise Rejected("backend_changed_in_generation")
        self.catalog.db.execute(
            "UPDATE proxy_generations SET state='RUNNING', active_backend=?, device=?, "
            "profile=?, started_us=COALESCE(started_us,?), lease_until_us=? "
            "WHERE session_id=? AND generation=?",
            (
                active_backend or row["active_backend"],
                device or row["device"],
                json.dumps(profile, sort_keys=True) if profile else row["profile"],
                now_us(),
                now_us() + self.lease_us,
                session_id,
                generation,
            ),
        )

    def renew_generation(self, session_id, generation):
        """The owner is alive; extends the lease."""
        self._open_generation(session_id, generation)
        self.catalog.db.execute(
            "UPDATE proxy_generations SET lease_until_us=? "
            "WHERE session_id=? AND generation=?",
            (now_us() + self.lease_us, session_id, generation),
        )

    def _open_generation(self, session_id, generation):
        row = self.generation(session_id, generation)
        if not row:
            raise Rejected("generation_not_registered")
        if row["state"] in ("COMPLETED", "FAILED"):
            raise Conflict("generation_finished")
        return row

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
    ) -> dict:
        """Final status of a generation; possible with no pair ever stored.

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
        values = (
            status,
            last_sequence,
            dropped,
            json.dumps(last_range) if last_range else None,
            exit_code,
            failure,
            int(bool(confirmed_end)),
        )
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
                if current != values:
                    raise Conflict("generation_already_finished")
            else:
                self.catalog.db.execute(
                    "UPDATE proxy_generations SET state=?, last_sequence=?, dropped=?, "
                    "last_range=?, exit_code=?, failure=?, confirmed_end=?, "
                    "finished_us=?, lease_until_us=NULL WHERE session_id=? AND generation=?",
                    (*values, now_us(), session_id, generation),
                )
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
        at_us = now_us() if at_us is None else at_us
        changed = []
        with self.catalog.transaction():
            for row in self.generations(session_id):
                if (
                    row["state"] in ("STARTING", "RUNNING")
                    and row["lease_until_us"] is not None
                    and row["lease_until_us"] <= at_us
                ):
                    self.catalog.db.execute(
                        "UPDATE proxy_generations SET state='UNKNOWN', "
                        "failure=COALESCE(failure,'owner_lost'), finished_us=?, "
                        "lease_until_us=NULL WHERE session_id=? AND generation=?",
                        (at_us, session_id, row["generation"]),
                    )
                    changed.append(row["generation"])
        return changed

    def record_drop(self, session_id, generation, seq, original_range, reason):
        """A pair the producer could not deliver: its key and range are kept."""
        low, high = original_range or (None, None)
        self.catalog.db.execute(
            "INSERT OR IGNORE INTO proxy_drops VALUES (?,?,?,?,?,?,?)",
            (session_id, generation, seq, low, high, reason, now_us()),
        )

    def drops(self, session_id):
        return self.catalog.all(
            "SELECT * FROM proxy_drops WHERE session_id=? ORDER BY generation, seq",
            session_id,
        )

    def handle(self, message: dict) -> dict:
        """The lifecycle messages of contract 2.0 (pairs go through `ingest`).

        ``open``: reserve a generation and return the authoritative reference.
        ``running``: the encoder started. ``end``: final status.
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
        elif kind == "end":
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
            "utc_anchor": utc_text(first),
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
                if (previous["ts_sha256"], previous["content_sha256"]) == (
                    ts_hash,
                    content,
                ):
                    return "duplicate", key, ts_hash, content, label
                self._conflict(root, sid, epoch, seq, payload, raw, ts_hash, content)
                return "conflict", key, ts_hash, content, label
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
                # Published but never catalogued: the retry must be identical.
                stored = self._read_pair(final)
                if not stored or stored[0] != payload or stored[1] != raw:
                    os.rename(final, parent / f".orphan-{uuid.uuid4().hex}")
                    self._write_pair(parent, final.name, payload, raw)
            else:
                self._write_pair(parent, final.name, payload, raw)
            self._commit(metadata, payload, raw, ts_hash, content)
        return "stored", key, ts_hash, content, label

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
        """Cheap check for listings; reading a map or media verifies the hash."""
        directory = self.pair_directory(row["session_id"], row["epoch"], row["seq"])
        for name, size, status in (
            ("segment.ts", row["ts_bytes"], "MEDIA_MISSING"),
            ("map.json", row["map_bytes"], "MAP_MISSING"),
        ):
            try:
                if (directory / name).stat().st_size != size:
                    return status
            except FileNotFoundError:
                return status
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

    def original_pts(self, session_id, segment):
        """Unwrapped video PTS present in an original segment, or None."""
        key = (session_id, segment["seq"])
        if key in self.presence:
            self.presence.move_to_end(key)
            return self.presence[key]
        path = self.storage.session_directory(session_id) / segment["name"]
        try:
            units, _ = video_units(path.read_bytes())
            found = frozenset(
                pts for pts, _ in lift_stream(units, segment["dts_start"])
            )
        except (OSError, Rejected, ValueError):
            return None
        self.presence[key] = found
        if len(self.presence) > PRESENCE_CACHE:
            self.presence.popitem(last=False)
        return found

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
            found = self.original_pts(sid, segment)
            if found is None:
                return answer("NOT_AVAILABLE", "original_media_missing", segment["seq"])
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
        rows = self.rows(session_id)
        dropped = {(d["generation"], d["seq"]): d for d in self.drops(session_id)}
        ended = self.catalog.session(session_id)["state"] in ENDED
        result = []
        for generation in self.generations(session_id):
            number, state = generation["generation"], generation["state"]
            stored = [r["seq"] for r in rows if r["epoch"] == number]
            expected = 0
            for seq in stored:
                if seq > expected:
                    for missing in range(expected, seq):
                        reason = (dropped.get((number, missing)) or {}).get("reason")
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
            sure = state in ("COMPLETED", "FAILED") and generation["confirmed_end"]
            if last is not None and terminal and last >= expected:
                result.append(
                    (number, expected, last + 1, "GAP",
                     generation["failure"] or "not_received")
                )  # fmt: skip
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

    def time_gaps(self, session_id) -> list:
        """Original time with no readable proxy pair, in UTC microseconds.

        Numerically orderly sequences do not hide a lost interval: the distance
        between consecutive pairs is measured, also across generations.
        """
        # Every stored pair counts, listed in the playlist or not.
        rows = sorted(
            self.rows(session_id), key=lambda r: (r["utc_us"], r["epoch"], r["seq"])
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
                g["state"] in ("COMPLETED", "FAILED") and g["confirmed_end"]
                for g in generations
            )
            and not self.gaps(session_id)
            and not self.time_gaps(session_id)
            and not self.conflicts(session_id)
        )
