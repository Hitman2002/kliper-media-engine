# Loaded only by the installers, after they pin this file by SHA-256. A change here requires the
# new digest in all four installers. Only the approved, offline QEMU guest, never a developer host.
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
umask 077
app=/opt/kliper-lab
private=/etc/kliper-lab

# Every check returns on its own failure. The caller must see success, errexit is not relied on.
require_guest() {
 [[ $EUID = 0 ]] || return 1
 [[ $(/usr/bin/cat /sys/class/dmi/id/sys_vendor) = QEMU ]] || return 1
 [[ $(/usr/bin/cat /sys/class/dmi/id/product_uuid) = 5b0e1d1a-6c0e-4f6f-9a43-6b7e0c2f1a01 ]] || return 1
 [[ $(/usr/bin/ls /sys/class/net) = lo ]] || return 1
 [[ $(/usr/bin/dpkg --print-architecture) = amd64 ]] || return 1
 /usr/bin/grep -qx 'VERSION_CODENAME=noble' /etc/os-release || return 1
}
