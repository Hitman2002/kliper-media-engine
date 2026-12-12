#!/usr/bin/env bash
# Read-only guard for the first INFRA-2 start. Run on the target host.
set -euo pipefail

root=/srv/kliper-engine-staging
test "$(realpath "$root")" = "$root"
test -d "$root/db" && test ! -L "$root/db"
test -d "$root/tmp" && test ! -L "$root/tmp"
test -f "$root/config/secrets/postgres_password"
test ! -L "$root/config/secrets/postgres_password"
test "$(stat -c %a "$root/config/secrets/postgres_password")" = 400
test "$(stat -c %u "$root/config/secrets/postgres_password")" = 0
test ! -e "$root/dvr"
test ! -e "$root/volumes/dvr-100g.ext4"
min_free=$((300 * 1024 * 1024 * 1024))
test "$(df -B1 --output=avail / | tail -n 1 | tr -d ' ')" -ge "$min_free"

if ss -H -lun | awk '{print $4}' | grep -Eq '(^|:)11020$'; then
  echo 'UDP 11020 occupied' >&2
  exit 1
fi
if ss -H -ltn | awk '{print $4}' | grep -Eq '(^|:)18888$'; then
  echo 'TCP 18888 occupied' >&2
  exit 1
fi
if docker ps --format '{{.Ports}}' | grep -Eq ':(11020|18888)->'; then
  echo 'Requested staging port appears in an existing Docker publish map' >&2
  exit 1
fi
test -z "$(docker ps -aq --filter label=com.docker.compose.project=kliper-engine-staging)"
for name in kliper-engine-staging_media kliper-engine-staging_backend; do
  if docker network inspect "$name" >/dev/null 2>&1; then
    echo "Network name already exists: $name" >&2
    exit 1
  fi
done
if docker volume inspect kliper-engine-staging_db_data >/dev/null 2>&1; then
  echo 'Staging volume name already exists' >&2
  exit 1
fi
echo 'INFRA-2 first-start preflight passed.'
