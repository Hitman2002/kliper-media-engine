#!/bin/bash
# Host side. Rehearse the upgrade in a disposable container built from the lab media. The
# guest VM and its disk are not involved. usage: run.sh APP.iso DEPS.iso TARGET_SHA NEW_DIR
set -euo pipefail
[[ $# = 4 && ! -e $4 ]] || { echo 'usage: run.sh APP.iso DEPS.iso TARGET_SHA NEW_DIR' >&2; exit 2; }
repo=$(cd "$(dirname "$0")/../../.." && pwd)
app=$(realpath "$1") deps=$(realpath "$2") target=$(git -C "$repo" rev-parse --verify "$3^{commit}")
mkdir -p "$4" && out=$(realpath "$4")
D="docker -H unix:///var/run/docker.sock"
FROM=67536ff8f518830d272284f6617ec47658101650
name=kliper-upgrade-sim-$$
sha256sum "$app" "$deps"
7z x -y -o"$out/app" "$app" >/dev/null
7z x -y -o"$out/deps" "$deps" >/dev/null
$D build -q -t kliper-upgrade-sim:local -f "$repo/lab/upgrade/simulate/Dockerfile" "$out/deps" >/dev/null
# The package, then the medium exactly as it will be made, then the medium read back.
"$repo/lab/upgrade/build.sh" "$FROM" "$target" "$out/package"
bash "$repo/lab/media/disc.sh" "$out/package" "$out" KLIPER_UPDATE >/dev/null
7z x -y -o"$out/medium" "$out/KLIPER_UPDATE.iso" >/dev/null
sum=$(sha256sum "$out/KLIPER_UPDATE.manifest" | cut -d' ' -f1)
echo "TARGET_SHA $target"
echo "PACKAGE_SHA256 $sum"
sha256sum "$out/KLIPER_UPDATE.iso"
trap '$D rm -f "$name" >/dev/null 2>&1' EXIT
$D run -d --name "$name" --label io.kliper.upgrade-sim=true --network none --cgroupns=private \
 --cap-add SYS_ADMIN --cap-add NET_ADMIN --security-opt apparmor=unconfined --security-opt seccomp=unconfined \
 --tmpfs /run --tmpfs /run/lock --tmpfs /tmp:exec kliper-upgrade-sim:local \
 bash -c 'mount --make-rshared / && mount -o remount,rw /sys/fs/cgroup && exec /sbin/init' >/dev/null
sleep 5
$D cp "$out/app" "$name:/mnt/app"
$D cp "$out/medium" "$name:/mnt/update"
$D cp "$repo/lab/upgrade/simulate" "$name:/sim"
# Rock Ridge ownership and modes of both media.
$D exec "$name" bash -c 'for m in /mnt/app /mnt/update; do chown -R 0:0 $m; find $m -type f -exec chmod 444 {} +; find $m -type d -exec chmod 555 {} +; done; chown -R 0:0 /sim'
$D exec "$name" bash /sim/guest-setup.sh
$D exec "$name" bash /sim/start-services.sh
$D exec "$name" bash /sim/shims.sh
status=0
$D exec "$name" bash /sim/scenarios.sh "$target" "$sum" 2>&1 | tee "$out/scenarios.log" || status=$?
# /tmp is a tmpfs, which docker cp cannot read.
$D exec "$name" cat /tmp/sim/boundaries.txt > "$out/boundaries.txt" || status=1
exit $status
