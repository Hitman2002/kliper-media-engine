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
site=/opt/kliper-lab/venv/lib/python3.12/site-packages
: > "$out/MANIFEST"
while read -r source targets; do
 cp "$work/new/$source" "$out/${source##*/}"
 for target in $targets; do
  echo "$(digest "$work/old/$source") $(digest "$work/new/$source") ${source##*/} $target" >> "$out/MANIFEST"
 done
done <<LIST
control_plane/systemd_slot.py $site/control_plane/systemd_slot.py /opt/kliper-lab/control_plane/systemd_slot.py
control_plane/unit_broker.py $site/control_plane/unit_broker.py /opt/kliper-lab/control_plane/unit_broker.py
slot/kliper-gw@01.service /etc/systemd/system/kliper-gw@01.service /opt/kliper-lab/slot/kliper-gw@01.service
LIST
# The package is complete only if nothing else in the installed code or slot changed.
others=$(diff -rq "$work/old" "$work/new" | grep -E '/(control_plane|slot|lab/install)[/:]' |
 grep -vE '/tests[/:]|__pycache__|systemd_slot\.py|unit_broker\.py|kliper-gw@01\.service|journal\.jsonl|inventory\.json' || true)
[[ -z $others ]] || { printf 'changes outside the package:\n%s\n' "$others" >&2; exit 1; }
cp "$work/new/lab/upgrade/upgrade.sh" "$out/"
echo "$new" > "$out/SOURCE_SHA"
(cd "$out" && sha256sum -- * > ../sums.$$ && mv ../sums.$$ SHA256SUMS)
echo "package of $new for installed $old"
