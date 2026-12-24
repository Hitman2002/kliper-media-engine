#!/usr/bin/env python3
"""DVR-TAIL-1: Stop at packet-aligned cut points, then judge the last segment.

    PYTHONPATH=. python3 docs/evidence/dvr-tail-1/reproduce_tail.py [N] [SECONDS] [legacy] [SIZE]

For N cut points spread over a generated stream (H.264 + two AAC tracks, ffmpeg on the host) the stream is
fed to the real recorder code up to the cut, a Stop is requested, and the published last segment is analysed:
cut PES packets, incomplete ADTS frames, strict ``ffmpeg -xerror`` decode of the segment alone, the frames it
holds against the catalog duration, and the catalog digest against the file. ``legacy`` runs the same cut points with
the Stop path of before DVR-TAIL-1 (the segment is published as received). Writes only in a temp directory."""
import json
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

from dvr.tests import tailcheck
from dvr.tests.tailrig import stop_and_inspect
from dvr.tests.test_dvr import make_ts


def inspect(sid, rows, session, directory, catalog):
    last = rows[-1]
    path = directory / last["name"]
    data = path.read_bytes()
    report = tailcheck.pes_report(data)
    rc, lines = tailcheck.strict_decode(path)
    return {
        "segments": len(rows), "state": session["state"], "bytes_catalog": last["bytes"], "bytes_file": len(data),
        "digest_ok": sha256(data).hexdigest() == last["sha256"], "aligned": len(data) % 188 == 0,
        "duration": last["duration"], "frames": tailcheck.video_frames(path),
        "cut_pes": {hex(p): r["cut"] for p, r in report.items() if r["cut"]},
        "adts_incomplete": {hex(p): r["adts_incomplete"] for p, r in report.items() if r["adts_incomplete"]},
        "continuation_first": {hex(p): r["continuation_first"] for p, r in report.items() if r["continuation_first"]},
        "strict_rc": rc, "strict_errors": len(lines), "strict_first": lines[:1],
    }


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 24
    seconds = int(sys.argv[2]) if len(sys.argv) > 2 else 8
    legacy = "legacy" in sys.argv[3:]
    size = next((a for a in sys.argv[3:] if "x" in a), "320x240")
    if legacy:
        from dvr import segmenter

        original = segmenter.SessionWriter.close_segment
        segmenter.SessionWriter.close_segment = lambda self, next_dts=None, stop=False: original(self, next_dts, False)
    with tempfile.TemporaryDirectory() as media:
        data = make_ts(Path(media) / "a.ts", seconds=seconds, audio=2, size=size)
    total = len(data) // 188
    results = []
    import random

    generator = random.Random(40)  # fixed: the same cut points before and after the fix
    cuts = sorted(generator.sample(range(total // 4, total - 5), count))
    for cut in cuts:
        cut *= 188
        row = stop_and_inspect(data, cut, inspect)
        row["cut_packet"] = cut // 188
        results.append(row)
        print(json.dumps(row), flush=True)
    bad = [r for r in results if r["cut_pes"] or r["adts_incomplete"] or r["strict_rc"] or r["strict_errors"] or not r["digest_ok"]]
    print(json.dumps({"runs": len(results), "damaged": len(bad)}))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
