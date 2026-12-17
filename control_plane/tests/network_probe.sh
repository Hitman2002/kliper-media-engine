#!/bin/sh
# Runs only inside a private user, mount and network namespace made by test_network_plan.py.
# Applies the real network plan with the real ip and nft, then probes what the rules allow.
set -eu
python=$1
probe=$2
[ "$(id -u)" = 0 ]
[ "$(ls /proc/self/fd >/dev/null; ip -o link show | wc -l)" = 1 ]  # only loopback: not the host network
mount -t tmpfs tmpfs /run
sh "$probe/network-plan.sh" > network.sh
bash -eu network.sh >/dev/null
for ns in kl-gw01 kl-mtx kl-reader; do
    echo "== $ns"
    ip netns exec "$ns" nft list ruleset
    ip -n "$ns" -4 route show
done
"$python" -I "$probe/network_probe.py"
