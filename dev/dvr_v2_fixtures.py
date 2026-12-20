"""Shared fixtures of contract 2.0: originals and proxy segments with exact PTS.

Reproduces the cases of the Proxy team's phase2c1_probe.py (same ffmpeg command,
same profiles) and keeps what a proxy producer must reproduce:

* ``original/<case>.ts`` - the synthetic input, 256x144, no audio (``half`` is
  shared by the three 24 fps cases)
* ``proxy/<case>/<n>.ts`` - the segments the unchanged Proxy at e1de25d encoded
* ``fixtures.json`` - per case the unwrapped PTS of every mapped frame in both
  domains, computed here from the transport streams, not taken from showinfo

Run (needs ffmpeg 6.1 with libx264 and a ``git archive e1de25d proxy`` export):

    python3 dev/dvr_v2_fixtures.py --proxy DIR --out dvr/tests/fixtures/dvr-2c1

Nothing is sent anywhere and the encoder is the CPU one.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

W = 1 << 33
ANCHOR = datetime(2026, 1, 1, tzinfo=timezone.utc)
CASES = [
    # name, first original PTS (unwrapped), reference (timeline anchor PTS),
    # fps, seconds, gop, policy
    ("wrap", W - 90000, W - 90000, 25, 6, 50, "source"),
    ("restart_after_wrap", W + 90000, W - 90000, 25, 6, 50, "source"),
    ("restart", 990000, 900000, 25, 6, 50, "source"),
    ("half100", 900000, 900000, 24, 11, 100, "half"),
    ("half96", 900000, 900000, 24, 11, 96, "half"),
    ("half90", 900000, 900000, 24, 11, 90, "half"),
]


def make_original(start, fps, seconds):
    return subprocess.check_output(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
            f"testsrc2=s=256x144:r={fps}:d={seconds}", "-an", "-c:v", "libx264",
            "-threads", "2", "-g", str(fps), "-bf", "0", "-sc_threshold", "0",
            "-output_ts_offset", f"{start / 90000:.6f}", "-muxdelay", "0",
            "-mpegts_copyts", "1", "-f", "mpegts", "pipe:1",
        ]
    )  # fmt: skip


def build(proxy_root: Path, out: Path):
    sys.path.insert(0, str(proxy_root))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from dvr.proxy_store import video_units
    from dvr.timebase import lift_stream
    from proxy.branch import Branch, Profile
    from proxy.timeline import Epoch

    fixtures = {"contract": "2.0", "proxy": "e1de25d", "cases": []}
    for name, start, reference, fps, seconds, gop, policy in CASES:
        data = make_original(start, fps, seconds)
        units, keyframe = video_units(data)
        assert keyframe
        original = [p for p, _ in lift_stream(units, start)]
        assert original[0] == start, (name, original[0], start)
        (out / "original").mkdir(parents=True, exist_ok=True)
        # The three 24 fps cases share one input; it is stored once.
        stem = "half" if name.startswith("half") else name
        (out / "original" / f"{stem}.ts").write_bytes(data)
        with TemporaryDirectory() as root:
            epoch = Epoch(name, ANCHOR, 0, reference, 0, f"{fps}/1")
            profile = Profile(height=144, kbps=300, backend="cpu", gop=gop, fps=policy)
            branch = Branch(Path(root), epoch, profile, record=True)
            for i in range(0, len(data), 32712):
                if not branch.offer(data[i : i + 32712]):
                    break
            branch.finish()
            segments, previous = [], None
            for meta_path in sorted(branch.directory.glob("*.json")):
                meta = json.loads(meta_path.read_text())
                ts = meta_path.with_suffix(".ts").read_bytes()
                proxy_units, _ = video_units(ts)
                reference_pts = previous if previous is not None else meta["frames"][0][2]
                proxy = sorted(p for p, _ in lift_stream(proxy_units, reference_pts))
                previous = proxy[-1]
                indexes = [f[0] for f in meta["frames"]]
                frames = [[i, original[i], p] for i, p in zip(indexes, proxy)]
                span_original = meta["original_ticks"][1] - meta["original_ticks"][0]
                span_proxy = meta["proxy_ticks"][1] - meta["proxy_ticks"][0]
                target = out / "proxy" / name
                target.mkdir(parents=True, exist_ok=True)
                (target / f"{meta['sequence']:09d}.ts").write_bytes(ts)
                segments.append(
                    {
                        "sequence": meta["sequence"],
                        "ts": f"proxy/{name}/{meta['sequence']:09d}.ts",
                        "ts_sha256": hashlib.sha256(ts).hexdigest(),
                        "frame_step": meta["frame_step"],
                        "tracks": meta["tracks"],
                        "frames": frames,
                        "original_ticks": [frames[0][1], frames[0][1] + span_original],
                        "proxy_ticks": [frames[0][2], frames[0][2] + span_proxy],
                    }
                )
        fixtures["cases"].append(
            {
                "name": name,
                "original": f"original/{stem}.ts",
                "original_sha256": hashlib.sha256(data).hexdigest(),
                "fps": f"{fps}/1",
                "policy": policy,
                "gop": gop,
                "backend": "cpu",
                "start_original_pts": start,
                "reference_pts": reference,
                "original_frames": len(original),
                "segments": segments,
            }
        )
    (out / "fixtures.json").write_text(json.dumps(fixtures, indent=1) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--proxy", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    arguments = parser.parse_args()
    build(arguments.proxy, arguments.out)
