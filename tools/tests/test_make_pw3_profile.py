#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/make-pw3-profile.py: it must fill in only what the probe measured."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / 'tools/make-pw3-profile.py'
BASE = json.loads((ROOT / 'boot/profiles/pw3-5.16.2.1.1.json').read_text())
FUNCTIONS = ('pm_test_show', 'l2x0_flush_all', 'l2x0_disable', 'l2x0_inv_all')
WIFI_BOARD = '/opt/ar6k/target/AR6003/hw2.1.1/bin/AR6003_wfo_calfile.bin'
WIFI_FIRMWARE = '/opt/ar6k/target/AR6003/hw2.1.1/bin/fw-4.bin'


def report(**overrides):
    rows = {
        'schema': 'pw3-firmware-probe-1',
        'firmware': '5.13.3',
        'kernel_release': '3.0.35-lab126',
        'kernel_version': '#2 PREEMPT Fri Sep 25 23:12:57 UTC 2020',
        'cpu_hardware': 'Wario',
        'cmdline': BASE['cmdline_base'] + ' root=/dev/mmcblk0p1 rootwait',
        'wifi_board': WIFI_BOARD,
        'wifi_firmware': WIFI_FIRMWARE,
        'wifi_board_present': '1',
        'wifi_firmware_present': '1',
    }
    for i, name in enumerate(FUNCTIONS):
        rows['function/%s/hex' % name] = ('%02x' % (i + 1)) * 256
    rows.update(overrides)
    return ''.join('%s=%s\n' % (k, v) for k, v in rows.items())


def run(rows, *args):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'fields.txt'
        path.write_text(rows)
        proc = subprocess.run([sys.executable, str(TOOL), str(path), *args],
                              capture_output=True, text=True)
    return proc


class MakeProfile(unittest.TestCase):
    def test_a_probe_becomes_an_unverified_profile(self):
        proc = run(report())
        self.assertEqual(proc.returncode, 0, proc.stderr)
        profile = json.loads(proc.stdout)
        self.assertEqual(profile['supported_zh'].split('固件 ')[-1], '5.13.3')
        self.assertEqual(profile['stock_kernel_version'], '#2 PREEMPT Fri Sep 25 23:12:57 UTC 2020')
        self.assertEqual(profile['cmdline_base'], BASE['cmdline_base'])
        self.assertEqual(profile['ram'], BASE['ram'])
        self.assertIn('unverified', profile['port_status'])
        for i, name in enumerate(FUNCTIONS):
            self.assertEqual(profile['stock_functions'][name]['bytes'], 64)
            body = bytes([i + 1]) * 64
            self.assertEqual(profile['stock_functions'][name]['sha256'], hashlib.sha256(body).hexdigest())

    def test_a_different_function_length_is_used_consistently(self):
        proc = run(report(), '--function-bytes', '128')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        profile = json.loads(proc.stdout)
        self.assertTrue(all(f['bytes'] == 128 for f in profile['stock_functions'].values()))

    def test_a_root_shell_function_file_is_used_as_measured(self):
        bodies = {n: bytes([i + 5]) * (20 + i) for i, n in enumerate(FUNCTIONS)}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report_file = root / 'fields.txt'
            report_file.write_text(report())
            func_file = root / 'functions.txt'
            func_file.write_text(''.join(
                'function/%s/bytes=%d\n%s\n\n' % (n, len(b), b.hex()) for n, b in bodies.items()))
            proc = subprocess.run([sys.executable, str(TOOL), str(report_file),
                                   '--functions', str(func_file)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        profile = json.loads(proc.stdout)
        for n, b in bodies.items():
            self.assertEqual(profile['stock_functions'][n]['bytes'], len(b))
            self.assertEqual(profile['stock_functions'][n]['sha256'], hashlib.sha256(b).hexdigest())

    def test_an_unreadable_function_is_refused(self):
        proc = run(report(**{'function/l2x0_disable/hex': 'unavailable'}))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('l2x0_disable', proc.stderr)

    def test_a_wrong_board_is_refused(self):
        proc = run(report(cpu_hardware='SomethingElse'))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('Wario', proc.stderr)

    def test_a_different_cmdline_is_refused(self):
        proc = run(report(cmdline='console=other root=/dev/mmcblk0p1 rootwait'))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('cmdline', proc.stderr)

    def test_a_moved_wifi_file_is_refused(self):
        proc = run(report(wifi_board='/somewhere/else.bin'))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('wifi_board', proc.stderr)


if __name__ == '__main__':
    unittest.main()
