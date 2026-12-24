"""Alternate audio renditions derived from a muxed Proxy HLS directory by selecting MPEG-TS packets.

The Proxy writes MPEG-TS segments that carry the video and every audio track (`proxy/profile.py`). hls.js plays
only the first audio PID of such a segment, so an operator cannot choose a track. This module leaves that muxed
output, its hashes and its frame map untouched and publishes a second view next to it:

    master.m3u8            EXT-X-MEDIA audio renditions + one video variant (the entry point)
    v.m3u8,  v/NNN.ts      video only
    a0.m3u8, a0/NNN.ts     audio track 0 only (a1, a2 ... likewise)

DERIVATION. A derived segment is a pure function of the source segment bytes and the selector (`derive`). It is made
of the source's own TS packets, copied byte for byte: the PAT and SDT, the packets of the selected PID (continuity
counters, adaptation fields, PES payload, PTS and DTS unchanged, so a legitimate source discontinuity stays where it
was) and the PMT, rewritten to list only the selected stream. The only packets that do not come from the source are
the PCR-only packets an audio rendition needs on its own PID; they carry the source's PCR values and repeat the
continuity counter of the previous packet of that PID (ISO/IEC 13818-1). Nothing is decoded or re-encoded and no
external program is run. A stream with fewer than two audio tracks gets no view. Unsupported input is refused with
`SegmentError`: several programs, a PID used twice, a PSI section with a wrong CRC-32 anywhere in the segment
(every repetition of the PAT and the PMT is checked and all must agree), sections that do not fit one packet, a
PCR PID that carries no stream, and a segment that is not a whole number of TS packets.

EPOCHS. Content that is already published never changes under the same URI. A published view lives in an *epoch*
directory `ep-<id>`: its segments are immutable there, new segments are added as the window slides and old ones are
removed, and the playlists inside it are replaced atomically. The epoch changes only when something that was already
published would otherwise change: other bytes under an existing segment name, another number, order, PID layout or
display name of the tracks. A new epoch is built in an isolated staging directory, validated, read back, renamed into
place and made current by moving one symlink (`.view`). The master lists its playlists as `ep-<id>/v.m3u8`,
`ep-<id>/aN.m3u8`; those list `v/NNN.ts`, `aN/NNN.ts` relative to the epoch. A client that follows the URIs of the
master therefore stays in one epoch for the whole session, however many requests it takes, and gets an explicit
`Expired` (HTTP 404/410) once that epoch has been retired and its retention is over, never the content of another one.
The root playlists (`v.m3u8`, `aN.m3u8`) carry URIs qualified with the epoch (`ep-<id>/aN/NNN.ts`), so they are
consistent too; the root names `v/` and `aN/` are symlinks to the current epoch and are only a convenience for
inspection. `serve` is the single safe reader a route should use.

PUBLICATION is all or nothing: every step is recorded with its undo and any failure undoes what was done (a failed
undo withdraws the whole view). RETENTION counts from retirement (supersession or withdrawal), not from creation, and
every cleanup runs under the same lock as publication, so the current epoch can never be removed.

A derived segment is identified by SHA-256(source segment) + selector + `PARAMETERS`; `SegmentCache` stores them under
that identity, refuses empty, truncated or altered entries and is bounded in size.
"""

from contextlib import contextmanager
import errno
import fcntl
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time

PARAMETERS = "tsfilter1"  # bump when `derive` changes the bytes it produces
PACKET = 188
SEGMENT = re.compile(r"^(\d{9})\.ts$")
EPOCH = re.compile(r"^ep-(\d+)-(\d+)$")
TRACK = re.compile(r"^(?:v|a\d{1,3})$")
VIDEO_TYPES = {0x01, 0x02, 0x10, 0x1B, 0x24, 0x42}
AUDIO_TYPES = {0x03, 0x04, 0x0F, 0x11, 0x81, 0x87}
AUDIO_DESCRIPTORS = {0x6A, 0x7A, 0x81, 0x7F}  # AC-3, E-AC-3, ATSC AC-3, extension
DEFAULT_NAME = "Traka {}"
NAME = re.compile(r"^[^\x00-\x1f\x7f\"\\]{1,64}$")
CODECS = re.compile(r"^[A-Za-z0-9.,]{1,128}$")
VIEW = ".view"  # symlink to the epoch that is currently published
GRACE_SECONDS = 30  # how long a retired epoch stays readable, counted from its retirement
MAX_SEGMENT_BYTES = 256 * 1024 * 1024
MAX_INDEX_BYTES = 4 * 1024 * 1024
MAX_SEGMENTS = 5000
MAX_DURATION = 3600  # seconds, for EXTINF and EXT-X-TARGETDURATION
MAX_LEDGER = 20_000  # names one epoch remembers; beyond it the next change of the window starts a new epoch
WINDOW = ".window"  # the commit record of an epoch: its playlists, its master and the ledger of every name it ever served
CACHE_BYTES = 512 * 1024 * 1024
UNSUPPORTED_TAGS = ("#EXT-X-KEY", "#EXT-X-MAP", "#EXT-X-BYTERANGE", "#EXT-X-PART", "#EXT-X-PRELOAD-HINT", "#EXT-X-SKIP")


class SegmentError(ValueError):
    """The bytes are not a usable MPEG-TS segment, or do not have what the selector asks for."""


class Expired(LookupError):
    """The epoch named in a URI has been retired and removed: the client has to start again from the master."""


# ---------------------------------------------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------------------------------------------


def _read_regular(path, limit, dir_fd=None):
    """Read a regular file without following a symlink; refuse anything larger than `limit`."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dir_fd)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise SegmentError("a symbolic link is refused") from None
        raise
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise SegmentError("not a regular file")
        if info.st_size > limit:
            raise SegmentError("file is too large")
        return handle.read()


def _write(path, data):
    """Atomic publication of one file: a unique temporary file next to the target, fsync, rename."""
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


def _write_text(path, text):
    _write(path, text.encode())


def _replace_text(path, text):
    """The step a publication uses to install a playlist (the undo uses `_write_text`, so a fault injected here
    does not also break the rollback)."""
    _write_text(path, text)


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
    if len(data) > MAX_SEGMENT_BYTES:
        raise SegmentError("segment is too large")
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


def _psi(data, pid):
    """The one PSI section carried by `pid`. EVERY occurrence is checked: it starts a packet (pointer field 0), fits
    it, is followed by stuffing only, has a valid CRC-32, and all occurrences are identical."""
    sections = []
    for i in range(0, len(data), PACKET):
        packet = data[i : i + PACKET]
        if _pid(packet) != pid:
            continue
        body = _payload(packet)
        if not body:
            continue
        if not packet[1] & 0x40:
            raise SegmentError(f"PSI section on PID {pid} spans several packets")
        if body[0] != 0:
            raise SegmentError(f"PSI section on PID {pid} does not start its packet")
        body = body[1:]
        if len(body) < 3:
            raise SegmentError(f"PSI section on PID {pid} is truncated")
        length = ((body[1] & 0x0F) << 8) | body[2]
        if length < 9 or 3 + length > len(body):
            raise SegmentError(f"PSI section on PID {pid} spans several packets")
        section = bytes(body[: 3 + length])
        if any(byte != 0xFF for byte in body[3 + length :]):
            raise SegmentError(f"PSI PID {pid} carries several sections in one packet")
        if _crc32(section[:-4]) != int.from_bytes(section[-4:], "big"):
            raise SegmentError(f"PSI section on PID {pid} has an invalid CRC-32")
        sections.append(section)
    if not sections:
        raise SegmentError(f"no PSI section on PID {pid}")
    if len(set(sections)) != 1:
        raise SegmentError(f"the PSI sections on PID {pid} differ inside one segment")
    return sections[0]


def parse(data):
    """(pmt pid, pcr pid, [(kind, pid, stream type, es info)]) of the one program; kind is `v`, `a` or `x`."""
    data = bytes(data)
    _check(data)
    pat = _psi(data, 0)
    if pat[0] != 0x00 or pat[6] != 0 or pat[7] != 0:
        raise SegmentError("PID 0 does not carry a single-section PAT")
    programs = [
        (((pat[8 + n] << 8) | pat[9 + n]), ((pat[10 + n] & 0x1F) << 8) | pat[11 + n])
        for n in range(0, len(pat) - 12, 4)
        if (pat[8 + n] << 8) | pat[9 + n]
    ]
    if not programs:
        raise SegmentError("PAT lists no program")
    if len(programs) != 1:
        raise SegmentError("only single-program streams are supported")
    program, pmt_pid = programs[0]
    pmt = _psi(data, pmt_pid)
    if pmt[0] != 0x02 or pmt[6] != 0 or pmt[7] != 0:
        raise SegmentError("the program map PID does not carry a single-section PMT")
    if ((pmt[3] << 8) | pmt[4]) != program:
        raise SegmentError("the PMT is not the program the PAT announces")
    pcr_pid = ((pmt[8] & 0x1F) << 8) | pmt[9]
    start = 12 + (((pmt[10] & 0x0F) << 8) | pmt[11])
    if start > len(pmt) - 4:
        raise SegmentError("PMT program info overruns the section")
    position = start
    streams = []
    while position + 5 <= len(pmt) - 4:
        stream_type = pmt[position]
        pid = ((pmt[position + 1] & 0x1F) << 8) | pmt[position + 2]
        info_length = ((pmt[position + 3] & 0x0F) << 8) | pmt[position + 4]
        if position + 5 + info_length > len(pmt) - 4:
            raise SegmentError("PMT stream info overruns the section")
        info = bytes(pmt[position + 5 : position + 5 + info_length])
        kind = "x"
        if stream_type in VIDEO_TYPES:
            kind = "v"
        elif stream_type in AUDIO_TYPES or (stream_type == 0x06 and _has_audio_descriptor(info)):
            kind = "a"
        streams.append((kind, pid, stream_type, info))
        position += 5 + info_length
    if position != len(pmt) - 4:
        raise SegmentError("PMT stream loop does not end at the CRC")
    pids = [stream[1] for stream in streams]
    if len(set(pids)) != len(pids):
        raise SegmentError("two streams of the PMT share a PID")
    if set(pids) & {0, 17, pmt_pid, 0x1FFF}:
        raise SegmentError("a stream of the PMT uses a reserved or table PID")
    if pcr_pid not in pids:
        raise SegmentError("the PCR PID carries no stream of the PMT")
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


def _layout(data):
    """The structure that must not change inside one view: PMT PID, PCR PID and every stream with its PID and type."""
    pmt_pid, pcr_pid, streams = parse(data)
    return pmt_pid, pcr_pid, tuple((kind, pid, stream_type, info) for kind, pid, stream_type, info in streams)


def _select(streams, selector):
    video = [s for s in streams if s[0] == "v"]
    audio = [s for s in streams if s[0] == "a"]
    if selector == "v":
        chosen = video[:1]
    elif re.fullmatch(r"a\d{1,3}", selector or ""):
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
            out.append(_pmt_packet(packet, pid, stream) if _payload(packet) else packet)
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


class SegmentCache:
    """Derived segments on disk, keyed by `identity`. A stored name carries the SHA-256 of the derived bytes, so a
    cached segment that is empty, truncated or altered is detected on every read, removed and derived again. The cache
    is bounded: beyond `max_bytes` the least recently stored entries are removed (never the one just stored)."""

    def __init__(self, directory, max_bytes=CACHE_BYTES):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes

    def get(self, data, selector):
        key = identity(data, selector)
        for candidate in sorted(self.directory.glob(key + ".*.ts")):
            expected = candidate.name[len(key) + 1 : -3]
            try:
                stored = _read_regular(candidate, MAX_SEGMENT_BYTES)
                if hashlib.sha256(stored).hexdigest() == expected:
                    validate(stored, selector)
                    return stored
            except (OSError, SegmentError):
                pass
            candidate.unlink(missing_ok=True)
        derived = derive(data, selector)
        validate(derived, selector)
        kept = self.directory / f"{key}.{hashlib.sha256(derived).hexdigest()}.ts"
        _write(kept, derived)
        self._evict(kept)
        return derived

    def _evict(self, keep):
        entries = []
        for entry in self.directory.glob("*.ts"):
            try:
                info = entry.stat()
            except OSError:
                continue
            entries.append((info.st_mtime_ns, entry, info.st_size))
        total = sum(size for _, _, size in entries)
        for _, entry, size in sorted(entries, key=lambda item: item[0]):
            if total <= self.max_bytes:
                break
            if entry != keep:
                entry.unlink(missing_ok=True)
                total -= size


# ---------------------------------------------------------------------------------------------------------------
# Playlists
# ---------------------------------------------------------------------------------------------------------------


def _entries(playlist):
    """(lines, [(line index, segment name, duration)], target duration) of a media playlist. Anything this module does
    not derive (encryption, maps, byte ranges, parts, other URIs) is refused."""
    lines = playlist.splitlines()
    found = []
    duration = None
    target = None
    for i, line in enumerate(lines):
        if line.startswith(UNSUPPORTED_TAGS):
            raise SegmentError(f"the playlist uses {line.split(':')[0]}, which is not supported")
        if line.startswith("#EXT-X-TARGETDURATION:"):
            try:
                target = int(line.split(":")[1])
            except ValueError:
                raise SegmentError("EXT-X-TARGETDURATION is not an integer") from None
            if not 1 <= target <= MAX_DURATION:
                raise SegmentError("EXT-X-TARGETDURATION is out of range")
        elif line.startswith("#EXTINF:"):
            try:
                duration = Fraction(line[8:].split(",")[0].strip())
            except (ValueError, ZeroDivisionError):
                raise SegmentError("EXTINF is not a number") from None
            if not 0 < duration <= MAX_DURATION:
                raise SegmentError("EXTINF is out of range")
        elif line.startswith("#") or not line.strip():
            continue
        elif SEGMENT.match(line):
            found.append((i, line, duration))
            duration = None
        else:
            raise SegmentError(f"the playlist lists {line!r}, which is not a segment of this directory")
    return lines, found, target


def _rendition_playlist(lines, found, folder):
    out = list(lines)
    for i, name, _ in found:
        out[i] = f"{folder}/{name}"
    return "\n".join(out) + "\n"


def peak_rate(sizes, durations, target=None):
    """Peak bit rate in the sense of RFC 8216 section 4.1: the largest of bits / seconds over every run of consecutive
    segments whose total duration is between 0.5 and 1.5 times the target duration (so a short final segment is
    measured together with its neighbour, not on its own). If no run qualifies, the whole list is the one run.
    Exact arithmetic; returns a Fraction."""
    durations = [Fraction(d) for d in durations]
    bits = [8 * size for size in sizes]
    target = target or max(1, math.ceil(max(durations)))
    best = None
    for start in range(len(bits)):
        seconds = 0
        count = 0
        for end in range(start, len(bits)):
            seconds += durations[end]
            count += bits[end]
            if 2 * seconds > 3 * target:
                break
            if 2 * seconds >= target:
                rate = Fraction(count) / seconds
                best = rate if best is None else max(best, rate)
    return best if best is not None else Fraction(sum(bits)) / sum(durations)


def master(names, bandwidth, average=None, codecs=None, epoch=None):
    """The entry playlist. With `epoch` its URIs are qualified (`ep-<id>/aN.m3u8`) and so pin the session to it."""
    prefix = f"{epoch}/" if epoch else ""
    media = [
        f'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="{name}",DEFAULT={"YES" if n == 0 else "NO"},'
        f'AUTOSELECT=YES,URI="{prefix}a{n}.m3u8"'
        for n, name in enumerate(names)
    ]
    info = f"#EXT-X-STREAM-INF:BANDWIDTH={int(bandwidth)}"
    if average:
        info += f",AVERAGE-BANDWIDTH={int(average)}"
    info += ',AUDIO="audio"' + (f',CODECS="{codecs}"' if codecs else "")
    return "\n".join(["#EXTM3U", "#EXT-X-VERSION:3", *media, info, f"{prefix}v.m3u8"]) + "\n"


def _previous_bandwidth(root):
    try:
        found = re.search(r"BANDWIDTH=(\d+)", (root / "master.m3u8").read_text())
    except OSError:
        return 0
    return int(found.group(1)) if found else 0


# ---------------------------------------------------------------------------------------------------------------
# The published view: epochs, the `.view` pointer, retention, serving
# ---------------------------------------------------------------------------------------------------------------


@contextmanager
def _locked(root):
    with open(root / ".renditions.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _link_names(count):
    return ["v"] + [f"a{n}" for n in range(count)]


def _playlist_names(count):
    return ["v.m3u8"] + [f"a{n}.m3u8" for n in range(count)]


def _current(root):
    """The published epoch directory, or None. The pointer must be a plain epoch name inside the directory."""
    link = root / VIEW
    if link.is_symlink():
        name = os.readlink(link)
        if EPOCH.match(name) and (root / name).is_dir() and not (root / name).is_symlink():
            return root / name
    return None


def _remove_entry(path):
    """Remove one file, symlink or (legacy) directory of the derived view; never follows a symlink."""
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path, ignore_errors=True)


def _ensure_links(root, names):
    """The names `v/` and `aN/` are symlinks through `.view`; they are created, never rewritten."""
    for name in names:
        path = root / name
        wanted = f"{VIEW}/{name}"
        if path.is_symlink() and os.readlink(path) == wanted:
            continue
        _remove_entry(path)
        os.symlink(wanted, path)


def _swap(root, epoch):
    """The step that makes an epoch current: `.view` is replaced atomically."""
    temporary = root / f"{VIEW}.{os.getpid()}.tmp"
    temporary.unlink(missing_ok=True)
    os.symlink(epoch.name, temporary)
    os.replace(temporary, root / VIEW)


def _retire(epoch, now=None):
    """Retention is counted from here."""
    if epoch is not None and epoch.is_dir():
        _write_text(epoch / ".retired", str(now or time.time_ns()))


def _alias_playlist(epoch, folder, text):
    return "\n".join(f"{epoch}/{line}" if line.startswith(f"{folder}/") else line for line in text.splitlines()) + "\n"


def _read_window(epoch):
    """The commit record of an epoch as a dict, or None if it is missing or damaged."""
    try:
        record = json.loads((epoch / WINDOW).read_text())
        if isinstance(record.get("files"), dict) and isinstance(record.get("ledger"), dict):
            return record
    except (OSError, ValueError, AttributeError):
        pass
    return None


def _window_text(files, ledger):
    return json.dumps({"files": files, "ledger": ledger}, sort_keys=True)


def _prune(epoch):
    """A segment the epoch's playlist no longer lists leaves with the window, as in the Proxy's own playlist."""
    for folder in [d for d in epoch.iterdir() if d.is_dir() and not d.is_symlink() and TRACK.match(d.name)]:
        try:
            listed = {line for line in (epoch / f"{folder.name}.m3u8").read_text().splitlines() if line}
        except OSError:
            continue
        for segment in folder.iterdir():
            if f"{folder.name}/{segment.name}" not in listed:
                segment.unlink(missing_ok=True)


def _repair(root, current):
    """Finish a publication that stopped half way. The commit record of the current epoch is the whole window; if it
    was written, every playlist and the master are brought to it (roll forward), otherwise the old window is whole.
    Then the root names are derived from the epoch's files and segments outside the window are removed."""
    record = _read_window(current)
    if record is not None:
        for name, text in record["files"].items():
            if _read_text(current / name) != text:
                _write_text(current / name, text)
    try:
        master_text = (current / "master.m3u8").read_text()
    except OSError:
        return
    count = len([line for line in master_text.splitlines() if line.startswith("#EXT-X-MEDIA")])
    wanted = {"master.m3u8": master_text}
    for folder in ["v"] + [f"a{n}" for n in range(count)]:
        try:
            wanted[f"{folder}.m3u8"] = _alias_playlist(current.name, folder, (current / f"{folder}.m3u8").read_text())
        except OSError:
            return
    _ensure_links(root, _link_names(count))
    for name, text in wanted.items():
        if _read_text(root / name) != text:
            _write_text(root / name, text)
    _prune(current)


def _recover(root):
    """Whatever an interrupted publication left behind. Called with the lock held, so nothing found here is in use."""
    for stray in root.glob(".stage-*"):
        shutil.rmtree(stray, ignore_errors=True)
    for stray in [*root.glob(f"{VIEW}.*.tmp"), *root.glob("*.part"), *root.glob("*.tmp")]:
        stray.unlink(missing_ok=True)
    current = _current(root)
    if current is not None:
        for stray in current.rglob("*.part"):
            stray.unlink(missing_ok=True)
        try:
            _repair(root, current)
        except OSError:
            pass


def _reap(root, grace=None):
    """Remove retired epochs whose retention is over. The current epoch is never touched. An epoch nobody retired (a
    publication that stopped between rename and switch) starts its retention now."""
    grace_ns = int((GRACE_SECONDS if grace is None else grace) * 1_000_000_000)
    current = _current(root)
    now = time.time_ns()
    for entry in sorted(root.glob("ep-*")):
        if not EPOCH.match(entry.name) or entry == current or entry.is_symlink() or not entry.is_dir():
            continue
        try:
            retired = int((entry / ".retired").read_text())
        except (OSError, ValueError):
            retired = now
            try:
                _write_text(entry / ".retired", str(now))
            except OSError:
                continue
        if now - retired >= grace_ns:
            shutil.rmtree(entry, ignore_errors=True)


def _withdraw(root, grace=None):
    """Make the view unreachable at once (master first, then the playlists, the names, the pointer); the epoch behind
    it is retired now and removed after the retention, so a read that is already under way still finishes."""
    current = _current(root)
    for name in ["master.m3u8"]:
        _remove_entry(root / name)
    for entry in sorted(root.iterdir()):
        if re.fullmatch(r"(?:v|a\d{1,3})(?:\.m3u8)?", entry.name):
            _remove_entry(entry)
    (root / VIEW).unlink(missing_ok=True)
    _retire(current)
    _reap(root, grace)


def withdraw(directory, grace=None):
    """The whole derived view stops being served; routes fall back to `index.m3u8`."""
    root = Path(directory)
    if root.is_dir():
        with _locked(root):
            _withdraw(root, grace)


def reap(directory, grace=None):
    """Remove retired epochs after their retention. Safe at any time and from any process: it takes the same lock as
    `publish`, so it can never remove the epoch a concurrent publication is installing or has just installed."""
    root = Path(directory)
    if root.is_dir():
        with _locked(root):
            _recover(root)
            _reap(root, grace)


_ROOT_FILE = re.compile(r"^(master\.m3u8|(?:v|a\d{1,3})\.m3u8)$")
_ALIAS_SEGMENT = re.compile(r"^((?:v|a\d{1,3})/\d{9}\.ts)$")
_EPOCH_FILE = re.compile(r"^(ep-\d+-\d+)/((?:v|a\d{1,3})\.m3u8|(?:v|a\d{1,3})/\d{9}\.ts)$")


def serve(directory, relative):
    """What a route may serve, as `(bytes, epoch name or None)`. `relative` is the URI path below the session
    directory (no query). Only these shapes exist: `master.m3u8`, `v.m3u8`, `aN.m3u8`, `v/NNNNNNNNN.ts`,
    `aN/NNNNNNNNN.ts` (the current epoch) and `ep-<id>/v.m3u8`, `ep-<id>/aN.m3u8`, `ep-<id>/v/NNNNNNNNN.ts`,
    `ep-<id>/aN/NNNNNNNNN.ts` (that epoch). Every component is opened relative to the session directory with
    O_NOFOLLOW, so no symlink inside the directory can lead out of it; the `.view` pointer is read, not followed, and
    must be a plain epoch name. `FileNotFoundError` for anything else or missing, `Expired` for a retired epoch."""
    root_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        epoch = None
        explicit = _EPOCH_FILE.match(relative)
        if explicit:
            epoch = explicit.group(1)
            parts = [epoch, *explicit.group(2).split("/")]
        elif _ROOT_FILE.match(relative):
            try:
                return _read_regular(relative, MAX_INDEX_BYTES, dir_fd=root_fd), None
            except SegmentError:
                raise FileNotFoundError(relative) from None
        elif _ALIAS_SEGMENT.match(relative):
            try:
                epoch = os.readlink(VIEW, dir_fd=root_fd)
            except OSError:
                raise FileNotFoundError(relative) from None
            if not EPOCH.match(epoch):
                raise FileNotFoundError(relative)
            parts = [epoch, *relative.split("/")]
        else:
            raise FileNotFoundError(relative)
        fd = root_fd
        opened = []
        try:
            for part in parts[:-1]:
                try:
                    fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                except FileNotFoundError:
                    if explicit and part == epoch:
                        raise Expired(epoch) from None
                    raise
                except OSError as error:
                    if error.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise FileNotFoundError(relative) from None
                    raise
                opened.append(fd)
            try:
                data = _read_regular(parts[-1], MAX_SEGMENT_BYTES, dir_fd=fd)
            except SegmentError:
                raise FileNotFoundError(relative) from None
            return data, epoch
        finally:
            for descriptor in opened:
                os.close(descriptor)
    except NotADirectoryError:
        raise FileNotFoundError(relative) from None
    finally:
        os.close(root_fd)


# ---------------------------------------------------------------------------------------------------------------
# Publication
# ---------------------------------------------------------------------------------------------------------------


class _Transaction:
    """Each step of a publication is recorded with its undo. A failure undoes what was done, newest first; if an undo
    itself fails the caller withdraws the whole view instead of leaving a half-installed one."""

    def __init__(self):
        self.undo = []

    def do(self, action, undo):
        action()
        self.undo.append(undo)

    def rollback(self):
        clean = True
        for undo in reversed(self.undo):
            try:
                undo()
            except Exception:  # noqa: BLE001
                clean = False
        self.undo.clear()
        return clean


def _restore_text(path, old):
    if old is None:
        Path(path).unlink(missing_ok=True)
    else:
        _write_text(path, old)


def _read_text(path):
    try:
        return Path(path).read_text()
    except OSError:
        return None


def _stage(root, stage, current, found, folders, sizes, ledger):
    """Derive every segment into `stage`; a segment whose derived bytes already exist in the current epoch is a hard
    link to it. Returns (names that are new, names whose bytes would change under a URI the epoch already served,
    {name: SHA-256 of the source}). A name in the ledger with another source hash is a change even if its file has
    left the window: the URI of an epoch never gets other bytes."""
    new, changed, hashes = set(), set(), {}
    for folder in folders:
        (stage / folder).mkdir()
    for _, name, _ in found:
        data = _read_regular(root / name, MAX_SEGMENT_BYTES)
        hashes[name] = hashlib.sha256(data).hexdigest()
        if ledger is not None and ledger.get(name, hashes[name]) != hashes[name]:
            changed.add(name)
        for folder in folders:
            derived = derive(data, folder)
            validate(derived, folder)
            target = stage / folder / name
            existing = current / folder / name if current is not None else None
            if existing is not None and existing.is_file():
                if existing.read_bytes() == derived:
                    os.link(existing, target)
                    sizes[folder].append(len(derived))
                    continue
                changed.add(name)
            else:
                new.add(name)
            _write(target, derived)
            sizes[folder].append(len(derived))
    return new, changed, hashes


def _verify(directory, found, folders, names):
    """Read a finished epoch (or stage) back from disk: every playlist and segment must be complete and consistent."""
    for folder in folders:
        uris = [
            line for line in (directory / f"{folder}.m3u8").read_text().splitlines() if line and not line.startswith("#")
        ]
        if uris != [f"{folder}/{name}" for _, name, _ in found]:
            raise SegmentError(f"the staged playlist {folder}.m3u8 does not list the source segments")
        for _, name, _ in found:
            validate((directory / folder / name).read_bytes(), folder)


def _check_names(names, codecs):
    if names is not None and not all(NAME.match(str(name)) for name in names):
        raise ValueError("a track name is empty, too long or contains a quote, a backslash or a control character")
    if codecs is not None and not CODECS.match(str(codecs)):
        raise ValueError("codecs may only contain letters, digits, dots and commas")


def publish(directory, names=None, bandwidth=None, codecs=None, grace=None):
    """Derive the renditions of every segment listed in `directory/index.m3u8` and publish them.

    Returns the number of audio tracks (0 when there is nothing to offer, in which case any earlier view, master
    included, is withdrawn so a route falls back to `index.m3u8`). `index.m3u8` and the muxed segments are never
    modified. See the module documentation for epochs, atomicity and retention. Callers are serialised by a lock;
    `grace` is the retention of a retired epoch in seconds (`GRACE_SECONDS` by default). Memory use is one source
    segment plus its derived segments, whatever the length of the window (at most `MAX_SEGMENTS`).

    BANDWIDTH is computed, never assumed: the peak bit rate (RFC 8216 4.1, runs of segments lasting 0.5 to 1.5 times
    the target duration) of the video plus that of the most demanding audio track. A finished session (ENDLIST) is
    exact. A growing one is a floor that only rises: never lower than the master it replaces. `bandwidth`, if given,
    must not be below the computed value.
    """
    root = Path(directory)
    if not root.is_dir():
        return 0
    _check_names(names, codecs)
    with _locked(root):
        _recover(root)
        try:
            text = _read_regular(root / "index.m3u8", MAX_INDEX_BYTES).decode()
        except FileNotFoundError:
            _withdraw(root, grace)
            return 0
        lines, found, target = _entries(text)
        if not found:
            _withdraw(root, grace)
            return 0
        if len({name for _, name, _ in found}) != len(found):
            raise SegmentError("the playlist lists a segment twice")
        if len(found) > MAX_SEGMENTS:
            raise SegmentError(f"the playlist lists more than {MAX_SEGMENTS} segments")
        if not all(duration for _, _, duration in found):
            raise SegmentError("a segment of the playlist has no EXTINF duration")
        layout = None
        for _, name, _ in found:
            try:
                data = _read_regular(root / name, MAX_SEGMENT_BYTES)
            except OSError as error:
                raise SegmentError(f"a listed segment cannot be read: {error}") from None
            seen = _layout(data)
            if layout is not None and seen != layout:
                _withdraw(root, grace)
                raise SegmentError("the segments disagree on the tracks (number, order, PIDs or types)")
            layout = seen
        count = sum(1 for kind, *_ in layout[2] if kind == "a")
        if count < 2:
            _withdraw(root, grace)
            return 0
        names = names or [DEFAULT_NAME.format(n + 1) for n in range(count)]
        if len(names) != count:
            raise ValueError(f"{count} audio tracks, {len(names)} names")
        _check_names(names, codecs)
        folders = ["v"] + [f"a{n}" for n in range(count)]
        meta = f"{count}|{list(names)}|{hashlib.sha256(repr(layout).encode()).hexdigest()}"
        current = _current(root)
        stamp = f"{time.time_ns()}-{os.getpid()}"
        stage = root / f".stage-{stamp}"
        sizes = {folder: [] for folder in folders}
        transaction = _Transaction()
        try:
            stage.mkdir()
            record = _read_window(current) if current is not None and _read_text(current / ".meta") == meta else None
            ledger = record["ledger"] if record is not None else None
            new, changed, hashes = _stage(root, stage, current, found, folders, sizes, ledger)
            durations = [duration for _, _, duration in found]
            tdur = target or max(1, math.ceil(max(durations)))
            total = sum(durations)
            computed = math.ceil(
                peak_rate(sizes["v"], durations, tdur) + max(peak_rate(sizes[f], durations, tdur) for f in folders[1:])
            )
            average = Fraction(8 * sum(sizes["v"])) / total + max(Fraction(8 * sum(sizes[f])) / total for f in folders[1:])
            if not any(line.startswith("#EXT-X-ENDLIST") for line in lines):
                computed = max(computed, _previous_bandwidth(root))
            if bandwidth is not None and bandwidth < computed:
                raise ValueError(f"bandwidth {bandwidth} is below the peak segment bit rate {computed}")
            merged = {**(ledger or {}), **hashes}
            same_epoch = record is not None and not changed and len(merged) <= MAX_LEDGER
            epoch_dir = current if same_epoch else root / f"ep-{stamp}"
            epoch = epoch_dir.name
            inner = {f: _rendition_playlist(lines, found, f) for f in folders}
            alias = {f: _rendition_playlist(lines, found, f"{epoch}/{f}") for f in folders}
            master_text = master(names, bandwidth or computed, math.ceil(average), codecs, epoch)
            for folder in folders:
                _write_text(stage / f"{folder}.m3u8", inner[folder])
            _verify(stage, found, folders, names)
            files = {**{f"{f}.m3u8": inner[f] for f in folders}, "master.m3u8": master_text}
            if same_epoch:
                window = _window_text(files, merged)
                _install_in_place(root, stage, current, folders, new, files, alias, window, transaction)
            else:
                _write_text(stage / ".meta", meta)
                _write_text(stage / "master.m3u8", master_text)
                _write_text(stage / WINDOW, _window_text(files, hashes))
                _install_new_epoch(root, stage, epoch_dir, current, folders, count, alias, master_text, transaction)
        except BaseException:
            if not transaction.rollback():
                _withdraw(root, grace)
            shutil.rmtree(stage, ignore_errors=True)
            raise
        shutil.rmtree(stage, ignore_errors=True)
        try:
            if not same_epoch:
                _retire(current)
            for entry in sorted(root.iterdir()):
                match = re.fullmatch(r"a(\d{1,3})(?:\.m3u8)?", entry.name)
                if match and int(match.group(1)) >= count:
                    _remove_entry(entry)
            if same_epoch:
                _prune(epoch_dir)
        except OSError:
            pass  # the new release is installed; leftovers are removed by the next publication
        _reap(root, grace)
        return count


def _install_new_epoch(root, stage, epoch_dir, current, folders, count, alias, master_text, transaction):
    transaction.do(lambda: os.rename(stage, epoch_dir), lambda: shutil.rmtree(epoch_dir, ignore_errors=True))
    _ensure_links(root, _link_names(count))
    previous = current
    if previous is not None:
        transaction.do(lambda: _swap(root, epoch_dir), lambda: _swap(root, previous))
    else:
        transaction.do(lambda: _swap(root, epoch_dir), lambda: (root / VIEW).unlink(missing_ok=True))
    for folder in folders:
        old = _read_text(root / f"{folder}.m3u8")
        transaction.do(lambda f=folder: _replace_text(root / f"{f}.m3u8", alias[f]),
                       lambda f=folder, o=old: _restore_text(root / f"{f}.m3u8", o))
    old = _read_text(root / "master.m3u8")
    transaction.do(lambda: _replace_text(root / "master.m3u8", master_text), lambda: _restore_text(root / "master.m3u8", old))


def _install_in_place(root, stage, current, folders, new, files, alias, window, transaction):
    """The epoch stays. New segments are added (never replaced); then the commit record `.window` is written (one
    atomic file holding every playlist, the master and the ledger): from that moment an interruption is repaired by
    rolling forward (`_repair`), before it the old window is whole. Then the playlists and the master are replaced."""
    _ensure_links(root, _link_names(len(folders) - 1))
    for folder in folders:
        for name in sorted(new):
            target = current / folder / name
            transaction.do(lambda s=stage / folder / name, t=target: os.link(s, t), lambda t=target: t.unlink(missing_ok=True))
    old = _read_text(current / WINDOW)
    transaction.do(lambda: _replace_text(current / WINDOW, window), lambda: _restore_text(current / WINDOW, old))
    targets = {current / name: text for name, text in files.items()}
    targets.update({root / f"{f}.m3u8": alias[f] for f in folders})
    targets[root / "master.m3u8"] = files["master.m3u8"]
    for path, text in targets.items():
        old = _read_text(path)
        if old != text:
            transaction.do(lambda p=path, t=text: _replace_text(p, t), lambda p=path, o=old: _restore_text(p, o))
