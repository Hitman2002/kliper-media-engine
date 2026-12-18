set -u
export PATH=/usr/sbin:/usr/bin
mkdir -p /opt/kliper-lab/venv/bin /etc/kliper-lab /etc/systemd/system /tmp/twin
printf '#!/bin/sh\nexit 0\n' > /opt/kliper-lab/venv/bin/python
cat > /usr/bin/systemctl <<'T'
#!/bin/sh
echo "$@" >> /tmp/actions
case "$1" in
 show) case "$*" in *MainPID*) echo 0;; *) echo inactive;; esac;;
 list-jobs) test ! -e /tmp/jobsfail || exit 1;;
 is-active) for a; do u=$a; done; test ! -e /tmp/twin/down-$u;;
 stop) shift; for u; do : > /tmp/twin/down-$u; echo "stop $u" >>/tmp/twin/log; done;;
 start) test ! -e /tmp/twin/broken-$2 && rm -f /tmp/twin/down-$2; echo "start $2" >>/tmp/twin/log;;
esac
T
printf '#!/bin/sh\ncat /tmp/twin/udp 2>/dev/null; true\n' > /usr/sbin/ip
printf '#!/bin/sh\ncat /tmp/twin/leases 2>/dev/null || echo 0\n' > /usr/sbin/runuser
chmod +x /usr/bin/systemctl /usr/sbin/ip /usr/sbin/runuser /opt/kliper-lab/venv/bin/python
app=/opt/kliper-lab
site=$app/venv/lib/python3.12/site-packages
mkdir -p "$site"
umask 022
cd /old
cp -r slot "$app/"
cp -r control_plane "$app/"
cp -r control_plane "$site/"
install -m644 slot/*.service /etc/systemd/system/
cp -r /package /tmp/p
cd /tmp/p
U=/tmp/p/upgrade.sh
run(){ echo "== $1"; bash "$U" "$2"; echo "rc=$? down=$(find /tmp/twin -name 'down-*'|wc -l) reloads=$(grep -c daemon-reload /tmp/actions)"; }
touch /tmp/actions
targets=$(cut -d' ' -f4 MANIFEST)
stat -c '%u %a %n' $targets
run installed-check check
run installed-apply apply
chmod 644 $targets
file=/opt/kliper-lab/control_plane/unit_broker.py
echo x >> "$file"
run foreign-check check
run foreign-apply apply
install -m644 /old/control_plane/unit_broker.py "$file"
echo x >> unit_broker.py
run tamper apply
cp /package/unit_broker.py .
echo 'exit 1' >/usr/sbin/ip
touch /tmp/jobsfail
run failed-probes apply
echo 'exit 0' >/usr/sbin/ip
rm /tmp/jobsfail
run repeat apply
run rollback rollback
echo 0000000000000000000000000000000000000000 > SOURCE_SHA
sha256sum MANIFEST SOURCE_SHA systemd_slot.py unit_broker.py kliper-gw@01.service upgrade.sh >SHA256SUMS
run wrong-new-sha check
cp /package/{SOURCE_SHA,SHA256SUMS} .
mv /usr/bin/mv /usr/bin/mv.real
cat >/usr/bin/mv <<'EOF'
#!/bin/sh
if [ -f /tmp/interrupt ] && [ "$4" = /opt/kliper-lab/control_plane/systemd_slot.py ]; then kill -KILL "$PPID"; exit 1; fi
exec /usr/bin/mv.real "$@"
EOF
chmod +x /usr/bin/mv
touch /tmp/interrupt
run interrupted apply
rm /tmp/interrupt
run recovery rollback
while read -r old new src dest; do echo "$old  $dest"; done <MANIFEST|sha256sum -c -
echo "backup/APPLIED after rollback:"
cat /var/lib/kliper-upgrade/*/APPLIED
