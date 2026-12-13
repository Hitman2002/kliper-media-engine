#!/usr/bin/env python3
"""Reject an unauthenticated internal MediaMTX publish without real secrets in argv."""
import json
import subprocess


def run(*args):
    return subprocess.run(args, capture_output=True, text=True)


if __name__ == '__main__':
    if run('docker', 'context', 'show').stdout.strip() != 'default' or \
            run('docker', 'info', '--format', '{{.Name}}').stdout.strip() != 'docker-desktop':
        raise SystemExit('local Docker Desktop required')
    image = ('bluenviron/mediamtx:1.21.2-ffmpeg@sha256:'
             'c0feb4acc548d5f410d57d9046f62dfa355e2abc4098f5243de9e86430c77a95')
    before_logs = run('docker', 'logs', 'kliper-engine-dev-mediamtx-1')
    before_rejections = (before_logs.stdout + before_logs.stderr).count('failed to authenticate')
    result = run('docker', 'run', '--rm', '--network', 'kliper-engine-dev_dev',
                 '--cap-drop', 'ALL', '--cpus', '1', '--memory', '256m',
                 '--entrypoint', 'ffmpeg', image,
                 '-hide_banner', '-loglevel', 'error', '-re',
                 '-f', 'lavfi', '-i', 'testsrc2=size=160x120:rate=10',
                 '-t', '3', '-c:v', 'mpeg2video', '-f', 'mpegts',
                 'srt://mediamtx:8890?mode=caller&streamid=publish:pilot:gateway_publish:invalid')
    after_logs = run('docker', 'logs', 'kliper-engine-dev-mediamtx-1')
    new_rejections = (after_logs.stdout + after_logs.stderr).count('failed to authenticate') - before_rejections
    print(json.dumps({'unauthorized_publish_exit': result.returncode,
                      'mediamtx_auth_rejection_log_delta': new_rejections,
                      'rejected': result.returncode != 0 and new_rejections > 0}))
    if result.returncode == 0 or new_rejections <= 0:
        raise SystemExit('unauthorized publish unexpectedly succeeded')
