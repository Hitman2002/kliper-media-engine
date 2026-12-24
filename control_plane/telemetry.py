"""Real monitoring (V2): read what the media components publish, never invent it.

Every value is either measured by a named source and fresh, or ``available: false`` with a fixed reason. A source that
does not answer, is stale, is malformed or belongs to another channel makes its own fields unavailable; the last known
value is never presented as current. Sources are read-only: the Gateway health file, the DVR API (a reader token) and
the Proxy monitoring snapshot (proxy/prep/monitor.schema.json).
"""

from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
import time
from typing import Generic, Literal, TypeVar
from urllib.parse import urlsplit

from pydantic import BaseModel, model_validator

from .integration import Integration
from .links import canonical, gateway_config_path, gateway_health_path

T = TypeVar("T")
Reason = Literal[
    "not_configured",
    "no_endpoint",
    "request_failed",
    "stale",
    "unsupported_payload",
    "identity_mismatch",
    "signal_absent",
    "source_down",
]


class Reading(BaseModel, Generic[T]):
    """A value with its source, or the reason there is none."""

    available: bool
    value: T | None = None
    source: str | None = None
    reason: Reason | None = None

    @model_validator(mode="after")
    def exclusive(self):
        if self.available == (self.reason is not None) or (
            self.available and self.value is None
        ):
            raise ValueError("a reading is a value or a reason, never both or neither")
        return self


def have(value, source):
    return Reading(available=True, value=value, source=source)


def lack(reason, source=None):
    return Reading(available=False, reason=reason, source=source)


class ChannelMonitoring(BaseModel):
    channel_id: str
    slot: int
    gateway_state: Reading[str]
    signal: Reading[Literal["present", "absent"]]
    input_bitrate_kbps: Reading[float]
    rtt_ms: Reading[float]
    loss_percent: Reading[float]
    retransmissions: Reading[int]
    uptime_seconds: Reading[int]
    reconnects: Reading[int]
    dvr: Reading[str]
    proxy: Reading[str]
    video: Reading[dict]
    audio_tracks: Reading[list]


class MonitoringChannels(BaseModel):
    generated_at: datetime
    channels: list[ChannelMonitoring]


def number(value):
    return type(value) in {int, float} and value == value and abs(value) != float("inf")


def integer(value):
    return type(value) is int and value >= 0


GATEWAY_STATES = {
    "Idle",
    "Starting",
    "Listening",
    "Connecting",
    "Connected",
    "Receiving",
    "Reconnecting",
    "Stopping",
    "Stopped",
    "Error",
}


class Sources:
    """The three read-only sources. ``clock`` and ``fetch`` are injectable only so a test can control time and the wire."""

    def __init__(self, integration: Integration, clock=time.time, fetch=None):
        self.integration = integration
        self.clock = clock
        self.fetch = fetch or self.http_get

    # ---- Gateway: health.json, bound to the channel through the rendered gateway.json beside it -----------------
    def gateway(self, channel_id) -> dict:
        uid = canonical(channel_id)
        source = "gateway_health"
        try:
            config = json.loads(gateway_config_path(self.integration, uid).read_text())
            text = gateway_health_path(self.integration, uid).read_text()
        except FileNotFoundError:
            return {"error": "no_endpoint"}
        except (OSError, ValueError):
            return {"error": "unsupported_payload"}
        if (
            not isinstance(config, dict)
            or config.get("channel_id") != uid
            or config.get("health_path")
            != str(gateway_health_path(self.integration, uid))
        ):
            return {"error": "identity_mismatch"}
        try:
            health = json.loads(text)
        except ValueError:
            return {"error": "unsupported_payload"}
        if not isinstance(health, dict):
            return {"error": "unsupported_payload"}
        heartbeat = health.get("heartbeat_epoch")
        if not integer(heartbeat) or heartbeat > self.clock() + 2:
            return {"error": "unsupported_payload"}
        if self.clock() - heartbeat > self.integration.stale_seconds:
            return {"error": "stale"}
        needed = (
            ("connected_seconds", integer),
            ("reconnect_attempts", integer),
            ("last_packet_epoch", integer),
            ("rtt_ms", number),
            ("bitrate_mbps", number),
        )
        transport = health.get("srt_transport")
        if (
            health.get("state") not in GATEWAY_STATES
            or type(health.get("signal_present")) is not bool
            or not isinstance(transport, dict)
            or type(transport.get("active")) is not bool
            or any(not check(health.get(key)) for key, check in needed)
        ):
            return {"error": "unsupported_payload"}
        counters = (
            "connection_received_packets",
            "connection_detected_loss_packets",
            "connection_retransmitted_packets",
        )
        if any(not integer(transport.get(key)) for key in counters):
            return {"error": "unsupported_payload"}
        return {"health": health, "transport": transport, "source": source}

    # ---- DVR: recording status through its reader API -------------------------------------------------------
    def http_get(self, path):
        parts = urlsplit(self.integration.dvr_url)
        connection = http.client.HTTPConnection(
            parts.hostname, parts.port or 80, timeout=1.5
        )
        try:
            connection.request(
                "GET",
                path,
                headers={"Authorization": f"Bearer {self.integration.dvr_token()}"},
            )
            response = connection.getresponse()
            body = response.read(1 << 20)
            return response.status, body
        finally:
            connection.close()

    def dvr(self, channel_id) -> dict:
        uid = canonical(channel_id)
        if not self.integration.dvr_token_file:
            return {"error": "not_configured"}
        try:
            status, body = self.fetch(f"/api/v1/channels/{uid}/recording")
        except (OSError, ValueError, http.client.HTTPException):
            return {"error": "request_failed"}
        if status == 404:
            return {"error": "identity_mismatch"}
        if status != 200:
            return {"error": "request_failed"}
        try:
            data = json.loads(body)
        except ValueError:
            return {"error": "unsupported_payload"}
        if not isinstance(data, dict) or data.get("channel_id") != uid:
            return {"error": "identity_mismatch"}
        session = data.get("active_session")
        if (
            type(data.get("recorder_alive")) is not bool
            or type(data.get("gateway_connected")) is not bool
            or type(data.get("signal_present")) is not bool
            or not (session is None or isinstance(session, dict))
        ):
            return {"error": "unsupported_payload"}
        if session is not None and (
            session.get("channel_id") != uid
            or not isinstance(session.get("recording_session_id"), str)
            or not isinstance(session.get("state"), str)
        ):
            return {"error": "identity_mismatch"}
        return {"recording": data}

    # ---- Proxy: monitoring snapshot written per channel -------------------------------------------------------
    def proxy(self, channel_id) -> dict:
        uid = canonical(channel_id)
        if not self.integration.proxy_snapshot_dir:
            return {"error": "not_configured"}
        try:
            data = json.loads(
                (Path(self.integration.proxy_snapshot_dir) / f"{uid}.json").read_text()
            )
        except FileNotFoundError:
            return {"error": "no_endpoint"}
        except (OSError, ValueError):
            return {"error": "unsupported_payload"}
        if not isinstance(data, dict):
            return {"error": "unsupported_payload"}
        if data.get("channel_id") != uid:
            return {"error": "identity_mismatch"}
        observed = data.get("observed_at_us")
        states = {"STARTING", "RUNNING", "DRAINING", "COMPLETED", "FAILED", "UNKNOWN"}
        if (
            data.get("version") != "1.0"
            or data.get("contract_version") != "2.0"
            or not integer(observed)
            or data.get("encoder_state") not in states
        ):
            return {"error": "unsupported_payload"}
        if self.clock() * 1_000_000 - observed > 15_000_000:
            return {"error": "stale"}
        return {"snapshot": data}


def gateway_readings(result: dict) -> dict:
    """The Gateway-derived readings, from one parsed health file or from one reason."""
    names = (
        "gateway_state",
        "signal",
        "input_bitrate_kbps",
        "rtt_ms",
        "loss_percent",
        "retransmissions",
        "uptime_seconds",
        "reconnects",
    )
    if "error" in result:
        return {name: lack(result["error"], "gateway_health") for name in names}
    health, transport, src = result["health"], result["transport"], "gateway_health"
    out = {
        "gateway_state": have(health["state"], src),
        "signal": have("present" if health["signal_present"] else "absent", src),
        "uptime_seconds": have(health["connected_seconds"], src),
        "reconnects": have(health["reconnect_attempts"], src),
    }
    if not transport["active"]:
        for name in ("input_bitrate_kbps", "rtt_ms", "loss_percent", "retransmissions"):
            out[name] = lack("signal_absent", src)
        return out
    received = transport["connection_received_packets"]
    lost = transport["connection_detected_loss_packets"]
    out["input_bitrate_kbps"] = have(round(health["bitrate_mbps"] * 1000, 3), src)
    out["rtt_ms"] = have(float(health["rtt_ms"]), src)
    out["retransmissions"] = have(transport["connection_retransmitted_packets"], src)
    out["loss_percent"] = (
        have(round(100.0 * lost / (received + lost), 4), src)
        if received + lost
        else lack("signal_absent", src)
    )
    return out


def dvr_reading(result: dict) -> Reading[str]:
    if "error" in result:
        return lack(result["error"], "dvr_api")
    data = result["recording"]
    if not data["recorder_alive"]:
        return lack("source_down", "dvr_api")
    session = data["active_session"]
    if session is None:
        return have("idle", "dvr_api")
    return have(
        "recording" if session["state"] not in {"ended", "ENDED"} else "idle", "dvr_api"
    )


def proxy_reading(result: dict) -> Reading[str]:
    if "error" in result:
        return lack(result["error"], "proxy_snapshot")
    return have(result["snapshot"]["encoder_state"].lower(), "proxy_snapshot")


def monitor_channel(sources: Sources, channel) -> ChannelMonitoring:
    uid = canonical(channel.id)
    values = gateway_readings(sources.gateway(uid))
    return ChannelMonitoring(
        channel_id=uid,
        slot=channel.slot,
        dvr=dvr_reading(sources.dvr(uid)),
        proxy=proxy_reading(sources.proxy(uid)),
        # No Engine source carries codec or track information; saying so is the honest answer.
        video=lack("no_endpoint"),
        audio_tracks=lack("no_endpoint"),
        **values,
    )


def monitor_all(sources: Sources, channels) -> MonitoringChannels:
    return MonitoringChannels(
        generated_at=datetime.fromtimestamp(sources.clock(), timezone.utc),
        channels=[monitor_channel(sources, c) for c in channels],
    )
