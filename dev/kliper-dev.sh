#!/usr/bin/env bash
# Operates only the local kliper-engine-dev Compose project.
set -euo pipefail
action=${1:-}
case "$action" in prepare|config|up|down|stop|ps|logs|stop-mediamtx|start-mediamtx|restart-gateway|send) ;; *)
  echo 'Usage: kliper-dev.sh {prepare|config|up|down|stop|ps|logs|stop-mediamtx|start-mediamtx|restart-gateway|send [8|15|vbr] [seconds]}' >&2
  exit 2 ;;
esac
if [[ "$action" != send && $# -ne 1 ]]; then exit 2; fi
repo=$(cd "$(dirname "$0")/.." && pwd -P)
# Stopping must work without the opt-in and with a broken Compose file; it has
# its own endpoint and ownership checks and cannot create or start anything.
if [[ "$action" == down || "$action" == stop ]]; then
  exec python3 "$repo/dev/local_docker.py" "$action"
fi
python3 "$repo/dev/local_docker.py"
export KLIPER_DEV_ROOT=/tmp/kliper-engine-dev
export KLIPER_DEV_UID=$(id -u)
export KLIPER_DEV_GID=$(id -g)
export KLIPER_DEV_HLS_PORT=18889
export KLIPER_DEV_CHECKOUT="$repo/dev"
# These actions let Compose create, reuse or recreate the network.
if [[ "$action" == up || "$action" == send ]]; then
  python3 "$repo/dev/local_docker.py" check-network
fi
compose=(docker --host unix:///var/run/docker.sock compose --project-name kliper-engine-dev -f "$repo/dev/compose.yaml")
case "$action" in
  prepare) python3 "$repo/dev/prepare.py" ;;
  config) "${compose[@]}" config ;;
  up)
    python3 "$repo/dev/prepare.py"
    docker --host unix:///var/run/docker.sock build --builder default -t kliper-gateway:phase1a2-local "$repo/gateway"
    "${compose[@]}" pull mediamtx sender
    "${compose[@]}" up -d --no-build --pull never mediamtx gateway
    ;;
  ps) "${compose[@]}" ps --all ;;
  logs)
    for service in mediamtx gateway; do python3 "$repo/dev/redacted_logs.py" "$service"; done
    ;;
  stop-mediamtx) "${compose[@]}" stop mediamtx ;;
  start-mediamtx) "${compose[@]}" start mediamtx ;;
  restart-gateway) "${compose[@]}" restart gateway ;;
  send)
    [[ $# -eq 3 ]] || exit 2
    profile=$2 duration=$3
    [[ "$duration" =~ ^[0-9]{1,4}$ && "$duration" -ge 1 && "$duration" -le 900 ]] || exit 2
    case "$profile" in
      8) size=1280x720 rate=8000000 mux=9000000 ;;
      15) size=1920x1080 rate=15000000 mux=16000000 ;;
      vbr) size=1920x1080 rate=15000000 mux=0 ;;
      *) exit 2 ;;
    esac
    video=(-c:v libx264 -preset ultrafast)
    if [[ "$profile" == vbr ]]; then
      video+=(-crf 26 -maxrate 30000000 -bufsize 30000000 -g 100 -keyint_min 100 -sc_threshold 0)
    else
      video+=(-b:v "$rate" -minrate "$rate" -maxrate "$rate" -bufsize "$rate")
    fi
    mux_args=()
    [[ "$mux" == 0 ]] || mux_args=(-muxrate "$mux")
    "${compose[@]}" --profile tools run --rm --no-deps sender \
      -hide_banner -loglevel error -re \
      -f lavfi -i "testsrc2=size=${size}:rate=50" \
      -f lavfi -i 'sine=frequency=440:sample_rate=48000' \
      -t "$duration" "${video[@]}" -c:a aac -b:a 128k \
      -f mpegts "${mux_args[@]}" 'srt://gateway:11020?mode=caller&latency=120000'
    ;;
esac
