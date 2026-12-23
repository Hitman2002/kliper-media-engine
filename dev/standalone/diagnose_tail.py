#!/usr/bin/env python3
"""Where exactly does a recorded segment end, and is its last PES packet complete?

    python3 -I dev/standalone/diagnose_tail.py SEGMENT.ts [SEGMENT.ts ...]

Per elementary stream the PES packets are reassembled from the TS packets. For each PID the report gives
the packets that open the segment without a PES start (a continuation of a packet that began earlier), the
last PES packet with its declared and received length, and for AAC (ADTS) whether the last frame is whole.
It only reads; nothing is rewritten. Evidence for the strict-decode finding of docs/standalone-lab.md.
"""
import json
import sys

SIZE, SYNC = 188, 0x47


def packets(data):
    for offset in range(0, len(data) - SIZE + 1, SIZE):
        yield data[offset:offset + SIZE]


def pid(packet):
    return (packet[1] & 0x1F) << 8 | packet[2]


def payload(packet):
    control = packet[3] >> 4 & 3
    if control == 1:
        return packet[4:]
    if control == 3:
        return packet[5 + packet[4]:]
    return b""


def adts_frames(data):
    """(whole frames, trailing bytes that are an incomplete frame, bytes before the first sync)."""
    start = next((i for i in range(len(data) - 1) if data[i] == 0xFF and data[i + 1] & 0xF0 == 0xF0), None)
    if start is None:
        return 0, len(data), len(data)
    position, whole = start, 0
    while position + 7 <= len(data):
        if not (data[position] == 0xFF and data[position + 1] & 0xF0 == 0xF0):
            break
        length = (data[position + 3] & 3) << 11 | data[position + 4] << 3 | data[position + 5] >> 5
        if length < 7 or position + length > len(data):
            return whole, len(data) - position, start
        position += length
        whole += 1
    return whole, len(data) - position, start


def analyse(path):
    data = open(path, "rb").read()
    report = {"file": path, "bytes": len(data), "aligned": len(data) % SIZE == 0, "streams": {}}
    streams = {}
    for packet in packets(data):
        if packet[0] != SYNC:
            report["lost_sync"] = True
            break
        number = pid(packet)
        body = payload(packet)
        if not body or number in (0, 17):
            continue
        item = streams.setdefault(number, {"packets": 0, "leading_without_start": 0, "seen_start": False,
                                           "current": None, "pes": [], "last_padded": None})
        item["packets"] += 1
        # A PES that ends by itself is closed with stuffing (adaptation field) in its last TS packet; a full
        # payload-only packet at the end of the file is how a cut looks. Heuristic: 1 in 184 PES end exactly full.
        item["last_padded"] = (packet[3] >> 4 & 3) == 3
        if packet[1] & 0x40:
            item["seen_start"] = True
            if item["current"] is not None:
                item["pes"].append(bytes(item["current"]))
            item["current"] = bytearray(body)
        elif not item["seen_start"]:
            item["leading_without_start"] += 1
        elif item["current"] is not None:
            item["current"] += body
    for number, item in sorted(streams.items()):
        last = item["current"]
        row = {"ts_packets": item["packets"], "continuation_packets_before_first_pes": item["leading_without_start"],
               "pes_packets": len(item["pes"]) + (1 if last is not None else 0)}
        if last is not None and len(last) >= 9 and last[:3] == b"\x00\x00\x01":
            declared = last[4] << 8 | last[5]
            header = 9 + last[8]
            row["last_pes"] = {"stream_id": hex(last[3]), "declared_length": declared,
                               "received_length": len(last) - 6, "complete": declared == 0 or len(last) - 6 >= declared}
            if declared == 0:  # video PES has no declared length
                row["last_pes"]["last_ts_packet_padded"] = item["last_padded"]
                row["last_pes"]["probably_cut"] = item["last_padded"] is False
            if last[3] & 0xE0 == 0xC0:  # audio
                whole, tail, first = adts_frames(bytes(last[header:]))
                row["last_pes"]["adts"] = {"whole_frames": whole, "incomplete_tail_bytes": tail}
        report["streams"][hex(number)] = row
    return report


if __name__ == "__main__":
    print(json.dumps([analyse(p) for p in sys.argv[1:]], indent=1))
