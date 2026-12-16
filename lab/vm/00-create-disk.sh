#!/bin/sh
# Creates the empty 20 GiB base disk and the autoinstall seed. Refuses to overwrite anything.
. "$(dirname "$0")/common.sh"
verify_iso
mkdir -p -m 700 "$VM_DIR/disk" "$VM_DIR/seed" "$VM_DIR/secrets" "$VM_DIR/boot"
[ ! -e "$VM_DIR/disk/base.qcow2" ] || { echo "base.qcow2 exists, refusing" >&2; exit 5; }
qemu-img create -f qcow2 "$VM_DIR/disk/base.qcow2" "${VM_DISK_GIB}G"
umask 077
if [ ! -e "$VM_DIR/secrets/klab-password" ]; then
    python3 -c 'import secrets,string;print("".join(secrets.choice(string.ascii_letters+string.digits) for _ in range(20)))' \
        > "$VM_DIR/secrets/klab-password"
fi
hash=$(openssl passwd -6 -stdin < "$VM_DIR/secrets/klab-password")
sed "s|@PASSWORD_HASH@|$hash|" "$HERE/autoinstall-user-data" > "$VM_DIR/seed/user-data"
: > "$VM_DIR/seed/meta-data"
genisoimage -quiet -V cidata -J -R -o "$VM_DIR/seed/seed.iso" "$VM_DIR/seed/user-data" "$VM_DIR/seed/meta-data"
# Kernel and initrd of the installer, read from the verified ISO without mounting it.
isoinfo -R -x /casper/vmlinuz -i "$VM_DIR/iso/$UBUNTU_ISO" > "$VM_DIR/boot/vmlinuz"
isoinfo -R -x /casper/initrd -i "$VM_DIR/iso/$UBUNTU_ISO" > "$VM_DIR/boot/initrd"
sha256sum "$VM_DIR/boot/vmlinuz" "$VM_DIR/boot/initrd" "$VM_DIR/seed/seed.iso" > "$VM_DIR/boot/SHA256SUMS"
echo "created. Next: 10-install.sh"
