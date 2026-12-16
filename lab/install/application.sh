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
