# KOA2 next device session (2026-11-28: re-run the STAGE F live jump)

Do these on the Kindle, in order. Chinese: [README.md](README.md).

Both earlier attempts failed short of a jump. Attempt 1 (`20261127-175944-10852`) used the wrong
device name; the client's `open` failed. Attempt 2 (`20261127-190906-10964`) reached the module but
the `bx` into the control page caused a kernel Oops: the module enters the trampoline with the MMU
still on, and that lowmem section is mapped execute-never (`PMD_SECT_XN`). `jump-live.c` is fixed to
clear XN on that section before the jump.

**This round you must rebuild the jump module in WSL before going to the device.** `jump-live.c`
changed, so the `koa2_handoff_jump.ko` on the Kindle is stale. Run `build-jump-module.sh` (it must
pass all three gates, especially Gate 3's CRC check), then `build-stage-test-kit.sh`, and copy the
new `koa2_handoff_jump.ko` and `SHA256SUMS` to `extensions/readom-koa2-stage-test`. The device
scripts (`exec-jump.sh`, `menu.json`, `jump-check.sh`) did not change this round.

| # | KUAL menu item | What it does | What it changes |
|---|---|---|---|
| 1 | **STAGE F LIVE JUMP: boot headless-smoke (watchdog returns in ~50s)** | Quiesces, loads `koa2_handoff_jump.ko`, writes the marker, feeds the watchdog, disables caches, jumps to the `headless-smoke` kernel | The stock kernel is replaced; the watchdog resets back to stock in about 50 s; no partition is written |
| 2 | **Jump check: read previous boot (read-only, run first after a jump)** | Reads the previous boot's `/proc/printkbuf` and says how far the new kernel got | Nothing; writes one report under `koa2-jump-check/` |

## 0. Check first

Oasis 2, firmware 5.16.2.1.1, battery above 50%. **Make sure the `koa2_handoff_jump.ko` on the
Kindle is the one just rebuilt in WSL**, or this round repeats attempt 2's Oops. Verify the kit on
the Kindle drive (adjust the drive letter):

```bash
cd /d/extensions/readom-koa2-stage-test && sha256sum -c SHA256SUMS
```

All 19 lines must say `OK`. The old `koa2-exec-jump/` and `koa2-jump-check/` reports are already on
the computer and can be deleted from the Kindle; leaving them is fine, because the new script clears
a `.running` lock left by an earlier boot.

## 1. Jump

**Eject and unplug USB**, turn Wi-Fi off, stay on the stock screen with it lit, do not press power.
KUAL → **Readom KOA2 Stage Test** → **STAGE F LIVE JUMP**.

The screen freezes on its last frame (there is no display driver). That is expected. **Wait**:

| What you see | Meaning | Do |
|---|---|---|
| Home screen back after about 15 s | The module refused; no jump | Report ends `result=exec_jump_refused_restored`; bring back `koa2-exec-jump/` |
| Restarts to stock within 1–2 min | It jumped and the watchdog brought it back | Step 2 |
| No restart after 3 min | The new kernel may be alive without owning the watchdog | Hold power about 40 s, then step 2 |

## 2. Back on stock, first thing

**Do not restart again and do not plug in USB yet.** `/proc/printkbuf` holds only the previous boot.
KUAL → **Jump check: read previous boot (read-only, run first after a jump)**.

| result | Meaning |
|---|---|
| `jump_smoke_pass` | **The goal**: the new kernel booted and `smoke-init` printed `KOA2_SMOKE PASS released_watchdog` |
| `jump_smoke_userspace_no_pass` | Reached user space but not the watchdog release |
| `jump_new_kernel_panic` | The new kernel's log has a panic/Oops |
| `jump_new_kernel_log_no_userspace` | New kernel log present, no user space |
| `jump_marker_only_new_kernel_died_before_printk` | Only the pre-jump marker: it jumped, and the new kernel died before printk came up |
| `jump_not_seen_stock_log` | Only the stock log; no sign of a jump |
| `refused_buffer_unreadable` | The buffer could not be read; no conclusion |

A successful jump makes the marker **disappear**: the new kernel copies that half away and zeroes it
at boot. So `marker_absent` from the old "Marker test: check after restart" does not mean no jump;
go by Jump check.

## 3. Bring the reports back

Plug in USB and copy `koa2-exec-jump/` and `koa2-jump-check/` to the computer:

```bash
cp -r /d/koa2-exec-jump /d/koa2-jump-check ~/koa2-evidence/2026-11-28-exec-jump-attempt2/
```

If the jump happened, `koa2-exec-jump/<run>/report.txt` ends at `stage=exec_jump` with no `result=`.
Raw reports stay local, not in Git.

## 4. Where the changes come from

Host tests `koa2-exec-jump` (runs `exec-jump.sh` on a model Kindle whose client stand-in accepts
only the jump device), `koa2-jump-check` (8 buffer contents), and `koa2-jump-xn` (holds the
clear-XN-before-the-jump invariant from the source). The attempt-2 XN fix is in `jump-live.c`.
Details in [worklog.md](../../worklog.md), 2026-11-28.
