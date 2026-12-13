#!/bin/sh
# Name: PW3 Firmware Profile Probe
# Author: Readom porting tools
# DontUseFBInk
# SPDX-License-Identifier: Apache-2.0
#
# Collect the facts a Readom boot profile for THIS PW3 firmware needs. Runs on
# the Kindle's stock system, writes only inside /mnt/us/pw3-firmware-probe/.
# It never modifies the stock system, the user store outside that folder, or
# the Android install.
#
# The profile cannot be invented on a computer: the handover executes four
# functions from the stock kernel, so the build has to be pinned to the exact
# kernel build on this device. This probe reads those function bodies from
# /dev/mem when the jailbroken kernel allows it, and reports the exact version
# strings and file paths in all cases.
#
# Usage: copy to documents/, tap it in the library, reconnect USB, open
# pw3-firmware-probe/profile-fields.txt and hand that file to
# tools/make-pw3-profile.py on the computer.

set -u
B=/bin/busybox
OUT=/mnt/us/pw3-firmware-probe
[ -d /mnt/us/documents ] || { echo 'Run this on the Kindle, not on a computer.' >&2; exit 1; }
[ -x "$B" ] || B=busybox

"$B" mkdir -p "$OUT" || exit 1
if ! "$B" mkdir "$OUT/.running" 2>/dev/null; then
    echo 'A profile probe is already running.' >&2
    exit 0
fi
trap '"$B" rmdir "$OUT/.running" 2>/dev/null || true' 0 1 2 15

F=$OUT/profile-fields.txt
: > "$F"
say() { printf '%s=%s\n' "$1" "$2" >> "$F"; }
note() { printf '%s\n' "$*" >> "$F"; }
sha() { [ -r "$1" ] && "$B" sha256sum "$1" 2>/dev/null | "$B" cut -d ' ' -f 1 || echo unavailable; }

say schema pw3-firmware-probe-1
say firmware "$("$B" head -n 1 /etc/version.txt 2>/dev/null | "$B" tr -d '\r')"
say kernel_release "$("$B" uname -r 2>/dev/null)"
say kernel_version "$("$B" uname -v 2>/dev/null)"
say kernel_uname "$("$B" uname -a 2>/dev/null)"
say cmdline "$("$B" cat /proc/cmdline 2>/dev/null)"
say cpu_hardware "$("$B" awk -F': ' '/^Hardware/ {print $2; exit}' /proc/cpuinfo 2>/dev/null)"
say user_mount /mnt/base-us
say version_txt_sha256 "$(sha /etc/version.txt)"
say proc_version_sha256 "$(sha /proc/version)"

# The two Wi-Fi files the stock system actually uses. On PW3 they live under
# /opt/ar6k; a different firmware could move them, so record what is present.
BOARD=/opt/ar6k/target/AR6003/hw2.1.1/bin/AR6003_wfo_calfile.bin
FW=/opt/ar6k/target/AR6003/hw2.1.1/bin/fw-4.bin
say wifi_board "$BOARD"
say wifi_firmware "$FW"
say wifi_board_present "$([ -r "$BOARD" ] && echo 1 || echo 0)"
say wifi_firmware_present "$([ -r "$FW" ] && echo 1 || echo 0)"
say wifi_board_sha256 "$(sha "$BOARD")"
say wifi_firmware_sha256 "$(sha "$FW")"

# Display data is generated on the device at every start, but recording these
# hashes here tells us whether this firmware exposes the same interface the
# 5.16.2.1.1 profile uses.
say panel_waveform_source "$("$B" cat /proc/eink/waveform/source 2>/dev/null)"
say panel_waveform_sha256 "$(sha /proc/eink/panel/waveform/data)"
say stock_waveform_sha256 "$(sha /proc/eink/waveform/data)"

# Four functions the handover calls in the stock kernel. PAGE_OFFSET is
# 0xc0000000 and PHYS_OFFSET is 0x80000000 on Wario, so a kernel logical
# address maps to /dev/mem at address - 0x40000000. 256 bytes is enough to
# choose a stable fingerprint length on the computer afterwards.
if [ ! -r /dev/mem ] || [ ! -r /proc/kallsyms ]; then
    say function_source unavailable
else
    say function_source /dev/mem
    for name in pm_test_show l2x0_flush_all l2x0_disable l2x0_inv_all; do
        addr=$("$B" awk -v n="$name" '$3==n {print $1; exit}' /proc/kallsyms 2>/dev/null)
        if [ -z "$addr" ] || [ "$addr" = 00000000 ]; then
            say "function/$name/address" unavailable
            note "# $name: not readable from /proc/kallsyms (kptr_restrict?)"
            continue
        fi
        # /proc/kallsyms prints hex without the 0x prefix. Without it the shell
        # reads c03f1234 as a variable name and computes a negative offset.
        hexaddr=$addr
        case "$hexaddr" in 0x*) ;; *) hexaddr=0x$hexaddr ;; esac
        phys=$((hexaddr - 0x40000000))
        if [ "$phys" -lt 0 ]; then
            say "function/$name/address" "$addr"
            say "function/$name/hex" unavailable
            note "# $name: address below PHYS_OFFSET; kernel mapping is not the expected one"
            continue
        fi
        raw="$OUT/$name.raw"
        if "$B" dd if=/dev/mem bs=1 skip="$phys" count=256 of="$raw" 2>/dev/null && [ "$("$B" wc -c < "$raw")" = 256 ]; then
            say "function/$name/address" "$addr"
            say "function/$name/hex" "$("$B" od -An -tx1 -v "$raw" | "$B" tr -d ' \n')"
        else
            say "function/$name/address" "$addr"
            say "function/$name/hex" unavailable
            note "# $name: /dev/mem read failed; STRICT_DEVMEM may be on"
        fi
        "$B" rm -f "$raw"
    done
fi

say probe_complete 1
# No stdout: sh_integration's FBInk wrapper is disabled in the header, and a
# quick script that prints can leave the Kindle's app manager showing a
# spurious "application error" after the report has already been written.
