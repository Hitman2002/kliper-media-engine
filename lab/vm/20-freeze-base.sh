#!/bin/sh
# After a clean install and shutdown: check, hash and freeze the base, then create the first overlay.
. "$(dirname "$0")/common.sh"
pgrep -x "$VM_NAME" >/dev/null && { echo "guest still running" >&2; exit 5; }
[ ! -e "$VM_DIR/disk/INSTALLED" ] || { echo "already frozen" >&2; exit 5; }
qemu-img check "$VM_DIR/disk/base.qcow2"
sha256sum "$VM_DIR/disk/base.qcow2" > "$VM_DIR/disk/base.qcow2.sha256"
chmod 0444 "$VM_DIR/disk/base.qcow2"
qemu-img create -f qcow2 -F qcow2 -b "$VM_DIR/disk/base.qcow2" "$VM_DIR/disk/lab01.qcow2"
date -u +%FT%TZ > "$VM_DIR/disk/INSTALLED"
qemu-img info --backing-chain "$VM_DIR/disk/lab01.qcow2"
