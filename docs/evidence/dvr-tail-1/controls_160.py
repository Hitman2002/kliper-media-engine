#!/usr/bin/env python3
"""DVR-TAIL-1.1: the 160 target controls (40 cuts of 320x240/8 s + 120 cuts of 640x360/12 s, fixed seed).

    PYTHONPATH=. python3 docs/evidence/dvr-tail-1/controls_160.py MODE [N1 N2]      MODE: continue | gone | legacy

``continue``: a Stop while the source goes on (the rest of the stream keeps arriving); ``gone``: the signal is
gone at the cut; ``legacy``: the Stop path of before DVR-TAIL-1 (segment published as received; gone).
Per cut, from the REAL recorder (Channel/SessionWriter, API, catalog): published segments' PES/ADTS integrity,
strict ``ffmpeg -xerror`` of the last segment alone and per stream, digest, frames == duration, the recorded media
packets as a gapless slice of the source, and the units the Stop had completely received (independent oracle on
the source) against the units kept, plus the explicit ``tail_incomplete`` event where bytes were dropped."""

import json
import random
import sys
import tempfile
from pathlib import Path

from dvr import segmenter
from dvr.tests import tailcheck
from dvr.tests.tailrig import stop_and_inspect
from dvr.tests.test_dvr import make_ts
from dvr.tests.test_tail import AUDIO, judge


def run(mode, seconds, size, count, seed):
    with tempfile.TemporaryDirectory() as media:
        data = make_ts(Path(media) / "a.ts", seconds=seconds, audio=2, size=size)
    total = len(data) // 188
    source = tailcheck.media_packets(data)
    cuts = sorted(random.Random(seed).sample(range(total // 4, total - 5), count))
    rows = []
    for cut in cuts:
        result = stop_and_inspect(
            data,
            cut * 188,
            judge,
            mode="continue" if mode == "continue" else "gone",
            stop_wait_seconds=1.0 if mode == "continue" else 0.4,
        )
        media = result["media"]
        start = source.index(media[0])
        slice_ok = media == source[start : start + len(media)]
        begin = tailcheck.first_packet(data, media[0])
        proven = tailcheck.provable_units(data, cut, begin)
        if mode == "continue":
            # the Stop waited: every unit that had STARTED before the Stop is complete when the segment ends
            need = {pid: row["started"] for pid, row in tailcheck.source_units(data, cut, begin).items()}
        else:
            need = dict(proven)
        short = [(hex(pid), result["counts"].get(pid, 0), n) for pid, n in need.items() if result["counts"].get(pid, 0) < n]
        streams = result["last_streams"]
        tracks = [streams["video"], *streams["audio"]]
        stream_damage = any(t["rc"] or t["errors"] for t in tracks)
        damaged = bool(
            result["cut"]
            or result["adts"]
            or result["errors"]
            or result["rc"]
            or not result["digest_ok"]
            or result["frames"] != round(result["duration"] * 25)
            or not slice_ok
            or stream_damage
        )
        row = {
            "size": size,
            "cut_packet": cut,
            "damaged": damaged,
            "slice_ok": slice_ok,
            "units_short": short,
            "streams": [(t["pid"], t["empty"], t["rc"], t["errors"]) for t in tracks],
            "session_tracks": len(result["session_streams"]["audio"]),
            "events": result["events"],
            "latency": round(result["latency"], 3),
            "strict_rc": result["rc"],
            "strict_errors": len(result["errors"]),
            "cut_pes": bool(result["cut"]),
            "adts": bool(result["adts"]),
            "frames": result["frames"],
            "duration": result["duration"],
        }
        rows.append(row)
        print(json.dumps(row), flush=True)
    return rows


def summarize(mode, rows):
    lat = sorted(r["latency"] for r in rows) or [0.0]
    return {
        "mode": mode,
        "runs": len(rows),
        "damaged": sum(r["damaged"] for r in rows),
        "units_short": sum(bool(r["units_short"]) for r in rows),
        "tail_incomplete_events": sum("tail_incomplete" in r["events"] for r in rows),
        "latency_s": {
            "p50": lat[len(lat) // 2],
            "p95": lat[int(len(lat) * 0.95)],
            "max": lat[-1],
        },
    }


def verdict(summary):
    """Exit code: any damaged segment or ANY lost whole unit fails (``legacy`` is the negative control
    of the old behaviour and only reports)."""
    if summary["mode"] == "legacy":
        return 0
    return 1 if summary["damaged"] or summary["units_short"] > 0 else 0


def check_log(path):
    """Negative control: recompute the verdict from the rows of an earlier run log. The historical log
    with the 12 lost units (v1_1/controls-gone.t1-before-fix.log) must fail."""
    rows = []
    for line in open(path):
        line = line.strip()
        if line.startswith("{") and '"cut_packet"' in line:
            rows.append(json.loads(line))
    mode = next((r.get("mode") for r in rows if r.get("mode")), "gone")
    summary = summarize(mode, rows)
    print(json.dumps(summary))
    return verdict(summary)


def main():
    mode = sys.argv[1]
    if mode == "check-log":
        return check_log(sys.argv[2])
    n1 = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    n2 = int(sys.argv[3]) if len(sys.argv) > 3 else 120
    if mode == "legacy":
        original = segmenter.SessionWriter.close_segment
        segmenter.SessionWriter.close_segment = lambda self, next_dts=None, seal=False: (
            original(self, next_dts, False)
        )
    rows = run(mode, 8, "320x240", n1, 40) + run(mode, 12, "640x360", n2, 40)
    summary = summarize(mode, rows)
    print(json.dumps(summary))
    return verdict(summary)


if __name__ == "__main__":
    sys.exit(main())
