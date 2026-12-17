#!/bin/bash
# The part of runtime.sh and First Live step 1 the control services need. Network namespaces and
# links only; the container cannot load the SquashFS or set the namespace sysctls.
set -euo pipefail
systemd-tmpfiles --create /etc/tmpfiles.d/kliper-lab.conf
if [[ ! -e /run/netns/kl-gw01 ]]; then
 grep -E '^ip (netns add|link add|-n )' /opt/kliper-lab/slot/network.sh | bash -e
 # network.sh does this inside a loop with sysctls the container cannot set.
 for ns in kl-gw01 kl-mtx kl-reader; do ip -n "$ns" link set lo up; done
 install -m600 -o kl-mtx -g kl-mtx /etc/kliper-lab/mediamtx.yml /run/kliper-lab/mtx/
 install -m640 -o kl-supervisor -g kl-gw01 /etc/kliper-lab/publish /run/kliper-lab/ch01/input/
fi
systemctl start kliper-db kliper-api kliper-mtx kliper-authority kliper-broker kliper-supervisor
