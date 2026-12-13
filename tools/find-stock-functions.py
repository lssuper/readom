#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Find the pinned stock-kernel function bodies in a dumped kernel image.

The handover pins four functions by length and SHA-256. A different firmware
build may hide /proc/kallsyms, but if those functions are unchanged from the
verified 5.16.2.1.1 build their exact bodies are still in the device's own
kernel image. This tool searches for them by hash; finding them is positive
evidence from the device itself, not an assumption.

It searches the raw dump and every gzip stream it can decompress from it
(ARM zImage carries a gzip-compressed kernel). It never patches or writes to
the dump. If every function is found in one image it prints the stock_functions
object for the new profile; otherwise it exits 1 and says which are missing.

Usage:
  tools/find-stock-functions.py dump/mmcblk0p1.first16m.bin
  tools/find-stock-functions.py dump.bin --output functions.json
"""
import argparse
import hashlib
import json
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'boot/profiles/pw3-5.16.2.1.1.json'
NAMES = ('pm_test_show', 'l2x0_flush_all', 'l2x0_disable', 'l2x0_inv_all')


def candidates(data):
    yield ('raw dump', data)
    start = 0
    found = 0
    while found < 12:
        at = data.find(b'\x1f\x8b\x08', start)
        if at < 0:
            break
        start = at + 1
        try:
            obj = zlib.decompressobj(16 + zlib.MAX_WBITS)
            out = obj.decompress(data[at:])
            out += obj.flush()
        except zlib.error:
            continue
        if len(out) < 64:
            continue
        found += 1
        yield ('gzip at offset 0x%x' % at, out)


def find(data, length, digest):
    target = bytes.fromhex(digest)
    step = 4096
    for begin in range(0, max(1, len(data) - length + 1), step):
        block = data[begin:begin + step + length - 1]
        for rel in range(len(block) - length + 1):
            if hashlib.sha256(block[rel:rel + length]).digest() == target:
                return begin + rel
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('dump', type=Path)
    ap.add_argument('--base', type=Path, default=BASE)
    ap.add_argument('--output', type=Path)
    a = ap.parse_args(argv)
    base = json.loads(a.base.read_text(encoding='utf-8'))
    wanted = base['stock_functions']
    data = a.dump.read_bytes()
    hits = {}
    for label, image in candidates(data):
        row = {}
        for name in NAMES:
            offset = find(image, wanted[name]['bytes'], wanted[name]['sha256'])
            if offset is not None:
                row[name] = offset
        print('%s: %d/%d' % (label, len(row), len(NAMES)), file=sys.stderr)
        if len(row) == len(NAMES):
            hits = row
            break
    if not hits:
        print('stock functions not found; the firmware changed these bodies or the kernel image was not dumped',
              file=sys.stderr)
        return 1
    result = {}
    for name in NAMES:
        result[name] = dict(wanted[name])
        result[name]['found_at'] = hits[name]
    text = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if a.output:
        a.output.write_text(text, encoding='utf-8')
    else:
        sys.stdout.write(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
