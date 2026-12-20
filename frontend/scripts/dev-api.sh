#!/usr/bin/env bash
# Real control plane on loopback with a throwaway PostgreSQL. Ctrl+C removes only that container.
# Env: KLIPER_DEV_DIR (venv and token), KLIPER_DEV_API_PORT, KLIPER_DEV_PG_PORT.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
dir="${KLIPER_DEV_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/kliper-admin-dev}"
api_port="${KLIPER_DEV_API_PORT:-18081}"
pg_port="${KLIPER_DEV_PG_PORT:-15432}"
image=postgres:18.7@sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328
docker=(docker --host unix:///var/run/docker.sock)

umask 077
mkdir -p "$dir"
[ -x "$dir/venv/bin/python" ] || python3 -m venv "$dir/venv"
"$dir/venv/bin/python" -m pip install -q --require-hashes \
  -r "$here/../../control_plane/requirements-runtime.lock"

password="$(openssl rand -hex 24)"
# Create first and start after the trap is set, so a failed start (busy port) leaves nothing behind.
container="$(POSTGRES_PASSWORD="$password" "${docker[@]}" create --label io.kliper.admin-dev=true \
  --memory 512m --tmpfs /var/lib/postgresql -p "127.0.0.1:$pg_port:5432" \
  -e POSTGRES_PASSWORD -e POSTGRES_DB=kliper "$image")"
api=""
cleanup() {
  [ -z "$api" ] || kill "$api" 2>/dev/null || true
  "${docker[@]}" rm -f "$container" >/dev/null
}
trap cleanup EXIT
trap 'exit 130' INT TERM
"${docker[@]}" start "$container" >/dev/null
# The image restarts PostgreSQL once after initdb; only the final server listens on TCP.
for _ in $(seq 60); do
  "${docker[@]}" exec "$container" pg_isready -q -h 127.0.0.1 -U postgres -d kliper && break
  sleep 1
done

KLIPER_DEV_ADMIN_DSN="postgresql://postgres:$password@127.0.0.1:$pg_port/kliper" \
  "$dir/venv/bin/python" "$here/dev-api.py" --port "$api_port" --token-file "$dir/token" "$@" &
api=$!
wait "$api"
