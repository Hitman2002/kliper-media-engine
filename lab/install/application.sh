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
[[ $# = 1 && $1 = --stage-only ]] || fail 'usage: application.sh --stage-only'
cd /mnt/app
[[ $(findmnt -n -o FSTYPE -M "$PWD") = iso9660 ]]
sha256sum --quiet -c SHA256SUMS
# systemd-sysusers treats a relative path as a name to search for, so use the verified file
# by its absolute path and reject anything else there before the first write.
conf=/mnt/app/slot/kliper.conf
[[ -f $conf && ! -L $conf && $(realpath -e -- "$conf") = "$conf" ]] || fail 'kliper.conf location or type'
meta=$(stat -c '%u %a' -- "$conf") || fail 'kliper.conf metadata'
[[ ${meta% *} = 0 ]] && (( (8#${meta#* } & 8#022) == 0 )) || fail 'kliper.conf ownership or mode'
systemd-sysusers --dry-run "$conf" >/dev/null || fail 'kliper.conf is not accepted by systemd-sysusers'
[[ ! -e $app && ! -e $private && ! -e /var/lib/kl-pg ]]
for file in slot/*.service; do
 [[ ! -e /etc/systemd/system/${file##*/} ]]
done
while read -r kind name id rest; do
 if getent group "$name" || getent group "$id" || getent passwd "$name" || getent passwd "$id"; then exit 1; fi
done < "$conf"
umask 022
install -d -m755 "$app" "$app/bin" "$app/alpine" "$private"
install -m755 mtx/mediamtx "$app/bin/"
install -m644 runtime.sqfs runtime.json source.ts slot/gateway-01.json "$app/"
cp -r slot "$app/"
python3 -m venv "$app/venv"
py=$app/venv/bin/python
"$py" -I -m pip install --isolated --require-hashes --no-index --find-links=wheels -r control_plane/requirements-runtime.lock
"$py" -I -m pip check
site=$("$py" -I -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
cp -r control_plane lab "$site/"
cp -r control_plane "$app/"
# Expose only the distribution Gio bindings through the venv.
ln -s /usr/lib/python3/dist-packages/gi "$site/gi"
"$py" -I -c 'from gi.repository import Gio; from control_plane.app import create_app'
systemd-sysusers "$conf"
install -m644 slot/tmpfiles.conf /etc/tmpfiles.d/kliper-lab.conf
install -m644 slot/*.service /etc/systemd/system/
install -m644 slot/10-kliper-lab.rules /etc/polkit-1/rules.d/
install -m755 lab/install/*.sh "$app/"
sh lab/review/network-plan.sh > "$app/slot/network.sh"
umask 077
"$py" -I lab/install/credentials.py
systemctl daemon-reload
echo 'Staged only. No approval or service activation.'
