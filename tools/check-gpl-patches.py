#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Dry-run the kernel patches against a firmware's Amazon GPL source archive.

A firmware port cannot be declared buildable from a version string alone: the
patches have to land on that firmware's own kernel tree. This extracts the
inner `gplrelease/linux-*.tar.gz` from an Amazon archive and checks every patch
this repository applies to a kernel, in the order tools/build-kernel.sh uses.
It never builds and never writes to a device.

The patches are applied to a private scratch copy of the tree, in order, each
one on top of the previous. That is what the real build does. Testing patches
independently against the pristine tree gives false failures: an early patch
creates files (binder.c, ashmem.c, ...) that later patches then modify, so a
later patch looked at alone can appear to target a missing file. Cumulative
application is the only check that matches the build. The caller's TREE is
never modified; only the scratch copy is.

Amazon publishes one archive per build, and a firmware such as 5.13.3 has
several builds with *different* kernels (PW3/Wario uses a 3.0.35 kernel, other
models use 4.1.15). So the tool reads the kernel version from the archive
rather than assuming one, and refuses a tree that does not match the version
the port targets. That mismatch is exactly how a wrong download is caught.

Usage: check-gpl-patches.py ARCHIVE TREE [--repo DIR] [--json REPORT]
                                  [--expect-kernel VERSION]
  ARCHIVE  Amazon's Kindle_src_<firmware>_<build>.tar.gz
  TREE     directory to extract the inner kernel source into (reused if present)
  --repo   repository holding patches/ (defaults to this tool's repository)
  --json   write a machine-readable report as well as the summary
  --expect-kernel  kernel version this port targets (default 3.0.35 for PW3)
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_KERNEL = '3.0.35'


def kernel_members(archive):
    found = []
    for member in archive.getmembers():
        parts = tuple(PurePosixPath(member.name).parts)
        if len(parts) != 2 or parts[0] != 'gplrelease':
            continue
        if parts[1].startswith('linux-') and parts[1].endswith('.tar.gz'):
            found.append((member, parts[1][len('linux-'):-len('.tar.gz')]))
    return found


def inner_member(archive, expected):
    found = kernel_members(archive)
    if not found:
        raise SystemExit('no gplrelease/linux-*.tar.gz in the archive')
    names = [name for _, name in found]
    for member, version in found:
        if version == expected:
            return member, version
    raise SystemExit(
        'archive kernel version(s) %s do not match the expected %s; '
        'this is usually a download for a different Kindle model/build'
        % (', '.join(sorted(set(names))), expected))


def kernel_version_of_tree(tree):
    makefile = tree / 'Makefile'
    if not makefile.is_file():
        return None
    text = makefile.read_text(encoding='utf-8', errors='replace')
    def field(key):
        m = re.search(r'^%s\s*=\s*(\S+)' % key, text, re.M)
        return m.group(1) if m else None
    version, patch, sub = field('VERSION'), field('PATCHLEVEL'), field('SUBLEVEL')
    return '.'.join(v for v in (version, patch, sub) if v is not None) or None


def safe_extract(archive, destination):
    for member in archive.getmembers():
        parts = PurePosixPath(member.name).parts
        if PurePosixPath(member.name).is_absolute() or '..' in parts:
            raise SystemExit('unsafe path in archive: ' + member.name)
    try:
        archive.extractall(destination, filter='data')
    except TypeError:
        # Python before 3.12 has no extraction filters; the path check above
        # is the one this tool needs, and the archive is Amazon's own release.
        archive.extractall(destination)


VERIFY_MARKER = '.pw3-source-verified'


def tree_is_complete(tree):
    """A complete extract has these files, not just a Makefile.

    An interrupted extract can leave a Makefile (and so a readable version)
    while most of the tree is missing. Reusing that tree makes every patch
    appear to target a missing file. The build script uses the same marker
    idea; check both the marker and representative files from several
    subtrees so a partial or hand-edited tree is never silently reused.
    """
    return tree_has_files(tree) and (tree / VERIFY_MARKER).is_file()


def tree_has_files(tree):
    """Check the representative files, independent of the verify marker.

    Used right after a fresh extract, before the marker is written.
    """
    required = [
        ('Makefile',), ('drivers', 'Kconfig'), ('kernel', 'timeconst.pl'),
        ('fs', 'read_write.c'), ('net', 'netfilter', 'xt_IDLETIMER.c'),
    ]
    return all(tree.joinpath(*parts).is_file() for parts in required)


def extract_kernel(archive_path, tree, expected):
    if tree.exists() and any(tree.iterdir()):
        version = kernel_version_of_tree(tree)
        if version and version != expected:
            raise SystemExit('kernel tree %s is version %s, expected %s; remove it and rerun'
                             % (tree, version, expected))
        if not tree_is_complete(tree):
            raise SystemExit('kernel tree %s is incomplete (interrupted extract?); '
                             'remove it and rerun' % tree)
        print('reusing kernel tree:', tree, '(Linux %s)' % (version or 'unknown'))
        return version
    tree.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, 'r:*') as outer:
        member, version = inner_member(outer, expected)
        stream = outer.extractfile(member)
        if stream is None:
            raise SystemExit('cannot read ' + member.name)
        with tarfile.open(fileobj=stream, mode='r:gz') as kernel:
            safe_extract(kernel, tree)
    actual = kernel_version_of_tree(tree)
    if actual and actual != version:
        raise SystemExit('kernel tarball %s declares %s but contains Linux %s'
                         % (member.name, version, actual))
    if not tree_has_files(tree):
        raise SystemExit('extracted tree %s is missing expected files' % tree)
    (tree / VERIFY_MARKER).write_text('checked\n', encoding='utf-8')
    print('extracted', member.name, '(Linux %s) to %s' % (actual or version, tree))
    return actual or version


def patch_list(repo):
    patches = sorted((repo / 'patches').glob('*.patch'))
    patches += sorted((repo / 'patches/android-core').glob('*.patch'))
    if not patches:
        raise SystemExit('no patches found under ' + str(repo / 'patches'))
    return patches


def apply_patch(tree, patch, reverse=False, dry_run=False):
    command = ['patch', '-p1', '--batch', '--forward']
    if reverse:
        command.append('-R')
    if dry_run:
        command.append('--dry-run')
    command += ['-i', str(patch)]
    return subprocess.run(command, cwd=tree, capture_output=True, text=True)


def check_all(tree, patches):
    """Apply the series in order to a scratch copy, as the real build does.

    Each patch is first tested, then actually applied to the scratch tree so
    the next patch sees its result. A patch already present in the source is
    detected by a successful reverse dry-run and skipped. Only a patch that
    can neither apply forward nor be found already applied is a failure.
    """
    rows = []
    with tempfile.TemporaryDirectory(prefix='pw3-gpl-patches-') as scratch_name:
        scratch = Path(scratch_name) / 'tree'
        shutil.copytree(tree, scratch)
        for patch in patches:
            forward = apply_patch(scratch, patch, dry_run=True)
            if forward.returncode == 0:
                applied = apply_patch(scratch, patch)
                if applied.returncode != 0:
                    status = 'failed'
                    output = (applied.stdout + applied.stderr).strip()
                else:
                    status, output = 'apply', ''
            else:
                reverse = apply_patch(scratch, patch, reverse=True, dry_run=True)
                if reverse.returncode == 0:
                    status, output = 'already-applied', ''
                else:
                    status = 'failed'
                    output = (forward.stdout + forward.stderr +
                              reverse.stdout + reverse.stderr).strip()
            rows.append({'patch': str(patch), 'status': status, 'output': output})
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('archive', type=Path)
    ap.add_argument('tree', type=Path)
    ap.add_argument('--repo', type=Path, default=ROOT)
    ap.add_argument('--json', dest='report', type=Path)
    ap.add_argument('--expect-kernel', default=DEFAULT_KERNEL,
                    help='kernel version this port targets (default %s for PW3)' % DEFAULT_KERNEL)
    args = ap.parse_args()
    if shutil.which('patch') is None:
        raise SystemExit('patch(1) is required to dry-run a patch series')
    if not args.archive.is_file():
        raise SystemExit('no such archive: ' + str(args.archive))
    kernel_version = extract_kernel(args.archive, args.tree, args.expect_kernel)
    patches = patch_list(args.repo)
    rows = check_all(args.tree, patches)
    counts = {status: sum(r['status'] == status for r in rows)
              for status in ('apply', 'already-applied', 'failed')}
    print('patches: %(apply)d apply, %(already-applied)d already applied, %(failed)d failed' % counts)
    for row in rows:
        if row['status'] == 'failed':
            print('FAILED', Path(row['patch']).name)
            print(row['output'])
    if args.report:
        args.report.write_text(json.dumps({'archive': str(args.archive), 'tree': str(args.tree),
                                           'kernel_version': kernel_version,
                                           'counts': counts, 'patches': rows}, indent=2) + '\n',
                               encoding='utf-8')
        print('report:', args.report)
    return 1 if counts['failed'] else 0


if __name__ == '__main__':
    sys.exit(main())
