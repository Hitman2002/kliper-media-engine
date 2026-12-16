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
