#!/bin/sh
set -eu
[ "$#" -eq 0 ] || exit 2
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
exec sh "$HERE/kliper-pilot-ctl.sh" rollback
