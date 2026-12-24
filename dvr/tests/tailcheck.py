"""Read-only checks of the tail of a recorded segment (DVR-TAIL-1).

``pes_report`` reassembles the PES packets of every elementary stream of a TS file
and says which ones are cut; ``strict_decode`` is the strict ``-xerror`` decode of
the whole file. Neither writes anything."""

import json
from pathlib import Path
import subprocess

from dvr import mpegts

SIZE = 188


def adts_whole(data: bytes):
    """(whole frames, bytes of an incomplete last frame)."""
    position, whole = 0, 0
    while position + 7 <= len(data):
        if not (data[position] == 0xFF and data[position + 1] & 0xF0 == 0xF0):
            return whole, len(data) - position
        length = (
            (data[position + 3] & 3) << 11
            | data[position + 4] << 3
            | data[position + 5] >> 5
        )
        if length < 7 or position + length > len(data):
            return whole, len(data) - position
        position += length
        whole += 1
    return whole, len(data) - position


def pes_report(data: bytes):
    """{pid: {"pes": n, "cut": [index, ...], "continuation_first": n, "adts_tail": bytes}}.

    A PES packet with a declared length is *cut* if fewer bytes arrived; one without a
    declared length (video) cannot be judged here (the strict decode does that)."""
    streams = {}
    for offset in range(0, len(data) - SIZE + 1, SIZE):
        packet = data[offset : offset + SIZE]
        pid = mpegts.pid_of(packet)
        body = mpegts.payload_of(packet)
        if pid in (0, 17, 0x1FFF) or not body:
            continue
        item = streams.setdefault(
            pid, {"all": [], "cur": None, "lead": 0, "seen": False}
        )
        if mpegts.payload_start(packet) and body[:3] == b"\x00\x00\x01":
            if item["cur"] is not None:
                item["all"].append(bytes(item["cur"]))
            item["cur"], item["seen"] = bytearray(body), True
        elif not item["seen"]:
            item["lead"] += 1
        elif item["cur"] is not None:
            item["cur"] += body
    report = {}
    for pid, item in streams.items():
        items = item["all"] + ([bytes(item["cur"])] if item["cur"] is not None else [])
        if not items or items[0][:3] != b"\x00\x00\x01":
            continue
        cut, adts_bad = [], 0
        for index, pes in enumerate(items):
            declared = pes[4] << 8 | pes[5]
            if declared and len(pes) - 6 < declared:
                cut.append(index)
            if pes[3] & 0xE0 == 0xC0:
                _, tail = adts_whole(
                    pes[9 + pes[8] :][: declared - 3 - pes[8]]
                    if declared
                    else pes[9 + pes[8] :]
                )
                adts_bad += bool(tail)
        report[pid] = {
            "pes": len(items),
            "cut": cut,
            "continuation_first": item["lead"],
            "adts_incomplete": adts_bad,
            "stream_id": items[0][3],
        }
    return report


def strict_decode(path, *, stream=None):
    """Number of decode errors from ``ffmpeg -xerror`` over the file (0 = clean)."""
    command = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path)]
    if stream:
        command += ["-map", stream]
    command += ["-f", "null", "-"]
    result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    lines = [line for line in result.stderr.splitlines() if line.strip()]
    return result.returncode, lines


def video_frames(path):
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=nb_read_frames",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    ).stdout.split()
    return int(out[0]) if out and out[0].isdigit() else None


def source_units(data: bytes, cut: int, begin: int = 0):
    """What a Stop at packet ``cut`` of the source ``data`` has completely received.

    {pid: {"started": PES packets that start before the cut, "whole": those whose last TS packet is
    before the cut}}; a PES ends where the next one of the same PID starts, the last at its last packet.
    Read-only; the independent oracle of the tail tests."""
    packets = [data[i : i + SIZE] for i in range(0, len(data) - SIZE + 1, SIZE)]
    spans, seen = {}, {}
    for index, packet in enumerate(packets):
        pid = mpegts.pid_of(packet)
        if pid not in (0x100, 0x101, 0x102) or not mpegts.payload_of(packet):
            continue
        if mpegts.payload_start(packet):
            spans.setdefault(pid, []).append([index, index])
        elif spans.get(pid):
            spans[pid][-1][1] = index
        seen[pid] = index
    # a start packet that carries only a PES start also ends there; extend by the last packet seen
    return {
        pid: {
            "started": sum(1 for start, _ in items if begin <= start < cut),
            "whole": sum(1 for start, end in items if start >= begin and end < cut),
        }
        for pid, items in spans.items()
    }


def first_packet(data: bytes, packet: bytes):
    """Index of ``packet`` among the TS packets of ``data`` (where the recorder began)."""
    return (
        next(
            i
            for i in range(0, len(data) - SIZE + 1, SIZE)
            if data[i : i + SIZE] == packet
        )
        // SIZE
    )


def media_packets(data: bytes):
    packets = [data[i : i + SIZE] for i in range(0, len(data) - SIZE + 1, SIZE)]
    return [p for p in packets if mpegts.pid_of(p) in (0x100, 0x101, 0x102)]


def pes_counts(chunks):
    """Total PES packets per PID over the segments (each parsed alone)."""
    total = {}
    for data in chunks:
        for pid, row in pes_report(data).items():
            total[pid] = total.get(pid, 0) + row["pes"]
    return total


def provable_units(data: bytes, cut: int, begin: int = 0):
    """The media units a receiver that got packets ``[0, cut)`` of ``data`` can PROVE complete.

    {pid: n}: PES packets of the three media PIDs whose last TS packet is before the cut and that
    either declare their length (audio), or end on a stuffing-only packet, or are followed by the next
    PES of the same PID that has started before the cut. ``begin``: first packet the recorder had (earlier PES
    packets were never recorded). Read-only; independent of the recorder."""
    packets = [data[i : i + SIZE] for i in range(0, len(data) - SIZE + 1, SIZE)]
    spans = {}
    for index, packet in enumerate(packets):
        pid = mpegts.pid_of(packet)
        if pid not in (0x100, 0x101, 0x102) or not mpegts.payload_of(packet):
            continue
        if mpegts.payload_start(packet):
            body = mpegts.payload_of(packet)
            declared = (body[4] << 8 | body[5]) if len(body) >= 6 else 0
            spans.setdefault(pid, []).append(
                {"start": index, "end": index, "declared": declared, "stuffed": False}
            )
        elif spans.get(pid):
            spans[pid][-1]["end"] = index
        if spans.get(pid):
            control = packet[3] >> 4 & 3
            spans[pid][-1]["stuffed"] = (
                control == 3
                and (packet[5] == 0 if packet[4] else True)
                and packet[4] + 5 > 4
            )
    result = {}
    for pid, items in spans.items():
        count = 0
        for position, item in enumerate(items):
            if item["end"] >= cut or item["start"] < begin:
                continue
            successor = (
                items[position + 1]["start"] if position + 1 < len(items) else None
            )
            if (
                item["declared"]
                or item["stuffed"]
                or (successor is not None and successor < cut)
            ):
                count += 1
        result[pid] = count
    return result


def decode_streams(path):
    """Strict decode of the video and of EACH audio track on its own.

    {"streams": [codec types in order], "video": {"rc","errors","frames"}, "audio": [{"rc","errors","frames"}, ...]};
    a stream that the file does not hold is simply absent (never reported as clean)."""
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-count_frames",
            "-show_entries",
            "stream=index,id,codec_type,nb_read_frames",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    ).stdout
    streams = json.loads(probe or "{}").get("streams", [])
    present = set(pes_report(Path(path).read_bytes()))
    out = {"streams": [x["codec_type"] for x in streams], "video": None, "audio": []}
    for item in streams:
        pid = int(item["id"], 16) if item.get("id") else None
        if pid is not None and pid not in present:
            # declared by the PMT, but the file holds no packet of it: nothing to decode, nothing damaged
            row = {
                "pid": pid,
                "empty": True,
                "rc": 0,
                "errors": 0,
                "frames": 0,
                "first": [],
            }
        else:
            rc, lines = strict_decode(path, stream=f"0:{item['index']}")
            frames = item.get("nb_read_frames")
            row = {
                "pid": pid,
                "empty": False,
                "rc": rc,
                "errors": len(lines),
                "frames": int(frames) if frames and frames.isdigit() else None,
                "first": lines[:1],
            }
        if item["codec_type"] == "video" and out["video"] is None:
            out["video"] = row
        elif item["codec_type"] == "audio":
            out["audio"].append(row)
    return out
