#!/usr/bin/env python3
"""Measure local sender-launch to first complete HLS segment (startup latency)."""
import base64
from http.cookiejar import CookieJar
import json
import subprocess
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import HTTPCookieProcessor, Request, build_opener

ROOT = Path(__file__).resolve().parent
STATE = Path('/tmp/kliper-engine-dev')
URL = 'http://127.0.0.1:18889/pilot/index.m3u8'


def last_video_pts_seconds(segment):
    values = []
    for offset in range(0, len(segment) - 187, 188):
        packet = segment[offset:offset + 188]
        if packet[0] != 0x47 or not packet[1] & 0x40:
            continue
        control = (packet[3] >> 4) & 3
        if control not in (1, 3):
            continue
        pos = 4
        if control == 3:
            pos += 1 + packet[4]
        payload = packet[pos:]
        if len(payload) < 14 or payload[:3] != b'\x00\x00\x01' or \
                not 0xe0 <= payload[3] <= 0xef or not payload[7] & 0x80:
            continue
        pts = payload[9:14]
        value = (((pts[0] >> 1) & 7) << 30) | \
                (((pts[1] << 8 | pts[2]) >> 1) << 15) | \
                ((pts[3] << 8 | pts[4]) >> 1)
        values.append(value / 90000)
    return max(values) if values else None


def docker(*args):
    return subprocess.run(('docker',) + args, capture_output=True, text=True, check=True).stdout.strip()


if __name__ == '__main__':
    if docker('context', 'show') != 'default' or \
            docker('info', '--format', '{{.Name}}') != 'docker-desktop':
        raise SystemExit('local Docker Desktop required')
    baseline_health = json.loads((STATE / 'output/health.json').read_text())
    baseline = baseline_health['received_bytes']
    baseline_media_sent = baseline_health['sinks']['media']['sent_bytes']
    baseline_reconnects = baseline_health['sinks']['media']['reconnects']
    password = (STATE / 'secrets/read_password').read_text().strip()
    authorization = 'Basic ' + base64.b64encode(f'preview_read:{password}'.encode()).decode()
    opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def fetch(url):
        with opener.open(Request(url, headers={'Authorization': authorization}), timeout=2) as response:
            return response.read(20_000_000)

    sender = subprocess.Popen(['bash', str(ROOT / 'kliper-dev.sh'), 'send', '8', '35'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    start = time.monotonic()
    first_ingest = None
    first_segment = None
    first_segment_pts = None
    live_edge_lag = None
    media_url = None
    segment_bytes = 0
    try:
        while time.monotonic() - start < 30 and sender.poll() is None:
            health = json.loads((STATE / 'output/health.json').read_text())
            if first_ingest is None and health['received_bytes'] > baseline:
                first_ingest = time.monotonic()
            if first_ingest is None or health['sinks']['media']['reconnects'] <= baseline_reconnects or \
                    health['sinks']['media']['sent_bytes'] < baseline_media_sent + 1_000_000:
                time.sleep(.1)
                continue
            try:
                if media_url is None:
                    master = fetch(URL).decode()
                    name = next(line.strip() for line in master.splitlines()
                                if line.strip() and not line.startswith('#'))
                    media_url = urljoin(URL, name)
                media = fetch(media_url).decode()
                name = next(line.strip() for line in media.splitlines()
                            if line.strip() and not line.startswith('#'))
                segment = fetch(urljoin(media_url, name))
                if len(segment) > 10000:
                    segment_bytes = len(segment)
                    first_segment_pts = last_video_pts_seconds(segment)
                    first_segment = time.monotonic()
                    break
            except (HTTPError, URLError, OSError, ValueError, StopIteration):
                pass
            time.sleep(.25)
        while first_segment and time.monotonic() - start < 27 and sender.poll() is None:
            time.sleep(.5)
        for _ in range(5):
            if not first_segment or sender.poll() is not None:
                break
            try:
                media = fetch(media_url).decode()
                names = [line.strip() for line in media.splitlines()
                         if line.strip() and not line.startswith('#')]
                latest = fetch(urljoin(media_url, names[-1]))
                latest_pts = last_video_pts_seconds(latest)
                if latest_pts is not None:
                    live_edge_lag = time.monotonic() - start - latest_pts
                    break
            except (HTTPError, URLError, OSError, ValueError, IndexError):
                time.sleep(.5)
        result = {
            'sender_to_first_ingest_seconds': round(first_ingest - start, 3) if first_ingest else None,
            'sender_to_first_complete_hls_segment_seconds': round(first_segment - start, 3)
                                                            if first_segment else None,
            'first_ingest_to_first_complete_hls_segment_seconds':
                round(first_segment - first_ingest, 3) if first_ingest and first_segment else None,
            'first_segment_bytes': segment_bytes,
            'first_segment_last_video_pts_seconds': round(first_segment_pts, 3)
                                                    if first_segment_pts is not None else None,
            'estimated_live_edge_lag_seconds': round(live_edge_lag, 3)
                                               if live_edge_lag is not None else None,
            'method': 'same-host monotonic clock; sender process launch to complete authenticated HLS segment download',
            'live_edge_method': 'elapsed sender wall time minus latest MPEG-TS video PTS in complete HLS segment',
            'excludes': 'player buffer and screen rendering; FFmpeg MPEG-TS initial PTS offset makes live-edge value approximate',
        }
        print(json.dumps(result, indent=2))
        if not first_segment or not first_ingest:
            raise SystemExit(1)
    finally:
        try:
            sender.communicate(timeout=45)
        except subprocess.TimeoutExpired:
            sender.terminate()
            sender.communicate(timeout=5)
