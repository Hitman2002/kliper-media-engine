#!/usr/bin/env python3
"""Stop/restart only local kliper-engine-dev MediaMTX while input stays active."""
import json
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HEALTH = Path('/tmp/kliper-engine-dev/output/health.json')


def run(*args, check=True):
    return subprocess.run(args, check=check, text=True, capture_output=True)


def health():
    return json.loads(HEALTH.read_text())


def until(predicate, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = health()
        if predicate(value):
            return value
        time.sleep(.3)
    raise RuntimeError('timed out waiting for local gateway state')


def action(name):
    run('bash', str(ROOT / 'kliper-dev.sh'), name)


if __name__ == '__main__':
    if run('docker', 'context', 'show').stdout.strip() != 'default':
        raise SystemExit('local Docker context required')
    if run('docker', 'info', '--format', '{{.Name}}').stdout.strip() != 'docker-desktop':
        raise SystemExit('local Docker Desktop required')
    sender = subprocess.Popen(['bash', str(ROOT / 'kliper-dev.sh'), 'send', '8', '100'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    stopped = False
    try:
        before = until(lambda h: h['state'] == 'Connected' and h['signal_present'], 20)
        time.sleep(5)
        before = health()
        action('stop-mediamtx')
        stopped = True
        during = until(lambda h: h['state'] == 'Connected' and
                       h['sinks']['file']['written_bytes'] > before['sinks']['file']['written_bytes']
                       + 2_000_000 and h['sinks']['media']['errors'] > before['sinks']['media']['errors'], 20)
        print(json.dumps({'phase': 'mediamtx_stopped', 'gateway_state': during['state'],
                          'file_progress_bytes': during['sinks']['file']['written_bytes'] -
                                                 before['sinks']['file']['written_bytes'],
                          'media_errors': during['sinks']['media']['errors'],
                          'media_queue_bytes': during['sinks']['media']['queue_occupancy_bytes']}), flush=True)
        action('start-mediamtx')
        stopped = False
        after = until(lambda h: h['sinks']['media']['connected'] and
                      h['sinks']['media']['sent_bytes'] > during['sinks']['media']['sent_bytes']
                      and h['state'] == 'Connected', 25)
        print(json.dumps({'phase': 'mediamtx_restarted',
                          'media_reconnects': after['sinks']['media']['reconnects'],
                          'media_dropped_bytes': after['sinks']['media']['dropped_bytes'],
                          'media_sent_progress': after['sinks']['media']['sent_bytes'] -
                                                 during['sinks']['media']['sent_bytes'],
                          'continuity_ok': after['continuity_ok']}), flush=True)
        sample = run('python3', str(ROOT / 'probe_hls.py'), check=False)
        if sample.returncode:
            raise AssertionError(f'HLS recovery probe failed: {sample.stderr[-500:] or sample.stdout[-500:]}')
        print(sample.stdout, end='', flush=True)
    finally:
        if stopped:
            action('start-mediamtx')
        try:
            _, err = sender.communicate(timeout=90)
        except subprocess.TimeoutExpired:
            sender.terminate()
            _, err = sender.communicate(timeout=5)
        if sender.returncode != 0:
            raise RuntimeError(f'local sender failed: {err[-500:]}')
