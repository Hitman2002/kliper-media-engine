#!/bin/bash
# --- guard: identical in every installer, checked by control_plane/tests/test_installation.py ---
# In POSIX mode exec, set, shift and source win over shell functions inherited from the caller.
# The installer then restarts itself with an empty environment.
POSIXLY_CORRECT=1
[[ ${1:-} = --clean-env ]] || exec /usr/bin/env -i HOME=/root /bin/bash -p -- "${BASH_SOURCE[0]}" --clean-env "$@"
set -euo pipefail
shift
unset POSIXLY_CORRECT
fail() { /usr/bin/printf 'installer guard: %s\n' "$1" >&2; exit 70; }
guard=$(/usr/bin/realpath -e -- "${BASH_SOURCE[0]}") || fail 'installer path'
guard=${guard%/*}/guest.sh
[[ -f $guard && ! -L $guard && -r $guard ]] || fail 'guest.sh is missing or not a regular file'
meta=$(/usr/bin/stat -c '%u %a' -- "$guard") || fail 'guest.sh metadata'
[[ ${meta% *} = 0 ]] && (( (8#${meta#* } & 8#022) == 0 )) || fail 'guest.sh ownership or mode'
sum=$(/usr/bin/sha256sum -- "$guard") || fail 'guest.sh is unreadable'
[[ ${sum%% *} = d4e36974c96999c284506da0466b24da4d8fd199bbb11ae41f2f027b5dbbdc53 ]] || fail 'guest.sh content differs'
unset -f require_guest
source "$guard" || fail 'guest.sh did not load'
[[ $(type -t require_guest) = function ]] || fail 'guest check is missing'
require_guest || fail 'this is not the approved guest'
# --- end guard ---
[[ $# = 1 && $1 = --prepare-empty-slot ]] || fail 'usage: runtime.sh --prepare-empty-slot'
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
