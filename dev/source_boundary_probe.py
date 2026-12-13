#!/usr/bin/env python3
"""Verify sequential local sources get distinct MediaMTX publish epochs."""
import json
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HEALTH = Path('/tmp/kliper-engine-dev/output/health.json')


def run(*args):
    return subprocess.run(args, capture_output=True, text=True)


if __name__ == '__main__':
    if run('docker', 'context', 'show').stdout.strip() != 'default' or \
            run('docker', 'info', '--format', '{{.Name}}').stdout.strip() != 'docker-desktop':
        raise SystemExit('local Docker Desktop required')
    before = json.loads(HEALTH.read_text())
    prior_logs = run('docker', 'logs', 'kliper-engine-dev-mediamtx-1')
    baseline = (prior_logs.stdout + prior_logs.stderr).count('muxer instance crashed')
    results = []
    for profile in ('8', '15'):
        sender = run('bash', str(ROOT / 'kliper-dev.sh'), 'send', profile, '20')
        if sender.returncode:
            raise SystemExit(f'local {profile} source failed: {sender.stderr[-200:]}')
        time.sleep(2)
        results.append({'profile': profile, 'source_exit': sender.returncode,
                        'state': json.loads(HEALTH.read_text())['state']})
    after = json.loads(HEALTH.read_text())
    current_logs = run('docker', 'logs', 'kliper-engine-dev-mediamtx-1')
    crashes = (current_logs.stdout + current_logs.stderr).count('muxer instance crashed') - baseline
    result = {'sources': results, 'connection_index_delta': after['srt_transport']['connection_index'] -
              before['srt_transport']['connection_index'],
              'media_reconnects_delta': after['sinks']['media']['reconnects'] -
              before['sinks']['media']['reconnects'],
              'new_hls_muxer_crashes': crashes,
              'media_dropped_delta': after['sinks']['media']['dropped_bytes'] -
              before['sinks']['media']['dropped_bytes']}
    print(json.dumps(result, indent=2))
    if result['connection_index_delta'] != 2 or result['media_reconnects_delta'] < 2 or crashes:
        raise SystemExit('source boundary isolation failed')
