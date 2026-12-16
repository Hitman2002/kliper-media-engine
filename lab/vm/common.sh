# Sourced by the other scripts. Never run as root. Never touches libvirt, bridges or host networking.
set -eu
[ "$(id -u)" -ne 0 ] || { echo "run as the normal user, not root" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd)
. "$HERE/vm.env"
VM_DIR=${VM_DIR:-$HOME/Projects/kliper-lab-vm}
case "$VM_DIR" in /*) ;; *) exit 2;; esac
case "$VM_DIR" in *[!A-Za-z0-9_./-]*) exit 2;; esac
[ -d "$VM_DIR" ] && [ "$(stat -c %a "$VM_DIR")" = 700 ] || { echo "private VM_DIR (mode 700) required: $VM_DIR" >&2; exit 2; }
for t in qemu-system-x86_64 qemu-img; do
    command -v "$t" >/dev/null || { echo "$t missing: the owner must install qemu-system-x86 and qemu-utils first" >&2; exit 3; }
done
[ -w /dev/kvm ] || { echo "no KVM access" >&2; exit 3; }
verify_iso() {
    echo "$UBUNTU_ISO_SHA256  $VM_DIR/iso/$UBUNTU_ISO" | sha256sum -c - >/dev/null \
        || { echo "Ubuntu ISO hash mismatch" >&2; exit 4; }
}
# Fixed hardware: no network device, no host share, no USB passthrough, no GPU passthrough.
guest_common() {
    echo -machine q35,accel=kvm -cpu host -smp "$VM_CPUS" -m "$VM_MEM_MIB" -uuid "$VM_UUID" \
        -name "$VM_NAME,process=$VM_NAME" -nic none -nodefaults -monitor none -serial none -parallel none \
        -rtc base=utc -device virtio-rng-pci -vga std -display gtk
}
