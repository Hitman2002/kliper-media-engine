#!/bin/sh
# Guest console only. Removes everything the package added. Default: print the plan.
set -eu
[ "$(id -u)" = 0 ] || { echo 'run as root on the guest console' >&2; exit 2; }
if [ "${1:-}" != "--apply" ]; then
  echo "PLAN (nothing changed): stop and remove the LAB-0A socket and proxy, delete nft table kliper_lab0a,"
  echo "remove the clipper-lab0 entry from tokens.json, restart kliper-api only."
  exit 0
fi
systemctl disable --now kliper-lab0a-proxy.socket kliper-lab0a-proxy.service 2>/dev/null || true
rm -f /etc/systemd/system/kliper-lab0a-proxy.socket /etc/systemd/system/kliper-lab0a-proxy.service
systemctl daemon-reload
nft delete table inet kliper_lab0a 2>/dev/null || true
# tokens.json: drop only the entry of the actor clipper-lab0; the path is passed by the owner
if [ -n "${LAB0A_TOKENS_JSON:-}" ]; then
  python3 -I - "$LAB0A_TOKENS_JSON" <<'PY'
import json, sys
path = sys.argv[1]
data = json.load(open(path))
items = data if isinstance(data, list) else data["tokens"]
kept = [e for e in items if e.get("actor") != "clipper-lab0"]
json.dump(kept if isinstance(data, list) else {**data, "tokens": kept}, open(path, "w"), indent=2)
PY
  systemctl restart kliper-api.service
fi
ss -ltn
nft list ruleset
