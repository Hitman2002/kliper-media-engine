#!/bin/sh
# Two independent offline gateway builds and the pinned MediaMTX layout, as data only.
# Usage: lab/review/build_artifacts.sh ACCEPTED_SHA WORKDIR   (WORKDIR must not exist)
# Builds nothing into the host Docker image list: output is an OCI tar per build.
set -eu
sha=$1; work=$2
case "$sha" in *[!0-9a-f]*|"") echo "40-hex accepted SHA required" >&2; exit 2;; esac
[ "${#sha}" -eq 40 ] || { echo "40-hex accepted SHA required" >&2; exit 2; }
[ ! -e "$work" ] || { echo "WORKDIR must not exist" >&2; exit 2; }
repo=$(git rev-parse --show-toplevel)
mkdir -m 700 "$work"
for b in b1 b2; do
    mkdir "$work/$b" "$work/L$b"
    git -C "$repo" archive "$sha" gateway | tar -x -C "$work/$b"
    (cd "$work/$b/gateway" && SOURCE_DATE_EPOCH=1700000000 docker buildx build --no-cache \
        --platform linux/amd64 --build-arg GATEWAY_SOURCE_SHA="$sha" \
        --build-arg SOURCE_DATE_EPOCH=1700000000 \
        --output "type=oci,dest=$work/$b.oci.tar,rewrite-timestamp=true" .)
    tar -xf "$work/$b.oci.tar" -C "$work/L$b"
done
# MediaMTX: the pinned digest from dev/compose.yaml, exported as data by the local image store.
pin=$(sed -n 's/.*bluenviron\/mediamtx:[0-9.]*@\(sha256:[0-9a-f]*\).*/\1/p' "$repo/dev/compose.yaml" | head -1)
mkdir "$work/M"
docker save "bluenviron/mediamtx@$pin" | tar -x -C "$work/M"
# docker save adds a Docker-only manifest.json next to a valid OCI layout. Dropping that file in a
# copy is the documented conversion; the pinned index digest is then checked by the verifier.
rm "$work/M/manifest.json"
python3 -I "$repo/lab/review/artifact_check.py" "$work/Lb1" "$work/Lb2" "$work/M" "$sha" "$pin" \
    > "$work/candidate.json"
echo "$work/candidate.json"
