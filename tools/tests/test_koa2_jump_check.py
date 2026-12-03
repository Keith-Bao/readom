#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""ports/koa2/stage-test/jump-check.sh against simulated /proc/printkbuf contents.

After a live jump the only evidence is the previous boot's printk buffer, and
it is gone after one more restart, so the reader must get each case right the
first time:

  * smoke init reached user space and released the watchdog -> jump_smoke_pass
  * the marker is still there and nothing else new -> the new kernel died
    before printk came up (setup_log_buf would have copied the half away and
    zeroed it)
  * a fresh-boot log (small timestamps) with a panic -> jump_new_kernel_panic
  * a fresh-boot log without user space -> jump_new_kernel_log_no_userspace
  * the stock boot's own log (large timestamps), no marker -> jump_not_seen
  * an unreadable buffer is never reported as any of the above

The report holds only the answering lines. Since 2026-12-02 the raw buffer is
kept next to it as previous-boot.bin for offline analysis of bit-flipped logs,
and KOA2_CP checkpoint lines are reduced to their numbers.
"""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'ports/koa2/stage-test/jump-check.sh'
MARKER = 'KOA2_HANDOFF v1 attempt=1 uptime=1802s entry=0x80d00000 fdt=0x81400000'
failures = []


def check(ok, what):
    if not ok:
        failures.append(what)


def records(start, count, text='the kernel said'):
    return ['[%5d.%06d] %s %d' % (start + n // 10, n * 991 % 1000000, text, n) for n in range(count)]


def buffer(lines, marker=False):
    blob = chr(0).join(lines).encode()
    blob += bytes(262144 - len(blob) - (256 if marker else 0))
    if marker:
        blob += MARKER.encode().ljust(256, b'\0')
    return blob[:262144]


def run(buf):
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        for d in ('proc', 'bin', 'mnt/us/documents'):
            (root / d).mkdir(parents=True, exist_ok=True)
        (root / 'proc/version').write_text('Linux version 4.1.15-lab126\n')
        (root / 'proc/uptime').write_text('42.00 80.00\n')
        if buf is not None:
            (root / 'proc/printkbuf').write_bytes(buf)
        uname = root / 'bin/uname'
        uname.write_text('#!/bin/sh\ncase "$1" in -r) echo 4.1.15-lab126 ;; *) echo "Linux kindle" ;; esac\n')
        uname.chmod(0o755)
        text = SCRIPT.read_text()
        for path in ('/mnt/us', '/proc/printkbuf', '/proc/version', '/proc/uptime'):
            text = text.replace(path, str(root) + path)
        text = re.sub(r'(?<![\w/])uname(?= )', str(root / 'bin/uname'), text)
        local = root / 'jump-check.sh'
        local.write_text(text)
        subprocess.run(['busybox', 'sh', str(local)], capture_output=True, text=True, timeout=120)
        runs = sorted((root / 'mnt/us/koa2-jump-check').glob('*/report.txt'))
        if not runs:
            return '', []
        return runs[-1].read_text(), sorted(p.name for p in runs[-1].parent.iterdir())


def result(report):
    m = re.findall(r'^result=(\S+)$', report, flags=re.M)
    return m[-1] if m else None


stock = records(1700, 600)
fresh = records(0, 400)
smoke = ['[   %d.000000] KOA2_SMOKE %s' % (6 + i, s) for i, s in enumerate(
    ['start pid=1 hold=20 wdt=30', 'release=4.1.15-lab126-koa2-headless-smoke machine=armv7l',
     'watchdog_owned timeout=30', 'alive t=0', 'PASS released_watchdog expect_reset_within=30'])]

cases = [
    ('smoke pass', buffer(fresh + smoke), 'jump_smoke_pass'),
    ('smoke without pass', buffer(fresh + smoke[:3]), 'jump_smoke_userspace_no_pass'),
    ('marker only', buffer(stock, marker=True), 'jump_marker_only_new_kernel_died_before_printk'),
    ('fresh panic', buffer(fresh + ['[    3.100000] Kernel panic - not syncing: VFS: Unable to mount root']),
     'jump_new_kernel_panic'),
    ('fresh no userspace', buffer(fresh), 'jump_new_kernel_log_no_userspace'),
    ('stock log only', buffer(stock), 'jump_not_seen_stock_log'),
    ('zeros', bytes(262144), 'refused_buffer_unreadable'),
    ('no printkbuf', None, 'refused_no_printkbuf'),
]

if not shutil.which('busybox'):
    print('SKIP needs busybox')
    sys.exit(0)

for name, buf, want in cases:
    report, kept = run(buf)
    check(result(report) == want, '%s: want %s, got %s\n%s' % (name, want, result(report), report[-500:]))
    if buf is not None:
        check(kept == ['previous-boot.bin', 'report.txt'],
              '%s: the report and the raw buffer stay, found %s' % (name, kept))
        check('the kernel said 100 ' not in report, '%s: the device log must not be copied wholesale' % name)

report, _ = run(buffer(fresh + smoke))
check('KOA2_SMOKE PASS released_watchdog' in report, 'the PASS line belongs in the report')
check('release=4.1.15-lab126-koa2-headless-smoke' in report, 'the smoke kernel release belongs in the report')
report, _ = run(buffer(stock, marker=True))
check(MARKER in report, 'the marker line belongs in the report')
check('checkpoints=none' in report, 'a buffer without checkpoints reports checkpoints=none')

# Checkpoint kernel: lines are bit-flipped, the majority number in each line wins.
cps = ['[    0.183844] LPSR mode enabled, DSM will go into LPSR mode!',
       '[    0.183900] KOA2_CP 20 20 20 20 20 20 20 20 KOA2_CP',
       '[    0,18\x19950] KOA2^CP 2! 21 21 2q 21 21 31 21 KOA2_CP',
       '[    0.184000] KOA@_CP 22 22 22 22 2r 22 2" 22 KOAR_CP',
       '[    0.184100] noise CP 1 2']
report, _ = run(buffer(fresh[:5] + cps))
check('checkpoints=20,21,22' in report, 'checkpoints are read through bit flips, in order\n' + report[:600])
check('last_checkpoint=22' in report, 'the last checkpoint is reported')

if failures:
    for f in failures:
        print('FAIL', f)
    raise SystemExit(1)
print('KOA2 jump check: smoke pass, marker-only, fresh-boot panic, fresh boot without user space, '
      'stock log, checkpoint and unreadable buffers each read correctly; report and raw buffer kept')
