#!/usr/bin/env python3
"""Measure libsrt counters under sender-container-only 1% packet loss."""
import json
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HEALTH = Path('/tmp/kliper-engine-dev/output/health.json')


def run(*args):
    return subprocess.run(args, capture_output=True, text=True, check=True).stdout.strip()


if __name__ == '__main__':
    if run('docker', 'context', 'show') != 'default' or \
            run('docker', 'info', '--format', '{{.Name}}') != 'docker-desktop':
        raise SystemExit('local Docker Desktop required')
    before = json.loads(HEALTH.read_text())
    command = ['docker', 'run', '--rm', '--name', 'kliper-engine-dev-netem-sender',
               '--network', 'kliper-engine-dev_dev', '--cap-drop', 'ALL',
               '--cap-add', 'NET_ADMIN', '--cpus', '2', '--memory', '1g',
               '--memory-swap', '1g', '-v', f'{ROOT / "netem-send.sh"}:/netem-send.sh:ro',
               '--entrypoint', '/bin/sh', 'kliper-netem-sender:phase1a2', '/netem-send.sh']
    sender = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    peak_loss = 0
    peak_retrans = 0
    peak_unrecoverable = 0
    try:
        while sender.poll() is None:
            h = json.loads(HEALTH.read_text())
            t = h.get('srt_transport', {})
            peak_loss = max(peak_loss, t.get('connection_detected_loss_packets', 0))
            peak_retrans = max(peak_retrans, t.get('connection_retransmitted_packets', 0))
            peak_unrecoverable = max(peak_unrecoverable,
                                     t.get('connection_unrecoverable_drop_packets', 0))
            time.sleep(.3)
        stdout, stderr = sender.communicate(timeout=5)
        after = json.loads(HEALTH.read_text())
    finally:
        if sender.poll() is None:
            sender.terminate()
            sender.wait(timeout=5)
    result = {'sender_exit': sender.returncode, 'netem_applied': 'loss 1%' in stdout,
              'active_peak_detected_loss_packets': peak_loss,
              'active_peak_retransmitted_packets': peak_retrans,
              'active_peak_unrecoverable_drop_packets': peak_unrecoverable,
              'session_detected_loss_packets': after['srt_transport']['runtime_session_detected_loss_packets'],
              'file_drop_delta': after['sinks']['file']['dropped_bytes'] -
                                 before['sinks']['file']['dropped_bytes'],
              'media_drop_delta': after['sinks']['media']['dropped_bytes'] -
                                  before['sinks']['media']['dropped_bytes']}
    print(json.dumps(result, indent=2))
    if sender.returncode or not result['netem_applied'] or peak_loss <= 0 or \
            result['file_drop_delta'] or result['media_drop_delta']:
        raise SystemExit(f'R5 impairment regression failed: {stderr[-200:]}')
