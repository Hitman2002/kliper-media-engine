"""DVR REST API and playback, a separate FastAPI app from the channel manager.

Run: ``KLIPER_DVR_CONFIG=F uvicorn --factory dvr.api:create_app``
"""

from datetime import datetime
from hashlib import sha256
from hmac import compare_digest
import json
import os
import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from .catalog import ENDED, Catalog, Conflict, now_us
from .playlist import render, utc_text
from .settings import Settings
from .storage import Storage

SEGMENT_NAME = re.compile(r"seg_\d{8}\.ts")
HEARTBEAT_STALE_US = 5_000_000
SIGNAL_STALE_US = 3_000_000


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StartRequest(Strict):
    external_event_id: str | None = Field(None, max_length=128)
    assignment_id: UUID | None = None


class StopRequest(Strict):
    session_id: UUID


class ProxyLocation(Strict):
    playlist_url: str | None = Field(
        None, max_length=2048, pattern=r"^https?://[^\s]+$"
    )


class Accepted(Strict):
    operation_id: str
    session_id: str
    status: Literal["pending", "succeeded", "failed"]
    status_url: str


def _text(us):
    return None if us is None else utc_text(us)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.load(os.environ["KLIPER_DVR_CONFIG"])
    storage = Storage(settings.root, settings.quota_bytes, settings.min_free_bytes)
    Catalog(storage.catalog_path).close()
    app = FastAPI(title="Kliper DVR", version="1.0.0")
    bearer = HTTPBearer(auto_error=False, scheme_name="KliperBearer")

    def database():
        catalog = Catalog(storage.catalog_path)
        try:
            yield catalog
        finally:
            catalog.close()

    Db = Annotated[Catalog, Depends(database)]

    def reader(auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        if auth:
            digest = sha256(auth.credentials.encode()).hexdigest()
            for item in settings.credentials:
                if compare_digest(item["digest"], digest):
                    return item
        raise HTTPException(
            401, {"code": "unauthenticated"}, {"WWW-Authenticate": "Bearer"}
        )

    def manager(actor: Annotated[dict, Depends(reader)]):
        if actor["role"] != "manage":
            raise HTTPException(403, {"code": "forbidden"})
        return actor

    Reader = Depends(reader)
    Manager = Annotated[dict, Depends(manager)]
    Key = Annotated[UUID, Header(alias="Idempotency-Key")]

    @app.exception_handler(Conflict)
    async def conflict(_request, error: Conflict):
        status = 404 if error.code == "session_not_found" else 409
        return JSONResponse({"detail": {"code": error.code}}, status_code=status)

    def channel_or_404(channel_id: UUID) -> str:
        if str(channel_id) not in settings.channels:
            raise HTTPException(404, {"code": "channel_not_found"})
        return str(channel_id)

    def session_or_404(catalog, session_id: UUID) -> dict:
        session = catalog.session(str(session_id))
        if not session:
            raise HTTPException(404, {"code": "session_not_found"})
        return session

    def original_url(session_id):
        return f"{settings.public_base_url}/dvr/{session_id}/index.m3u8"

    def view(catalog, session: dict) -> dict:
        totals = catalog.totals(session["id"])
        events = catalog.events(session["id"])
        return {
            "recording_session_id": session["id"],
            "channel_id": session["channel_id"],
            "external_event_id": session["external_event_id"],
            "assignment_id": session["assignment_id"],
            "state": session["state"],
            "health": session["health"],
            "created_at": _text(session["created_us"]),
            "started_at": _text(session["started_us"]),
            "ended_at": _text(session["ended_us"]),
            "available_from": _text(totals["first_us"]),
            "available_until": _text(totals["end_us"]),
            "duration_seconds": round(totals["duration"], 3),
            "size_bytes": totals["bytes"],
            "segment_count": totals["segments"],
            "storage": {"profile": "local", "key": f"sessions/{session['id']}"},
            "original_dvr_url": original_url(session["id"])
            if totals["segments"]
            else None,
            "proxy_dvr_url": session["proxy_dvr_url"],
            "discontinuities": [
                {
                    "before_sequence": e["next_seq"],
                    "reason": e["reason"],
                    "at": _text(e["at_us"]),
                }
                for e in events
            ],
            "has_gaps": bool(events),
            "error": session["error"],
            "archive": {
                "state": session["archive_state"],
                "error": session["archive_error"],
            },
        }

    def submit(catalog, actor, key, kind, body) -> Accepted:
        operation = catalog.request(actor["actor"], str(key), kind, body)
        return Accepted(
            operation_id=operation["id"],
            session_id=operation["session_id"],
            status=operation["status"],
            status_url=f"/api/v1/dvr/operations/{operation['id']}",
        )

    @app.post("/api/v1/channels/{channel_id}/recording/start", status_code=202)
    def start(
        channel_id: UUID, body: StartRequest, catalog: Db, actor: Manager, key: Key
    ):
        channel = channel_or_404(channel_id)
        request = {
            "channel_id": channel,
            "external_event_id": body.external_event_id,
            "assignment_id": str(body.assignment_id) if body.assignment_id else None,
        }
        refusal = storage.refusal(catalog.used_bytes())
        if refusal:
            # A replay of an accepted start stays accepted.
            previous = catalog.one(
                "SELECT 1 FROM operations WHERE actor=? AND idempotency_key=?",
                actor["actor"],
                str(key),
            )
            if not previous:
                raise HTTPException(507, {"code": refusal})
        return submit(catalog, actor, key, "start", request)

    @app.post("/api/v1/channels/{channel_id}/recording/stop", status_code=202)
    def stop(
        channel_id: UUID, body: StopRequest, catalog: Db, actor: Manager, key: Key
    ):
        return submit(
            catalog,
            actor,
            key,
            "stop",
            {
                "channel_id": channel_or_404(channel_id),
                "session_id": str(body.session_id),
            },
        )

    @app.get("/api/v1/channels/{channel_id}/recording", dependencies=[Reader])
    def status(channel_id: UUID, catalog: Db):
        channel = channel_or_404(channel_id)
        session = catalog.active_session(channel)
        row = catalog.one("SELECT * FROM recorders WHERE channel_id=?", channel)
        stats = json.loads(row["stats"]) if row else {}
        alive = bool(row) and now_us() - row["heartbeat_us"] < HEARTBEAT_STALE_US
        return {
            "channel_id": channel,
            "recorder_alive": alive,
            "gateway_connected": alive and stats.get("connected", False),
            "signal_present": alive
            and now_us() - stats.get("last_data_us", 0) < SIGNAL_STALE_US,
            "recorder": stats,
            "active_session": view(catalog, session) if session else None,
        }

    @app.get("/api/v1/sessions", dependencies=[Reader])
    def sessions(
        catalog: Db,
        channel_id: UUID | None = None,
        external_event_id: str | None = None,
        state: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ):
        sql, args = "SELECT * FROM sessions WHERE 1=1", []
        for column, value in (
            ("channel_id", str(channel_id) if channel_id else None),
            ("external_event_id", external_event_id),
            ("state", state),
        ):
            if value is not None:
                sql += f" AND {column}=?"
                args.append(value)
        rows = catalog.all(
            sql + " ORDER BY created_us DESC LIMIT ? OFFSET ?",
            *args,
            min(max(limit, 1), 500),
            max(offset, 0),
        )
        return {"sessions": [view(catalog, row) for row in rows]}

    @app.get("/api/v1/sessions/{session_id}", dependencies=[Reader])
    def session(session_id: UUID, catalog: Db):
        return view(catalog, session_or_404(catalog, session_id))

    @app.get("/api/v1/sessions/{session_id}/hls/dvr", dependencies=[Reader])
    def dvr_url(session_id: UUID, catalog: Db):
        row = session_or_404(catalog, session_id)
        totals = catalog.totals(row["id"])
        if not totals["segments"]:
            raise HTTPException(409, {"code": "no_segment_available"})
        return {
            "kind": "dvr",
            "channel_id": row["channel_id"],
            "session_id": row["id"],
            "recording_state": row["state"],
            "available_from": _text(totals["first_us"]),
            "available_until": _text(totals["end_us"]),
            "playlist_url": original_url(row["id"]),
            "proxy_playlist_url": row["proxy_dvr_url"],
        }

    @app.get("/api/v1/sessions/{session_id}/segments", dependencies=[Reader])
    def segments(
        session_id: UUID,
        catalog: Db,
        start: datetime | None = None,
        end: datetime | None = None,
    ):
        """Completed original segments overlapping [start, end), for the Clipper."""
        row = session_or_404(catalog, session_id)
        if any(value is not None and value.tzinfo is None for value in (start, end)):
            raise HTTPException(422, {"code": "time_zone_required"})
        low = int(start.timestamp() * 1e6) if start else None
        high = int(end.timestamp() * 1e6) if end else None
        chosen = [
            s
            for s in catalog.segments(row["id"])
            if (low is None or s["utc_us"] + s["duration"] * 1e6 > low)
            and (high is None or s["utc_us"] < high)
        ]
        used = {s["timeline"] for s in chosen}
        timelines = catalog.timelines(row["id"])
        # One UTC anchor per session; every timeline is placed relative to it.
        anchor = timelines[0]["anchor_utc_us"] if timelines else None
        return {
            "recording_session_id": row["id"],
            "recording_state": row["state"],
            "utc_anchor": _text(anchor),
            "timelines": [
                {
                    "discontinuity": t["timeline"],
                    "original_pts": t["anchor_pts"],
                    "elapsed_us": t["anchor_utc_us"] - anchor,
                    "fps": t["fps"],
                }
                for t in timelines
                if t["timeline"] in used
            ],
            "segments": [
                {
                    "sequence": s["seq"],
                    "discontinuity_index": s["timeline"],
                    "url": f"{settings.public_base_url}/dvr/{row['id']}/{s['name']}",
                    "utc_start": utc_text(s["utc_us"]),
                    "utc_start_us": s["utc_us"],
                    "ingest_utc_us": s["ingest_us"],
                    "duration_seconds": s["duration"],
                    "pts_start": s["pts_start"],
                    "dts_start": s["dts_start"],
                    "size_bytes": s["bytes"],
                    "sha256": s["sha256"],
                    "discontinuity": bool(s["discontinuity"]),
                    "independent": bool(s["independent"]),
                }
                for s in chosen
            ],
        }

    @app.put("/api/v1/sessions/{session_id}/proxy", status_code=204)
    def proxy(session_id: UUID, body: ProxyLocation, catalog: Db, actor: Manager):
        row = session_or_404(catalog, session_id)
        catalog.db.execute(
            "UPDATE sessions SET proxy_dvr_url=? WHERE id=?",
            (body.playlist_url, row["id"]),
        )

    @app.post("/api/v1/sessions/{session_id}/archive", status_code=202)
    def archive(session_id: UUID, catalog: Db, actor: Manager, key: Key):
        if not settings.archive_root:
            raise HTTPException(409, {"code": "archive_not_configured"})
        return submit(catalog, actor, key, "archive", {"session_id": str(session_id)})

    @app.get("/api/v1/sessions/{session_id}/archive", dependencies=[Reader])
    def archive_status(session_id: UUID, catalog: Db):
        row = session_or_404(catalog, session_id)
        return {
            "recording_session_id": row["id"],
            "state": row["archive_state"],
            "error": row["archive_error"],
        }

    @app.get("/api/v1/storage", dependencies=[Reader])
    def storage_status(catalog: Db):
        used = catalog.used_bytes()
        cutoff = now_us() - settings.retention_days * 86_400_000_000
        # A report only: nothing is deleted. Active and unarchived sessions never qualify.
        eligible = [
            r["id"]
            for r in catalog.all(
                "SELECT id FROM sessions WHERE state IN (?,?) AND archive_state='archived' "
                "AND ended_us<?",
                *ENDED,
                cutoff,
            )
        ]
        return {
            "used_bytes": used,
            "quota_bytes": settings.quota_bytes,
            "free_bytes": storage.free_bytes(),
            "reserve_bytes": settings.min_free_bytes,
            "accepting": storage.refusal(used) is None,
            "refusal": storage.refusal(used),
            "retention_days": settings.retention_days,
            "retention_eligible_sessions": eligible,
        }

    @app.get("/api/v1/dvr/operations/{operation_id}", dependencies=[Reader])
    def operation(operation_id: UUID, catalog: Db):
        row = catalog.operation(str(operation_id))
        if not row:
            raise HTTPException(404, {"code": "operation_not_found"})
        return {
            "operation_id": row["id"],
            "kind": row["kind"],
            "status": row["status"],
            "error": row["error"],
            "channel_id": row["channel_id"],
            "session_id": row["session_id"],
            "created_at": _text(row["created_us"]),
        }

    def intact(session_id, segment) -> bool:
        try:
            return (
                storage.session_directory(session_id) / segment["name"]
            ).stat().st_size == segment["bytes"]
        except FileNotFoundError:
            return False

    @app.get("/dvr/{session_id}/index.m3u8", dependencies=[Reader])
    def playlist(session_id: UUID, catalog: Db):
        # One read transaction: state and segments belong to the same moment.
        catalog.db.execute("BEGIN")
        row = session_or_404(catalog, session_id)
        rows = catalog.segments(row["id"])
        catalog.db.execute("COMMIT")
        if not rows:
            raise HTTPException(409, {"code": "no_segment_available"})
        missing = {s["seq"] for s in rows if not intact(row["id"], s)}
        return Response(
            render(row, rows, missing),
            media_type="application/vnd.apple.mpegurl",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/dvr/{session_id}/{name}", dependencies=[Reader])
    def segment(session_id: UUID, name: str, catalog: Db):
        row = SEGMENT_NAME.fullmatch(name) and catalog.one(
            "SELECT * FROM segments WHERE session_id=? AND name=?",
            str(session_id),
            name,
        )
        if not row:
            raise HTTPException(404, {"code": "segment_not_found"})
        if not intact(str(session_id), row):
            raise HTTPException(410, {"code": "segment_missing"})
        return FileResponse(
            storage.session_directory(str(session_id)) / name, media_type="video/mp2t"
        )

    return app
