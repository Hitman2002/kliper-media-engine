"""Reference composition of contract 2.0 messages from the shared fixtures.

The Proxy side builds the same fields from its own encoder output. Everything
here derives from the recorder's ``epoch`` announcement and the fixture frames,
so a producer can compare its messages with these field by field.
"""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from dvr.proxy_store import expected_us

FIXTURES = Path(__file__).parent / "fixtures" / "dvr-2c1"
INDEX = json.loads((FIXTURES / "fixtures.json").read_text())
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def case(name):
    return next(c for c in INDEX["cases"] if c["name"] == name)


def iso(us: int) -> str:
    return (EPOCH + timedelta(microseconds=us)).isoformat(timespec="microseconds")


def original(name) -> bytes:
    return (FIXTURES / case(name)["original"]).read_bytes()


def segment_ts(segment) -> bytes:
    return (FIXTURES / segment["ts"]).read_bytes()


def compose(
    fixture,
    segment,
    announcement,
    generation,
    *,
    sequence=None,
    first_index=None,
    backend="cpu",
):
    """The closed-pair message of `segment` for the generation announced by the
    recorder with `announcement` (the ``epoch`` dict)."""
    frames = [list(f) for f in segment["frames"]]
    if first_index is not None:  # a new generation counts input frames from 0
        base = frames[0][0]
        for frame in frames:
            frame[0] -= base - first_index
    meta = {
        "contract_version": "2.0",
        "source": "proxy",
        "closed": True,
        "session": announcement["session"],
        "discontinuity": generation,
        "proxy_generation": generation,
        "sequence": segment["sequence"] if sequence is None else sequence,
        "original_timeline_id": announcement["original_timeline_id"],
        "utc_anchor": iso(announcement["utc_anchor_us"]),
        "utc_anchor_us": announcement["utc_anchor_us"],
        "original_pts": announcement["original_pts"],
        "elapsed_us": announcement["elapsed_us"],
        "start_original_pts": announcement["start_original_pts"],
        "fps": announcement["fps"],
        "backend": backend,
        "frame_step": segment["frame_step"],
        "frames": frames,
        "mux_offset_ticks": frames[0][2] - frames[0][1],
        "original_ticks": list(segment["original_ticks"]),
        "proxy_ticks": list(segment["proxy_ticks"]),
        "tracks": segment["tracks"],
    }
    span = meta["proxy_ticks"][1] - meta["proxy_ticks"][0]
    meta["duration"] = span / 90000
    meta["program_date_time"] = iso(expected_us(meta, frames[0][1]))
    meta["utc_end"] = iso(expected_us(meta, meta["original_ticks"][1]))
    return meta


def to_legacy(meta, shift=0):
    """The unlabelled 1.0 form; `shift` reproduces the wrapped original values."""
    legacy = {
        k: v
        for k, v in meta.items()
        if k
        not in (
            "contract_version",
            "proxy_generation",
            "original_timeline_id",
            "start_original_pts",
            "utc_anchor_us",
            "backend",
        )
    }
    legacy["frames"] = [[i, o + shift, p] for i, o, p in meta["frames"]]
    legacy["mux_offset_ticks"] = meta["mux_offset_ticks"] - shift
    legacy["original_ticks"] = [t + shift for t in meta["original_ticks"]]
    return legacy
