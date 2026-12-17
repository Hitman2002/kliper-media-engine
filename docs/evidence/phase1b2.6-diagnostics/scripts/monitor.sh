K=/etc/kliper-lab; ID=$(cat /root/channel.id); C=http://127.0.0.1:18081/api/v1/channels/$ID/status
st() { curl -s -m5 -K $K/monitor.curl -w ' http=%{http_code} t=%{time_total}' $C | sed -E 's/"(runtime_generation|applied_revision|confirmed_generation|quarantine[a-z_]*)":[^,}]*,?//g'; echo; }
echo "--- reader unit as shipped (no stream published)"
systemctl start kliper-reader; sleep 4; systemctl show kliper-reader -p ActiveState -p Result -p ExecMainStatus | tr '\n' ' '; echo
echo "--- reader unit with a wrong password"
printf 'machine 10.63.2.1 login preview password wrong\n' > /root/wrong.netrc; chmod 600 /root/wrong.netrc
systemd-run -q --wait --pipe --collect -p User=kl-reader -p NetworkNamespacePath=/run/netns/kl-reader -p LoadCredential=reader:/root/wrong.netrc sh -c '/usr/bin/curl --fail --silent --show-error --netrc-file $CREDENTIALS_DIRECTORY/reader --output /dev/null -w "shipped code=%{http_code} " http://10.63.2.1:8888/ch01/index.m3u8; echo rc=$?; /usr/bin/curl --fail --location --silent --show-error --netrc-file $CREDENTIALS_DIRECTORY/reader --output /dev/null -w "with-location code=%{http_code} " http://10.63.2.1:8888/ch01/index.m3u8; echo rc=$?' 2>&1
echo "--- supervisor stopped: status must lose reliability"; st
systemctl stop kliper-supervisor; sleep 20; st
systemctl start kliper-supervisor; sleep 12; st
echo "--- restart of each control service"
for u in broker authority api mtx; do systemctl restart kliper-$u; sleep 12; echo "$u $(systemctl is-active kliper-$u)"; st; done
echo "--- database restart"
systemctl restart kliper-db; sleep 45; for u in db api authority broker supervisor mtx; do echo "$u $(systemctl show kliper-$u -p ActiveState -p NRestarts --value | tr '\n' ' ')"; done; st
curl -s -m5 -w ' http=%{http_code}\n' http://127.0.0.1:18081/health/ready
journalctl -b --since -3min -p info -u kliper-supervisor -u kliper-authority -u kliper-broker --no-pager | grep -E 'event=|Error|Traceback|Fail' | sed -E 's/^.{16}[^:]+: //' | sort | uniq -c | head -20
systemctl show kliper-gw@01 -p MainPID -p ActiveState | tr '\n' ' '; echo
