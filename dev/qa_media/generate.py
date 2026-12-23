"""Encode short, offline QA sources from the versioned fixture specification."""
import subprocess

from dev.soak.media import CLOCK


def encode(path, source):
    video = source["video"]
    filters = ["drawbox=x=0:y=0:w=256:h=56:color=black:t=fill"]
    # Little-endian binary slot and presentation ordinal, on separate rows.
    for bit in range(4):
        if source["slot"] & (1 << bit):
            filters.append(f"drawbox=x={8+24*bit}:y=8:w=16:h=16:color=white:t=fill")
    for bit in range(5):
        filters.append(
            f"drawbox=x={8+24*bit}:y=32:w=16:h=16:color=white:t=fill:"
            f"enable='mod(floor(n/{1 << bit}),2)'"
        )
    args = [
        "ffmpeg", "-nostdin", "-v", "error", "-n", "-filter_threads", "1",
        "-f", "lavfi", "-i",
        f"testsrc2=s={video['width']}x{video['height']}:r={video['fps']}:d=1.28",
    ]
    for track in source["audio"]:
        args += ["-f", "lavfi", "-i",
                 f"sine=frequency={track['tone_hz']}:sample_rate=48000:duration=1.28"]
    args += [
        "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0",
        "-vf", ",".join(filters), "-c:v", "libx264", "-threads", "1",
        "-preset", "ultrafast", "-g", "25", "-bf", "0", "-sc_threshold", "0",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-threads:a", "1",
        "-output_ts_offset", str(video["pts"][0] / CLOCK),
        "-muxdelay", "0", "-mpegts_copyts", "1", "-f", "mpegts", str(path),
    ]
    subprocess.run(args, check=True, timeout=30)
