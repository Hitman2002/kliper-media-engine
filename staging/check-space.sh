#!/usr/bin/env bash
# Read-only budget guard; not a filesystem quota.
set -euo pipefail
root=/srv/kliper-engine-staging
test -d "$root/db" && test -d "$root/tmp"
gib=$((1024 * 1024 * 1024))
host_free=$(df -B1 --output=avail "$root" | tail -n 1 | tr -d ' ')
db_bytes=$(du -sb "$root/db" | cut -f1)
tmp_bytes=$(du -sb "$root/tmp" | cut -f1)
test "$host_free" -ge $((300 * gib)) || { echo 'Host free below 300 GiB' >&2; exit 1; }
test "$db_bytes" -le $((5 * gib)) || { echo 'Staging DB above 5 GiB budget' >&2; exit 1; }
test "$tmp_bytes" -le "$gib" || { echo 'Staging tmp above 1 GiB budget' >&2; exit 1; }
for name in kliper-engine-staging-mediamtx-1 kliper-engine-staging-postgres-1; do
  if docker inspect "$name" >/dev/null 2>&1; then
    log_path=$(docker inspect -f '{{.LogPath}}' "$name")
    if [ -n "$log_path" ] && [ -f "$log_path" ]; then
      bytes=$(stat -c %s "$log_path")
      test "$bytes" -le $((12 * 1024 * 1024)) || { echo "Staging log above 12 MiB: $name" >&2; exit 1; }
    fi
  fi
done
printf 'space_guard=pass host_free_bytes=%s db_bytes=%s tmp_bytes=%s\n' "$host_free" "$db_bytes" "$tmp_bytes"
