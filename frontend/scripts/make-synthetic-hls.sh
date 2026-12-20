#!/usr/bin/env bash
# Generate the local synthetic HLS test signal (test pattern + tone). Requires ffmpeg with libx264.
set -euo pipefail
out="$(cd "$(dirname "$0")/.." && pwd)/public/synthetic"
for variant in "proxy 320x180 300k" "main 960x540 1500k"; do
  read -r name size rate <<<"$variant"
  mkdir -p "$out/$name"
  ffmpeg -hide_banner -loglevel error -y \
    -f lavfi -i "testsrc2=size=$size:rate=25" -f lavfi -i "sine=frequency=440:sample_rate=48000" \
    -t 60 -c:v libx264 -preset veryfast -profile:v main -pix_fmt yuv420p -b:v "$rate" \
    -g 50 -keyint_min 50 -sc_threshold 0 -af volume=0.1 -c:a aac -b:a 64k -ac 2 \
    -f hls -hls_time 2 -hls_playlist_type vod \
    -hls_segment_filename "$out/$name/seg%03d.ts" "$out/$name/vod.m3u8"
done
echo "Synthetic HLS written to $out"
