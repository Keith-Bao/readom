#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""ports/koa2/stage-test/exec-jump.sh (Stage F live jump), held to its module.

The first live attempt (2026-11-27) never reached the module: exec-jump.sh had
been copied from exec-dryrun.sh and still opened /dev/koa2-handoff-exec, while
koa2_handoff_jump.ko registers koa2-handoff-jump. The client's open() failed
("No such file or directory") before anything was staged, and the quiesced
device was put back. The dry-run had a script test; the live script had none,
so nothing compared the two names.

Two kinds of check:

 * static: the device name, module name and client flag in the script agree
   with stage.c (K2S_DEVICE_NAME under KOA2_JUMP_LIVE), Kbuild and
   stage-client.c, the menu runs both new scripts, and the kit builder packs
   and hashes them;
 * behavioural: the script is run against the model Kindle from
   test_koa2_exec_dryrun.py with a client stand-in that, like the real one,
   fails unless it is handed the jump device. A refusal restores everything in
   reverse; an unexpected return restores and says so; a real jump (the client
   kills the shell, as the stock kernel's end would) leaves a report that ends
   at stage=exec_jump with no result= line and no restore.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/tests'))
import test_koa2_exec_dryrun as dry  # noqa: E402  (the model Kindle)

SCRIPT = ROOT / 'ports/koa2/stage-test/exec-jump.sh'
CHECK = ROOT / 'ports/koa2/stage-test/jump-check.sh'
MENU = ROOT / 'ports/koa2/stage-test/menu.json'
STAGE_C = (ROOT / 'boot/koa2/stage.c').read_text(encoding='utf-8')
CLIENT_C = (ROOT / 'boot/koa2/stage-client.c').read_text(encoding='utf-8')
KBUILD = (ROOT / 'boot/koa2/Kbuild').read_text(encoding='utf-8')
KIT = (ROOT / 'ports/koa2/build-stage-test-kit.sh').read_text(encoding='utf-8')
failures = []


def check(ok, what):
    if not ok:
        failures.append(what)


def code_of(path):
    """Shell commands only: comments name the old device on purpose."""
    return '\n'.join(l.split(' #')[0] if not l.lstrip().startswith('#') else ''
                     for l in Path(path).read_text(encoding='utf-8').splitlines())


# ---- static -----------------------------------------------------------------

live_name = re.search(r'#ifdef KOA2_JUMP_LIVE\s*#define K2S_DEVICE_NAME "([^"]+)"', STAGE_C)
check(live_name is not None, 'stage.c: cannot find K2S_DEVICE_NAME under KOA2_JUMP_LIVE')
device = live_name.group(1) if live_name else '?'
client_jump = re.search(r'"--exec-jump"\)\)\s*\{[^}]*device="/dev/([^"]+)"', CLIENT_C)
check(client_jump is not None and client_jump.group(1) == device,
      'stage-client --exec-jump default device differs from the module name %r' % device)

shell = code_of(SCRIPT)
check('/dev/' + device in shell and '/sys/class/misc/%s/dev' % device in shell,
      'exec-jump.sh does not use /dev/%s and its sysfs node' % device)
for other in ('koa2-handoff-exec', 'koa2-handoff-stage'):
    check(other not in shell, 'exec-jump.sh still names %s outside comments' % other)
module = re.search(r'^EXEC=(\S+)', shell, flags=re.M)
check(module is not None and ('koa2_handoff_jump-y' in KBUILD) and module.group(1) == 'koa2_handoff_jump',
      'exec-jump.sh loads %r, which Kbuild does not build as the live module' % (module and module.group(1)))
check('--exec-jump' in shell and '--exec-dryrun' not in shell, 'exec-jump.sh does not ask for --exec-jump only')
check('--device "$DEV"' in shell, 'exec-jump.sh does not pass the node it found to the client')

# Stage lines: the one before the point of no return is the last thing a
# successful jump writes.
check(re.search(r'^stage exec_jump$', shell, flags=re.M) is not None, 'no stage exec_jump line before the jump')

# jump-check.sh is read-only: no module, driver, mount, write to a device or reboot.
reader = code_of(CHECK)
for forbidden in ('insmod', 'rmmod', 'initctl', 'mount ', 'reboot', 'mknod', 'echo 0 >', 'echo 1 >', 'dd of=/dev'):
    check(forbidden not in reader, 'jump-check.sh contains %r; it must be read-only' % forbidden)
check('strings ' not in reader, 'jump-check.sh must not depend on a strings applet')
check("tr '\\000' '\\n'" in reader, 'jump-check.sh must extract text with tr')

menu = json.loads(MENU.read_text(encoding='utf-8'))['items'][0]['items']
actions = [m['action'] for m in menu]
for script in ('exec-jump.sh', 'jump-check.sh'):
    check('sh ./%s' % script in actions, 'menu.json has no entry for %s' % script)
check(b'\r' not in MENU.read_bytes(), 'menu.json must be LF only (published kits pin it byte-exact)')
check(KIT.count('jump-check.sh') >= 2, 'build-stage-test-kit.sh must copy and hash jump-check.sh')

# ---- behavioural ------------------------------------------------------------

CLIENT = '''#!/bin/sh
printf '%s\\n' "$*" > "$KOA2_TEST_ROOT/client.args"
echo client >> "$KOA2_TEST_ROOT/ops.log"
# The real client opens --device, so the wrong node is "No such file".
case " $* " in
    *" --device "*koa2-handoff-jump*) ;;
    *) echo "open: No such file or directory"; exit 1 ;;
esac
case " $* " in *" --exec-jump "*) ;; *) exit 2 ;; esac
[ -n "$KOA2_EXEC_CLAIM" ] || { echo "KOA2_EXEC_CLAIM missing or malformed"; exit 1; }
case "$KOA2_TEST_FAULT" in
    jump) kill -9 "$PPID"; sleep 5 ;;        # the stock kernel is gone
    returned) exit 0 ;;
    *) echo "exec_jump: Device or resource busy"; exit 1 ;;
esac
'''


def run(fault='', overrides=None, damaged=False, client_text=CLIENT, lock=None):
    """Returns (expected_exit_ok, report lines, ops, root-state)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        files = {
            'proc/modules': dry.MODULES, 'proc/uptime': '100.00 180.00',
            'sys/class/udc/ci_hdrc.0/state': 'not attached',
            dry.TOUCH + '/drv_debug': '', dry.TOUCH + '/sleep_status': 'on',
            'reg.state': 'enabled',
            'sys/class/regulator/regulator.7/name': 'MAX77796-LSW1',
            'sys/devices/system/cpu/online': '0-1',
            'sys/devices/system/cpu/cpu1/online': '1', 'cpu1.last': '1',
            'sys/module/mxc_epdc_v2_fb/parameters/waveform': 'wf.wrf.gz',
            'epdc.users': '3', 'svc.x': 'start/running',
            'proc/sys/kernel/random/boot_id': 'boot-now',
            'proc/mounts': 'root / ext4 ro,relatime 0 0\n/dev/mmcblk0p4 /mnt/base-us vfat rw,noatime 0 0',
            dry.EPDC_KO: 'ko',
        }
        files.update(overrides or {})
        for name, value in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value + '\n')
        (root / dry.TOUCH / 'driver').mkdir(parents=True)
        (root / 'sys/class/graphics/fb0').mkdir(parents=True)
        (root / 'sys/class/graphics/fb0/name').write_text('mxc_epdc_v2_fb\n')
        (root / 'mnt/us/documents').mkdir(parents=True)
        (root / 'dev').mkdir(parents=True, exist_ok=True)
        (root / 'dev/fb0').touch()
        (root / 'proc/111/fd').mkdir(parents=True)
        (root / 'proc/111/comm').write_text('Xorg\n')
        (root / 'proc/111/fd/3').symlink_to(root / 'dev/fb0')
        (root / 'ops.log').write_text('')
        if lock is not None:
            # A lock left behind: '' is the first attempt's (no boot_id file).
            (root / 'mnt/us/koa2-exec-jump/.running').mkdir(parents=True)
            if lock:
                (root / 'mnt/us/koa2-exec-jump/.running/boot_id').write_text(lock + '\n')
        (root / 'sys/class/regulator/regulator.7/state').symlink_to(root / 'reg.state')
        (root / 'svc.lab126_gui').write_text('stop/waiting\n')
        client = root / 'koa2-stage-client'
        client.write_text(client_text)
        client.chmod(0o755)
        (root / 'zImage').write_text('z')
        (root / 'initramfs.cpio.gz').write_text('i')
        # The dry-run model, retargeted at the live module's names.
        mock = dry.MOCK.format(r=str(root), fault=fault, TOUCH=dry.TOUCH)
        mock = mock.replace('koa2_handoff_exec', 'koa2_handoff_jump').replace('koa2-handoff-exec', 'koa2-handoff-jump')
        check('koa2_handoff_jump' in mock and 'koa2-handoff-jump' in mock, 'model Kindle was not retargeted')
        text = re.sub(r'/mnt/us|/proc/|/sys/|/lib/modules|/dev/fb0',
                      lambda m: str(root) + m[0], SCRIPT.read_text())
        script = root / 'exec-jump.sh'
        script.write_text(mock + text)
        digest = hashlib.sha256(script.read_bytes()).hexdigest()
        if damaged:
            digest = '0' * 8 + digest[8:]
        sums = [f'{digest}  exec-jump.sh']
        for extra in ('koa2-stage-client', 'zImage', 'initramfs.cpio.gz'):
            sums.append(f'{hashlib.sha256((root / extra).read_bytes()).hexdigest()}  {extra}')
        (root / 'SHA256SUMS').write_text('\n'.join(sums) + '\n')
        env = dict(os.environ, KOA2_TEST_ROOT=str(root), KOA2_TEST_FAULT=fault)
        done = subprocess.run(['sh', str(script)], timeout=60, env=env)
        base = root / 'mnt/us/koa2-exec-jump'
        report, = base.glob('*/report.txt')
        lines = report.read_text().splitlines()
        return done.returncode, lines, (root / 'ops.log').read_text().splitlines(), \
            (root / 'client.args').read_text() if (root / 'client.args').exists() else '', \
            (base / '.running').exists()


def stages(lines):
    return [l.split()[0][len('stage='):] for l in lines if l.startswith('stage=')]


def results(lines):
    return [l for l in lines if l.startswith('result=')]


# 1. The module refuses: the client reaches the right node, and all is restored.
rc, lines, ops, args, running = run(fault='refused')
check(rc == 0, 'refusal: script exit %s' % rc)
check('koa2-handoff-jump' in args and '--exec-jump' in args, 'refusal: client got %r' % args)
check(results(lines) == ['result=exec_jump_refused_restored'], 'refusal: %s' % results(lines))
seen = stages(lines)
for s in ('stop_x', 'insmod_exec', 'exec_jump', 'restore_rmmod_exec', 'restore_cpu1',
          'restore_touch', 'restore_insmod_epdc', 'restore_x', 'done'):
    check(s in seen, 'refusal: stage %s missing from %s' % (s, seen))
check(seen.index('restore_cpu1') < seen.index('restore_insmod_epdc') < seen.index('restore_x'),
      'refusal: restore order')
check('insmod /dev/null' not in ops and any(o.startswith('insmod ') and o.endswith('koa2_handoff_jump.ko') for o in ops),
      'refusal: the live module (koa2_handoff_jump.ko) was not the one loaded')
check('rmmod koa2_handoff_jump' in ops, 'refusal: the live module was not unloaded')
check(not running, 'refusal: the .running lock was left behind')

# 2. The module returns 0 without jumping: restored and named differently.
rc, lines, ops, args, running = run(fault='returned')
check(results(lines) == ['result=exec_jump_returned_restored'], 'returned: %s' % results(lines))

# 3. The old bug: a script that opened the exec device would fail in the client.
rc, lines, ops, args, running = run(fault='refused',
                                    client_text=CLIENT.replace('koa2-handoff-jump*', 'koa2-handoff-nonexistent*'))
check(results(lines) == ['result=exec_jump_refused_restored'] and
      any(l.startswith('open: No such file') for l in lines),
      'a client that cannot find the node must be reported and restored: %s' % lines[-8:])

# 4. A real jump: the shell is killed inside the client call. The report ends at
#    stage=exec_jump, with no result= line and nothing restored.
rc, lines, ops, args, running = run(fault='jump')
check(rc != 0, 'jump: the script should have been killed, exit %s' % rc)
check(lines and lines[-1].startswith('stage=exec_jump'), 'jump: report must end at stage=exec_jump, ends %r' % lines[-1:])
check(results(lines) == [], 'jump: no result= line may follow a jump')
check('restore_x' not in stages(lines) and 'restore_rmmod_exec' not in stages(lines), 'jump: nothing may be restored')
check('--exec-jump' in args, 'jump: client args %r' % args)

# 5. Preconditions still refuse, with nothing changed.
for overrides, want in (({'proc/modules': dry.MODULES + '\nbcmdhd 1 0 - Live 0'}, 'refused_wifi_loaded'),
                        ({'proc/modules': dry.MODULES + '\nkoa2_handoff_exec 1 0 - Live 0'}, 'refused_exec_module_already_loaded'),
                        ({'proc/modules': dry.MODULES + '\nkoa2_handoff_jump 1 0 - Live 0'}, 'refused_exec_module_already_loaded'),
                        ({'sys/class/udc/ci_hdrc.0/state': 'configured'}, 'refused_usb_host_connected'),
                        ({dry.TOUCH + '/sleep_status': 'off'}, 'refused_touch_not_awake')):
    rc, lines, ops, args, running = run(overrides=overrides)
    check(results(lines) == ['result=' + want], '%s: %s' % (want, results(lines)))
    check(stages(lines) == [] and args == '', '%s: something ran before the refusal' % want)
rc, lines, ops, args, running = run(damaged=True)
check(results(lines) == ['result=refused_kit_unverified'], 'damaged kit: %s' % results(lines))

# 6. Locks. The first attempt's lock (no boot_id) and one from an earlier boot
#    are stale and cleared; one from this boot means a run is in progress.
for lock in ('', 'boot-before'):
    rc, lines, ops, args, running = run(fault='refused', lock=lock)
    check('stale_lock_removed=1' in lines, 'stale lock %r: not removed' % lock)
    check(results(lines) == ['result=exec_jump_refused_restored'], 'stale lock %r: %s' % (lock, results(lines)))
    check(not running, 'stale lock %r: lock left after the run' % lock)
rc, lines, ops, args, running = run(fault='refused', lock='boot-now')
check(results(lines) == ['result=refused_test_already_running'] and args == '',
      'a lock from this boot must refuse: %s' % results(lines))
check(running, 'a live lock from this boot must not be removed')
# A real jump leaves its lock, stamped with the boot that jumped.
rc, lines, ops, args, running = run(fault='jump')
check(running, 'jump: the lock stays (the stock kernel is gone)')

if failures:
    for f in failures:
        print('FAIL', f)
    raise SystemExit(1)
print('KOA2 exec-jump: device/module names agree with stage.c, Kbuild and the client; a refusal or '
      'an unexpected return restores in reverse; a real jump ends the report at stage=exec_jump; '
      'jump-check.sh is read-only')
