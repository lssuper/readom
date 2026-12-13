#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/find-stock-functions.py: hash search over a device's own kernel dump."""
import gzip
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / 'tools/find-stock-functions.py'
NAMES = ('pm_test_show', 'l2x0_flush_all', 'l2x0_disable', 'l2x0_inv_all')
BODIES = {name: bytes([i + 1]) * 32 for i, name in enumerate(NAMES)}


def profile():
    return {'stock_functions': {name: {'bytes': len(body),
                                        'sha256': hashlib.sha256(body).hexdigest()}
                                for name, body in BODIES.items()}}


def run(dump, base, *args):
    proc = subprocess.run([sys.executable, str(TOOL), str(dump), '--base', str(base), *args],
                          capture_output=True, text=True)
    return proc


class FindFunctions(unittest.TestCase):
    def with_files(self, data):
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        base = root / 'base.json'
        base.write_text(json.dumps(profile()))
        dump = root / 'dump.bin'
        dump.write_bytes(data)
        return tmp, dump, base

    def test_finds_bodies_in_raw_dump(self):
        data = b'\x00' * 500 + b''.join(BODIES[n] for n in NAMES) + b'\x00' * 500
        tmp, dump, base = self.with_files(data)
        with tmp:
            proc = run(dump, base)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        found = json.loads(proc.stdout)
        self.assertEqual(set(found), set(NAMES))
        self.assertEqual(found['pm_test_show']['found_at'], 500)
        self.assertEqual(found['l2x0_inv_all']['found_at'], 500 + 3 * 32)

    def test_finds_bodies_inside_a_gzip_stream(self):
        payload = b'KERNEL\x00' + b''.join(BODIES[n] for n in NAMES)
        data = b'garbage' + gzip.compress(payload) + b'trailer'
        tmp, dump, base = self.with_files(data)
        with tmp:
            proc = run(dump, base)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('gzip at offset', proc.stderr)
        self.assertEqual(len(json.loads(proc.stdout)), len(NAMES))

    def test_refuses_when_a_body_is_missing(self):
        data = b'\x00' * 100 + BODIES['pm_test_show']
        tmp, dump, base = self.with_files(data)
        with tmp:
            proc = run(dump, base)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('not found', proc.stderr)


if __name__ == '__main__':
    unittest.main()
