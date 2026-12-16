# Sourced before writes. Only the approved, offline QEMU guest, never a developer host.
set -euo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
[[ $EUID = 0 && $(cat /sys/class/dmi/id/sys_vendor) = QEMU ]]
[[ $(cat /sys/class/dmi/id/product_uuid) = 5b0e1d1a-6c0e-4f6f-9a43-6b7e0c2f1a01 ]]
[[ $(ls /sys/class/net) = lo && $(dpkg --print-architecture) = amd64 ]]
grep -qx 'VERSION_CODENAME=noble' /etc/os-release
app=/opt/kliper-lab
private=/etc/kliper-lab
