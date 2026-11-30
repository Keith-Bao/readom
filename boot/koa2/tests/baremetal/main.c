/* SPDX-License-Identifier: GPL-2.0-only */
/* Bare-metal exercise of boot/koa2/jump.S on an ARMv7 core: builds a copy list
 * with the same code the module uses, copies the trampoline into a page,
 * enters it with the MMU off, and lets it copy a stand-in kernel to its
 * destination and jump there. The stand-in prints KO! only if it was entered
 * with r0=0, r1=machine and r2 pointing at the FDT word it was given.
 *
 * This is the part the host tests cannot reach: the MMU and cache writes, the
 * PC-relative parameter block, and the register contract at the jump. */
#include "copylist.h"
#include "jump-abi.h"
#include "jump-params.h"
#define PAGE 0x1000u
#define RAM_BASE 0x40000000u
#ifdef CASE_multipage
#define RAM_END 0x50000000u          /* QEMU is started with 256 MiB for multipage */
#else
#define RAM_END 0x48000000u          /* QEMU is started with 128 MiB */
#endif
#define UART 0x09000000u
extern unsigned char fake_kernel_start[], fake_kernel_end[];
extern unsigned char _end[];
/* copylist.c needs these two from contract.c, which brings in string
 * functions this freestanding build has none of; they are three lines each. */
int koa2_range_valid(struct koa2_range v) { return v.size && v.start <= (uint64_t)-1 - v.size; }
int koa2_range_overlap(struct koa2_range a, struct koa2_range b)
{
    if (!koa2_range_valid(a) || !koa2_range_valid(b)) return 1;
    return a.start < b.start + b.size && b.start < a.start + a.size;
}
static void put(char c) { *(volatile unsigned int *)UART = (unsigned int)c; }
static void say(const char *s) { while (*s) put(*s++); }
static void hex(unsigned int v)
{
    int i;
    say("0x");
    for (i = 28; i >= 0; i -= 4) put("0123456789abcdef"[(v >> i) & 0xf]);
}
static void fail(const char *why) { say("FAIL "); say(why); put('\n'); for (;;) ; }
/* Pages above the test's own image, handed out in order. */
static unsigned int next_page;
static unsigned int take(void)
{
    unsigned int p = next_page;
    next_page += PAGE;
    if (p + PAGE > RAM_END) fail("out of pages");
    return p;
}
static void *as_pointer(unsigned int phys) { return (void *)phys; }
static void zero(unsigned int phys)
{
    unsigned char *p = as_pointer(phys);
    unsigned int i;
    for (i = 0; i < PAGE; i++) p[i] = 0;
}
static void copy(unsigned char *to, const unsigned char *from, unsigned int n)
{
    while (n--) *to++ = *from++;
}
/* ARMv7 cache-off sequence, as cpu_v7_reset's callers do it: clean and
 * invalidate every level by set/way, then clear C and I in SCTLR. The
 * caches_on case deliberately does not call it. */
__attribute__((unused)) static void caches_off(void)
{
    unsigned int clidr, level, sctlr;
    __asm__ volatile("dmb");
    __asm__ volatile("mrc p15, 1, %0, c0, c0, 1" : "=r"(clidr));
    for (level = 0; level < 7; level++) {
        unsigned int type = (clidr >> (level * 3)) & 7, csidr, line, ways, sets, way, set;
        if (type < 2) continue;
        __asm__ volatile("mcr p15, 2, %0, c0, c0, 0" :: "r"(level << 1));
        __asm__ volatile("isb");
        __asm__ volatile("mrc p15, 1, %0, c0, c0, 0" : "=r"(csidr));
        line = (csidr & 7) + 4;
        ways = ((csidr >> 3) & 0x3ff);
        sets = ((csidr >> 13) & 0x7fff);
        for (set = 0; set <= sets; set++)
            for (way = 0; way <= ways; way++) {
                unsigned int shift = 32, w = ways;
                while (w) { shift--; w >>= 1; }
                __asm__ volatile("mcr p15, 0, %0, c7, c14, 2"
                                 :: "r"((level << 1) | (way << shift) | (set << line)));
            }
    }
    __asm__ volatile("dsb");
    __asm__ volatile("mrc p15, 0, %0, c1, c0, 0" : "=r"(sctlr));
    sctlr &= ~((1u << 2) | (1u << 12));          /* C, I */
    __asm__ volatile("mcr p15, 0, %0, c1, c0, 0" :: "r"(sctlr));
    __asm__ volatile("isb");
    __asm__ volatile("mcr p15, 0, %0, c7, c5, 0" :: "r"(0));   /* invalidate i-cache */
    __asm__ volatile("dsb");
    __asm__ volatile("isb");
}
/* Each case is one build. The default is the whole handoff; the others damage
 * one thing the trampoline has to refuse. */
#if !defined(CASE_pass) && !defined(CASE_caches_on) && !defined(CASE_bad_link) && \
    !defined(CASE_bad_source) && !defined(CASE_short_count) && !defined(CASE_budget) && \
    !defined(CASE_multipage)
#error "build with -DCASE_pass or another case"
#endif
/* CASE_multipage: build a copy list that spans two pages (needs a LINK at word
 * 1023 of page 1). The original jump.S had sub r10,r10,#4 which set the
 * page-end sentinel to page_start+4092, preventing the trampoline from ever
 * reading word 1023 (the LINK). This case catches that bug: with the -4, the
 * trampoline never follows the link to page 2 and runs out of budget. */
#ifdef CASE_multipage
#define MP_SOURCES 1022  /* 1 DEST + 1022 SOURCE + 1 FDT DEST + 1 FDT SOURCE + 1 DONE = 1026 entries */
#endif
void baremetal_main(void)
{
    unsigned int kernel_bytes = (unsigned int)(fake_kernel_end - fake_kernel_start);
    unsigned int jump_bytes = (unsigned int)(koa2_jump_end - koa2_jump_start);
#ifdef CASE_multipage
    /* Enough source pages to push the entry count past one list page (USABLE=1023). */
    static unsigned int sources[MP_SOURCES];
    unsigned int source_count = MP_SOURCES;
    unsigned int list_count = 2;
    unsigned int list_phys_arr[2];
    unsigned int *list_virt_arr[2];
    const unsigned int *list_read_arr[2];
#else
    unsigned int kernel_pages = (kernel_bytes + PAGE - 1) / PAGE;
    unsigned int sources[4];
    unsigned int source_count = kernel_pages;
    unsigned int list_count = 1;
    unsigned int list_phys_arr[1];
    unsigned int *list_virt_arr[1];
    const unsigned int *list_read_arr[1];
    (void)kernel_bytes;
#endif
    unsigned int fdt_source, dest, fdt_dest, control;
    struct koa2_copy_segment segments[2];
    struct kj_params *params;
    unsigned int i, entries = 0, audited = 0;
    void (*enter)(void);
    say("koa2 bare-metal jump test\n");
    if (jump_bytes > PAGE) fail("trampoline over a page");
    next_page = ((unsigned int)_end + PAGE - 1) & ~(PAGE - 1);
#ifdef CASE_multipage
    /* For the multipage case, the "kernel" is MP_SOURCES pages of zeroes.
     * The stand-in kernel binary is not used; the trampoline will copy these
     * pages and then jump to the first destination page. We put the fake_kernel
     * code there so KO! prints when it enters. */
    for (i = 0; i < source_count; i++) {
        sources[i] = take();
        zero(sources[i]);
    }
    /* Copy the stand-in kernel to the first source page so we can verify entry. */
    if (kernel_bytes > PAGE) fail("stand-in kernel > 1 page");
    copy(as_pointer(sources[0]), fake_kernel_start, kernel_bytes);
#else
    if (kernel_pages > 4) fail("stand-in kernel too big");
    for (i = 0; i < kernel_pages; i++) {
        unsigned int left = kernel_bytes - i * PAGE;
        sources[i] = take();
        zero(sources[i]);
        copy(as_pointer(sources[i]), fake_kernel_start + i * PAGE, left < PAGE ? left : PAGE);
    }
#endif
    /* A one-page stand-in for the FDT: the magic word the kernel checks. */
    fdt_source = take();
    zero(fdt_source);
    *(unsigned int *)as_pointer(fdt_source) = 0xd00dfeedu;
    dest = take();
    for (i = 1; i < source_count; i++) take();
    fdt_dest = take();
    control = take();
    for (i = 0; i < list_count; i++) {
        list_phys_arr[i] = take();
        zero(list_phys_arr[i]);
        list_virt_arr[i] = as_pointer(list_phys_arr[i]);
        list_read_arr[i] = list_virt_arr[i];
    }
    zero(dest); zero(fdt_dest); zero(control);
    segments[0].dest = dest; segments[0].pages = sources; segments[0].page_count = source_count;
    segments[1].dest = fdt_dest; segments[1].pages = &fdt_source; segments[1].page_count = 1;
#ifdef CASE_multipage
    if (koa2_copylist_pages(segments, 2) != 2) fail("list should span two pages");
#else
    if (koa2_copylist_pages(segments, 2) != 1) fail("list should fit a page");
#endif
    if (koa2_copylist_build(list_virt_arr, list_phys_arr, list_count, segments, 2, &entries)) fail("build");
    if (koa2_copylist_audit(list_read_arr, list_phys_arr, list_count, segments, 2, 0, 0, &audited, 0)) fail("audit");
    if (audited != entries) fail("entries disagree");
    copy(as_pointer(control), koa2_jump_start, jump_bytes);
    params = (struct kj_params *)(control + (unsigned int)(koa2_jump_params - koa2_jump_start));
    {
        struct koa2_jump_inputs in;
        in.list = list_phys_arr[0];
        in.entry = dest;
        in.machine = 0xffffffffu;
        in.fdt = fdt_dest;
        in.ram_start = RAM_BASE;
        in.ram_end = RAM_END;
        in.budget = entries;
        in.control = control;
        in.expected = source_count + 1;
        if (koa2_jump_fill(params, &in)) fail("jump params rejected");
    }
#ifdef CASE_bad_link
    /* A link out of RAM, where the first entry is. */
    list_virt_arr[0][0] = 0x90000000u | 2u;
#endif
#ifdef CASE_bad_source
    /* The first source page, moved out of RAM. */
    list_virt_arr[0][1] = 0x90000000u | 8u;
#endif
#ifdef CASE_short_count
    params->expected = source_count + 2;
#endif
#ifdef CASE_budget
    params->budget = 2;
#endif
    say("entries "); hex(entries); say(" control "); hex(control); say(" dest "); hex(dest); put('\n');
#ifdef CASE_caches_on
    /* QEMU resets with the caches off, so this case has to turn them on to
     * give the trampoline something to refuse. */
    {   unsigned int sctlr;
        __asm__ volatile("mrc p15, 0, %0, c1, c0, 0" : "=r"(sctlr));
        sctlr |= (1u << 2) | (1u << 12);
        __asm__ volatile("mcr p15, 0, %0, c1, c0, 0" :: "r"(sctlr));
        __asm__ volatile("isb"); }
#else
    caches_off();
#endif
    /* From here the verdict is read from outside: on success the stand-in
     * kernel prints KO!, and on a refusal the trampoline halts, so run.py
     * reads the status word and the destination through the QEMU monitor. */
    say("params "); hex((unsigned int)params); put(10);
    enter = (void (*)(void))control;
    enter();
    fail("trampoline returned");
}
