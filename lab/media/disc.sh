#!/bin/bash
# Build Rock Ridge media and read back every payload directly from the ISO.
set -euo pipefail
source_dir=$(realpath "$1")
out=$(realpath "$2")/$3
test ! -e "$out.iso"
cd "$source_dir"
test -z "$(find . -type l -print -quit)"
find . -type f ! -path ./SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS
cp SHA256SUMS "$out.manifest"
genisoimage -quiet -r -iso-level 3 -V "$3" -o "$out.iso" .
isoinfo -R -i "$out.iso" -x /SHA256SUMS | cmp - SHA256SUMS
while read -r hash file; do
    test "$(isoinfo -R -i "$out.iso" -x "/${file#./}" | sha256sum | cut -d' ' -f1)" = "$hash" || { echo "$file failed"; exit 1; }
done < SHA256SUMS
(cd "$(dirname "$out")"; sha256sum "$3.iso" "$3.manifest" | tee "$3.sha256")
