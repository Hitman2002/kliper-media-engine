#!/bin/sh
# Pilot operator guard. Root access remains privileged; this prevents mistakes.
set -eu
PROJECT=kliper-engine-gateway-pilot
SOCKET=unix:///var/run/docker.sock
DOCKER=/usr/bin/docker
[ "$#" -eq 1 ] || { echo 'one pilot action required' >&2; exit 2; }
ACTION=$1
case "$ACTION" in up|stop|start|restart|recreate|down|status|rollback) ;; *) exit 2 ;; esac
[ -z "${DOCKER_HOST:-}" ] && [ -z "${DOCKER_CONTEXT:-}" ] && [ -z "${DOCKER_CONFIG:-}" ] || {
    echo 'unexpected Docker endpoint/config environment' >&2; exit 2;
}
[ -S /var/run/docker.sock ] || { echo 'local Docker socket missing' >&2; exit 2; }
[ ! -L "$0" ] || { echo 'symlink wrapper rejected' >&2; exit 2; }
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
ROOT=/srv/kliper-engine-gateway-pilot
COMPOSE=$ROOT/compose.pilot.yaml
REPO=ghcr.io/hitman2002/kliper-media-engine/gateway
if [ "${KLIPER_PILOT_FIXTURE:-}" = 1 ]; then
    DAEMON=$(env -i PATH=/usr/bin:/bin HOME=/nonexistent "$DOCKER" --host "$SOCKET" info --format '{{.Name}}')
    [ "$DAEMON" = docker-desktop ] || [ "${GITHUB_ACTIONS:-}" = true ] || {
        echo 'fixture mode requires local Docker Desktop or CI' >&2; exit 2;
    }
    ROOT=${KLIPER_GATEWAY_PILOT_ROOT:-}
    COMPOSE=$HERE/compose.pilot.yaml
    REPO=${KLIPER_PILOT_FIXTURE_REPO:-kliper-gateway}
    case "$REPO" in
      kliper-gateway) ;;
      localhost:*) printf '%s' "$REPO" | grep -Eq '^localhost:[0-9]{2,5}/kliper-gateway$' || exit 2 ;;
      *) exit 2 ;;
    esac
fi
case "$ROOT" in /*) ;; *) echo 'absolute pilot root required' >&2; exit 2 ;; esac
case "$ROOT" in *..*|*' '*|*':'*|*/) echo 'unsafe pilot root' >&2; exit 2 ;; esac
[ "$ROOT" != /srv/kliper-engine-staging ] || exit 2
for PATH_TO_CHECK in "$ROOT" "$ROOT/config" "$ROOT/config/channel.json" "$ROOT/output" \
                     "$ROOT/secrets" "$ROOT/secrets/srt-passphrase" "$ROOT/approved-image.txt" "$COMPOSE"; do
    [ -e "$PATH_TO_CHECK" ] || { echo 'pilot path missing' >&2; exit 2; }
    [ "$(realpath -e "$PATH_TO_CHECK")" = "$PATH_TO_CHECK" ] || {
        echo 'symlink or noncanonical pilot path rejected' >&2; exit 2;
    }
done
if [ -e /srv/kliper-engine-staging ]; then
    [ "$(realpath -e "$ROOT")" != "$(realpath -e /srv/kliper-engine-staging)" ] || exit 2
fi
if [ "${KLIPER_PILOT_FIXTURE:-}" != 1 ]; then
    [ "$(id -u)" = 0 ] || { echo 'pilot operator must be root' >&2; exit 2; }
    for OWNED in "$ROOT" "$ROOT/config" "$ROOT/config/channel.json" "$ROOT/secrets" \
                 "$ROOT/secrets/srt-passphrase" "$ROOT/approved-image.txt" "$COMPOSE"; do
        [ "$(stat -c %u "$OWNED")" = 0 ] || { echo 'pilot ownership mismatch' >&2; exit 2; }
        MODE=$(stat -c %A "$OWNED")
        [ "$(printf '%s' "$MODE" | cut -c 6)" != w ] &&
        [ "$(printf '%s' "$MODE" | cut -c 9)" != w ] || { echo 'pilot path writable by group/other' >&2; exit 2; }
    done
    [ "$(stat -c %u "$ROOT/output")" = 20051 ] || { echo 'pilot output owner mismatch' >&2; exit 2; }
    [ "$(stat -c %g "$ROOT/secrets/srt-passphrase")" = 20051 ] || exit 2
    [ "$(stat -c %a "$ROOT/secrets/srt-passphrase")" = 440 ] || exit 2
    [ "$(stat -c %a "$ROOT/output")" = 750 ] || exit 2
fi
IMAGE=$(sed -n '1p' "$ROOT/approved-image.txt")
SOURCE_SHA=$(sed -n '2p' "$ROOT/approved-image.txt")
if [ "${KLIPER_PILOT_FIXTURE:-}" = 1 ]; then
    [ "$SOURCE_SHA" = local-test ] || exit 2
else
    [ "${#SOURCE_SHA}" -eq 40 ] || exit 2
    case "$SOURCE_SHA" in *[!0123456789abcdef]*|'') exit 2 ;; esac
fi
case "$IMAGE" in "$REPO"@sha256:*) ;; *) echo 'unapproved image repository or tag' >&2; exit 2 ;; esac
DIGEST=${IMAGE#"$REPO"@sha256:}
[ "${#DIGEST}" -eq 64 ] || exit 2
case "$DIGEST" in *[!0123456789abcdef]*|'') exit 2 ;; esac
PORT=${KLIPER_PILOT_HOST_PORT:-11020}
case "$PORT" in 1102[0-9]) ;; *) echo 'host UDP port outside 11020-11029' >&2; exit 2 ;; esac
KLIPER_GATEWAY_IMAGE=$IMAGE
KLIPER_GATEWAY_PILOT_ROOT=$ROOT
KLIPER_PILOT_HOST_PORT=$PORT
export KLIPER_GATEWAY_IMAGE KLIPER_GATEWAY_PILOT_ROOT KLIPER_PILOT_HOST_PORT
docker_cmd() {
    env -i PATH=/usr/bin:/bin HOME=/nonexistent \
        KLIPER_GATEWAY_IMAGE="$KLIPER_GATEWAY_IMAGE" \
        KLIPER_GATEWAY_PILOT_ROOT="$KLIPER_GATEWAY_PILOT_ROOT" \
        KLIPER_PILOT_HOST_PORT="$KLIPER_PILOT_HOST_PORT" \
        "$DOCKER" --host "$SOCKET" "$@"
}
DIGESTS=$(docker_cmd image inspect --format '{{json .RepoDigests}}' "$IMAGE" 2>/dev/null) || {
    echo 'approved image absent locally; no pull/build attempted' >&2; exit 2;
}
printf '%s' "$DIGESTS" | grep -F -q "\"$IMAGE\"" || { echo 'RepoDigest mismatch' >&2; exit 2; }
[ "$(docker_cmd image inspect --format '{{ index .Config.Labels "io.kliper.component" }}' "$IMAGE")" = native-srt-gateway ] || exit 2
[ "$(docker_cmd image inspect --format '{{ index .Config.Labels "org.opencontainers.image.source" }}' "$IMAGE")" = https://github.com/Hitman2002/kliper-media-engine ] || exit 2
[ "$(docker_cmd image inspect --format '{{ index .Config.Labels "io.kliper.source-sha" }}' "$IMAGE")" = "$SOURCE_SHA" ] || exit 2
[ "$(docker_cmd image inspect --format '{{ index .Config.Labels "io.kliper.test-hooks" }}' "$IMAGE")" = 0 ] || exit 2
OWNER=$(docker_cmd inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}' "${PROJECT}-gateway-pilot-1" 2>/dev/null || true)
[ -z "$OWNER" ] || [ "$OWNER" = "$PROJECT" ] || { echo 'pilot name ownership mismatch' >&2; exit 3; }
for CID in $(docker_cmd ps -aq --filter "label=com.docker.compose.project=$PROJECT"); do
    [ "$(docker_cmd inspect --format '{{ index .Config.Labels "com.docker.compose.service" }}' "$CID")" = gateway-pilot ] || {
        echo 'unexpected pilot project container' >&2; exit 3;
    }
done
NET_OWNER=$(docker_cmd network inspect --format '{{ index .Labels "com.docker.compose.project" }}' "${PROJECT}_pilot" 2>/dev/null || true)
[ -z "$NET_OWNER" ] || [ "$NET_OWNER" = "$PROJECT" ] || { echo 'pilot network ownership mismatch' >&2; exit 3; }
[ -z "$(docker_cmd volume ls -q --filter "label=com.docker.compose.project=$PROJECT")" ] || {
    echo 'unexpected pilot project volume' >&2; exit 3;
}
case "$ACTION" in
  up) docker_cmd compose --project-name "$PROJECT" -f "$COMPOSE" up -d --no-deps --no-build --pull never gateway-pilot ;;
  start) docker_cmd compose --project-name "$PROJECT" -f "$COMPOSE" start gateway-pilot ;;
  stop) docker_cmd compose --project-name "$PROJECT" -f "$COMPOSE" stop gateway-pilot ;;
  restart) docker_cmd compose --project-name "$PROJECT" -f "$COMPOSE" restart gateway-pilot ;;
  recreate) docker_cmd compose --project-name "$PROJECT" -f "$COMPOSE" up -d --no-deps --force-recreate --no-build --pull never gateway-pilot ;;
  down) docker_cmd compose --project-name "$PROJECT" -f "$COMPOSE" down ;;
  status) docker_cmd compose --project-name "$PROJECT" -f "$COMPOSE" ps --all ;;
  rollback) docker_cmd compose --project-name "$PROJECT" -f "$COMPOSE" rm -f -s gateway-pilot ;;
esac
