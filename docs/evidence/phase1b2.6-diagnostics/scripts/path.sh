cp /mnt/diag/path.py /run/kp/; chmod 644 /run/kp/path.py
for s in broker:kl-ipc,kl-proof authority:kl-db,kl-proof supervisor:kl-db,kl-ipc,kl-gw01; do
  u=${s%:*}; P=$(systemctl show kliper-$u -p MainPID --value); echo "== $u"
  nsenter -t $P -m -n setpriv --reuid=kl-$u --regid=kl-$u --groups=${s#*:} /opt/kliper-lab/venv/bin/python -I /run/kp/path.py $u
done
ls /run/kliper-lab/ch01/input; systemctl show kliper-gw@01 -p MainPID -p ActiveState | tr '\n' ' '; echo; systemctl list-jobs --no-legend | wc -l
