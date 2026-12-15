"""Authorize and cap channel mutations before FastAPI parses JSON."""

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .settings import Settings

MAX_BODY = 16 * 1024


class ChannelMutationGuard:
    """Read at most 16 KiB from an authorized mutation and replay it once."""

    def __init__(self, app: ASGIApp, settings: Settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        path = scope.get("path", "")
        root = scope.get("root_path", "")
        if root and path.startswith(root + "/"):
            path = path[len(root) :]
        api = "/api/v1/channels"
        if (
            scope["type"] != "http"
            or scope["method"] not in {"POST", "PUT", "PATCH"}
            or not (path == api or path.startswith(api + "/"))
        ):
            await self.app(scope, receive, send)
            return

        async def reject(code, detail, headers=None):
            await JSONResponse({"detail": detail}, status_code=code, headers=headers)(
                scope, receive, send
            )

        credentials = [
            value for key, value in scope["headers"] if key == b"authorization"
        ]
        actor = (
            self.settings.authenticate_header(credentials[0])
            if len(credentials) == 1
            else None
        )
        if actor is None:
            await reject(401, "Authentication required", {"WWW-Authenticate": "Bearer"})
            return
        if actor.role != "manage":
            await reject(403, "Management permission required")
            return

        lengths = [value for key, value in scope["headers"] if key == b"content-length"]
        if len(lengths) > 1 or (lengths and not lengths[0].isdigit()):
            await reject(400, "Invalid Content-Length")
            return
        if lengths:
            digits = lengths[0].lstrip(b"0") or b"0"
            if len(digits) > 5 or int(digits) > MAX_BODY:
                await reject(413, "Request body exceeds 16 KiB")
                return

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > MAX_BODY:
                await reject(413, "Request body exceeds 16 KiB")
                return
            body.extend(chunk)
            if not message.get("more_body"):
                break
        if lengths and len(body) != int(digits):
            await reject(400, "Content-Length does not match body")
            return

        async def replay():
            nonlocal body
            if body is None:
                return await receive()
            message = {"type": "http.request", "body": bytes(body), "more_body": False}
            body = None
            return message

        await self.app(scope, replay, send)
