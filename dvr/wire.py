"""Records sent by the gateway DVR sink (gateway/dvr_sink.h)."""

import struct
from typing import NamedTuple

MAGIC = b"KDV1"
HEADER = struct.Struct("<4sIIIQQ")
MAX_PAYLOAD = 1456


class Record(NamedTuple):
    generation: int  # advances when the gateway accepts a new source
    sequence: int  # advances for dropped messages too
    received_us: int  # gateway receive time, UTC
    payload: bytes


def pack(record: Record) -> bytes:
    return (
        HEADER.pack(
            MAGIC,
            len(record.payload),
            record.generation,
            0,
            record.sequence,
            record.received_us,
        )
        + record.payload
    )


class Decoder:
    """Incremental parser of one recorder connection."""

    def __init__(self):
        self.buffer = bytearray()

    def feed(self, data: bytes):
        """Yield complete records; raise ValueError on a corrupt stream."""
        self.buffer += data
        offset = 0
        while len(self.buffer) - offset >= HEADER.size:
            magic, length, generation, _, sequence, received = HEADER.unpack_from(
                self.buffer, offset
            )
            if magic != MAGIC or not 0 < length <= MAX_PAYLOAD:
                raise ValueError("corrupt DVR stream")
            end = offset + HEADER.size + length
            if end > len(self.buffer):
                break
            yield Record(
                generation,
                sequence,
                received,
                bytes(self.buffer[offset + HEADER.size : end]),
            )
            offset = end
        del self.buffer[:offset]
