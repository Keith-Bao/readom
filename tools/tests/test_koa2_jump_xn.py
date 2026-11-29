#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""The live jump clears XN on the control page before it branches there.

The first live jump (2026-11-28, run 20261127-190906-10964) faulted: the module
runs from module space and cannot clear the MMU before branching -- jump.S does
that as its first instruction -- so the `bx` into the control page, and jump.S up
to the M-bit clear, execute with the MMU on. map_lowmem() (arch/arm/mm/mmu.c)
maps lowmem outside the kernel image as an MT_MEMORY_RW section with
PMD_SECT_XN, so that fetch was from execute-never memory and the kernel Oopsed.

jump-live.c now clears XN on the control page's 1 MiB section in the live
first-level table just before the jump. This holds the fix to its invariants
from the source, since there is no host or QEMU path that enters exec_jump with
a real MMU (the dry-run never branches; the bare-metal test starts MMU-off):

  * the edit happens before the cache-off / bx block, not after;
  * it is reached only when the descriptor really is a section, else it bails;
  * it clears exactly PMD_SECT_XN (bit 4) and nothing else;
  * the descriptor is pushed to RAM with flush_pmd_entry -- the kernel's own
    inline CP15 clean -- not __cpuc_flush_dcache_area/outer_clean_range, which
    recovery.md section 4 shows compile to symbols no stock module carries a CRC
    for, so the stock loader would reject the module;
  * the stale TLB entry is invalidated and the change synced before the jump;
  * TTBR0 is used only when TTBCR is 0 (so TTBR0 spans the whole map), which the
    existing ttbcr!=0 refusal already guarantees.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = (ROOT / 'boot/koa2/jump-live.c').read_text(encoding='utf-8')
CODE = re.sub(r'/\*.*?\*/', ' ', SRC, flags=re.S)  # strip comments: intent lives in code
failures = []


def check(ok, what):
    if not ok:
        failures.append(what)


def index(pattern, label):
    m = re.search(pattern, CODE)
    check(m is not None, 'not found: ' + label)
    return m.start() if m else 10 ** 9


# The three landmarks, in the order they must run.
xn_clear = index(r'&\s*~\s*K2S_PMD_SECT_XN', 'XN clear on the descriptor')
flush = index(r'\bflush_pmd_entry\s*\(', 'flush_pmd_entry call')
tlbi = index(r'c8\s*,\s*c7\s*,\s*1', 'TLBIMVA (c8,c7,1)')
cache_off = index(r'\bflush_cache_all\s*\(', 'flush_cache_all (start of the point of no return)')
bx = index(r'"\s*bx %0', 'the bx into the control page')

check(xn_clear < cache_off, 'XN is cleared after the caches are flushed off')
check(flush > xn_clear and flush < cache_off, 'flush_pmd_entry must run after the XN clear and before cache-off')
check(tlbi > flush and tlbi < cache_off, 'the TLB invalidate must run after the flush and before cache-off')
check(bx > cache_off, 'the bx must come after the cache-off block')

# The forbidden flush helpers: recovery.md section 4. They would fail the CRC gate.
check('__cpuc_flush_dcache_area' not in CODE, 'jump-live.c uses __cpuc_flush_dcache_area (uncheckable import)')
check('outer_clean_range' not in CODE, 'jump-live.c uses outer_clean_range (uncheckable import)')

# Only PMD_SECT_XN (bit 4) is cleared; the descriptor is otherwise preserved.
check(re.search(r'K2S_PMD_SECT_XN\b\s*\(1u?\s*<<\s*4\)|#define\s+K2S_PMD_SECT_XN\s*\(1u?\s*<<\s*4\)', SRC) is not None,
      'K2S_PMD_SECT_XN must be bit 4')
check(re.search(r'l1\[l1_index\]\s*=\s*pmd\s*&\s*~\s*K2S_PMD_SECT_XN\s*;', CODE) is not None,
      'the edit must be pmd with only XN cleared, written back to the same slot')

# The edit is gated on the entry being a section, and bails out (freeing the
# page) rather than guessing when it is not.
sect_guard = index(r'K2S_L1_SECT_MASK\)\s*!=\s*K2S_L1_TYPE_SECT', 'section-type guard')
check(sect_guard < xn_clear, 'the section-type guard must precede the XN clear')
guard_block = CODE[sect_guard:xn_clear]
check('free_record' in guard_block and 'return -EINVAL' in guard_block,
      'a non-section descriptor must free the page and refuse, not fall through')

# TTBR0 is read from CP15 and refused when zero; TTBCR!=0 is already refused.
check(re.search(r'mrc p15,0,%0,c2,c0,0', CODE) is not None, 'TTBR0 is not read from CP15 (c2,c0,0)')
check('if(!ttbr0) return -EINVAL;' in CODE.replace(' ', '') or re.search(r'!\s*ttbr0\s*\)\s*return\s*-EINVAL', CODE),
      'a zero TTBR0 must be refused')
check(re.search(r'ttbcr\s*!=\s*0', CODE) is not None, 'TTBCR!=0 must still be refused (TTBR0 would not span the map)')

# The section index is bits [31:20] of the control page's physical address.
check(re.search(r'control\s*>>\s*K2S_SECTION_SHIFT', CODE) is not None, 'the L1 index must be control >> 20')
check(re.search(r'#define\s+K2S_SECTION_SHIFT\s+20', SRC) is not None, 'K2S_SECTION_SHIFT must be 20')

# Still gated to the live jump build, and this is the jump path, not the dry-run.
check(SRC.lstrip().startswith('/*') and '#ifdef KOA2_JUMP_LIVE' in SRC, 'jump-live.c must be gated on KOA2_JUMP_LIVE')

if failures:
    for f in failures:
        print('FAIL', f)
    raise SystemExit(1)
print('KOA2 jump XN: control-page section is made executable before the branch, via flush_pmd_entry '
      '(no uncheckable import), gated on a real section entry, only bit 4 cleared, TLB invalidated first')
