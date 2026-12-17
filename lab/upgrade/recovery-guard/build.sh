#!/bin/bash
# Build the second upgrade directory from committed states. usage: build.sh INSTALLED_SHA NEW_SHA NEW_DIR
# INSTALLED_SHA is the version the first targeted upgrade produced (3581146). The guest still holds
# the original installation (BASE) for every other file, so the baseline is derived from three trees.
set -euo pipefail
[[ $# = 3 && ! -e $3 ]] || { echo 'usage: build.sh INSTALLED_SHA NEW_SHA NEW_DIR' >&2; exit 2; }
BASE=67536ff8f518830d272284f6617ec47658101650
repo=$(cd "$(dirname "$0")/../../.." && pwd)
from=$(git -C "$repo" rev-parse --verify "$1^{commit}")
new=$(git -C "$repo" rev-parse --verify "$2^{commit}")
base=$(git -C "$repo" rev-parse --verify "$BASE^{commit}")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
for side in base from new; do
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
# Changed by this package.
targets="control_plane/worker.py $site/control_plane/worker.py $app/control_plane/worker.py
control_plane/slot_authority.py $site/control_plane/slot_authority.py $app/control_plane/slot_authority.py
control_plane/lab_service.py $site/control_plane/lab_service.py $app/control_plane/lab_service.py"
# Changed by the first upgrade: the guest holds the FROM version, which NEW must still equal.
first="control_plane/systemd_slot.py control_plane/unit_broker.py slot/kliper-gw@01.service"
: > "$out/MANIFEST"
while read -r source one two; do
 # The guest holds BASE for these (the first upgrade did not touch them): FROM must equal BASE.
 [[ $(digest "$work/base/$source") = "$(digest "$work/from/$source")" ]] ||
  { echo "the installed version differs from the original in $source" >&2; exit 1; }
 cp "$work/new/$source" "$out/${source##*/}"
 for target in $one $two; do
  echo "$(digest "$work/from/$source") $(digest "$work/new/$source") ${source##*/} $target" >> "$out/MANIFEST"
 done
done <<<"$targets"
for source in $first; do
 cmp -s "$work/from/$source" "$work/new/$source" || { echo "NEW changes $source, which this package does not" >&2; exit 1; }
done
# Every other file the installer copied, as the guest holds it: BASE, except what the first
# upgrade replaced (FROM). The whole installed version is confirmed, not only the targets.
(cd "$work/base" && find control_plane lab slot -type f | LC_ALL=C sort) | while read -r file; do
 side=base
 for one in $first; do [[ $file != "$one" ]] || side=from; done
 sum=$(digest "$work/$side/$file")
 # The medium (genisoimage -r) gives 0555 to a file that is executable in git and 0444 to
 # any other, and cp -r keeps that. install -m644 wrote the units in /etc.
 mode=444
 [[ ! -x $work/base/$file ]] || mode=555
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
# The package is complete only if nothing else in the installed code or slot differs from NEW.
others=$(diff -rq "$work/base" "$work/new" | grep -E '/(control_plane|slot|lab/install)[/:]' |
 grep -vE '/tests[/:]|__pycache__|systemd_slot\.py|unit_broker\.py|kliper-gw@01\.service|worker\.py|slot_authority\.py|lab_service\.py|journal\.jsonl|inventory\.json' || true)
[[ -z $others ]] || { printf 'changes outside the package:\n%s\n' "$others" >&2; exit 1; }
cp "$work/new/lab/upgrade/recovery-guard/upgrade.sh" "$work/new/lab/install/guest.sh" "$out/"
# The script accepts one installed version only. A package for another one is useless.
grep -qx "FROM=$from" "$out/upgrade.sh" || { echo 'upgrade.sh is written for another installed version' >&2; exit 1; }
while read -r was _ _ target; do
 grep -F -- "$was" "$out/upgrade.sh" >/dev/null || { echo "upgrade.sh expects other content: $target" >&2; exit 1; }
done < "$out/MANIFEST"
echo "$new" > "$out/SOURCE_SHA"
echo "$from" > "$out/INSTALLED_SHA"
# The same listing lab/media/disc.sh writes, so this digest is also that of the medium.
(cd "$out" && find . -type f ! -path ./SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS)
echo "package of $new for installed $from"
echo "PACKAGE_SHA256 $(digest "$out/SHA256SUMS")"
