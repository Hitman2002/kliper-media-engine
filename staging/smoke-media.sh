#!/usr/bin/env bash
# Small synthetic SRT -> MediaMTX -> HLS probe on the target host.
set -euo pipefail
root=/srv/kliper-engine-staging
work=$(mktemp -d "$root/tmp/media-smoke.XXXXXX")
sender=''
cleanup() {
  if [ -n "$sender" ]; then
    docker rm -f "$sender" >/dev/null 2>&1 || true
  fi
  rm -f "$work/playlist.m3u8" "$work/streams.json"
  rmdir "$work"
}
trap cleanup EXIT

test -z "$(docker ps -aq --filter name=^/kliper-engine-staging-srt-sender$)"
sender=$(docker run -d --name kliper-engine-staging-srt-sender \
  --label com.docker.compose.project=kliper-engine-staging \
  --network kliper-engine-staging_media --cpus 0.5 --memory 512m \
  --pids-limit 64 --read-only --cap-drop ALL --entrypoint ffmpeg \
  bluenviron/mediamtx:1.21.2-ffmpeg@sha256:c0feb4acc548d5f410d57d9046f62dfa355e2abc4098f5243de9e86430c77a95 \
  -hide_banner -loglevel error -nostdin -re \
  -f lavfi -i testsrc2=size=320x180:rate=15 \
  -f lavfi -i sine=frequency=880:sample_rate=44100 \
  -t 24 -c:v libx264 -preset ultrafast -g 30 -keyint_min 30 -sc_threshold 0 -b:v 350k \
  -c:a aac -b:a 48k -f mpegts \
  'srt://mediamtx:8890?streamid=publish:pilot&pkt_size=1316')

ready=0
for _ in $(seq 1 12); do
  if curl --noproxy '*' -fLsS --max-time 4 http://127.0.0.1:18888/pilot/index.m3u8 \
      >"$work/playlist.m3u8" 2>/dev/null && grep -q '#EXTM3U' "$work/playlist.m3u8"; then
    ready=1
    break
  fi
  sleep 1
done
if [ "$ready" -ne 1 ]; then
  docker logs "$sender" >&2 || true
  echo 'HLS playlist did not become ready' >&2
  exit 1
fi

timeout 12s ffprobe -v error -show_entries stream=codec_type \
  -of json 'http://127.0.0.1:18888/pilot/index.m3u8?cookieCheck=1' >"$work/streams.json"
python3 - "$work/streams.json" <<'PY'
import json
import sys
with open(sys.argv[1], encoding="utf-8") as source:
    streams = {s["codec_type"] for s in json.load(source)["streams"]}
assert {"video", "audio"} <= streams, streams
print("HLS/FFprobe verified video and audio streams.")
PY
status=$(timeout 35s docker wait "$sender")
if [ "$status" != 0 ]; then
  docker logs "$sender" >&2 || true
  echo "Synthetic sender exited with $status" >&2
  exit 1
fi
echo 'Synthetic SRT ingest and HLS playback passed.'
