#!/bin/sh
# Print only. No network operations on the invoking machine.
cat <<'PLAN'
ip netns add kl-gw01
ip netns add kl-mtx
ip netns add kl-reader
ip link add uplink netns kl-gw01 type veth peer name m01 netns kl-mtx
ip link add view netns kl-reader type veth peer name reader netns kl-mtx
ip -n kl-gw01 addr add 10.63.0.1/30 dev uplink
ip -n kl-mtx addr add 10.63.0.2/30 dev m01
ip -n kl-reader addr add 10.63.2.2/30 dev view
ip -n kl-mtx addr add 10.63.2.1/30 dev reader
ip -n kl-mtx addr add 10.63.1.1/32 dev lo
for ns in kl-gw01 kl-mtx kl-reader; do
  ip netns exec "$ns" sysctl -w net.ipv4.ip_forward=0
  ip netns exec "$ns" sysctl -w net.ipv6.conf.all.disable_ipv6=1
  ip -n "$ns" link set lo up
done
ip netns exec kl-gw01 nft -f gateway.nft
ip netns exec kl-mtx nft -f mtx.nft
ip netns exec kl-reader nft -f reader.nft
ip -n kl-gw01 link set uplink up
ip -n kl-mtx link set m01 up
ip -n kl-reader link set view up
ip -n kl-mtx link set reader up
ip -n kl-gw01 route add 10.63.1.1/32 via 10.63.0.2
PLAN
