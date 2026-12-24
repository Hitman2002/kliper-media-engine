#!/usr/bin/env python3
"""DVR-TAIL-1.1: does "the PES boundary the writer claims" match valid decoded content?

    PYTHONPATH=. python3 docs/evidence/dvr-tail-1/proof_boundary.py [SECONDS] [SIZE] [DECODE_SAMPLES]

Part 1 (exhaustive, no decoder): for EVERY packet-aligned cut of a generated stream (H.264 + two AAC) the
writer's own tracker (Segment.follow / pes_whole) is asked "is every PES in flight whole?" and compared
with the independent truth taken from the whole source (a PES ends at its last TS packet). A claim of
"whole" against the truth "cut" is a false positive and must not exist.
Part 2 (decoder): for a sample of cuts the tracker calls whole, the prefix is decoded with ``ffmpeg -xerror``:
0 errors, and the decoded video frames equal the video PES packets in the prefix and every audio track decodes
to whole ADTS frames. For cuts it calls not whole the same decode is run to show that the boundary matters.
Needs host ffmpeg; writes only in a temp directory."""

import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from dvr import mpegts, segmenter
from dvr.tests import tailcheck
from dvr.tests.test_dvr import make_ts

SIZE = 188
PIDS = (0x100, 0x101, 0x102)


def truth_table(packets):
    """truth[c]: every PES that started before packet c has its last TS packet before c."""
    last_of_current = {}
    end_after = {}
    spans = {pid: [] for pid in PIDS}
    for index, packet in enumerate(packets):
        pid = mpegts.pid_of(packet)
        if pid not in PIDS or not mpegts.payload_of(packet):
            continue
        if mpegts.payload_start(packet):
            spans[pid].append([index, index])
        elif spans[pid]:
            spans[pid][-1][1] = index
    ends = sorted((end, start) for items in spans.values() for start, end in items)
    first_start = {pid: items[0][0] for pid, items in spans.items() if items}
    truth = []
    for cut in range(len(packets) + 1):
        ok = True
        for pid, items in spans.items():
            for start, end in items:
                if start < cut <= end:
                    ok = False
        truth.append(ok)
    return truth, spans


def decode_prefix(data, cut):
    """(returncode, error lines, video frames decoded) of the prefix ``data[:cut]`` under -xerror."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "p.ts"
        path.write_bytes(data[: cut * SIZE])
        rc, lines = tailcheck.strict_decode(path)
        frames = tailcheck.video_frames(path)
        report = tailcheck.pes_report(path.read_bytes())
    return rc, lines, frames, report


def main():
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    size = sys.argv[2] if len(sys.argv) > 2 else "320x240"
    samples = int(sys.argv[3]) if len(sys.argv) > 3 else 60
    with tempfile.TemporaryDirectory() as media:
        data = make_ts(Path(media) / "a.ts", seconds=seconds, audio=2, size=size)
    packets = [data[i : i + SIZE] for i in range(0, len(data) - SIZE + 1, SIZE)]
    truth, spans = truth_table(packets)
    # the tracker, fed the same packets
    segment = segmenter.Segment.__new__(segmenter.Segment)
    segment.open_pes, segment.padding_broken, segment.bytes = {}, False, 0
    claims = [True]
    for packet in packets:
        pid = mpegts.pid_of(packet)
        segment.bytes += 188
        if pid in PIDS:
            segment.follow(pid, packet)
        claims.append(segment.pes_whole())
    false_positive = [c for c in range(len(claims)) if claims[c] and not truth[c]]
    false_negative = [c for c in range(len(claims)) if truth[c] and not claims[c]]
    first = min(items[0][0] for items in spans.values())
    print(
        json.dumps(
            {
                "part": 1,
                "packets": len(packets),
                "cuts_checked": len(claims) - first,
                "claim_whole": sum(claims[first:]),
                "truth_whole": sum(truth[first:]),
                "false_positive": len(false_positive),
                "false_negative_exact_fit": len(false_negative),
                "padding_broken": segment.padding_broken,
                "pes": {hex(p): len(i) for p, i in spans.items()},
            }
        ),
        flush=True,
    )
    generator = random.Random(5)
    yes = [c for c in range(first + 60, len(claims) - 1) if claims[c] and truth[c]]
    no = [c for c in range(first + 60, len(claims) - 1) if not claims[c]]
    bad_yes, shown = 0, 0
    for cut in generator.sample(yes, min(samples, len(yes))):
        rc, lines, frames, report = decode_prefix(data, cut)
        video_pes = report[0x100]["pes"]
        ok = (
            rc == 0
            and not lines
            and frames == video_pes
            and not any(r["cut"] or r["adts_incomplete"] for r in report.values())
        )
        bad_yes += not ok
        if not ok:
            print(
                json.dumps(
                    {
                        "claim_whole_but_bad": cut,
                        "rc": rc,
                        "lines": lines[:2],
                        "frames": frames,
                        "video_pes": video_pes,
                    }
                )
            )
    broken = 0
    for cut in generator.sample(no, min(samples, len(no))):
        rc, lines, frames, report = decode_prefix(data, cut)
        broken += bool(
            rc
            or lines
            or any(r["cut"] or r["adts_incomplete"] for r in report.values())
        )
    print(
        json.dumps(
            {
                "part": 2,
                "decoded_claim_whole": min(samples, len(yes)),
                "claim_whole_bad": bad_yes,
                "decoded_claim_not_whole": min(samples, len(no)),
                "of_which_damaged": broken,
            }
        )
    )
    return 1 if false_positive or bad_yes else 0


if __name__ == "__main__":
    sys.exit(main())
