#!/bin/bash -p
# --- guard: identical in every installer, checked by control_plane/tests/test_installation.py ---
# Trust boundary. No argument, variable or function name from the caller is believed. The only
# proof of a clean process is what the kernel recorded when it started: an environment of
# exactly HOME=/root and this exact command line. Until that holds, only keywords, assignments,
# redirections and exec are used, so nothing needs a command lookup that an inherited function
# could take over. An abort is an expansion error, which no function can intercept.
POSIXLY_CORRECT=1
kl_stop=
kl_x=${BASH_VERSION:?installer guard: run this with bash}
kl_self=${BASH_SOURCE[0]:?installer guard: run this as a file}
[[ $kl_self = "$0" ]] || kl_x=${kl_stop:?installer guard: do not source an installer}
kl_x="$kl_self$*"
[[ $kl_x != *$'\n'* ]] || kl_x=${kl_stop:?installer guard: newline in the path or an argument}
IFS=
kl_want="/bin/bash--noprofile--norc-p--$kl_self$*"
IFS=$' \t\n'
[[ -r /proc/$$/environ && -r /proc/$$/cmdline ]] || kl_x=${kl_stop:?installer guard: /proc is required}
{ kl_env=$(</proc/$$/environ) kl_cmd=$(</proc/$$/cmdline); } 2>/dev/null
if [[ $kl_env != HOME=/root || $kl_cmd != "$kl_want" ]]; then
 exec /usr/bin/env -i HOME=/root /bin/bash --noprofile --norc -p -- "$kl_self" "$@"
 kl_stop=
 kl_x=${kl_stop:?installer guard: could not restart in a clean environment}
fi
set -euo pipefail
unset POSIXLY_CORRECT kl_stop kl_x kl_self kl_want kl_env kl_cmd
fail() { /usr/bin/printf 'installer guard: %s\n' "$1" >&2; exit 70; }
guard=$(/usr/bin/realpath -e -- "${BASH_SOURCE[0]}") || fail 'installer path'
guard=${guard%/*}/guest.sh
[[ -f $guard && ! -L $guard && -r $guard ]] || fail 'guest.sh is missing or not a regular file'
meta=$(/usr/bin/stat -c '%u %a' -- "$guard") || fail 'guest.sh metadata'
[[ ${meta% *} = 0 ]] && (( (8#${meta#* } & 8#022) == 0 )) || fail 'guest.sh ownership or mode'
sum=$(/usr/bin/sha256sum -- "$guard") || fail 'guest.sh is unreadable'
[[ ${sum%% *} = 8ecc65df6e5e8b84bbf89adcc9e97c0540d75e2ae8094de75a3bf20c3cb9df03 ]] || fail 'guest.sh content differs'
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
