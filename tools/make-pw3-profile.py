#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Turn a PW3 firmware probe report into a Readom boot profile.

A profile is not a guess: the handover calls four functions in the Kindle's
own stock kernel and checks their bytes, so a different firmware build needs
its own profile. This tool takes the report written on the device by
tools/probe-pw3-firmware.sh, keeps the hardware facts that are the same for
every PW3, and fills in the facts that are firmware-specific.

It refuses to invent anything. Missing version strings, a non-Wario board or
unreadable function bodies stop with an error and the reason. The generated
profile is marked unverified: a real build and a device run are still needed
before it can become boot/profiles/<name>.json.

Usage:
  tools/make-pw3-profile.py probe/profile-fields.txt \
      --output boot/profiles/pw3-5.13.3.json
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE_PROFILE = ROOT / 'boot/profiles/pw3-5.16.2.1.1.json'
FUNCTIONS = ('pm_test_show', 'l2x0_flush_all', 'l2x0_disable', 'l2x0_inv_all')
# From boot/devicedata/devicedata.c's dd_pw3_5_16_2_1_1: the paths are facts
# of this board's stock system, not of one firmware. If a probe reports
# different ones the C profile must be reviewed too.
WIFI_BOARD = '/opt/ar6k/target/AR6003/hw2.1.1/bin/AR6003_wfo_calfile.bin'
WIFI_FIRMWARE = '/opt/ar6k/target/AR6003/hw2.1.1/bin/fw-4.bin'


def read_report(path):
    fields = {}
    for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if not line or line.startswith('#'):
            continue
        if '=' not in line:
            raise SystemExit('%s:%d: expected key=value: %r' % (path, number, line))
        key, value = line.split('=', 1)
        fields[key.strip()] = value.strip()
    return fields


def require(fields, key):
    value = fields.get(key)
    if not value or value == 'unavailable':
        raise SystemExit('probe report has no usable %s; run tools/probe-pw3-firmware.sh on the Kindle' % key)
    return value


def read_function_bytes(path):
    """Read the function-bytes file written from a root shell on the device.

    Format:
        function/<name>/bytes=<n>
        <hex bytes, any number of lines>
        <blank>
    """
    values = {}
    name = None
    chunks = []
    for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if line.startswith('function/') and '/bytes=' in line:
            if name and chunks:
                raise SystemExit('%s:%d: previous function has no hex body' % (path, number))
            key, _, size = line.partition('=')
            name = key[len('function/'):-len('/bytes')]
            if name not in FUNCTIONS or not size.isdigit():
                raise SystemExit('%s:%d: bad function header: %r' % (path, number, line))
            values[name] = {'bytes': int(size)}
            chunks = []
        elif not line.strip():
            if name:
                body = ''.join(chunks)
                try:
                    raw = bytes.fromhex(body)
                except ValueError:
                    raise SystemExit('%s: %s has non-hex bytes' % (path, name))
                if len(raw) < values[name]['bytes']:
                    raise SystemExit('%s: %s has %d bytes, needs %d'
                                     % (path, name, len(raw), values[name]['bytes']))
                values[name]['sha256'] = hashlib.sha256(raw[:values[name]['bytes']]).hexdigest()
                name = None
                chunks = []
        elif name:
            chunks.append(line.strip().replace(' ', ''))
    if name:
        raise SystemExit('%s: %s has no terminating blank line' % (path, name))
    missing = [n for n in FUNCTIONS if 'sha256' not in values.get(n, {})]
    if missing:
        raise SystemExit('%s: missing function bodies: %s' % (path, ', '.join(missing)))
    return values


def stock_cmdline(raw):
    tokens = [t for t in raw.split() if t != 'rootwait' and not t.startswith('root=')]
    if not tokens:
        raise SystemExit('probe report has an empty cmdline')
    return ' '.join(tokens)


def build_profile(fields, base, firmware, function_bytes, function_report=None):
    release = require(fields, 'kernel_release')
    version = require(fields, 'kernel_version')
    if 'Wario' not in require(fields, 'cpu_hardware'):
        raise SystemExit('probe is not from a Wario board (PW3)')
    if release != base['stock_kernel_release']:
        raise SystemExit('kernel release %r differs from the pinned %r; this is a different port'
                         % (release, base['stock_kernel_release']))
    for key, expected in [('wifi_board', WIFI_BOARD), ('wifi_firmware', WIFI_FIRMWARE)]:
        if fields.get(key + '_present') != '1':
            raise SystemExit('%s is missing on the device' % key)
        if fields.get(key) != expected:
            raise SystemExit('%s moved on this firmware; update devicedata.c as well' % key)

    if function_report:
        functions = {}
        for name in FUNCTIONS:
            row = function_report[name]
            functions[name] = {'bytes': row['bytes'], 'sha256': row['sha256']}
    else:
        functions = {}
        for name in FUNCTIONS:
            hex_value = fields.get('function/%s/hex' % name, '')
            if not hex_value or hex_value == 'unavailable':
                raise SystemExit('%s: no function bytes; /dev/mem is unavailable on this firmware' % name)
            try:
                body = bytes.fromhex(hex_value)
            except ValueError:
                raise SystemExit('%s: function bytes are not hex' % name)
            if len(body) < function_bytes:
                raise SystemExit('%s: only %d bytes, need %d' % (name, len(body), function_bytes))
            functions[name] = {'bytes': function_bytes, 'sha256': hashlib.sha256(body[:function_bytes]).hexdigest()}

    cmdline = stock_cmdline(require(fields, 'cmdline'))
    if cmdline != base['cmdline_base']:
        raise SystemExit('stock cmdline differs from the pinned PW3 cmdline; review the boot config first')

    profile = dict(base)
    profile['description'] = 'Kindle Paperwhite 3 (Wario, machine 4091) on stock firmware %s' % firmware
    profile['supported_zh'] = base['supported_zh'].replace('5.16.2.1.1', firmware)
    profile['supported_en'] = base['supported_en'].replace('5.16.2.1.1', firmware)
    profile['stock_kernel_release'] = release
    profile['stock_kernel_version'] = version
    profile['stock_functions'] = functions
    if function_report:
        profile['stock_functions_source'] = (
            'function bodies read from this device at the addresses in /proc/kallsyms; '
            'firmware %s, kernel %s %s; each function is pinned at the length reported from the device'
            % (firmware, release, version))
    else:
        profile['stock_functions_source'] = (
            'function bodies read from this device at the addresses in /proc/kallsyms; '
            'firmware %s, kernel %s %s; the first %d bytes of each function are pinned'
            % (firmware, release, version, function_bytes))
    profile['module_kernel_source'] = '/home/builder/pw3-build/linux-stock-%s' % firmware
    profile['module_kernel_output'] = '/home/builder/loader-candidate-kernel-out-%s' % firmware
    profile['port_status'] = 'unverified: generated from a device probe, not built or run on a device'
    return profile


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('report', type=Path, help='profile-fields.txt from probe-pw3-firmware.sh')
    ap.add_argument('--base', type=Path, default=BASE_PROFILE)
    ap.add_argument('--firmware', help='firmware name (default: from the report)')
    ap.add_argument('--functions', type=Path, help='function-bytes file read from a root shell on the device')
    ap.add_argument('--function-bytes', type=int, default=64, help='bytes of each stock function to pin (default: 64)')
    ap.add_argument('--output', type=Path, help='write here instead of stdout')
    a = ap.parse_args(argv)
    if not 16 <= a.function_bytes <= 256:
        ap.error('--function-bytes must be between 16 and 256')
    fields = read_report(a.report)
    firmware = a.firmware or fields.get('firmware', '')
    if not re.fullmatch(r'\d+(?:\.\d+){2,4}', firmware):
        ap.error('cannot determine a firmware version from the report; pass --firmware')
    base = json.loads(a.base.read_text(encoding='utf-8'))
    functions = read_function_bytes(a.functions) if a.functions else None
    profile = build_profile(fields, base, firmware, a.function_bytes, functions)
    text = json.dumps(profile, ensure_ascii=False, indent=2) + '\n'
    if a.output:
        a.output.write_text(text, encoding='utf-8')
        print('wrote %s (unverified; do not ship until built and run on the device)' % a.output, file=sys.stderr)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
