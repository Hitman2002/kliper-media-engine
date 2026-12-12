"""Loopback-only SRT transport probe using FFmpeg; no external inputs."""

from __future__ import annotations

import os
import json
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode


def available() -> bool:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        return False
    probe = subprocess.run(
        ["ffmpeg", "-hide_banner", "-h", "protocol=srt"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    return probe.returncode == 0 and "libsrt AVOptions" in probe.stdout


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _url(port: int, mode: str, stream_id: str | None = None) -> str:
    params: dict[str, str | int] = {"mode": mode, "latency": 120000}
    if mode == "listener":
        params["listen_timeout"] = 8000000
    else:
        params["connect_timeout"] = 5000
        if stream_id is not None:
            params["streamid"] = stream_id
    return f"srt://127.0.0.1:{port}?{urlencode(params)}"


def run_case(engine_mode: str, stream_id: str | None) -> dict[str, object]:
    """Receive synthetic MPEG-TS with either Engine Caller or Listener.

    `stream_id` belongs to the Caller, independent of media direction.
    """
    if engine_mode not in {"caller", "listener"}:
        raise ValueError("engine_mode must be caller or listener")
    if stream_id is not None and not (1 <= len(stream_id) <= 512):
        raise ValueError("stream_id length must be 1..512")
    port = int(os.environ.get("KLIPER_POC_PORT", "0")) or _free_udp_port()
    sender_mode = "listener" if engine_mode == "caller" else "caller"
    sender_url = _url(port, sender_mode, stream_id if sender_mode == "caller" else None)
    receiver_url = _url(port, engine_mode, stream_id if engine_mode == "caller" else None)
    with tempfile.TemporaryDirectory(prefix="kliper-srt-") as temp_dir:
        output = Path(temp_dir) / "received.ts"
        sender = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-re", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=15",
            "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=44100",
            "-t", "2.5", "-c:v", "mpeg2video", "-b:v", "400k",
            "-c:a", "mp2", "-b:a", "64k", "-f", "mpegts", sender_url,
        ]
        receiver = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-i", receiver_url, "-map", "0", "-c", "copy", "-f", "mpegts", str(output),
        ]
        listener_cmd = receiver if engine_mode == "listener" else sender
        caller_cmd = sender if engine_mode == "listener" else receiver
        listener = subprocess.Popen(listener_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        caller = None
        try:
            time.sleep(0.6)
            caller = subprocess.Popen(caller_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            # Sender exits after the generated signal. Receiver may wait for a new packet.
            sender_proc = caller if engine_mode == "listener" else listener
            sender_proc.wait(timeout=18)
            if sender_proc.returncode != 0:
                raise AssertionError(f"sender failed: {sender_proc.stderr.read().decode(errors='replace')}")
            time.sleep(0.5)
            if not output.exists() or output.stat().st_size < 188 * 10:
                receiver_proc = listener if engine_mode == "listener" else caller
                detail = receiver_proc.stderr.read().decode(errors="replace") if receiver_proc.poll() is not None else ""
                raise AssertionError(f"no MPEG-TS received; {detail}")
            meta = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                 "-of", "json", str(output)],
                capture_output=True, text=True, timeout=10, check=True,
            )
            streams = {stream["codec_type"] for stream in json.loads(meta.stdout)["streams"]}
            if not {"video", "audio"}.issubset(streams):
                raise AssertionError(f"missing streams: {streams}")
            return {"mode": engine_mode, "with_stream_id": stream_id is not None,
                    "bytes": output.stat().st_size, "streams": sorted(streams)}
        finally:
            for proc in (caller, listener):
                if proc is not None and proc.poll() is None:
                    proc.terminate()
            for proc in (caller, listener):
                if proc is not None:
                    try:
                        proc.communicate(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.communicate(timeout=3)


if __name__ == "__main__":
    if not available():
        raise SystemExit("FFmpeg/ffprobe with libsrt required")
    for mode in ("listener", "caller"):
        for sid in (None, "phase0-test"):
            print(run_case(mode, sid))
