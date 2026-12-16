#!/bin/sh
# Boots only the overlay. The offline package medium is read-only. Optional export disk for clips.
. "$(dirname "$0")/common.sh"
[ -e "$VM_DIR/disk/INSTALLED" ] || { echo "freeze the base first" >&2; exit 5; }
(cd "$VM_DIR/offline" && sha256sum -c "$OFFLINE_ISO.sha256" >/dev/null) || { echo "offline ISO hash mismatch" >&2; exit 4; }
extra=""
[ -e "$VM_DIR/disk/export.img" ] && extra="-drive file=$VM_DIR/disk/export.img,if=virtio,format=raw"
# Sound goes through the host sound server only. No network and no shared folders exist.
# shellcheck disable=SC2046,SC2086
exec qemu-system-x86_64 $(guest_common) \
    -audiodev "${VM_AUDIO:-pa},id=snd0" -device intel-hda -device hda-duplex,audiodev=snd0 \
    -drive file="$VM_DIR/disk/lab01.qcow2",if=virtio,format=qcow2 \
    -drive file="$VM_DIR/offline/$OFFLINE_ISO",media=cdrom,readonly=on,format=raw $extra
