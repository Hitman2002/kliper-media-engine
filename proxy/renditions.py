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

COMMIT. What a reader may see is decided by one thing only: the commit record `.window` of an epoch (validated: exact
fields, SHA-256, the same window and the same time in every playlist, a verified ledger of every name the epoch ever
served) and, for an epoch that is not current, the fact that it was current (`.retiring`/`.retired`). In an epoch the
record is replaced as the LAST step; the sequence mark of the root is raised before it, so after any interruption the
record is either equal to its mark (confirmed) or one below it (the commit is unconfirmed: served, never continued).
A new epoch is readable by its URI only after `.view` has moved to it. A failed durability step after a rename is a
`DurabilityError`: visible, never undone.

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
WINDOW = ".window"  # the commit record of an epoch: its playlists, its master and a reference to the ledger
RECORD_VERSION = 1
MAX_RECORD = 16 * 1024 * 1024
STATE = ".renditions.seq"  # root: per epoch the sequence about to be committed, raised BEFORE the record (detects an older record put back)
WITHDRAWING = ".rend-withdrawing"  # root: the durable intent to withdraw; recovery completes it, never undoes it
TEMP = ".rend-"  # every temporary name this module creates in a session directory starts with it (and nothing else is touched)
STAGE_PREFIX = ".rend-stage-"
RETIRING = ".retiring"  # in the epoch that is current, written before `.view` moves: "this epoch was committed, it is being replaced"
RETIRED = ".retired"  # in a replaced or withdrawn epoch: the time its retention counts from
CACHE_BYTES = 512 * 1024 * 1024
UNSUPPORTED_TAGS = ("#EXT-X-KEY", "#EXT-X-MAP", "#EXT-X-BYTERANGE", "#EXT-X-PART", "#EXT-X-PRELOAD-HINT", "#EXT-X-SKIP")


class SegmentError(ValueError):
    """The bytes are not a usable MPEG-TS segment, or do not have what the selector asks for."""


class RecoveryError(RuntimeError):
    """The state left by an interrupted operation could not be repaired (for instance an I/O error). Nothing that is
    not committed is served meanwhile, and the next call repeats the repair."""


class DurabilityError(RuntimeError):
    """A rename or replacement was done (readers may already see the new state) but making the directory entry
    durable failed. Nothing is undone; the next `publish`/`reap` confirms the state again (`RecoveryError` if it
    cannot)."""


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
    handle, name = tempfile.mkstemp(prefix=TEMP + path.name + ".", suffix=".part", dir=path.parent)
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
    hit = _committed(root)
    found = re.search(r"BANDWIDTH=(\d+)", hit[1]["files"]["master.m3u8"]) if hit else None
    return int(found.group(1)) if found else 0


# ---------------------------------------------------------------------------------------------------------------
# The published view: epochs, the commit record, retention, serving
# ---------------------------------------------------------------------------------------------------------------
#
# THE COMMIT POINT. What a client may see is exactly what the commit record `.window` of an epoch says: its playlists,
# its master and the segments those playlists list. A new epoch is committed by moving `.view`; a new window inside
# an epoch is committed by one atomic replacement of `.window`. Everything else (the playlist files of the epoch,
# the root names, the segments added before the commit) is a mirror: `serve` never reads a mirror, so it can never
# show uncommitted or half-applied content, and a crash at any moment leaves either the old or the new committed
# state, which `_repair` mirrors again. The commit is the LAST step of a publication: nothing is undone after it.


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


def _read_bytes(path):
    """The bytes of a file, None when it does not exist. Any other error (EIO, EACCES ...) is raised, never read as
    'absent'."""
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        return None


def _read_text(path):
    raw = _read_bytes(path)
    return None if raw is None else raw.decode()


def _restore(path, old):
    """Put back exactly the bytes `old` (None: the file did not exist)."""
    if old is None:
        Path(path).unlink(missing_ok=True)
    else:
        _write(path, old)


def _fsync_dir(path):
    """Make the directory entries of `path` durable. A failure is never ignored: it is `DurabilityError`."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as error:
        raise DurabilityError(f"the directory {path} could not be made durable: {error}") from error


def _sync_first(path):
    """Make a directory durable as a step BEFORE the commit: nothing has been committed yet, so a failure is an
    ordinary `OSError` (the transaction undoes everything), never a `DurabilityError`."""
    try:
        _fsync_dir(path)
    except DurabilityError as error:
        raise OSError(errno.EIO, str(error)) from error


def _listing(directory, pattern=None):
    """The sorted names in a directory (those matching the regular expression `pattern`). Unlike `Path.glob`, which
    silently returns what it could read, a listing that fails raises `OSError`: an unreadable directory is never an
    empty one (a recovery that mistook it for empty would delete evidence it could not see)."""
    with os.scandir(directory) as entries:
        return sorted(e.name for e in entries if pattern is None or re.fullmatch(pattern, e.name))


def _commit(path, data):
    """The commit write: atomic replacement, then the directory is made durable. A failure of the replacement itself
    (`OSError`) leaves the old content; a failure of the durability step is `DurabilityError` and the new content is
    already the committed one."""
    _write(path, data)
    _fsync_dir(Path(path).parent)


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
    """The commit of a new epoch: `.view` is replaced atomically."""
    temporary = root / f"{TEMP}view-{os.getpid()}.tmp"
    temporary.unlink(missing_ok=True)
    os.symlink(epoch.name, temporary)
    os.replace(temporary, root / VIEW)
    _fsync_dir(root)


def _retire(epoch):
    """Retention counts from the moment an epoch is retired HERE, never from an earlier announcement (a replacement
    that is slow to switch, or a recovery long after an interruption, must not shorten what a reader is promised).
    `.retired` is written and made durable first, only then the `.retiring` announcement goes: an interruption leaves
    one of them or both (each means: this epoch was committed and has been replaced), never neither. A marker that
    exists but cannot be understood is `RecoveryError`, never 'absent'; the epoch is not removed because of it."""
    if epoch is not None and epoch.is_dir() and not epoch.is_symlink():
        marker = epoch / RETIRING
        retired = epoch / RETIRED
        raw = _read_bytes(retired)
        if raw is None:
            _write_text(retired, str(time.time_ns()))
            _fsync_dir(epoch)
        else:
            try:
                if int(raw) < 0:
                    raise ValueError
            except ValueError as error:
                raise RecoveryError(f"invalid retirement marker {retired}") from error
        marker.unlink(missing_ok=True)
        _fsync_dir(epoch)


def _announce_retirement(epoch):
    """Before `.view` moves away from `epoch` it is recorded, durably, that this epoch is committed (it is current
    now) and is about to be replaced. That is what lets `serve` tell a replaced, retained epoch from one that was
    never committed, whichever way the process stops after the move."""
    if epoch is not None and epoch.is_dir() and not epoch.is_symlink():
        _write_text(epoch / RETIRING, str(time.time_ns()))
        _sync_first(epoch)  # durable before `.view` can move: the pointer must never outlive its announcement


def _was_committed(epoch_fd, name, current):
    """True for the current epoch and for an epoch that was current and has been replaced or withdrawn.

    ORDER MATTERS: `_retire` writes `.retired` first and removes `.retiring` after it. A reader that looks at
    `.retiring` first and `.retired` second therefore always finds at least one of them (if `.retiring` is gone,
    `.retired` was written before it went); the reverse order can find neither between the two looks."""
    if name == current:
        return True
    for marker in (RETIRING, RETIRED):
        try:
            os.stat(marker, dir_fd=epoch_fd, follow_symlinks=False)
            return True
        except FileNotFoundError:
            continue
        except OSError as error:
            if error.errno in (errno.ENOTDIR, errno.ELOOP):
                continue
            raise
    return False


def _alias_playlist(epoch, folder, text):
    return "\n".join(f"{epoch}/{line}" if line.startswith(f"{folder}/") else line for line in text.splitlines()) + "\n"


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _sha(text):
    return hashlib.sha256(text.encode() if isinstance(text, str) else text).hexdigest()


def _window_lines(text):
    return [line for line in text.splitlines() if line and not line.startswith("#")]


def _marks(root_fd):
    """{epoch: highest committed sequence}; {} when there is none yet, None when the file is damaged."""
    try:
        raw = _read_regular(STATE, 1024 * 1024, dir_fd=root_fd)
    except FileNotFoundError:
        return {}
    except SegmentError:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if isinstance(data, dict) and all(
        EPOCH.match(key) and type(value) is int and value >= 1 for key, value in data.items()
    ):
        return data
    return None


def _mark(root, epoch, seq):
    """Raise the high-water mark of `epoch` to `seq`, durably, BEFORE the record of that sequence is committed. The
    mark is therefore never below a committed sequence. After an interruption between the two steps the record is
    one below its mark; that state is not trusted for continuing the epoch (see `_record_from_fd`). Every failure is
    an `OSError` of an ordinary step before the commit and is undone with it."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        marks = _marks(fd)
    finally:
        os.close(fd)
    if marks is None:
        raise OSError(errno.EIO, "the sequence marks are damaged")
    if marks.get(epoch, 0) < seq:
        marks[epoch] = seq
        _write(root / STATE, json.dumps(marks, sort_keys=True).encode())
        _sync_first(root)


def _shape(text):
    """(media sequence, discontinuity sequence, target duration, ended, [(discontinuity before, EXTINF line, URI)]) of
    a playlist this module wrote, or None when it is not well formed. The same window in every rendition has the same
    shape apart from the URIs' folders."""
    sequence = discontinuity_sequence = target = None
    ended = False
    entries = []
    extinf = None
    discontinuity = False
    for line in text.splitlines():
        if not line.strip():
            continue
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            if sequence is not None or not line[22:].isdigit():
                return None
            sequence = int(line[22:])
        elif line.startswith("#EXT-X-DISCONTINUITY-SEQUENCE:"):
            if discontinuity_sequence is not None or not line[30:].isdigit():
                return None
            discontinuity_sequence = int(line[30:])
        elif line.startswith("#EXT-X-TARGETDURATION:"):
            if target is not None or not line[22:].isdigit():
                return None
            target = int(line[22:])
        elif line.startswith("#EXT-X-ENDLIST"):
            if ended or line != "#EXT-X-ENDLIST" or extinf is not None or discontinuity:
                return None
            ended = True
        elif line.startswith("#EXT-X-DISCONTINUITY") and line == "#EXT-X-DISCONTINUITY":
            if ended or discontinuity or extinf is not None:
                return None
            discontinuity = True
        elif line.startswith("#EXTINF:"):
            if ended or extinf is not None:
                return None
            extinf = line
        elif line.startswith("#"):
            continue
        else:
            if extinf is None:
                return None
            entries.append((discontinuity, extinf, line))
            extinf = None
            discontinuity = False
    if extinf is not None or discontinuity:
        return None
    return (sequence or 0, discontinuity_sequence or 0, target, ended, entries)


def _same_time(shapes):
    """Every playlist of one record describes the same window: equal media sequence, discontinuity sequence, target
    duration, end of list, and for every position the same EXTINF and the same discontinuity before it."""
    reference = None
    for shape in shapes:
        if shape is None:
            return False
        key = shape[:4] + ([(d, e) for d, e, _ in shape[4]],)
        if reference is not None and key != reference:
            return False
        reference = key
    return True


def _valid_body(name, body):
    """Strict validation of a commit record: exact fields, identity, one consistent window in every playlist."""
    if not isinstance(body, dict) or set(body) != {"version", "epoch", "seq", "meta", "tracks", "files", "ledger"}:
        return False
    if body["version"] != RECORD_VERSION or body["epoch"] != name:
        return False
    if type(body["seq"]) is not int or body["seq"] < 1 or not isinstance(body["meta"], str) or len(body["meta"]) > 4096:
        return False
    count = body["tracks"]
    if type(count) is not int or not 2 <= count <= 256:
        return False
    folders = _link_names(count)
    files = body["files"]
    if not isinstance(files, dict) or set(files) != {"master.m3u8", *(f"{f}.m3u8" for f in folders)}:
        return False
    if not all(isinstance(text, str) and len(text) <= MAX_INDEX_BYTES for text in files.values()):
        return False
    names = None
    if not _same_time(_shape(files[f"{folder}.m3u8"]) for folder in folders):
        return False
    for folder in folders:
        lines = _window_lines(files[f"{folder}.m3u8"])
        pattern = re.compile(rf"^{folder}/(\d{{9}}\.ts)$")
        found = [pattern.match(line) for line in lines]
        if not lines or not all(found):
            return False
        listed = [match.group(1) for match in found]
        if len(set(listed)) != len(listed) or (names is not None and listed != names):
            return False
        names = listed
    master_lines = files["master.m3u8"].splitlines()
    if not master_lines or master_lines[-1] != f"{name}/v.m3u8":
        return False
    if any(f'URI="{name}/a{n}.m3u8"' not in files["master.m3u8"] for n in range(count)):
        return False
    ledger = body["ledger"]
    return (
        isinstance(ledger, dict)
        and set(ledger) == {"file", "sha256", "count"}
        and isinstance(ledger["file"], str)
        and re.fullmatch(r"\.ledger-\d+", ledger["file"]) is not None
        and isinstance(ledger["sha256"], str)
        and re.fullmatch(r"[0-9a-f]{64}", ledger["sha256"]) is not None
        and type(ledger["count"]) is int
        and ledger["count"] >= len(names)
    )


_LEDGERS = {}  # (device, inode, size, mtime_ns, sha256) -> verified entries; a few of them, re-verified on any change


def _ledger_entries(epoch_fd, descriptor):
    """The entries of the ledger a record names, verified against its SHA-256 and count; None when it is missing,
    damaged or not what the record says."""
    try:
        fd = os.open(descriptor["file"], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=epoch_fd)
    except FileNotFoundError:
        return None
    except OSError as error:
        if error.errno == errno.ELOOP:
            return None
        raise
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_RECORD:
            return None
        key = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, descriptor["sha256"])
        if key in _LEDGERS:
            return _LEDGERS[key]
        text = handle.read()
    if _sha(text) != descriptor["sha256"]:
        return None
    try:
        entries = json.loads(text)
    except ValueError:
        return None
    if not isinstance(entries, dict) or len(entries) != descriptor["count"]:
        return None
    if not all(
        re.fullmatch(r"\d{9}\.ts", k) and isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v)
        for k, v in entries.items()
    ):
        return None
    if len(_LEDGERS) >= 8:
        _LEDGERS.clear()
    _LEDGERS[key] = entries
    return entries


def _record_from_fd(root_fd, epoch_fd, name, ledger=True):
    """The validated commit record of an open epoch directory, or None for anything unknown, damaged, incomplete,
    stale or of another identity. The ledger it names is verified too (`record['ledger_map']`).

    Sequence rule (the mark is raised before a record is committed): a record whose sequence equals its mark is
    confirmed; one below the mark by exactly one is what an interruption between raising the mark and committing
    leaves (or an older record put back): its content is still served, because every URI it names has always had
    these bytes, but `record['ambiguous']` is set and the epoch is never continued; anything older is stale and
    refused."""
    try:
        raw = _read_regular(WINDOW, MAX_RECORD, dir_fd=epoch_fd)
    except (FileNotFoundError, SegmentError):
        return None
    try:
        record = json.loads(raw)
        body = {key: value for key, value in record.items() if key != "sha256"}
        if set(record) != {*body, "sha256"} or record["sha256"] != _sha(_canonical(body)):
            return None
    except (ValueError, AttributeError, TypeError):
        return None
    if not _valid_body(name, body):
        return None
    marks = _marks(root_fd)
    if marks is None or marks.get(name) not in (body["seq"], body["seq"] + 1):
        return None
    body["ambiguous"] = marks[name] > body["seq"]
    if ledger:
        entries = _ledger_entries(epoch_fd, body["ledger"])
        if entries is None:
            return None
        listed = _window_lines(body["files"]["v.m3u8"])
        if not all(line.split("/")[1] in entries for line in listed):
            return None
        body["ledger_map"] = entries
    return body


def _window_complete(epoch_fd, record, only=None):
    """True when every segment the committed window names is a regular, non-empty file of its epoch (all tracks, or
    just `only`). A window that lost a segment is not served: a playlist never advertises what is not there."""
    for track in _link_names(record["tracks"]):
        if only is not None and track != only:
            continue
        try:
            fd = os.open(track, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=epoch_fd)
        except (FileNotFoundError, NotADirectoryError):
            return False
        except OSError as error:
            if error.errno == errno.ELOOP:
                return False
            raise
        try:
            for uri in _window_lines(record["files"][f"{track}.m3u8"]):
                try:
                    info = os.stat(uri.split("/")[1], dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    return False
                if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_SEGMENT_BYTES:
                    return False
        finally:
            os.close(fd)
    return True


def _committed(root, ledger=True):
    """(epoch directory, record) of the published epoch, or None (nothing published, withdrawing, or no valid
    record)."""
    root = Path(root)
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        if os.path.lexists(root / WITHDRAWING):
            return None
        try:
            name = os.readlink(VIEW, dir_fd=root_fd)
        except OSError as error:
            if error.errno in (errno.ENOENT, errno.EINVAL):  # no pointer, or not a link
                return None
            raise  # an I/O error is not 'nothing published'
        if not EPOCH.match(name):
            return None
        try:
            epoch_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=root_fd)
        except OSError as error:
            if error.errno in (errno.ENOENT, errno.ELOOP, errno.ENOTDIR):
                return None
            raise
        try:
            record = _record_from_fd(root_fd, epoch_fd, name, ledger)
            if record is not None and not _window_complete(epoch_fd, record):
                record = None
        finally:
            os.close(epoch_fd)
        return (root / name, record) if record is not None else None
    finally:
        os.close(root_fd)


def _prune(epoch, record):
    """A segment the committed window does not list leaves with the window, as in the Proxy's own playlist; ledger
    files other than the committed one are superseded."""
    listed = {name for name in (line.split("/")[1] for line in _window_lines(record["files"]["v.m3u8"]))}
    doomed = []
    for folder in _link_names(record["tracks"]):  # everything is listed BEFORE anything is removed
        directory = epoch / folder
        if directory.is_dir() and not directory.is_symlink():
            doomed += [directory / name for name in _listing(directory) if name not in listed]
    doomed += [epoch / name for name in _listing(epoch, r"\.ledger-.*") if name != record["ledger"]["file"]]
    doomed += [epoch / name for name in _listing(epoch, re.escape(TEMP) + r".*\.part")]
    for path in doomed:
        path.unlink(missing_ok=True)


def _repair(root, epoch, record):
    """Mirror the committed record: the playlists and the master of the epoch, the root names and the links, from
    the record, whatever an interrupted publication left. Idempotent."""
    count = record["tracks"]
    if not all((root / n).is_symlink() and os.readlink(root / n) == f"{VIEW}/{n}" for n in _link_names(count)):
        _ensure_links(root, _link_names(count))
    targets = {"master.m3u8": record["files"]["master.m3u8"]}
    for folder in _link_names(count):
        targets[f"{folder}.m3u8"] = record["files"][f"{folder}.m3u8"]
    for name, text in targets.items():
        for path, wanted in ((epoch / name, text), (root / name, text if name == "master.m3u8" else _alias_playlist(epoch.name, name[:-5], text))):
            if _read_bytes(path) != wanted.encode():
                _write_text(path, wanted)
    for entry in sorted(root.iterdir()):
        match = re.fullmatch(r"a(\d{1,3})(?:\.m3u8)?", entry.name)
        if match and int(match.group(1)) >= count:
            _remove_entry(entry)
    _prune(epoch, record)


def _finish_withdrawal(root):
    """Complete a withdrawal whose intent is recorded; never undo it. Idempotent."""
    raw = _read_bytes(root / WITHDRAWING)
    if raw is None:
        return False
    try:
        intent = json.loads(raw)
        epoch = intent["epoch"]
        if int(intent["at"]) < 0 or (epoch is not None and not EPOCH.match(epoch)):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        epoch = None
    if epoch is None:  # an intent that cannot be read: the epoch that is current now is the one being withdrawn
        current = _current(root)
        epoch = current.name if current is not None else None
    _remove_entry(root / "master.m3u8")
    for entry in sorted(root.iterdir()):
        if re.fullmatch(r"(?:v|a\d{1,3})(?:\.m3u8)?", entry.name):
            _remove_entry(entry)
    if epoch is not None:
        _retire(root / epoch)
    (root / VIEW).unlink(missing_ok=True)
    (root / WITHDRAWING).unlink(missing_ok=True)
    _fsync_dir(root)
    return True


def _withdraw(root, grace=None):
    """Make the view unreachable: the intent is recorded first (from that moment nothing is served through the root
    names and a crash is finished, not undone), then master, playlists, names and pointer go. The epoch is retired
    now and removed after the retention, so a client that is already inside it still finishes."""
    _finish_withdrawal(root)
    current = _current(root)
    if current is not None or os.path.lexists(root / "master.m3u8"):
        intent = {"epoch": current.name if current is not None else None, "at": time.time_ns()}
        _commit(root / WITHDRAWING, json.dumps(intent).encode())
        _finish_withdrawal(root)
    _reap(root, grace)


def _settle_epochs(root, current):
    """An epoch that carries the announcement of its replacement: if it is still current the replacement never
    happened (the announcement is removed); otherwise it was replaced and retention starts from the announcement."""
    for entry in [root / name for name in _listing(root, EPOCH.pattern)]:
        if entry.is_symlink() or not entry.is_dir():
            continue
        if (entry / RETIRING).is_file() or (entry / RETIRING).is_symlink():
            if current is not None and entry == current:
                (entry / RETIRING).unlink(missing_ok=True)
            else:
                _retire(entry)


def _recover(root):
    """Bring the directory to a committed, mirrored and durable state; then (and only then) remove what is certainly
    ours and dead. Called with the lock held. Any error, including a directory that cannot be made durable, is
    raised as `RecoveryError`; nothing is destroyed that a later repair would need, and the next call starts again."""
    try:
        if not _finish_withdrawal(root):
            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            try:
                marks = _marks(fd)
            finally:
                os.close(fd)
            if marks is None:  # damaged sequence marks cannot vouch for any record: nothing is served, start again
                _withdraw(root)
                (root / STATE).unlink(missing_ok=True)
            elif _current(root) is not None:
                hit = _committed(root)
                if hit is None:
                    _withdraw(root)  # a view without a valid commit record is not served: it is withdrawn
                else:
                    epoch, record = hit
                    # A higher ledger is evidence of an interrupted or superseded window.
                    # Persist that uncertainty BEFORE pruning the only remaining evidence.
                    later = [int(name.split("-")[1]) for name in _listing(epoch, r"\.ledger-\d+")
                             if int(name.split("-")[1]) > record["seq"]]
                    if later and not record["ambiguous"]:
                        _mark(root, epoch.name, max(later))
                        hit = _committed(root)
                    if hit is None:
                        _withdraw(root)
                    else:
                        _repair(root, *hit)
        _settle_epochs(root, _current(root))
        for name in _listing(root, re.escape(STAGE_PREFIX) + r".*"):
            shutil.rmtree(root / name, ignore_errors=True)
        for name in _listing(root, re.escape(TEMP) + r".*\.(?:part|tmp)"):
            (root / name).unlink(missing_ok=True)
        _fsync_dir(root)
        current = _current(root)
        if current is not None:
            _fsync_dir(current)
    except (OSError, DurabilityError) as error:
        raise RecoveryError(f"recovery of {root} failed: {error}") from error


def _reap(root, grace=None):
    """Remove retired epochs whose retention is over. The current epoch is never touched. An epoch that never was
    current (a publication that stopped before the commit) was never served and is removed at once."""
    grace_ns = int((GRACE_SECONDS if grace is None else grace) * 1_000_000_000)
    current = _current(root)
    now = time.time_ns()
    try:
        names = _listing(root, EPOCH.pattern)
    except OSError as error:
        raise RecoveryError(f"the epochs of {root} cannot be listed: {error}") from error
    for entry in [root / name for name in names]:
        if entry == current or entry.is_symlink() or not entry.is_dir():
            continue
        retired = None
        try:
            try:
                retired = int((entry / RETIRED).read_text())
                if retired < 0:
                    raise ValueError("negative retirement timestamp")
            except FileNotFoundError:
                try:
                    (entry / RETIRING).lstat()
                except FileNotFoundError:
                    pass  # no proof of publication: orphan
                else:
                    _retire(entry)
                    retired = int((entry / RETIRED).read_text())
            if retired is None or now - retired >= grace_ns:
                shutil.rmtree(entry)
        except (OSError, ValueError) as error:
            raise RecoveryError(f"cleanup of {entry} failed: {error}") from error
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        marks = _marks(fd)
    finally:
        os.close(fd)
    if marks:
        kept = {key: value for key, value in marks.items() if (root / key).is_dir()}
        if kept != marks:
            _write(root / STATE, json.dumps(kept, sort_keys=True).encode())


def withdraw(directory, grace=None):
    """The whole derived view stops being served; routes fall back to `index.m3u8`."""
    root = Path(directory)
    if root.is_dir():
        with _locked(root):
            _withdraw(root, grace)


def reap(directory, grace=None):
    """Repair an interrupted operation and remove retired epochs after their retention. Safe at any time and from any
    process: it takes the same lock as `publish`. Raises `RecoveryError` when the repair fails."""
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
    `ep-<id>/aN/NNNNNNNNN.ts` (that epoch).

    Only COMMITTED content is served: playlists and masters come from the validated commit record of the epoch, and a
    segment only if that record lists it, so content added by a publication that has not committed (or that failed)
    is never visible, and a URI that has answered once never answers with other bytes. Every component is opened
    relative to the session directory with O_NOFOLLOW; the `.view` pointer is read, not followed, and must be a plain
    epoch name. `FileNotFoundError` for anything else, missing, uncommitted or not valid; `Expired` for an epoch that
    has been removed after its retention."""
    root_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        explicit = _EPOCH_FILE.match(relative)
        if explicit:
            epoch, inner = explicit.group(1), explicit.group(2)
        elif _ROOT_FILE.match(relative) or _ALIAS_SEGMENT.match(relative):
            if os.path.lexists(Path(directory) / WITHDRAWING):
                raise FileNotFoundError(relative)
            try:
                epoch = os.readlink(VIEW, dir_fd=root_fd)
            except OSError:
                raise FileNotFoundError(relative) from None
            if not EPOCH.match(epoch):
                raise FileNotFoundError(relative)
            inner = relative
        else:
            raise FileNotFoundError(relative)
        try:
            epoch_fd = os.open(epoch, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=root_fd)
        except FileNotFoundError:
            if explicit:
                raise Expired(epoch) from None
            raise
        except OSError as error:
            if error.errno in (errno.ELOOP, errno.ENOTDIR):
                raise FileNotFoundError(relative) from None
            raise
        try:
            if explicit:
                try:
                    current = os.readlink(VIEW, dir_fd=root_fd)
                except OSError:
                    current = None
                if not _was_committed(epoch_fd, epoch, current):
                    raise FileNotFoundError(relative)  # present, but never committed: it does not exist for a reader
            record = _record_from_fd(root_fd, epoch_fd, epoch)
            if record is None:
                raise FileNotFoundError(relative)
            files = record["files"]
            if inner.endswith(".m3u8"):
                if inner not in files:
                    raise FileNotFoundError(relative)
                # A rendition playlist never advertises a segment that is not there. The master only names playlists
                # (each is checked when asked for), except for a record whose commit is uncertain: that one must be
                # whole in every track to be served at all. Recovery and publish check the whole window anyway.
                if inner != "master.m3u8" or record["ambiguous"]:
                    if not _window_complete(epoch_fd, record, None if inner == "master.m3u8" else inner[:-5]):
                        raise FileNotFoundError(relative)
                text = files[inner]
                if not explicit and inner != "master.m3u8":
                    text = _alias_playlist(epoch, inner[:-5], text)
                return text.encode(), (epoch if explicit else None)
            folder, name = inner.split("/")
            playlist = files.get(f"{folder}.m3u8")
            if playlist is None or f"{folder}/{name}" not in _window_lines(playlist):
                raise FileNotFoundError(relative)
            try:
                folder_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=epoch_fd)
            except OSError as error:
                if error.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENOENT):
                    raise FileNotFoundError(relative) from None
                raise
            try:
                try:
                    return _read_regular(name, MAX_SEGMENT_BYTES, dir_fd=folder_fd), epoch
                except SegmentError:
                    raise FileNotFoundError(relative) from None
            finally:
                os.close(folder_fd)
        finally:
            os.close(epoch_fd)
    finally:
        os.close(root_fd)


# ---------------------------------------------------------------------------------------------------------------
# Publication
# ---------------------------------------------------------------------------------------------------------------


class _Transaction:
    """Each step before the commit is recorded with its undo. A failure undoes what was done, newest first; if an
    undo itself fails the caller withdraws the whole view. `commit` runs the one step that makes the new state the
    committed one: nothing is undone after it. A `DurabilityError` from the commit step means the replacement was
    done: the transaction is committed (and not undone) and the error is the caller's to see."""

    def __init__(self):
        self.undo = []
        self.committed = False

    def do(self, action, undo, early=False):
        """`early`: the undo is recorded before the action runs (for an action that may fail after having an effect)."""
        if early:
            self.undo.append(undo)
            action()
        else:
            action()
            self.undo.append(undo)

    def commit(self, action):
        try:
            action()
        except DurabilityError:
            self.committed = True
            self.undo.clear()
            raise
        self.committed = True
        self.undo.clear()

    def rollback(self):
        clean = True
        for undo in reversed(self.undo):
            try:
                undo()
            except Exception:  # noqa: BLE001
                clean = False
        self.undo.clear()
        return clean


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
            if existing is not None and existing.is_file() and not existing.is_symlink():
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


def _build_record(epoch, seq, meta, count, files, ledger):
    ledger_text = _canonical(ledger)
    body = {
        "version": RECORD_VERSION,
        "epoch": epoch,
        "seq": seq,
        "meta": meta,
        "tracks": count,
        "files": files,
        "ledger": {"file": f".ledger-{seq}", "sha256": _sha(ledger_text), "count": len(ledger)},
    }
    return ledger_text, _canonical({**body, "sha256": _sha(_canonical(body))})


def publish(directory, names=None, bandwidth=None, codecs=None, grace=None):
    """Derive the renditions of every segment listed in `directory/index.m3u8` and publish them.

    Returns the number of audio tracks (0 when there is nothing to offer, in which case any earlier view, master
    included, is withdrawn so a route falls back to `index.m3u8`). `index.m3u8` and the muxed segments are never
    modified. See the module documentation for epochs, the commit record and retention. Callers are serialised by
    a lock; `grace` is the retention of a retired epoch in seconds (`GRACE_SECONDS` by default). Memory use is one
    source segment plus its derived segments, whatever the length of the window (at most `MAX_SEGMENTS`).

    BANDWIDTH is computed, never assumed: the peak bit rate (RFC 8216 4.1, runs of segments lasting 0.5 to 1.5 times
    the target duration) of the video plus that of the most demanding audio track. A finished session (ENDLIST) is
    exact. A growing one is a floor that only rises: never lower than the master it replaces. `bandwidth`, if given,
    must not be below the computed value. Raises `RecoveryError` if an interrupted earlier operation cannot be
    repaired.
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
        hit = _committed(root)
        current = hit[0] if hit else _current(root)
        # the epoch is continued only from a confirmed record: same meta and a sequence that equals its mark
        record = hit[1] if hit and hit[1]["meta"] == meta and not hit[1]["ambiguous"] else None
        ledger = record["ledger_map"] if record is not None else None
        stamp = f"{time.time_ns()}-{os.getpid()}"
        stage = root / f"{STAGE_PREFIX}{stamp}"
        sizes = {folder: [] for folder in folders}
        transaction = _Transaction()
        try:
            stage.mkdir()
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
            seq = record["seq"] + 1 if same_epoch else 1
            inner = {f: _rendition_playlist(lines, found, f) for f in folders}
            alias = {f: _rendition_playlist(lines, found, f"{epoch}/{f}") for f in folders}
            master_text = master(names, bandwidth or computed, math.ceil(average), codecs, epoch)
            for folder in folders:
                _write_text(stage / f"{folder}.m3u8", inner[folder])
            _verify(stage, found, folders, names)
            files = {**{f"{f}.m3u8": inner[f] for f in folders}, "master.m3u8": master_text}
            ledger_text, window_text = _build_record(epoch, seq, meta, count, files, merged if same_epoch else hashes)
            candidate = json.loads(window_text)
            if (len(window_text.encode()) > MAX_RECORD or len(ledger_text.encode()) > MAX_RECORD
                    or not _valid_body(epoch, {k: v for k, v in candidate.items() if k != "sha256"})):
                raise SegmentError("candidate fails committed-record validation")
            if same_epoch:
                _install_in_place(root, stage, current, folders, new, files, alias, seq, ledger_text, window_text, transaction)
            else:
                _write_text(stage / f".ledger-{seq}", ledger_text)
                _write_text(stage / "master.m3u8", master_text)
                _write_text(stage / WINDOW, window_text)
                _install_new_epoch(root, stage, epoch_dir, folders, alias, master_text, transaction)
        except BaseException:
            if not transaction.committed and not transaction.rollback():
                _withdraw(root, grace)
            shutil.rmtree(stage, ignore_errors=True)
            raise
        shutil.rmtree(stage, ignore_errors=True)
        # Committed. Whatever fails below is repaired by the next call; nothing is undone.
        try:
            if not same_epoch:
                _retire(current)
            after = _committed(root)
            if after is not None:
                _repair(root, *after)
        except OSError:
            pass
        try:
            _reap(root, grace)
        except OSError:
            pass
        return count


def _install_new_epoch(root, stage, epoch_dir, folders, alias, master_text, transaction):
    """A complete, validated epoch is renamed into place, the root mirror is written, the epoch that is current is
    announced as replaced, and `.view` is moved last (the commit). The new epoch is not readable by its URI before
    that move: `serve` answers for an epoch only if it is current or carries `.retired`/`.retiring`."""
    previous = _current(root)
    for folder in folders:  # the entries of every directory of the epoch are durable before it can become current
        _sync_first(stage / folder)
    _sync_first(stage)
    transaction.do(lambda: os.rename(stage, epoch_dir), lambda: shutil.rmtree(epoch_dir, ignore_errors=True))
    _ensure_links(root, folders)
    for folder in folders:
        path = root / f"{folder}.m3u8"
        old = _read_bytes(path)
        transaction.do(lambda p=path, t=alias[folder]: _replace_text(p, t), lambda p=path, o=old: _restore(p, o))
    path = root / "master.m3u8"
    old = _read_bytes(path)
    transaction.do(lambda: _replace_text(path, master_text), lambda p=path, o=old: _restore(p, o))
    if previous is not None:
        transaction.do(
            lambda: _announce_retirement(previous), lambda: (previous / RETIRING).unlink(missing_ok=True), early=True
        )
    marks = _read_bytes(root / STATE)
    transaction.do(lambda: _mark(root, epoch_dir.name, 1), lambda: _restore(root / STATE, marks), early=True)
    transaction.commit(lambda: _swap(root, epoch_dir))


def _install_in_place(root, stage, current, folders, new, files, alias, seq, ledger_text, window_text, transaction):
    """The epoch stays. New segments and the new ledger are added (invisible: `serve` lists only what the committed
    record names), the mirror is written, and the commit record is replaced atomically LAST."""
    _ensure_links(root, folders)
    for folder in folders:
        for name in sorted(new):
            target = current / folder / name
            transaction.do(lambda s=stage / folder / name, t=target: os.link(s, t), lambda t=target: t.unlink(missing_ok=True))
    for folder in folders:  # the new names are durable before the record that lists them can be
        _sync_first(current / folder)
    ledger_path = current / f".ledger-{seq}"
    transaction.do(lambda: _write_text(ledger_path, ledger_text), lambda: ledger_path.unlink(missing_ok=True))
    targets = {current / name: text for name, text in files.items()}
    targets.update({root / f"{f}.m3u8": alias[f] for f in folders})
    targets[root / "master.m3u8"] = files["master.m3u8"]
    for path, text in targets.items():
        old = _read_bytes(path)
        if old != text.encode():
            transaction.do(lambda p=path, t=text: _replace_text(p, t), lambda p=path, o=old: _restore(p, o))
    marks = _read_bytes(root / STATE)
    transaction.do(lambda: _mark(root, current.name, seq), lambda: _restore(root / STATE, marks), early=True)
    transaction.commit(lambda: _commit(current / WINDOW, window_text.encode()))
