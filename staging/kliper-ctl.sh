#!/usr/bin/env bash
# Operator guard for this one staging Compose project. Root remains privileged.
set -euo pipefail
root=/srv/kliper-engine-staging
compose_file=$root/source/compose.smoke.yaml
project=kliper-engine-staging

usage() {
  echo 'Usage: kliper-ctl.sh {config|ps|up|stop|down|logs|restart-mediamtx|recreate-mediamtx|recreate-postgres}' >&2
  exit 2
}
test "$#" -eq 1 || usage
case "$1" in
  config|ps|up|stop|down|logs|restart-mediamtx|recreate-mediamtx|recreate-postgres) action=$1 ;;
  *) usage ;;
esac

test "$(realpath -e "$root")" = "$root"
test -f "$compose_file" && test ! -L "$compose_file"
test "$(realpath -e "$compose_file")" = "$compose_file"
test "$(stat -c %u "$compose_file")" = 0

# Do not let caller-supplied Docker/Compose environment redirect the operation.
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export HOME=/root DOCKER_HOST=unix:///var/run/docker.sock
for key in $(compgen -e); do
  case "$key" in
    COMPOSE_*|DOCKER_CONTEXT|DOCKER_CONFIG|DOCKER_CERT_PATH|DOCKER_TLS_VERIFY|DOCKER_API_VERSION|KLIPER_STAGING_ROOT)
      unset "$key" ;;
  esac
done

check_owned() {
  local name label
  for name in kliper-engine-staging-mediamtx-1 kliper-engine-staging-postgres-1; do
    if docker container inspect "$name" >/dev/null 2>&1; then
      label=$(docker container inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$name")
      test "$label" = "$project" || { echo "Foreign container name: $name" >&2; exit 1; }
    fi
  done
  for name in kliper-engine-staging_media kliper-engine-staging_backend; do
    if docker network inspect "$name" >/dev/null 2>&1; then
      label=$(docker network inspect -f '{{index .Labels "com.docker.compose.project"}}' "$name")
      test "$label" = "$project" || { echo "Foreign network name: $name" >&2; exit 1; }
    fi
  done
  name=kliper-engine-staging_db_data
  if docker volume inspect "$name" >/dev/null 2>&1; then
    label=$(docker volume inspect -f '{{index .Labels "com.docker.compose.project"}}' "$name")
    test "$label" = "$project" || { echo "Foreign volume name: $name" >&2; exit 1; }
  fi
  local found
  found=$(docker ps -aq --filter "label=com.docker.compose.project=$project")
  if [ -n "$found" ]; then
    local allowed
    allowed=$(
      for service in mediamtx postgres; do
        docker container inspect -f '{{.Id}}' "kliper-engine-staging-${service}-1" 2>/dev/null | cut -c1-12 || true
      done
    )
    allowed=${allowed//$'\n'/ }
    for name in $found; do
      case " $allowed " in *" $name "*) ;; *) echo "Unexpected project container: $name" >&2; exit 1 ;; esac
    done
  fi
}

check_owned
compose=(docker compose -p "$project" -f "$compose_file" --project-directory "$root/source")
case "$action" in
  up|recreate-mediamtx|recreate-postgres) bash "$root/source/check-space.sh" ;;
esac
case "$action" in
  up|recreate-mediamtx)
    auth_file=$root/config/mediamtx.yml
    test -f "$auth_file" && test ! -L "$auth_file"
    test "$(stat -c '%u:%g:%a' "$auth_file")" = '0:20050:440'
    test "$(grep -Fc 'ips: [172.20.0.0/16]' "$auth_file")" = 2
    if grep -Eq '__[A-Z_]+__' "$auth_file"; then
      echo 'Unrendered MediaMTX auth template' >&2
      exit 1
    fi
    ;;
esac
case "$action" in
  config) "${compose[@]}" config --quiet ;;
  ps) "${compose[@]}" ps ;;
  up) "${compose[@]}" up -d --no-build mediamtx postgres ;;
  stop) "${compose[@]}" stop mediamtx postgres ;;
  down) "${compose[@]}" down ;;
  logs) "${compose[@]}" logs --tail 80 mediamtx postgres ;;
  restart-mediamtx) "${compose[@]}" restart mediamtx ;;
  recreate-mediamtx) "${compose[@]}" up -d --no-deps --no-build --force-recreate mediamtx ;;
  recreate-postgres) "${compose[@]}" up -d --no-deps --no-build --force-recreate postgres ;;
esac
