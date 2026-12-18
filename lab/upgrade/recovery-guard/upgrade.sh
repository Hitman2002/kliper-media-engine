#!/bin/bash -p
# Second targeted upgrade of the installed lab guest (installed: 3581146, the first targeted
# upgrade), run as root from the verified read-only medium:
#   bash upgrade.sh check|apply|rollback TARGET_SHA PACKAGE_SHA256
# Installs the laboratory profile without automatic recovery (worker.py, slot_authority.py,
# lab_service.py). Both values come from the accepted review, never from the medium itself.
# Changes only the six targets below. Never touches the database, secrets, markers, dependencies, the runtime image
# or networking, and never starts the gateway. Missing evidence is never read as a safe state.
# --- guard: identical in every installer, checked by control_plane/tests/test_installation.py ---
# Trust boundary. No argument, variable or function name from the caller is believed. The only
# proof of a clean process is what the kernel recorded when it started: an environment of
# exactly HOME=/root and this exact command line. Until that holds, only keywords, assignments,
# redirections and exec are used, so nothing needs a command lookup that an inherited function
# could take over. An abort is an expansion error, which no function can intercept.
POSIXLY_CORRECT=1
kl_stop=
kl_x=${BASH_VERSION:?installer guard: run this with bash}
kl_self=${BASH_SOURCE[0]:?installer guard: run this as a file}
[[ $kl_self = "$0" ]] || kl_x=${kl_stop:?installer guard: do not source an installer}
kl_x="$kl_self$*"
[[ $kl_x != *$'\n'* ]] || kl_x=${kl_stop:?installer guard: newline in the path or an argument}
IFS=
kl_want="/bin/bash--noprofile--norc-p--$kl_self$*"
IFS=$' \t\n'
[[ -r /proc/$$/environ && -r /proc/$$/cmdline ]] || kl_x=${kl_stop:?installer guard: /proc is required}
{ kl_env=$(</proc/$$/environ) kl_cmd=$(</proc/$$/cmdline); } 2>/dev/null
if [[ $kl_env != HOME=/root || $kl_cmd != "$kl_want" ]]; then
 exec /usr/bin/env -i HOME=/root /bin/bash --noprofile --norc -p -- "$kl_self" "$@"
 kl_stop=
 kl_x=${kl_stop:?installer guard: could not restart in a clean environment}
fi
set -euo pipefail
unset POSIXLY_CORRECT kl_stop kl_x kl_self kl_want kl_env kl_cmd
fail() { /usr/bin/printf 'installer guard: %s\n' "$1" >&2; exit 70; }
guard=$(/usr/bin/realpath -e -- "${BASH_SOURCE[0]}") || fail 'installer path'
guard=${guard%/*}/guest.sh
[[ -f $guard && ! -L $guard && -r $guard ]] || fail 'guest.sh is missing or not a regular file'
meta=$(/usr/bin/stat -c '%u %a' -- "$guard") || fail 'guest.sh metadata'
[[ ${meta% *} = 0 ]] && (( (8#${meta#* } & 8#022) == 0 )) || fail 'guest.sh ownership or mode'
sum=$(/usr/bin/sha256sum -- "$guard") || fail 'guest.sh is unreadable'
[[ ${sum%% *} = 8ecc65df6e5e8b84bbf89adcc9e97c0540d75e2ae8094de75a3bf20c3cb9df03 ]] || fail 'guest.sh content differs'
unset -f require_guest
source "$guard" || fail 'guest.sh did not load'
[[ $(type -t require_guest) = function ]] || fail 'guest check is missing'
require_guest || fail 'this is not the approved guest'
# --- end guard ---
shopt -s inherit_errexit
FROM=358114635bc544ada58913315ab4c11ea0542290
APP=$app
ETC=$private
SITE=$APP/venv/lib/python3.12/site-packages
STORE=/var/lib/kliper-upgrade
UNITS=/etc/systemd/system
GW=kliper-gw@01.service
CGROUP=/sys/fs/cgroup/system.slice
FILES='BASELINE INSTALLED_SHA MANIFEST SOURCE_SHA guest.sh lab_service.py slot_authority.py upgrade.sh worker.py'
# source, installed mode, installed SHA-256, target. The installed modes are those of the
# accepted installation (cp keeps 0444 from the medium), as the first upgrade verified them.
TARGETS=(
 "worker.py 444 76fb133fed7bc2e4bcd1ae7bf2c1ab61739340a2062a06933196da866b78b8a8 $SITE/control_plane/worker.py"
 "worker.py 444 76fb133fed7bc2e4bcd1ae7bf2c1ab61739340a2062a06933196da866b78b8a8 $APP/control_plane/worker.py"
 "slot_authority.py 444 12d9f5b3ad6d940c856b163b8e64f65fc5c2f03fc2ea6f89182171cacc01a165 $SITE/control_plane/slot_authority.py"
 "slot_authority.py 444 12d9f5b3ad6d940c856b163b8e64f65fc5c2f03fc2ea6f89182171cacc01a165 $APP/control_plane/slot_authority.py"
 "lab_service.py 444 3da99dd27145e797a0a00ddd55fe7ab50c9a29c16637714242b823bbcf2da5f2 $SITE/control_plane/lab_service.py"
 "lab_service.py 444 3da99dd27145e797a0a00ddd55fe7ab50c9a29c16637714242b823bbcf2da5f2 $APP/control_plane/lab_service.py"
)
# The laboratory policy as the installed venv loads it. new: AUTO_RECOVERY is False in the lab
# services and True by default in Worker and Authority. old: the policy does not exist.
LOADED_NEW='import inspect, sys
from control_plane import lab_service, slot_authority, worker
assert lab_service.__file__.startswith(sys.argv[1] + "/control_plane/")
assert lab_service.AUTO_RECOVERY is False
assert inspect.signature(worker.Worker).parameters["auto_recovery"].default is True
assert inspect.signature(slot_authority.Authority).parameters["auto_recovery"].default is True

class Session:
 autocommit = False
 def __init__(self):
  self.sql = []
 def execute(self, query, *rest):
  self.sql.append(query)
  return self
 def fetchone(self):
  return ("kl_authority",)


session = Session()
slot_authority.Ledger(session)
assert "SET statement_timeout=\x2780ms\x27" in session.sql
assert "SET jit=off" in session.sql'
LOADED_OLD='import inspect, sys
from control_plane import lab_service, slot_authority, worker
assert lab_service.__file__.startswith(sys.argv[1] + "/control_plane/")
assert not hasattr(lab_service, "AUTO_RECOVERY")
assert "auto_recovery" not in inspect.signature(worker.Worker).parameters
assert "auto_recovery" not in inspect.signature(slot_authority.Authority).parameters

class Session:
 autocommit = False
 def __init__(self):
  self.sql = []
 def execute(self, query, *rest):
  self.sql.append(query)
  return self
 def fetchone(self):
  return ("kl_authority",)


session = Session()
slot_authority.Ledger(session)
assert "SET statement_timeout=\x2780ms\x27" in session.sql
assert "SET jit=off" not in session.sql'
fail() { printf 'upgrade: %s\n' "$1" >&2; exit 1; }
digest() {
 local out
 out=$(sha256sum -- "$1") || fail "cannot read $1"
 printf '%s' "${out%% *}"
}

[[ $# = 3 && $1 =~ ^(check|apply|rollback)$ && $2 =~ ^[0-9a-f]{40}$ && $3 =~ ^[0-9a-f]{64}$ ]] ||
 fail 'usage: upgrade.sh check|apply|rollback TARGET_SHA PACKAGE_SHA256'
verb=$1 target_sha=$2 approved=$3
# Lock an existing root-only directory, opened for reading: a refused run writes nothing.
exec 9</root
flock -n 9 || fail 'another upgrade is running'
cd -- "${guard%/*}"
save=$STORE/$target_sha

# The whole package is bound to two values given from outside.
package() {
 local listed present
 [[ $(digest SHA256SUMS) = "$approved" ]] || fail 'this is not the approved package'
 sha256sum --quiet --strict -c SHA256SUMS >&2 || fail 'package differs from its checksums'
 listed=$(awk '{ sub(/^\.\//, "", $2); print $2 }' SHA256SUMS | sort) || fail 'package list'
 [[ $listed = "$(tr ' ' '\n' <<<"$FILES" | sort)" ]] || fail 'package does not list exactly the expected files'
 present=$(find . -mindepth 1 -printf '%P\n' | sort) || fail 'package content'
 [[ $present = "$(printf '%s\nSHA256SUMS\n' "$listed" | sort)" ]] || fail 'package holds other files'
 [[ $(<SOURCE_SHA) = "$target_sha" ]] || fail 'package is not built from TARGET_SHA'
 [[ $(<INSTALLED_SHA) = "$FROM" ]] || fail 'package is built for another installed version'
 local row source mode old target wanted=
 for row in "${TARGETS[@]}"; do
  read -r source mode old target <<<"$row"
  wanted+="$old $(digest "$source") $source $target"$'\n'
 done
 [[ $(sort MANIFEST) = "$(printf '%s' "$wanted" | sort)" ]] || fail 'MANIFEST does not match the fixed targets'
}

# path, mode: a regular root-owned file reached without any symbolic link.
regular() {
 local real meta
 [[ -f $1 && ! -L $1 ]] || fail "not a regular file: $1"
 real=$(realpath -e -- "$1") || fail "cannot resolve $1"
 [[ $real = "$1" ]] || fail "symbolic link in the path: $1"
 meta=$(stat -c '%u:%g %a %h' -- "$1") || fail "cannot stat $1"
 [[ $meta = "0:0 $2 1" ]] || fail "owner, mode or links of $1: $meta, expected 0:0 $2 1"
}

# Every other installed code and slot file must be the accepted installed version. One call
# each for links, metadata and content, compared as a whole with what BASELINE requires.
baseline() {
 local sum mode path out paths=() wanted= sums=
 while read -r sum mode path; do
  [[ $path = "$APP"/* || $path = "$UNITS"/* ]] || fail "BASELINE path: $path"
  [[ -f $path && ! -L $path ]] || fail "not a regular file: $path"
  paths+=("$path")
  wanted+="$path 0:0 $mode 1"$'\n'
  sums+="$sum  $path"$'\n'
 done < BASELINE
 ((${#paths[@]} > 0)) || fail 'BASELINE is empty'
 out=$(realpath -e -- "${paths[@]}") || fail 'cannot resolve the installed files'
 [[ $out = "$(printf '%s\n' "${paths[@]}")" ]] || fail 'symbolic link in the path of an installed file'
 out=$(stat -c '%n %u:%g %a %h' -- "${paths[@]}") || fail 'cannot stat the installed files'
 if [[ $out != "${wanted%$'\n'}" ]]; then
  grep -vxF -f <(printf '%s' "$wanted") <<<"$out" >&2 || :
  fail 'owner, mode or links of an installed file differ'
 fi
 printf '%s' "$sums" | sha256sum --quiet --strict -c - >&2 || fail 'installed version differs'
}

# Sets files=old|new|mixed. Any other content is not ours to touch.
read_files() {
 local row source mode old target now n_old=0 n_new=0
 for row in "${TARGETS[@]}"; do
  read -r source mode old target <<<"$row"
  regular "$target" "$mode"
  now=$(digest "$target")
  if [[ $now = "$(digest "$source")" ]]; then n_new=$((n_new + 1))
  elif [[ $now = "$old" ]]; then n_old=$((n_old + 1))
  else fail "unknown content: $target"; fi
 done
 if ((n_new == ${#TARGETS[@]})); then files=new
 elif ((n_old == ${#TARGETS[@]})); then files=old
 else files=mixed; fi
}

declare -A prop
show_unit() {
 local out key value
 out=$(systemctl show "$1" -p LoadState -p ActiveState -p MainPID -p ControlPID -p Job) ||
  fail "cannot read the state of $1"
 prop=()
 while IFS='=' read -r key value; do [[ -z $key ]] || prop[$key]=$value; done <<<"$out"
 [[ ${prop[LoadState]-} = loaded && -n ${prop[ActiveState]-} ]] || fail "$1 is not a loaded unit"
}

# Everything that must be stopped or free, each proven by a command that succeeded.
idle() {
 local out marker
 [[ -d $ETC ]] || fail 'lifecycle markers cannot be checked'
 for marker in "$ETC/guest.json" "$ETC/verified-artifact"; do
  [[ ! -e $marker && ! -L $marker ]] || fail 'lifecycle markers are present'
 done
 show_unit "$GW"
 [[ ${prop[MainPID]-} = 0 && ${prop[ControlPID]-} = 0 ]] || fail 'gateway has a process'
 [[ ${prop[ActiveState]} =~ ^(inactive|failed)$ && -z ${prop[Job]-} ]] || fail 'gateway is not stopped'
 [[ -f $CGROUP/cgroup.events ]] || fail 'the gateway cgroup cannot be checked'
 if [[ -e $CGROUP/$GW ]]; then
  out=$(<"$CGROUP/$GW/cgroup.events") || fail 'the gateway cgroup cannot be read'
  [[ $'\n'$out$'\n' = *$'\npopulated 0\n'* ]] || fail 'the gateway cgroup is not empty'
 fi
 out=$(systemctl list-jobs --no-legend) || fail 'cannot list systemd jobs'
 [[ -z $out ]] || fail 'systemd jobs are pending'
 if [[ -e /run/netns/kl-gw01 ]]; then
  out=$(ip netns exec kl-gw01 ss -H -lun 'sport = :12020') || fail 'cannot confirm that UDP 12020 is free'
  [[ -z $out ]] || fail 'UDP 12020 is bound'
 else
  # Cold guest: the gateway can listen only inside this namespace, and it does not exist.
  out=$(ip netns list) || fail 'cannot confirm that UDP 12020 is free'
  [[ $'\n'$out != *$'\nkl-gw01'* ]] || fail 'cannot confirm that UDP 12020 is free'
 fi
 show_unit kliper-db.service
 [[ ${prop[ActiveState]} = active ]] || fail 'start kliper-db.service first'
 out=$(runuser -u postgres -- /usr/lib/postgresql/18/bin/psql -X -At -h /run/kl-pg -p 55432 kliper \
  -c 'select count(*) from lifecycle.runtime where runtime_generation is not null or runtime_op is not null') ||
  fail 'cannot confirm that no runtime lease is held'
 [[ $out = 0 ]] || fail 'a runtime lease is held'
}

# Sets running= to the control services that are active now. A unit in transition is unknown.
services() {
 local name
 running=()
 for name in authority broker supervisor api; do
  show_unit "kliper-$name.service"
  [[ -z ${prop[Job]-} ]] || fail "kliper-$name has a pending job"
  case ${prop[ActiveState]} in
   active) running+=("kliper-$name.service") ;;
   inactive | failed) ;;
   *) fail "state of kliper-$name is ${prop[ActiveState]}" ;;
  esac
 done
}

# Replace a small state file atomically and durably.
record() {
 local path=$1
 shift
 printf '%s\n' "$@" > "$path.tmp" && sync -- "$path.tmp" && mv -f -- "$path.tmp" "$path" &&
  sync -- "${path%/*}" || fail "cannot record $path"
}

stop_services() {
 local name
 ((${#restore[@]} == 0)) || systemctl stop "${restore[@]}" || fail 'control services did not stop'
 for name in "${restore[@]}"; do
  show_unit "$name"
  [[ ${prop[ActiveState]} =~ ^(inactive|failed)$ && ${prop[MainPID]-} = 0 ]] || fail "$name did not stop"
 done
}

start_services() {
 local name
 for name in "${restore[@]}"; do
  systemctl start "$name" || fail "$name did not start"
  systemctl is-active -q "$name" || fail "$name did not start"
 done
}

# A complete verified copy of all six targets exists, or there is none.
backup_ok() {
 local row source mode old target n=0
 [[ -d $save/backup && ! -L $save/backup ]] || return 1
 for row in "${TARGETS[@]}"; do
  read -r source mode old target <<<"$row"
  [[ -f $save/backup/$n && ! -L $save/backup/$n && $(digest "$save/backup/$n") = "$old" ]] || return 1
  n=$((n + 1))
 done
}

make_backup() {
 local row source mode old target n=0
 install -d -m700 "$STORE" "$save"
 rm -rf -- "$save/backup.new" "$save/backup"
 install -d -m700 "$save/backup.new"
 for row in "${TARGETS[@]}"; do
  read -r source mode old target <<<"$row"
  cp --preserve=mode,ownership,timestamps -- "$target" "$save/backup.new/$n" || fail "backup of $target failed"
  sync -- "$save/backup.new/$n" || fail "backup of $target failed"
  [[ $(digest "$save/backup.new/$n") = "$old" ]] || fail "backup of $target differs"
  n=$((n + 1))
 done
 sync -- "$save/backup.new"
 mv -- "$save/backup.new" "$save/backup"
 sync -- "$save"
 backup_ok || fail 'backup is not complete'
}

# Replace one target through a synced temporary file in its own directory.
put() {
 local source=$1 mode=$2 target=$3
 rm -f -- "$target.upgrade"
 install -o root -g root -m "$mode" -- "$source" "$target.upgrade"
 sync -- "$target.upgrade"
 mv -f -- "$target.upgrade" "$target"
 sync -- "${target%/*}"
 [[ $target != *.py ]] || rm -f -- "${target%/*}/__pycache__/$(basename "$target" .py)".*.pyc
}

# $1 = new: from the package. $1 = old: from the verified backup.
replace() {
 local row source mode old target n=0
 for row in "${TARGETS[@]}"; do
  read -r source mode old target <<<"$row"
  [[ $1 = new ]] || source=$save/backup/$n
  put "$source" "$mode" "$target"
  n=$((n + 1))
 done
}

finish() {
 systemctl daemon-reload || fail 'daemon-reload failed'
 read_files
 [[ $files = "$1" ]] || fail 'verification after the change failed'
 local policy=$LOADED_OLD
 [[ $1 != new ]] || policy=$LOADED_NEW
 "$APP/venv/bin/python" -I -B -c "$policy" "$SITE" ||
  fail 'the installed venv does not load the expected laboratory policy'
 local row source mode old target
 for row in "${TARGETS[@]}"; do
  read -r source mode old target <<<"$row"
  rm -f -- "$target.upgrade"
 done
 start_services
 record "$save/state" "$2"
 rm -f -- "$save/services"
 sync -- "$save"
 echo "$verb done: $target_sha"
}

# Exit status of every read-only check. Nothing has been changed when one of these fails.
package
baseline
read_files
idle
services
# The services file exists from just before the first stop until they are confirmed again.
unfinished=
[[ ! -e $save/services ]] || unfinished=1

if [[ $verb != rollback ]]; then
 for other in "$STORE"/*/services; do
  [[ ! -e $other ]] || fail 'an earlier run did not finish: run rollback'
 done
 [[ $files != new ]] || fail 'already applied, nothing was changed'
 [[ $files = old ]] || fail 'partly applied: run rollback first'
 if [[ $verb = check ]]; then
  echo "package $target_sha, installed: $FROM"
  echo 'ready'
  exit 0
 fi
 make_backup
else
 if [[ $files = old && -z $unfinished ]]; then
  echo "rollback: already at $FROM, nothing was changed"
  exit 0
 fi
 [[ $files = old ]] || backup_ok || fail 'no complete verified backup, nothing was changed'
fi

restore=("${running[@]}")
if [[ -n $unfinished ]]; then
 # Services an interrupted run had stopped are brought back together with the active ones.
 saved=$(<"$save/services") || fail 'cannot read the recorded services'
 restore=()
 for name in authority broker supervisor api; do
  unit=kliper-$name.service
  if [[ " ${running[*]} " = *" $unit "* || $'\n'$saved$'\n' = *$'\n'"$unit"$'\n'* ]]; then
   restore+=("$unit")
  fi
 done
fi
install -d -m700 "$STORE" "$save"
trap 'rc=$?; ((rc == 0)) || [[ ! -e $save/services ]] || echo "upgrade: unfinished. Fix the cause, then run: upgrade.sh rollback" >&2' EXIT
record "$save/services" "${restore[@]}"
record "$save/state" "${verb}-started"
stop_services

# The conditions are confirmed again, immediately before the first file changes.
before=$files
if ! (idle && read_files && [[ $files = "$before" ]]); then
 if [[ $before = old ]]; then
  start_services
  rm -f -- "$save/services"
  record "$save/state" unchanged
 fi
 fail 'conditions changed after the services stopped, no file was changed'
fi

if [[ $verb = apply ]]; then
 replace new
 finish new applied
else
 [[ $before = old ]] || replace old
 finish old rolled-back
fi
