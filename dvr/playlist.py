"""HLS EVENT playlist of one recording session.

Entries are only appended. MEDIA-SEQUENCE stays 0 because no segment of a
session is ever removed; a segment whose file is missing or damaged keeps its
place and is marked EXT-X-GAP.
"""

from datetime import datetime, timezone


def utc_text(us: int) -> str:
    moment = datetime.fromtimestamp(us // 1_000_000, timezone.utc)
    return f"{moment:%Y-%m-%dT%H:%M:%S}.{us % 1_000_000 // 1000:03d}Z"


def render(session: dict, segments: list, missing=frozenset()) -> str:
    lines = [
        "#EXTM3U",
        f"#EXT-X-VERSION:{8 if missing else 3}",
        f"#EXT-X-TARGETDURATION:{session['target_duration']}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:EVENT",
    ]
    for segment in segments:
        if segment["discontinuity"]:
            lines.append("#EXT-X-DISCONTINUITY")
        lines.append(f"#EXT-X-PROGRAM-DATE-TIME:{utc_text(segment['utc_us'])}")
        if segment["seq"] in missing:
            lines.append("#EXT-X-GAP")
        lines.append(f"#EXTINF:{segment['duration']:.3f},")
        lines.append(segment["name"])
    if session["state"] in ("completed", "failed"):
        lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"
