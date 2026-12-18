#!/bin/bash
# The whole upgrade rehearsal inside the double: cycle, refusals and interruption at every
# command boundary. usage: campaign.sh TARGET_SHA PACKAGE_SHA256
[[ -f /.dockerenv && $EUID = 0 ]] || { echo 'container only' >&2; exit 99; }
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
sha=$1 sum=$2
U=/mnt/update/upgrade.sh
SAVE=/var/lib/kliper-upgrade/$sha
CONTROL='kliper-authority kliper-broker kliper-supervisor kliper-api'
passed=0 failed=0
ok() { passed=$((passed + 1)); echo "PASS $1"; }
bad() { failed=$((failed + 1)); echo "FAIL $1"; sed 's/^/     /' /tmp/sim/out 2>/dev/null | tail -6; }
expect() { if "${@:2}"; then ok "$1"; else bad "$1"; fi; }

# upgrade.sh in its own process group, so that only its commands meet the shims.
run() {
 setsid -w /bin/bash -c 'echo $$ > /tmp/sim/pgid; exec /bin/bash /mnt/update/upgrade.sh "$@"' x "$@" > /tmp/sim/out 2>&1
 rc=$?
 rm -f /tmp/sim/pgid
 return $rc
}
upg() { run "$1" "$sha" "$sum"; }

hashes() { # old|new: all six targets hold that version with the installed owner and mode
 local old new source target mode
 while read -r old new source target; do
  mode=444; [[ $target = /etc/systemd/system/* ]] && mode=644
  [[ $(stat -c '%u:%g %a %h' "$target") = "0:0 $mode 1" ]] || return 1
  [[ $(sha256sum < "$target") = "${!1}  -" ]] || return 1
 done < /mnt/update/MANIFEST
}
active() { local n; for n in $CONTROL; do systemctl is-active -q $n || return 1; done; }
stopped() { local n; for n in $CONTROL; do ! systemctl is-active -q $n || return 1; done; }
# Everything a refused run must leave alone: content, metadata, service instances and journal.
snapshot() {
 cut -d' ' -f4 /mnt/update/MANIFEST | xargs stat -c '%n %u %a %i %Y' 2>/dev/null
 cut -d' ' -f4 /mnt/update/MANIFEST | xargs sha256sum 2>/dev/null
 for n in $CONTROL; do systemctl show $n -p ActiveState -p MainPID -p ActiveEnterTimestampMonotonic; done
 find /var/lib/kliper-upgrade -type f 2>/dev/null | sort | xargs -r sha256sum
}
refused() { # name, expected message, verb [sha sum]
 local before rc
 before=$(snapshot)
 run "$3" "${4:-$sha}" "${5:-$sum}"; rc=$?
 if ((rc != 0)) && grep -qF -- "$2" /tmp/sim/out && ! grep -qx ready /tmp/sim/out && [[ $(snapshot) = "$before" ]]; then
  ok "$1: refused (rc=$rc), nothing changed"
 else bad "$1: rc=$rc"; diff <(echo "$before") <(snapshot) | head -8; fi
}
health() { /opt/kliper-lab/venv/bin/python -I -c 'import urllib.request as u; assert u.urlopen("http://127.0.0.1:18081/health/ready",timeout=5).status==200'; }
slot_status() { /opt/kliper-lab/venv/bin/python -I /sim/probe.py status; }
