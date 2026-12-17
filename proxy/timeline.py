"""Session and epoch scoped frame correspondence for closed HLS segments."""
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from fractions import Fraction
import json
import re
import subprocess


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
        us = self.elapsed_us + round((pts - self.original_pts) * 100 / 9)
        return (self.utc_anchor + timedelta(microseconds=us)).isoformat(timespec="microseconds")

    def measure(self, path, original, step, offset):
        """Match in presentation order and reject loss, duplicates or retiming."""
        data = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries",
            "packet=stream_index,pts,flags:stream=index,codec_type,codec_name,time_base:stream_tags=language",
            "-of", "json", path], timeout=8, stderr=subprocess.DEVNULL))
        streams = data["streams"]
        if streams[0]["time_base"] != "1/90000" or streams[0]["codec_type"] != "video":
            raise ValueError("unexpected timebase")
        video = [p for p in data["packets"] if p["stream_index"] == 0]
        if not video or "K" not in video[0]["flags"]:
            raise ValueError("missing keyframe")
        frames = []
        for pts in sorted(int(p["pts"]) for p in video):
            index, source = original.get(timeout=1)
            if offset is None:
                offset = pts - source
            if source + offset != pts:
                raise ValueError("nonconstant mux offset")
            frames.append([index, source, pts])
        start = frames[0][1]
        end = frames[-1][1] + round(90000 * step / Fraction(self.fps))
        duration = (end - start) / 90000
        return {**asdict(self), "utc_anchor": self.utc_anchor.isoformat(),
                "frame_step": step, "source": "proxy", "sequence": int(path.stem), "closed": True,
                "program_date_time": self.utc(start), "utc_end": self.utc(end),
                "duration": duration, "tracks": streams, "frames": frames,
                "original_ticks": [start, end], "mux_offset_ticks": offset,
                "proxy_ticks": [frames[0][2], end + offset]}


def locate(metadata, session, discontinuity, proxy_pts):
    """Resolve an exact displayed sample only. Never round across missing frames."""
    if (metadata["session"], metadata["discontinuity"]) != (session, discontinuity):
        raise LookupError("wrong session or discontinuity")
    for index, original, proxy in metadata["frames"]:
        if proxy == proxy_pts:
            return index, original
    raise LookupError("frame unavailable")
