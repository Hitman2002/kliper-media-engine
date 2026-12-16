#!/bin/bash
source "$(dirname "$0")/guest.sh"
[[ ${1:-} = --prepare-empty-slot ]]
cd "$app"
if mountpoint -q alpine; then exit 1; fi
for ns in kl-mtx kl-reader kl-gw01; do [[ ! -e /run/netns/$ns ]]; done
systemd-tmpfiles --create /etc/tmpfiles.d/kliper-lab.conf
mount -t squashfs -o loop,ro,nosuid,nodev runtime.sqfs alpine
venv/bin/python -I - <<'PY'
from pathlib import Path
from lab.review.artifact_check import inventory
if inventory(Path("alpine")) != "7aff1ed1fb11a1802b41e4ea153d5405de92e805ff3340e8d05db0b32e5fa956":
    raise SystemExit("unexpected rootfs")
PY
install -m640 -o kl-supervisor -g kl-gw01 "$private/publish" /run/kliper-lab/ch01/input/
install -m600 -o kl-mtx -g kl-mtx "$private/mediamtx.yml" /run/kliper-lab/mtx/
# systemd 255 looks up ExecStart outside RootDirectory during verify only.
unshare --mount --propagation private bash -ec 'mount --bind /opt/kliper-lab/alpine/usr/local/bin /usr/local/bin; systemd-analyze verify /etc/systemd/system/kliper-*.service'
cd slot
bash -eu network.sh
