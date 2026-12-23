#!/bin/sh
# Guest console only. Default: print the plan. Change the guest only with --apply AND a written approval reference.
set -eu
[ "$(id -u)" = 0 ] || { echo 'run as root on the guest console' >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
if [ "${1:-}" != "--apply" ] || [ -z "${LAB0A_APPROVAL_REF:-}" ]; then
  echo "PLAN (nothing changed): install kliper-lab0a-proxy.socket/.service, load nft table kliper_lab0a, start the socket."
  echo "Apply needs: --apply and LAB0A_APPROVAL_REF=<written approval>."
  exit 0
fi
( cd "$here" && sha256sum -c SHA256SUMS ) || { echo 'package hashes differ' >&2; exit 3; }
nft list ruleset > /root/lab0a-ruleset.before
ss -ltn > /root/lab0a-ss.before
install -m 0644 "$here/kliper-lab0a-proxy.socket" /etc/systemd/system/kliper-lab0a-proxy.socket
install -m 0644 "$here/kliper-lab0a-proxy.service" /etc/systemd/system/kliper-lab0a-proxy.service
nft -c -f "$here/guest-rules.nftconf"
nft -f "$here/guest-rules.nftconf"
systemctl daemon-reload
systemctl enable --now kliper-lab0a-proxy.socket
ss -ltn
