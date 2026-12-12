#!/usr/bin/env bash
# Stop/remove only this project's two Compose services and networks; retain data.
set -euo pipefail
test "$#" -eq 0 || { echo 'No arguments accepted' >&2; exit 2; }
exec /bin/bash /srv/kliper-engine-staging/source/kliper-ctl.sh down
