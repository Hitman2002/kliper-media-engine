"""Optional wiring between the control plane and the media components (Gateway, DVR, Proxy).

KLIPER_INTEGRATION_FILE names an owner-only JSON file. Without it the integration routes report that no source is
configured; nothing is guessed and nothing is mocked. Secrets (the DVR reader token, the ticket key) stay in their own
owner-only files and are read at the moment of use, so a rotation needs no restart.
"""

from dataclasses import dataclass
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from .secret_file import private_file

ABSOLUTE = re.compile(r"/[A-Za-z0-9_./-]{1,200}")
KEYS = {
    "gateway_run_dir",
    "dvr_url",
    "dvr_token_file",
    "dvr_root",
    "proxy_snapshot_dir",
    "proxy_live_dir",
    "playback_key_file",
    "public_base_url",
    "ticket_ttl_seconds",
    "stale_seconds",
}


def _origin(value, name):
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a text")
    parts = urlsplit(value)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.path not in {"", "/"}
        or parts.query
        or parts.fragment
    ):
        raise ValueError(f"{name} must be a plain http(s) origin")
    return f"{parts.scheme}://{parts.netloc}"


def _path(value, name):
    if not isinstance(value, str) or not ABSOLUTE.fullmatch(value) or ".." in value:
        raise ValueError(f"{name} must be an absolute path")
    return value


@dataclass(frozen=True)
class Integration:
    gateway_run_dir: str
    dvr_url: str
    dvr_token_file: str = ""
    dvr_root: str = ""
    proxy_snapshot_dir: str = ""
    proxy_live_dir: str = ""
    playback_key_file: str = ""
    public_base_url: str = ""
    ticket_ttl_seconds: int = 120
    stale_seconds: float = 5.0

    @classmethod
    def load(cls, path: str):
        data = json.loads(
            private_file(path),
            object_pairs_hook=lambda pairs: (
                dict(pairs)
                if len({k for k, _ in pairs}) == len(pairs)
                else (_ for _ in ()).throw(ValueError("duplicate key"))
            ),
        )
        if not isinstance(data, dict) or set(data) - KEYS:
            raise ValueError("invalid integration settings")
        ttl = data.get("ticket_ttl_seconds", 120)
        stale = data.get("stale_seconds", 5.0)
        if (
            type(ttl) is not int
            or not 5 <= ttl <= 900
            or type(stale) not in {int, float}
            or not 1 <= stale <= 60
        ):
            raise ValueError("invalid integration settings")
        values = {
            "gateway_run_dir": _path(data.get("gateway_run_dir"), "gateway_run_dir"),
            "dvr_url": _origin(data.get("dvr_url"), "dvr_url"),
            "ticket_ttl_seconds": ttl,
            "stale_seconds": float(stale),
        }
        for key in (
            "dvr_token_file",
            "dvr_root",
            "proxy_snapshot_dir",
            "proxy_live_dir",
            "playback_key_file",
        ):
            if key in data:
                values[key] = _path(data[key], key)
        if "public_base_url" in data:
            values["public_base_url"] = _origin(
                data["public_base_url"], "public_base_url"
            )
        return cls(**values)

    def gateway_dir(self, channel_id) -> Path:
        return Path(self.gateway_run_dir) / str(channel_id)

    def dvr_token(self) -> str:
        return private_file(self.dvr_token_file).strip()

    def ticket_key(self) -> bytes:
        value = private_file(self.playback_key_file).strip()
        if not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError("the ticket key must be 64 lowercase hex characters")
        return bytes.fromhex(value)
