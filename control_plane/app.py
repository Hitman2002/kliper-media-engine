"""FastAPI entry point for the Phase 1B.1 control plane."""

import logging
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import psycopg
from psycopg.errors import UniqueViolation

from . import database
from .models import Channel, ChannelCreate, ConfigWrite, Status, Telemetry
from .settings import Credential, Settings

logger = logging.getLogger("kliper.control")
bearer = HTTPBearer(auto_error=False, scheme_name="KliperBearer")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create the application with injected or owner-only file settings."""
    if settings is None:
        try:
            settings = Settings.load()
        except (OSError, ValueError, KeyError, TypeError):
            raise RuntimeError("invalid control-plane settings") from None
    app = FastAPI(title="Kliper Media Engine Control Plane", version="1.0.0")
    api = "/api/v1/channels"

    def identify(
        auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Credential:
        actor = settings.authenticate(auth.credentials) if auth else None
        if actor is None:
            raise HTTPException(
                401, "Authentication required", headers={"WWW-Authenticate": "Bearer"}
            )
        return actor

    def manage(actor: Annotated[Credential, Depends(identify)]) -> Credential:
        if actor.role != "manage":
            raise HTTPException(403, "Management permission required")
        return actor

    @app.exception_handler(RequestValidationError)
    async def validation_failed(_request, _error):
        return JSONResponse(
            {"detail": "Invalid request configuration"}, status_code=422
        )

    @app.exception_handler(UniqueViolation)
    async def port_or_slot_conflict(_request, _error):
        return JSONResponse(
            {"detail": "Channel slot or enabled UDP binding already reserved"},
            status_code=409,
        )

    @app.exception_handler(psycopg.Error)
    async def database_unavailable(_request, _error):
        logger.warning("event=control_database_unavailable")
        return JSONResponse(
            {"detail": "Database operation unavailable"}, status_code=503
        )

    @app.exception_handler(database.ProfileViolation)
    async def profile_violation(_request, _error):
        return JSONResponse(
            {"detail": "Local mode requires a loopback bind and UDP 12020–12029"},
            status_code=422,
        )

    @app.exception_handler(database.RevisionMismatch)
    async def revision_mismatch(_request, _error):
        return JSONResponse(
            {"detail": "Configuration revision no longer current"}, status_code=412
        )

    def lookup(channel_id: UUID) -> Channel:
        channel = database.get_channel(settings, channel_id)
        if channel is None:
            raise HTTPException(404, "Channel not found")
        return channel

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get(
        "/health/ready",
        responses={503: {"description": "Database or schema unavailable"}},
    )
    def ready():
        with database.connect(settings) as db:
            db.execute("SELECT id FROM channels LIMIT 0")
            db.execute("SELECT channel_id FROM channel_audit LIMIT 0")
        return {"status": "ready"}

    @app.get(api, dependencies=[Depends(identify)])
    def list_channels() -> list[Channel]:
        return database.list_channels(settings)

    @app.post(
        api,
        status_code=201,
        responses={409: {"description": "Slot or UDP port conflict"}},
    )
    def create_channel(
        body: ChannelCreate,
        actor: Annotated[Credential, Depends(manage)],
        response: Response,
    ) -> Channel:
        channel = database.save_channel(settings, body, actor.actor)
        response.headers["Location"] = f"{api}/{channel.id}"
        response.headers["ETag"] = f'"{channel.revision}"'
        return channel

    @app.get(api + "/{channel_id}", dependencies=[Depends(identify)])
    @app.get(api + "/{channel_id}/configuration", dependencies=[Depends(identify)])
    def get_channel(channel_id: UUID, response: Response) -> Channel:
        channel = lookup(channel_id)
        response.headers["ETag"] = f'"{channel.revision}"'
        return channel

    @app.put(
        api + "/{channel_id}/configuration",
        responses={
            409: {"description": "UDP port conflict"},
            412: {"description": "Stale revision"},
            428: {"description": "If-Match required"},
        },
    )
    def replace_config(
        channel_id: UUID,
        body: ConfigWrite,
        actor: Annotated[Credential, Depends(manage)],
        response: Response,
        if_match: Annotated[str | None, Header(pattern=r'^"[1-9][0-9]{0,17}"$')] = None,
    ) -> Channel:
        if if_match is None:
            raise HTTPException(428, "If-Match required")
        channel = database.save_channel(
            settings,
            body,
            actor.actor,
            channel_id=channel_id,
            revision=int(if_match[1:-1]),
        )
        if channel is None:
            raise HTTPException(404, "Channel not found")
        response.headers["ETag"] = f'"{channel.revision}"'
        return channel

    @app.get(api + "/{channel_id}/status", dependencies=[Depends(identify)])
    def status(channel_id: UUID) -> Status:
        return lookup(channel_id).status

    @app.get(api + "/{channel_id}/telemetry", dependencies=[Depends(identify)])
    def telemetry(channel_id: UUID) -> Telemetry:
        lookup(channel_id)
        return Telemetry()

    @app.post(
        api + "/{channel_id}/start", status_code=501, dependencies=[Depends(manage)]
    )
    @app.post(
        api + "/{channel_id}/stop", status_code=501, dependencies=[Depends(manage)]
    )
    @app.post(
        api + "/{channel_id}/restart", status_code=501, dependencies=[Depends(manage)]
    )
    def deferred_operation(channel_id: UUID):
        """Return explicit unavailability without mutating desired state."""
        lookup(channel_id)
        raise HTTPException(501, "Process control is scheduled for Phase 1B.2")

    return app
