#!/usr/bin/env bash
# Run a command in the pinned Playwright image. Loopback only; nothing is installed on the host.
set -euo pipefail
repo="$(cd "$(dirname "$0")/../.." && pwd)"
exec docker run --rm --network host --ipc host --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -e KLIPER_API_URL -e KLIPER_E2E_TOKEN -e KLIPER_SCREENSHOTS -e KLIPER_BROWSERS -e KLIPER_STALL_PROBE \
  -v "$repo:/repo" -w /repo/frontend \
  mcr.microsoft.com/playwright:v1.66.0-noble "${@:-npx playwright test}"
