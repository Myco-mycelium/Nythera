//! Nyrqis kernel -- Phase 1 (boot) + Phase 2 (memory management).
//!
//! Governed by NPS-001 (Kernel Architecture and Boot, Accepted v1.2.0)
//! and NPS-017 (NyHAL, Accepted); kernel type per ADR-0006 (hybrid
//! microkernel, Accepted); implementation language per ADR-0020
//! (Rust/C++/C for platform-critical paths, Accepted -- Python is
//! explicitly barred here, unlike the Linux backend PoC, because this
//! *is* the platform-critical path ADR-0020 was written about).
//!
//! Scope, honestly: Phase 1 (boot to a running, exception-handling
//! kernel) and Phase 2 (physical frame allocation, dynamic page
//! mapping, a working kernel heap) are complete. It does NOT implement
//! process isolation, scheduling, or IPC; those map to NPS-002 and
//! NPS-003, both still `Draft` (benchmark-blocked / transport-pending)
//! per NPC-004, so building against them as if they were binding would
//! violate NPC-001 §5. See IMPLEMENTATION_STATUS.md and PHASES.md for
//! full, evidence-based status.

#![no_std]
#![feature(abi_x86_interrupt)]
// `naked_functions` no longer needs a feature gate on current stable
// rustc (stable since 1.88); the `#[naked]` attribute is now
// `#[unsafe(naked)]` and naked bodies use `naked_asm!`.

extern crate alloc;

use alloc::vec::Vec;
use core::panic::PanicInfo;
use core::sync::atomic::{AtomicBool, AtomicI64, AtomicU32, Ordering};

pub mod acpi;
pub mod ata;
pub mod boot_phase;
pub mod boot_splash;
pub mod cursor;
pub mod device_mode;
pub mod display;
pub mod ps2_aux;
pub mod service84;
pub mod svc84_proof;

/// The shell from release 1-71's `shell/src/ui.rs` -- Android's home
/// screen and Windows' taskbar in one layout, styled by the HIG with no
/// Apple assets (every symbol is a font glyph or a rectangle drawn here),
/// compiled straight out of the staged port tree rather than copied, so
/// there is exactly ONE copy of the design contract in this repository
/// and the host checker (`porting/release-1-71/shell/host/hostrender.rs`)
/// checks the same source the kernel renders.
///
/// This works without the `0x84` port because `ui.rs` is a pure
/// renderer: it draws into a caller-supplied pixel buffer and makes no
/// syscalls. What it needs from us is a buffer, so the framebuffer
/// driver hands it the pane its layout contract reserved.
///
/// `ui.rs` refers to `crate::font_data`, which is why that module is at
/// the crate root and not nested under `shell`.
#[path = "../porting/release-1-71/shell/src/font_data.rs"]
pub mod font_data;
// The included renderer is vendored (the same policy tools/shadow_check.sh
// and tools/lint_ratchet.py apply to everything under `porting/`: it is not
// this crate's code and its style is not ours to police). It needs one
// allowance stated here rather than edited into the vendored file: `fsin` is
// DELIBERATELY Bhaskara's approximation, whose whole point is the literal
// 3.141_592_7, and clippy's deny-by-default `approx_constant` would otherwise
// turn that design choice into a hard error that aborts analysis of the WHOLE
// crate -- which would hide every real site the ratchet is looking for.
#[allow(clippy::approx_constant)]
#[path = "../porting/release-1-71/shell/src/ui.rs"]
pub mod shell;
#[path = "shell_live.rs"]
pub mod shell_live;
pub mod devices;
pub mod experimental;
pub mod usb_hid;
pub mod gdt;
pub mod idt;
pub mod identity_window;
pub mod keyboard;
pub mod memfs;
pub mod memory;
pub mod multiboot;
pub mod pic;
pub mod platform_mode;
pub mod rtc;
pub mod serial;
#[cfg(feature = "qemu_test")]
pub mod qemu_exit;

use boot_phase::{advance, BootPhase};
use memory::frame_allocator::BumpFrameAllocator;
use multiboot::MultibootInfo;

/// Called from boot.s's `long_mode_start`, once long mode is entered,
/// the temporary GDT is loaded, and the stack is set up. `rdi` holds
/// the multiboot magic (already validated in boot.s), `rsi` the
/// multiboot info structure's physical address -- now actually
/// consumed, by `multiboot::MultibootInfo` and the frame allocator it
/// feeds.
#[no_mangle]
pub extern "C" fn kernel_main(_multiboot_magic: u64, multiboot_info_addr: u64) -> ! {
    advance(BootPhase::LongModeEntry);

    gdt::init();
    advance(BootPhase::GdtInit);

    idt::init();
    advance(BootPhase::IdtInit);

    serial::init();
    advance(BootPhase::DiagnosticsInit);

    serial_println!("nyrqis kernel: phase 1 bring-up");
    serial_println!("  gdt: loaded (kernel code segment + tss)");
    serial_println!("  idt: loaded (divide-error, invalid-opcode, gpf, page-fault, double-fault)");
    serial_println!("  double-fault ist stack: index {}", gdt::DOUBLE_FAULT_IST_INDEX);

    // ---- Phase 2: memory management ----
    let multiboot = unsafe { MultibootInfo::load(multiboot_info_addr) }
        .unwrap_or_else(|| panic!("no valid Multiboot2 info structure at {:#x}", multiboot_info_addr));

    let mut frame_allocator = BumpFrameAllocator::new(multiboot);
    let total_usable = frame_allocator.total_usable_frames();
    serial_println!(
        "  multiboot: memory map parsed, {} usable 4KiB frames ({} MiB)",
        total_usable,
        total_usable * 4 / 1024
    );

    // ---- RAM above the identity window: the big-guest evidence ------------
    // A 2GiB guest cannot have any RAM at or above the 4GiB window, so the
    // gate's 8GiB legs exist to see something a small guest cannot. The
    // usable-frame count is a poor witness of that: the UEFI 8GiB leg counts
    // 2033 MiB where the 2GiB leg counts 2025, so a guest that never received
    // the extra RAM would still look like a pass. The map fact itself is
    // reported here in EVERY build, from the same walk the mutant uses, so the
    // boot receipt can record what the guest was actually given and a big leg
    // whose map names no such region can fail instead of passing on a number
    // that is nearly identical to the small leg's.
    let window = identity_window::IDENTITY_WINDOW_BYTES;
    let window_mib = window / (1024 * 1024);
    let mut ram_above_window: Option<(u64, u64)> = None;
    multiboot.for_each_memory_region(|region| {
        if ram_above_window.is_none()
            && region.region_type == multiboot::MemoryRegionType::Available
            && region.base_addr >= window
        {
            ram_above_window = Some((region.base_addr, region.length));
        }
    });
    match ram_above_window {
        Some((base, length)) => serial_println!(
            "  multiboot: memory map names RAM at or above the {} MiB identity window: {:#x} + {:#x}",
            window_mib, base, length
        ),
        None => serial_println!(
            "  multiboot: memory map names no RAM at or above the {} MiB identity window",
            window_mib
        ),
    }

    // ---- mutant: a size-gated fault, armed only by the selfcheck ----------
    // `mutant_ram_above_window` is off in every shipped build. It exists so
    // tools/live_iso_selfcheck.sh can prove the boot gate's 8GiB legs can
    // actually go RED: the same disc that boots at -m 2048 fails at -m 8192,
    // because only the big guest's map has RAM at or above the identity
    // window. A leg that goes red is evidence; a leg that was never really
    // run looks exactly like a green one from outside, and that is the shape
    // of bug this fault is here to make visible.
    #[cfg(feature = "mutant_ram_above_window")]
    {
        if let Some((base, length)) = ram_above_window {
            serial_println!(
                "  MUTANT: memory map names RAM at or above the identity window: {:#x} + {:#x}",
                base,
                length
            );
            mutant_fault();
        }
    }

    // ---- ACPI: validate the RSDP, then reclaim reclaimable memory ----
    // Firmware marks the pages holding ACPI tables as `AcpiReclaimable`:
    // usable, but only once the OS has read what it needs. We reach the
    // tables via the RSDP the loader handed off, validate them, and
    // only then let the frame allocator at those regions -- so the
    // default posture is "refuse", not "assume free".
    let acpi_info = acpi::init(multiboot.find_acpi_rsdp());
    if acpi_info.is_some() {
        let mut sample_frame: Option<u64> = None;
        multiboot.for_each_memory_region(|region| {
            if sample_frame.is_none()
                && region.region_type == multiboot::MemoryRegionType::AcpiReclaimable
                && region.length >= 4096
            {
                sample_frame = Some(region.base_addr / 4096);
            }
        });
        match sample_frame {
            Some(frame_no) => {
                let before = frame_allocator.frame_is_usable(frame_no);
                let regions = frame_allocator.reclaim_acpi();
                let after = frame_allocator.frame_is_usable(frame_no);
                serial_println!(
                    "  acpi reclaim: representative frame {:#x} usable before={} (expected false), {} reclaimable region(s) released, usable after={} (expected true) -- {}",
                    frame_no * 4096,
                    before,
                    regions,
                    after,
                    if !before && after { "OK" } else { "FAILED" }
                );
                assert!(
                    !before && after,
                    "ACPI-reclaimable memory was not correctly released for reuse"
                );
            }
            // Some firmware (every QEMU machine type this kernel has
            // been booted on) reports no `AcpiReclaimable` region at
            // all, so a real release can't be exercised here. Prove the
            // allocator's release contract with a clearly-labelled
            // synthetic control instead: take a currently-unusable
            // reserved range, show it flips from refused to usable when
            // released, then put it back so nothing real is handed out.
            None => {
                let mut reserved: Option<(u64, u64)> = None;
                multiboot.for_each_memory_region(|region| {
                    if reserved.is_none()
                        && region.region_type == multiboot::MemoryRegionType::Reserved
                        && region.length >= 4096
                    {
                        reserved = Some((region.base_addr, region.length));
                    }
                });
                let (base, length) = reserved.expect("no reserved region to use as a reclaim control");
                let frame_no = base / 4096;
                let before = frame_allocator.frame_is_usable(frame_no);
                frame_allocator.add_reclaimable_range(base, length);
                let after = frame_allocator.frame_is_usable(frame_no);
                frame_allocator.remove_reclaimable_range(base);
                let restored = frame_allocator.frame_is_usable(frame_no);
                serial_println!(
                    "  acpi reclaim: platform reports no AcpiReclaimable region; synthetic control on reserved {:#x}..{:#x}: usable before={} (expected false), after release={} (expected true), after restoring={} (expected false) -- {}",
                    base,
                    base + length,
                    before,
                    after,
                    restored,
                    if !before && after && !restored { "OK" } else { "FAILED" }
                );
                assert!(
                    !before && after && !restored,
                    "ACPI-reclaimable release behaviour is wrong (synthetic control)"
                );
            }
        }
    }

    let mut mapper = unsafe { memory::paging::init() };
    unsafe { memory::paging::enable_nx() };
    // Boot contract the kernel establishes ITSELF, never inherited from
    // the boot environment: CR0.WP = 1. Legacy BIOS boot leaves WP CLEAR
    // (boot.s only sets PG), while UEFI firmware hands over with WP SET --
    // so any supervisor write into a read-only PTE would silently succeed
    // on BIOS but fault on UEFI: two boot paths, two behaviour sets, the
    // worst kind of divergence. Setting WP here makes supervisor write
    // protection uniform, and the loaders (experimental::elf,
    // experimental::pe) are written to that contract: they map pages
    // writable only for the load/emit window and revoke to the
    // file-requested flags afterwards, so a future caller that skips the
    // grant faults loudly on BOTH boot paths instead of this kernel
    // silently over-claiming a read-only mapping's protection.
    unsafe {
        let mut cr0 = x86_64::registers::control::Cr0::read();
        cr0.insert(x86_64::registers::control::Cr0Flags::WRITE_PROTECT);
        x86_64::registers::control::Cr0::write(cr0);
    }
    assert!(
        x86_64::registers::control::Cr0::read().contains(x86_64::registers::control::Cr0Flags::WRITE_PROTECT),
        "CR0.WP positive control failed: the write did not stick"
    );
    serial_println!("  paging: CR0.WP set by the kernel (supervisor writes honor PTE RO on both boot paths -- documented boot contract, not firmware state)");
    serial_println!("  paging: dynamic mapper live (CR3 read back, OffsetPageTable constructed), NX enabled (EFER.NXE)");

    // ---- boot screen: the brand mark and a progress bar -----------------
    // Painted here -- the first moment a framebuffer can be mapped, before
    // the heap, the interrupt controller, the storage probe and the driver
    // autoload -- because those are the steps where a machine that is not
    // QEMU can stop. The shell's first frame only arrives after them, so an
    // unexpected answer from any of them used to be a black screen that
    // looked exactly like a dead kernel. The frame is the same on both boot
    // paths and the line reports only that it was drawn; the geometry
    // belongs to the autoload transcript, not here.
    let boot_frame = match multiboot.framebuffer() {
        Some(info) => match unsafe { devices::framebuffer::init(info, &mut mapper, &mut frame_allocator) } {
            Ok(mut fb) => boot_splash::paint(&mut fb, 0),
            Err(_) => false,
        },
        None => false,
    };
    serial_println!(
        "  boot-screen: brand mark and progress bar painted, {}",
        if boot_frame {
            "the shell replaces them when the display is ready"
        } else {
            "no frame: the loader's framebuffer was not usable (the display driver repeats this as its own refusal)"
        }
    );

    unsafe { memory::heap::init(&mut mapper, &mut frame_allocator) }
        .unwrap_or_else(|e| panic!("heap init failed: {:?}", e));
    serial_println!(
        "  heap: mapped {} pages ({} KiB) at {:#x}, global allocator live",
        memory::heap::HEAP_SIZE_PAGES,
        memory::heap::HEAP_SIZE_BYTES / 1024,
        memory::heap::HEAP_START
    );

    // Real correctness proof, not just "it compiled": allocate on the
    // heap we just mapped -- outside Phase 1's static identity range,
    // see memory/heap.rs -- and verify the result. If dynamic paging
    // or the allocator were subtly broken, this either panics/faults
    // here or produces the wrong sum, not a silent lie in a log line.
    let v: Vec<u32> = (1..=100).collect();
    let sum: u32 = v.iter().sum();
    assert_eq!(sum, 5050, "heap-backed Vec<u32> sum mismatch -- Phase 2 memory management is broken");
    serial_println!(
        "  heap self-test: Vec<u32> of {} elements allocated and summed correctly ({})",
        v.len(),
        sum
    );
    drop(v);

    serial_println!("  frames allocated so far: {}", frame_allocator.frames_allocated());
    // boot screen checkpoint 1: the heap is live.
    unsafe { boot_splash::step(200); }

    // TLB invalidation on unmap (IMPLEMENTATION_STATUS.md gap closure):
    // map -> unmap (`invlpg`) -> remap the same virtual address, and
    // confirm the remap reads back the new frame's bytes. NPS-001
    // territory (generic paging), so it runs here in Phase 2 rather
    // than in the pre-normative demo chain.
    let tlb_ok = memory::tlb_demo::run(&mut mapper, &mut frame_allocator);
    assert!(tlb_ok, "TLB-invalidation-on-unmap self-test failed");

    advance(BootPhase::MemoryInit);

    // ---- Interrupt controller: PIC remap + timer IRQ ----
    pic::init();
    advance(BootPhase::InterruptControllerInit);
    serial_println!("  pic: remapped (IRQ0-7 -> 0x20-0x27, IRQ8-15 -> 0x28-0x2F), timer unmasked");

    // Program the RTC's periodic interrupt and unmask it (IRQ8) plus
    // the master-side cascade line (IRQ2) its signal needs to reach the
    // CPU. The handler was already installed by `idt::init` above, so
    // there is no window where IRQ8 could fire with nothing to handle
    // it -- the same ordering the timer uses.
    unsafe { rtc::init() };
    pic::unmask(rtc::IRQ_CASCADE);
    pic::unmask(rtc::IRQ_RTC);
    serial_println!("  rtc: periodic interrupt armed at 1024 Hz, IRQ8 + cascade IRQ2 unmasked");

    // Third real hardware IRQ line: the PS/2 keyboard controller
    // (IRQ1, master PIC). Its vector-0x21 handler was already installed
    // by `idt::init`; `keyboard::init` enables the controller's IRQ1 and
    // `pic::unmask` opens the line. No cascade is involved (IRQ1 is on
    // the master PIC directly).
    unsafe { keyboard::init() };
    pic::unmask(keyboard::IRQ_KEYBOARD);
    serial_println!("  keyboard: 8042 keyboard interrupt (IRQ1, master PIC) enabled and unmasked");

    x86_64::instructions::interrupts::enable(); // first `sti` anywhere in this kernel
    serial_println!("  interrupts: enabled (sti)");
    // boot screen checkpoint 2: interrupts are live, so the bar's label has
    // a clock to measure from.
    unsafe { boot_splash::step(400); }

    // Real correctness proof, not just "the PIC calls didn't fault":
    // busy-wait until the timer handler has actually incremented the
    // tick counter some meaningful number of times. If remapping were
    // wrong, or the handler weren't wired to the vector the PIC
    // actually uses, or EOI weren't sent (masking all further timer
    // interrupts after the first), this either hangs here forever or
    // never gets past a tick count of 1 -- not a silent false pass.
    const TARGET_TICKS: u64 = 20;
    // The spin budget one hardware self-test may spend before it reports
    // the proof as missing: >2 s on a real core (100M pause iterations
    // measured at ~0.1 s), never reached by a machine whose line answers.
    // A boot must never sit in a wait with only a bar on screen. Measured
    // at ~0.1 s per 100M `pause` iterations on this tree's host, so 400M is
    // a few seconds at worst; 2e9 held the bar at 40% for minutes on real
    // cores, which read as a stopped boot.
    const SELFTEST_SPINS: u32 = 400_000_000;
    // Bounded, because this wait had no bound at all: a machine whose PIT
    // never reaches the handler sat here forever with a bar on screen and
    // nothing to say about it. A machine whose line answers leaves the loop
    // on its first few ticks.
    let mut timer_spins = 0u32;
    let mut shown_ticks = 0u64;
    while idt::timer_ticks() < TARGET_TICKS && timer_spins < SELFTEST_SPINS {
        core::hint::spin_loop();
        timer_spins += 1;
        // Paint the sub-step as the ticks arrive, so the bar moves during the
        // wait instead of holding 40% for the whole budget.
        if timer_spins % 65_536 == 0 {
            let ticks = idt::timer_ticks().min(TARGET_TICKS);
            if ticks != shown_ticks {
                shown_ticks = ticks;
                unsafe { boot_splash::step(400 + (30 * ticks / TARGET_TICKS) as u32); }
            }
        }
    }
    serial_println!(
        "  timer self-test: {} real hardware timer interrupts observed and handled",
        idt::timer_ticks()
    );
    if idt::timer_ticks() < TARGET_TICKS {
        unsafe { boot_splash::note(boot_splash::Note::NoTimerIrq) };
    }
    // boot screen checkpoint 2.1: the timer line answered (or did not).
    unsafe { boot_splash::step(430); }

    // Second real IRQ line: same evidence standard as the timer -- wait
    // until the RTC periodic handler has actually fired several times.
    // If the RTC weren't programmed correctly, or IRQ8/IRQ2 weren't
    // unmasked, or the handler didn't read register C (leaving the RTC's
    // line asserted, so it never fires again), this either hangs here
    // forever or never gets past a count of 1 -- not a silent false pass.
    // Exercises the slave-PIC cascade path the timer never touches.
    // Measured as a *delta*: the RTC started ticking as soon as it was
    // armed, so a bare absolute count would not prove interrupts are
    // arriving now, only that they arrived at some point. Waiting for
    // N more after a snapshot does.
    let rtc_before = rtc::ticks();
    const TARGET_RTC_TICKS: u64 = 4;
    // Bounded for the same reason as the timer, and this is the wait the
    // real machine is most likely to lose: firmware that owns the RTC can
    // leave the periodic-interrupt enable with no line behind it.
    let mut rtc_spins = 0u32;
    let mut shown_rtc = 0u64;
    // Bounded by the PIT, which just proved it ticks: a machine whose RTC line
    // is dead leaves this wait after about two timer ticks (~110 ms) instead of
    // spinning at 43% for a minute with nothing on screen to say why.
    let pit_deadline = idt::timer_ticks() + 2;
    while rtc::ticks() < rtc_before + TARGET_RTC_TICKS
        && idt::timer_ticks() < pit_deadline
        && rtc_spins < SELFTEST_SPINS
    {
        core::hint::spin_loop();
        rtc_spins += 1;
        let got = (rtc::ticks() - rtc_before).min(TARGET_RTC_TICKS);
        if got != shown_rtc {
            shown_rtc = got;
            unsafe { boot_splash::step(430 + (30 * got / TARGET_RTC_TICKS) as u32); }
        }
    }
    serial_println!("  rtc self-test: {} additional RTC periodic interrupts observed and handled after a snapshot ({} total; IRQ8, via the slave-PIC cascade)",
        rtc::ticks() - rtc_before,
        rtc::ticks()
    );
    if rtc::ticks() < rtc_before + TARGET_RTC_TICKS {
        unsafe { boot_splash::note(boot_splash::Note::NoRtcIrq) };
    }
    // boot screen checkpoint 2.2: the slave-PIC cascade answered (or did not).
    unsafe { boot_splash::step(460); }

    // ---- RTC wall-clock time registers (the 2026-10-11 increment) ----
    let rtc_time_ok = rtc::self_test_time_registers();
    if !rtc_time_ok {
        // A firmware that owns the CMOS can leave the wall clock unreadable.
        // That is a fact about this machine, not a reason to stop a boot that
        // is otherwise healthy, so it is reported on the screen and in the
        // transcript and the bring-up continues.
        unsafe { boot_splash::note(boot_splash::Note::RtcUnreadable) };
    }
    // boot screen checkpoint 2.3: the wall-clock registers were read (or not).
    unsafe { boot_splash::step(520); }

    // Third real IRQ line, same evidence standard as the timer and RTC:
    // drive the 8042 to inject a known scancode into its own output
    // buffer (command 0xD2), which raises IRQ1 exactly as a real
    // keystroke would, then wait for the handler to read it back. No
    // human input and no QEMU monitor scripting, so this genuinely
    // proves the keyboard line works in an automated run. The wait is
    // bounded: a controller that never raises the interrupt is a
    // reportable failure, not an infinite hang.
    const KEYBOARD_TEST_SCANCODE: u8 = 0x1E; // 'a' make code
    let keyboard_before = keyboard::scancodes_received();
    unsafe { keyboard::inject(KEYBOARD_TEST_SCANCODE) };
    let mut spins = 0u32;
    while keyboard::scancodes_received() == keyboard_before && spins < 50_000_000 {
        core::hint::spin_loop();
        spins += 1;
    }
    let keyboard_received = keyboard::scancodes_received() - keyboard_before;
    let keyboard_last = keyboard::last_scancode();
    let keyboard_ok = keyboard_received >= 1 && keyboard_last == KEYBOARD_TEST_SCANCODE;
    serial_println!(
        "  keyboard self-test: injected scancode {:#x} via the 8042 output-buffer command (0xD2), {} interrupt(s) handled, handler read back {:#x} -- {}",
        KEYBOARD_TEST_SCANCODE,
        keyboard_received,
        keyboard_last,
        if keyboard_ok { "OK" } else { "FAILED" }
    );
    if !keyboard_ok {
        // The 0xD2 injection is a controller command many real machines do
        // not answer (an EC owns the 8042 and swallows it). The line above
        // says so; the boot continues, because a machine without this proof
        // can still have a working keyboard.
        unsafe { boot_splash::note(boot_splash::Note::NoKeyboardIrq) };
    }
    // boot screen checkpoint 2.4: the keyboard line was proved (or not).
    unsafe { boot_splash::step(560); }

    // Fourth/fifth real IRQ lines: the IDE channels (IRQ14 primary,
    // IRQ15 secondary, both slave PIC -- the cascade line IRQ2 is
    // already unmasked above). Device-dependent by nature, so this
    // probes first and only proves a line when a device is actually
    // present; with none it reports that honestly and leaves the lines
    // masked rather than pretending. The wait is bounded, so a device
    // that never answers is a reportable failure, not a hang.
    match ata::detect() {
        Some(channel) => {
            unsafe { ata::enable_interrupts(channel) };
            pic::unmask(ata::irq_for(channel));
            let (ata_command, ata_status, ata_interrupts, ata_ok) =
                unsafe { ata::identify(channel) };
            serial_println!(
                "  ata self-test: {} channel master detected, IDENTIFY ({:#x}) completed with status {:#x} after {} interrupt(s) on IRQ{} -- {}",
                if channel == 0 { "primary" } else { "secondary" },
                ata_command,
                ata_status,
                ata_interrupts,
                ata::irq_for(channel),
                if ata_ok { "OK, data-ready" } else { "FAILED (error or no data)" }
            );
            if !(ata_ok && ata_interrupts >= 1) {
                // A device that answers the probe but not the IDENTIFY is a
                // machine fact, reported on the screen rather than a panic.
                unsafe { boot_splash::note(boot_splash::Note::AtaFailed) };
            }
            // Name the BOOT device's media and whether the capability over
            // it is writable. The live disc boots from ATAPI (read-only);
            // a machine started from an ATA volume says so here, and the
            // disk-boot gate greps this line.
            let (media, writable) = if ata::is_atapi(channel) {
                ("ATAPI", "read-only")
            } else {
                ("ATA", "writable")
            };
            serial_println!(
                "  boot block device: {} master, {} media ({}), boot probe {}",
                if channel == 0 { "primary" } else { "secondary" },
                media,
                writable,
                if ata_ok { "OK" } else { "FAILED" }
            );
        }
        None => {
            serial_println!("  ata: no IDE device on either channel -- IRQ14/IRQ15 handlers installed but left masked (nothing to prove)");
        }
    }
    // boot screen checkpoint 3: the storage probe is behind us.
    unsafe { boot_splash::step(600); }

    // ---- device modes + driver autoload ---------------------------------
    // The machine decides which drivers bind and which of the four form
    // factors the session presents. Both decisions are printed WITH their
    // source, so a boot log answers "why did this machine come up as a
    // phone?" instead of leaving it to guesswork. The autoload transcript
    // names unbound hardware too -- a controller found and not driven is
    // a limit that must be visible, not silent.
    let cmdline = multiboot.cmdline();
    let hardware = devices::probe(&multiboot);
    let mut devices = devices::autoload(hardware, &mut mapper, &mut frame_allocator);
    // boot screen checkpoint 4: every driver that this machine has is bound.
    if let Some(fb) = devices.framebuffer.as_mut() {
        boot_splash::paint(fb, 800);
    }
    let (mode, mode_source, mode_problem) = device_mode::select(&devices.hardware, cmdline);
    if let Some(problem) = mode_problem {
        serial_println!(
            "  device-mode: {} -- falling back to {} (display class)",
            problem,
            mode.as_str()
        );
    }
    match devices.framebuffer.as_mut() {
        Some(fb) => {
            // `nyrqis.lock=1` boots to the shell's lock screen instead of its
            // home screen. It is a boot entry rather than a key because no
            // input reaches the shell yet: the screen can be shown and verified,
            // and the gesture hint on it is the part still waiting on a session.
            let lock_screen = cmdline.windows(b"nyrqis.lock=1".len())
                .any(|w| w == b"nyrqis.lock=1");
            // Last checkpoint: the bar is full at the instant the shell
            // takes the screen, so "done" is the shell's first frame.
            boot_splash::paint(fb, boot_splash::FULL);
            let rendered = if lock_screen {
                device_mode::render_locked(mode, fb)
            } else {
                device_mode::render(mode, fb)
            };
            devices.display_verified = Some(rendered.probes_ok);
            let l = rendered.layout;
            serial_println!(
                "  device-mode: {} (source: {}) on {}x{} -- status {}px, appbar {}px, columns {}, content <= {}px, touch >= {}px",
                mode.as_str(), mode_source, fb.width, fb.height,
                l.status, l.appbar, l.columns, l.content_w, l.touch_min
            );
            if let Some(s) = rendered.shell {
                serial_println!(
                    "  device-mode: shell rendered -- pane {}x{} at ({},{}), size class {:?}, {} column(s), {} row(s), {} quick-setting tile(s), surface hash {:#010x}, read-back {}",
                    s.pane.2, s.pane.3, s.pane.0, s.pane.1,
                    s.class, s.cols, s.rows, s.tiles, s.hash,
                    if s.verified { "verified" } else { "MISMATCH" }
                );
            }
            serial_println!(
                "  device-mode: chrome drawn, content checksum {:#010x}, read-back {}",
                rendered.checksum,
                if rendered.probes_ok { "verified" } else { "MISMATCH" }
            );
            assert!(
                rendered.probes_ok,
                "device-mode render self-test failed: the framebuffer did not read back the pixels drawn"
            );
        }
        None => serial_println!(
            "  device-mode: {} (source: {}) -- no framebuffer bound, geometry reported but not rendered",
            mode.as_str(),
            mode_source
        ),
    }

    // ---- platform personas: one kernel, five identities ----------------
    // The device mode above is the FORM FACTOR. This is the platform
    // IDENTITY the session presents on it: Nyrqis's own look, or the
    // Android / Windows / macOS / console posture. The firmware decides
    // by default (ACPI OEM ID, PCI vendor, display class), an explicit
    // `nyrqis.persona=` wins, and keys 1..5 move between identities at
    // runtime -- each switch repaints and re-verifies, so "the switch
    // works" is a measured fact rather than a menu entry.
    let (platform, platform_source, platform_problem) =
        platform_mode::select(&devices.hardware, acpi_info.as_ref(), cmdline, mode);
    if let Some(problem) = platform_problem {
        serial_println!(
            "  platform: {} -- falling back to {} ({})",
            problem,
            platform.as_str(),
            platform_source
        );
    }
    // A locked screen shows no session, so there is no identity to badge on it:
    // the lock screen is Tide's, not a persona's, and painting one over it would
    // replace the very pixels the lock gate reads back.
    let lock_screen = cmdline.windows(b"nyrqis.lock=1".len())
        .any(|w| w == b"nyrqis.lock=1");
    let persona_ok = match devices.framebuffer.as_mut() {
        Some(_) if lock_screen => {
            serial_println!(
                "  platform: {} (source: {}) -- locked screen: identity not painted, the lock screen is the session's face",
                platform.as_str(),
                platform_source
            );
            true
        }
        Some(fb) => {
            let skin = platform_mode::apply(platform, mode, fb);
            serial_println!(
                "  platform: {} (source: {}) -- bar {}px, accent #{:06x}, surface hash {:#010x}, read-back {}",
                skin.platform.as_str(),
                platform_source,
                skin.bar,
                skin.platform.palette().accent & 0xff_ffff,
                skin.hash,
                if skin.verified { "verified" } else { "MISMATCH" }
            );
            // The cycle proof re-renders every identity and restores the
            // selected one, so it runs where a full render proof belongs
            // (the qemu_test gate or an explicit request) -- and BEFORE
            // the driver report below, so a gate that screenshots on the
            // render line is not racing a listen window.
            let selftest = cfg!(feature = "qemu_test")
                || platform_mode::selftest_requested(cmdline);
            let cycle_ok = if selftest {
                platform_mode::cycle_self_test(fb, mode, platform)
            } else {
                true
            };
            // The gate screenshots as soon as the device-mode line appears, and the
            // identity repaints the screen after it -- so the FINAL frame is
            // announced here, by name. The earlier "chrome drawn" line still
            // reports that render's own checksum and read-back.
            serial_println!(
                "  screen: settled -- {} with identity {}, final frame on the display",
                mode.as_str(),
                platform.as_str()
            );
            skin.verified && cycle_ok
        }
        None => {
            serial_println!(
                "  platform: {} (source: {}) -- no framebuffer bound, identity reported but not rendered",
                platform.as_str(),
                platform_source
            );
            true
        }
    };
    assert!(
        persona_ok,
        "platform persona self-test failed: a skin did not read back, or a runtime switch re-rendered the wrong identity"
    );
    // Display ownership starts with NOBODY. The boot session renders
    // through the framebuffer it owns; it does not take a ring-3 claim on
    // it, because a claim present at boot would silently refuse every
    // session that follows. Asserted, not assumed.
    assert!(
        display::owner() == display::NO_OWNER,
        "display ownership was already claimed at boot: the boot session must not hold a ring-3 claim"
    );

    // The aux driver's own proof (decoder arithmetic, packet assembler,
    // stray-ID handling) runs on every boot; whether a mouse answered on
    // IRQ12 is a per-machine fact already carried by the bind row.
    // The `0x84` gfx/input surface: the answers this kernel can actually
    // give (pointer state, display mode) and a named refusal for every
    // call it cannot. See `crate::service84` for what that is not.
    let service_ok = service84::self_test();
    assert!(
        service_ok,
        "service-0x84 self-test failed: a served call returned the wrong value, or an unported call was not refused"
    );

    let aux_selftest_ok = ps2_aux::self_test();
    assert!(
        aux_selftest_ok,
        "ps2-aux self-test failed: the mouse packet decoder or assembler is wrong"
    );
    devices::report(&devices);

    // ---- runtime identity switch (keys 1..5) ----------------------------
    // After the transcript, for the same reason the pointer session is:
    // a one-second listen window must not sit between a gate's trigger
    // line and the facts it reads. Each key press repaints the device
    // chrome, applies the identity and re-verifies it.
    if let Some(fb) = devices.framebuffer.as_mut() {
        let hotkey_ok = platform_mode::hotkey_session(fb, mode);
        assert!(
            hotkey_ok,
            "platform persona hotkey switch failed: a keypress re-rendered the wrong identity"
        );
    }

    // ---- the pointer: hardware motion -> a drawn, verified pixel --------
    // Deliberately AFTER the transcript above: the session's two-second
    // listen window must not sit between a gate's trigger line (the
    // render) and the facts it reads (the autoload report). The first
    // version ran it inside the render and `device_mode_test.sh` -- which
    // screenshots the moment it sees the render line -- raced the report
    // and failed on a log that was merely late.
    if let Some(fb) = devices.framebuffer.as_mut() {
        let pointer_ok = cursor::boot_session(fb);
        assert!(
            pointer_ok,
            "cursor self-test failed: a known motion packet did not move the pointer to the expected pixels"
        );

        // ---- the pointer: armed HERE, served by the timer tick -----------
        // Not a loop, and deliberately not at the end of this function.
        // A loop here would either hold the CPU (skipping every proof
        // below) or start after them (leaving the shell deaf for minutes).
        // `cursor::service` runs from IRQ0 instead, one report per tick, so
        // the 0x84 gate, the scheduler proofs and the ring-3 chain all run
        // normally while the pointer answers a hand.
        if usb_hid::pointer_kind() != 0 {
            cursor::arm();
        }
    }

    // ---- ring-3 proof of the 0x84 gate (opt-in boot mode) ----------------
    // Every other check of this surface runs in ring 0. This one loads a
    // real user program that calls `int 0x84`, so the privilege transition
    // and the round trip through user memory are measured rather than
    // assumed. It never returns: the verdict is read off the console, like
    // the kernel's other ring-3 proofs, and a normal boot is untouched.
    if svc84_proof::requested(cmdline) {
        serial_println!("  service-0x84 proof: nyrqis.proof=svc84 requested");
        unsafe { svc84_proof::run(&mut frame_allocator) }
    }

    // ---- the general region window -------------------------------------
    // A requested region (a display surface among them) needs a mapping
    // source, and until now only the proof boot installed one. This installs
    // the general half over the boot's own allocator, so a session that
    // serves a display on an ORDINARY boot can hand a client a surface it
    // draws into, mirrored into the server's registered address space. The
    // proof boot overwrites these hooks a few lines above when it is
    // requested; nothing here touches that path.
    let region_window_ok = unsafe {
        experimental::region_window::install(&mut frame_allocator as *mut _)
    };
    // The slot table's own rules, exercised before anything can ask: every
    // slot taken once, an exhausted table refused, released slots reused
    // lowest-first. A window that is released must not cost a boot a slot
    // for the rest of its life.
    let slot_ok = experimental::region_window::slot_self_test();
    serial_println!(
        "  region window: general surface mappings installed = {} (windows at {:#x}, {} slots, stride {:#x}, slot table self-test = {}, issued {}, live {})",
        region_window_ok,
        experimental::region_window::WINDOW_BASE,
        experimental::region_window::SLOTS,
        experimental::region_window::WINDOW_STRIDE,
        slot_ok,
        experimental::region_window::windows_issued(),
        experimental::region_window::windows_in_use()
    );
    assert!(
        region_window_ok,
        "the general region window failed to install: a surface request would have no mapping source"
    );
    assert!(
        slot_ok,
        "the region window slot table failed its self-test: a released surface window would not be reusable"
    );

    advance(BootPhase::Ready);
    serial_println!("nyrqis kernel: phase 1+2+3-prep complete, boot phase = {} (Ready)", boot_phase::current());

    // ---- experimental: cooperative scheduler proof of concept ----
    // NPS-002 was ACCEPTED 2026-10-11 (AG row I1) -- see
    // crate::experimental's doc comment; the enforcement increment
    // below (the §5 lifecycle state machine) implements against the
    // accepted text. Real correctness proof, same standard as everything above: two
    // tasks each increment their own counter and print once per
    // activation, then yield; kernel_main (task 0) drives exactly
    // TARGET_ROUNDS round trips through the whole task set. With
    // strict round-robin over 3 tasks (main, A, B), N calls from main
    // correspond to exactly N full rounds, so both counters must equal
    // TARGET_ROUNDS afterward -- any scheduling bug (wrong next-task
    // index, corrupted saved register state, wrong stack layout) shows
    // up as a wrong count or a hang/fault, not a silent false pass.
    experimental::scheduler::init();
    experimental::scheduler::spawn(experimental_task_a, &mut mapper, &mut frame_allocator);
    experimental::scheduler::spawn(experimental_task_b, &mut mapper, &mut frame_allocator);
    experimental::scheduler::spawn(experimental_terminating_task, &mut mapper, &mut frame_allocator);
    experimental::scheduler::spawn(experimental_task_c, &mut mapper, &mut frame_allocator);
    experimental::scheduler::spawn(experimental_task_d, &mut mapper, &mut frame_allocator);
    experimental::scheduler::spawn(experimental_task_e, &mut mapper, &mut frame_allocator);
    serial_println!(
        "  experimental scheduler: {} tasks registered (lifecycle-enforcing, NPS-002 §5)",
        experimental::scheduler::task_count()
    );
    experimental::ipc::init(experimental::scheduler::task_count());
    experimental::caps::init(experimental::scheduler::task_count());
    serial_println!("  experimental ipc: {} mailboxes + {} capability tables initialized (arbiter-checked, NPS-003 §5.4)", experimental::scheduler::task_count(), experimental::scheduler::task_count());
    // The capability machine's clause proof: every ported NPS-003 §4/§5
    // behavior, positive AND negative, on its own self-built
    // multi-holder system (see caps::run for why the multi-holder
    // clauses are kernel-proven even before ring-3 sessions exist).
    assert!(
        experimental::caps::run(),
        "experimental caps: capability semantics do not hold"
    );
    // The raw input ring's clause proof (the release's queue clauses,
    // positive AND negative): from here the PS/2 IRQs push through this
    // ring and the 0x84 gate's INPUT_POLL row drains it under the Input
    // capability kind's authority-first check.
    assert!(
        experimental::input::run(),
        "experimental input: raw-ring semantics do not hold"
    );

    // 7 tasks = main + A + B + J + C + D + E. Round-robin is strict, so
    // exactly TARGET_ROUNDS yields from main give A and B TARGET_ROUNDS
    // runs each, and J -- which terminates on its first activation --
    // runs EXACTLY ONCE and then is skipped forever (a dispatcher that
    // picked terminated tasks would give J more runs and the asserts
    // below would fire). C, D and E exercise the blocking receive: C
    // parks (BLOCKED tasks are also skipped, which is the point -- a
    // parked receiver consumes ZERO dispatches) and is driven by D's
    // kick and sends; it and E race for the race send; both terminate
    // within the first 5 rounds.
    const TARGET_ROUNDS: u32 = 6;
    for _ in 0..TARGET_ROUNDS {
        experimental::scheduler::yield_task();
    }
    let a_runs = TASK_A_RUNS.load(Ordering::Relaxed);
    let b_runs = TASK_B_RUNS.load(Ordering::Relaxed);
    assert_eq!(a_runs, TARGET_ROUNDS, "task A ran the wrong number of times -- scheduler is broken");
    assert_eq!(b_runs, TARGET_ROUNDS, "task B ran the wrong number of times -- scheduler is broken");
    assert_eq!(TASK_J_RUNS.load(Ordering::Relaxed), 1, "terminal task J ran the wrong number of times (must be exactly 1 -- a terminated task must never be re-dispatched)");
    assert_eq!(
        experimental::scheduler::state_of(TASK_J_ID),
        Some(experimental::scheduler::LifecycleState::Terminated),
        "task J's final lifecycle state must be TERMINATED (NPS-002 §5.6)"
    );
    serial_println!("  experimental scheduler termination proof: task J walked RUNNING -> TERMINATING -> TERMINATED and was never re-dispatched (ran exactly 1 time) -- OK");
    serial_println!(
        "  experimental scheduler self-test: {} round trips completed, task A ran {} times, task B ran {} times",
        TARGET_ROUNDS, a_runs, b_runs
    );

    let ipc_received = IPC_RECEIVED.load(Ordering::Relaxed);
    let ipc_mismatches = IPC_MISMATCHES.load(Ordering::Relaxed);
    assert_eq!(ipc_received, TARGET_ROUNDS, "task B didn't receive the expected number of IPC messages -- mailbox delivery is broken");
    assert_eq!(ipc_mismatches, 0, "task B received a message with the wrong sender/seq -- mailbox ordering or content is corrupted");
    serial_println!(
        "  experimental ipc self-test: {} messages sent task A -> task B and received correctly, 0 mismatches",
        ipc_received
    );

    // ---- experimental: NPS-002 §5 lifecycle negative controls ----
    // Accepted-spec enforcement, proven every boot: four illegal
    // lifecycle transitions deliberately attempted, each must be
    // refused with state unchanged and the rejection counter ticked.
    // The positive half is the A/B demo above itself -- its counters
    // can't reach their asserted values unless every dispatch/yield
    // animated legally through set_state.
    let lifecycle_ok = experimental::scheduler::self_test_illegal_refusals();
    assert!(lifecycle_ok, "a deliberately illegal NPS-002 §5 lifecycle transition was not refused, or a legal one was wrongly blocked");

    // 2026-10-11 increment: termination states verified structurally
    // (live tasks alive, TERMINATED unreachable from pre-dispatch
    // states). The live walk-through itself runs in the ring3 chain:
    // `experimental::terminated_task` uses terminate_current() there
    // so the §5.5/§5.6 edges are exercised on a real dispatch.
    let term_ok = experimental::scheduler::self_test_terminated_consistency();
    let session_ok = experimental::scheduler::self_test_session_contract();
    assert!(term_ok, "NPS-002 §5.5/§5.6 termination-state consistency self-test failed");
    assert!(
        session_ok,
        "experimental scheduler session contract self-test failed: the gate session's record/withdraw mechanics are wrong"
    );

    // ---- experimental: NPS-003 §5.4/§4.3 arbiter + revocation controls ----
    // Accepted-spec enforcement, proven every boot against a scratch
    // mailbox: a forged sender refused (NotRunningTask), a revoked
    // sender's future sends refused (Revoked), a message queued
    // before revocation still receivable (the forward-looking rule),
    // and re-revocation a no-op. Honest send (the positive control)
    // queues normally.
    let arbiter_ok = experimental::ipc::self_test_arbiter_and_revocation();
    assert!(arbiter_ok, "the NPS-003 arbiter/revocation contract self-test failed");

    // ---- experimental: NPS-003 §3 blocking receive (park + wake) ----
    // Proven on real spawns during the rounds above: task C parked on
    // an empty endpoint with a one-wake budget and was driven through
    // BOTH halves of the contract by task D -- one empty `wake_waiters`
    // kick (the budget unit that must end in the typed
    // ReceiveTimedOut) and two real SENDs: the RACE send (which woke
    // C AND E parked on the same endpoint -- E won, C's wake was empty
    // and it re-parked for budget, exactly one receiver per send) and
    // the real DELIVERY send (which woke C's re-park and delivered).
    assert!(
        BLOCKED_TIMEOUT_OK.load(Ordering::Relaxed),
        "blocking receive's empty-wake budget did not end in the typed ReceiveTimedOut (NPS-003 §3)"
    );
    assert!(
        TASK_D_SENT.load(Ordering::Relaxed) && TASK_D_SENT_DELIVERY.load(Ordering::Relaxed),
        "the blocking-receive demo's sender did not deliver both its messages (race + delivery)"
    );
    assert!(
        BLOCKED_RACE_WON_E.load(Ordering::Relaxed),
        "task E did not consume the race send from the parked pair (one send must wake N receivers, EXACTLY one delivering)"
    );
    assert!(
        BLOCKED_DELIVERED.load(Ordering::Relaxed),
        "blocking receive was not woken by the delivery send -- the no-lost-wake contract (park registration + wake-on-send) is broken"
    );
    serial_println!("  experimental ipc blocking-receive proof: task C parked, got 1 empty wake -> ReceiveTimedOut (typed, never an indefinite block); the delivery send then woke BOTH parked receivers, exactly one (E) consumed the message, C re-parked and was delivered by D's own next send -- OK");

    // ---- the 0x84 gate's blocking receive, parked on a real task ----
    // Every other gate caller in this tree is task 0 (the boot context,
    // never a home) or the ring3-scheduler POC's own machine, so the
    // gate's PARK path needs a caller the scheduler can actually park:
    // this one. It proves the arm's decision AND the machine behind it
    // at the gate's own boundary, with the wake arriving from a send.
    let gate_park_ok = experimental_gate_park_proof(&mut mapper, &mut frame_allocator);
    assert!(
        gate_park_ok,
        "the 0x84 gate's blocking receive did not park-and-wake a session-backed task"
    );

    // ---- the 0x84 gate's BLOCKING CALL, across two sessions ----
    // A caller parks until its server answers, and the two ends are
    // different holders: the call crosses tables in both directions
    // (request through the caller's copied SEND capability, answer
    // through the reply capability the drain installed on the server).
    let call_ok = experimental_call_proof(&mut mapper, &mut frame_allocator);
    assert!(
        call_ok,
        "the 0x84 gate's blocking call did not park a caller and deliver a cross-session answer"
    );

    // (The shared-object loader proofs run inside the ring-3 demo
    // CHAIN: pie_demo's trap hands to elf_dyn_demo (in-object
    // symbol resolution), whose trap hands to elf_dyn_cross_demo
    // (cross-object symbol resolution via the registry), whose own
    // trap hands to pe_demo -- the same one-way chain structure
    // every other ring-3 demo in this file participates in.)

    // ---- experimental: isolated tasks under the ordinary scheduler ----
    // NOT NPS-002/NPS-003 conformance -- see crate::experimental's doc
    // comment. Extends the round-robin above from 3 tasks to 5: C and
    // D each get their own private address space (via
    // scheduler::spawn_with_cr3) while main/A/B continue sharing the
    // original one, all switching correctly together. Proves CR3
    // switching is correct under *repeated* back-and-forth (tens of
    // switches), not just the one-shot A->B->A sequence the isolation
    // demo below performs.
    let isolated_ok = experimental::isolated_tasks::run(&mut frame_allocator);
    assert!(isolated_ok, "isolated-task CR3 switching under repeated scheduling produced a corruption");

    // Structural proof that the ring-0 scheduler's task stacks are now
    // guarded too -- the same shared `memory::kernel_stack` region the
    // ring-3 RSP0 stacks use. Covers tasks A, B, C, and D; task 0 (this
    // code) runs on the kernel's own boot stack and has no such stack.
    let guarded_ok = experimental::scheduler::verify_guarded_stacks(&mapper);
    assert!(guarded_ok, "a scheduler task's kernel stack is missing its guard page");

    // ---- experimental: DEX (Android) format parsing proof ----
    // NOT NPS-002/NPS-003 conformance -- see crate::experimental's doc
    // comment. The first real Phase 6 capability, same category as
    // pe_demo was for Phase 5: parses a real, checksum-correct DEX
    // file's container format (not bytecode execution -- see
    // experimental::dex's module doc for that honest scope boundary).
    // Needs no address space or ring-3 transition -- pure data
    // validation, so both positive and negative checks run here as
    // ordinary, permanent, every-boot code.
    let dex_ok = experimental::dex_demo::run();
    assert!(dex_ok, "DEX parsing proof failed -- either the valid file didn't parse, or a corrupted one wasn't rejected");

    // ---- experimental: APK + Dalvik execution proof ----
    // NOT an Android runtime. Opens the real ZIP/APK fixture, inflates its
    // DEFLATE entries with CRC-32 verification, parses the compiled manifest,
    // and executes the DEX inside (plus the third-party d8 fixture) through
    // the Dalvik core. Negative controls expect typed refusals on every boot.
    let apk_ok = experimental::apk_demo::run();
    assert!(apk_ok, "APK/Dalvik proof failed -- see the apk-demo line above for the failing leg");

    // ---- experimental: address-space teardown proof ----
    // NOT NPS-002/NPS-003 conformance -- see crate::experimental's doc
    // comment. Every other demo mem::forgets its address spaces --
    // this proves the alternative actually works: build, use, destroy,
    // and confirm the freed physical frames genuinely come back for
    // reuse via the frame allocator's new free-list backing (see
    // memory::frame_allocator), not just that destroy() ran without
    // panicking.
    let teardown_ok = experimental::teardown_demo::run(&mut frame_allocator);
    assert!(teardown_ok, "address-space teardown did not fully reclaim its frames, or the reclaimed frame wasn't reused");

    // ---- experimental: real ring-3 task scheduling ----
    // NOT NPS-002/NPS-003 conformance -- see crate::experimental's doc
    // comment. The integration point flagged at the end of both
    // isolation_demo (ring-3 execution, hand-orchestrated) and
    // isolated_tasks (scheduler-integrated address spaces, ring-0
    // only): real ring-3 tasks suspended and resumed via a
    // hand-written full-GPR-save trap handler -- three tasks through
    // 21 cooperative yield traps, then (the finale's second phase)
    // two non-yielding tasks round-robined purely by the timer, IRQ0
    // preemption. This is kernel_main's last direct action; the rest
    // of the demo chain (ring3_scheduler's finale and preemption
    // phase -> pie -> elf-dyn -> cross -> PE/isolation demos ->
    // guard_demo's exit) handles final reporting and halt/exit from
    // here.
    // The pointer's own tally, printed after every proof above and before
    // the ring-3 chain: motion counted here was applied WHILE those proofs
    // ran, which is the fact a loop-for-the-pointer would have destroyed.
    let (pointer_moves, pointer_at, pointer_drawn) = cursor::stats();
    serial_println!(
        "  pointer: {} motion packet(s) applied over {} timer tick(s) since the session was armed, pointer at ({},{}), arrow {}",
        pointer_moves,
        cursor::service_runs(),
        pointer_at.0,
        pointer_at.1,
        if pointer_drawn { "drawn" } else { "hidden after a quiet second" }
    );

    unsafe { experimental::ring3_scheduler::start(frame_allocator) }
    // unreachable: start() is `-> !`.
}    static TASK_A_RUNS: AtomicU32 = AtomicU32::new(0);
static TASK_B_RUNS: AtomicU32 = AtomicU32::new(0);
static TASK_J_RUNS: AtomicU32 = AtomicU32::new(0);
static IPC_RECEIVED: AtomicU32 = AtomicU32::new(0);
static IPC_MISMATCHES: AtomicU32 = AtomicU32::new(0);

/// Task ids are assigned by `scheduler::spawn` in registration order:
/// 0 is always the caller of `scheduler::init()` (kernel_main itself),
/// so the first spawned task (A) is 1 and the second (B) is 2. Named
/// here rather than left as magic numbers at each call site.
const TASK_A_ID: usize = 1;
const TASK_B_ID: usize = 2;
const TASK_J_ID: usize = 3;
const TASK_C_ID: usize = 4;
const TASK_D_ID: usize = 5;
// Task E is the trio's id 6 (spawn order): its parked registration needs
// no named constant -- its ONE leg loads nothing position-sensitive.

// ---- the blocking-receive (NPS-003 §3) demo's C/D/E trio ----
// Endpoints reuse the per-task mailbox indices (task_count is 7, so
// indices 0..=6 all exist): C parks on its own mailbox for the timeout
// leg, and C AND E both park on D's for the delivery/race leg.
const BLOCKED_TIMEOUT_EP: usize = TASK_C_ID;
const BLOCKED_DELIVERY_EP: usize = TASK_D_ID;
const BLOCKED_RACE_SEQ: u32 = 76;
const BLOCKED_DELIVERY_SEQ: u32 = 77;

static BLOCKED_TIMEOUT_OK: AtomicBool = AtomicBool::new(false);
static BLOCKED_DELIVERED: AtomicBool = AtomicBool::new(false);
static BLOCKED_RACE_WON_E: AtomicBool = AtomicBool::new(false);
static TASK_D_KICKED: AtomicBool = AtomicBool::new(false);
static TASK_D_SENT: AtomicBool = AtomicBool::new(false);
static TASK_D_SENT_DELIVERY: AtomicBool = AtomicBool::new(false);

// ---- the GATE's blocking receive, parked on a real house task ----
// The 0x46 blocking dial parks only for a caller whose session names a
// schedulable task (`scheduler::session_is_schedulable`). The ring-3
// proof's caller is task 0 (the boot context -- never a home), so the
// park path needs a caller that HAS one: this task. Its session is
// minted above the ring3-scheduler POC's base (100) so the id spaces
// stay disjoint, and the endpoint is task J's mailbox index -- J
// terminated on its first activation, so nothing else ever reads it.
const GATE_PARK_SESSION: usize = 200;
const GATE_PARK_EP: usize = TASK_J_ID;
const GATE_PARK_SEQ: u32 = 91;
static GATE_PARK_RESULT: AtomicI64 = AtomicI64::new(i64::MIN);
static GATE_PARK_DONE: AtomicBool = AtomicBool::new(false);
static GATE_PARK_PARKED: AtomicBool = AtomicBool::new(false);

/// Task C: the blocking receive's receiver. Leg 1 parks on an empty
/// endpoint with a ONE-wake budget -- its only wake is an empty
/// `wake_waiters` kick, which must exhaust the budget and fail with
/// the typed `ReceiveTimedOut` (never re-park forever). Leg 2 parks
/// on another empty endpoint and must be woken BY A SEND (the message
/// arrives only after the park), then it terminates so it is never
/// dispatched again.
extern "C" fn experimental_task_c() -> ! {
    match experimental::ipc::receive(BLOCKED_TIMEOUT_EP, Some(1)) {
        Err(experimental::ipc::IpcError::ReceiveTimedOut) => {
            BLOCKED_TIMEOUT_OK.store(true, Ordering::Relaxed);
            serial_println!("    [experimental task C] blocking receive leg 1: parked empty, 1 empty wake, budget exhausted -> ReceiveTimedOut -- OK");
        }
        other => serial_println!("    [experimental task C] blocking receive leg 1: UNEXPECTED result {:?}", other),
    }
    match experimental::ipc::receive(BLOCKED_DELIVERY_EP, Some(4)) {
        Ok(msg) if msg.sender == TASK_D_ID && msg.seq == BLOCKED_DELIVERY_SEQ => {
            BLOCKED_DELIVERED.store(true, Ordering::Relaxed);
            serial_println!(
                "    [experimental task C] blocking receive leg 2: woken BY A SEND ({{sender: {}, seq: {}}}) -- OK",
                msg.sender, msg.seq
            );
        }
        other => serial_println!("    [experimental task C] blocking receive leg 2: UNEXPECTED result {:?}", other),
    }
    serial_println!("    [experimental task C] terminating per NPS-002 §5.5/§5.6 (both blocking-receive legs exercised)");
    experimental::scheduler::terminate_current()
}

/// Task D: the blocking receive's kicker/sender. Its THREE actions are
/// gated on the scheduler state (strict round-robin visits C's slot
/// before D's and E's every round, so each gate decides
/// deterministically):
/// activation 1 kicks C's parked timeout leg ONCE (that empty wake is
/// exactly the budget unit leg 1 spends);
/// the next activation wakes BOTH parked delivery-leg receivers (C
/// and E: `wake_waiters` returns 2) and SENDS the RACE message in the
/// same window -- one send wakes N parked receivers, and exactly one
/// of them can consume it;
/// the next then re-parks-C-aware: it kicks C (E is gone by now) and
/// SENDs the real DELIVERY -- the wake C receives is attached to a
/// real arrival, the no-lost-wake half of the contract. Terminates.
extern "C" fn experimental_task_d() -> ! {
    loop {
        if !TASK_D_KICKED.load(Ordering::Relaxed) {
            if experimental::ipc::wake_waiters(BLOCKED_TIMEOUT_EP) == 1 {
                TASK_D_KICKED.store(true, Ordering::Relaxed);
                serial_println!("    [experimental task D] kicked C's parked timeout leg once (the empty wake its budget spends)");
            }
            experimental::scheduler::yield_task();
            continue;
        }
        if !TASK_D_SENT.load(Ordering::Relaxed) {
            if experimental::ipc::wake_waiters(BLOCKED_DELIVERY_EP) >= 1 {
                let sent = experimental::ipc::send(
                    BLOCKED_DELIVERY_EP,
                    experimental::ipc::IpcMessage::new(TASK_D_ID, BLOCKED_RACE_SEQ),
                );
                TASK_D_SENT.store(matches!(sent, Ok(())), Ordering::Relaxed);
                serial_println!("    [experimental task D] woke BOTH parked delivery-leg receivers and sent the race message in the same window");
            }
            experimental::scheduler::yield_task();
            continue;
        }
        if !TASK_D_SENT_DELIVERY.load(Ordering::Relaxed) {
            if experimental::ipc::wake_waiters(BLOCKED_DELIVERY_EP) == 1 {
                let sent = experimental::ipc::send(
                    BLOCKED_DELIVERY_EP,
                    experimental::ipc::IpcMessage::new(TASK_D_ID, BLOCKED_DELIVERY_SEQ),
                );
                TASK_D_SENT_DELIVERY.store(matches!(sent, Ok(())), Ordering::Relaxed);
                serial_println!("    [experimental task D] woke C's re-parked delivery leg and sent the real delivery in the same window");
            }
            experimental::scheduler::yield_task();
            continue;
        }
        serial_println!("    [experimental task D] terminating per NPS-002 §5.5/§5.6 (kick + race + delivery all sent)");
        experimental::scheduler::terminate_current()
    }
}

/// Task E: the blocking receive's RELAY winner. It parks on the SAME
/// delivery endpoint as C's leg 2 from its FIRST activation -- before
/// C ever parks there -- so when D's race send wakes the N=2 parked
/// receivers, E is the one whose slot follows D's: it probes the queue
/// FIRST and consumes the race message (that is the point -- N woken,
/// exactly one delivered). C, whose slot runs BEFORE D's, re-probes
/// after E has emptied the queue, finds it empty, and stays parked for
/// the real delivery. E terminates after recording its win.
extern "C" fn experimental_task_e() -> ! {
    match experimental::ipc::receive(BLOCKED_DELIVERY_EP, Some(2)) {
        Ok(msg) if msg.sender == TASK_D_ID && msg.seq == BLOCKED_RACE_SEQ => {
            BLOCKED_RACE_WON_E.store(true, Ordering::Relaxed);
            serial_println!(
                "    [experimental task E] wakes raced against C: consumed the race message ({{sender: {}, seq: {}}}) -- OK (one send, N woken, exactly one delivered)",
                msg.sender, msg.seq
            );
        }
        other => serial_println!("    [experimental task E] UNEXPECTED result {:?}", other),
    }
    serial_println!("    [experimental task E] terminating per NPS-002 §5.5/§5.6");
    experimental::scheduler::terminate_current()
}

extern "C" fn experimental_terminating_task() -> ! {
    // First activation: prove it ran (print once), then walk the
    // NPS-002 §5.5/§5.6 termination edges live via
    // scheduler::terminate_current() -- RUNNING → TERMINATING →
    // TERMINATED, then dispatch away. A second activation of this
    // function is impossible (a TERMINATED task is never picked by
    // `pick_next_ready`), so TASK_J_RUNS can end at exactly 1 and must
    // never increment again -- asserted by kernel_main after the round
    // trips. If the dispatcher DID pick a terminated task, we'd
    // re-enter here and the count assertion would fail loudly.
    TASK_J_RUNS.fetch_add(1, Ordering::Relaxed);
    serial_println!("    [experimental task J] activation 1: terminating per NPS-002 §5.5/§5.6 (RUNNING -> TERMINATING -> TERMINATED, then dispatch away)");
    // terminate_current is `-> !`; calling it as this function's TAIL
    // (no semicolon) carries that divergence into the signature, so
    // no re-dispatch tripwire is even representable after it. The
    // count assertion after the round-trip in kernel_main (TASK_J_RUNS
    // stays 1) is what actually proves the dispatcher invariant at
    // runtime.
    experimental::scheduler::terminate_current()
}

extern "C" fn experimental_task_a() -> ! {
    loop {
        let seq = TASK_A_RUNS.fetch_add(1, Ordering::Relaxed) + 1;
        let msg = experimental::ipc::IpcMessage::new(TASK_A_ID, seq);
        match experimental::ipc::send(TASK_B_ID, msg) {
            Ok(()) => serial_println!("    [experimental task A] activation {}: sent IPC message to task B", seq),
            Err(e) => serial_println!("    [experimental task A] activation {}: IPC SEND FAILED: {:?}", seq, e),
        }
        experimental::scheduler::yield_task();
    }
}

extern "C" fn experimental_task_b() -> ! {
    loop {
        let run = TASK_B_RUNS.fetch_add(1, Ordering::Relaxed) + 1;
        match experimental::ipc::try_receive(TASK_B_ID) {
            Some(msg) => {
                if msg.sender == TASK_A_ID && msg.seq == run {
                    IPC_RECEIVED.fetch_add(1, Ordering::Relaxed);
                    serial_println!(
                        "    [experimental task B] activation {}: received IPC message {{sender: {}, seq: {}}} -- OK",
                        run, msg.sender, msg.seq
                    );
                } else {
                    IPC_MISMATCHES.fetch_add(1, Ordering::Relaxed);
                    serial_println!(
                        "    [experimental task B] activation {}: received UNEXPECTED message {{sender: {}, seq: {}}}",
                        run, msg.sender, msg.seq
                    );
                }
            }
            None => {
                IPC_MISMATCHES.fetch_add(1, Ordering::Relaxed);
                serial_println!("    [experimental task B] activation {}: no message available (unexpected)", run);
            }
        }
        experimental::scheduler::yield_task();
    }
}

/// The blocking CALL's proof: a caller in ONE session calls an endpoint
/// owned by ANOTHER session and parks mid-call; the server, running as its
/// own house task under its own session, drains the request on its own
/// table, answers through the one-shot reply capability, and the caller
/// resumes with the answer in its buffer. Nothing here shares a table with
/// anything else, which is the point -- the rejected earlier shape was a
/// self-call that crossed no boundary at all.
const CALL_PROOF_SERVER_SESSION: usize = 201;
const CALL_PROOF_CALLER_SESSION: usize = 202;
const CALL_PROOF_REQUEST: &[u8; 8] = b"pingme!!";
const CALL_PROOF_ANSWER: &[u8; 8] = b"pongback";
static CALL_PROOF_HANDLE: core::sync::atomic::AtomicU32 = core::sync::atomic::AtomicU32::new(u32::MAX);
static CALL_PROOF_RESULT: AtomicI64 = AtomicI64::new(i64::MIN);
static CALL_PROOF_ANSWER_SEEN: core::sync::atomic::AtomicU64 = core::sync::atomic::AtomicU64::new(0);
static CALL_PROOF_SERVER_SAW: AtomicI64 = AtomicI64::new(i64::MIN);
static CALL_PROOF_SERVER_REPLY: AtomicI64 = AtomicI64::new(i64::MIN);
static CALL_PROOF_CALLER_DONE: AtomicBool = AtomicBool::new(false);
static CALL_PROOF_SERVER_DONE: AtomicBool = AtomicBool::new(false);
/// The caller's task id, so the SERVER can observe the park from outside:
/// the orchestrator cannot, because by the time task 0 regains control the
/// caller has already been answered and has terminated. The server drains
/// at a moment when the caller is necessarily off-CPU (the caller only
/// leaves it inside `block_current`), so its reading IS the park's proof.
static CALL_PROOF_CALLER_TASK: core::sync::atomic::AtomicUsize =
    core::sync::atomic::AtomicUsize::new(usize::MAX);
static CALL_PROOF_PARKED_SEEN: AtomicI64 = AtomicI64::new(-1);

/// The caller: attaches its own session, then makes the BLOCKING call.
/// The park happens INSIDE the gate's arm, so the `dispatch` below does
/// not return until the server answers.
extern "C" fn experimental_call_proof_caller() -> ! {
    let me = experimental::scheduler::current_task();
    experimental::scheduler::attach_session_for(CALL_PROOF_CALLER_SESSION, me);
    let handle = CALL_PROOF_HANDLE.load(Ordering::Relaxed);
    let mut request = [0u8; 64];
    request[..8].copy_from_slice(CALL_PROOF_REQUEST);
    let mut answer = [0u8; 64];
    serial_println!(
        "  service-0x84 call proof: caller task {} (session {}) calls handle {} of ANOTHER session's endpoint and parks",
        me, CALL_PROOF_CALLER_SESSION, handle
    );
    let r = service84::dispatch(
        service84::CALL_CAP_CALL,
        handle as u64,
        request.as_ptr() as u64,
        8,
        answer.as_mut_ptr() as u64,
        64,
        0,
    );
    CALL_PROOF_RESULT.store(r, Ordering::Relaxed);
    let mut seen = [0u8; 8];
    seen.copy_from_slice(&answer[..8]);
    CALL_PROOF_ANSWER_SEEN.store(u64::from_le_bytes(seen), Ordering::Relaxed);
    CALL_PROOF_CALLER_DONE.store(true, Ordering::Relaxed);
    let _ = experimental::scheduler::withdraw_session();
    serial_println!(
        "  service-0x84 call proof: the caller WOKE with {} bytes and the server's answer in its buffer -- OK",
        r
    );
    experimental::scheduler::terminate_current()
}

/// The server: attaches the OTHER session, drains the request on its own
/// table (retrying while the queue is still bare -- the caller's park and
/// this receive are racing by construction), then answers once through the
/// reply capability the drain installed.
extern "C" fn experimental_call_proof_server() -> ! {
    let me = experimental::scheduler::current_task();
    experimental::scheduler::attach_session_for(CALL_PROOF_SERVER_SESSION, me);
    let mut buf = [0u8; 64];
    let mut xfer: u64 = u64::MAX;
    let mut packed = service84::ENODATA;
    for _ in 0..64 {
        packed = service84::dispatch(
            service84::CALL_CAP_RECV,
            0, // the session's own endpoint 0
            buf.as_mut_ptr() as u64,
            64,
            u64::MAX,
            (&mut xfer) as *mut u64 as u64,
            0,
        );
        if packed != service84::ENODATA {
            break;
        }
        experimental::scheduler::yield_task();
    }
    CALL_PROOF_SERVER_SAW.store(packed, Ordering::Relaxed);
    // The park, observed by a task that is NOT the caller. Reading it here
    // (immediately after the drain, before the answer) is the one moment
    // the caller is provably mid-call rather than not-yet-started: it left
    // the CPU inside the gate's own `block_current`.
    let caller_task = CALL_PROOF_CALLER_TASK.load(Ordering::Relaxed);
    let parked_now = matches!(
        experimental::scheduler::state_of(caller_task),
        Some(experimental::scheduler::LifecycleState::Blocked)
    );
    CALL_PROOF_PARKED_SEEN.store(if parked_now { 1 } else { 0 }, Ordering::Relaxed);
    let mut answer = [0u8; 64];
    answer[..8].copy_from_slice(CALL_PROOF_ANSWER);
    let replied = service84::dispatch(
        service84::CALL_CAP_REPLY,
        xfer,
        answer.as_ptr() as u64,
        8,
        u64::MAX,
        0,
        0,
    );
    CALL_PROOF_SERVER_REPLY.store(replied, Ordering::Relaxed);
    CALL_PROOF_SERVER_DONE.store(true, Ordering::Relaxed);
    let _ = experimental::scheduler::withdraw_session();
    serial_println!(
        "  service-0x84 call proof: server task {} (session {}) drained the request (reply handle {}) and answered it (ack {})",
        me, CALL_PROOF_SERVER_SESSION, xfer, replied
    );
    experimental::scheduler::terminate_current()
}

/// Spawns both, waits for the caller's BLOCKED edge, lets the server run,
/// and judges the answer the caller resumed with. Bounded waits
/// throughout: a park that never happens, a wake that never arrives or an
/// answer that never lands is a NAMED failure, never a boot hang.
fn experimental_call_proof(
    mapper: &mut x86_64::structures::paging::OffsetPageTable<'static>,
    frame_allocator: &mut BumpFrameAllocator,
) -> bool {
    let handle = experimental::caps::prepare_call_proof(CALL_PROOF_SERVER_SESSION, CALL_PROOF_CALLER_SESSION);
    CALL_PROOF_HANDLE.store(handle, Ordering::Relaxed);
    serial_println!(
        "  service-0x84 call proof: two sessions equipped -- {} owns endpoint 0, {} holds handle {} for it (distinct tables)",
        CALL_PROOF_SERVER_SESSION, CALL_PROOF_CALLER_SESSION, handle
    );
    let caller = experimental::scheduler::spawn(experimental_call_proof_caller, mapper, frame_allocator);
    CALL_PROOF_CALLER_TASK.store(caller, Ordering::Relaxed);
    let server = experimental::scheduler::spawn(experimental_call_proof_server, mapper, frame_allocator);
    serial_println!(
        "  service-0x84 call proof: spawned caller task {} and server task {}",
        caller, server
    );
    let mut done = false;
    for _ in 0..128 {
        experimental::scheduler::yield_task();
        if CALL_PROOF_CALLER_DONE.load(Ordering::Relaxed) && CALL_PROOF_SERVER_DONE.load(Ordering::Relaxed) {
            done = true;
            break;
        }
    }
    // The park as the SERVER saw it, not as task 0 might race to see it.
    let parked = CALL_PROOF_PARKED_SEEN.load(Ordering::Relaxed) == 1;
    if !done || !parked {
        serial_println!(
            "  service-0x84 call proof: FAILED -- the caller never parked (server saw {}) or the exchange never finished (done {})",
            CALL_PROOF_PARKED_SEEN.load(Ordering::Relaxed),
            done
        );
        return false;
    }
    let result = CALL_PROOF_RESULT.load(Ordering::Relaxed);
    let seen = CALL_PROOF_ANSWER_SEEN.load(Ordering::Relaxed);
    let server_saw = CALL_PROOF_SERVER_SAW.load(Ordering::Relaxed);
    let reply_ack = CALL_PROOF_SERVER_REPLY.load(Ordering::Relaxed);
    // The server's drain packs (sender << 32) | len, and the sender is the
    // CALLER's session -- the two tables meeting is exactly this value.
    let want_server = ((CALL_PROOF_CALLER_SESSION as i64) << 32) | 8;
    let want_answer = u64::from_le_bytes(*CALL_PROOF_ANSWER);
    let ok = parked
        && done
        && result == 8
        && seen == want_answer
        && server_saw == want_server
        && reply_ack == 0;
    serial_println!(
        "  service-0x84 call proof self-test: the caller parked (state {}), the OTHER session's task drained the call (recv {:#x} , want {:#x}) and answered once (ack {}), and the caller resumed with {} bytes reading {:#x} (want {:#x}) -- {}",
        if parked { "BLOCKED" } else { "UNPARKED" },
        server_saw as u64,
        want_server as u64,
        reply_ack,
        result,
        seen,
        want_answer,
        if ok { "OK" } else { "FAILED" }
    );
    ok
}

/// Halts the CPU in a loop rather than spinning it hot -- `hlt` puts
/// the core to sleep until the next interrupt, which matters even in
/// a single-core kernel because it's what a real idle task will
/// eventually do too; this is that behavior's first appearance, not a
/// throwaway.
/// The gate's PARKED caller: a real house task whose session names
/// ITSELF as the schedulable home, calling the 0x46 blocking dial on an
/// EMPTY endpoint. Before the home relation existed this call was
/// refused `EAGAIN` (nothing to park); now the task's own TCB takes the
/// RUNNING -> BLOCKED edge inside the trap and the resume returns into
/// the same arm with the message task 0 sent. The answer is stored for
/// the orchestrator to judge, then the task withdraws its session and
/// terminates so the dispatcher never picks it again.
extern "C" fn experimental_gate_park_task() -> ! {
    let me = experimental::scheduler::current_task();
    experimental::scheduler::attach_session_for(GATE_PARK_SESSION, me);
    serial_println!(
        "  service-0x84 gate park: task {} attached session {} with HOME = this task; calling 0x46 blocking on the EMPTY endpoint {} (budget 1)",
        me, GATE_PARK_SESSION, GATE_PARK_EP
    );
    // The gate's OWN arm decides here: empty queue, blocking dial, a
    // caller with a home -> park.
    let answer = service84::dispatch(
        service84::CALL_IPC_RECV,
        GATE_PARK_EP as u64,
        1, // the empty-wake budget
        0,
        1, // a_xfer == 1: the release's blocking dial
        0,
        0, // cpl 0: a kernel task, so the proof statics stay untouched
    );
    GATE_PARK_RESULT.store(answer, Ordering::Relaxed);
    GATE_PARK_DONE.store(true, Ordering::Relaxed);
    let withdrawn = experimental::scheduler::withdraw_session();
    assert_eq!(
        withdrawn,
        Some(GATE_PARK_SESSION),
        "the parked task's session must be withdrawn by the same task that attached it"
    );
    serial_println!(
        "  service-0x84 gate park: the parked task woke (its session home withdrawn) and carries the message the sender queued -- OK"
    );
    experimental::scheduler::terminate_current()
}

/// Drives the gate-park proof: spawn the task, wait for its BLOCKED edge
/// (the park is the machine's state, not a print), send the message that
/// must wake it, and judge the answer the gate handed back. A bounded
/// wait on every leg: a park that never happens or a wake that never
/// arrives is a NAMED failure, never a boot hang.
fn experimental_gate_park_proof(
    mapper: &mut x86_64::structures::paging::OffsetPageTable<'static>,
    frame_allocator: &mut BumpFrameAllocator,
) -> bool {
    let task = experimental::scheduler::spawn(experimental_gate_park_task, mapper, frame_allocator);
    serial_println!(
        "  service-0x84 gate park: spawned task {} to call the blocking dial from a caller that HAS a schedulable session home",
        task
    );
    let mut parked = false;
    for _ in 0..64 {
        experimental::scheduler::yield_task();
        if experimental::scheduler::state_of(task) == Some(experimental::scheduler::LifecycleState::Blocked) {
            parked = true;
            break;
        }
    }
    GATE_PARK_PARKED.store(parked, Ordering::Relaxed);
    if !parked {
        serial_println!(
            "  service-0x84 gate park: FAILED -- task {} never reached the BLOCKED edge (the arm refused instead of parking)",
            task
        );
        return false;
    }
    // Task 0 is the sender (and so the message's declared sender: the
    // arbiter compares against `session_identity()`, which is the
    // running task when no session is attached).
    let sent = experimental::ipc::send(
        GATE_PARK_EP,
        experimental::ipc::IpcMessage::new(0, GATE_PARK_SEQ),
    );
    let mut done = false;
    for _ in 0..64 {
        experimental::scheduler::yield_task();
        if GATE_PARK_DONE.load(Ordering::Relaxed) {
            done = true;
            break;
        }
    }
    let want = GATE_PARK_SEQ as i64; // (sender 0 << 32) | seq
    let got = GATE_PARK_RESULT.load(Ordering::Relaxed);
    let ok = sent.is_ok() && done && got == want;
    serial_println!(
        "  service-0x84 gate park self-test: the 0x46 blocking dial PARKED a session-backed task (state {}), the next ipc::send woke it, and the gate answered the queued message ({:#x} , want {:#x} , done {}) -- {}",
        if parked { "BLOCKED" } else { "UNPARKED" },
        got as u64,
        want as u64,
        done,
        if ok { "OK" } else { "FAILED" }
    );
    ok
}

/// The selfcheck's size-gated mutant (feature `mutant_ram_above_window`):
/// end the guest here, and end it NOW. Loading an empty IDT makes the next
/// fault undeliverable (#GP, then #DF, then a triple fault), and every QEMU
/// invocation in tools/check_live_iso.sh passes -no-reboot -- so the guest
/// exits instead of sitting in a handler's `hlt` loop, which a gate that
/// polls the transcript would have to wait out. The MUTANT line above is
/// written to the file-backed console before this runs.
#[cfg(feature = "mutant_ram_above_window")]
fn mutant_fault() -> ! {
    let empty_idtr = [0u8; 10];
    unsafe {
        core::arch::asm!(
            "lidt [{}]",
            in(reg) empty_idtr.as_ptr(),
            options(readonly, nostack, preserves_flags)
        );
        core::arch::asm!("ud2", options(noreturn));
    }
}

pub fn hlt_loop() -> ! {
    loop {
        x86_64::instructions::hlt();
    }
}

#[panic_handler]
fn panic(info: &PanicInfo) -> ! {
    serial_println!("KERNEL PANIC: {}", info);
    hlt_loop();
}
