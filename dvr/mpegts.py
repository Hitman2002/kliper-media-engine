"""The parts of MPEG-TS needed to cut a stream without rewriting its media.

Media packets are never changed. Only PAT and PMT packets get new continuity
counters, because a copy of them is placed at the start of every segment.
"""

SIZE = 188
SYNC = 0x47
VIDEO_TYPES = {0x01: "mpeg1video", 0x02: "mpeg2video", 0x1B: "h264", 0x24: "hevc"}


def pid_of(packet: bytes) -> int:
    return (packet[1] & 0x1F) << 8 | packet[2]


def payload_start(packet: bytes) -> bool:
    return bool(packet[1] & 0x40)


def payload_of(packet: bytes) -> bytes:
    control = packet[3] >> 4 & 3
    if control == 1:
        return packet[4:]
    if control == 3:
        return packet[5 + packet[4] :]
    return b""


def random_access(packet: bytes) -> bool:
    return bool(packet[3] & 0x20 and packet[4] and packet[5] & 0x40)


def _timestamp(field: bytes) -> int:
    return (
        (field[0] >> 1 & 7) << 30
        | field[1] << 22
        | (field[2] >> 1) << 15
        | field[3] << 7
        | field[4] >> 1
    )


def pes_times(packet: bytes):
    """(pts, dts) in 90 kHz units if a PES header with a PTS starts here."""
    data = payload_of(packet)
    if len(data) < 14 or data[:3] != b"\x00\x00\x01" or not data[7] & 0x80:
        return None
    pts = _timestamp(data[9:14])
    dts = _timestamp(data[14:19]) if data[7] & 0x40 and len(data) >= 19 else pts
    return pts, dts


def is_keyframe(packet: bytes, codec: str) -> bool:
    """Random access flag, or a parameter set / IDR in the first PES packet."""
    if random_access(packet):
        return True
    data = payload_of(packet)
    if len(data) < 9:
        return False
    data = data[9 + data[8] :]
    position = data.find(b"\x00\x00\x01")
    while 0 <= position < len(data) - 3:
        head = data[position + 3]
        if codec == "h264" and head & 0x1F in (5, 7):
            return True
        if codec == "hevc" and (head >> 1 & 0x3F) in (16, 17, 18, 19, 20, 21, 32, 33):
            return True
        position = data.find(b"\x00\x00\x01", position + 3)
    return False


class Splitter:
    """Cut arbitrary byte chunks into aligned packets, resynchronizing if needed."""

    def __init__(self):
        self.rest = b""
        self.skipped = 0

    def feed(self, data: bytes):
        data = self.rest + data
        offset, length = 0, len(data)
        while length - offset >= SIZE:
            if data[offset] != SYNC:
                found = data.find(bytes([SYNC]), offset + 1)
                found = length if found < 0 else found
                self.skipped += found - offset
                offset = found
                continue
            yield data[offset : offset + SIZE]
            offset += SIZE
        self.rest = data[offset:]


class Program:
    """PAT/PMT state of the first program of a stream."""

    def __init__(self):
        self.pmt_pid = None
        self.video_pid = None
        self.video_codec = None
        self.streams = {}
        self._parts = {}
        self._tables = {}
        self._counters = {}

    @property
    def ready(self) -> bool:
        return self.video_pid is not None and 0 in self._tables

    def is_table(self, pid: int) -> bool:
        return pid == 0 or pid == self.pmt_pid

    def renumber(self, packet: bytes) -> bytes:
        pid = pid_of(packet)
        counter = (self._counters.get(pid, -1) + 1) & 0x0F
        self._counters[pid] = counter
        return packet[:3] + bytes([packet[3] & 0xF0 | counter]) + packet[4:]

    def tables(self, advance=True) -> bytes:
        """The last complete PAT and PMT, ready to start a segment.

        ``advance=False`` is for a copy that is not part of the recording (the
        proxy branch joining): the continuity counters of the recording are not
        consumed, so attaching an observer never changes a recorded byte.
        """
        packets = self._tables.get(0, []) + self._tables.get(self.pmt_pid, [])
        if advance:
            return b"".join(self.renumber(packet) for packet in packets)
        saved = dict(self._counters)
        try:
            return b"".join(self.renumber(packet) for packet in packets)
        finally:
            self._counters = saved

    def observe(self, packet: bytes) -> None:
        """Collect a PAT or PMT section, which may span several packets."""
        pid = pid_of(packet)
        data = payload_of(packet)
        if payload_start(packet) and data:
            self._parts[pid] = [bytearray(data[1 + data[0] :]), [packet]]
        elif pid in self._parts:
            self._parts[pid][0] += data
            self._parts[pid][1].append(packet)
        else:
            return
        section, packets = self._parts[pid]
        if len(section) < 3:
            return
        length = 3 + ((section[1] & 0x0F) << 8 | section[2])
        if len(section) < length:
            return
        del self._parts[pid]
        body = bytes(section[: length - 4])  # without the CRC
        if pid == 0 and body[0] == 0x00:
            for i in range(8, len(body) - 3, 4):
                if body[i] << 8 | body[i + 1]:
                    self.pmt_pid = (body[i + 2] & 0x1F) << 8 | body[i + 3]
                    self._tables[0] = packets
                    break
        elif pid == self.pmt_pid and body[0] == 0x02 and len(body) >= 12:
            streams, i = {}, 12 + ((body[10] & 0x0F) << 8 | body[11])
            while i + 5 <= len(body):
                streams[(body[i + 1] & 0x1F) << 8 | body[i + 2]] = body[i]
                i += 5 + ((body[i + 3] & 0x0F) << 8 | body[i + 4])
            self.streams = streams
            video = next(
                (p for p, kind in streams.items() if kind in VIDEO_TYPES), None
            )
            self.video_pid = video
            self.video_codec = VIDEO_TYPES.get(streams.get(video))
            self._tables[pid] = packets
