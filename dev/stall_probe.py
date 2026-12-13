#!/usr/bin/env python3
"""Local-only sink stall probe. Stops only children of kliper-engine-dev-gateway-1."""
import json
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HEALTH = Path('/tmp/kliper-engine-dev/output/health.json')
CONTAINER = 'kliper-engine-dev-gateway-1'


def run(*args, check=True):
    return subprocess.run(args, check=check, text=True, capture_output=True)


def health():
    return json.loads(HEALTH.read_text())


def wait_for(predicate, timeout):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = health()
        if predicate(value):
            return value
        time.sleep(.25)
    raise RuntimeError('health condition timed out')


def child_pids():
    result = run('docker', 'exec', CONTAINER, 'cat', '/proc/1/task/1/children')
    pids = sorted(int(pid) for pid in result.stdout.split())
    if len(pids) != 2:
        raise RuntimeError(f'expected exactly two Kliper sink children, got {len(pids)}')
    return pids


def signal(pid, name):
    run('docker', 'exec', CONTAINER, 'sh', '-c', f'kill -{name} {pid}')


def probe(index, sink_name, required):
    sender = subprocess.Popen(['bash', str(ROOT / 'kliper-dev.sh'), 'send', '8', '30'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    pid = None
    try:
        wait_for(lambda h: h['state'] == 'Connected' and h['signal_present'], 20)
        pid = child_pids()[index]
        signal(pid, 'STOP')
        start = time.monotonic()
        stalled = wait_for(lambda h: h['sinks'][sink_name]['stalled'], 9)
        elapsed = time.monotonic() - start
        if elapsed > 5:
            raise AssertionError(f'{sink_name} stall detected after {elapsed:.2f}s')
        code = run('docker', 'exec', CONTAINER, '/usr/local/bin/kliper-gateway',
                   '--check-health', '/output/health.json', check=False).returncode
        if required and (code == 0 or stalled['overall_ready']):
            raise AssertionError('required stalled sink remained ready')
        if not required and (code != 0 or not stalled['overall_ready']):
            raise AssertionError('optional stalled sink blocked healthy media sink')
        time.sleep(max(0, 10 - (time.monotonic() - start)))
        ten_seconds = health()
        other = 'file' if sink_name == 'media' else 'media'
        metric = 'written_bytes' if other == 'file' else 'sent_bytes'
        if ten_seconds['sinks'][other][metric] <= stalled['sinks'][other][metric]:
            raise AssertionError(f'{other} made no progress during {sink_name} stall')
        print(json.dumps({'sink': sink_name, 'stall_detected_seconds': round(elapsed, 2),
                          'check_health_exit': code, 'overall_ready': stalled['overall_ready'],
                          'file_dropped': stalled['sinks']['file']['dropped_bytes'],
                          'media_dropped': stalled['sinks']['media']['dropped_bytes'],
                          'other_sink_progress_bytes': ten_seconds['sinks'][other][metric] -
                                                       stalled['sinks'][other][metric]}))
    finally:
        if pid is not None:
            signal(pid, 'CONT')
        try:
            _, err = sender.communicate(timeout=45)
        except subprocess.TimeoutExpired:
            sender.terminate()
            _, err = sender.communicate(timeout=5)
        if sender.returncode != 0:
            raise RuntimeError(f'local sender failed: {err[-500:]}')


if __name__ == '__main__':
    if run('docker', 'context', 'show').stdout.strip() != 'default':
        raise SystemExit('local default Docker context required')
    if run('docker', 'info', '--format', '{{.Name}}').stdout.strip() != 'docker-desktop':
        raise SystemExit('local Docker Desktop required')
    probe(0, 'file', False)
    probe(1, 'media', True)
