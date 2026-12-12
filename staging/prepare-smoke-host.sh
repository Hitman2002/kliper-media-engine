#!/usr/bin/env bash
# INFRA-2: creates only fresh Kliper staging resources after owner approval.
set -euo pipefail

root=/srv/kliper-engine-staging
test ! -e "$root"
test "$(df -B1 --output=avail / | tail -n 1 | tr -d ' ')" -ge $((300 * 1024 * 1024 * 1024))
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
    echo "Network name occupied: $name" >&2
    exit 1
  fi
done
if docker volume inspect kliper-engine-staging_db_data >/dev/null 2>&1; then
  echo 'Staging volume name occupied' >&2
  exit 1
fi

umask 077
mkdir -m 0750 "$root"
install -d -o root -g root -m 0700 "$root/config/secrets" "$root/db" "$root/tmp"
install -d -o root -g root -m 0750 "$root/source"
openssl rand -hex 32 > "$root/config/secrets/postgres_password"
chmod 0400 "$root/config/secrets/postgres_password"
echo 'Created only the minimal Kliper staging directories and a new staging DB secret.'
