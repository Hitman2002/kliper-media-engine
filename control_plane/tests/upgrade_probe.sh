#!/bin/bash
# Runs ONLY inside a throwaway, offline container as root. Never run it on a real system: it
# replaces system commands with doubles. /medium: the installed commit, /package: the upgrade.
[[ -f /.dockerenv && $EUID = 0 ]] || { echo "container only" >&2; exit 99; }
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
T=/tmp/twin
mkdir -p $T/fail /real /etc/kliper-lab /etc/systemd/system /opt/kliper-lab/venv/bin /sys/fs/cgroup/system.slice
echo 'populated 1' > /sys/fs/cgroup/system.slice/cgroup.events
for c in cat ls; do cp /usr/bin/$c /real/; done

# The installation, with the installer's commands and the modes recorded from the accepted
# medium, path by path. A file the record does not name, or one it names that is missing,
# stops the rehearsal.
umask 022
cp -r /medium /mnt/app
(cd /mnt/app && find control_plane lab slot | LC_ALL=C sort) > $T/have
cut -d' ' -f2 /tests/app-67536ff.modes | LC_ALL=C sort > $T/want
cmp -s $T/have $T/want || { echo "FAIL medium content differs from the record"; diff $T/want $T/have; exit 1; }
(cd /mnt/app && while read -r mode path; do chmod "$mode" "$path"; done) < /tests/app-67536ff.modes
app=/opt/kliper-lab
site=$app/venv/lib/python3.12/site-packages
mkdir -p $site
cd /mnt/app
cp -r slot "$app/"
cp -r control_plane lab "$site/"
cp -r control_plane "$app/"
install -m644 slot/*.service /etc/systemd/system/
printf '#!/bin/sh\nexit 0\n' > $app/venv/bin/python
chmod 755 $app/venv/bin/python
# A second package starts from the guest as the first one left it: /p1 is that package.
if [[ -d /p1 ]]; then
 while read -r old new source target; do
  mode=444; [[ $target = /etc/* ]] && mode=644
  install -o root -g root -m "$mode" "/p1/$source" "$target"
 done < /p1/MANIFEST
fi
cp -r /package /mnt/update
chown -R 0:0 /mnt/update
find /mnt/update -type f -exec chmod 444 {} +

# Doubles of the approved guest, of systemd and of the probes. Each can be made to fail.
cat > /real/double <<'DOUBLE'
#!/bin/bash
n=${0##*/} T=/tmp/twin
# Fault injection only for the process group of the script under test.
if [[ -f $T/pgid && $(cut -d' ' -f5 /proc/$$/stat) = "$(</tmp/twin/pgid)" ]]; then
 if [[ -f $T/at && $n != cat && $n != ls ]]; then
  c=$(($(<$T/count) + 1)); echo $c > $T/count
  if ((c == $(<$T/at))); then echo "$n $*" > $T/where; kill -KILL -- "-$(<$T/pgid)"; fi
 fi
 if [[ -f $T/fail/$n && " $* " = *"$(<$T/fail/$n)"* ]]; then echo "$n: injected failure" >&2; exit 1; fi
fi
unit() { local u=$1; u=${u%.service}; echo "$T/unit-$u"; }
case $n in
 cat) case ${1:-} in
   /sys/class/dmi/id/sys_vendor) echo QEMU;;
   /sys/class/dmi/id/product_uuid) [[ -f $T/foreign ]] && echo other || echo 5b0e1d1a-6c0e-4f6f-9a43-6b7e0c2f1a01;;
   *) exec /real/cat "$@";; esac;;
 ls) [[ ${1:-} = /sys/class/net ]] && { echo lo; exit; }; exec /real/ls "$@";;
 dpkg) echo amd64;;
 ip) [[ "$1 $2" = 'netns list' ]] && { /real/cat $T/netns 2>/dev/null; exit 0; }; /real/cat $T/udp 2>/dev/null; exit 0;;
 runuser) /real/cat $T/leases 2>/dev/null || echo 0;;
 systemctl)
  case $1 in
   show) f=$(unit "$2"); state=$(/real/cat "$f" 2>/dev/null || echo inactive)
    printf 'LoadState=loaded\nActiveState=%s\nMainPID=0\nControlPID=0\nJob=\n' "$state";;
   list-jobs) /real/cat $T/jobs 2>/dev/null; exit 0;;
   is-active) for a; do u=$a; done; [[ $(/real/cat "$(unit "$u")" 2>/dev/null) = active ]];;
   stop) shift; for u; do echo inactive > "$(unit "$u")"; echo "stop $u" >> $T/log; done;;
   start) echo active > "$(unit "$2")"; echo "start $2" >> $T/log;;
   daemon-reload) :;;
  esac;;
 *) exec "/real/$n" "$@";;
esac
DOUBLE
chmod 755 /real/double
for c in cp mv install sync rm; do cp -L "$(command -v $c)" /real/$c; done
for c in cat ls dpkg ip runuser systemctl cp mv install sync rm; do
 found=$(command -v $c) || found=/usr/bin/$c
 [[ $found = /* ]] || found=/usr/bin/$c
 /real/cp /real/double "$found.twin" && /real/mv -f "$found.twin" "$found"
done

sha=$(</mnt/update/SOURCE_SHA)
sum=$(sha256sum /mnt/update/SHA256SUMS | cut -d' ' -f1)
SAVE=/var/lib/kliper-upgrade/$sha
CONTROL='kliper-authority kliper-broker kliper-supervisor kliper-api'
all() { local n; for n in $CONTROL; do echo "$1" > $T/unit-$n; done; }
reset() { echo active > $T/unit-kliper-db; all active; }
reset

ok() { echo "PASS $1"; }
bad() { echo "FAIL $1"; sed 's/^/  /' $T/out | tail -5; failed=1; }
failed=0
expect() { if "${@:2}"; then ok "$1"; else bad "$1"; fi; }
run() {
 setsid -w /bin/bash -c 'echo $$ > /tmp/twin/pgid; exec /bin/bash /mnt/update/upgrade.sh "$@"' x "$@" > $T/out 2>&1
 rc=$?
 /real/rm -f $T/pgid
 return $rc
}
upg() { run "$1" "$sha" "$sum"; }
targets() { cut -d' ' -f4 /mnt/update/MANIFEST; }
hashes() {
 local old new source target mode
 while read -r old new source target; do
  mode=444; [[ $target = /etc/* ]] && mode=644
  [[ $(stat -c '%u:%g %a' "$target") = "0:0 $mode" && $(sha256sum < "$target") = "${!1}  -" ]] || return 1
 done < /mnt/update/MANIFEST
}
active() { local n; for n in $CONTROL; do [[ $(<$T/unit-$n) = active ]] || return 1; done; }
snapshot() {
 targets | xargs stat -c '%n %u %a %i' 2>/dev/null
 targets | xargs sha256sum 2>/dev/null
 /real/cat $T/unit-* $T/log 2>/dev/null
 find /var/lib/kliper-upgrade -type f 2>/dev/null | sort | xargs -r sha256sum
}
refused() { # name, message, verb [sha sum]
 local before
 before=$(snapshot)
 if ! run "$3" "${4:-$sha}" "${5:-$sum}" && grep -qF -- "$2" $T/out && ! grep -qx ready $T/out &&
    [[ $(snapshot) = "$before" ]]; then ok "$1"; else bad "$1"; fi
}

# check -> apply -> verify -> repeated apply -> rollback -> verify -> apply
expect 'installed modes' hashes old
expect check upg check
expect apply upg apply
expect 'targets new' hashes new
expect 'services back' active
refused 'repeated apply stops nothing' 'already applied' apply
refused 'check after apply is not ready' 'already applied' check
expect rollback upg rollback
expect 'targets old' hashes old
expect 'services back after rollback' active
expect 'state rolled-back' grep -qx rolled-back $SAVE/state
expect 'repeated rollback does nothing' upg rollback
expect 'second apply' upg apply
expect 'targets new again' hashes new
refused 'no APPLIED claim survives rollback' 'already applied' apply
expect 'rollback again' upg rollback

V=${PROBE_V:-$app/control_plane/unit_broker.py}
OTHER=${PROBE_OTHER:-$app/control_plane/worker.py}
/real/cp -a $V $T/keep
for verb in check apply; do
 chmod 644 $V; refused "$verb wrong mode" 'owner, mode or links' $verb; chmod 444 $V
 chown 1000 $V; refused "$verb wrong owner" 'owner, mode or links' $verb; chown 0 $V
 echo x >> $V; refused "$verb unknown content" 'unknown content' $verb; /real/cp -a $T/keep $V
 /real/mv $V $T/moved; ln -s $T/moved $V; refused "$verb symbolic link" 'not a regular file' $verb
 /real/rm $V; mkdir $V; refused "$verb directory" 'not a regular file' $verb; rmdir $V; /real/mv $T/moved $V
 chmod 644 $OTHER; refused "$verb other file mode" 'owner, mode or links' $verb; chmod 444 $OTHER
 echo list-jobs > $T/fail/systemctl; refused "$verb list-jobs fails" 'cannot list systemd jobs' $verb
 echo 'show kliper-gw@01' > $T/fail/systemctl; refused "$verb gateway unreadable" 'cannot read the state' $verb
 echo 'show kliper-broker' > $T/fail/systemctl; refused "$verb service unreadable" 'cannot read the state' $verb
 /real/rm $T/fail/systemctl
 mkdir -p /run/netns; : > /run/netns/kl-gw01
 echo 'netns exec' > $T/fail/ip; refused "$verb netns exec fails" 'cannot confirm that UDP 12020 is free' $verb; /real/rm $T/fail/ip
 echo bound > $T/udp; refused "$verb port bound" 'UDP 12020 is bound' $verb; /real/rm $T/udp
 /real/rm /run/netns/kl-gw01
 echo 'netns list' > $T/fail/ip; refused "$verb netns list fails" 'cannot confirm that UDP 12020 is free' $verb; /real/rm $T/fail/ip
 echo 'kl-gw01 (id: 0)' > $T/netns; refused "$verb namespace listed but absent" 'cannot confirm that UDP 12020 is free' $verb; /real/rm $T/netns
 echo '1 x.service start waiting' > $T/jobs; refused "$verb pending job" 'jobs are pending' $verb; /real/rm $T/jobs
 echo activating > $T/unit-kliper-supervisor; refused "$verb service in transition" 'is activating' $verb; reset
 echo active > $T/unit-kliper-gw@01; refused "$verb gateway active" 'gateway is not stopped' $verb; /real/rm $T/unit-kliper-gw@01
 echo inactive > $T/unit-kliper-db; refused "$verb database stopped" 'kliper-db' $verb; reset
 echo 1 > $T/leases; refused "$verb lease held" 'a runtime lease is held' $verb; /real/rm $T/leases
 echo psql > $T/fail/runuser; refused "$verb lease unreadable" 'no runtime lease' $verb; /real/rm $T/fail/runuser
 : > /etc/kliper-lab/verified-artifact; refused "$verb marker" 'markers are present' $verb; /real/rm /etc/kliper-lab/verified-artifact
done

# Another run holds the lock: refused, and no lock file is made anywhere.
flock /root sleep 3 & holder=$!
sleep 0.5
refused 'parallel run' 'another upgrade is running' apply
wait $holder
expect 'no lock file' test ! -e /run/kliper-upgrade.lock

refused 'wrong target SHA' 'not built from TARGET_SHA' check 0000000000000000000000000000000000000000
refused 'wrong package digest' 'not the approved package' apply "$sha" "$(printf '%064d' 0)"
/real/cp -a /mnt/update $T/package
restore() { /real/rm -rf /mnt/update; /real/cp -a $T/package /mnt/update; }
echo 0000000000000000000000000000000000000000 > /mnt/update/SOURCE_SHA
(cd /mnt/update && find . -type f ! -path ./SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
refused 'relisted package' 'not the approved package' apply; restore
echo x >> /mnt/update/${PROBE_PAYLOAD:-unit_broker.py}; refused 'changed payload' 'differs from its checksums' apply; restore
: > /mnt/update/extra; refused 'extra file' 'other files' apply; restore
: > $T/foreign; refused 'not the approved guest' 'not the approved guest' apply; /real/rm $T/foreign

expect apply upg apply
/real/mv $SAVE/backup/3 $T/backup3
refused 'rollback without one backup copy' 'no complete verified backup' rollback
echo x > $SAVE/backup/3
refused 'rollback with a damaged copy' 'no complete verified backup' rollback
/real/mv -f $T/backup3 $SAVE/backup/3
expect 'rollback after repair' upg rollback

echo backup.new/3 > $T/fail/cp
before=$(snapshot | grep -v /backup)
if ! upg apply && grep -q 'backup of' $T/out && [[ ! -f $SAVE/services && $(snapshot | grep -v /backup) = "$before" ]]
then ok 'failed backup stops nothing'; else bad 'failed backup stops nothing'; fi
/real/rm $T/fail/cp
echo 'start kliper-broker' > $T/fail/systemctl
expect 'failed start is an error' test "$(upg apply; echo $?)" = 1
/real/rm $T/fail/systemctl
refused 'apply while unfinished' 'did not finish' apply
expect recover upg rollback
expect 'recovered targets' hashes old
expect 'recovered services' active

# Kill the whole run before each of its commands in turn, then recover with rollback.
campaign() {
 local verb=$1 n=1 wrong=0
 while :; do
  [[ $verb = apply ]] || upg apply || { bad "setup $n"; return; }
  echo $n > $T/at; echo 0 > $T/count; /real/rm -f $T/where
  upg "$verb"
  /real/rm -f $T/at
  if [[ ! -f $T/where ]]; then
   [[ $verb = rollback ]] || upg rollback || wrong=1
   break
  fi
  if [[ -f $SAVE/services ]] && upg apply; then wrong=1; echo "apply accepted after $(<$T/where)"; fi
  if ! { upg rollback && hashes old && [[ ! -f $SAVE/services ]] && active; }; then
   wrong=1; echo "not recovered after $n: $(<$T/where)"; reset
  fi
  n=$((n + 1))
 done
 if ((wrong == 0 && n > 15)); then ok "$verb interrupted at $((n - 1)) boundaries"; else bad "$verb interruption"; fi
}
campaign apply
campaign rollback
exit $failed
