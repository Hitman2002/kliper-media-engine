#!/bin/bash
# usage: scenarios.sh TARGET_SHA PACKAGE_SHA256
. /sim/campaign.sh
. /sim/cycle.sh
T=/opt/kliper-lab/control_plane/unit_broker.py
V=/opt/kliper-lab/venv/lib/python3.12/site-packages/control_plane/systemd_slot.py
/usr/bin/cp -a "$T" /tmp/sim/target.keep

echo '== preflight: accepted installation, control services running'
expect 'installed modes are 0444 in five places, 0644 in /etc' hashes old
expect 'services active' active
expect 'API ready' health
sleep 8
channel=$(slot_status | cut -d' ' -f1); sleep 8
expect 'old code: slot stopped and reliable' grep -q ' stopped True False$' <(slot_status)

echo '== full cycle'
cycle full
expect 'services active after the cycle' active
expect 'API ready after the cycle' health
sleep 16
expect 'new code: slot stopped and reliable through broker and authority' grep -q ' stopped True False$' <(slot_status)
expect 'no evidence or backend warning from the new supervisor' test -z "$(journalctl -u kliper-supervisor --since -12s -o cat | grep -E 'unavailable|backend|identity|poll_failed')"

echo '== budgets on real systemd'
/opt/kliper-lab/venv/bin/python -I /sim/probe.py inspect 1000
setpriv --reuid=24103 --regid=24103 --groups=24110,24111 /opt/kliper-lab/venv/bin/python -I /sim/probe.py authority 500 "$channel"
expect 'rollback to installed' upg rollback

echo '== refusals: each must exit non-zero and change nothing'
for verb in check apply; do
 chmod 644 "$T";                    refused "$verb wrong mode" 'owner, mode or links' $verb; chmod 444 "$T"
 chown 1000 "$T";                   refused "$verb wrong owner" 'owner, mode or links' $verb; chown 0 "$T"
 echo x >> "$T";                    refused "$verb unknown content" 'unknown content' $verb; /usr/bin/cp -a /tmp/sim/target.keep "$T"
 /usr/bin/mv "$T" /tmp/sim/moved; ln -s /tmp/sim/moved "$T"; refused "$verb symbolic link" 'not a regular file' $verb; /usr/bin/rm "$T"; mkdir "$T"
                                    refused "$verb directory in place of a file" 'not a regular file' $verb; rmdir "$T"; /usr/bin/mv /tmp/sim/moved "$T"
 chmod 644 /opt/kliper-lab/control_plane/worker.py; refused "$verb other installed file, mode" 'owner, mode or links' $verb; chmod 444 /opt/kliper-lab/control_plane/worker.py
 /usr/bin/cp -a /opt/kliper-lab/control_plane/models.py /tmp/sim/models; echo '#' >> /opt/kliper-lab/control_plane/models.py
 refused "$verb other installed version" 'installed version differs' $verb; /usr/bin/cp -a /tmp/sim/models /opt/kliper-lab/control_plane/models.py
 echo list-jobs > /tmp/sim/fail/systemctl; refused "$verb systemctl list-jobs fails" 'cannot list systemd jobs' $verb
 echo 'show kliper-gw@01' > /tmp/sim/fail/systemctl; refused "$verb gateway state unreadable" 'cannot read the state' $verb
 echo 'show kliper-broker' > /tmp/sim/fail/systemctl; refused "$verb control service state unreadable" 'cannot read the state' $verb
 rm -f /tmp/sim/fail/systemctl
 echo 'netns exec' > /tmp/sim/fail/ip; refused "$verb ip netns exec fails" 'cannot confirm that UDP 12020 is free' $verb; rm -f /tmp/sim/fail/ip
 echo psql > /tmp/sim/fail/runuser; refused "$verb database query fails" 'no runtime lease' $verb; rm -f /tmp/sim/fail/runuser
 ip netns exec kl-gw01 python3 -c 'import socket,time; s=socket.socket(type=socket.SOCK_DGRAM); s.bind(("127.0.0.1",12020)); time.sleep(30)' & holder=$!
 sleep 1; expect "$verb UDP holder is bound" test -n "$(ip netns exec kl-gw01 ss -H -lun 'sport = :12020')"
 refused "$verb UDP 12020 really bound" 'UDP 12020 is bound' $verb; kill $holder; wait $holder 2>/dev/null
 : > /etc/kliper-lab/verified-artifact; refused "$verb marker present" 'markers are present' $verb; rm /etc/kliper-lab/verified-artifact
 ln -s /nonexistent /etc/kliper-lab/guest.json; refused "$verb dangling marker link" 'markers are present' $verb; rm /etc/kliper-lab/guest.json
 systemd-run --quiet --no-block --unit=sim-pending-$verb -p Type=oneshot /usr/bin/sleep 20
 sleep 0.5; refused "$verb real pending systemd job" 'jobs are pending' $verb; systemctl stop sim-pending-$verb
 mkdir -p /run/systemd/system/kliper-supervisor.service.d
 printf '[Service]\nExecStartPre=/usr/bin/sleep 25\n' > /run/systemd/system/kliper-supervisor.service.d/sim.conf
 systemctl daemon-reload; systemctl restart --no-block kliper-supervisor; sleep 1
 refused "$verb control service in transition" 'jobs are pending' $verb
 rm -r /run/systemd/system/kliper-supervisor.service.d; systemctl daemon-reload; systemctl restart kliper-supervisor
 systemctl stop kliper-db; sleep 8; refused "$verb database stopped" 'start kliper-db.service first' $verb; systemctl start kliper-db
 systemctl restart kliper-api kliper-authority kliper-broker kliper-supervisor
done
echo '== refusals: package, identity and arguments'
refused 'wrong target SHA' 'not built from TARGET_SHA' check 0000000000000000000000000000000000000000
refused 'wrong package digest' 'not the approved package' check "$sha" "$(printf '%064d' 0)"
/usr/bin/cp -a /mnt/update /tmp/sim/package.keep
echo 0000000000000000000000000000000000000000 > /mnt/update/SOURCE_SHA
(cd /mnt/update && find . -type f ! -path ./SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
refused 'relisted package with zero SOURCE_SHA' 'not the approved package' apply
restore_package() { /usr/bin/rm -rf /mnt/update; /usr/bin/cp -a /tmp/sim/package.keep /mnt/update; }
restore_package
echo x >> /mnt/update/unit_broker.py; refused 'changed payload' 'differs from its checksums' apply; restore_package
: > /mnt/update/extra; refused 'extra file in the package' 'other files' apply; restore_package
umount /sys/class/dmi/id/product_uuid
refused 'not the approved guest' 'not the approved guest' apply
bash /sim/identity.sh 2>/dev/null; mountpoint -q /sys/class/dmi/id/product_uuid || mount --bind /run/sim-uuid /sys/class/dmi/id/product_uuid

echo '== repeated apply and rollback state'
expect 'apply' upg apply
refused 'repeated apply' 'already applied' apply
/usr/bin/mv $SAVE/backup/3 /tmp/sim/backup3
refused 'rollback with an incomplete backup' 'no complete verified backup' rollback
echo x > $SAVE/backup/3
refused 'rollback with a damaged backup' 'no complete verified backup' rollback
/usr/bin/mv /tmp/sim/backup3 $SAVE/backup/3
expect 'rollback after the backup is repaired' upg rollback
expect 'six targets old after rollback' hashes old

echo '== failures during apply and rollback'
systemctl reset-failed
echo 'backup.new/3' > /tmp/sim/fail/cp
# The half-made copy is the only thing that may differ; targets and services must not.
before=$(snapshot | grep -v /backup)
upg apply; rc=$?
if [[ $rc = 1 && ! -f $SAVE/services && ! -d $SAVE/backup && $(snapshot | grep -v /backup) = "$before" ]] &&
   grep -q 'backup of' /tmp/sim/out; then ok 'backup preparation fails: refused, no target or service changed'
else bad "backup preparation fails: rc=$rc"; fi
rm /tmp/sim/fail/cp
echo 'start kliper-broker' > /tmp/sim/fail/systemctl
expect 'apply reports a service that does not start' test "$(upg apply; echo $?)" = 1
expect 'unfinished state is recorded' test -f $SAVE/services
rm /tmp/sim/fail/systemctl
refused 'apply while unfinished' 'did not finish: run rollback' apply
expect 'rollback recovers' upg rollback
expect 'six targets old' hashes old
expect 'all four services back' active
echo daemon-reload > /tmp/sim/fail/systemctl
expect 'apply reports a failed daemon-reload' test "$(upg apply; echo $?)" = 1
rm /tmp/sim/fail/systemctl
expect 'rollback after failed reload' upg rollback
expect 'old again, KillMode reloaded' test "$(systemctl show kliper-gw@01 -p KillMode --value)" = control-group
expect 'all four services back' active

echo '== interruption at every command boundary (SIGKILL of the whole process group)'
campaign() { # verb
 local verb=$1 n=1 where results=0 before_bad=$failed
 while :; do
  systemctl reset-failed
  if [[ $verb = rollback ]]; then upg apply || { bad "setup apply before rollback $n"; return; }; fi
  echo $n > /tmp/sim/at; echo 0 > /tmp/sim/count; rm -f /tmp/sim/where
  upg "$verb"; rc=$?
  rm -f /tmp/sim/at
  if [[ ! -f /tmp/sim/where ]]; then
   [[ $rc = 0 ]] || bad "$verb without interruption rc=$rc"
   [[ $verb = apply ]] && { upg rollback || bad 'final rollback'; }
   break
  fi
  where=$(cat /tmp/sim/where)
  if [[ -f $SAVE/services ]]; then
   # An unfinished run is visible and blocks a new apply.
   upg apply && bad "$verb killed before '$where': apply was accepted"
  fi
  systemctl reset-failed
  if upg rollback && hashes old && systemctl daemon-reload &&
     [[ $(systemctl show kliper-gw@01 -p KillMode --value) = control-group && ! -f $SAVE/services ]] && active; then
   results=$((results + 1))
  else
   bad "$verb killed before '$where'"
  fi
  [[ -z ${VERBOSE:-} ]] || echo "  $n: $where"
  echo "$verb $n: $where" >> /tmp/sim/boundaries
  n=$((n + 1))
 done
 ((failed == before_bad)) && ok "$verb interrupted at $results boundaries: rollback restored six hashes and services each time"
}
: > /tmp/sim/boundaries
campaign apply
campaign rollback
sed -E 's/^([a-z]+) [0-9]+: /\1 /' /tmp/sim/boundaries | sed -E 's|/var/lib/kliper-upgrade/[0-9a-f]{40}|SAVE|g' > /tmp/sim/boundaries.txt

echo '== cold guest: no control service and no network namespace'
systemctl stop $CONTROL kliper-mtx
for ns in kl-gw01 kl-mtx kl-reader; do ip netns del $ns; done
cycle cold
expect 'services still stopped, none was started by the upgrade' stopped
expect 'rollback' upg rollback
echo 'netns list' > /tmp/sim/fail/ip
refused 'cold guest, namespaces cannot be listed' 'cannot confirm that UDP 12020 is free' apply
rm /tmp/sim/fail/ip
expect 'apply' upg apply
expect 'start services on the upgraded installation' bash /sim/start-services.sh
sleep 16
expect 'API ready' health
expect 'slot stopped and reliable' grep -q ' stopped True False$' <(slot_status)
expect 'no marker was ever created' test ! -e /etc/kliper-lab/guest.json -a ! -e /etc/kliper-lab/verified-artifact
expect 'the gateway never started' test -z "$(journalctl -u 'kliper-gw@01' -o cat | grep -v '^-- No entries')"
echo "RESULT passed=$passed failed=$failed"
((failed == 0))
