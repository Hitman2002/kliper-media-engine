"""FastAPI entry point for the Phase 1B.1 control plane."""

import logging
import os
import time
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import psycopg
from psycopg.errors import (
    DeadlockDetected,
    LockNotAvailable,
    SerializationFailure,
    UniqueViolation,
)

from . import database
from .models import (
    Channel,
    ChannelCreate,
    ConfigPatch,
    ConfigReplace,
    OperationAccepted,
    OperationView,
    Status,
    Telemetry,
)
from .integration import Integration
from .lab_gate import LabGate
from .links import canonical
from .playback import (
    SESSION,
    PlaybackRequest,
    PlaybackTicket,
    edge,
    issue,
    verify_session,
)
from .telemetry import MonitoringChannels, Sources, monitor_all, monitor_channel
from .request_guard import ChannelMutationGuard
from .settings import Credential, Settings

logger = logging.getLogger("kliper.control")
bearer = HTTPBearer(auto_error=False, scheme_name="KliperBearer")


def create_app(
    settings: Settings | None = None,
    lab_gate: LabGate | None = None,
    integration: Integration | None = None,
    clock=time.time,
    fetch=None,
) -> FastAPI:
    """Create the application with injected or owner-only file settings."""
    if settings is None:
        try:
            settings = Settings.load()
        except (OSError, ValueError, KeyError, TypeError):
            raise RuntimeError("invalid control-plane settings") from None
    if integration is None and os.environ.get("KLIPER_INTEGRATION_FILE"):
        try:
            integration = Integration.load(os.environ["KLIPER_INTEGRATION_FILE"])
        except (OSError, ValueError, KeyError, TypeError):
            raise RuntimeError("invalid integration settings") from None
    sources = Sources(integration, clock, fetch) if integration else None
    app = FastAPI(title="Kliper Media Engine Control Plane", version="1.0.0")
    app.add_middleware(ChannelMutationGuard, settings=settings)
    api = "/api/v1/channels"

    def identify(
        auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Credential:
        actor = (
            settings.authenticate_header(f"Bearer {auth.credentials}".encode())
            if auth
            else None
        )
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

    @app.exception_handler(database.LifecycleConflict)
    async def lifecycle_conflict(_request, _error):
        return JSONResponse(
            {"detail": "Runtime reservation or lifecycle conflict"}, status_code=409
        )

    @app.exception_handler(UniqueViolation)
    async def port_or_slot_conflict(_request, error):
        if error.diag.constraint_name not in {
            "channels_slot_key",
            "channels_enabled_udp_port",
        }:
            return await database_unavailable(_request, error)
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

    @app.exception_handler(DeadlockDetected)
    @app.exception_handler(LockNotAvailable)
    @app.exception_handler(SerializationFailure)
    async def database_contention(_request, _error):
        logger.warning("event=control_database_contention")
        return JSONResponse(
            {"detail": "Database transaction contention"},
            status_code=503,
            headers={"Retry-After": "1"},
        )

    @app.exception_handler(database.InvalidStoredConfiguration)
    async def invalid_stored_configuration(_request, _error):
        logger.warning("event=control_invalid_stored_configuration")
        return JSONResponse(
            {"detail": "Stored configuration unavailable"}, status_code=503
        )

    @app.exception_handler(database.InvalidConfiguration)
    async def invalid_configuration(_request, _error):
        return JSONResponse(
            {"detail": "Invalid merged configuration or destination policy violation"},
            status_code=422,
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
        database.check_readiness(settings)
        return {"status": "ready"}

    @app.get(api, dependencies=[Depends(identify)])
    def list_channels() -> list[Channel]:
        return database.list_channels(settings)

    @app.post(
        api,
        status_code=201,
        responses={
            409: {"description": "Slot or UDP port conflict"},
            413: {"description": "Request body exceeds 16 KiB"},
        },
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

    mutation_responses = {
        409: {"description": "UDP port conflict"},
        412: {"description": "Stale revision"},
        413: {"description": "Request body exceeds 16 KiB"},
        428: {"description": "If-Match required"},
    }

    def write_configuration(channel_id, body, actor, response, if_match):
        if if_match is None:
            raise HTTPException(428, "If-Match required")
        if isinstance(body, dict) and not body:
            raise HTTPException(422, "Provide at least one configuration field")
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

    Match = Annotated[str | None, Header(pattern=r'^"[1-9][0-9]{0,17}"$')]

    @app.put(
        api + "/{channel_id}/configuration",
        responses=mutation_responses,
    )
    def replace_config(
        channel_id: UUID,
        body: ConfigReplace,
        actor: Annotated[Credential, Depends(manage)],
        response: Response,
        if_match: Match = None,
    ) -> Channel:
        """Replace all public configuration fields using the active revision."""
        return write_configuration(channel_id, body, actor, response, if_match)

    @app.patch(api + "/{channel_id}/configuration", responses=mutation_responses)
    def patch_config(
        channel_id: UUID,
        body: ConfigPatch,
        actor: Annotated[Credential, Depends(manage)],
        response: Response,
        if_match: Match = None,
    ) -> Channel:
        """Update only supplied fields and validate the final configuration."""
        return write_configuration(channel_id, body, actor, response, if_match)

    @app.get(api + "/{channel_id}/status", dependencies=[Depends(identify)])
    def status(channel_id: UUID) -> Status:
        return lookup(channel_id).status

    @app.get(
        api + "/{channel_id}/telemetry",
        dependencies=[Depends(identify)],
        response_model_exclude_none=True,
    )
    def telemetry(channel_id: UUID) -> Telemetry:
        channel = lookup(channel_id)
        if sources is None:
            return Telemetry()
        reading = monitor_channel(sources, channel)
        # `available` is true only when the Gateway itself reported fresh data; the detail is per field.
        fresh = reading.gateway_state.available
        return Telemetry(
            available=fresh,
            reason=None if fresh else reading.gateway_state.reason,
            monitoring=reading.model_dump(exclude_none=True),
        )

    if sources is not None:

        @app.get(
            "/api/v1/monitoring/channels",
            dependencies=[Depends(identify)],
            response_model_exclude_none=True,
        )
        def monitoring() -> MonitoringChannels:
            return monitor_all(sources, database.list_channels(settings))

        @app.post(api + "/{channel_id}/playback", dependencies=[Depends(manage)])
        def playback(channel_id: UUID, body: PlaybackRequest) -> PlaybackTicket:
            channel = lookup(channel_id)
            if not integration.playback_key_file or not integration.public_base_url:
                raise HTTPException(503, {"code": "playback_not_configured"})
            if body.kind == "proxy-dvr":
                if not SESSION.fullmatch(body.session_id or ""):
                    raise HTTPException(422, "Invalid request configuration")
                try:
                    verify_session(
                        sources, canonical(channel.id), body.session_id or ""
                    )
                except HTTPException as error:
                    raise HTTPException(error.status_code, error.detail) from None
            ticket = issue(integration, channel.id, body, sources.clock())
            return JSONResponse(
                ticket.model_dump(), headers={"Cache-Control": "no-store"}
            )

        app.include_router(edge(integration, sources, sources.clock))

    gate = lab_gate if lab_gate is not None else LabGate(settings.lab_lifecycle)

    def unavailable():
        raise HTTPException(501, "Process control is scheduled for Phase 1B.2")

    lab_responses = {
        202: {"description": "Lab only: operation queued"},
        403: {"description": "Lab lifecycle is limited to slot 01"},
        409: {"description": "Invalid transition, quarantine or key conflict"},
        412: {"description": "Stale revision"},
        428: {"description": "Idempotency-Key or If-Match required"},
        501: {"description": "Not a confirmed laboratory guest (default and public)"},
    }

    def lab_operation(channel_id, action, actor, response, key, if_match):
        """Queue Start or Stop. The supervisor, not this request, performs any action."""
        channel = lookup(channel_id)
        if settings.profile != "local" or not gate.active():
            unavailable()
        if channel.slot != 1:
            raise HTTPException(403, "Lab lifecycle is limited to slot 01")
        if key is None:
            raise HTTPException(428, "Idempotency-Key required")
        expected = None
        if action == "start":
            if if_match is None:
                raise HTTPException(428, "If-Match required")
            expected = int(if_match[1:-1])
            if expected != channel.revision:
                raise HTTPException(412, "Stale revision")
        operation = database.enqueue_operation(
            settings, channel_id, action, actor.actor, key, expected
        )
        if operation is None:
            raise HTTPException(404, "Channel not found")
        url = f"/api/v1/operations/{operation}"
        response.status_code = 202
        response.headers["Location"] = url
        return OperationAccepted(operation_id=operation, status_url=url)

    Key = Annotated[UUID | None, Header(alias="Idempotency-Key")]

    @app.post(api + "/{channel_id}/start", status_code=202, responses=lab_responses)
    def start_channel(
        channel_id: UUID,
        actor: Annotated[Credential, Depends(manage)],
        response: Response,
        idempotency_key: Key = None,
        if_match: Match = None,
    ) -> OperationAccepted:
        """Laboratory guest only. Everywhere else this stays HTTP 501."""
        return lab_operation(
            channel_id, "start", actor, response, idempotency_key, if_match
        )

    @app.post(api + "/{channel_id}/stop", status_code=202, responses=lab_responses)
    def stop_channel(
        channel_id: UUID,
        actor: Annotated[Credential, Depends(manage)],
        response: Response,
        idempotency_key: Key = None,
        if_match: Match = None,
    ) -> OperationAccepted:
        """Laboratory guest only. Everywhere else this stays HTTP 501."""
        return lab_operation(
            channel_id, "stop", actor, response, idempotency_key, if_match
        )

    @app.post(
        api + "/{channel_id}/restart", status_code=501, dependencies=[Depends(manage)]
    )
    def deferred_operation(channel_id: UUID):
        """Return explicit unavailability without mutating desired state."""
        lookup(channel_id)
        unavailable()

    @app.get(
        "/api/v1/operations/{operation_id}",
        dependencies=[Depends(identify)],
        responses={
            404: {"description": "Unknown operation"},
            501: {"description": "Not a lab guest"},
        },
    )
    def operation(operation_id: UUID) -> OperationView:
        if settings.profile != "local" or not gate.active():
            unavailable()
        row = database.operation_status(settings, operation_id)
        if row is None:
            raise HTTPException(404, "Operation not found")
        return OperationView(**row)

    return app
