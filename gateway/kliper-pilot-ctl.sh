#!/bin/sh
# Operator guard for the gateway pilot only; root remains a privileged boundary.
set -eu
PROJECT=kliper-engine-gateway-pilot
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
COMPOSE=$HERE/compose.pilot.yaml
[ "$#" -eq 1 ] || { echo 'usage: kliper-pilot-ctl.sh {up|stop|start|restart|recreate|down|status|rollback}' >&2; exit 2; }
ACTION=$1
case "$1" in up|stop|start|restart|recreate|down|status|rollback) ;; *) exit 2 ;; esac
[ -n "${KLIPER_GATEWAY_PILOT_ROOT:-}" ] || { echo 'KLIPER_GATEWAY_PILOT_ROOT required' >&2; exit 2; }
[ -n "${KLIPER_GATEWAY_IMAGE:-}" ] || { echo 'KLIPER_GATEWAY_IMAGE required' >&2; exit 2; }
case "$KLIPER_GATEWAY_PILOT_ROOT" in /*) ;; *) echo 'absolute pilot root required' >&2; exit 2 ;; esac
case "$KLIPER_GATEWAY_PILOT_ROOT" in *..*|*' '*|*':'*) echo 'unsafe pilot root' >&2; exit 2 ;; esac
[ -f "$KLIPER_GATEWAY_PILOT_ROOT/config/channel.json" ] || { echo 'pilot config missing' >&2; exit 2; }
[ -d "$KLIPER_GATEWAY_PILOT_ROOT/output" ] || { echo 'pilot output missing' >&2; exit 2; }

# Refuse to operate if the fixed pilot container name was captured by another project.
OWNER=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project" }}' "${PROJECT}-gateway-pilot-1" 2>/dev/null || true)
[ -z "$OWNER" ] || [ "$OWNER" = "$PROJECT" ] || { echo 'pilot name ownership mismatch' >&2; exit 3; }
case "$ACTION" in
  up) docker compose --project-name "$PROJECT" -f "$COMPOSE" up -d --no-deps gateway-pilot ;;
  start) docker compose --project-name "$PROJECT" -f "$COMPOSE" start gateway-pilot ;;
  stop) docker compose --project-name "$PROJECT" -f "$COMPOSE" stop gateway-pilot ;;
  restart) docker compose --project-name "$PROJECT" -f "$COMPOSE" restart gateway-pilot ;;
  recreate) docker compose --project-name "$PROJECT" -f "$COMPOSE" up -d --no-deps --force-recreate gateway-pilot ;;
  down) docker compose --project-name "$PROJECT" -f "$COMPOSE" down ;;
  status) docker compose --project-name "$PROJECT" -f "$COMPOSE" ps --all ;;
  rollback) docker compose --project-name "$PROJECT" -f "$COMPOSE" rm -f -s gateway-pilot ;;
esac
