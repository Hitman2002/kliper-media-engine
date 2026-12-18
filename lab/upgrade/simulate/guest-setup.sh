#!/bin/bash
# Inside the disposable container only. Lays out the accepted installation the way
# lab/install/application.sh does, from the accepted APP medium in /mnt/app (same content and
# modes), then runs the real database.sh and starts the real units. No marker, no gateway.
[[ -f /.dockerenv && $EUID = 0 ]] || { echo 'container only' >&2; exit 99; }
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
bash /sim/identity.sh
app=/opt/kliper-lab private=/etc/kliper-lab
cd /mnt/app
sha256sum --quiet -c SHA256SUMS
umask 022
install -d -m755 "$app" "$app/bin" "$app/alpine" "$private"
install -m755 mtx/mediamtx "$app/bin/"
install -m644 runtime.sqfs runtime.json source.ts slot/gateway-01.json "$app/"
cp -r slot "$app/"
python3 -m venv "$app/venv"
py=$app/venv/bin/python
"$py" -I -m pip install -q --isolated --require-hashes --no-index --find-links=wheels -r control_plane/requirements-runtime.lock
site=$("$py" -I -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
cp -r control_plane lab "$site/"
cp -r control_plane "$app/"
ln -s /usr/lib/python3/dist-packages/gi "$site/gi"
systemd-sysusers /mnt/app/slot/kliper.conf
install -m644 slot/tmpfiles.conf /etc/tmpfiles.d/kliper-lab.conf
install -m644 slot/*.service /etc/systemd/system/
install -d /etc/polkit-1/rules.d
install -m644 slot/10-kliper-lab.rules /etc/polkit-1/rules.d/
install -m755 lab/install/*.sh "$app/"
sh lab/review/network-plan.sh > "$app/slot/network.sh"
umask 077
# credentials.py asks systemd-detect-virt, so its function is called directly.
(cd "$app" && "$py" -I -c 'from pathlib import Path; from lab.install.credentials import create; create(Path("/etc/kliper-lab"), Path("slot/mediamtx.yml.in").read_text())')
systemctl daemon-reload
env -i HOME=/root /bin/bash --noprofile --norc -p -- "$app/database.sh" --prepare-private-cluster
