#!/usr/bin/env bash
# Verify persistence by restarting only the staging PostgreSQL container.
set -euo pipefail
compose=(docker compose -p kliper-engine-staging -f /srv/kliper-engine-staging/source/compose.smoke.yaml)
psql_cmd=("${compose[@]}" exec -T postgres psql -U kliper_stage -d kliper_stage -v ON_ERROR_STOP=1 -At)

"${psql_cmd[@]}" -c 'CREATE TABLE IF NOT EXISTS infra2_smoke (id integer PRIMARY KEY, marker text NOT NULL)'
"${psql_cmd[@]}" -c "INSERT INTO infra2_smoke VALUES (1, 'infra2-persistent') ON CONFLICT (id) DO UPDATE SET marker = EXCLUDED.marker"
before=$("${psql_cmd[@]}" -c 'SELECT marker FROM infra2_smoke WHERE id = 1')
test "$before" = infra2-persistent

"${compose[@]}" restart postgres
for _ in $(seq 1 30); do
  health=$(docker inspect --format='{{.State.Health.Status}}' kliper-engine-staging-postgres-1)
  if [ "$health" = healthy ]; then
    break
  fi
  sleep 1
done
test "$health" = healthy
after=$("${psql_cmd[@]}" -c 'SELECT marker FROM infra2_smoke WHERE id = 1')
test "$after" = "$before"
echo 'PostgreSQL staging row survived container restart.'
