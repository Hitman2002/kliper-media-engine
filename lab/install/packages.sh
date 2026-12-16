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
[[ $# = 0 || ( $# = 1 && $1 = --install-dependencies ) ]] || fail 'usage: packages.sh [--install-dependencies]'
cd /mnt/deps
[[ $(findmnt -n -o FSTYPE -M "$PWD") = iso9660 ]]
sha256sum --quiet -c SHA256SUMS
python3 -I provenance.py . | cmp - manifest.tsv
[[ $(sha256sum /var/lib/dpkg/status | cut -d' ' -f1) = "$(cat guest-status.sha256)" ]]
[[ ! -e /etc/postgresql-common && ! -e /etc/postgresql && ! -e /var/lib/postgresql ]]
work=$(mktemp -d /var/tmp/kl-apt.XXXXXXXX)
chmod 755 "$work"
mkdir -p "$work/lists/partial" "$work/empty"
echo 'deb [trusted=yes] file:/mnt/deps/debs ./' > "$work/sources.list"
apt_local() {
 apt-get -o Dir::Etc::sourcelist="$work/sources.list" -o Dir::Etc::sourceparts="$work/empty" \
  -o Dir::State::lists="$work/lists" -o Dir::Cache::pkgcache="" -o Dir::Cache::srcpkgcache="" \
  --no-remove --no-install-recommends "$@"
}
apt_local update --error-on=any
pg=18.7-1.pgdg24.04+5
packages=(postgresql-18=$pg postgresql-client-18=$pg postgresql-common postgresql-client-common libpq5 python3-gi gir1.2-glib-2.0 polkitd nftables curl ffmpeg mpv alsa-utils python3-venv python3-pip dbus binutils util-linux)
apt_local -s install "${packages[@]}" > "$work/plan"
diff <(grep '^Inst ' offline.sim | awk '{print $2}' | sort) <(grep '^Inst ' "$work/plan" | awk '{print $2}' | sort)
[[ $# = 1 ]] || exit 0
install -d -m755 /etc/postgresql-common
echo 'create_main_cluster = false' > /etc/postgresql-common/createcluster.conf
chmod 644 /etc/postgresql-common/createcluster.conf
umask 022
export DEBIAN_FRONTEND=noninteractive
apt_local -o Dpkg::Options::=--force-confold -y install "${packages[@]}"
[[ -z $(pg_lsclusters -h) && $(dpkg-query -W -f='${Version}' postgresql-18) = "$pg" ]]
