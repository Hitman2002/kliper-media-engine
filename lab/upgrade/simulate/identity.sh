#!/bin/bash
# The double of the approved guest's firmware identity, inside this container only.
[[ -f /.dockerenv && $EUID = 0 ]] || { echo 'container only' >&2; exit 99; }
mountpoint -q /sys/class/dmi/id/sys_vendor && exit 0
echo QEMU > /run/sim-vendor
echo 5b0e1d1a-6c0e-4f6f-9a43-6b7e0c2f1a01 > /run/sim-uuid
mount --bind /run/sim-vendor /sys/class/dmi/id/sys_vendor
mount --bind /run/sim-uuid /sys/class/dmi/id/product_uuid
