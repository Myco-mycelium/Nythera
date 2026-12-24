/*
 * boot.s -- Nyrqis kernel bring-up: Multiboot2 entry, 32-bit protected
 * mode -> 64-bit long mode transition, minimal identity paging.
 *
 * A Multiboot2-compliant loader (QEMU's built-in loader via `-kernel`,
 * or GRUB) places the CPU in 32-bit protected mode with paging
 * disabled, EFLAGS.ID checkable, and jumps to this file's `_start`
 * with the multiboot magic in %eax and a pointer to the multiboot
 * info structure in %ebx (Multiboot2 spec §3.2). Everything from here
 * to the jump into long_mode_start is necessarily hand-written assembly
 * -- there is no Rust yet, because the CPU cannot execute 64-bit
 * Rust-compiled code until long mode is actually enabled.
 *
 * This corresponds to NPS-001 (Kernel Architecture and Boot) phases
 * "loader handoff" through "long mode entry" -- see src/boot_phase.rs
 * for where the explicit, order-validated phase state machine picks
 * up once we're in Rust.
 */

.set MB2_MAGIC,        0xe85250d6
.set MB2_ARCH_I386,    0
.set MB2_HEADER_LEN,   (multiboot_header_end - multiboot_header)
.set MB2_CHECKSUM,     -(MB2_MAGIC + MB2_ARCH_I386 + MB2_HEADER_LEN)

/* The identity window's SIZE is not defined here. It is
 * src/identity_window.rs's IDENTITY_WINDOW_BYTES -- the value the kernel's
 * frame allocator, the framebuffer driver and the UEFI stub all read --
 * and build.sh passes it to `as` as --defsym, since a Rust constant is not
 * readable from assembly. Failing loudly when it is absent is deliberate:
 * assembling a window nothing else agrees with is the bug this handoff
 * exists to prevent.
 *
 * The shifts are division by 2MiB and by 512 (one page table page's
 * entries) because this assembler treats `/` as a line comment, so a
 * written-out division would silently vanish. The `.if`s below re-derive
 * both counts, so a partial page or page directory fails the build.
 */
.ifndef IDENTITY_WINDOW_BYTES
.error "IDENTITY_WINDOW_BYTES is undefined -- assemble via build.sh (it passes src/identity_window.rs's value as --defsym)"
.endif
.set IDENTITY_PAGE_BYTES, 0x200000
.set IDENTITY_PD_ENTRIES, IDENTITY_WINDOW_BYTES >> 21
.set IDENTITY_PD_COUNT, IDENTITY_PD_ENTRIES >> 9
/* This fill addresses each 2MiB page through 32-bit %eax, so the window
 * cannot exceed 4GiB without rewriting it (a 4GiB window's last page base
 * is 0xFFE00000, the largest such base %eax can hold). */
.if IDENTITY_WINDOW_BYTES > 0x100000000
.error "boot.s's 32-bit page-table fill covers at most 4GiB -- widen the fill before widening IDENTITY_WINDOW_BYTES"
.endif
.if (IDENTITY_PD_ENTRIES << 21) != IDENTITY_WINDOW_BYTES
.error "IDENTITY_WINDOW_BYTES is not a whole number of 2MiB pages"
.endif
.if (IDENTITY_PD_COUNT << 9) != IDENTITY_PD_ENTRIES
.error "IDENTITY_WINDOW_BYTES is not a whole number of 1GiB page-directory spans"
.endif

.section .multiboot_header, "a"
.align 8
multiboot_header:
    .long MB2_MAGIC
    .long MB2_ARCH_I386
    .long MB2_HEADER_LEN
    .long MB2_CHECKSUM
    # Framebuffer request tag (type=5, flags=0, size=20): ask the loader
    # for a linear graphics mode. Required for the display driver to bind
    # at all -- without it GRUB supplies no framebuffer tag (type 8) and
    # `devices::framebuffer` correctly reports `absent`.
    .align 8
    .word 5
    .word 0
    .long 20
    # Preferred mode, not a hard requirement: GRUB turns this tag into the
    # gfxpayload fallbacks in tools/make_live_iso.sh's grub.cfg, so a panel
    # that cannot provide 1280x800 falls back to its native mode. The grub.cfg
    # MUST insmod all_video first -- without a loaded video driver GRUB has no
    # mode at all and aborts the load with "no suitable video mode found".
    .long 1280
    .long 800
    # Depth 0 = no preference: the driver binds both 24bpp and 32bpp, so a
    # machine that only offers 24bpp direct colour still comes up, while
    # QEMU's 32bpp path avoids the emulated 24bpp byte-write slow path.
    .long 0
    # end tag (type=0, flags=0, size=8) -- required, terminates the tag list
    .align 8
    .word 0
    .word 0
    .long 8
multiboot_header_end:

.section .bss
.align 4096
# The top-level paging structures, built by hand below: one PML4 entry,
# IDENTITY_PD_COUNT PDPT entries and one page directory per 1GiB span,
# filled with IDENTITY_PD_ENTRIES 2MiB pages. All three counts come from
# IDENTITY_WINDOW_BYTES in src/identity_window.rs -- the one definition
# the frame allocator, the framebuffer driver and the UEFI stub also read
# -- rather than from numbers repeated here. The window is not the
# kernel's whole address space (the heap lives at 0x10000000000 on the
# kernel's own tables); it is the range this early mapping makes
# addressable, and the frame allocator refuses to hand out a frame above
# it.
p4_table:
    .skip 4096
p3_table:
    .skip 4096
p2_table:
    .skip IDENTITY_PD_COUNT * 4096   # one page directory per 1GiB span
.align 16
stack_bottom:
    # 256KiB boot stack. The unoptimized dev-profile kernel keeps large
    # interpreter frames (Dalvik execute and its external bridge), and a
    # deep DEX call chain in the throw test overflowed the old 64KiB stack
    # into the page directory below it. 256KiB leaves real headroom.
    .skip 262144
stack_top:

# Saved by the 32-bit entry so 64-bit code can pass them to Rust.
.align 8
saved_multiboot_magic: .long 0
saved_multiboot_info:  .long 0

.section .rodata
gdt64:
    .quad 0                                            # null descriptor
.set gdt64_code, . - gdt64
    .quad (1<<43) | (1<<44) | (1<<47) | (1<<53)         # 64-bit code segment
gdt64_pointer:
    .word . - gdt64 - 1
    .quad gdt64

.section .text
.code32
.global _start
.type _start, @function
_start:
    # Never trust the bootloader's interrupt state. Until the PIC is
    # remapped (moving IRQ0-7 off vectors 0x08-0x0F, which collide
    # with CPU exception vectors -- notably IRQ0's default vector 0x08
    # is the SAME number as #DF, Double Fault), any hardware interrupt
    # arriving here would be misdelivered as if it were a CPU
    # exception. Phase 1 doesn't need hardware interrupts at all yet
    # (see IMPLEMENTATION_STATUS.md for PIC/APIC remap as later work),
    # so the correct and simplest fix is: stay masked the entire time.
    cli
    mov $stack_top, %esp
    mov %eax, saved_multiboot_magic
    mov %ebx, saved_multiboot_info

    call check_multiboot
    call check_cpuid
    call check_long_mode

    call setup_page_tables
    call enable_paging

    lgdt gdt64_pointer
    ljmp $gdt64_code, $long_mode_start

# --- sanity checks, each halts with a distinct VGA error code on failure ---
# (VGA text memory at 0xb8000 is usable this early with zero setup,
# which is exactly why it's used here instead of the serial driver --
# the serial driver is Rust code we can't call yet.)

check_multiboot:
    cmp $0x36d76289, %eax
    jne .no_multiboot
    ret
.no_multiboot:
    mov $0x30, %al      # '0'
    jmp error

check_cpuid:
    # Flip EFLAGS.ID (bit 21); if it stays flipped, CPUID is supported.
    pushf
    pop %eax
    mov %eax, %ecx
    xor $(1 << 21), %eax
    push %eax
    popf
    pushf
    pop %eax
    push %ecx
    popf
    cmp %ecx, %eax
    je .no_cpuid
    ret
.no_cpuid:
    mov $0x31, %al      # '1'
    jmp error

check_long_mode:
    mov $0x80000000, %eax
    cpuid
    cmp $0x80000001, %eax
    jb .no_long_mode
    mov $0x80000001, %eax
    cpuid
    test $(1 << 29), %edx   # LM bit
    jz .no_long_mode
    ret
.no_long_mode:
    mov $0x32, %al      # '2'
    jmp error

setup_page_tables:
    # PML4[0] -> PDPT (present, writable)
    mov $p3_table, %eax
    or $0b11, %eax
    mov %eax, (p4_table)

    # PDPT[0..IDENTITY_PD_COUNT] -> that many consecutive PDs (present,
    # writable)
    mov $0, %ecx
.map_p3_table:
    mov $4096, %eax
    mul %ecx
    add $p2_table, %eax
    or $0b11, %eax
    mov %eax, p3_table(,%ecx,8)
    inc %ecx
    cmp $IDENTITY_PD_COUNT, %ecx
    jne .map_p3_table

    # PD entries [0..IDENTITY_PD_ENTRIES] -> 2MiB pages covering
    # 0..IDENTITY_WINDOW_BYTES (present, writable, huge)
    mov $0, %ecx
.map_p2_table:
    mov $0x200000, %eax
    mul %ecx
    or $0b10000011, %eax    # present + writable + huge(2MiB)
    mov %eax, p2_table(,%ecx,8)
    inc %ecx
    cmp $IDENTITY_PD_ENTRIES, %ecx
    jne .map_p2_table
    ret

enable_paging:
    mov $p4_table, %eax
    mov %eax, %cr3

    mov %cr4, %eax
    or $(1 << 5), %eax      # PAE
    mov %eax, %cr4

    mov $0xC0000080, %ecx   # EFER MSR
    rdmsr
    or $(1 << 8), %eax      # LME
    wrmsr

    mov %cr0, %eax
    or $(1 << 31), %eax     # PG
    mov %eax, %cr0
    ret

error:
    # AL holds a single ASCII error code; write "ERR: X" in white-on-red
    # to the top-left of the VGA text buffer, then halt forever.
    mov $0x4f524f45, (0xb8000)   # "ER" red-on-white attr bytes interleaved
    mov $0x4f3a4f52, (0xb8004)   # "R:"
    mov $0x4f204f20, (0xb8008)   # "  "
    mov %al, (0xb800a)
    mov $0x4f, (0xb800b)
    hlt
.hang: jmp .hang

.code64
.global long_mode_start
long_mode_start:
    # Long mode ignores most segmentation; still load null selectors
    # into the data segment registers for a clean, spec-sane state.
    mov $0, %ax
    mov %ax, %ss
    mov %ax, %ds
    mov %ax, %es
    mov %ax, %fs
    mov %ax, %gs

    mov $stack_top, %rsp
    mov $0, %rbp

    # SysV x86_64 calling convention: first two integer args in rdi, rsi.
    xor %rdi, %rdi
    xor %rsi, %rsi
    mov saved_multiboot_magic, %edi
    mov saved_multiboot_info, %esi

    call kernel_main

    # kernel_main is `-> !` and must not return; this is a safety net only.
2:  hlt
    jmp 2b

/*
 * uefi_entry -- Phase 10's native UEFI handoff (boot/uefi/ stub).
 *
 * The Multiboot2 path above enters at 32 bits and BUILDS long mode;
 * UEFI firmware hands control to the stub in long mode already, with
 * the stub's own identity page tables active and ExitBootServices
 * completed. The stub parses the embedded kernel image, then jumps
 * HERE with the same SysV register contract kernel_main has always had:
 *   RDI = Multiboot2 boot-loader magic (0x36d76289 -- the stub passes
 *         the boot-loader magic the spec puts in EAX, not a stub magic;
 *         its synthesized info IS a Multiboot2 info structure),
 *   RSI = the synthesized MBI's physical (== identity) address.
 * Mechanical setup mirrors long_mode_start above: early-boot stack,
 * zero rbp, straight into kernel_main. "cli" is not needed: the UEFI
 * spec guarantees interrupts are disabled when ExitBootServices
 * completes, and no service call happens after that point.
 */
.global uefi_entry
uefi_entry:
    # The firmware's segment registers are still live here (SS/DS/ES =
    # 0x30, FS/GS = 0x38 under OVMF). Long mode ignores most of them,
    # but every IRET the kernel's exception handlers execute re-validates
    # SS against the kernel's own GDT (which kernel_main rebinds), where
    # selector 0x30 is the TSS descriptor -- a General Protection Fault
    # per interrupt return. Load null data selectors first.
    mov $0, %ax
    mov %ax, %ss
    mov %ax, %ds
    mov %ax, %es
    mov %ax, %fs
    mov %ax, %gs

    mov $stack_top, %rsp
    mov $0, %rbp
    call kernel_main

    # kernel_main is `-> !`; safety net only.
2:  hlt
    jmp 2b
