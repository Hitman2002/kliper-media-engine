#!/usr/bin/env python3
"""Fetch one authenticated local HLS segment without exposing credentials in argv."""
import base64
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

from local_docker import DOCKER, require_local

require_local()
root = Path(os.environ.get("KLIPER_DEV_ROOT", "/tmp/kliper-engine-dev"))
port = int(os.environ.get("KLIPER_DEV_HLS_PORT", "18889"))
base = f"http://127.0.0.1:{port}/pilot/"
read_password = (root / "secrets" / "read_password").read_text(encoding="ascii").strip()
authorization = "Basic " + base64.b64encode(f"preview_read:{read_password}".encode()).decode()


def fetch(url: str) -> bytes:
    if urlparse(url).hostname != "127.0.0.1":
        raise ValueError("non-loopback HLS URL rejected")
    request = Request(url, headers={"Authorization": authorization})
    with urlopen(request, timeout=12) as response:
        return response.read(20_000_000)


def next_uri(playlist: bytes, current: str, oldest: bool = False) -> str:
    lines = [line.strip() for line in playlist.decode("utf-8").splitlines()]
    items = [line for line in lines if line and not line.startswith("#")]
    if not items:
        raise ValueError("HLS playlist has no media URI")
    result = urljoin(current, items[0] if oldest else items[-1])
    if urlparse(result).hostname != "127.0.0.1":
        raise ValueError("remote HLS URI rejected")
    return result


segment = b""
for _ in range(20):
    try:
        master_url = urljoin(base, "index.m3u8")
        master = fetch(master_url)
        assert master.startswith(b"#EXTM3U")
        media_url = next_uri(master, master_url)
        media = fetch(media_url)
        assert media.startswith(b"#EXTM3U")
        segment = fetch(next_uri(media, media_url, oldest=True))
        if len(segment) > 10_000:
            break
    except (HTTPError, URLError, TimeoutError, AssertionError, ValueError):
        pass
    time.sleep(1)
if len(segment) <= 10_000:
    raise SystemExit("no authenticated HLS segment")
sample = root / "output" / "hls-sample.ts"
sample.write_bytes(segment)
media_image = "bluenviron/mediamtx:1.21.2-ffmpeg@sha256:c0feb4acc548d5f410d57d9046f62dfa355e2abc4098f5243de9e86430c77a95"
probe = subprocess.run([*DOCKER, "run", "--rm", "-v", f"{root / 'output'}:/media:ro",
                        "--entrypoint", "ffprobe", media_image, "-v", "error",
                        "-show_entries", "stream=codec_type", "-show_entries", "format=duration",
                        "-of", "json", "/media/hls-sample.ts"], capture_output=True, text=True, timeout=20)
if probe.returncode:
    raise SystemExit("ffprobe could not inspect HLS segment")
details = json.loads(probe.stdout)
types = {stream["codec_type"] for stream in details["streams"]}
duration = float(details["format"]["duration"])
if not {"video", "audio"}.issubset(types) or duration < 1:
    raise SystemExit("HLS segment lacks video/audio or duration")
decode = subprocess.run([*DOCKER, "run", "--rm", "-v", f"{root / 'output'}:/media:ro",
                         "--entrypoint", "ffmpeg", media_image, "-v", "error", "-xerror",
                         "-i", "/media/hls-sample.ts", "-f", "null", "-"],
                        capture_output=True, text=True, timeout=40)
if decode.returncode:
    raise SystemExit("HLS segment did not decode cleanly")
page = fetch(base)
page_ok = b"<html" in page.lower() and b"video" in page.lower()
if not page_ok:
    raise SystemExit("built-in local HLS preview page unavailable")
try:
    with urlopen(Request(urljoin(base, "index.m3u8")), timeout=4) as response:
        unauthorized = str(response.status)
except HTTPError as error:
    unauthorized = str(error.code)
print(json.dumps({"playlist": True, "segment_bytes": len(segment), "codecs": sorted(types),
                  "duration_seconds": round(duration, 3), "decode_ok": True,
                  "preview_page_html": page_ok, "anonymous_read_status": unauthorized}))
