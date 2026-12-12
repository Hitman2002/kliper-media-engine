#!/usr/bin/env bash
# Read-only guard. Run immediately before any approved Compose start.
set -euo pipefail

root=/srv/kliper-engine-staging
image="$root/volumes/dvr-100g.ext4"
dvr="$root/dvr"
min_free=$((300 * 1024 * 1024 * 1024))
image_size=$((100 * 1024 * 1024 * 1024))

test "$(realpath "$root")" = "$root"
test -f "$image" && test ! -L "$image"
test "$(stat -c %s "$image")" -eq "$image_size"
allocated=$(( $(stat -c %b "$image") * 512 ))
test "$allocated" -ge $((99 * 1024 * 1024 * 1024))
mountpoint -q "$dvr"
test "$(findmnt -n -o FSTYPE --target "$dvr")" = ext4
source=$(findmnt -n -o SOURCE --target "$dvr")
case "$source" in /dev/loop*) ;; *) exit 1 ;; esac
losetup -j "$image" | grep -Fq "$source"
test "$(df -B1 --output=avail / | tail -n 1 | tr -d ' ')" -ge "$min_free"
test -f "$root/config/secrets/postgres_password"
test ! -L "$root/config/secrets/postgres_password"
test "$(stat -c %a "$root/config/secrets/postgres_password")" = 400
test "$(stat -c %u "$dvr")" = 20050
test "$(stat -c %g "$dvr")" = 20050

if ss -H -lun | awk '{print $4}' | grep -Eq '(^|:)11020$'; then
  echo 'UDP 11020 already has a listener' >&2
  exit 1
fi
if ss -H -ltn | awk '{print $4}' | grep -Eq '(^|:)18888$'; then
  echo 'TCP 18888 already has a listener' >&2
  exit 1
fi
echo 'Preflight passed: DVR mount, allocated cap, host reserve, secret and ports.'
