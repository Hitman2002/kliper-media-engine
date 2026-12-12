#!/usr/bin/env bash
# Prove data survives replacement of this project's DB container, not just restart.
set -euo pipefail
root=/srv/kliper-engine-staging
ctl=$root/source/kliper-ctl.sh
db=kliper-engine-staging-postgres-1
test "$#" -eq 0
test "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$db")" = kliper-engine-staging
before_id=$(docker inspect -f '{{.Id}}' "$db")
mount=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql"}}{{.Name}}::{{.Type}}{{end}}{{end}}' "$db")
test "$mount" = kliper-engine-staging_db_data::volume || { echo 'Unexpected DB mount' >&2; exit 1; }
device=$(docker volume inspect -f '{{index .Options "device"}}' kliper-engine-staging_db_data)
test "$device" = "$root/db" || { echo 'Unexpected DB volume device' >&2; exit 1; }
owner_before=$(stat -c '%u:%g %a' "$root/db")
marker=infra21-$(cat /proc/sys/kernel/random/uuid)
psql_cmd=(docker exec -i "$db" psql -U kliper_stage -d kliper_stage -v ON_ERROR_STOP=1 -At)
"${psql_cmd[@]}" -c 'CREATE TABLE IF NOT EXISTS infra21_persistence (marker text PRIMARY KEY)'
"${psql_cmd[@]}" -c "INSERT INTO infra21_persistence(marker) VALUES ('$marker')"
test "$("${psql_cmd[@]}" -c "SELECT marker FROM infra21_persistence WHERE marker='$marker'")" = "$marker"

bash "$ctl" recreate-postgres
for _ in $(seq 1 30); do
  health=$(docker inspect -f '{{.State.Health.Status}}' "$db")
  test "$health" = healthy && break
  sleep 1
done
test "$health" = healthy
after_id=$(docker inspect -f '{{.Id}}' "$db")
test "$before_id" != "$after_id"
test "$("${psql_cmd[@]}" -c "SELECT marker FROM infra21_persistence WHERE marker='$marker'")" = "$marker"
mount_after=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql"}}{{.Name}}::{{.Type}}{{end}}{{end}}' "$db")
test "$mount_after" = "$mount"
owner_after=$(stat -c '%u:%g %a' "$root/db")
printf 'DB mount: %s; device: %s\nHost db owner/mode: before %s, after %s\nOld container ID: %s\nNew container ID: %s\nUnique marker survived: %s\n' \
  "$mount" "$device" "$owner_before" "$owner_after" "$before_id" "$after_id" "$marker"
