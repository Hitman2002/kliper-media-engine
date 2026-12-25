#!/usr/bin/env bash
# Browser check of the derived renditions. Needs: ffmpeg, python3, docker, and a checkout with frontend/node_modules
# (hls.js full build + @playwright/test) given as FRONTEND. Loopback only; the server is stopped on exit.
set -euo pipefail
command -v ffmpeg >/dev/null || { echo "ffmpeg is required"; exit 2; }
here="$(cd "$(dirname "$0")" && pwd)"
frontend="${FRONTEND:?path to frontend/ with node_modules}"
port=8765
HLS_JS="$frontend/node_modules/hls.js/dist/hls.js" python3 "$here/server.py" "$port" &
server=$!
trap 'kill $server' EXIT
sleep 2
docker run --rm --network host --ipc host --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$here:/work" -v "$frontend/node_modules:/work/node_modules:ro" -w /work \
  mcr.microsoft.com/playwright:v1.66.0-noble npx playwright test "$@"
