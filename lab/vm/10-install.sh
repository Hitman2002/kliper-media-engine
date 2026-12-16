#!/bin/sh
# Unattended offline Ubuntu Server install into base.qcow2. QEMU exits when the guest reboots.
. "$(dirname "$0")/common.sh"
verify_iso
[ -e "$VM_DIR/disk/base.qcow2" ] && [ ! -e "$VM_DIR/disk/INSTALLED" ] || { echo "fresh base.qcow2 required" >&2; exit 5; }
# shellcheck disable=SC2046
exec qemu-system-x86_64 $(guest_common) -no-reboot \
    -drive file="$VM_DIR/disk/base.qcow2",if=virtio,format=qcow2 \
    -drive file="$VM_DIR/iso/$UBUNTU_ISO",media=cdrom,readonly=on,format=raw \
    -drive file="$VM_DIR/seed/seed.iso",media=cdrom,readonly=on,format=raw \
    -kernel "$VM_DIR/boot/vmlinuz" -initrd "$VM_DIR/boot/initrd" \
    -append "autoinstall ds=nocloud quiet"
