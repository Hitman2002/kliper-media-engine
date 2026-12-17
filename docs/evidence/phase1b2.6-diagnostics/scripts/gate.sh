cp /mnt/diag/gate.py /run/kp/; chmod 644 /run/kp/gate.py
for s in api:kl-db broker:kl-ipc,kl-proof authority:kl-db,kl-proof; do
  u=${s%:*}; P=$(systemctl show kliper-$u -p MainPID --value); echo "== $u"
  nsenter -t $P -m -n setpriv --reuid=kl-$u --regid=kl-$u --groups=${s#*:} /opt/kliper-lab/venv/bin/python -I /run/kp/gate.py
done
ls /etc/kliper-lab/guest.json /etc/kliper-lab/verified-artifact 2>/dev/null | wc -l
