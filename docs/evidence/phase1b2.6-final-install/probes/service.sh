# Freshness, latency, R-4 reader behaviour and documented restarts. Gateway stays stopped.
K=/etc/kliper-lab; ID=$(cat /root/channel.id); C=http://127.0.0.1:18081/api/v1/channels/$ID/status
st() { curl -s -m5 -K $K/monitor.curl -w ' http=%{http_code} t=%{time_total}' $C | sed -E 's/"(runtime_generation|applied_revision|confirmed_generation|quarantine[a-z_]*)":[^,}]*,?//g'; echo; }
echo "--- latency, 30 samples of status"
for i in $(seq 30); do curl -s -o /dev/null -m5 -K $K/monitor.curl -w '%{time_total}\n' $C; sleep 0.5; done | sort -n | awk '{a[NR]=$1} END {print "n="NR" min="a[1]" median="a[int(NR/2)]" max="a[NR]}'
echo "--- freshness over 30 s"
for i in 1 2 3 4 5 6; do st; sleep 5; done
echo "--- reader unit, nothing published"
systemctl start kliper-reader; sleep 6; systemctl show kliper-reader -p ActiveState -p Result -p ExecMainStatus | tr '\n' ' '; echo
journalctl -u kliper-reader -o cat --no-pager | tail -3; systemctl reset-failed kliper-reader
echo "--- reader command with a wrong password"
printf 'machine 10.63.2.1 login preview password wrong\n' > /root/wrong.netrc; chmod 600 /root/wrong.netrc
systemd-run -q --wait --pipe --collect -p User=kl-reader -p NetworkNamespacePath=/run/netns/kl-reader -p LoadCredential=reader:/root/wrong.netrc sh -c '/usr/bin/curl --fail --location --max-redirs 3 --silent --show-error --netrc-file $CREDENTIALS_DIRECTORY/reader --output /dev/null -w "code=%{http_code} " http://10.63.2.1:8888/ch01/index.m3u8; echo rc=$?' 2>&1
rm /root/wrong.netrc
echo "--- supervisor stopped: status must lose reliability"
systemctl stop kliper-supervisor; sleep 20; st
systemctl start kliper-supervisor; sleep 12; st
echo "--- restart of each control service"
for u in broker authority api mtx; do systemctl restart kliper-$u; sleep 12; echo "$u $(systemctl is-active kliper-$u)"; st; done
echo "--- database restart"
systemctl restart kliper-db; sleep 45; for u in db api authority broker supervisor mtx; do echo "$u $(systemctl show kliper-$u -p ActiveState -p NRestarts --value | tr '\n' ' ')"; done; st
curl -s -m5 -w ' http=%{http_code}\n' http://127.0.0.1:18081/health/ready
systemctl show kliper-gw@01 -p MainPID -p ActiveState | tr '\n' ' '; echo
