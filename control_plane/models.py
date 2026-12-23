"""Versioned public request and response schemas for channel configuration."""

import ipaddress
import re
from typing import Annotated, Literal
from uuid import UUID
from datetime import datetime

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
    with_config,
)
from typing_extensions import TypedDict

Desired = Literal["stopped", "running"]
Port = Annotated[int, Field(strict=True, ge=1024, le=65535)]
RemotePort = Annotated[int, Field(strict=True, ge=1, le=65535)]
Slot = Annotated[int, Field(strict=True, ge=1, le=10)]
HOST_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")


NUMERIC_HOST = re.compile(
    r"(?:[0-9]+|0[xX][a-fA-F0-9]+)(?:\.(?:[0-9]+|0[xX][a-fA-F0-9]+))*"
)


def ipv4_network(value: str) -> ipaddress.IPv4Network:
    """Match native CIDR syntax and normalize masked host bits."""
    if not re.fullmatch(r"[0-9.]+/(?:0|[1-9][0-9]?)", value):
        raise ValueError("invalid IPv4 CIDR")
    return ipaddress.IPv4Network(value, strict=False)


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
    allowed_cidrs: list[str] = Field(default_factory=list, max_length=32)
    allow_public_cidr: bool = Field(default=False, strict=True)

    @field_validator("bind_host", mode="before")
    @classmethod
    def check_bind_host(cls, value):
        """Require textual IPv4 in client and persisted JSON."""
        if not isinstance(value, str):
            raise ValueError("bind host must be an IPv4 string")
        return value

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
        if "allowed_cidrs" not in self.model_fields_set and self.mode == "listener":
            self.allowed_cidrs = ["127.0.0.1/32"]
        networks = [ipv4_network(value) for value in self.allowed_cidrs]
        self.allowed_cidrs = [str(network) for network in networks]
        if self.allow_public_cidr != any(
            network.prefixlen == 0 for network in networks
        ):
            raise ValueError("open listener network requires explicit approval")
        if self.mode == "caller":
            if networks:
                raise ValueError("caller has no source ACL")
            if not self.remote_host or self.remote_port is None:
                raise ValueError("caller requires remote endpoint")
            host = self.remote_host.removesuffix(".")
            if not all(HOST_LABEL.fullmatch(label) for label in host.split(".")):
                raise ValueError("invalid remote host")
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


def require_replacement_fields(schema: dict) -> None:
    """Advertise full replacement while keeping passphrase optional."""
    schema["required"] = [key for key in schema["properties"] if key != "passphrase"]


class ConfigReplace(ConfigWrite):
    """Explicit replacement of every public configuration field."""

    model_config = ConfigDict(json_schema_extra=require_replacement_fields)
    bind_port: Port = Field()

    @model_validator(mode="before")
    @classmethod
    def verify_complete(cls, value):
        """Check explicit presence, including nullable fields."""
        if isinstance(value, dict) and (
            Config.model_fields.keys() - value.keys() or value["bind_port"] is None
        ):
            raise ValueError("PUT requires all public fields and a concrete bind port")
        return value


@with_config(ConfigDict(extra="forbid", strict=True))
class ConfigPatch(TypedDict, total=False):
    """A supplied-key-only change set. Validate the merged model before writing."""

    name: str
    enabled: bool
    mode: Literal["caller", "listener"]
    bind_host: str
    bind_port: Port
    remote_host: str | None
    remote_port: RemotePort | None
    stream_id_policy: Literal["disabled", "optional", "required"]
    expected_stream_id: str | None
    outgoing_stream_id: str | None
    latency_ms: Annotated[int, Field(strict=True, ge=20, le=8000)]
    allowed_cidrs: list[str]
    allow_public_cidr: bool
    passphrase: Annotated[
        SecretStr | None, Field(json_schema_extra={"writeOnly": True})
    ]


class ChannelCreate(ConfigWrite):
    """Create an unused slot from the fixed ten-slot namespace."""

    slot: Slot


class Status(BaseModel):
    """Process observations with separately qualified historical evidence."""

    desired_state: Desired
    observed_state: str = "unknown"
    process_health: str = "unknown"
    source: Literal["simulation", "systemd", "none"] = "none"
    reliable: bool = False
    age_seconds: float | None = None
    runtime_generation: int | None = None
    applied_revision: int | None = None
    last_confirmed_state: str | None = None
    last_confirmed_health: str | None = None
    confirmed_at: datetime | None = None
    confirmed_generation: int | None = None
    quarantined: bool = False
    quarantine_reason: str | None = None
    quarantine_since: datetime | None = None
    quarantine_generation: int | None = None
    exit_confirmed: bool = False


class Channel(BaseModel):
    """Redacted channel representation."""

    id: UUID
    slot: Slot
    configuration: Config
    revision: int
    passphrase_configured: bool
    status: Status


class Telemetry(BaseModel):
    """Telemetry for one channel. Without a connected source it stays unavailable with a named reason.

    ``monitoring`` is present only when the control plane reads real Gateway, DVR and Proxy sources; each of its fields
    is a measured value or an explicit reason, never a guess.
    """

    available: bool = False
    reason: str | None = "supervisor_not_connected"
    monitoring: dict | None = None


class OperationAccepted(BaseModel):
    """A queued lifecycle operation. The result is observed through status."""

    operation_id: UUID
    status_url: str


class OperationView(BaseModel):
    """Operation progress without snapshots or secrets."""

    id: UUID
    channel: UUID
    action: str
    state: str
    generation: int
    created_at: datetime
    events: list[str]
