K=/etc/kliper-lab; cp /mnt/diag/sock.py /run/kp/
echo "supervisor-with-unit-groups: $(setpriv --reuid=kl-supervisor --regid=kl-supervisor --groups=kl-ipc,kl-db,kl-gw01 /usr/bin/python3 -I /run/kp/sock.py seq /run/kl-broker/unit.sock '{}')"
echo "broker-with-unit-groups: $(setpriv --reuid=kl-broker --regid=kl-broker --groups=kl-ipc,kl-proof /usr/bin/python3 -I /run/kp/sock.py seq /run/kl-authority/check.sock '{}')"
for ns in kl-gw01 kl-mtx kl-reader; do echo "$ns $(ip netns exec $ns sysctl net.ipv4.ip_forward net.ipv6.conf.all.disable_ipv6 | tr '\n' ' ')"; done
U=http://10.63.2.1:8888/ch01/index.m3u8
ip netns exec kl-reader curl -s -m5 -D - -o /dev/null $U | grep -iE '^(HTTP|location|set-cookie)' 
for c in "" "-u preview:wrong"; do echo "follow[$c] $(ip netns exec kl-reader curl -s -L -m8 -c /dev/null -b /dev/null -o /dev/null -w '%{http_code} %{num_redirects} %{url_effective}' $c $U)"; done
P="runuser -u postgres -- /usr/lib/postgresql/18/bin/psql -X -x -h /run/kl-pg -p 55432 kliper"
$P -c "select has_table_privilege('kl_auditor','lifecycle.audit','INSERT') i, has_table_privilege('kl_auditor','lifecycle.audit','UPDATE') u, has_table_privilege('kl_auditor','lifecycle.audit','DELETE') d, has_table_privilege('kl_auditor','public.channel_audit','SELECT') base"
$P -c 'table lifecycle.runtime' -c 'table lifecycle.host'
