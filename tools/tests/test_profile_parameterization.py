#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The released firmware is a default, not a fixture wired into the builders.

Porting a second PW3 firmware used to mean editing three scripts by hand. The
build entry, the launcher and the screen test now take a boot profile; this
checks the parsers actually expose it, that no second hard-coded path is left
in the builders, and that the entry forwards the profile to the launcher. The
default is still 5.16.2.1.1, so a release build needs no new argument.
"""
import contextlib
import importlib.util
import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def help_of(path, name):
    module = load(path, name)
    old = sys.argv
    out = io.StringIO()
    try:
        sys.argv = [str(path), '--help']
        with contextlib.redirect_stdout(out):
            try:
                module.main()
            except SystemExit as stop:
                if stop.code not in (0, None):
                    raise
    finally:
        sys.argv = old
    return out.getvalue()


class ProfileParameterization(unittest.TestCase):
    def test_entry_offers_a_profile(self):
        self.assertIn('--profile', help_of(ROOT / 'boot/build_entry.py', 'pw3_build_entry'))

    def test_launcher_offers_a_profile(self):
        self.assertIn('--profile', help_of(ROOT / 'boot/build_launcher.py', 'pw3_build_launcher'))

    def test_builders_name_the_default_once(self):
        for relative in ('boot/build_entry.py', 'boot/build_launcher.py'):
            text = (ROOT / relative).read_text(encoding='utf-8')
            lines = [line for line in text.splitlines() if 'pw3-5.16.2.1.1.json' in line]
            self.assertEqual(len(lines), 1, '%s names the released profile in %d places' % (relative, len(lines)))
            self.assertIn('DEFAULT_PROFILE', lines[0], '%s still hard-codes the profile' % relative)

    def test_entry_forwards_the_profile_to_the_launcher(self):
        text = (ROOT / 'boot/build_entry.py').read_text(encoding='utf-8')
        self.assertIn("'--output', str(out / 'launcher'), '--profile', str(profile_file)", text,
                      'the launcher would still check the released profile')

    def test_screen_test_takes_the_profile(self):
        text = (ROOT / 'tools/run-tests.py').read_text(encoding='utf-8')
        self.assertIn("parser.add_argument('--profile'", text)
        self.assertIn("'--profile', args.profile", text)


if __name__ == '__main__':
    unittest.main()
