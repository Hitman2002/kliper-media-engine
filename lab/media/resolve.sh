#!/bin/bash
# No host lists, package status, overrides or installation. Run as ordinary user.
set -euo pipefail
[[ $EUID != 0 ]]
root=$(realpath "$1")
cd "$root"
export APT_CONFIG=$root/apt.conf LC_ALL=C
mkdir -p empty lists/partial archives/partial
cat > apt.conf <<CONF
Dir::Etc "$root";
Dir::Etc::main "empty/absent";
Dir::Etc::parts "empty";
Dir::Etc::sourceparts "empty";
Dir::Etc::sourcelist "sources.list";
Dir::Etc::preferencesparts "empty";
Dir::State "$root";
Dir::State::status "$root/guest-dpkg-status";
Dir::Cache "$root";
Dir::Log "$root";
Acquire::Languages "none";
APT::Architecture "amd64";
CONF
pg=18.7-1.pgdg24.04+5
packages=(postgresql-18=$pg postgresql-client-18=$pg postgresql-common postgresql-client-common libpq5 python3-gi gir1.2-glib-2.0 polkitd nftables curl ffmpeg mpv alsa-utils python3-venv python3-pip dbus binutils util-linux)
if [[ $2 == online ]]; then
 curl -fsS https://www.postgresql.org/media/keys/ACCC4CF8.asc | gpg --batch --yes --dearmor -o pgdg.gpg
 [[ $(gpg --show-keys --with-colons pgdg.gpg | awk -F: '/^fpr:/{print $10;exit}') == B97B0AFCAA1A47F044F244A07FCC7D46ACCC4CF8 ]]
 echo "deb [signed-by=$root/pgdg.gpg] https://apt.postgresql.org/pub/repos/apt noble-pgdg main" > sources.list
 for suite in noble noble-updates noble-security; do
 echo "deb [signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] https://archive.ubuntu.com/ubuntu $suite main universe" >> sources.list
 done
elif [[ $2 == offline ]]; then
 echo "deb [trusted=yes] file:$root/debs ./" > sources.list
else exit 2; fi
apt-get update --error-on=any
apt-get -s --no-remove --no-install-recommends install "${packages[@]}" > "$2.sim"
if [[ $2 == online ]]; then
 apt-get --print-uris --download-only -y --no-remove --no-install-recommends install "${packages[@]}" > urls
 apt-get --download-only -y --no-remove --no-install-recommends install "${packages[@]}"
fi
