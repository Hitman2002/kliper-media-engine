"""SQLite catalog of recording sessions, owned by the DVR module.

It is separate from the control-plane PostgreSQL schema on purpose; the proposed
mapping is in docs/dvr-architecture.md. Times are UTC microseconds.
"""

import contextlib
import json
import sqlite3
import time
import uuid

ACTIVE = ("pending", "waiting_signal", "recording", "stopping")
ENDED = ("completed", "failed")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY, channel_id TEXT NOT NULL, external_event_id TEXT,
  assignment_id TEXT, state TEXT NOT NULL, health TEXT NOT NULL DEFAULT 'ok',
  created_us INTEGER NOT NULL, started_us INTEGER, ended_us INTEGER,
  stop_requested INTEGER NOT NULL DEFAULT 0, target_duration INTEGER, error TEXT,
  archive_state TEXT NOT NULL DEFAULT 'none', archive_error TEXT, proxy_dvr_url TEXT,
  bytes INTEGER NOT NULL DEFAULT 0, feed_expected INTEGER, feed_token BLOB,
  feed_journal TEXT, feed_closed INTEGER NOT NULL DEFAULT 0, feed_final_crc INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_session ON sessions(channel_id)
  WHERE state IN ('pending','waiting_signal','recording','stopping');
CREATE TABLE IF NOT EXISTS segments (
  session_id TEXT NOT NULL REFERENCES sessions(id), seq INTEGER NOT NULL,
  timeline INTEGER NOT NULL, name TEXT NOT NULL, bytes INTEGER NOT NULL,
  sha256 TEXT NOT NULL, duration REAL NOT NULL, pts_start INTEGER NOT NULL,
  dts_start INTEGER NOT NULL, utc_us INTEGER NOT NULL, ingest_us INTEGER NOT NULL,
  discontinuity INTEGER NOT NULL, independent INTEGER NOT NULL,
  PRIMARY KEY (session_id, seq));
CREATE TABLE IF NOT EXISTS timelines (
  session_id TEXT NOT NULL, timeline INTEGER NOT NULL, anchor_utc_us INTEGER NOT NULL,
  anchor_pts INTEGER NOT NULL, fps TEXT NOT NULL, PRIMARY KEY (session_id, timeline));
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, next_seq INTEGER NOT NULL,
  reason TEXT NOT NULL, at_us INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS proxy_feed_events (
  id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, timeline INTEGER,
  kind TEXT NOT NULL, reason TEXT NOT NULL, from_pts INTEGER, to_pts INTEGER,
  at_us INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS operations (
  id TEXT PRIMARY KEY, actor TEXT NOT NULL, idempotency_key TEXT NOT NULL,
  request TEXT NOT NULL, kind TEXT NOT NULL, channel_id TEXT NOT NULL,
  session_id TEXT NOT NULL, status TEXT NOT NULL, error TEXT, created_us INTEGER NOT NULL,
  UNIQUE (actor, idempotency_key));
CREATE TABLE IF NOT EXISTS recorders (
  channel_id TEXT PRIMARY KEY, heartbeat_us INTEGER NOT NULL, stats TEXT NOT NULL);
"""


class Conflict(Exception):
    """A request that the current state does not allow; `code` is stable."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def now_us() -> int:
    return time.time_ns() // 1000


class Catalog:
    """One SQLite connection. Every process and API request opens its own."""

    def __init__(self, path):
        self.db = sqlite3.connect(
            path, timeout=5, isolation_level=None, check_same_thread=False
        )
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(SCHEMA)
        self._migrate()

    # Columns added after the first release. Existing rows keep NULL in
    # feed_expected, which means "legacy session" (no feed journal ever); only
    # sessions created by this code are inserted with 0 or 1.
    FEED_COLUMNS = (
        ("feed_expected", "INTEGER"),
        ("feed_token", "BLOB"),
        ("feed_journal", "TEXT"),
        ("feed_closed", "INTEGER NOT NULL DEFAULT 0"),
        ("feed_final_crc", "INTEGER"),
    )

    def _migrate(self):
        have = {r["name"] for r in self.db.execute("PRAGMA table_info(sessions)")}
        for name, definition in self.FEED_COLUMNS:
            if name not in have:
                try:
                    self.db.execute(
                        f"ALTER TABLE sessions ADD COLUMN {name} {definition}"
                    )
                except sqlite3.OperationalError:  # another process added it first
                    if name not in {
                        r["name"]
                        for r in self.db.execute("PRAGMA table_info(sessions)")
                    }:
                        raise

    def close(self):
        self.db.close()

    @contextlib.contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def one(self, sql, *args):
        row = self.db.execute(sql, args).fetchone()
        return dict(row) if row else None

    def all(self, sql, *args):
        return [dict(row) for row in self.db.execute(sql, args)]

    def session(self, session_id):
        return self.one("SELECT * FROM sessions WHERE id=?", session_id)

    def active_session(self, channel_id):
        return self.one(
            "SELECT * FROM sessions WHERE channel_id=? AND state IN (?,?,?,?)",
            channel_id,
            *ACTIVE,
        )

    def segments(self, session_id):
        return self.all(
            "SELECT * FROM segments WHERE session_id=? ORDER BY seq", session_id
        )

    def timelines(self, session_id):
        return self.all(
            "SELECT * FROM timelines WHERE session_id=? ORDER BY timeline", session_id
        )

    def events(self, session_id):
        return self.all(
            "SELECT * FROM events WHERE session_id=? ORDER BY id", session_id
        )

    def totals(self, session_id):
        return self.one(
            "SELECT COUNT(*) AS segments, COALESCE(SUM(bytes),0) AS bytes, "
            "COALESCE(SUM(duration),0) AS duration, MIN(utc_us) AS first_us, "
            "MAX(utc_us + CAST(duration*1000000 AS INTEGER)) AS end_us "
            "FROM segments WHERE session_id=?",
            session_id,
        )

    def used_bytes(self) -> int:
        return self.db.execute(
            "SELECT COALESCE(SUM(bytes),0) FROM sessions"
        ).fetchone()[0]

    # Operations requested through the API.

    def _operation(self, actor, key, request, kind, channel_id, session_id, status):
        operation = str(uuid.uuid4())
        self.db.execute(
            "INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,NULL,?)",
            (
                operation,
                actor,
                key,
                request,
                kind,
                channel_id,
                session_id,
                status,
                now_us(),
            ),
        )
        return operation

    def _replay(self, actor, key, request):
        row = self.one(
            "SELECT * FROM operations WHERE actor=? AND idempotency_key=?", actor, key
        )
        if row and row["request"] != request:
            raise Conflict("idempotency_key_reused")
        return row

    def request(self, actor: str, key: str, kind: str, body: dict) -> dict:
        """Apply one idempotent start, stop or archive request."""
        request = json.dumps([kind, body], sort_keys=True)
        with self.transaction():
            row = self._replay(actor, key, request)
            if row:
                return row
            status = "pending"
            if kind == "start":
                channel_id, session_id = body["channel_id"], str(uuid.uuid4())
                if self.active_session(channel_id):
                    raise Conflict("recording_already_active")
                self.db.execute(
                    "INSERT INTO sessions (id,channel_id,external_event_id,assignment_id,state,"
                    "created_us,feed_expected) VALUES (?,?,?,?,'pending',?,0)",
                    (
                        session_id,
                        channel_id,
                        body.get("external_event_id"),
                        body.get("assignment_id"),
                        now_us(),
                    ),
                )
            else:
                session = self.session(body["session_id"])
                if (
                    not session
                    or body.get("channel_id", session["channel_id"])
                    != session["channel_id"]
                ):
                    raise Conflict("session_not_found")
                channel_id, session_id = session["channel_id"], session["id"]
                if kind == "stop":
                    if session["state"] in ENDED:
                        status = "succeeded"
                    else:
                        self.db.execute(
                            "UPDATE sessions SET stop_requested=1, state='stopping' "
                            "WHERE id=?",
                            (session_id,),
                        )
                elif session["state"] not in ENDED:
                    raise Conflict("recording_active")
                elif session["archive_state"] == "archived":
                    status = "succeeded"
                else:
                    self.db.execute(
                        "UPDATE sessions SET archive_state='requested', "
                        "archive_error=NULL WHERE id=?",
                        (session_id,),
                    )
            operation = self._operation(
                actor, key, request, kind, channel_id, session_id, status
            )
        return self.operation(operation)

    def operation(self, operation_id):
        return self.one("SELECT * FROM operations WHERE id=?", operation_id)

    def finish_operations(self, session_id, kind, error=None):
        self.db.execute(
            "UPDATE operations SET status=?, error=? WHERE session_id=? AND kind=? "
            "AND status='pending'",
            ("failed" if error else "succeeded", error, session_id, kind),
        )
