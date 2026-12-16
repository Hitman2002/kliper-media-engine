#!/bin/bash
source "$(dirname "$0")/guest.sh"
[[ ${1:-} = --stage-only ]]
cd /mnt/app
[[ $(findmnt -n -o FSTYPE -M "$PWD") = iso9660 ]]
sha256sum --quiet -c SHA256SUMS
[[ ! -e $app && ! -e $private && ! -e /var/lib/kl-pg ]]
for file in slot/*.service; do
 [[ ! -e /etc/systemd/system/${file##*/} ]]
done
while read -r kind name id rest; do
 if getent group "$name" || getent group "$id" || getent passwd "$name" || getent passwd "$id"; then exit 1; fi
done < slot/kliper.conf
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
systemd-sysusers ./slot/kliper.conf
install -m644 slot/tmpfiles.conf /etc/tmpfiles.d/kliper-lab.conf
install -m644 slot/*.service /etc/systemd/system/
install -m644 slot/10-kliper-lab.rules /etc/polkit-1/rules.d/
install -m755 lab/install/*.sh "$app/"
sh lab/review/network-plan.sh > "$app/slot/network.sh"
umask 077
"$py" -I lab/install/credentials.py
systemctl daemon-reload
echo 'Staged only. No approval or service activation.'
