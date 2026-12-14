"""Versioned public request and response schemas for channel configuration."""

import ipaddress
import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

Desired = Literal["stopped", "running"]
Port = Annotated[int, Field(strict=True, ge=1024, le=65535)]
RemotePort = Annotated[int, Field(strict=True, ge=1, le=65535)]
Slot = Annotated[int, Field(strict=True, ge=1, le=10)]
HOST_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")


class Config(BaseModel):
    """Complete public configuration, with mode-specific SRT invariants."""

    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(min_length=1, max_length=80)]
    enabled: bool = Field(default=False, strict=True)
    mode: Literal["caller", "listener"] = "listener"
    bind_host: ipaddress.IPv4Address = ipaddress.IPv4Address("127.0.0.1")
    bind_port: Port | None = None
    remote_host: Annotated[str, Field(max_length=253)] | None = None
    remote_port: RemotePort | None = None
    stream_id_policy: Literal["disabled", "optional", "required"] = "disabled"
    expected_stream_id: Annotated[str, Field(max_length=512)] | None = None
    outgoing_stream_id: Annotated[str, Field(max_length=512)] | None = None
    latency_ms: int = Field(default=120, strict=True, ge=20, le=8000)
    desired_state: Desired = "stopped"

    @model_validator(mode="after")
    def validate_mode(self):
        """Apply gateway-compatible address, ID and activation rules."""
        if not self.name.strip() or any(
            ord(c) < 32 or ord(c) == 127 for c in self.name
        ):
            raise ValueError("invalid name")
        for value in (self.expected_stream_id, self.outgoing_stream_id):
            if value is not None and (
                not 1 <= len(value.encode("utf-8")) <= 512 or "\x00" in value
            ):
                raise ValueError("invalid stream ID")
        if not self.enabled and self.desired_state == "running":
            raise ValueError("disabled channel cannot request running")
        if self.mode == "caller":
            if not self.remote_host or self.remote_port is None:
                raise ValueError("caller requires remote endpoint")
            host = self.remote_host.removesuffix(".")
            if not all(HOST_LABEL.fullmatch(label) for label in host.split(".")):
                raise ValueError("invalid remote host")
            if all(part.isdecimal() for part in host.split(".")):
                ipaddress.IPv4Address(host)
            if (
                self.stream_id_policy != "disabled"
                or self.expected_stream_id is not None
            ):
                raise ValueError("caller uses outgoing stream ID")
        elif (
            self.remote_host is not None
            or self.remote_port is not None
            or self.outgoing_stream_id is not None
        ):
            raise ValueError(
                "listener cannot set remote endpoint or outgoing stream ID"
            )
        elif (self.stream_id_policy == "disabled") != (self.expected_stream_id is None):
            raise ValueError("optional or required policy needs an expected stream ID")
        return self


class ConfigWrite(Config):
    """Omit passphrase to preserve it. Submit null to clear it."""

    passphrase: SecretStr | None = Field(
        default=None, json_schema_extra={"writeOnly": True}
    )

    @model_validator(mode="after")
    def validate_passphrase(self):
        """Accept 10–79 UTF-8 bytes on a single line."""
        if self.passphrase is not None:
            raw = self.passphrase.get_secret_value()
            if not 10 <= len(raw.encode("utf-8")) <= 79 or any(
                ord(c) < 32 or ord(c) == 127 for c in raw
            ):
                raise ValueError("invalid passphrase")
        return self


class ChannelCreate(ConfigWrite):
    """Create an unused slot from the fixed ten-slot namespace."""

    slot: Slot


class Status(BaseModel):
    """Phase 1B.1 persists intent and reports missing process observations."""

    desired_state: Desired
    observed_state: Literal["unknown"] = "unknown"
    process_health: Literal["unknown"] = "unknown"


class Channel(BaseModel):
    """Redacted channel representation."""

    id: UUID
    slot: Slot
    configuration: Config
    revision: int
    passphrase_configured: bool
    status: Status


class Telemetry(BaseModel):
    """Unavailable telemetry until the supervisor supplies observations."""

    available: Literal[False] = False
    reason: Literal["supervisor_not_connected"] = "supervisor_not_connected"
