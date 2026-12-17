#!/bin/bash
# Targeted upgrade of the installed lab guest. Run as root from the verified package.
# Changes only the files listed in MANIFEST. Never touches the database, secrets, markers,
# dependencies, the runtime image or networking, and never starts the gateway.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
umask 022
APP=/opt/kliper-lab
SITE=$APP/venv/lib/python3.12/site-packages
ETC=/etc/kliper-lab
STORE=/var/lib/kliper-upgrade
SERVICES="authority broker supervisor api"
fail() { printf 'upgrade: %s\n' "$1" >&2; exit 1; }
digest() { sha256sum -- "$1" | cut -d' ' -f1; }

[[ $# = 1 && $1 =~ ^(check|apply|rollback)$ ]] || fail 'usage: upgrade.sh check|apply|rollback'
[[ $(id -u) = 0 ]] || fail 'root only'
cd -- "$(dirname -- "$(realpath -e -- "$0")")"
sha256sum --quiet -c SHA256SUMS || fail 'package differs from its checksums'
sha=$(<SOURCE_SHA)
[[ $sha =~ ^[0-9a-f]{40}$ ]] || fail 'SOURCE_SHA'
save=$STORE/$sha

# old new source target
mapfile -t rows < MANIFEST
allowed() {
 case $1 in
 "$SITE"/control_plane/systemd_slot.py|"$APP"/control_plane/systemd_slot.py) ;;
 "$SITE"/control_plane/unit_broker.py|"$APP"/control_plane/unit_broker.py) ;;
 /etc/systemd/system/kliper-gw@01.service|"$APP"/slot/kliper-gw@01.service) ;;
 *) fail "target not allowed: $1" ;;
 esac
}

# Every target must hold exactly the old or the new content. Anything else is not ours to touch.
state() {
 local old new source target now n_old=0 n_new=0
 for row in "${rows[@]}"; do
  read -r old new source target <<<"$row"
  allowed "$target"
  [[ -f $target && ! -L $target && $(stat -c '%u %a' "$target") = "0 644" ]] || fail "owner, mode or type: $target"
  [[ $(digest "$source") = "$new" ]] || fail "package file: $source"
  now=$(digest "$target")
  if [[ $now = "$new" ]]; then n_new=$((n_new + 1))
  elif [[ $now = "$old" ]]; then n_old=$((n_old + 1))
  else fail "unknown content: $target"; fi
 done
 if ((n_new == ${#rows[@]})); then echo new; elif ((n_old == ${#rows[@]})); then echo old; else echo mixed; fi
}

idle() {
 [[ ! -e $ETC/guest.json && ! -e $ETC/verified-artifact ]] || fail 'lifecycle markers are present'
 [[ $(systemctl show kliper-gw@01.service -p MainPID --value) = 0 ]] || fail 'gateway has a process'
 [[ $(systemctl show kliper-gw@01.service -p ActiveState --value) =~ ^(inactive|failed)$ ]] || fail 'gateway is not stopped'
 [[ -z $(systemctl list-jobs --no-legend) ]] || fail 'systemd jobs are pending'
 [[ -z $(ip netns exec kl-gw01 ss -H -lun 'sport = :12020') ]] || fail 'UDP 12020 is bound'
 systemctl is-active -q kliper-db.service || fail 'start kliper-db.service first'
 local leases
 leases=$(runuser -u postgres -- /usr/lib/postgresql/18/bin/psql -X -At -h /run/kl-pg -p 55432 kliper \
  -c 'select count(*) from lifecycle.runtime where runtime_generation is not null or runtime_op is not null')
 [[ $leases = 0 ]] || fail 'a runtime lease is held'
}

# Replace each target through a temporary file in its own directory.
put() {
 local source=$1 target=$2
 install -o root -g root -m644 -- "$source" "$target.upgrade"
 mv -f -- "$target.upgrade" "$target"
 [[ $target != *.py ]] || rm -f -- "${target%/*}/__pycache__/$(basename "$target" .py)".*.pyc
}

[[ $1 != check ]] || { echo "package $sha, installed: $(state)"; idle; echo 'ready'; exit 0; }
before=$(state)
idle
running=()
for name in $SERVICES; do
 if systemctl is-active -q "kliper-$name.service"; then running+=("kliper-$name.service"); fi
done
# A rollback after a failed start must also bring back what apply had stopped.
if [[ $1 = rollback && -f $save/running ]]; then
 mapfile -t running < <(printf '%s\n' "${running[@]}" "$(<"$save/running")" | sed '/^$/d' | sort -u)
fi
((${#running[@]} == 0)) || systemctl stop "${running[@]}"

if [[ $1 = apply ]]; then
 [[ $before != new ]] || fail 'already applied'
 [[ $before = old ]] || fail 'partly applied: run rollback first'
 install -d -m700 "$STORE" "$save"
 n=0
 for row in "${rows[@]}"; do
  read -r old new source target <<<"$row"
  cp -p -- "$target" "$save/$n"
  [[ $(digest "$save/$n") = "$old" ]] || fail "backup: $target"
  n=$((n + 1))
 done
 printf '%s\n' "${running[@]}" > "$save/running"
 sync
 for row in "${rows[@]}"; do read -r old new source target <<<"$row"; put "$source" "$target"; done
 expected=new
else
 n=0
 for row in "${rows[@]}"; do
  read -r old new source target <<<"$row"
  [[ -f $save/$n && $(digest "$save/$n") = "$old" ]] || fail "no verified backup for $target"
  n=$((n + 1))
 done
 n=0
 for row in "${rows[@]}"; do read -r old new source target <<<"$row"; put "$save/$n" "$target"; n=$((n + 1)); done
 expected=old
fi
sync
systemctl daemon-reload
[[ $(state) = "$expected" ]] || fail 'verification after the change failed'
"$APP/venv/bin/python" -I -B -c 'import control_plane.systemd_slot, control_plane.unit_broker'
for name in "${running[@]}"; do systemctl start "$name"; systemctl is-active -q "$name" || fail "$name did not start"; done
if [[ $1 = apply ]]; then cp -- SOURCE_SHA "$save/APPLIED"; fi
echo "$1 done: $sha"
