#!/bin/bash
# usage: cycle-only.sh TARGET_SHA PACKAGE_SHA256
# check, apply, rollback and apply on the installation with the medium's own modes.
. /sim/campaign.sh
. /sim/cycle.sh
mkdir -p /tmp/sim
echo "installed files executable on the medium: $(find /opt/kliper-lab/venv/lib/python3.12/site-packages/lab -type f -perm 555 | wc -l)"
cycle originals
expect 'services active' active
expect 'API ready' health
slot_status >/dev/null; sleep 16 # the first call creates the test channel
expect 'slot stopped and reliable' grep -q ' stopped True False$' <(slot_status)
echo "RESULT passed=$passed failed=$failed"
((failed == 0))
