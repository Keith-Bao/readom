#!/bin/sh
# Readom KOA2 jump check: what did the last boot do after Stage F?
#
# Run it on the stock system AFTER a live jump (or an attempt), before anything
# else and before another restart. /proc/printkbuf publishes the PREVIOUS boot's
# printk buffer only; one more restart replaces it.
#
# READ-ONLY. It changes nothing on the device: no module, no driver, no
# partition. It writes one report under /mnt/us/koa2-jump-check/.
#
# How the answer is read (ports/koa2/recovery.md section 4, stock printk.c):
#   - The marker (KOA2_HANDOFF) is written at the END of the live half before the
#     jump. A new kernel that reaches setup_log_buf() copies that half away and
#     zeroes it, so a marker that is still there means the new kernel died
#     BEFORE printk came up. A missing marker therefore does not mean "no jump".
#   - The smoke init writes KOA2_SMOKE lines through /dev/kmsg. Those prove the
#     new kernel reached user space.
#   - The stock boot that did the jump has timestamps in the thousands of
#     seconds. A buffer whose newest timestamp is small (a minute or two) is a
#     fresh boot's log, which is what a new kernel leaves behind.
#
# Only the lines that answer the question and the last 25 lines of the buffer are
# kept; the raw buffer is deleted. The report stays on your computer, not Git.
set -u
BASE=/mnt/us/koa2-jump-check
[ -r /proc/version ] && [ -d /mnt/us/documents ] || exit 1
mkdir -p "$BASE"
mkdir "$BASE/.running" 2>/dev/null || { echo 'Jump check already running.'; exit 0; }
trap 'rmdir "$BASE/.running" 2>/dev/null || true' 0 1 2 15
RUN=$(date -u +%Y%m%d-%H%M%S)-$$
DIR="$BASE/$RUN"
mkdir "$DIR"
LOG="$DIR/report.txt"
say() { printf '%s\n' "$*" >> "$LOG"; }
finish() {
    say "result=$1"
    printf '%s\n' "$RUN" > "$BASE/LAST_RUN.txt"
    echo "Jump check: $1. Report in koa2-jump-check/."
    exit 0
}
say 'Readom KOA2 jump check v1 -- reads the previous boot log, changes nothing'
date -u >> "$LOG"; uname -a >> "$LOG"
say "uptime=$(cut -d' ' -f1 /proc/uptime 2>/dev/null)"
REL=$(uname -r)
say "release=$REL"
[ "$REL" = 4.1.15-lab126 ] || finish refused_unknown_kernel
[ -r /proc/printkbuf ] || finish refused_no_printkbuf

dd if=/proc/printkbuf of="$DIR/previous-boot.bin" bs=4096 2>> "$LOG"
say "bytes=$(wc -c < "$DIR/previous-boot.bin")"
# tr, not strings: this busybox is not known to have the strings applet, and an
# applet that is missing looks exactly like an empty buffer.
tr '\000' '\n' < "$DIR/previous-boot.bin" > "$DIR/previous-boot.txt" 2>> "$LOG"
# The raw buffer is kept (256 KiB): the log after a jump is bit-flipped and
# the line-based summary below loses most of it. Analyse it on the computer.

LINES=$(grep -c '\[ *[0-9][0-9]*\.[0-9]' "$DIR/previous-boot.txt" 2>/dev/null)
[ -n "$LINES" ] || LINES=0
say "previous_boot_log_lines=$LINES"
# Newest timestamp in the buffer, in whole seconds.
MAXTS=$(awk 'match($0, /\[ *[0-9]+\.[0-9]+\]/) {
        t = substr($0, RSTART + 1, RLENGTH - 2); gsub(/ /, "", t); sub(/\..*/, "", t)
        if (t + 0 > m) m = t + 0
    } END { print m + 0 }' "$DIR/previous-boot.txt")
say "newest_timestamp_seconds=$MAXTS"

grep KOA2_HANDOFF "$DIR/previous-boot.txt" > "$DIR/markers.txt" 2>/dev/null || true
grep KOA2_SMOKE "$DIR/previous-boot.txt" > "$DIR/smoke.txt" 2>/dev/null || true
grep -E 'Kernel panic|Unable to handle|Internal error|Oops|BUG:|imx2-wdt|imx2_wdt|koa2-headless-smoke' \
    "$DIR/previous-boot.txt" 2>/dev/null | head -n 40 > "$DIR/trouble.txt" || true
grep -v '^[[:space:]]*$' "$DIR/previous-boot.txt" 2>/dev/null | tail -n 25 > "$DIR/tail.txt" || true
MARKERS=$(wc -l < "$DIR/markers.txt")
SMOKE=$(wc -l < "$DIR/smoke.txt")
TROUBLE=$(wc -l < "$DIR/trouble.txt")
PASS=$(grep -c 'KOA2_SMOKE PASS' "$DIR/smoke.txt" 2>/dev/null)
[ -n "$PASS" ] || PASS=0
PANIC=$(grep -c -E 'Kernel panic|Unable to handle|Internal error|Oops|BUG:' "$DIR/trouble.txt" 2>/dev/null)
[ -n "$PANIC" ] || PANIC=0
say "markers_found=$MARKERS"
say "smoke_lines=$SMOKE"
say "smoke_pass_lines=$PASS"
say "trouble_lines=$TROUBLE panic_lines=$PANIC"
# Checkpoint kernels (koa2-kits/2026-12-02-checkpoints) print
# "KOA2_CP n n n n n n n n KOA2_CP". Bit flips break some copies, so each line
# is reduced to the number that occurs most often in it. Lines are in log order.
grep -a 'CP ' "$DIR/previous-boot.txt" 2>/dev/null | awk '{
        split("", c); best = ""; bc = 0
        for (i = 1; i <= NF; i++) if ($i ~ /^[0-9][0-9]$/) { c[$i]++; if (c[$i] > bc) { bc = c[$i]; best = $i } }
        if (bc >= 3) print best " " bc
    }' > "$DIR/checkpoints.txt" 2>/dev/null || true
CPS=$(awk '{printf "%s%s", sep, $1; sep = ","}' "$DIR/checkpoints.txt")
say "checkpoints=${CPS:-none}"
say "last_checkpoint=$(tail -n 1 "$DIR/checkpoints.txt" | cut -d' ' -f1)"
rm -f "$DIR/checkpoints.txt"
say '[markers]'; cat "$DIR/markers.txt" >> "$LOG"
say '[smoke]'; cat "$DIR/smoke.txt" >> "$LOG"
say '[trouble]'; cat "$DIR/trouble.txt" >> "$LOG"
say '[tail of the previous boot buffer]'; cat "$DIR/tail.txt" >> "$LOG"
rm -f "$DIR/previous-boot.txt" "$DIR/markers.txt" "$DIR/smoke.txt" "$DIR/trouble.txt" "$DIR/tail.txt"

# Nothing can be concluded from a buffer that was not read. A marker or a smoke
# line is itself proof the read worked, so those are checked first.
if [ "$PASS" -gt 0 ]; then finish jump_smoke_pass; fi
if [ "$SMOKE" -gt 0 ]; then finish jump_smoke_userspace_no_pass; fi
if [ "$PANIC" -gt 0 ] && [ "$MAXTS" -lt 300 ]; then finish jump_new_kernel_panic; fi
if [ "$MARKERS" -gt 0 ]; then finish jump_marker_only_new_kernel_died_before_printk; fi
[ "$LINES" -ge 20 ] || finish refused_buffer_unreadable
if [ "$MAXTS" -lt 300 ]; then finish jump_new_kernel_log_no_userspace; fi
finish jump_not_seen_stock_log
