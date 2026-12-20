"""DVR REST API and playback, a separate FastAPI app from the channel manager.

Run: ``KLIPER_DVR_CONFIG=F uvicorn --factory dvr.api:create_app``
"""

import contextlib
from datetime import datetime
from hashlib import sha256
from hmac import compare_digest
import json
import os
import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from . import feed_journal
from .catalog import ENDED, Catalog, Conflict, now_us
from .playlist import render, render_proxy, utc_text
from .proxy_store import ProxyStore
from .settings import Settings
from .storage import Storage

SEGMENT_NAME = re.compile(r"seg_\d{8}\.ts")
HEARTBEAT_STALE_US = 5_000_000
SIGNAL_STALE_US = 3_000_000


# The proxy contract's session ID; this DVR issues UUIDs.
SessionKey = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,80}$")]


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
    with contextlib.closing(Catalog(storage.catalog_path)) as catalog:
        ProxyStore(catalog, storage)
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

    def session_or_404(catalog, session_id) -> dict:
        session = catalog.session(str(session_id))
        if not session:
            raise HTTPException(404, {"code": "session_not_found"})
        return session

    def store(catalog) -> ProxyStore:
        return ProxyStore(
            catalog,
            storage,
            settings.proxy_target_seconds,
            settings.proxy_lease_seconds,
        )

    def proxy_url(session_id):
        return f"{settings.public_base_url}/proxy/{session_id}/index.m3u8"

    def proxy_playlist(catalog, session: dict):
        """The stored Proxy DVR, else the external location if one was set."""
        stored = catalog.one(
            "SELECT 1 FROM proxy_segments WHERE session_id=?", session["id"]
        )
        return proxy_url(session["id"]) if stored else session["proxy_dvr_url"]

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
            "proxy_dvr_url": proxy_playlist(catalog, session),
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
            # Added in ADAPTER-1 F1: three independent facts. Media availability
            # says nothing about how far the loss evidence can be trusted.
            "original_media": {
                "availability": "available" if totals["segments"] else "none",
                "reason": None if totals["segments"] else "no_segments",
            },
            "proxy_media": {
                "availability": "available"
                if proxy_playlist(catalog, session)
                else "none"
            },
            "proxy_loss_evidence": feed_journal.evidence(
                session,
                storage.session_directory(session["id"]),
                catalog.all(
                    "SELECT * FROM proxy_feed_events WHERE session_id=? ORDER BY id",
                    session["id"],
                ),
            ),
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
            "proxy_playlist_url": proxy_playlist(catalog, row),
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

    def proxy_segment_view(proxy: ProxyStore, row: dict, links: dict) -> dict:
        key = f"{row['epoch']}/{row['seq']}"
        base = f"{settings.public_base_url}/api/v1/sessions/{row['session_id']}"
        return {
            "key": [row["session_id"], "proxy", row["epoch"], row["seq"]],
            "discontinuity": row["epoch"],
            "proxy_generation": row["epoch"],
            "original_timeline_id": links.get(row["epoch"]),
            "contract_version": row["contract_version"],
            "verification": "LEGACY" if row["contract_version"] == "1.0" else "V2",
            "unlisted_reason": row["unlisted_reason"],
            "sequence": row["seq"],
            "status": proxy.status(row),
            "media_url": f"{settings.public_base_url}/proxy/{row['session_id']}/"
            f"{row['epoch']}/{row['seq']:09d}.ts",
            "map_url": f"{base}/proxy/segments/{key}/map",
            "utc_start": utc_text(row["utc_us"]),
            "utc_end": utc_text(row["utc_end_us"]),
            "duration_seconds": row["duration"],
            "proxy_ticks": [row["proxy_start"], row["proxy_end"]],
            "original_ticks": [row["original_start"], row["original_end"]],
            "original_discontinuity": links.get(row["epoch"]),
            "size_bytes": row["ts_bytes"],
            "sha256": row["ts_sha256"],
            "map_size_bytes": row["map_bytes"],
            "map_sha256": row["map_sha256"],
            "in_event_playlist": bool(row["listed"]),
        }

    def links_of(proxy: ProxyStore, session_id: str) -> dict:
        return {
            e["epoch"]: proxy.timeline_of(session_id, e)
            for e in proxy.epochs(session_id)
        }

    @app.get("/api/v1/sessions/{session_id}/epochs", dependencies=[Reader])
    def epochs(session_id: SessionKey, catalog: Db):
        """Time references of the original, available before any segment closes."""
        row = session_or_404(catalog, session_id)
        timelines = catalog.timelines(row["id"])
        anchor = timelines[0]["anchor_utc_us"] if timelines else None
        return {
            "recording_session_id": row["id"],
            "utc_anchor": _text(anchor),
            "utc_anchor_us": anchor,
            "epochs": [
                {
                    "discontinuity": t["timeline"],
                    "original_pts": t["anchor_pts"],
                    "elapsed_us": t["anchor_utc_us"] - anchor,
                    "fps": t["fps"] or None,
                }
                for t in timelines
            ],
        }

    @app.get("/api/v1/sessions/{session_id}/proxy/segments", dependencies=[Reader])
    def proxy_segments(
        session_id: SessionKey,
        catalog: Db,
        start: datetime | None = None,
        end: datetime | None = None,
    ):
        row = session_or_404(catalog, session_id)
        if any(value is not None and value.tzinfo is None for value in (start, end)):
            raise HTTPException(422, {"code": "time_zone_required"})
        low = int(start.timestamp() * 1e6) if start else None
        high = int(end.timestamp() * 1e6) if end else None
        proxy = store(catalog)
        links = links_of(proxy, row["id"])
        return {
            "recording_session_id": row["id"],
            "recording_state": row["state"],
            "segments": [
                proxy_segment_view(proxy, s, links)
                for s in proxy.rows(row["id"])
                if (low is None or s["utc_end_us"] > low)
                and (high is None or s["utc_us"] < high)
            ],
        }

    def proxy_row(catalog, session_id: SessionKey, epoch: int, seq: int):
        row = session_or_404(catalog, session_id)
        proxy = store(catalog)
        segment = proxy.row(row["id"], epoch, seq)
        if not segment:
            raise HTTPException(404, {"code": "segment_not_found"})
        return proxy, segment

    def verified(proxy, segment, name) -> bytes:
        try:
            return proxy.read(segment, name)
        except Conflict as error:
            raise HTTPException(410, {"code": error.code}) from None

    @app.get(
        "/api/v1/sessions/{session_id}/proxy/segments/{epoch}/{seq}",
        dependencies=[Reader],
    )
    def proxy_one(session_id: SessionKey, epoch: int, seq: int, catalog: Db):
        proxy, segment = proxy_row(catalog, session_id, epoch, seq)
        return proxy_segment_view(
            proxy, segment, links_of(proxy, segment["session_id"])
        )

    @app.get(
        "/api/v1/sessions/{session_id}/proxy/segments/{epoch}/{seq}/map",
        dependencies=[Reader],
    )
    def proxy_map(session_id: SessionKey, epoch: int, seq: int, catalog: Db):
        proxy, segment = proxy_row(catalog, session_id, epoch, seq)
        return Response(
            verified(proxy, segment, "map.json"),
            media_type="application/json",
            headers={"ETag": f'"{segment["map_sha256"]}"'},
        )

    @app.get(
        "/api/v1/sessions/{session_id}/proxy/segments/{epoch}/{seq}/resolve",
        dependencies=[Reader],
    )
    def proxy_resolve(
        session_id: SessionKey, epoch: int, seq: int, proxy_pts: int, catalog: Db
    ):
        proxy, segment = proxy_row(catalog, session_id, epoch, seq)
        try:
            return proxy.resolve(segment["session_id"], epoch, seq, proxy_pts)
        except Conflict as error:
            status = 410 if error.code == "map_missing" else 404
            raise HTTPException(status, {"code": error.code}) from None

    @app.get("/api/v1/sessions/{session_id}/proxy/generations", dependencies=[Reader])
    def proxy_generations(session_id: SessionKey, catalog: Db):
        """Durable registry: every generation, also one that made no segment."""
        row = session_or_404(catalog, session_id)
        proxy = store(catalog)
        return {
            "recording_session_id": row["id"],
            "generations": [
                {
                    "proxy_generation": g["generation"],
                    "contract_version": g["contract_version"],
                    "original_timeline_id": g["original_timeline"],
                    "start_original_pts": g["start_original_pts"],
                    "backend": g["backend"],
                    "active_backend": g["active_backend"],
                    "state": g["state"],
                    "last_sequence": g["last_sequence"],
                    "confirmed_end": bool(g["confirmed_end"]),
                    "dropped": g["dropped"],
                    "exit_code": g["exit_code"],
                    "failure": g["failure"],
                    "reserved": utc_text(g["reserved_us"]),
                    "proof": proxy.proof(g),
                }
                for g in proxy.generations(row["id"])
            ],
            "losses": [
                {
                    "proxy_generation": d["generation"],
                    "sequence_from": d["seq_from"],
                    "sequence_to": d["seq_to"],
                    "reason": d["reason"],
                }
                for d in proxy.losses(row["id"])
            ],
            "feed_events": [
                {
                    "timeline": e["timeline"],
                    "kind": e["kind"],
                    "reason": e["reason"],
                    "from_original_pts": e["from_pts"],
                    "to_original_pts": e["to_pts"],
                    "at": utc_text(e["at_us"]) if e["at_us"] else None,
                }
                for e in proxy.feed_events(row["id"])
            ],
        }

    @app.get("/api/v1/sessions/{session_id}/availability", dependencies=[Reader])
    def availability(session_id: SessionKey, catalog: Db):
        row = session_or_404(catalog, session_id)
        proxy = store(catalog)

        def ranges(items):
            """Merge contiguous (discontinuity, start_us, end_us) pieces."""
            merged = []
            for number, low, high in items:
                if merged and merged[-1][0] == number and low <= merged[-1][2] + 2000:
                    merged[-1][2] = max(merged[-1][2], high)
                else:
                    merged.append([number, low, high])
            return [
                {"discontinuity": n, "from": utc_text(a), "to": utc_text(b)}
                for n, a, b in merged
            ]

        return {
            "recording_session_id": row["id"],
            "recording_state": row["state"],
            "original": ranges(
                (s["timeline"], s["utc_us"], s["utc_us"] + int(s["duration"] * 1e6))
                for s in catalog.segments(row["id"])
            ),
            "proxy": ranges(
                (s["epoch"], s["utc_us"], s["utc_end_us"])
                for s in proxy.rows(row["id"])
                if proxy.status(s) == "READY"
            ),
            "original_discontinuities": [
                {"before_sequence": e["next_seq"], "reason": e["reason"]}
                for e in catalog.events(row["id"])
            ],
            "proxy_gaps": proxy.gaps(row["id"]),
            "proxy_time_gaps": [
                {
                    "from": utc_text(g["from_us"]),
                    "to": utc_text(g["to_us"]),
                    "after": g["after"],
                    "before": g["before"],
                    "same_generation": g["same_generation"],
                }
                for g in proxy.time_gaps(row["id"])
            ],
            "proxy_complete": proxy.complete(row["id"]),
            "proxy_conflicts": [
                {"discontinuity": c["epoch"], "sequence": c["seq"]}
                for c in proxy.conflicts(row["id"])
            ],
        }

    @app.get("/proxy/{session_id}/index.m3u8", dependencies=[Reader])
    def proxy_index(session_id: SessionKey, catalog: Db):
        proxy = store(catalog)
        catalog.db.execute("BEGIN")
        row = session_or_404(catalog, session_id)
        rows = [s for s in proxy.rows(row["id"]) if s["listed"]]
        catalog.db.execute("COMMIT")
        if not rows:
            raise HTTPException(409, {"code": "no_segment_available"})
        missing = {(s["epoch"], s["seq"]) for s in rows if proxy.status(s) != "READY"}
        return Response(
            render_proxy(
                rows, settings.proxy_target_seconds, proxy.final(row), missing
            ),
            media_type="application/vnd.apple.mpegurl",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/proxy/{session_id}/{epoch}/{name}", dependencies=[Reader])
    def proxy_media(session_id: SessionKey, epoch: int, name: str, catalog: Db):
        if not re.fullmatch(r"\d{9}\.ts", name):
            raise HTTPException(404, {"code": "segment_not_found"})
        proxy, segment = proxy_row(catalog, session_id, epoch, int(name[:9]))
        return Response(verified(proxy, segment, "segment.ts"), media_type="video/mp2t")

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
