"""Recorder-owned clock and identity for the negotiated v2 observer."""
from datetime import datetime, timedelta, timezone
from fractions import Fraction
import math

VERSION = "2.0"
WRAP = 1 << 33
MAX_TICKS = 720000
UNIX = datetime(1970, 1, 1, tzinfo=timezone.utc)


def int64(value):
    if type(value) is not int or not -(1 << 63) <= value < (1 << 63):
        raise ValueError("expected signed int64")
    return value


def version(message):
    """An absent version denotes the original read-only archive format."""
    value = message.get("contract_version", "1.0")
    if value not in ("1.0", VERSION):
        raise ValueError("unsupported contract version")
    return value


def lift(raw, reference):
    """Resolve a modular stamp against a trusted point less than half a cycle away."""
    delta = (int64(raw) - int64(reference)) % WRAP
    if delta == WRAP // 2:
        raise ValueError("ambiguous clock cycle")
    return int64(reference + (delta - WRAP if delta > WRAP // 2 else delta))


def packet_pts(video, expected):
    """Decode-order DTS first, presentation-order PTS second, including B frames."""
    dts = expected
    times = []
    for packet in video:
        dts = lift(int(packet.get("dts", packet["pts"])), dts)
        times.append(lift(int(packet["pts"]), dts))
    return sorted(times)


def segment_target(gop, step, fps):
    """Upper bound for fixed GOP keyframe cuts at two-second HLS targets."""
    period = Fraction(gop * step, 1) / Fraction(fps)
    duration = period * math.ceil(2 / period)
    if duration * 90000 > MAX_TICKS:
        raise ValueError("GOP exceeds 720000 ticks")
    return math.ceil(duration)


def check_span(start, end):
    if not 0 < int64(end) - int64(start) <= MAX_TICKS:
        raise ValueError("segment outside (0,720000] ticks")


def identity(epoch):
    return dict(contract_version=VERSION, session=epoch.session, source="proxy",
                original_timeline_id=epoch.original_timeline_id,
                proxy_generation=epoch.proxy_generation,
                discontinuity=epoch.proxy_generation)


def start_message(epoch, profile):
    """Serialize the negotiated generation, without inspecting GPU hardware."""
    if profile.backend not in ("cpu", "nvenc") or (profile.nvdec and profile.backend != "nvenc"):
        raise ValueError("explicit integrated backend required")
    segment_target(profile.gop, 2 if profile.fps == "half" else 1, epoch.fps)
    return dict(**identity(epoch), backend=profile.backend,
                utc_anchor_us=(epoch.utc_anchor - UNIX) // timedelta(microseconds=1),
                original_pts=epoch.original_pts, elapsed_us=epoch.elapsed_us,
                start_original_pts=epoch.start_original_pts, fps=epoch.fps,
                frame_step=2 if profile.fps == "half" else 1, gop=profile.gop)


CAPABILITIES = ("unwrapped_pts", "generation_identity", "start_original_pts",
                "explicit_backend", "ack", "end_status")


def offer_contract():
    return dict(contract_version=VERSION, required_capabilities=list(CAPABILITIES))


def open_request(event, profile, owner, negotiated):
    """Request a DVR-owned generation only after capability negotiation."""
    if version(negotiated) != VERSION or not set(CAPABILITIES) <= set(negotiated["capabilities"]):
        raise ValueError("incompatible DVR capabilities")
    if (version(event) != VERSION or event["discontinuity"] != event["original_timeline_id"]
            or profile.backend not in ("cpu", "nvenc") or not owner):
        raise ValueError("invalid recorder announcement or backend")
    segment_target(profile.gop, 2 if profile.fps == "half" else 1, event["fps"])
    return dict(contract_version=VERSION, type="open", session=event["session"],
                original_timeline_id=event["original_timeline_id"],
                start_original_pts=int64(event["start_original_pts"]), fps=event["fps"],
                backend=profile.backend, owner=owner)


def running_message(epoch, profile):
    """Send after successful start. The owner renews the lease separately."""
    return dict(**identity(epoch), type="running", active_backend=profile.backend,
                device="0" if profile.backend == "nvenc" else "cpu",
                profile=start_message(epoch, profile))
