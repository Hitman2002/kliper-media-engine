set -eu
name=kl-review-$(cat /proc/sys/kernel/random/uuid)
systemd-run --user --quiet --no-block --unit="$name" -p Type=exec -p ExecStartPre="/usr/bin/sleep 1.5" /usr/bin/sleep 6
trap 'systemctl --user stop "$name" || true' EXIT
for delay in .35 1.4; do
 sleep "$delay"
 systemctl --user show "$name" -p ActiveState -p SubState -p Job -p MainPID -p InvocationID -p ControlPID
 group=$(systemctl --user show "$name" -p ControlGroup --value)
 test -n "$group" && cat /sys/fs/cgroup"$group"/cgroup.events
done
