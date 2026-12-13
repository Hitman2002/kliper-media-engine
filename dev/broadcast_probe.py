#!/usr/bin/env python3
"""Measure a local Kliper sender → gateway → MediaMTX → HLS run."""
import base64
from http.cookiejar import CookieJar
import json
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import HTTPCookieProcessor, Request, build_opener

ROOT = Path(__file__).resolve().parent
STATE = Path('/tmp/kliper-engine-dev')
HEALTH = STATE / 'output/health.json'
URL = 'http://127.0.0.1:18889/pilot/index.m3u8'


def run(*args, check=True):
    return subprocess.run(args, capture_output=True, text=True, check=check)


def health():
    return json.loads(HEALTH.read_text())


def cgroup(container):
    cpu = run('docker', 'exec', container, 'cat',
              '/sys/fs/cgroup/cpu.stat').stdout
    memory = run('docker', 'exec', container, 'cat',
                 '/sys/fs/cgroup/memory.peak').stdout
    usage = int(next(line.split()[1] for line in cpu.splitlines() if line.startswith('usage_usec ')))
    return usage, int(memory.strip())


def mediamtx_stats():
    data = json.loads(run('docker', 'stats', '--no-stream', '--format', '{{json .}}',
                          'kliper-engine-dev-mediamtx-1').stdout)
    cpu = float(data['CPUPerc'].rstrip('%')) / 100
    value = data['MemUsage'].split('/')[0].strip()
    number, unit = value[:-3], value[-3:]
    scale = {'KiB': 1 / 1024, 'MiB': 1, 'GiB': 1024}
    return cpu, float(number) * scale[unit]


def playlist(auth, media_url, opener):
    def fetch(url):
        with opener.open(Request(url, headers={'Authorization': auth}), timeout=8) as response:
            return response.read(2_000_000).decode()
    if media_url is None:
        master = fetch(URL)
        media_name = next(line.strip() for line in master.splitlines()
                          if line.strip() and not line.startswith('#'))
        media_url = urljoin(URL, media_name)
    body = fetch(media_url)
    sequence = next(int(line.split(':', 1)[1]) for line in body.splitlines()
                    if line.startswith('#EXT-X-MEDIA-SEQUENCE:'))
    segments = [line.strip() for line in body.splitlines()
                if line.strip() and not line.startswith('#')]
    durations = [float(line.split(':', 1)[1].split(',')[0]) for line in body.splitlines()
                 if line.startswith('#EXTINF:')]
    if not segments or len(segments) != len(durations) or any(d <= 0 for d in durations):
        raise ValueError('incomplete HLS playlist')
    return media_url, sequence, len(segments), sum(durations)


def main(profile, duration):
    if run('docker', 'context', 'show').stdout.strip() != 'default':
        raise SystemExit('local Docker context required')
    if run('docker', 'info', '--format', '{{.Name}}').stdout.strip() != 'docker-desktop':
        raise SystemExit('local Docker Desktop required')
    password = (STATE / 'secrets/read_password').read_text().strip()
    auth = 'Basic ' + base64.b64encode(f'preview_read:{password}'.encode()).decode()
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    before = health()
    cpu_before, mem_before = cgroup('kliper-engine-dev-gateway-1')
    media_cpu_samples = []
    media_mem_peak = 0.0
    sender = subprocess.Popen(['bash', str(ROOT / 'kliper-dev.sh'), 'send', profile, str(duration)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    started = time.monotonic()
    mem_peak = mem_before
    samples = []
    errors = []
    playlist_gaps = 0
    hls_decoded = False
    media_url = None
    bitrate_samples = []
    previous_bytes = before['received_bytes']
    previous_sample_time = started
    try:
        while sender.poll() is None:
            elapsed = time.monotonic() - started
            current = health()
            now_sample = time.monotonic()
            if current['received_bytes'] > previous_bytes and now_sample > previous_sample_time:
                bitrate_samples.append((current['received_bytes'] - previous_bytes) * 8 /
                                       (now_sample - previous_sample_time) / 1e6)
            previous_bytes = current['received_bytes']
            previous_sample_time = now_sample
            if current['state'] == 'Connected' and current['signal_present']:
                try:
                    media_url, seq, segments, window = playlist(auth, media_url, opener)
                    if samples and seq > samples[-1]['sequence'] + samples[-1]['segments']:
                        playlist_gaps += seq - (samples[-1]['sequence'] + samples[-1]['segments'])
                    samples.append({'second': round(elapsed, 1), 'sequence': seq,
                                    'segments': segments, 'window_seconds': round(window, 3)})
                except (HTTPError, URLError, OSError, ValueError, StopIteration) as exc:
                    errors.append(f'{round(elapsed, 1)}s: {type(exc).__name__}')
                if not hls_decoded and elapsed >= min(20, duration / 3):
                    decoded = run('python3', str(ROOT / 'probe_hls.py'), check=False)
                    if decoded.returncode:
                        errors.append('sample HLS decode failed: ' + decoded.stderr[-200:])
                    else:
                        hls_decoded = True
            media_cpu, media_mem = mediamtx_stats()
            media_cpu_samples.append(media_cpu)
            media_mem_peak = max(media_mem_peak, media_mem)
            time.sleep(5)
        _, stderr = sender.communicate(timeout=5)
        elapsed = time.monotonic() - started
        time.sleep(2)
        after = health()
        cpu_after, mem_peak = cgroup('kliper-engine-dev-gateway-1')
    finally:
        if sender.poll() is None:
            sender.terminate()
            sender.wait(timeout=5)
    received = after['received_bytes'] - before['received_bytes']
    written = after['sinks']['file']['written_bytes'] - before['sinks']['file']['written_bytes']
    sent = after['sinks']['media']['sent_bytes'] - before['sinks']['media']['sent_bytes']
    sequences = [sample['sequence'] for sample in samples]
    monotonic = all(b >= a for a, b in zip(sequences, sequences[1:]))
    result = {
        'profile': profile, 'requested_seconds': duration, 'elapsed_seconds': round(elapsed, 2),
        'sender_exit': sender.returncode, 'sender_error_tail': stderr[-200:] if sender.returncode else '',
        'measured_ingest_mbps': round(received * 8 / elapsed / 1e6, 3),
        'sampled_5s_ingest_mbps_min': round(min(bitrate_samples), 3) if bitrate_samples else None,
        'sampled_5s_ingest_mbps_max': round(max(bitrate_samples), 3) if bitrate_samples else None,
        'received_bytes': received, 'file_written_bytes': written, 'media_sent_bytes': sent,
        'file_dropped_delta': after['sinks']['file']['dropped_bytes'] - before['sinks']['file']['dropped_bytes'],
        'media_dropped_delta': after['sinks']['media']['dropped_bytes'] - before['sinks']['media']['dropped_bytes'],
        'file_queue_high_water_bytes': after['queue_high_water_bytes'],
        'media_queue_high_water_bytes': after['sinks']['media']['queue_high_water_bytes'],
        'gateway_cpu_cores': round((cpu_after - cpu_before) / 1e6 / elapsed, 4),
        'gateway_memory_peak_mib': round(mem_peak / 1048576, 2),
        'mediamtx_cpu_cores_sample_mean': round(sum(media_cpu_samples) / len(media_cpu_samples), 4)
                                          if media_cpu_samples else None,
        'mediamtx_memory_max_sample_mib': round(media_mem_peak, 2),
        'hls_decoded_sample': hls_decoded, 'playlist_samples': len(samples),
        'playlist_sequence_monotonic': monotonic, 'playlist_segment_gaps': playlist_gaps,
        'playlist_errors': errors[:20],
        'last_transport': after.get('srt_transport'),
    }
    print(json.dumps(result, indent=2))
    if sender.returncode or not hls_decoded or not monotonic or playlist_gaps or not samples or \
            result['file_dropped_delta'] or result['media_dropped_delta'] or \
            received != written or received != sent:
        raise SystemExit(1)


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] not in ('8', '15', 'vbr'):
        raise SystemExit('usage: broadcast_probe.py {8|15|vbr} seconds')
    main(sys.argv[1], int(sys.argv[2]))
