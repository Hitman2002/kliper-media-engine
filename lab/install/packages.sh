#!/bin/bash
source "$(dirname "$0")/guest.sh"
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
[[ ${1:-} = --install-dependencies ]] || exit 0
install -d -m755 /etc/postgresql-common
echo 'create_main_cluster = false' > /etc/postgresql-common/createcluster.conf
chmod 644 /etc/postgresql-common/createcluster.conf
umask 022
export DEBIAN_FRONTEND=noninteractive
apt_local -o Dpkg::Options::=--force-confold -y install "${packages[@]}"
[[ -z $(pg_lsclusters -h) && $(dpkg-query -W -f='${Version}' postgresql-18) = "$pg" ]]
