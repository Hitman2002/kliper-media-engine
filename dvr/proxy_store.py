"""Durable Proxy DVR: closed proxy segments with their frame maps.

Key: (recording_session_id, source, epoch, sequence); ``epoch`` is the proxy
message's ``discontinuity``. The TS file and its map are written into a private
directory, fsynced and published with one rename, so they appear together or not
at all. A pair is READY only once the catalog row exists; ``recover`` finishes
or discards what an interrupted write left behind. Nothing is ever overwritten.

The proxy encoder is not here: ``ingest(metadata, payload)`` takes the pairs of
the proxy branch (PR #14) as they come from its queue.
"""

import contextlib
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import uuid

from . import mpegts
from .catalog import ENDED, Conflict, now_us
from .playlist import utc_text
from .storage import fsync_directory

SOURCE = "proxy"
MAX_TS_BYTES = 16 << 20
MAX_MAP_BYTES = 4 << 20
PTS_WRAP = 1 << 33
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


def video_times(payload: bytes):
    """Video PTS of a proxy segment and whether it starts on a keyframe."""
    program, times, keyframe = mpegts.Program(), [], False
    splitter = mpegts.Splitter()
    for packet in splitter.feed(payload):
        pid = mpegts.pid_of(packet)
        if program.is_table(pid):
            program.observe(packet)
        elif pid == program.video_pid and mpegts.payload_start(packet):
            found = mpegts.pes_times(packet)
            if found:
                if not times:
                    keyframe = mpegts.is_keyframe(packet, program.video_codec)
                times.append(found[0])
    if splitter.skipped or splitter.rest:
        raise Rejected("invalid_transport_stream")
    return times, keyframe


def validate(metadata: dict, payload: bytes) -> None:
    """The map must describe exactly the video in the payload."""
    try:
        if metadata["source"] != SOURCE or metadata["closed"] is not True:
            raise Rejected("not_a_closed_proxy_segment")
        for name in ("discontinuity", "sequence", "elapsed_us", "frame_step"):
            if type(metadata[name]) is not int or metadata[name] < 0:
                raise Rejected("invalid_map")
        frames, step = metadata["frames"], metadata["frame_step"]
        offset = metadata["mux_offset_ticks"]
        if not frames or not step or not str(metadata["fps"]):
            raise Rejected("invalid_map")
        if any(len(f) != 3 or any(type(v) is not int for v in f) for f in frames):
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
            or not 0 < metadata["duration"] <= 60
        ):
            raise Rejected("range_does_not_match_frames")
        if utc_us(metadata["utc_end"]) <= utc_us(metadata["program_date_time"]):
            raise Rejected("invalid_map")
    except (KeyError, TypeError, IndexError):
        raise Rejected("invalid_map") from None
    if not 0 < len(payload) <= MAX_TS_BYTES:
        raise Rejected("invalid_transport_stream")
    times, keyframe = video_times(payload)
    if not keyframe:
        raise Rejected("no_leading_keyframe")
    if sorted(times) != [proxy % PTS_WRAP for _, _, proxy in frames]:
        raise Rejected("video_does_not_match_map")


class ProxyStore:
    """Uses the DVR catalog and session directories; one instance per process."""

    def __init__(self, catalog, storage, target_seconds=8):
        self.catalog, self.storage = catalog, storage
        self.target_seconds = target_seconds
        catalog.db.executescript(SCHEMA)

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

    def ingest(self, metadata, payload: bytes) -> str:
        """Store one pair. Returns "stored", "duplicate" or "conflict".

        `metadata` is the proxy message (dict) or its JSON bytes, which are then
        kept unchanged. Raises Rejected, or OSError/sqlite3.Error from storage;
        in every such case the pair is not READY and shows as a gap.
        """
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
        validate(metadata, payload)
        if round(metadata["duration"]) > self.target_seconds:
            raise Rejected("segment_exceeds_target_duration")
        sid, epoch, seq = session["id"], metadata["discontinuity"], metadata["sequence"]
        timelines = self.catalog.timelines(sid)
        if not timelines:
            raise Rejected("session_has_no_time_anchor")
        if utc_us(metadata["utc_anchor"]) != timelines[0]["anchor_utc_us"]:
            raise Rejected("utc_anchor_differs_from_session")
        ts_hash = hashlib.sha256(payload).hexdigest()
        content = content_sha256(metadata)
        with self._lock(sid) as root:
            previous = self.row(sid, epoch, seq)
            if previous:
                if (previous["ts_sha256"], previous["content_sha256"]) == (
                    ts_hash,
                    content,
                ):
                    return "duplicate"
                self._conflict(root, sid, epoch, seq, payload, raw, ts_hash, content)
                return "conflict"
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
        return "stored"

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
        with self.catalog.transaction():
            last = self.catalog.one(
                "SELECT epoch, seq FROM proxy_segments WHERE session_id=? AND listed=1 "
                "ORDER BY epoch DESC, seq DESC LIMIT 1",
                sid,
            )
            # The EVENT playlist only grows at its end; late pairs stay out of it.
            listed = (
                not last or (epoch, seq) > (last["epoch"], last["seq"])
            ) and not self.final(self.catalog.session(sid))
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
                "INSERT INTO proxy_segments VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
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
                    listed,
                    now_us(),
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
        """No more pairs are expected, so the playlist may be closed."""
        if session["state"] not in ENDED:
            return False
        epochs = self.epochs(session["id"])
        return (bool(epochs) and all(e["finished"] for e in epochs)) or (
            now_us() - session["ended_us"] > DRAIN_US
        )

    def finish_epoch(self, session_id, epoch, last_sequence, failure=None):
        """Record the producer's final status, so that a missing tail is known."""
        self._session(session_id)
        self.catalog.db.execute(
            "UPDATE proxy_epochs SET finished=1, last_sequence=?, failure=? "
            "WHERE session_id=? AND epoch=?",
            (last_sequence, failure, session_id, epoch),
        )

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
                            validate(metadata, payload)
                            self._check_epoch(session_id, metadata)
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
                us = metadata["elapsed_us"] + round(
                    (original - metadata["original_pts"]) * 100 / 9
                )
                time_us = utc_us(metadata["utc_anchor"]) + us
                return {
                    "input_frame": index,
                    "original_pts": original,
                    "utc": utc_text(time_us),
                    "utc_us": time_us,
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

    def original_coverage(self, row, metadata, original_pts) -> dict:
        """Whether the Original DVR holds that frame, and in which segment."""
        sid = row["session_id"]
        timeline = self.linked_timeline(sid, self.epoch(sid, row["epoch"]))
        if timeline is None:
            return {"status": "UNVERIFIED", "discontinuity": None, "sequence": None}
        for segment in self.catalog.all(
            "SELECT * FROM segments WHERE session_id=? AND timeline=? ORDER BY seq",
            sid,
            timeline,
        ):
            start = segment["pts_start"]
            # Modulo the 33-bit clock: one side may have unwrapped it, not both.
            if (original_pts - start) % PTS_WRAP < round(segment["duration"] * 90000):
                return {
                    "status": "READY",
                    "discontinuity": timeline,
                    "sequence": segment["seq"],
                }
        session = self.catalog.session(sid)
        status = "NOT_AVAILABLE" if session["state"] in ENDED else "PENDING"
        return {"status": status, "discontinuity": timeline, "sequence": None}

    def gaps(self, session_id) -> list:
        """Sequences [from, to) that are not stored; `to` is None if unknown."""
        rows, ended = self.rows(session_id), None
        result = []
        for epoch in self.epochs(session_id):
            number = epoch["epoch"]
            stored = [r["seq"] for r in rows if r["epoch"] == number]
            expected = 0
            for seq in stored:
                if seq > expected:
                    result.append((number, expected, seq, "GAP", "not_received"))
                expected = seq + 1
            if epoch["finished"] and epoch["last_sequence"] is not None:
                if epoch["last_sequence"] >= expected:
                    result.append(
                        (number, expected, epoch["last_sequence"] + 1, "GAP",
                         epoch["failure"] or "not_received")
                    )  # fmt: skip
            else:
                if ended is None:
                    ended = self.catalog.session(session_id)["state"] in ENDED
                if ended or epoch["finished"]:
                    result.append(
                        (number, expected, None, "UNKNOWN",
                         epoch["failure"] or "no_final_status")
                    )  # fmt: skip
        return [
            dict(zip(("discontinuity", "from_sequence", "to_sequence", "status",
                      "reason"), gap))
            for gap in result
        ]  # fmt: skip
