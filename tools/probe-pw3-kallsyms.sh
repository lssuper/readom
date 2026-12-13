#!/bin/sh
# Name: PW3 Kernel Function Bytes
# Author: Readom porting tools
# DontUseFBInk
# SPDX-License-Identifier: Apache-2.0
#
# The first probe found /proc/kallsyms but every address was 00000000: the
# stock kernel has kptr_restrict set. As root we can often lower it for the
# duration of a script, read the four function bodies from /dev/mem and put it
# back. This script only reads kernel memory and writes into pw3-firmware-probe.

set -u
B=/bin/busybox
[ -d /mnt/us/documents ] || { echo 'Run this on the Kindle.' >&2; exit 1; }
[ -x "$B" ] || B=busybox
OUT=/mnt/us/pw3-firmware-probe
"$B" mkdir -p "$OUT" || exit 1
if ! "$B" mkdir "$OUT/.running" 2>/dev/null; then
    exit 0
fi
trap '"$B" rmdir "$OUT/.running" 2>/dev/null || true' 0 1 2 15

F=$OUT/function-bytes.txt
: > "$F"
say() { printf '%s=%s\n' "$1" "$2" >> "$F"; }
note() { printf '# %s\n' "$*" >> "$F"; }

RESTRICT=/proc/sys/kernel/kptr_restrict
old=unavailable
if [ -r "$RESTRICT" ]; then
    old=$("$B" cat "$RESTRICT" 2>/dev/null)
    say kptr_restrict_before "$old"
    if echo 0 > "$RESTRICT" 2>/dev/null; then
        say kptr_restrict_lowered 1
    else
        say kptr_restrict_lowered 0
        note 'could not write kptr_restrict; addresses may stay hidden'
    fi
else
    say kptr_restrict_before unavailable
fi

if [ ! -r /dev/mem ] || [ ! -r /proc/kallsyms ]; then
    say function_source unavailable
else
    say function_source /dev/mem
    for name in pm_test_show l2x0_flush_all l2x0_disable l2x0_inv_all; do
        addr=$("$B" awk -v n="$name" '$3==n {print $1; exit}' /proc/kallsyms 2>/dev/null)
        if [ -z "$addr" ] || [ "$addr" = 00000000 ] || [ "$addr" = 0 ]; then
            say "function/$name/address" unavailable
            note "$name still hidden"
            continue
        fi
        hexaddr=$addr
        case "$hexaddr" in 0x*) ;; *) hexaddr=0x$hexaddr ;; esac
        phys=$((hexaddr - 0x40000000))
        if [ "$phys" -lt 0 ]; then
            say "function/$name/address" "$addr"
            say "function/$name/hex" unavailable
            note "$name maps below PHYS_OFFSET"
            continue
        fi
        raw="$OUT/$name.raw"
        if "$B" dd if=/dev/mem bs=1 skip="$phys" count=256 of="$raw" 2>/dev/null && [ "$("$B" wc -c < "$raw")" = 256 ]; then
            say "function/$name/address" "$addr"
            say "function/$name/hex" "$("$B" od -An -tx1 -v "$raw" | "$B" tr -d ' \n')"
        else
            say "function/$name/address" "$addr"
            say "function/$name/hex" unavailable
            note "$name /dev/mem read failed"
        fi
        "$B" rm -f "$raw"
    done
fi

if [ -n "$old" ] && [ "$old" != unavailable ]; then
    echo "$old" > "$RESTRICT" 2>/dev/null || note 'could not restore kptr_restrict'
    say kptr_restrict_after "$("$B" cat "$RESTRICT" 2>/dev/null)"
fi
say probe_complete 1
# Intentionally no stdout.
