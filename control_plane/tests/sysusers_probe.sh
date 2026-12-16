#!/bin/bash
# Runs ONLY inside a throwaway, offline container as root: it creates real users there.
# /x holds the guest's exact systemd build, /slot the rendered slot profile.
[[ -f /.dockerenv && $EUID = 0 ]] || { echo "container only" >&2; exit 99; }
export LD_LIBRARY_PATH=/x/usr/lib/x86_64-linux-gnu/systemd:/x/usr/lib/x86_64-linux-gnu
bin=/x/usr/bin/systemd-sysusers
mkdir -p /mnt/app/slot /elsewhere
"$bin" --version | head -n 1
cp /slot/kliper.conf /mnt/app/slot/
for cwd in /mnt/app /mnt/app/slot / /tmp /elsewhere; do
 (cd "$cwd" && "$bin" --dry-run /mnt/app/slot/kliper.conf >/dev/null 2>&1); echo "DRY $cwd $?"
done
(cd /mnt/app && "$bin" --dry-run ./slot/kliper.conf >/dev/null 2>&1); echo "RELATIVE $?"
(cd /elsewhere && "$bin" /mnt/app/slot/kliper.conf >/dev/null 2>&1); echo "CREATE $?"
getent passwd | awk -F: '/^kl-/{print "USER", $1, $3, $4}'
getent group | awk -F: '/^kl-/{print "GROUP", $1, $3}'
