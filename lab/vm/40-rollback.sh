#!/bin/sh
# New empty overlay over the frozen base. The old overlay is kept, never deleted.
. "$(dirname "$0")/common.sh"
pgrep -x "$VM_NAME" >/dev/null && { echo "guest still running" >&2; exit 5; }
echo "$(cat "$VM_DIR/disk/base.qcow2.sha256" | cut -d' ' -f1)  $VM_DIR/disk/base.qcow2" | sha256sum -c - >/dev/null
stamp=$(date -u +%Y%m%dT%H%M%SZ)
mv "$VM_DIR/disk/lab01.qcow2" "$VM_DIR/disk/lab01.$stamp.qcow2.old"
qemu-img create -f qcow2 -F qcow2 -b "$VM_DIR/disk/base.qcow2" "$VM_DIR/disk/lab01.qcow2"
echo "kept $VM_DIR/disk/lab01.$stamp.qcow2.old"
