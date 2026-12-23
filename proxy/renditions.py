"""Alternate audio renditions derived from a muxed Proxy HLS directory, by stream copy only.

The Proxy writes MPEG-TS segments that carry the video and every audio track (`proxy/profile.py`). hls.js plays
only the first audio PID of such a segment, so an operator cannot choose a track. This module leaves that muxed
output, its hashes and its frame map untouched and publishes a second view next to it:

    master.m3u8            EXT-X-MEDIA audio renditions + one video variant
    v.m3u8,  v/NNN.ts      video only
    a0.m3u8, a0/NNN.ts     audio track 0 only (a1, a2 ... likewise)

Every derived segment is made with `-c copy -copyts`: no decoding, no re-encoding, the same packets with the same
timestamps, so the tracks stay in sync and nothing is lost. A stream with fewer than two audio tracks gets no view.
"""
from pathlib import Path
import re
import subprocess

SEGMENT = re.compile(r"^(\d{9})\.ts$")


def audio_count(segment, ffprobe="ffprobe"):
    out = subprocess.run([ffprobe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                          "-of", "csv=p=0", str(segment)], capture_output=True, text=True, timeout=30, check=True)
    return len(set(out.stdout.split()))  # ffprobe prints each stream twice in csv mode


def split_segment(segment, targets, ffmpeg="ffmpeg"):
    """One input, one output per stream: `targets` maps a ffmpeg stream selector (`0:v:0`, `0:a:1`) to a path."""
    args = [ffmpeg, "-v", "error", "-xerror", "-y", "-copyts", "-i", str(segment)]
    for selector, path in targets.items():
        args += ["-map", selector, "-c", "copy", "-avoid_negative_ts", "disabled", "-muxdelay", "0",
                 "-muxpreload", "0", "-f", "mpegts", str(path)]
    subprocess.run(args, check=True, timeout=60, stderr=subprocess.PIPE)


def _segments(playlist):
    """(line index, segment name) for each URI line of a media playlist."""
    lines = playlist.splitlines()
    return lines, [(i, line) for i, line in enumerate(lines) if SEGMENT.match(line)]


def _rendition_playlist(lines, found, folder):
    out = list(lines)
    for i, name in found:
        out[i] = f"{folder}/{name}"
    return "\n".join(out) + "\n"


def master(names, bandwidth, codecs=None):
    media = [f'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="{name}",DEFAULT={"YES" if n == 0 else "NO"},'
             f'AUTOSELECT=YES,URI="a{n}.m3u8"' for n, name in enumerate(names)]
    info = f'#EXT-X-STREAM-INF:BANDWIDTH={int(bandwidth)},AUDIO="audio"' + (f',CODECS="{codecs}"' if codecs else "")
    return "\n".join(["#EXTM3U", "#EXT-X-VERSION:3", *media, info, "v.m3u8"]) + "\n"


def publish(directory, names=None, bandwidth=400_000, codecs=None, ffmpeg="ffmpeg", ffprobe="ffprobe"):
    """Derive the renditions of every segment listed in `directory/index.m3u8`; idempotent, drops what left the window.

    Returns the number of audio tracks (0 when there is nothing to offer). `index.m3u8` is never modified. Playlists
    are replaced atomically and only after all of their segments exist.
    """
    root = Path(directory)
    index = root / "index.m3u8"
    if not index.is_file():
        return 0
    lines, found = _segments(index.read_text())
    if not found:
        return 0
    count = audio_count(root / found[0][1], ffprobe)
    if count < 2:
        return 0
    names = names or [f"Traka {n + 1}" for n in range(count)]
    if len(names) != count:
        raise ValueError(f"{count} audio tracks, {len(names)} names")
    folders = ["v"] + [f"a{n}" for n in range(count)]
    selectors = ["0:v:0"] + [f"0:a:{n}" for n in range(count)]
    for folder in folders:
        (root / folder).mkdir(exist_ok=True)
    for _, name in found:
        wanted = {sel: root / folder / name for folder, sel in zip(folders, selectors)
                  if not (root / folder / name).exists()}
        if wanted:
            split_segment(root / name, {sel: path.with_suffix(".part.ts") for sel, path in wanted.items()}, ffmpeg)
            for path in wanted.values():
                path.with_suffix(".part.ts").replace(path)
    for folder in folders:
        target = root / f"{folder}.m3u8"
        temporary = root / f"{folder}.m3u8.tmp"
        temporary.write_text(_rendition_playlist(lines, found, folder))
        temporary.replace(target)
    live = {name for _, name in found}
    for folder in folders:
        for stale in (root / folder).glob("*.ts"):
            if stale.name not in live:
                stale.unlink()
    (root / "master.m3u8.tmp").write_text(master(names, bandwidth, codecs))
    (root / "master.m3u8.tmp").replace(root / "master.m3u8")
    return count
