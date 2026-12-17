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


def render_proxy(rows: list, target: int, final: bool, missing=frozenset()) -> str:
    """Proxy DVR playlist; `rows` are the listed segments in (epoch, seq) order."""
    lines = [
        "#EXTM3U",
        f"#EXT-X-VERSION:{8 if missing else 6}",
        "#EXT-X-INDEPENDENT-SEGMENTS",
        f"#EXT-X-TARGETDURATION:{target}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:EVENT",
    ]
    previous = None
    for row in rows:
        key = (row["epoch"], row["seq"])
        if previous and key != (previous[0], previous[1] + 1):
            lines.append("#EXT-X-DISCONTINUITY")
        previous = key
        lines.append(f"#EXT-X-PROGRAM-DATE-TIME:{utc_text(row['utc_us'])}")
        if key in missing:
            lines.append("#EXT-X-GAP")
        lines.append(f"#EXTINF:{row['duration']:.6f},")
        lines.append(f"{row['epoch']}/{row['seq']:09d}.ts")
    if final:
        lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"
