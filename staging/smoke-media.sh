#!/usr/bin/env bash
# Small synthetic SRT -> MediaMTX -> HLS probe on the target host.
set -euo pipefail
root=/srv/kliper-engine-staging
work=$(mktemp -d "$root/tmp/media-smoke.XXXXXX")
sender=''
cleanup() {
  if [ -n "$sender" ] && kill -0 "$sender" 2>/dev/null; then
    kill "$sender" 2>/dev/null || true
    wait "$sender" 2>/dev/null || true
  fi
  rm -f "$work/playlist.m3u8" "$work/streams.json" "$work/sender.log"
  rmdir "$work"
}
trap cleanup EXIT

timeout 25s ffmpeg -hide_banner -loglevel error -nostdin -re \
  -f lavfi -i testsrc2=size=320x180:rate=15 \
  -f lavfi -i sine=frequency=880:sample_rate=44100 \
  -t 18 -c:v libx264 -preset ultrafast -b:v 350k \
  -c:a aac -b:a 48k -f mpegts \
  'srt://127.0.0.1:11020?streamid=publish:pilot&pkt_size=1316' \
  >"$work/sender.log" 2>&1 &
sender=$!

ready=0
for _ in $(seq 1 15); do
  if curl -fsS --max-time 2 http://127.0.0.1:18888/pilot/index.m3u8 \
      >"$work/playlist.m3u8" 2>/dev/null && grep -q '#EXTM3U' "$work/playlist.m3u8"; then
    ready=1
    break
  fi
  sleep 1
done
if [ "$ready" -ne 1 ]; then
  cat "$work/sender.log" >&2
  echo 'HLS playlist did not become ready' >&2
  exit 1
fi

timeout 12s ffprobe -v error -show_entries stream=codec_type \
  -of json http://127.0.0.1:18888/pilot/index.m3u8 >"$work/streams.json"
python3 - "$work/streams.json" <<'PY'
import json
import sys
with open(sys.argv[1], encoding="utf-8") as source:
    streams = {s["codec_type"] for s in json.load(source)["streams"]}
assert {"video", "audio"} <= streams, streams
print("HLS/FFprobe verified video and audio streams.")
PY
wait "$sender"
sender=''
echo 'Synthetic SRT ingest and HLS playback passed.'
