/* SPDX-License-Identifier: GPL-2.0-only */
/* Stage F live jump path, #included at the tail of stage.c ONLY when
 * KOA2_JUMP_LIVE is defined (koa2_handoff_jump.ko). */
#ifdef KOA2_JUMP_LIVE
#ifdef __KERNEL__
#include <linux/io.h>
#include <asm/tlbflush.h>   /* flush_pmd_entry: CP15 c7,c10,1 + L2, no imported symbol */
extern unsigned char koa2_jump_params[];
#endif
#define K2S_WDOG1_PHYS 0x30280000u
#define K2S_WDOG1_SIZE 0x10u
#define K2S_WDOG_WSR   0x02u
/* The control page is lowmem outside the kernel image, which map_lowmem()
 * (arch/arm/mm/mmu.c) maps as a 1 MiB MT_MEMORY_RW section with PMD_SECT_XN set
 * (mmu.c marks non-text lowmem execute-never). The module runs from module
 * space, so it cannot clear the MMU before branching -- jump.S does that as its
 * first act -- which means the bx into the page, and jump.S up to the point it
 * clears the M bit, execute with the MMU on, out of an XN page. The first live
 * attempt faulted there (worklog 2026-11-28). So just before the jump, clear XN
 * on that one section in the live first-level table and flush it. CP15 and
 * phys_to_virt only; no imported symbol, so the stock CRC gate still holds. */
#define K2S_L1_SECT_MASK   0x3u
#define K2S_L1_TYPE_SECT   0x2u
#define K2S_PMD_SECT_XN    (1u << 4)
#define K2S_SECTION_SHIFT  20

static int exec_jump(struct store *s, void __user *arg)
{
    struct k2s_exec_jump io;
    struct koa2_quiesce_state qs;
    struct koa2_jump_inputs in;
    struct kj_params params;
    size_t blob, params_off, audited=0;
    u32 ttbcr=0, ttbr0=0, control=0;
    unsigned int control_index;
    unsigned char *control_va;
#ifdef __KERNEL__
    void __iomem *wdog;
    u32 *l1, pmd;
    unsigned int l1_index;
#endif
    if(s->state!=K2S_SEALED || !s->plan_valid) return -EPERM;
    if(s->plan.segment_count<2) return -EPERM;
    if(copy_from_user(&io,arg,sizeof(io))) return -EFAULT;
    if(io.magic!=K2S_JUMP_MAGIC || io.claim.reserved) return -EINVAL;
    memset(&qs,0,sizeof(qs));
    qs.online_cpus=(cpu_online(0)?1u:0u)+(cpu_online(1)?1u:0u);
    qs.expected_cpus=1;
    qs.drivers_present=io.claim.drivers_present;
    qs.drivers_checked=KOA2_Q_DRIVER_COUNT;
    qs.rootfs_readonly=io.claim.rootfs_readonly?1u:0u;
    qs.touch_driver_present=io.claim.touch_driver_present?1u:0u;
    qs.touch_quiesced_verified=io.claim.touch_quiesced_verified?1u:0u;
    qs.usb_driver_present=io.claim.usb_driver_present?1u:0u;
    qs.usb_quiesced_verified=io.claim.usb_quiesced_verified?1u:0u;
    qs.seconds_since_feed=0;
    if(koa2_quiesce_verify(&qs)!=0) return -EBUSY;
    if(exec_reaudit_list(s,&audited)!=0 || audited!=s->list_entries) return -EIO;
#ifdef __KERNEL__
    blob=(size_t)(koa2_jump_end-koa2_jump_start);
    params_off=(size_t)(koa2_jump_params-koa2_jump_start);
    __asm__ volatile("mrc p15,0,%0,c2,c0,2":"=r"(ttbcr));
    /* TTBR0 base. TTBCR==0 means TTBR0 covers the whole address space, so the
     * control page's descriptor is a short section entry in this one table. */
    __asm__ volatile("mrc p15,0,%0,c2,c0,0":"=r"(ttbr0));
#else
    blob=KOA2_EXEC_HOST_BLOB;
    params_off=0;
    ttbcr=kshim_ttbcr;
    ttbr0=0x4000u;   /* host build never reaches the page-table edit (kernel-only) */
#endif
    if(!blob || blob>PAGE_SIZE || params_off+sizeof(params)>blob || ttbcr!=0) return -EINVAL;
    if(!ttbr0) return -EINVAL;
    if(allocate_owned(s)!=0) return -ENOMEM;
    control_index=s->count-1;
    control=owned_phys(s,control_index);
    control_va=(unsigned char *)owned_addr(s,control_index);
    memcpy(control_va,koa2_jump_start,blob);
    in.list=owned_phys(s,s->list_first);
    in.entry=(u32)s->plan.segments[0].dest;
    in.fdt=(u32)s->plan.segments[1].dest;
    in.machine=0xffffffffu;
    in.ram_start=0x80000000u;
    in.ram_end=KOA2_LOWMEM_END;
    in.budget=s->list_entries;
    in.control=control;
    in.expected=exec_expected_pages(s);
    if(koa2_jump_fill(&params,&in)!=0 || !exec_control_clear(s,control)) {
        free_record(&s->owned[control_index]); s->count--;
        return -EINVAL;
    }
    memcpy(control_va+params_off,&params,sizeof(params));
#ifdef __KERNEL__
    /* Clear XN on the 1 MiB section the control page sits in, so the bx into it
     * and jump.S's first instructions can run with the MMU still on. The L1
     * table has 4096 word-sized section entries indexed by bits [31:20] of the
     * (identity-mapped) physical address. Bail out rather than guess if the
     * entry is not a section -- it always is for lowmem on this kernel. */
    l1=(u32 *)phys_to_virt((phys_addr_t)(ttbr0 & ~0x3fffu));
    l1_index=control >> K2S_SECTION_SHIFT;
    pmd=l1[l1_index];
    if((pmd & K2S_L1_SECT_MASK) != K2S_L1_TYPE_SECT) {
        free_record(&s->owned[control_index]); s->count--;
        return -EINVAL;
    }
    if(pmd & K2S_PMD_SECT_XN) {
        l1[l1_index] = pmd & ~K2S_PMD_SECT_XN;
        /* Push the edited descriptor to RAM the kernel's own way: flush_pmd_entry
         * emits DCCMVAC (CP15 c7,c10,1), the L2 clean and a barrier inline, so it
         * imports nothing the stock CRC gate would reject (recovery.md section 4
         * on why __cpuc_flush_dcache_area/outer_clean_range cannot be used). */
        flush_pmd_entry(&l1[l1_index]);
        /* Invalidate the stale TLB entry for the section and sync. */
        __asm__ volatile(
            "mcr p15,0,%0,c8,c7,1\n\t"   /* TLBIMVA, control's MVA */
            "dsb\n\t"
            "isb\n\t"
            : : "r"(control & ~0xfffu) : "memory");
    }
    wdog=ioremap(K2S_WDOG1_PHYS,K2S_WDOG1_SIZE);
    if(!wdog) {
        free_record(&s->owned[control_index]); s->count--;
        return -ENOMEM;
    }
    local_irq_disable();
    local_fiq_disable();
    writew(0x5555u,wdog+K2S_WDOG_WSR);
    writew(0xAAAAu,wdog+K2S_WDOG_WSR);
    /* Per-page flush by virtual address (DCCMVAC), then set/way sweep.
     * The staged pages hold the zImage, FDT, initramfs and copy list that the
     * trampoline will read with caches off.  A single set/way flush_cache_all
     * is not sufficient on this Cortex-A7: dirty L1 lines may still be
     * draining into L2 when the L2 set/way pass runs. Per-page DCCMVAC
     * pushes each line to the Point of Coherency (DDR) reliably. */
    { unsigned int pi;
      for(pi=0;pi<s->count;pi++)
          flush_dcache_page(s->owned[pi].page);
    }
    flush_cache_all();
    __asm__ volatile(
        "dsb\n\t"
        "isb\n\t"
        "mrc p15, 0, r0, c1, c0, 0\n\t"
        "bic r0, r0, #(1 << 2)\n\t"
        "bic r0, r0, #(1 << 12)\n\t"
        "mcr p15, 0, r0, c1, c0, 0\n\t"
        "isb\n\t"
        "mov r0, #0\n\t"
        "mcr p15, 0, r0, c7, c5, 0\n\t"
        "mcr p15, 0, r0, c7, c5, 6\n\t"
        "dsb\n\t"
        "isb\n\t"
        "bx %0\n\t"
        :
        : "r"(control)
        : "r0", "memory"
    );
    for(;;) ;
#else
    free_record(&s->owned[control_index]); s->count--;
    return 0;
#endif
}
#endif
