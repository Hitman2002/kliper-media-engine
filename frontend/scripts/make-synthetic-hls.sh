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
# Two selectable audio tracks as alternate renditions (EXT-X-MEDIA): 440 Hz "Traka 1", 880 Hz "Traka 2".
mkdir -p "$out/multi"
ffmpeg -hide_banner -loglevel error -y \
  -f lavfi -i "testsrc2=size=320x180:rate=25" \
  -f lavfi -i "sine=frequency=440:sample_rate=48000" -f lavfi -i "sine=frequency=880:sample_rate=48000" \
  -t 60 -map 0:v -map 1:a -map 2:a -c:v libx264 -preset veryfast -profile:v main -pix_fmt yuv420p -b:v 300k \
  -g 50 -keyint_min 50 -sc_threshold 0 -af volume=0.1 -c:a aac -b:a 64k -ac 2 \
  -f hls -hls_time 2 -hls_playlist_type vod -master_pl_name vod.m3u8 \
  -var_stream_map "v:0,agroup:aud a:0,agroup:aud,name:Traka_1,default:yes a:1,agroup:aud,name:Traka_2" \
  -hls_segment_filename "$out/multi/%v_seg%03d.ts" "$out/multi/%v.m3u8"
echo "Synthetic HLS written to $out"
