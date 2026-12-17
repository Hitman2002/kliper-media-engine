"""Session and epoch scoped frame correspondence for closed HLS segments."""
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from fractions import Fraction
import json
import re
import subprocess

from .contract import (UNIX, VERSION, check_span, int64, packet_pts, version)


@dataclass(frozen=True)
class Epoch:
    session: str
    utc_anchor: datetime
    discontinuity: int
    original_pts: int
    elapsed_us: int
    fps: str

    def __post_init__(self):
        if not (re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", self.session)
                and self.utc_anchor.utcoffset() == timedelta(0)
                and self.discontinuity >= 0 and self.elapsed_us >= 0
                and re.fullmatch(r"[1-9]\d*/[1-9]\d*", self.fps)):
            raise ValueError("invalid epoch")

    def utc(self, pts):
        """Convert unwrapped input video PTS (90 kHz) to session UTC."""
        us = self.elapsed_us + round(Fraction((pts - self.original_pts) * 100, 9))
        return (self.utc_anchor + timedelta(microseconds=us)).isoformat(timespec="microseconds")

    def measure(self, path, original, step, offset):
        """Match in presentation order and reject loss, duplicates or retiming."""
        data = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries",
            "packet=stream_index,pts,dts,flags:stream=index,codec_type,codec_name,time_base:stream_tags=language",
            "-of", "json", path], timeout=8, stderr=subprocess.DEVNULL))
        streams = data["streams"]
        if streams[0]["time_base"] != "1/90000" or streams[0]["codec_type"] != "video":
            raise ValueError("unexpected timebase")
        video = [p for p in data["packets"] if p["stream_index"] == 0]
        if not video or "K" not in video[0]["flags"]:
            raise ValueError("missing keyframe")
        frames = []
        index, source = original.get(timeout=1)
        expected = source + offset if offset is not None else int(video[0]["pts"]) % (1 << 33)
        for position, pts in enumerate(packet_pts(video, expected)):
            if position:
                index, source = original.get(timeout=1)
            if offset is None:
                offset = int64(pts - source)
            if source + offset != pts:
                raise ValueError("nonconstant mux offset")
            frames.append([index, source, pts])
        start = frames[0][1]
        end = frames[-1][1] + round(90000 * step / Fraction(self.fps))
        check_span(start, end)
        check_span(frames[0][2], end + offset)
        duration = (end - start) / 90000
        return {**asdict(self), "utc_anchor": self.utc_anchor.isoformat(),
                "frame_step": step, "source": "proxy", "sequence": int(path.stem), "closed": True,
                "program_date_time": self.utc(start), "utc_end": self.utc(end),
                "duration": duration, "tracks": streams, "frames": frames,
                "original_ticks": [start, end], "mux_offset_ticks": offset,
                "proxy_ticks": [frames[0][2], end + offset]}


@dataclass(frozen=True)
class RecorderEpoch(Epoch):
    """Immutable original timeline reference and an independent proxy generation."""
    original_timeline_id: int
    proxy_generation: int
    start_original_pts: int
    contract_version: str = VERSION

    def __post_init__(self):
        super().__post_init__()
        if self.contract_version != VERSION or self.discontinuity != self.proxy_generation:
            raise ValueError("inconsistent proxy generation or version")
        for field in (self.discontinuity, self.original_timeline_id,
                      self.proxy_generation, self.elapsed_us):
            if int64(field) < 0:
                raise ValueError("negative identifier or elapsed time")
        if int64(self.start_original_pts) < int64(self.original_pts):
            raise ValueError("start precedes timeline anchor")

    @classmethod
    def from_observer(cls, event, generation, start_original_pts):
        """Translate recorder discontinuity exactly once at the input boundary."""
        if "contract_version" in event and version(event) != VERSION:
            raise ValueError("v2 observer required")
        if (event.get("start_original_pts", start_original_pts) != start_original_pts
                or event.get("original_timeline_id", event["discontinuity"]) != event["discontinuity"]):
            raise ValueError("recorder identity mismatch")
        anchor = UNIX + timedelta(microseconds=int64(event["utc_anchor_us"]))
        return cls(event["session"], anchor, generation, event["original_pts"],
                   event["elapsed_us"], event["fps"], event["discontinuity"],
                   generation, start_original_pts)


    @classmethod
    def from_open(cls, event, opened, profile):
        """Check the DVR reservation against the original observer announcement."""
        if (version(opened) != VERSION or version(event) != VERSION
                or opened["type"] != "open" or opened["state"] != "STARTING"
                or opened["backend"] != profile.backend):
            raise ValueError("invalid DVR reservation")
        for field in ("session", "original_timeline_id", "original_pts", "elapsed_us",
                      "start_original_pts", "fps", "utc_anchor_us"):
            if opened[field] != event[field]:
                raise ValueError("DVR and observer references disagree")
        return cls.from_observer(event, opened["proxy_generation"], event["start_original_pts"])


def locate(metadata, session, discontinuity, proxy_pts):
    """Resolve an exact displayed sample only. Never round across missing frames."""
    if version(metadata) == VERSION and metadata["proxy_generation"] != discontinuity:
        raise LookupError("wrong generation")
    if (metadata["session"], metadata["discontinuity"]) != (session, discontinuity):
        raise LookupError("wrong session or discontinuity")
    for index, original, proxy in metadata["frames"]:
        if proxy == proxy_pts:
            return index, original
    raise LookupError("frame unavailable")
