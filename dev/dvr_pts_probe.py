#!/usr/bin/env python3
"""Does MediaMTX keep the PTS of the video it forwards? Loopback ports only.

Publishes a synthetic stream that starts at PTS 1000 s, reads it back over SRT
with two readers joining at different times, and compares the PTS of identical
decoded frames. Needs ffmpeg and Docker.
"""

import json
from pathlib import Path
import subprocess
import tempfile
import time

IMAGE = "bluenviron/mediamtx:1.21.2@sha256:c7540465f868a02652118bea5a0daab12a29ac0f6cb8485abd535939ecddf886"
NAME = "kliper-dvr-lab-pts"
URL = "srt://127.0.0.1:18895?streamid={}"
COPY = ["-map", "0", "-c", "copy", "-copyts", "-muxdelay", "0", "-muxpreload", "0"]
FFMPEG = ["ffmpeg", "-nostdin", "-loglevel", "quiet", "-y"]
CONFIG = """authInternalUsers:
  - user: any
    permissions: [{action: publish}, {action: read}]
api: no
rtsp: no
rtmp: no
hls: no
webrtc: no
moq: no
srt: yes
paths:
  p: {source: publisher}
"""


def frames(path):
    """{frame hash: PTS in 90 kHz} of every decodable video frame."""
    output = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "quiet", "-copyts", "-i", str(path),
         "-map", "0:v", "-fps_mode", "passthrough", "-enc_time_base", "1:90000",
         "-f", "framemd5", "-"],
        capture_output=True, text=True, timeout=60,
    ).stdout  # fmt: skip
    rows = (line.split(",") for line in output.splitlines() if line[:1] != "#")
    return {row[-1].strip(): int(row[2]) for row in rows}


def main():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "mtx.yml").write_text(CONFIG)
        source = base / "in.ts"
        subprocess.run(
            [*FFMPEG, "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25",
             "-t", "20", "-c:v", "libx264", "-preset", "ultrafast", "-g", "25",
             "-bf", "0", "-output_ts_offset", "1000", "-f", "mpegts", str(source)],
            check=True, timeout=60,
        )  # fmt: skip
        subprocess.run(
            ["docker", "run", "-d", "--rm", "--name", NAME,
             "-p", "127.0.0.1:18895:8890/udp",
             "-v", f"{base / 'mtx.yml'}:/mediamtx.yml:ro", IMAGE, "/mediamtx.yml"],
            check=True, capture_output=True, timeout=60,
        )  # fmt: skip
        processes = []
        try:
            time.sleep(2)
            processes.append(
                subprocess.Popen(
                    [*FFMPEG, "-re", "-i", str(source), *COPY, "-f", "mpegts",
                     URL.format("publish:p") + "&pkt_size=1316"]
                )
            )  # fmt: skip
            outputs = []
            for number, delay in enumerate((3, 6)):
                time.sleep(delay)
                outputs.append(base / f"reader{number}.ts")
                processes.append(
                    subprocess.Popen(
                        [*FFMPEG, "-copyts", "-i", URL.format("read:p"), *COPY,
                         "-f", "mpegts", str(outputs[-1])]
                    )
                )  # fmt: skip
            processes[0].wait(timeout=60)
            time.sleep(3)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)
            subprocess.run(["docker", "stop", NAME], capture_output=True, timeout=30)
        sent = frames(source)
        result = {"source_first_pts": min(sent.values()), "readers": []}
        for output in outputs:
            got = frames(output)
            common = set(got) & set(sent)
            result["readers"].append(
                {
                    "frames_compared": len(common),
                    "first_pts": min(got.values()),
                    "pts_offsets_ticks": sorted({got[h] - sent[h] for h in common}),
                }
            )
        print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
