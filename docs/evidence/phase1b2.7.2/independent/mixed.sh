set -eu
name=kl-review-$(cat /proc/sys/kernel/random/uuid)
systemd-run --user --quiet --unit="$name" -p Type=exec -p KillMode=mixed -p TimeoutStopSec=10 /bin/bash -c 'trap "" TERM; sleep 40 & wait'
trap 'systemctl --user stop "$name" >/dev/null 2>&1 || :; systemctl --user reset-failed "$name" >/dev/null 2>&1 || :' EXIT
sleep .3
systemctl --user show "$name" -p MainPID -p KillMode -p TimeoutStopUSec -p SendSIGKILL
pid=$(systemctl --user show "$name" -p MainPID --value)
child=$(cat /proc/$pid/task/$pid/children|tr -d ' ')
test -n "$child"
echo "parent $pid child $child"
time systemctl --user stop "$name" || true
systemctl --user show "$name" -p Result -p ExecMainCode -p ExecMainStatus -p MainPID -p ControlGroup
test ! -e /proc/$pid && test ! -e /proc/$child && echo "both gone"
