# Negative checks. No gateway, no Start request, no marker, no SRT source.
install -d -m755 /run/kp; install -m644 /root/checks/sock.py /run/kp/sock.py; install -m644 /root/checks/gate.py /run/kp/gate.py
K=/etc/kliper-lab; API=http://127.0.0.1:18081/api/v1; ID=$(cat /root/channel.id); PY=/usr/bin/python3
t() { n=$1; want=$2; shift 2; got=$("$@" 2>&1 | tr '\n' ' ' | head -c 160); if echo "$got" | grep -Eq -- "$want"; then echo "PASS $n"; else echo "FAIL $n :: want[$want] got[$got]"; fi; }
as() { u=$1; shift; setpriv --reuid=$u --regid=$u --init-groups "$@"; }
# run with the supplementary groups that the unit really has
like() { s=$1; shift; P=$(systemctl show kliper-$s -p MainPID --value); g=$(awk '/^Groups:/{$1=""; print}' /proc/$P/status | xargs | tr ' ' ,); setpriv --reuid=kl-$s --regid=kl-$s ${g:+--groups=$g} "$@"; }
code() { curl -s -m5 -o /dev/null -w '%{http_code}' "$@"; }
echo "--- api"
t no-token '^401' code $API/channels
t bad-token '^401' code -H 'Authorization: Bearer 00' $API/channels
t monitor-read '^200' code -K $K/monitor.curl $API/channels
t monitor-write '^403' code -K $K/monitor.curl -H 'Content-Type: application/json' -d '{}' $API/channels
t monitor-stop '^403' code -K $K/monitor.curl -X POST $API/channels/$ID/stop
t stop-without-markers '^501' code -K $K/manage.curl -X POST -H 'Idempotency-Key: 6f0f6a43-1111-4222-8333-944445555666' $API/channels/$ID/stop
t operations-without-markers '^501' code -K $K/manage.curl $API/operations/6f0f6a43-1111-4222-8333-944445555666
t api-loopback-only '^127.0.0.1:18081 $' sh -c "ss -Hltn 'sport = :18081' | awk '{print \$4}'"
echo "--- sockets"
AP=$(systemctl show kliper-api -p MainPID --value); AG=$(awk '/^Groups:/{$1=""; print}' /proc/$AP/status | xargs | tr ' ' ,); echo "api unit groups: $AG"
for s in "stream /run/dbus/system_bus_socket" "seq /run/kl-broker/unit.sock" "seq /run/kl-authority/check.sock"; do
  t "api-unit-cannot-open ${s#* }" '^error' nsenter -t $AP -m setpriv --reuid=kl-api --regid=kl-api --groups=$AG $PY -I /run/kp/sock.py $s
done
t broker-rejects-root closed-without-reply $PY -I /run/kp/sock.py seq /run/kl-broker/unit.sock '{}'
t broker-answers-supervisor refused like supervisor $PY -I /run/kp/sock.py seq /run/kl-broker/unit.sock '{}'
t authority-rejects-root closed-without-reply $PY -I /run/kp/sock.py seq /run/kl-authority/check.sock '{}'
t authority-answers-broker refused like broker $PY -I /run/kp/sock.py seq /run/kl-authority/check.sock '{}'
for u in kl-api kl-mtx kl-reader kl-source kl-gw01; do t "$u-no-broker" '^error' as $u $PY -I /run/kp/sock.py seq /run/kl-broker/unit.sock '{}'; done
echo "--- secrets"
for u in kl-api kl-supervisor kl-broker kl-authority kl-mtx kl-reader kl-source kl-gw01; do
  t "$u-cannot-read-etc-secrets" '^0 ' sh -c "c=0; for f in $K/*; do setpriv --reuid=$u --regid=$u --init-groups cat \$f >/dev/null 2>&1 && c=\$((c+1)); done; echo \$c"
done
for u in kl-mtx kl-reader kl-source kl-gw01 kl-broker; do t "$u-cannot-read-unit-credentials" '^0 ' sh -c "c=0; for f in /run/credentials/kliper-*/*; do setpriv --reuid=$u --regid=$u --init-groups cat \$f >/dev/null 2>&1 && c=\$((c+1)); done; echo \$c"; done
for u in api authority supervisor; do for o in api authority supervisor; do [ $u = $o ] || t "kl-$u-cannot-read-$o-credentials" '^0 ' sh -c "c=0; for f in /run/credentials/kliper-$o.service/*; do setpriv --reuid=kl-$u --regid=kl-$u --init-groups cat \$f >/dev/null 2>&1 && c=\$((c+1)); done; echo \$c"; done; done
t gw-cannot-read-supervisor-key 'Permission denied' as kl-gw01 cat $K/supervisor.key
t gw-cannot-read-mtx-config 'Permission denied' as kl-gw01 cat /run/kliper-lab/mtx/mediamtx.yml
echo "--- database"
q() { PGPASSFILE=/dev/null /usr/lib/postgresql/18/bin/psql -X -Atq "$(cat $K/$1.dsn)" -v ON_ERROR_STOP=1 -c "$2"; }
S="runuser -u postgres -- /usr/lib/postgresql/18/bin/psql -X -At -h /run/kl-pg -p 55432 kliper"
t api-no-base-table 'permission denied' q api 'select * from public.channels'
t api-no-queue-write 'permission denied' q api 'delete from lifecycle.operations'
t api-no-certify 'permission denied|does not exist' q api 'select lifecycle.certify_vacant()'
t api-no-advisory-lock 'permission denied' q api 'select pg_advisory_lock(1,1)'
t api-no-create 'permission denied' q api 'create table lifecycle.x(i int)'
t supervisor-no-base-table 'permission denied' q supervisor 'select * from public.channels'
t authority-no-queue 'permission denied' q authority 'select * from lifecycle.queue'
t auditor-no-write '^f\|f\|f\|f $' $S -c "select has_table_privilege('kl_auditor','lifecycle.audit','INSERT'),has_table_privilege('kl_auditor','lifecycle.audit','UPDATE'),has_table_privilege('kl_auditor','lifecycle.audit','DELETE'),has_table_privilege('kl_auditor','public.channel_audit','SELECT')"
t owner-role-not-inherited 'permission denied' q migrator 'select * from public.channels'
t no-tcp '^0 ' sh -c "ss -Hltn 'sport = :55432' | wc -l"
for u in kl-broker kl-mtx kl-gw01 kl-reader kl-source; do t "$u-no-db-socket" 'Permission denied' as $u /usr/lib/postgresql/18/bin/psql -h /run/kl-pg -p 55432 kliper -c 'select 1'; done
t peer-superuser-only-postgres 'authentication failed|rejects|no pg_hba' /usr/lib/postgresql/18/bin/psql -X -h /run/kl-pg -p 55432 -U postgres kliper -c 'select 1'
echo "--- polkit (checks only, nothing is sent to systemd)"
setpriv --reuid=kl-broker --regid=kl-broker --init-groups sleep 30 & BP=$!
setpriv --reuid=kl-api --regid=kl-api --init-groups sleep 30 & AQ=$!
sleep 1
pk() { p=$1; pkcheck --action-id org.freedesktop.systemd1.manage-units --process $p,$(awk '{print $22}' /proc/$p/stat),$(stat -c %u /proc/$p) --detail unit $2 --detail verb $3 >/dev/null 2>&1; echo rc=$?; }
t broker-may-start-slot01 'rc=0' pk $BP kliper-gw@01.service start
t broker-may-stop-slot01 'rc=0' pk $BP kliper-gw@01.service stop
t broker-not-restart 'rc=[1-9]' pk $BP kliper-gw@01.service restart
t broker-not-slot02 'rc=[1-9]' pk $BP kliper-gw@02.service start
t broker-not-other-unit 'rc=[1-9]' pk $BP kliper-db.service stop
t api-not-slot01 'rc=[1-9]' pk $AQ kliper-gw@01.service start
t broker-real-denial 'denied|authentication required|not authorized' as kl-broker systemctl --no-ask-password stop kliper-mtx.service
kill $BP $AQ
echo "--- network"
U=http://10.63.2.1:8888/ch01/index.m3u8
h() { ip netns exec kl-reader curl -s -L --max-redirs 3 -c /dev/null -b /dev/null -m8 -o /dev/null -w '%{http_code}' "$@" $U; }
t mtx-listeners '8888.*8890|8890.*8888' sh -c "ip netns exec kl-mtx ss -Hlntu | awk '{print \$5}' | tr '\n' ' '"
t hls-without-credentials '^401' h
t hls-wrong-password '^401' h -u preview:wrong
t hls-authenticated-no-stream '^404' h --netrc-file $K/reader.netrc
t reader-other-port '^000' ip netns exec kl-reader curl -s -m3 -o /dev/null -w '%{http_code}' http://10.63.2.1:9997/
t gw-cannot-read-hls '^000' ip netns exec kl-gw01 curl -s -m3 -o /dev/null -w '%{http_code}' $U
for ns in kl-gw01 kl-mtx kl-reader; do
  t "$ns-no-external-route" 'unreachable' ip -n $ns route get 1.1.1.1
  t "$ns-no-forwarding" '= 0' ip netns exec $ns sysctl net.ipv4.ip_forward
  t "$ns-ipv6-off" '= 1' ip netns exec $ns sysctl net.ipv6.conf.all.disable_ipv6
done
t main-netns-loopback-only '^lo $' sh -c "ls /sys/class/net"
t main-netns-no-media-ports '^0 ' sh -c "ss -Hlntu | grep -cE ':(8888|8890|12020) '"
echo "--- slot 01"
t gateway-stopped 'MainPID=0 .*ActiveState=inactive' systemctl show kliper-gw@01 -p MainPID -p ActiveState
t no-jobs '^0 ' sh -c 'systemctl list-jobs --no-legend | wc -l'
t udp-12020-free '^0 ' sh -c "ip netns exec kl-gw01 ss -H -lun 'sport = :12020' | wc -l"
t no-cgroup '^absent|populated 0' sh -c 'f=/sys/fs/cgroup/system.slice/system-kliper\\x2dgw.slice/kliper-gw@01.service/cgroup.events; cat $f 2>/dev/null || cat /sys/fs/cgroup/system.slice/kliper-gw@01.service/cgroup.events 2>/dev/null || echo absent'
t empty-runtime-lease '^1\|0 $' $S -c 'select count(*), count(*) filter (where runtime_generation is not null or runtime_op is not null) from lifecycle.runtime'
t no-markers '^none' sh -c "ls $K/guest.json $K/verified-artifact >/dev/null 2>&1 || echo none"
t no-gateway-journal '^0 ' sh -c "journalctl -b -q -o cat _SYSTEMD_UNIT=kliper-gw@01.service | wc -l"
echo "--- artifact checks without markers"
for s in api broker authority; do
  P=$(systemctl show kliper-$s -p MainPID --value); echo "== $s"
  g=$(awk '/^Groups:/{$1=""; print}' /proc/$P/status | xargs | tr ' ' ,)
  nsenter -t $P -m -n setpriv --reuid=kl-$s --regid=kl-$s ${g:+--groups=$g} /opt/kliper-lab/venv/bin/python -I /run/kp/gate.py
done
rm -rf /run/kp
