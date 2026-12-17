#!/bin/bash
# Build the upgrade directory from two committed states. usage: build.sh INSTALLED_SHA NEW_SHA NEW_DIR
set -euo pipefail
[[ $# = 3 && ! -e $3 ]] || { echo 'usage: build.sh INSTALLED_SHA NEW_SHA NEW_DIR' >&2; exit 2; }
repo=$(cd "$(dirname "$0")/../.." && pwd)
old=$(git -C "$repo" rev-parse --verify "$1^{commit}")
new=$(git -C "$repo" rev-parse --verify "$2^{commit}")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
for side in old new; do
 mkdir "$work/$side"
 git -C "$repo" archive "${!side}" control_plane lab | tar -x -C "$work/$side"
 (cd "$work/$side" && python3 -I lab/review/render.py slot >/dev/null)
done
out=$3
mkdir -p "$out"
digest() { sha256sum -- "$1" | cut -d' ' -f1; }
app=/opt/kliper-lab
site=$app/venv/lib/python3.12/site-packages
units=/etc/systemd/system
targets="control_plane/systemd_slot.py $site/control_plane/systemd_slot.py $app/control_plane/systemd_slot.py
control_plane/unit_broker.py $site/control_plane/unit_broker.py $app/control_plane/unit_broker.py
slot/kliper-gw@01.service $units/kliper-gw@01.service $app/slot/kliper-gw@01.service"
: > "$out/MANIFEST"
while read -r source one two; do
 cp "$work/new/$source" "$out/${source##*/}"
 for target in $one $two; do
  echo "$(digest "$work/old/$source") $(digest "$work/new/$source") ${source##*/} $target" >> "$out/MANIFEST"
 done
done <<<"$targets"
# Every other file the installer copied, so that the whole installed version is confirmed.
(cd "$work/old" && find control_plane lab slot -type f | LC_ALL=C sort) | while read -r file; do
 sum=$(digest "$work/old/$file")
 # The medium (genisoimage -r) gives 0555 to a file that is executable in git and 0444 to
 # any other, and cp -r keeps that. install -m644 wrote the units in /etc.
 mode=444
 [[ ! -x $work/old/$file ]] || mode=555
 case $file in
 control_plane/*) set -- "$mode $app/$file" "$mode $site/$file" ;;
 lab/*) set -- "$mode $site/$file" ;;
 slot/*.service) set -- "$mode $app/$file" "644 $units/${file#slot/}" ;;
 slot/*) set -- "$mode $app/$file" ;;
 esac
 for entry; do
  grep -qF -- " ${entry#* }" "$out/MANIFEST" || echo "$sum $entry"
 done
done > "$out/BASELINE"
# The package is complete only if nothing else in the installed code or slot changed.
others=$(diff -rq "$work/old" "$work/new" | grep -E '/(control_plane|slot|lab/install)[/:]' |
 grep -vE '/tests[/:]|__pycache__|systemd_slot\.py|unit_broker\.py|kliper-gw@01\.service|journal\.jsonl|inventory\.json' || true)
[[ -z $others ]] || { printf 'changes outside the package:\n%s\n' "$others" >&2; exit 1; }
cp "$work/new/lab/upgrade/upgrade.sh" "$work/new/lab/install/guest.sh" "$out/"
# The script accepts one installed version only. A package for another one is useless.
grep -qx "FROM=$old" "$out/upgrade.sh" || { echo 'upgrade.sh is written for another installed version' >&2; exit 1; }
while read -r was _ _ target; do
 grep -F -- "$was" "$out/upgrade.sh" >/dev/null || { echo "upgrade.sh expects other content: $target" >&2; exit 1; }
done < "$out/MANIFEST"
echo "$new" > "$out/SOURCE_SHA"
echo "$old" > "$out/INSTALLED_SHA"
# The same listing lab/media/disc.sh writes, so this digest is also that of the medium.
(cd "$out" && find . -type f ! -path ./SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS)
echo "package of $new for installed $old"
echo "PACKAGE_SHA256 $(digest "$out/SHA256SUMS")"
