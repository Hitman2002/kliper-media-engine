# docs/lab-installation.md section 6, as written.
set -eu; umask 077
systemctl stop kliper-api kliper-supervisor kliper-broker kliper-authority kliper-mtx
B=$(mktemp -d /root/kl-private.XXXXXXXX); echo $B > /root/backup.dir
runuser -u postgres -- /usr/lib/postgresql/18/bin/pg_dump -Fc -h /run/kl-pg -p 55432 kliper > "$B/check.dump"
/usr/lib/postgresql/18/bin/pg_restore -l "$B/check.dump" >/dev/null; echo dump-ok
systemctl stop kliper-db
tar -C / -cpf "$B/cold.tar" var/lib/kl-pg etc/kliper-lab
(cd "$B"; sha256sum cold.tar check.dump > SHA256SUMS); echo backup-ok
(cd "$B"; sha256sum -c SHA256SUMS)
mv /var/lib/kl-pg "$B/later-data"
mv /etc/kliper-lab "$B/later-config"
tar -C / --numeric-owner -xpf "$B/cold.tar"
for f in guest.json verified-artifact; do if test -f "/etc/kliper-lab/$f"; then mv "/etc/kliper-lab/$f" "$B/$f"; fi; done
bash /opt/kliper-lab/database.sh --prepare-private-cluster
systemctl start kliper-api kliper-mtx kliper-authority kliper-broker kliper-supervisor
sleep 12
curl -fsS http://127.0.0.1:18081/health/ready; echo
curl -fsS -K /etc/kliper-lab/monitor.curl http://127.0.0.1:18081/api/v1/channels/$(cat /root/channel.id)/status; echo
