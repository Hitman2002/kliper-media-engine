#!/bin/bash
# Runs ONLY inside a throwaway, offline container as root. Never run it on a real system: it
# replaces system commands with doubles. /medium: the installed commit, /package: the upgrade.
[[ -f /.dockerenv && $EUID = 0 ]] || { echo "container only" >&2; exit 99; }
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
T=/tmp/twin
mkdir -p $T/fail /real /etc/kliper-lab /etc/systemd/system /opt/kliper-lab/venv/bin /sys/fs/cgroup/system.slice
echo 'populated 1' > /sys/fs/cgroup/system.slice/cgroup.events
for c in cat ls; do cp /usr/bin/$c /real/; done

# The installation, with the installer's commands and the medium's 0444/0555 modes.
umask 022
cp -r /medium /mnt/app
find /mnt/app -type d -exec chmod 555 {} +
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
  if [[ -e $T/hold ]]; then touch $T/held; while [[ -e $T/hold ]]; do sleep .05; done; fi
  case $1 in
   show) f=$(unit "$2"); state=$(/real/cat "$f" 2>/dev/null || echo inactive)
    printf 'LoadState=loaded\nActiveState=%s\nMainPID=0\nControlPID=0\nJob=\n' "$state";;
   list-jobs) /real/cat $T/jobs 2>/dev/null; exit 0;;
   is-active) for a; do u=$a; done; [[ $(/real/cat "$(unit "$u")" 2>/dev/null) = active ]];;
   stop) shift; for u; do echo inactive > "$(unit "$u")"; echo "stop $u" >> $T/log; done;;
   start) echo active > "$(unit "$2")"; echo "start $2" >> $T/log;;
   daemon-reload) echo reload >> $T/log;;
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

test "$sha" = "$1" && test "$sum" = "$2" || exit 4
set -e
baseline(){
 while read -r hash mode path; do
  [[ $(stat -c '%u:%g %a %h' "$path") == "0:0 $mode 1" ]] || exit 21
 done < /mnt/update/BASELINE
 awk '{print $1"  "$3}' /mnt/update/BASELINE | sha256sum --quiet -c -
}
verify(){
 baseline; hashes "$1"; active
 test ! -e /run/kliper-upgrade.lock
 echo PASS "$1" baseline targets active no-lockfile
}
verify old
touch $T/hold
/bin/bash /mnt/update/upgrade.sh check "$sha" "$sum" >$T/first 2>&1 &
holder=$!
for i in {1..100}; do if test -f $T/held; then break; fi; sleep .05; done
test -f $T/held
readlink /proc/$holder/fd/9
for v in check apply rollback; do refused "concurrent $v" 'another upgrade is running' "$v"; done
rm $T/hold
wait $holder
cat $T/first
verify old
upg apply
verify new
cat "$SAVE/state"
refused 'second apply' 'already applied' apply
verify new
upg rollback
verify old
cat "$SAVE/state" $T/log
test "$failed" = 0
echo PASS
