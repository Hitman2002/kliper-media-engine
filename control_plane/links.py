"""One identity per channel across the control plane, the Gateway and the DVR (V1).

The control plane's channel UUID is the identity. The Gateway's ``channel_id`` is that UUID as text, the DVR's channel is
that same UUID, and the Gateway's DVR socket path is derived from it, so nothing is mapped by hand and nothing can drift
silently. ``render_*`` produce the Gateway and DVR configuration from the control plane's record; ``verify_links`` checks
an existing configuration against it and names every difference. The Gateway health file carries no channel identity of its
own, so the telemetry reader binds it through the rendered configuration in the same per-channel directory.
"""

from pathlib import Path
from uuid import UUID

from .integration import Integration
from .models import Channel

OUTPUT_QUEUE_BYTES = 4194304
DVR_QUEUE_BYTES = 8388608
MAX_OUTPUT_BYTES = 8 << 30


def canonical(channel_id) -> str:
    """The one spelling of a channel identity: a lower-case canonical UUID."""
    return str(UUID(str(channel_id)))


def gateway_config_path(integration: Integration, channel_id) -> Path:
    return integration.gateway_dir(canonical(channel_id)) / "gateway.json"


def gateway_health_path(integration: Integration, channel_id) -> Path:
    return integration.gateway_dir(canonical(channel_id)) / "health.json"


def dvr_socket_path(integration: Integration, channel_id) -> str:
    return f"{integration.dvr_root}/run/{canonical(channel_id)}.sock"


def render_gateway_config(
    channel: Channel, integration: Integration, output_path: str
) -> dict:
    """The Gateway configuration for this channel. The passphrase is never embedded, only a file reference."""
    config = channel.configuration
    uid = canonical(channel.id)
    encrypted = channel.passphrase_configured
    return {
        "channel_id": uid,
        "enabled": config.enabled,
        "mode": config.mode,
        "bind_host": str(config.bind_host),
        "bind_port": config.bind_port,
        "remote_host": config.remote_host,
        "remote_port": config.remote_port,
        "stream_id_policy": config.stream_id_policy,
        "expected_stream_id": config.expected_stream_id,
        "outgoing_stream_id": config.outgoing_stream_id,
        "latency_ms": config.latency_ms,
        "encryption": encrypted,
        "passphrase_file": str(integration.gateway_dir(uid) / "passphrase")
        if encrypted
        else None,
        "allowed_cidrs": list(config.allowed_cidrs),
        "allow_public_cidr": config.allow_public_cidr,
        "reconnect_policy": {"initial_ms": 500, "max_ms": 5000},
        "configuration_revision": channel.revision,
        "test_output_path": output_path,
        "max_output_bytes": MAX_OUTPUT_BYTES,
        "output_queue_bytes": OUTPUT_QUEUE_BYTES,
        # The test file sink is off: the DVR is the recorder, the control plane reads the health file.
        "file_sink_enabled": False,
        "file_sink_required": False,
        "health_path": str(gateway_health_path(integration, uid)),
        "dvr_sink": {
            "enabled": True,
            "socket_path": dvr_socket_path(integration, uid),
            "queue_bytes": DVR_QUEUE_BYTES,
        },
    }


def render_dvr_channels(channels) -> dict:
    """The ``channels`` object of the DVR settings: exactly the control plane's UUIDs."""
    return {canonical(c.id): {"name": c.configuration.name} for c in channels}


def verify_links(
    channel: Channel, integration: Integration, gateway: dict, dvr_channels: dict
) -> list[str]:
    """Every difference between the control plane's identity and an existing Gateway/DVR configuration."""
    uid = canonical(channel.id)
    found = []
    if not isinstance(gateway, dict):
        return ["the Gateway configuration is not an object"]
    if gateway.get("channel_id") != uid:
        found.append("the Gateway channel_id is not this channel's UUID")
    if gateway.get("health_path") != str(gateway_health_path(integration, uid)):
        found.append("the Gateway health_path is not this channel's directory")
    sink = gateway.get("dvr_sink")
    if not isinstance(sink, dict) or sink.get("socket_path") != dvr_socket_path(
        integration, uid
    ):
        found.append("the Gateway DVR socket does not belong to this channel's UUID")
    if gateway.get("configuration_revision") != channel.revision:
        found.append("the Gateway configuration revision is not the current one")
    if not isinstance(dvr_channels, dict) or uid not in dvr_channels:
        found.append("the DVR does not know this channel's UUID")
    extra = (
        {k for k in dvr_channels if k != uid}
        if isinstance(dvr_channels, dict)
        else set()
    )
    for other in sorted(extra):
        try:
            if canonical(other) != other:
                found.append(f"the DVR lists a non-canonical identity {other[:8]}")
        except ValueError:
            found.append("the DVR lists an identifier that is not a UUID")
    return found
