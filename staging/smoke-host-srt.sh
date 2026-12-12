#!/usr/bin/env bash
# INFRA-2.1 one-shot host-loopback SRT path test, before removing host mapping.
set -euo pipefail
root=/srv/kliper-engine-staging
work=$(mktemp -d "$root/tmp/host-srt.XXXXXX")
sender=''
cleanup() {
  if [ -n "$sender" ]; then docker rm -f "$sender" >/dev/null 2>&1 || true; fi
  rm -f "$work/playlist.m3u8" "$work/probe.json"
  rmdir "$work"
}
trap cleanup EXIT
test -z "$(docker ps -aq --filter name=^/kliper-engine-staging-host-srt-probe$)"
ss -H -lun | awk '{print $4}' | grep -Eq '^127[.]0[.]0[.]1:11020$'
docker inspect -f '{{json .NetworkSettings.Ports}}' kliper-engine-staging-mediamtx-1 \
  | grep -F '127.0.0.1' | grep -F '11020' >/dev/null

sender=$(docker run -d --name kliper-engine-staging-host-srt-probe \
  --label kliper.role=smoke --network host --cpus 0.5 --memory 512m \
  --memory-swap 512m --pids-limit 128 --read-only --cap-drop ALL \
  --security-opt no-new-privileges --entrypoint ffmpeg \
  bluenviron/mediamtx:1.21.2-ffmpeg@sha256:c0feb4acc548d5f410d57d9046f62dfa355e2abc4098f5243de9e86430c77a95 \
  -hide_banner -loglevel error -nostdin -filter_threads 1 -filter_complex_threads 1 -re \
  -f lavfi -i testsrc2=size=320x180:rate=15 \
  -f lavfi -i sine=frequency=880:sample_rate=44100 \
  -t 24 -c:v libx264 -threads:v 1 -preset ultrafast -g 30 -keyint_min 30 -sc_threshold 0 -b:v 350k \
  -c:a aac -b:a 48k -f mpegts \
  'srt://127.0.0.1:11020?streamid=publish:pilot&pkt_size=1316')

ready=0
for _ in $(seq 1 16); do
  if curl --noproxy '*' -fLsS --max-time 3 http://127.0.0.1:18888/pilot/index.m3u8 \
      >"$work/playlist.m3u8" 2>/dev/null && grep -q '#EXTM3U' "$work/playlist.m3u8"; then
    ready=1
    break
  fi
  sleep 1
done
test "$ready" -eq 1 || { docker logs "$sender" >&2 || true; echo 'No HLS playlist' >&2; exit 1; }
timeout 12s ffprobe -v error -read_intervals '%+5' \
  -show_entries stream=index,codec_type -show_entries packet=stream_index,pts_time \
  -of json 'http://127.0.0.1:18888/pilot/index.m3u8?cookieCheck=1' >"$work/probe.json"
python3 - "$work/probe.json" <<'PY'
import json
import sys
data = json.load(open(sys.argv[1], encoding='utf-8'))
streams = {s['index']: s['codec_type'] for s in data['streams']}
assert {'video', 'audio'} <= set(streams.values()), streams
video = [float(p['pts_time']) for p in data['packets']
         if streams.get(p['stream_index']) == 'video' and 'pts_time' in p]
assert video and max(video) - min(video) >= 1.0, video
print(f'Host SRT video+audio verified; media timeline {max(video)-min(video):.3f}s.')
PY
status=$(timeout 34s docker wait "$sender")
test "$status" = 0 || { docker logs "$sender" >&2 || true; exit 1; }
