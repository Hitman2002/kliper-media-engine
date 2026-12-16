#!/bin/sh
# One private overlay, two immutable media. The application digest comes from the reviewed handoff.
. "$(dirname "$0")/common.sh"
[ -f "$VM_DIR/disk/INSTALLED" ] && [ "$#" = 1 ] && [ "${#1}" = 64 ] || exit 5
case "$1" in *[!0-9a-f]*) exit 5;; esac
python3 -I "$HERE/check_disk.py" "$VM_DIR/disk"
cd "$VM_DIR"
for file in offline/KLIPER_APP.iso "offline/$OFFLINE_ISO" disk/base.qcow2; do
    [ "$(realpath "$file")" = "$VM_DIR/$file" ] || exit 5
done
printf '%s  %s\n' "$BASE_SHA256" disk/base.qcow2 "$OFFLINE_SHA256" "offline/$OFFLINE_ISO" "$1" offline/KLIPER_APP.iso | sha256sum -c -
# shellcheck disable=SC2046
exec qemu-system-x86_64 $(guest_common) -boot order=c \
    -audiodev pa,id=snd0 -device intel-hda -device hda-output,audiodev=snd0 \
    -drive file=disk/lab01.qcow2,if=virtio,format=qcow2 \
    -drive file="offline/$OFFLINE_ISO",media=cdrom,if=ide,index=2,readonly=on,format=raw \
    -drive file=offline/KLIPER_APP.iso,media=cdrom,if=ide,index=3,readonly=on,format=raw
