#!/usr/bin/env bash
# Run only inside a separately approved, digest-pinned FFmpeg GPU container.
set -euo pipefail

case "${1:-}" in h264|nvdec|hevc|av1) ;; *) echo 'usage: gpu-smoke.sh h264|nvdec|hevc|av1' >&2; exit 2 ;; esac
command -v nvidia-smi >/dev/null
command -v ffmpeg >/dev/null
nvidia-smi --query-gpu=memory.used,temperature.gpu,utilization.encoder,utilization.decoder --format=csv,noheader
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

case "$1" in
  h264|nvdec)
    ffmpeg -hide_banner -loglevel error -y -f lavfi -i testsrc2=size=320x180:rate=15 \
      -t 2 -an -c:v h264_nvenc -b:v 500k -f mpegts "$work/h264.ts"
    if [ "$1" = nvdec ]; then
      ffmpeg -hide_banner -loglevel error -hwaccel cuda -hwaccel_output_format cuda \
        -c:v h264_cuvid -i "$work/h264.ts" -f null -
    fi
    ;;
  hevc|av1)
    ffmpeg -hide_banner -loglevel error -y -f lavfi -i testsrc2=size=320x180:rate=15 \
      -t 2 -an -c:v "${1}_nvenc" -b:v 500k -f matroska "$work/${1}.mkv"
    ;;
esac
nvidia-smi --query-gpu=memory.used,temperature.gpu,utilization.encoder,utilization.decoder --format=csv,noheader
echo "Short GPU function test passed: $1"
