#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The GPL patch checker on a small archive built here, not on Amazon's 360 MB.

It must say which patch failed and let an already-applied patch through, the
same two answers tools/build-kernel.sh needs from apply-patch-series.py. An
archive without the inner kernel tarball, or a patch series that cannot land,
has to fail instead of reporting a green port.
"""
import difflib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / 'tools/check-gpl-patches.py'


def unified(before, after, old, new):
    return ''.join(difflib.unified_diff(before, after, fromfile=old, tofile=new))


def make_archive(tmp, repo, extra=()):
    repo.joinpath('patches').mkdir(parents=True)
    repo.joinpath('patches/android-core').mkdir(parents=True)
    repo.joinpath('patches/0001-change.patch').write_text(
        unified(['one\n'], ['two\n'], 'a/file.txt', 'b/file.txt'))
    repo.joinpath('patches/android-core/0002-new.patch').write_text(
        unified([], ['new\n'], '/dev/null', 'b/new.txt'))
    for name, text in extra:
        repo.joinpath('patches', name).write_text(text)
    return make_archive_with_kernel(tmp, repo, seed_files={
        'file.txt': b'one\n',
        'Makefile': b'VERSION = 3\nPATCHLEVEL = 0\nSUBLEVEL = 35\n',
        'drivers/Kconfig': b'source "staging/Kconfig"\n',
        'kernel/timeconst.pl': b'#!\n',
        'fs/read_write.c': b'/* */\n',
        'net/netfilter/xt_IDLETIMER.c': b'/* */\n',
    })


def make_archive_with_kernel(tmp, repo, seed_files):
    inner = tmp / 'linux-3.0.35.tar.gz'
    with tarfile.open(inner, 'w:gz') as archive:
        for name, data in seed_files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    outer = tmp / 'Kindle_src_test.tar.gz'
    with tarfile.open(outer, 'w:gz') as archive:
        archive.add(inner, arcname='gplrelease/linux-3.0.35.tar.gz')
    return outer


def run_tool(archive, tree, repo, report):
    return subprocess.run([sys.executable, str(TOOL), str(archive), str(tree),
                           '--repo', str(repo), '--json', str(report)],
                          capture_output=True, text=True)


def by_name(rows, name):
    return next(row for row in rows if Path(row['patch']).name == name)


@unittest.skipUnless(shutil.which('patch'), 'patch(1) is not available')
class CheckGplPatches(unittest.TestCase):
    def test_all_patches_apply_and_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            repo, tree, report = tmp / 'repo', tmp / 'tree', tmp / 'report.json'
            archive = make_archive(tmp, repo)
            result = run_tool(archive, tree, repo, report)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            rows = json.loads(report.read_text())['patches']
            self.assertEqual([Path(r['patch']).name for r in rows],
                             ['0001-change.patch', '0002-new.patch'])
            self.assertTrue(all(r['status'] == 'apply' for r in rows), rows)
            # The caller's tree must be left alone: the series is applied to a
            # private scratch copy, so checking it against the extracted file
            # is still valid.
            self.assertEqual((tree / 'file.txt').read_text(), 'one\n')

    def test_later_patch_depending_on_an_earlier_created_file_applies(self):
        """A patch that edits a file created by an earlier patch must land.

        The real build applies patches cumulatively: 0001 creates binder.c and
        later patches edit it. Testing each patch against the pristine tree
        reports those later patches as targeting a missing file. The check
        must follow the build, or it produces false failures.
        """
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            repo, tree, report = tmp / 'repo', tmp / 'tree', tmp / 'report.json'
            create = unified([], ['one\n', 'two\n'], '/dev/null', 'b/new.txt')
            edit = unified(['two\n'], ['TWO\n'], 'a/new.txt', 'b/new.txt')
            # Root patch creates the file; android-core patch edits it, in the
            # same order build-kernel.sh applies them.
            repo.joinpath('patches').mkdir(parents=True)
            repo.joinpath('patches/android-core').mkdir(parents=True)
            repo.joinpath('patches/0001-create.patch').write_text(create)
            repo.joinpath('patches/android-core/0002-edit.patch').write_text(edit)
            outer = make_archive_with_kernel(tmp, repo, seed_files={
                'seed.txt': b'seed\n',
                'Makefile': b'VERSION = 3\nPATCHLEVEL = 0\nSUBLEVEL = 35\n',
                'drivers/Kconfig': b'source "staging/Kconfig"\n',
                'kernel/timeconst.pl': b'#!\n',
                'fs/read_write.c': b'/* */\n',
                'net/netfilter/xt_IDLETIMER.c': b'/* */\n',
            })
            result = run_tool(outer, tree, repo, report)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            rows = json.loads(report.read_text())['patches']
            self.assertEqual([r['status'] for r in rows], ['apply', 'apply'])
            # The edit must have seen the file the first patch created.
            self.assertNotIn('new.txt', result.stdout)
            self.assertEqual((tree / 'seed.txt').read_text(), 'seed\n')

    def test_an_incomplete_reused_tree_is_refused(self):
        """An interrupted extract that left only a Makefile must be rejected.

        Reusing such a tree makes every patch target a missing file and creates
        a flood of false failures -- exactly the mistake this tool once made.
        """
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            repo = tmp / 'repo'
            archive = make_archive(tmp, repo)
            tree = tmp / 'tree'
            tree.mkdir()
            (tree / 'Makefile').write_text('VERSION = 3\nPATCHLEVEL = 0\nSUBLEVEL = 35\n')
            result = run_tool(archive, tree, repo, tmp / 'report.json')
            self.assertEqual(result.returncode, 1)
            self.assertIn('incomplete', result.stderr)

    def test_a_patch_that_cannot_land_is_named(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            repo, tree, report = tmp / 'repo', tmp / 'tree', tmp / 'report.json'
            bad = unified(['old\n'], ['new\n'], 'a/missing.txt', 'b/missing.txt')
            archive = make_archive(tmp, repo, [('0003-bad.patch', bad)])
            result = run_tool(archive, tree, repo, report)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn('FAILED 0003-bad.patch', result.stdout)
            rows = json.loads(report.read_text())['patches']
            bad = by_name(rows, '0003-bad.patch')
            self.assertEqual(bad['status'], 'failed')
            self.assertTrue(bad['output'])

    def test_an_already_applied_patch_is_not_a_failure(self):
        """A patch whose change is already in the tree is not a failure.

        With cumulative application, a reversed patch following a patch that
        already made that change is genuinely re-appliable (status 'apply'):
        earlier tests used a pristine tree per patch, where the same patch
        looked 'already applied'. Both outcomes are non-failures; the check is
        that a patch matching the tree's current state does not fail the port.
        """
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            repo, tree, report = tmp / 'repo', tmp / 'tree', tmp / 'report.json'
            # The source archive holds 'one\n'; a patch that changes one->one
            # is a no-op that patch(1) treats as already applied.
            noop = unified(['one\n'], ['one\n'], 'a/file.txt', 'b/file.txt')
            archive = make_archive(tmp, repo, [('0004-already.patch', noop)])
            result = run_tool(archive, tree, repo, report)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            rows = json.loads(report.read_text())['patches']
            self.assertIn(by_name(rows, '0004-already.patch')['status'],
                          ('apply', 'already-applied'))

    def test_an_archive_without_the_inner_tree_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            repo = tmp / 'repo'
            repo.joinpath('patches').mkdir(parents=True)
            repo.joinpath('patches/0001-change.patch').write_text(unified(
                ['one\n'], ['two\n'], 'a/file.txt', 'b/file.txt'))
            archive = tmp / 'wrong.tar.gz'
            with tarfile.open(archive, 'w:gz') as outer:
                data = b'not a kernel\n'
                info = tarfile.TarInfo('readme.txt')
                info.size = len(data)
                outer.addfile(info, io.BytesIO(data))
            result = run_tool(archive, tmp / 'tree', repo, tmp / 'report.json')
            self.assertEqual(result.returncode, 1)
            self.assertIn('no gplrelease/linux-*.tar.gz', result.stderr)

    def test_a_wrong_kernel_version_is_refused_and_names_both(self):
        """A PW3 download that actually holds a 4.1.15 kernel must be caught.

        5.13.3 has many builds with different kernels; the checker has to say
        what it found rather than dry-running patches against the wrong tree.
        """
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            repo = tmp / 'repo'
            repo.joinpath('patches').mkdir(parents=True)
            repo.joinpath('patches/0001-change.patch').write_text(unified(
                ['one\n'], ['two\n'], 'a/file.txt', 'b/file.txt'))
            inner = tmp / 'linux-4.1.15.tar.gz'
            with tarfile.open(inner, 'w:gz') as archive:
                data = b'VERSION = 4\nPATCHLEVEL = 1\nSUBLEVEL = 15\n'
                info = tarfile.TarInfo('Makefile')
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            archive = tmp / 'wrong-model.tar.gz'
            with tarfile.open(archive, 'w:gz') as outer:
                outer.add(inner, arcname='gplrelease/linux-4.1.15.tar.gz')
            result = run_tool(archive, tmp / 'tree', repo, tmp / 'report.json')
            self.assertEqual(result.returncode, 1)
            self.assertIn('4.1.15', result.stderr)
            self.assertIn('3.0.35', result.stderr)

    def test_kernel_version_is_recorded_in_the_report(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            repo, tree, report = tmp / 'repo', tmp / 'tree', tmp / 'report.json'
            archive = make_archive(tmp, repo)
            result = run_tool(archive, tree, repo, report)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(report.read_text())['kernel_version'], '3.0.35')


if __name__ == '__main__':
    unittest.main()
