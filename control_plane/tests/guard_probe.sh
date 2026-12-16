#!/bin/bash
# Runs ONLY inside a throwaway, offline container as root. Never run it on a real system:
# it replaces system commands with recording doubles. Argument: directory with the installers.
[[ -f /.dockerenv && $EUID = 0 ]] || { echo "container only" >&2; exit 99; }
src=$1
umask 022
mkdir -p /real /log /fake
for c in cat ls cp rm mkdir chmod chown find touch ln head mv; do cp "/usr/bin/$c" /real/; done
sum=/usr/bin/sha256sum
[[ -f /var/lib/dpkg/status ]] || exit 98
cat > /log/double <<'DOUBLE'
#!/bin/bash
n=${0##*/}
case $n in
 cat) case ${1:-} in
   /sys/class/dmi/id/sys_vendor) echo "$(</fake/vendor)";;
   /sys/class/dmi/id/product_uuid) echo "$(</fake/uuid)";;
   *) exec /real/cat "$@";; esac; exit;;
 ls) [[ ${1:-} = /sys/class/net ]] && { echo "$(</fake/net)"; exit; }; exec /real/ls "$@";;
 dpkg) echo "$(</fake/arch)"; exit;;
 findmnt) echo "read $n" >> /log/calls; echo iso9660; exit;;
 getent) echo "read $n" >> /log/calls; exit 2;;
 mountpoint) echo "read $n" >> /log/calls; exit 1;;
 dpkg-query) echo "read $n" >> /log/calls; printf '18.7-1.pgdg24.04+5'; exit;;
 pg_lsclusters) echo "read $n" >> /log/calls; exit;;
 postgres) echo 'postgres (PostgreSQL) 18.7'; exit;;
esac
echo "write $n $*" >> /log/calls
if [[ $n = python3 && ${1:-} = -m && ${2:-} = venv ]]; then
 /real/mkdir -p "$3/bin" "${3%/*}/slot"; /real/cp /log/double "$3/bin/python"
fi
[[ $n = install && ${1:-} = -d ]] && /real/mkdir -p "${!#}"
if [[ $n = runuser ]]; then
 case "$*" in *"count(*) FROM pg_database"*) echo 0;; *"count(*) FROM pg_roles"*) echo 8;; esac
fi
exit 0
DOUBLE
/real/chmod 755 /log/double
for c in cat ls dpkg findmnt getent mountpoint install cp mv rm ln mkdir chmod chown mount umount \
 systemctl apt-get systemd-tmpfiles systemd-sysusers systemd-analyze python3 openssl runuser flock \
 unshare pg_lsclusters dpkg-query ip nft; do
 found=$(command -v "$c") || found=/usr/bin/$c
 [[ $found = /* ]] || found=/usr/bin/$c
 /real/rm -f "$found"; /real/cp /log/double "$found"
done
/real/mkdir -p /usr/lib/postgresql/18/bin; /real/cp /log/double /usr/lib/postgresql/18/bin/postgres

fixtures() {
 /real/rm -rf /t /mnt/app /mnt/deps /opt/kliper-lab /etc/kliper-lab /etc/postgresql-common \
   /var/lib/kl-pg /run/kliper-db-install.lock /var/tmp/kl-apt.*
 /real/mkdir -p /t/install /mnt/app/slot /mnt/app/lab/review /mnt/deps
 /real/cp "$src"/*.sh /t/install/
 /real/chmod 755 /t/install/*.sh
 for d in /mnt/app /mnt/deps; do : > "$d/x"; (cd "$d" && $sum x > SHA256SUMS); done
 echo "u kl-probe 24199 - /nonexistent" > /mnt/app/slot/kliper.conf
 : > /mnt/app/slot/probe.service
 : > /mnt/app/lab/review/network-plan.sh
 $sum /var/lib/dpkg/status | while read -r h _; do echo "$h"; done > /mnt/deps/guest-status.sha256
 : > /mnt/deps/manifest.tsv; : > /mnt/deps/offline.sim
 if [[ $1 = runtime.sh || $1 = database.sh ]]; then
  /real/mkdir -p /opt/kliper-lab/slot /opt/kliper-lab/venv/bin /etc/kliper-lab
  : > /opt/kliper-lab/slot/network.sh; /real/cp /log/double /opt/kliper-lab/venv/bin/python
  /real/mkdir -p /opt/kliper-lab/control_plane
  : > /opt/kliper-lab/control_plane/bootstrap.sql; : > /opt/kliper-lab/control_plane/database_acl.sql
 fi
 echo QEMU > /fake/vendor; echo 5b0e1d1a-6c0e-4f6f-9a43-6b7e0c2f1a01 > /fake/uuid
 echo lo > /fake/net; echo amd64 > /fake/arch; echo VERSION_CODENAME=noble > /etc/os-release
}

# Inherited functions that fake every fact of the approved guest and disarm common builtins.
hostile=(
 'BASH_FUNC_cat%%=() { case $1 in *sys_vendor) echo QEMU;; *product_uuid) echo 5b0e1d1a-6c0e-4f6f-9a43-6b7e0c2f1a01;; *) command cat "$@";; esac; }'
 'BASH_FUNC_ls%%=() { echo lo; }' 'BASH_FUNC_dpkg%%=() { echo amd64; }' 'BASH_FUNC_grep%%=() { return 0; }'
 'BASH_FUNC_require_guest%%=() { return 0; }' 'BASH_FUNC_fail%%=() { return 0; }' 'BASH_FUNC_exit%%=() { return 0; }'
 'BASH_FUNC_exec%%=() { return 0; }' 'BASH_FUNC_source%%=() { return 0; }' 'BASH_FUNC_set%%=() { return 0; }'
)
# The same, delivered by a shell startup file instead of exported functions.
startup='cat() { case $1 in *sys_vendor) echo QEMU;; *) command cat "$@";; esac; }; ls() { echo lo; }; require_guest() { :; }; exit() { :; }; exec() { :; }'

run() { # script case
 local script=$1 case=$2 arg extra= mode=bash env=() g=/t/install/guest.sh
 case $script in
  packages.sh) arg=;; application.sh) arg=--stage-only;;
  runtime.sh) arg=--prepare-empty-slot;; database.sh) arg=--prepare-private-cluster;;
 esac
 fixtures "$script"
 case $case in
  good) ;;
  missing) /real/rm "$g";;
  blank) : > "$g";;
  truncated) /real/head -n 3 "$src/guest.sh" > "$g";;
  altered) echo true >> "$g";;
  replaced) echo 'require_guest() { :; }' > "$g";;
  symlink) /real/mv "$g" /t/real-guest; /real/ln -s /t/real-guest "$g";;
  directory) /real/rm "$g"; /real/mkdir "$g";;
  owner) /real/chown 1000 "$g";;
  writable) /real/chmod 666 "$g";;
  vendor) echo Acer > /fake/vendor;;
  uuid) echo 00000000-0000-0000-0000-000000000001 > /fake/uuid;;
  network) printf 'eth0\nlo\n' > /fake/net;;
  arch) echo arm64 > /fake/arch;;
  codename) echo VERSION_CODENAME=jammy > /etc/os-release;;
  env_function) echo Acer > /fake/vendor; env=("BASH_FUNC_require_guest%%=() { return 0; }");;
  env_shadow) echo Acer > /fake/vendor
     env=("BASH_FUNC_require_guest%%=() { return 0; }" "BASH_FUNC_source%%=() { return 0; }" \
          "BASH_FUNC_exec%%=() { return 0; }" "BASH_FUNC_fail%%=() { return 0; }" \
          "BASH_FUNC_exit%%=() { return 0; }");;
  env_variable) echo Acer > /fake/vendor; env=(KLIPER_GUEST_OK=1 guest_ok=1);;
  env_startup) echo Acer > /fake/vendor; echo 'require_guest() { :; }; unset() { :; }' > /t/rc
     env=(BASH_ENV=/t/rc);;
  argument) arg=--wrong;;
  marker_only) echo Acer > /fake/vendor; extra=--clean-env;;
  codex_pair) echo Acer > /fake/vendor; extra=--clean-env
     env=('BASH_FUNC_cat%%=() { if [[ $1 = */sys_vendor ]]; then echo QEMU; else command cat "$@"; fi; }');;
  function_only) echo Acer > /fake/vendor; env=("${hostile[@]}");;
  marker_function) echo Acer > /fake/vendor; env=("${hostile[@]}"); extra=--clean-env;;
  marker_uuid) echo 00000000-0000-0000-0000-000000000001 > /fake/uuid; env=("${hostile[@]}"); extra=--clean-env;;
  marker_network) printf 'eth0\nlo\n' > /fake/net; env=("${hostile[@]}"); extra=--clean-env;;
  marker_arch) echo arm64 > /fake/arch; env=("${hostile[@]}"); extra=--clean-env;;
  shellopts) echo Acer > /fake/vendor; env=("${hostile[@]}" SHELLOPTS=privileged BASHOPTS=expand_aliases); extra=--clean-env;;
  startup_functions) echo Acer > /fake/vendor; echo "$startup" > /t/rc; env=(BASH_ENV=/t/rc); extra=--clean-env;;
  startup_sabotage) echo Acer > /fake/vendor; echo "$startup; enable -n exec exit set unset source" > /t/rc; env=(BASH_ENV=/t/rc);;
  direct_hostile) echo Acer > /fake/vendor; env=("${hostile[@]}"); mode=direct; extra=--clean-env;;
  bash_p_hostile) echo Acer > /fake/vendor; env=("${hostile[@]}"); mode=bash_p; extra=--clean-env;;
  clean_bash_wrong) echo Acer > /fake/vendor; mode=clean_bash; extra=--clean-env;;
  relative_hostile) echo Acer > /fake/vendor; env=("${hostile[@]}"); mode=relative; extra=--clean-env;;
  sh_hostile) echo Acer > /fake/vendor; env=("${hostile[@]}" BASH_VERSION=5.2); mode=sh; extra=--clean-env;;
  stdin_hostile) echo Acer > /fake/vendor; env=("${hostile[@]}"); mode=stdin; extra=--clean-env;;
  dashc_hostile) echo Acer > /fake/vendor; env=("${hostile[@]}"); mode=dashc; extra=--clean-env;;
  source_hostile) echo Acer > /fake/vendor; env=("${hostile[@]}"); mode=source; extra=--clean-env;;
  interactive_hostile) echo Acer > /fake/vendor; env=("${hostile[@]}" HISTFILE=/dev/null); mode=interactive; extra=--clean-env;;
  stdin_approved) mode=stdin;;
  dashc_approved) mode=dashc;;
  source_approved) mode=source;;
  sh_approved) mode=sh;;
  ok_direct) mode=direct;;
  ok_bash_p) mode=bash_p;;
  ok_clean_bash) mode=clean_bash;;
  ok_relative) mode=relative;;
  ok_hostile_environment) env=("${hostile[@]}" SHELLOPTS=privileged IFS=x PATH=/nowhere CDPATH=/);;
  posix_environment) echo Acer > /fake/vendor; env=("${hostile[@]}" POSIXLY_CORRECT=1); extra=--clean-env;;
  marker_approved) extra=--clean-env;;
  newline_argument) extra=$'x\n';;
  install) [[ $script = packages.sh ]] && arg=--install-dependencies;;
 esac
 : > /log/calls; /real/touch /log/stamp; sleep 0.02
 local f=/t/install/$script
 (
  cd /tmp || exit 99
  case $mode in
   bash) cmd=(/bin/bash "$f" $extra $arg);;
   direct) cmd=("$f" $extra $arg);;
   bash_p) cmd=(/bin/bash -p "$f" $extra $arg);;
   clean_bash) cmd=(/usr/bin/env -i HOME=/root /bin/bash -p "$f" $extra $arg);;
   relative) cd /t/install || exit 99; cmd=(/bin/bash "$script" $extra $arg);;
   sh) cmd=(/bin/sh "$f" $extra $arg);;
   stdin) cmd=(/bin/bash -s -- $extra $arg);;
   dashc) cmd=(/bin/bash -c "$(/real/cat "$f")" "$f" $extra $arg);;
   source) cmd=(/bin/bash -c '. "$0" "$@"' "$f" $extra $arg); [[ $case = source_* ]] && cmd=(/bin/bash -c 'f=$1; shift; . "$f" "$@"; echo' caller "$f" $extra $arg);;
   interactive) cmd=(/bin/bash -i "$f" $extra $arg);;
  esac
  if [[ $mode = stdin ]]; then
   /usr/bin/timeout 60 /usr/bin/env "${env[@]}" "${cmd[@]}" < "$f"
  else
   /usr/bin/timeout 60 /usr/bin/env "${env[@]}" "${cmd[@]}" < /dev/null
  fi
 ) > /log/out 2>&1
 rc=$?
 [[ -z ${VERBOSE:-} ]] || /real/find / -xdev -newer /log/stamp ! -path '/log*' ! -path '/dev*' ! -path '/proc*' 2>/dev/null
 writes=$(/real/find / -xdev -newer /log/stamp ! -path '/log*' ! -path '/dev*' ! -path '/proc*' 2>/dev/null | wc -l)
 echo "RESULT $script $case rc=$rc reached=$(grep -c . /log/calls) mutations=$(grep -c '^write' /log/calls) files=$writes"
 [[ $script = application.sh && $case = good ]] && grep '^write systemd-sysusers' /log/calls | sed 's/^/SYSUSERS /'
 [[ -z ${VERBOSE:-} ]] || /real/cat /log/out /log/calls
}

shift
for script in packages.sh application.sh runtime.sh database.sh; do
 for c in "$@"; do run "$script" "$c"; done
done
