#!/bin/sh
# Name: PW3 Kernel Partition Dump
# Author: Readom porting tools
# DontUseFBInk
# SPDX-License-Identifier: Apache-2.0
#
# The firmware probe could read /proc/version and the stock command line, but
# /proc/kallsyms hid the four kernel symbol addresses even under su. The next
# way to pin those functions is to read the stock kernel image off the eMMC
# and work out the symbols from that image on a computer.
#
# This script is READ-ONLY on the devices. It copies the first 16 MiB of each
# candidate block device into documents/pw3-firmware-probe/kernel/ so the
# kernel image can be found. Nothing in the stock system is changed.

set -u
B=/bin/busybox
[ -d /mnt/us/documents ] || { echo 'Run this on the Kindle.' >&2; exit 1; }
[ -x "$B" ] || B=busybox
OUT=/mnt/us/pw3-firmware-probe/kernel
"$B" mkdir -p "$OUT" || exit 1
if ! "$B" mkdir "$OUT/.running" 2>/dev/null; then
    exit 0
fi
trap '"$B" rmdir "$OUT/.running" 2>/dev/null || true' 0 1 2 15

INFO=$OUT/block-info.txt
DONE=$OUT/dump-complete.txt
: > "$INFO"
: > "$DONE"

{
    printf 'schema=pw3-kernel-dump-1\n'
    printf '\n[partitions]\n'
    "$B" cat /proc/partitions 2>/dev/null
    printf '\n[block devices]\n'
    for dev in /sys/class/block/mmcblk0 /sys/class/block/mmcblk0boot* /sys/class/block/mmcblk0p*; do
        [ -d "$dev" ] || continue
        name=${dev#/sys/class/block/}
        printf '%s' "$name"
        for field in size start ro force_ro; do
            [ -r "$dev/$field" ] && printf ' %s=%s' "$field" "$("$B" cat "$dev/$field" 2>/dev/null)"
        done
        printf '\n'
    done
} >> "$INFO"

for dev in /dev/mmcblk0boot0 /dev/mmcblk0boot1 /dev/mmcblk0p1 /dev/mmcblk0p2 /dev/mmcblk0p3 /dev/mmcblk0p4 /dev/mmcblk0; do
    [ -r "$dev" ] || continue
    name=${dev#/dev/}
    file=$OUT/$name.first16m.bin
    if "$B" dd if="$dev" of="$file" bs=1M count=16 2>/dev/null; then
        sum=$("$B" sha256sum "$file" 2>/dev/null | "$B" cut -d ' ' -f 1)
        printf '%s bytes=%s sha256=%s\n' "$name" "$("$B" wc -c < "$file")" "$sum" >> "$DONE"
    else
        printf '%s dump=failed\n' "$name" >> "$DONE"
    fi
done
printf 'dump_complete=1\n' >> "$DONE"
# Intentionally no stdout: see the header.
