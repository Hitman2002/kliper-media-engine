"""Alternate audio renditions derived from a muxed Proxy HLS directory by selecting MPEG-TS packets.

The Proxy writes MPEG-TS segments that carry the video and every audio track (`proxy/profile.py`). hls.js plays
only the first audio PID of such a segment, so an operator cannot choose a track. This module leaves that muxed
output, its hashes and its frame map untouched and publishes a second view next to it:

    master.m3u8            EXT-X-MEDIA audio renditions + one video variant
    v.m3u8,  v/NNN.ts      video only
    a0.m3u8, a0/NNN.ts     audio track 0 only (a1, a2 ... likewise)

A derived segment is a pure function of the source segment bytes and the selector (`derive`). It is made of the
source's own TS packets, copied byte for byte: the PAT and SDT, the packets of the selected PID (continuity counters,
adaptation fields, PES payload, PTS and DTS unchanged, so a legitimate source discontinuity stays where it was) and
the PMT, rewritten to list only the selected stream. The only packets that do not come from the source are the
PCR-only packets an audio rendition needs on its own PID; they carry the source's PCR values and repeat the
continuity counter of the previous packet of that PID, as ISO/IEC 13818-1 requires for adaptation-only packets.
Nothing is decoded or re-encoded and no external program is run. A stream with fewer than two audio tracks gets no
view.

A derived segment is identified by SHA-256(source segment) + selector + `PARAMETERS`; `SegmentCache` stores them under
that identity and refuses empty, truncated or altered entries.
"""

from contextlib import contextmanager
import fcntl
import hashlib
import math
import os
from pathlib import Path
import re
import tempfile

PARAMETERS = "tsfilter1"  # bump when `derive` changes the bytes it produces
PACKET = 188
SEGMENT = re.compile(r"^(\d{9})\.ts$")
TRACK = re.compile(r"^(?:v|a\d+)$")
VIDEO_TYPES = {0x01, 0x02, 0x10, 0x1B, 0x24, 0x42}
AUDIO_TYPES = {0x03, 0x04, 0x0F, 0x11, 0x81, 0x87}
AUDIO_DESCRIPTORS = {0x6A, 0x7A, 0x81, 0x7F}  # AC-3, E-AC-3, ATSC AC-3, extension
DEFAULT_NAME = "Traka {}"


class SegmentError(ValueError):
    """The bytes are not a usable MPEG-TS segment, or do not have what the selector asks for."""


# ---------------------------------------------------------------------------------------------------------------
# MPEG-TS packet level
# ---------------------------------------------------------------------------------------------------------------


def _crc32(data):
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc


def _check(data):
    if not data or len(data) % PACKET:
        raise SegmentError("segment size is not a whole number of TS packets")
    if any(data[i] != 0x47 for i in range(0, len(data), PACKET)):
        raise SegmentError("segment is not aligned to TS sync bytes")


def _pid(packet):
    return ((packet[1] & 0x1F) << 8) | packet[2]


def _payload(packet):
    """The payload bytes of a packet, or b"" when it has none."""
    control = (packet[3] >> 4) & 3
    if not control & 1:
        return b""
    start = 4
    if control & 2:
        start += 1 + packet[4]
    return packet[start:] if start < PACKET else b""


def _section(data, pid):
    """The first complete PSI section carried by `pid` (PAT or PMT), which must fit one packet."""
    for i in range(0, len(data), PACKET):
        packet = data[i : i + PACKET]
        if _pid(packet) == pid and packet[1] & 0x40:
            body = _payload(packet)
            if not body:
                continue
            body = body[1 + body[0] :]
            if len(body) < 3:
                continue
            length = ((body[1] & 0x0F) << 8) | body[2]
            if len(body) < 3 + length:
                raise SegmentError("PSI section spans several packets")
            return packet, body[: 3 + length]
    raise SegmentError(f"no PSI section on PID {pid}")


def parse(data):
    """(pmt pid, pcr pid, [(kind, pid, stream type, es info)]) of the first program; kind is `v`, `a` or `x`."""
    _check(data)
    _, pat = _section(data, 0)
    if pat[0] != 0x00:
        raise SegmentError("PID 0 does not carry a PAT")
    programs = [
        (((pat[8 + n] << 8) | pat[9 + n]), ((pat[10 + n] & 0x1F) << 8) | pat[11 + n])
        for n in range(0, len(pat) - 12, 4)
        if (pat[8 + n] << 8) | pat[9 + n]
    ]
    if not programs:
        raise SegmentError("PAT lists no program")
    pmt_pid = programs[0][1]
    _, pmt = _section(data, pmt_pid)
    if pmt[0] != 0x02:
        raise SegmentError("the program map PID does not carry a PMT")
    pcr_pid = ((pmt[8] & 0x1F) << 8) | pmt[9]
    position = 12 + (((pmt[10] & 0x0F) << 8) | pmt[11])
    streams = []
    while position + 5 <= len(pmt) - 4:
        stream_type = pmt[position]
        pid = ((pmt[position + 1] & 0x1F) << 8) | pmt[position + 2]
        info_length = ((pmt[position + 3] & 0x0F) << 8) | pmt[position + 4]
        info = bytes(pmt[position + 5 : position + 5 + info_length])
        kind = "x"
        if stream_type in VIDEO_TYPES:
            kind = "v"
        elif stream_type in AUDIO_TYPES or (stream_type == 0x06 and _has_audio_descriptor(info)):
            kind = "a"
        streams.append((kind, pid, stream_type, info))
        position += 5 + info_length
    return pmt_pid, pcr_pid, streams


def _has_audio_descriptor(info):
    position = 0
    while position + 2 <= len(info):
        if info[position] in AUDIO_DESCRIPTORS:
            return True
        position += 2 + info[position + 1]
    return False


def audio_count(segment):
    """Number of audio tracks of a segment given as bytes or as a path."""
    data = segment if isinstance(segment, (bytes, bytearray)) else Path(segment).read_bytes()
    return sum(1 for kind, *_ in parse(bytes(data))[2] if kind == "a")


def _select(streams, selector):
    video = [s for s in streams if s[0] == "v"]
    audio = [s for s in streams if s[0] == "a"]
    if selector == "v":
        chosen = video[:1]
    elif re.fullmatch(r"a\d+", selector or ""):
        chosen = audio[int(selector[1:]) : int(selector[1:]) + 1]
    else:
        raise SegmentError(f"unknown selector {selector!r}")
    if not chosen:
        raise SegmentError(f"the segment has no stream for selector {selector!r}")
    return chosen[0]


def _pmt_packet(packet, pcr_pid, stream):
    """The source PMT packet, rewritten to list one stream; same PID, continuity counter and version."""
    body = _payload(packet)
    section = body[1 + body[0] :]
    length = ((section[1] & 0x0F) << 8) | section[2]
    section = section[: 3 + length]
    program_info = section[10 : 12 + (((section[10] & 0x0F) << 8) | section[11])]
    entry = (
        bytes([stream[2], 0xE0 | (stream[1] >> 8), stream[1] & 0xFF, 0xF0 | (len(stream[3]) >> 8), len(stream[3]) & 0xFF])
        + stream[3]
    )
    head = bytearray(section[:8])
    head += bytes([0xE0 | (pcr_pid >> 8), pcr_pid & 0xFF]) + program_info + entry
    total = len(head) + 4 - 3
    head[1] = (section[1] & 0xF0) | (total >> 8)
    head[2] = total & 0xFF
    head += _crc32(bytes(head)).to_bytes(4, "big")
    out = bytearray(packet[:4])
    out[3] = (out[3] & 0x0F) | 0x10  # payload only
    out += bytes([0]) + head
    if len(out) > PACKET:
        raise SegmentError("rewritten PMT does not fit one packet")
    out += bytes([0xFF]) * (PACKET - len(out))
    return bytes(out)


def _pcr_values(packet):
    """(PCR bytes, discontinuity flag) when the packet carries a PCR, else None."""
    control = (packet[3] >> 4) & 3
    if control & 2 and packet[4] >= 7 and packet[5] & 0x10:
        return bytes(packet[6:12]), bool(packet[5] & 0x80)
    return None


def _pcr_only(pid, counter, pcr, discontinuity):
    flags = 0x10 | (0x80 if discontinuity else 0)
    out = bytes([0x47, (pid >> 8) & 0x1F, pid & 0xFF, 0x20 | counter, 183, flags]) + pcr
    return out + bytes([0xFF]) * (PACKET - len(out))


def derive(data, selector):
    """The segment `data` reduced to the stream chosen by `selector` (`v`, `a0`, `a1` ...). Pure; bytes in, bytes out."""
    data = bytes(data)
    pmt_pid, pcr_pid, streams = parse(data)
    stream = _select(streams, selector)
    pid = stream[1]
    own_pcr = pcr_pid == pid
    first = None
    for i in range(0, len(data), PACKET):
        packet = data[i : i + PACKET]
        if _pid(packet) == pid and (packet[3] >> 4) & 1:
            first = packet[3] & 15
            break
    last = ((first if first is not None else 0) - 1) & 15
    out = []
    selected = False
    for i in range(0, len(data), PACKET):
        packet = data[i : i + PACKET]
        current = _pid(packet)
        if current == pmt_pid:
            out.append(_pmt_packet(packet, pid, stream))
        elif current in (0, 17):
            out.append(packet)
        elif current == pid:
            out.append(packet)
            selected = True
            if (packet[3] >> 4) & 1:
                last = packet[3] & 15
        elif current == pcr_pid and not own_pcr:
            found = _pcr_values(packet)
            if found:
                out.append(_pcr_only(pid, last, *found))
    if not selected:
        raise SegmentError(f"the segment carries no packet of selector {selector!r}")
    return b"".join(out)


def identity(data, selector):
    """The name a derived segment is stored under: source SHA-256, selector and derivation parameters."""
    return f"{hashlib.sha256(bytes(data)).hexdigest()}.{selector}.{PARAMETERS}"


def validate(derived, selector=None):
    """Raise SegmentError for an empty, truncated or misaligned derived segment, or one with no PAT/PMT/stream."""
    derived = bytes(derived)
    _check(derived)
    _, _, streams = parse(derived)
    if len(streams) != 1:
        raise SegmentError("a derived segment lists exactly one stream")
    stream = streams[0]
    if selector is not None and stream[0] != ("v" if selector == "v" else "a"):
        raise SegmentError("the stream kind does not match the selector")
    if not any(_pid(derived[i : i + PACKET]) == stream[1] for i in range(0, len(derived), PACKET)):
        raise SegmentError("the derived segment carries no packet of its stream")
    return True


def _write(path, data):
    """Atomic publication: a unique temporary file next to the target, fsync, rename."""
    path = Path(path)
    handle, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".part", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


class SegmentCache:
    """Derived segments on disk, keyed by `identity`. A stored name carries the SHA-256 of the derived bytes, so a
    cached segment that is empty, truncated or altered is detected on every read, removed and derived again."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def get(self, data, selector):
        key = identity(data, selector)
        for candidate in sorted(self.directory.glob(key + ".*.ts")):
            expected = candidate.name[len(key) + 1 : -3]
            try:
                stored = candidate.read_bytes()
                if hashlib.sha256(stored).hexdigest() == expected:
                    validate(stored, selector)
                    return stored
            except (OSError, SegmentError):
                pass
            candidate.unlink(missing_ok=True)
        derived = derive(data, selector)
        validate(derived, selector)
        _write(self.directory / f"{key}.{hashlib.sha256(derived).hexdigest()}.ts", derived)
        return derived


# ---------------------------------------------------------------------------------------------------------------
# Playlists
# ---------------------------------------------------------------------------------------------------------------


def _entries(playlist):
    """(lines, [(line index, segment name, duration)]) of a media playlist."""
    lines = playlist.splitlines()
    found = []
    duration = None
    for i, line in enumerate(lines):
        if line.startswith("#EXTINF:"):
            duration = float(line[8:].split(",")[0])
        elif SEGMENT.match(line):
            found.append((i, line, duration))
            duration = None
    return lines, found


def _rendition_playlist(lines, found, folder):
    out = list(lines)
    for i, name, _ in found:
        out[i] = f"{folder}/{name}"
    return "\n".join(out) + "\n"


def peak_rate(sizes, durations):
    """Peak segment bit rate (RFC 8216 4.3.4.2): the largest of bytes * 8 / EXTINF over the segments."""
    return max(size * 8 / duration for size, duration in zip(sizes, durations))


def master(names, bandwidth, average=None, codecs=None):
    media = [
        f'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="{name}",DEFAULT={"YES" if n == 0 else "NO"},'
        f'AUTOSELECT=YES,URI="a{n}.m3u8"'
        for n, name in enumerate(names)
    ]
    info = f"#EXT-X-STREAM-INF:BANDWIDTH={int(bandwidth)}"
    if average:
        info += f",AVERAGE-BANDWIDTH={int(average)}"
    info += ',AUDIO="audio"' + (f',CODECS="{codecs}"' if codecs else "")
    return "\n".join(["#EXTM3U", "#EXT-X-VERSION:3", *media, info, "v.m3u8"]) + "\n"


def _previous_bandwidth(root):
    try:
        found = re.search(r"BANDWIDTH=(\d+)", (root / "master.m3u8").read_text())
    except OSError:
        return 0
    return int(found.group(1)) if found else 0


@contextmanager
def _locked(root):
    with open(root / ".renditions.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _remove_folder(folder):
    for file in folder.iterdir():
        file.unlink(missing_ok=True)
    folder.rmdir()


def withdraw(directory):
    """Remove the whole derived view, master first, so no playlist ever points at a file that is gone."""
    root = Path(directory)
    (root / "master.m3u8").unlink(missing_ok=True)
    for entry in sorted(root.iterdir()):
        if entry.is_file() and re.fullmatch(r"(?:v|a\d+)\.m3u8(?:\..*)?", entry.name):
            entry.unlink(missing_ok=True)
    for entry in sorted(root.iterdir()):
        if entry.is_dir() and TRACK.match(entry.name):
            _remove_folder(entry)


def publish(directory, names=None, bandwidth=None, codecs=None):
    """Derive the renditions of every segment listed in `directory/index.m3u8`; idempotent, drops what left the window.

    Returns the number of audio tracks (0 when there is nothing to offer, in which case any earlier view, master
    included, is withdrawn so a route falls back to `index.m3u8`). `index.m3u8` and the muxed segments are never
    modified. Segment files are written only when missing or different, playlists are replaced atomically and the
    master last; callers are serialised by a lock in the directory.

    BANDWIDTH is computed, never assumed: the peak segment bit rate of the video plus that of the most demanding
    audio track (RFC 8216 4.3.4.2), from the sizes and EXTINF of the segments present. A finished session (ENDLIST) is
    exact. A growing one is a floor that only rises: it is never lower than the master it replaces. `bandwidth`, if
    given, must not be below the computed value.
    """
    root = Path(directory)
    index = root / "index.m3u8"
    if not index.is_file():
        return 0
    with _locked(root):
        lines, found = _entries(index.read_text())
        if not found:
            withdraw(root)
            return 0
        sources = {name: (root / name).read_bytes() for _, name, _ in found}
        counts = {audio_count(data) for data in sources.values()}
        if len(counts) != 1:
            withdraw(root)
            raise SegmentError(f"the segments disagree on the number of audio tracks: {sorted(counts)}")
        count = counts.pop()
        if count < 2:
            withdraw(root)
            return 0
        names = names or [DEFAULT_NAME.format(n + 1) for n in range(count)]
        if len(names) != count:
            raise ValueError(f"{count} audio tracks, {len(names)} names")
        durations = [duration or 0 for _, _, duration in found]
        if not all(durations):
            raise SegmentError("a segment of the playlist has no EXTINF duration")
        folders = ["v"] + [f"a{n}" for n in range(count)]
        sizes = {folder: [] for folder in folders}
        for folder in folders:
            (root / folder).mkdir(exist_ok=True)
            for _, name, _ in found:
                derived = derive(sources[name], folder)
                validate(derived, folder)
                target = root / folder / name
                try:
                    current = target.read_bytes()
                except OSError:
                    current = None
                if current != derived:
                    _write(target, derived)
                sizes[folder].append(len(derived))
        total = sum(durations)
        computed = math.ceil(
            peak_rate(sizes["v"], durations) + max(peak_rate(sizes[folder], durations) for folder in folders[1:])
        )
        average = sum(sizes["v"]) * 8 / total + max(sum(sizes[folder]) * 8 / total for folder in folders[1:])
        if not any(line.startswith("#EXT-X-ENDLIST") for line in lines):
            computed = max(computed, _previous_bandwidth(root))
        if bandwidth is not None and bandwidth < computed:
            raise ValueError(f"bandwidth {bandwidth} is below the peak segment bit rate {computed}")
        for folder in folders:
            temporary = root / f"{folder}.m3u8.{os.getpid()}.tmp"
            temporary.write_text(_rendition_playlist(lines, found, folder))
            temporary.replace(root / f"{folder}.m3u8")
        live = {name for _, name, _ in found}
        for folder in folders:
            for stale in (root / folder).iterdir():
                if stale.name not in live:
                    stale.unlink()
        for entry in sorted(root.iterdir()):
            match = re.fullmatch(r"a(\d+)(?:\.m3u8)?", entry.name)
            if match and int(match.group(1)) >= count:
                _remove_folder(entry) if entry.is_dir() else entry.unlink(missing_ok=True)
        temporary = root / f"master.m3u8.{os.getpid()}.tmp"
        temporary.write_text(master(names, bandwidth or computed, math.ceil(average), codecs))
        temporary.replace(root / "master.m3u8")
        return count
