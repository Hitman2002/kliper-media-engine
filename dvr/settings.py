"""DVR settings from an owner-only JSON file (docs/dvr-architecture.md)."""

from dataclasses import dataclass
import json
import re
from uuid import UUID

from control_plane.secret_file import private_file


@dataclass(frozen=True)
class Settings:
    root: str
    channels: dict
    quota_bytes: int
    min_free_bytes: int = 2 << 30
    segment_seconds: float = 2.0
    max_segment_seconds: float = 10.0
    proxy_target_seconds: int = 8  # fixed TARGETDURATION of the proxy playlist
    proxy_lease_seconds: int = 60  # a generation's owner must renew within this
    idle_close_seconds: float = 5.0
    stop_wait_seconds: float = (
        1.0  # a Stop waits at most this long for the unit in flight to end
    )
    feed_close_seconds: float = 2.0  # one deadline for closing the proxy feed journal
    retention_days: int = 30
    archive_root: str | None = None
    public_base_url: str = "http://127.0.0.1:18880"
    credentials: tuple = ()

    @classmethod
    def load(cls, path: str):
        data = json.loads(private_file(path))
        data["credentials"] = tuple(data.get("credentials", ()))
        settings = cls(**data)
        for channel_id in settings.channels:
            if str(UUID(channel_id)) != channel_id:
                raise ValueError("channel IDs must be canonical UUIDs")
        # sun_path holds 107 bytes: <root>/run/<uuid>.sock must fit.
        if not settings.root.startswith("/") or len(settings.root.encode()) > 60:
            raise ValueError("root must be an absolute path of at most 60 bytes")
        if not (1 <= settings.segment_seconds <= settings.max_segment_seconds <= 30):
            raise ValueError("invalid segment durations")
        if not 0 <= settings.stop_wait_seconds <= 5:
            raise ValueError("stop_wait_seconds must be 0..5")
        # Contract v2.0 fixes 8 s (720000 ticks) as the upper bound; a smaller
        # value is stricter, a larger one is not allowed.
        if (
            isinstance(settings.proxy_target_seconds, bool)
            or not isinstance(settings.proxy_target_seconds, int)
            or not 1 <= settings.proxy_target_seconds <= 8
        ):
            raise ValueError("proxy_target_seconds must be an integer of 1..8")
        if settings.quota_bytes <= 0 or settings.min_free_bytes < 0:
            raise ValueError("invalid storage limits")
        for item in settings.credentials:
            if item["role"] not in {"monitor", "manage"} or not re.fullmatch(
                "[a-f0-9]{64}", item["digest"]
            ):
                raise ValueError("invalid credential")
        return settings
