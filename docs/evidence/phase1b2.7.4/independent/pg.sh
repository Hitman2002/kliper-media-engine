#!/usr/bin/env bash
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
marker="$HOME/.config/kliper-engine/dev-host.json"
created_marker=
container=
function cleanup_control_test() {
 if [[ -n "$container" ]]; then
  docker -H unix:///var/run/docker.sock stop "$container" >/dev/null || true
  docker -H unix:///var/run/docker.sock rm -v "$container" >/dev/null || true
 fi
 if [[ -n "$created_marker" && "$created_marker" == "$(stat -c '%i %Y' "$marker")" ]]; then
  python3 dev/local_docker.py revoke
 fi
}
trap cleanup_control_test EXIT
test -f "$marker"
PYTHONPATH=dev python3 -c 'import local_docker; local_docker.require_local()'
export POSTGRES_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
container=$(docker -H unix:///var/run/docker.sock run -d --pull never --label io.kliper.control-test=true --memory 512m -p "127.0.0.1:$port:5432" -e POSTGRES_DB=kliper -e POSTGRES_PASSWORD postgres:18.7@sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328)
export KLIPER_TEST_DSN="postgresql://postgres:$POSTGRES_PASSWORD@127.0.0.1:$port/kliper"
export KLIPER_TEST_PG_CONTAINER="$container"
unset POSTGRES_PASSWORD
ready=
for i in {1..30}; do
 if docker -H unix:///var/run/docker.sock exec "$container" pg_isready -h 127.0.0.1 -U postgres -d kliper >/dev/null; then ready=1; break; fi
 sleep 1
done
test "$ready" = 1
docker -H unix:///var/run/docker.sock exec "$container" postgres -V
export PYTHONPATH="$PWD:$PWD/control_plane/tests"
"$1" "$O/edge.py" > "$O/edge.log" 2>&1
"$1" "$O/identity.py" >"$O/identity.log" 2>&1 || echo check-identity
"$1" -m unittest -v test_systemd >"$O/tests.log" 2>&1
