"""Authorized Proxy playback for the admin panel: signed tickets and a verifying edge.

An administrator asks for a ticket (POST /api/v1/channels/{id}/playback). The ticket is an HMAC-SHA256 over
``channel | kind | session | expiry`` (docs/dvr-proxy-contract.md) embedded in the URL path, so every relative segment
inherits it and the media request needs no cookie and no Authorization header. The edge (GET /play/...) verifies the
signature, the expiry, the channel and the kind from the path *before any byte is read*, then serves only Proxy material:
the Proxy live window written by the Proxy, or the Proxy DVR playlist and segments fetched from the DVR with the control
plane's own reader token. The Original (/dvr/...) is never reachable here: the path grammar has no such route.
"""

import hashlib
import hmac
import json
import re
import time
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, field_validator

from .integration import Integration
from .links import canonical

HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
SESSION = re.compile(r"[A-Za-z0-9_-]{1,64}")
SEGMENT = re.compile(r"\d{1,9}\.ts")
# Live files: the muxed window, and the alternative-rendition view of docs/proxy-audio-renditions.md (PR #47).
LIVE_PLAYLIST = re.compile(r"index\.m3u8|master\.m3u8|v\.m3u8|a[0-7]\.m3u8")
RENDITION_DIR = re.compile(r"v|a[0-7]")
MEDIA_TYPES = {"m3u8": "application/vnd.apple.mpegurl", "ts": "video/mp2t"}


class PlaybackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    session_id: str | None = None

    @field_validator("kind")
    @classmethod
    def known(cls, value):
        if value not in {"proxy-live", "proxy-dvr"}:
            raise ValueError("unknown kind")
        return value


class PlaybackTicket(BaseModel):
    url: str
    expires_at: str
    live: bool


def sign(key: bytes, channel: str, kind: str, session: str, expiry: int) -> str:
    message = f"{channel}|{kind}|{session}|{expiry}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()[:32]


def check(key: bytes, channel: str, kind: str, session: str, token: str, now: float):
    """True only for an unexpired, untampered ticket for exactly this channel, kind and session."""
    expiry_text, dot, signature = token.partition(".")
    if not dot or not expiry_text.isdigit() or len(expiry_text) > 12:
        return False
    expected = sign(key, channel, kind, session, int(expiry_text))
    # Constant time over the signature; the expiry is not secret.
    return hmac.compare_digest(signature, expected) and int(expiry_text) > now


def utc_text(epoch: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def issue(integration: Integration, channel_id, body: PlaybackRequest, now: float):
    uid = canonical(channel_id)
    key = integration.ticket_key()
    expiry = int(now) + integration.ticket_ttl_seconds
    if body.kind == "proxy-live":
        if body.session_id is not None:
            raise HTTPException(422, "Invalid request configuration")
        entry = "master.m3u8" if live_master_exists(integration, uid) else "index.m3u8"
        tail, session = f"{uid}/live/{entry}", "-"
    else:
        if not body.session_id or not SESSION.fullmatch(body.session_id):
            raise HTTPException(422, "Invalid request configuration")
        session = body.session_id
        tail = f"{uid}/dvr/{session}/index.m3u8"
    signature = sign(key, uid, body.kind, session, expiry)
    return PlaybackTicket(
        url=f"{integration.public_base_url}/play/{expiry}.{signature}/{tail}",
        expires_at=utc_text(expiry),
        live=body.kind == "proxy-live",
    )


def live_master_exists(integration: Integration, uid: str) -> bool:
    """The Proxy publishes master.m3u8 only when it has two or more audio tracks; otherwise the muxed index is the entry."""
    if not integration.proxy_live_dir:
        return False
    path = Path(integration.proxy_live_dir) / uid / "master.m3u8"
    return path.is_file() and not path.is_symlink()


def media_response(data: bytes, name: str) -> Response:
    return Response(
        data, media_type=MEDIA_TYPES[name.rsplit(".", 1)[1]], headers=HEADERS
    )


def live_file(
    integration: Integration, uid: str, name: str, part: str | None = None
) -> Response:
    """One Live file: a playlist, a muxed segment, or a rendition's segment (`part` = v or aN). Nothing else is served."""
    allowed = (
        SEGMENT.fullmatch(name) and RENDITION_DIR.fullmatch(part)
        if part is not None
        else LIVE_PLAYLIST.fullmatch(name) or SEGMENT.fullmatch(name)
    )
    if not integration.proxy_live_dir or not allowed:
        raise HTTPException(404, {"code": "not_found"}, headers=HEADERS)
    relative = f"{part}/{name}" if part is not None else name
    path = Path(integration.proxy_live_dir) / uid / relative
    try:
        # The directory may be the Proxy's own (a link maintained by it); a file that is itself a link is never served.
        if path.is_symlink():
            raise FileNotFoundError
        data = path.read_bytes()
    except OSError:
        playlist = part is None and name.endswith(".m3u8")
        code = "proxy_not_ready" if playlist else "not_found"
        raise HTTPException(
            409 if playlist else 404, {"code": code}, headers=HEADERS
        ) from None
    return media_response(data, name)


def dvr_file(sources, session: str, path: str) -> Response:
    """Proxy DVR only: the playlist or one numbered segment of one epoch, fetched with the control plane's reader token."""
    try:
        status, body = sources.fetch(f"/proxy/{session}/{path}")
    except (OSError, ValueError):
        raise HTTPException(503, {"code": "unavailable"}, headers=HEADERS) from None
    if status == 409:
        raise HTTPException(409, {"code": "proxy_not_ready"}, headers=HEADERS)
    if status == 404:
        raise HTTPException(404, {"code": "not_found"}, headers=HEADERS)
    if status != 200:
        raise HTTPException(503, {"code": "unavailable"}, headers=HEADERS)
    return media_response(body, path)


def edge(integration: Integration, sources, clock=time.time) -> APIRouter:
    router = APIRouter()

    def authorize(token, uid, kind, session):
        try:
            channel = canonical(uid)
            valid = check(
                integration.ticket_key(), channel, kind, session, token, clock()
            )
        except (ValueError, OSError):
            valid = False
        if not valid:
            raise HTTPException(403, {"code": "ticket_invalid"}, headers=HEADERS)
        return channel

    @router.get("/play/{token}/{uid}/live/{name}")
    def live(token: str, uid: str, name: str):
        channel = authorize(token, uid, "proxy-live", "-")
        return live_file(integration, channel, name)

    @router.get("/play/{token}/{uid}/live/{part}/{name}")
    def live_rendition(token: str, uid: str, part: str, name: str):
        channel = authorize(token, uid, "proxy-live", "-")
        return live_file(integration, channel, name, part)

    @router.get("/play/{token}/{uid}/dvr/{session}/{name}")
    def dvr_root(token: str, uid: str, session: str, name: str):
        channel = authorize(token, uid, "proxy-dvr", session)
        if name != "index.m3u8" or not SESSION.fullmatch(session):
            raise HTTPException(404, {"code": "not_found"}, headers=HEADERS)
        verify_session(sources, channel, session)
        return dvr_file(sources, session, "index.m3u8")

    @router.get("/play/{token}/{uid}/dvr/{session}/{epoch}/{name}")
    def dvr_segment(token: str, uid: str, session: str, epoch: int, name: str):
        channel = authorize(token, uid, "proxy-dvr", session)
        if not SESSION.fullmatch(session) or not re.fullmatch(r"\d{9}\.ts", name):
            raise HTTPException(404, {"code": "not_found"}, headers=HEADERS)
        verify_session(sources, channel, session)
        return dvr_file(sources, session, f"{epoch}/{name}")

    return router


def verify_session(sources, channel: str, session: str):
    """The session must belong to this channel, so a ticket for channel A never reaches channel B's recording."""
    try:
        UUID(session)
    except ValueError:
        raise HTTPException(404, {"code": "not_found"}, headers=HEADERS) from None
    try:
        status, body = sources.fetch(f"/api/v1/sessions/{session}")
        data = json.loads(body) if status == 200 else None
    except (OSError, ValueError):
        raise HTTPException(503, {"code": "unavailable"}, headers=HEADERS) from None
    if status != 200 or not isinstance(data, dict) or data.get("channel_id") != channel:
        raise HTTPException(404, {"code": "not_found"}, headers=HEADERS)
