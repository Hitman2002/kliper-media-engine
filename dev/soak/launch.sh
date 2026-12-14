#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
case "${1:-}" in
  preflight|calibrate|soak)
    exec systemd-run --user --scope --quiet -p MemoryMax=1280M -p MemorySwapMax=0 \
      python3 -B dev/soak/run.py "$@" ;;
  sources|cleanup) exec python3 -B dev/soak/run.py "$@" ;;
  *) echo 'Expected sources, preflight, calibrate, soak or cleanup --run NAME' >&2; exit 2 ;;
esac
