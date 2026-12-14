//! USB HID pointer drivers: UHCI (USB 1.1) and xHCI (USB 3), ported from
//! release 1-71's `experimental/usb.rs` and `experimental/xhci.rs`.
//!
//! Both controllers do the same job here: find one HID pointer on a root
//! port, configure it, and poll its interrupt-IN endpoint for a report.
//! A BOOT MOUSE report (buttons, dx, dy, wheel) and an ABSOLUTE TABLET
//! report (buttons, x u16, y u16) are turned into the three-byte PS/2
//! stream that `crate::ps2_aux` already decodes, so the cursor path above
//! this module does not know or care which bus the pointer is on.
//!
//! Scope, stated plainly: one device on a root port, no hubs, no
//! hot-plug, no interrupts, no legacy-BIOS handoff, no Bluetooth. The
//! report is reaped by `poll`, which the pointer session calls in its
//! loop. DMA memory is this module's own .bss (physical = virtual); the
//! xHCI register block is mapped by `map_mmio` before `init` runs.

use core::ptr::{read_volatile as rv, write_volatile as wv};
use core::sync::atomic::{AtomicBool, Ordering};

use x86_64::instructions::port::Port;
use x86_64::structures::paging::{Mapper, OffsetPageTable, Page, PageTableFlags, PhysFrame, Size4KiB};
use x86_64::{PhysAddr, VirtAddr};

use crate::devices::pci;
use crate::memory::frame_allocator::BumpFrameAllocator;

/// What `init` found: 0 = nothing, 1 = a boot mouse, 2 = an absolute tablet.
static mut KIND: u8 = 0;

pub fn pointer_kind() -> u8 {
    unsafe { KIND }
}

/// Reports what the driver bound, for the autoload transcript.
pub fn name() -> &'static str {
    match pointer_kind() {
        1 => "boot mouse",
        2 => "absolute tablet",
        _ => "none",
    }
}

pub fn delay_ms(ms: u32) {
    let mut p: Port<u8> = Port::new(0x80);
    for _ in 0..ms * 1000 {
        unsafe { p.write(0) };
    }
}

/// Turns one report into the PS/2 byte stream `ps2_aux` decodes.
fn pkt(b: u8, dx: i32, dy_up: i32) {
    let (dx, dy) = (dx.clamp(-127, 127), dy_up.clamp(-127, 127));
    let st = 0x08 | (b & 7) | (((dx < 0) as u8) << 4) | (((dy < 0) as u8) << 5);
    for x in [st, dx as u8, dy as u8] {
        crate::ps2_aux::feed(x);
    }
}

/// One HID report (boot mouse: buttons, dx, dy; tablet: buttons, x u16,
/// y u16). A tablet becomes the relative moves that bring the pointer to
/// the reported place. Shared by the UHCI and xHCI drivers.
unsafe fn deliver(r: *const u8, tablet: bool) {
    let b = *r & 7;
    if !tablet {
        pkt(b, *r.add(1) as i8 as i32, -(*r.add(2) as i8 as i32));
    } else {
        let x = (*r.add(1) as u32 | ((*r.add(2) as u32) << 8)) as i32;
        let y = (*r.add(3) as u32 | ((*r.add(4) as u32) << 8)) as i32;
        let (tx, ty) = ((x * 1023 + 16383) / 32767, (y * 767 + 16383) / 32767);
        let mut guard = 0;
        while (CX, CY) != (tx, ty) && guard < 16 {
            let dx = (tx - CX).clamp(-127, 127);
            let dy = (ty - CY).clamp(-127, 127);
            pkt(b, dx, -dy);
            CX += dx;
            CY += dy;
            guard += 1;
        }
        if b != BTN || !SEEN {
            if (CX, CY) == (tx, ty) {
                pkt(b, 0, 0);
            }
        }
        BTN = b;
        SEEN = true;
    }
}

// ---------------------------------------------------------------- xHCI ----

#[repr(C, align(4096))]
struct Pool([u8; 0x20000]);
static mut POOL: Pool = Pool([0; 0x20000]);
const DCBAA: u64 = 0;
const CMDR: u64 = 0x1000;
const EVTR: u64 = 0x2000;
const ERST: u64 = 0x3000;
const INCTX: u64 = 0x4000;
const OUTCTX: u64 = 0x5000;
const EP0R: u64 = 0x6000;
const INTR: u64 = 0x7000;
const DBUF: u64 = 0x8000;
const RBUF: u64 = 0x8200;
const SPA: u64 = 0x9000;
const SPP: u64 = 0xA000;
const RN: usize = 64;

static mut BASE: u64 = 0;
static mut OP: u64 = 0;
static mut DB: u64 = 0;
static mut RT: u64 = 0;
static mut CS: u64 = 32;
static mut CMD: Ring = Ring { base: 0, idx: 0, pcs: 1 };
static mut EP0: Ring = Ring { base: 0, idx: 0, pcs: 1 };
static mut INT: Ring = Ring { base: 0, idx: 0, pcs: 1 };
static mut EIDX: usize = 0;
static mut ECC: u32 = 1;
static mut SLOT: u32 = 0;
static mut DCI: u32 = 0;
static mut XACTIVE: bool = false;
static mut TABLET: bool = false;
static mut RLEN: u32 = 4;
static mut CX: i32 = 512;
static mut CY: i32 = 384;
static mut BTN: u8 = 0;
static mut SEEN: bool = false;
/// Interrupt-IN transfers handed to the controller and not yet reported
/// complete. A slow caller (one poll per timer tick, or the shell's own
/// loop) must not leave the endpoint with nothing armed, and a completion
/// the controller never reports must not leave it armed forever -- both
/// stall the pointer with every register looking perfectly healthy.
static mut PENDING: u32 = 0;

struct Ring {
    base: u64,
    idx: usize,
    pcs: u32,
}

unsafe fn pool(off: u64) -> u64 {
    core::ptr::addr_of_mut!(POOL) as u64 + off
}
unsafe fn r32(a: u64) -> u32 {
    rv(a as *const u32)
}
unsafe fn w32(a: u64, v: u32) {
    wv(a as *mut u32, v)
}
unsafe fn w64(a: u64, v: u64) {
    w32(a, v as u32);
    w32(a + 4, (v >> 32) as u32);
}

/// Boot-time, before `init`: find the controller and map its register
/// block when it sits above the identity-mapped first GiB.
pub fn map_mmio(mapper: &mut OffsetPageTable<'static>, fa: &mut BumpFrameAllocator) {
    let Some(b) = pci::find_xhci() else { return };
    unsafe { BASE = b };
    if b < 0x4000_0000 {
        return;
    }
    let flags = PageTableFlags::PRESENT
        | PageTableFlags::WRITABLE
        | PageTableFlags::NO_EXECUTE
        | PageTableFlags::NO_CACHE
        | PageTableFlags::WRITE_THROUGH;
    for i in 0..16u64 {
        let phys = PhysFrame::<Size4KiB>::containing_address(PhysAddr::new(b + i * 4096));
        let page = Page::<Size4KiB>::containing_address(VirtAddr::new(b + i * 4096));
        if let Ok(f) = unsafe { mapper.map_to(page, phys, flags, fa) } {
            f.flush();
        }
    }
}

unsafe fn enq(r: &mut Ring, d0: u32, d1: u32, d2: u32, d3: u32) {
    let p = (r.base + 16 * r.idx as u64) as *mut u32;
    wv(p, d0);
    wv(p.add(1), d1);
    wv(p.add(2), d2);
    core::sync::atomic::fence(core::sync::atomic::Ordering::SeqCst);
    wv(p.add(3), d3 | r.pcs);
    r.idx += 1;
    if r.idx == RN - 1 {
        let l = (r.base + 16 * (RN as u64 - 1)) as *mut u32;
        wv(l, r.base as u32);
        wv(l.add(1), (r.base >> 32) as u32);
        wv(l.add(2), 0);
        wv(l.add(3), (6 << 10) | 2 | r.pcs);
        r.idx = 0;
        r.pcs ^= 1;
    }
}

unsafe fn next_event(wait_ms: u32) -> Option<[u32; 4]> {
    for _ in 0..=wait_ms {
        let p = (pool(EVTR) + 16 * EIDX as u64) as *const u32;
        if rv(p.add(3)) & 1 == ECC {
            let ev = [rv(p), rv(p.add(1)), rv(p.add(2)), rv(p.add(3))];
            EIDX += 1;
            if EIDX == RN {
                EIDX = 0;
                ECC ^= 1;
            }
            w64(RT + 0x38, (pool(EVTR) + 16 * EIDX as u64) | 8);
            return Some(ev);
        }
        if wait_ms > 0 {
            delay_ms(1);
        }
    }
    None
}

unsafe fn command(d0: u32, d1: u32, d3: u32) -> Option<(u32, u32)> {
    enq(&mut CMD, d0, d1, 0, d3);
    w32(DB, 0);
    for _ in 0..2000 {
        let Some(ev) = next_event(1) else { continue };
        if (ev[3] >> 10) & 63 == 33 {
            return Some((ev[2] >> 24, ev[3] >> 24));
        }
    }
    None
}

unsafe fn ctx(base: u64, i: u64) -> *mut u32 {
    (base + i * CS) as *mut u32
}

unsafe fn ctrl(req: [u8; 8], len: usize, dir_in: bool) -> bool {
    let d0 = u32::from_le_bytes([req[0], req[1], req[2], req[3]]);
    let d1 = u32::from_le_bytes([req[4], req[5], req[6], req[7]]);
    let trt = if len == 0 {
        0
    } else if dir_in {
        3
    } else {
        2
    };
    enq(&mut EP0, d0, d1, 8, (2 << 10) | (1 << 6) | (trt << 16));
    if len > 0 {
        enq(
            &mut EP0,
            pool(DBUF) as u32,
            (pool(DBUF) >> 32) as u32,
            len as u32,
            (3 << 10) | ((dir_in as u32) << 16),
        );
    }
    enq(
        &mut EP0,
        0,
        0,
        0,
        (4 << 10) | (1 << 5) | ((!(len > 0 && dir_in) as u32) << 16),
    );
    w32(DB + 4 * SLOT as u64, 1);
    for _ in 0..2000 {
        let Some(ev) = next_event(1) else { continue };
        if (ev[3] >> 10) & 63 == 32 {
            let cc = ev[2] >> 24;
            return cc == 1 || cc == 13;
        }
    }
    false
}

unsafe fn zero(a: u64, n: usize) {
    for i in 0..n {
        wv((a + i as u64) as *mut u8, 0);
    }
}

unsafe fn queue_report() {
    PENDING = PENDING.saturating_add(1);
    enq(
        &mut INT,
        pool(RBUF) as u32,
        (pool(RBUF) >> 32) as u32,
        RLEN,
        (1 << 10) | (1 << 5) | (1 << 2),
    );
    w32(DB + 4 * SLOT as u64, DCI);
}

unsafe fn xhci_init() -> u8 {
    if BASE == 0 {
        return 0;
    }
    let cap = BASE;
    let caplen = rv(cap as *const u8) as u64;
    OP = cap + caplen;
    DB = cap + r32(cap + 0x14) as u64;
    RT = cap + r32(cap + 0x18) as u64;
    let hcs1 = r32(cap + 4);
    let hcs2 = r32(cap + 8);
    let hcc1 = r32(cap + 0x10);
    let maxslots = (hcs1 & 255).min(8);
    let maxports = (hcs1 >> 24) as u64;
    CS = if hcc1 & 4 != 0 { 64 } else { 32 };
    // stop, then reset
    w32(OP, r32(OP) & !1);
    for _ in 0..200 {
        if r32(OP + 4) & 1 != 0 {
            break;
        }
        delay_ms(1);
    }
    w32(OP, r32(OP) | 2);
    for _ in 0..500 {
        if r32(OP) & 2 == 0 && r32(OP + 4) & (1 << 11) == 0 {
            break;
        }
        delay_ms(1);
    }
    if r32(OP + 4) & (1 << 11) != 0 {
        crate::serial_println!("  usb: xHCI controller not ready after reset");
        return 0;
    }
    w32(OP + 0x38, maxslots);
    let nsp = (((hcs2 >> 27) & 31) | (((hcs2 >> 21) & 31) << 5)) as u64;
    if nsp > 0 {
        if nsp > 16 {
            crate::serial_println!("  usb: xHCI needs {} scratchpad pages (max 16)", nsp);
            return 0;
        }
        for i in 0..nsp {
            wv((pool(SPA) + 8 * i) as *mut u64, pool(SPP) + 0x1000 * i);
        }
        wv(pool(DCBAA) as *mut u64, pool(SPA));
    }
    w64(OP + 0x30, pool(DCBAA));
    CMD = Ring { base: pool(CMDR), idx: 0, pcs: 1 };
    EP0 = Ring { base: pool(EP0R), idx: 0, pcs: 1 };
    INT = Ring { base: pool(INTR), idx: 0, pcs: 1 };
    w64(OP + 0x18, pool(CMDR) | 1);
    wv(pool(ERST) as *mut u64, pool(EVTR));
    wv((pool(ERST) + 8) as *mut u32, RN as u32);
    w32(RT + 0x28, 1);
    w64(RT + 0x38, pool(EVTR));
    w64(RT + 0x30, pool(ERST));
    EIDX = 0;
    ECC = 1;
    w32(OP, r32(OP) | 1);
    for _ in 0..200 {
        if r32(OP + 4) & 1 == 0 {
            break;
        }
        delay_ms(1);
    }
    delay_ms(20);
    for port in 1..=maxports {
        let po = OP + 0x400 + 0x10 * (port - 1);
        let keep = !((1u32 << 1) | (0x7F << 17) | (1 << 4));
        if r32(po) & 1 == 0 {
            continue;
        }
        w32(po, (r32(po) & keep) | (1 << 4));
        let mut ok = false;
        for _ in 0..200 {
            if r32(po) & (1 << 21) != 0 {
                ok = true;
                break;
            }
            delay_ms(1);
        }
        w32(po, (r32(po) & keep) | (1 << 21) | (1 << 17));
        if !ok || r32(po) & 2 == 0 {
            crate::serial_println!("  usb: xHCI port {} did not enable", port);
            continue;
        }
        let speed = (r32(po) >> 10) & 15;
        let Some((cc, slot)) = command(0, 0, 9 << 10) else {
            crate::serial_println!("  usb: xHCI enable-slot timed out");
            return 0;
        };
        if cc != 1 {
            crate::serial_println!("  usb: xHCI enable-slot code {}", cc);
            continue;
        }
        SLOT = slot;
        zero(pool(OUTCTX), 33 * CS as usize);
        zero(pool(INCTX), 33 * CS as usize);
        wv((pool(DCBAA) + 8 * slot as u64) as *mut u64, pool(OUTCTX));
        let mps: u32 = match speed {
            2 => 8,
            1 | 3 => 64,
            _ => 512,
        };
        wv(ctx(pool(INCTX), 0).add(1), 3);
        wv(ctx(pool(INCTX), 1), (speed << 20) | (1 << 27));
        wv(ctx(pool(INCTX), 1).add(1), (port as u32) << 16);
        wv(ctx(pool(INCTX), 2).add(1), (3 << 1) | (4 << 3) | (mps << 16));
        wv(ctx(pool(INCTX), 2).add(2), (pool(EP0R) as u32) | 1);
        wv(ctx(pool(INCTX), 2).add(3), (pool(EP0R) >> 32) as u32);
        wv(ctx(pool(INCTX), 2).add(4), 8);
        let Some((addr_cc, _)) = command(
            pool(INCTX) as u32,
            (pool(INCTX) >> 32) as u32,
            (11 << 10) | (slot << 24),
        ) else {
            crate::serial_println!("  usb: xHCI address-device timed out");
            return 0;
        };
        if addr_cc != 1 {
            crate::serial_println!("  usb: xHCI address-device code {} (speed {})", addr_cc, speed);
            continue;
        }
        if !ctrl([0x80, 0x06, 0, 2, 0, 0, 9, 0], 9, true) {
            crate::serial_println!("  usb: xHCI config descriptor read failed");
            continue;
        }
        let d = pool(DBUF) as *const u8;
        let tot = (((*d.add(3) as usize) << 8) | *d.add(2) as usize).min(128);
        let cfgv = *d.add(5);
        if !ctrl([0x80, 0x06, 0, 2, 0, 0, tot as u8, 0], tot, true) {
            crate::serial_println!("  usb: xHCI full config descriptor read failed");
            continue;
        }
        let (mut proto, mut ep, mut epmps, mut inhid) = (0u8, 0u8, 0u32, false);
        let mut i = 0usize;
        while i + 2 <= tot && *d.add(i) >= 2 {
            let (l, t) = (*d.add(i) as usize, *d.add(i + 1));
            if t == 4 {
                inhid = *d.add(i + 5) == 3;
                if inhid && ep == 0 {
                    proto = *d.add(i + 7);
                }
            } else if t == 5 && inhid && ep == 0 && *d.add(i + 2) & 0x80 != 0 && *d.add(i + 3) & 3 == 3 {
                ep = *d.add(i + 2) & 15;
                epmps = *d.add(i + 4) as u32 | ((*d.add(i + 5) as u32) << 8);
            }
            i += l;
        }
        if ep == 0 {
            crate::serial_println!("  usb: xHCI port {}: no HID interrupt-IN endpoint", port);
            continue;
        }
        DCI = ep as u32 * 2 + 1;
        TABLET = proto == 0;
        RLEN = if TABLET { 6 } else { 4 };
        if RLEN > (epmps & 0x7FF) {
            RLEN = epmps & 0x7FF;
        }
        zero(pool(INCTX), 33 * CS as usize);
        for k in 0..8 {
            wv(ctx(pool(INCTX), 1).add(k), rv(ctx(pool(OUTCTX), 0).add(k)));
        }
        wv(ctx(pool(INCTX), 0).add(1), 1 | (1 << DCI));
        let s0 = rv(ctx(pool(INCTX), 1));
        wv(ctx(pool(INCTX), 1), (s0 & !(31 << 27)) | (DCI << 27));
        let e = ctx(pool(INCTX), 1 + DCI as u64);
        wv(e, (if speed == 3 { 5u32 } else { 6 }) << 16);
        wv(e.add(1), (3 << 1) | (7 << 3) | ((epmps & 0x7FF) << 16));
        wv(e.add(2), (pool(INTR) as u32) | 1);
        wv(e.add(3), (pool(INTR) >> 32) as u32);
        wv(e.add(4), (epmps & 0x7FF) | ((epmps & 0x7FF) << 16));
        let Some((cfg_cc, _)) = command(
            pool(INCTX) as u32,
            (pool(INCTX) >> 32) as u32,
            (12 << 10) | (slot << 24),
        ) else {
            crate::serial_println!("  usb: xHCI configure-endpoint timed out");
            return 0;
        };
        if cfg_cc != 1 {
            crate::serial_println!("  usb: xHCI configure-endpoint code {}", cfg_cc);
            continue;
        }
        if !ctrl([0x00, 0x09, cfgv, 0, 0, 0, 0, 0], 0, false) {
            crate::serial_println!("  usb: xHCI set-configuration failed");
            continue;
        }
        queue_report();
        XACTIVE = true;
        crate::serial_println!(
            "  usb: xHCI port {} speed {} HID endpoint {} report {} bytes -> {}",
            port,
            speed,
            ep,
            RLEN,
            if TABLET { "absolute tablet" } else { "boot mouse" }
        );
        return if TABLET { 2 } else { 1 };
    }
    0
}

// ---------------------------------------------------------------- UHCI ----

#[repr(C, align(4096))]
struct Frames([u32; 1024]);
#[repr(C, align(16))]
#[derive(Clone, Copy)]
struct Td {
    link: u32,
    cs: u32,
    token: u32,
    buf: u32,
}
#[repr(C, align(16))]
struct Qh {
    head: u32,
    elem: u32,
    pad: [u32; 2],
}
static mut FRAMES: Frames = Frames([1; 1024]);
static mut QH_CTRL: Qh = Qh { head: 1, elem: 1, pad: [0; 2] };
static mut QH_INT: Qh = Qh { head: 1, elem: 1, pad: [0; 2] };
static mut TDS: [Td; 12] = [Td { link: 1, cs: 0, token: 0, buf: 0 }; 12];
static mut INT_TD: Td = Td { link: 1, cs: 0, token: 0, buf: 0 };
#[repr(C, align(16))]
struct Buf([u8; 64]);
static mut DBUF_U: Buf = Buf([0; 64]);
static mut SETUP: Buf = Buf([0; 64]);
static mut RBUF_U: Buf = Buf([0; 64]);
static mut IO: u16 = 0;
static mut LS: bool = false;
static mut ADDR: u32 = 0;
static mut EP: u32 = 1;
static mut UACTIVE: bool = false;
static mut TOGGLE: u32 = 0;

unsafe fn r16(off: u16) -> u16 {
    Port::<u16>::new(IO + off).read()
}
unsafe fn w16(off: u16, v: u16) {
    Port::<u16>::new(IO + off).write(v)
}
unsafe fn w32io(off: u16, v: u32) {
    Port::<u32>::new(IO + off).write(v)
}
unsafe fn wb(off: u16, v: u8) {
    Port::<u8>::new(IO + off).write(v)
}
fn rd(p: *const u32) -> u32 {
    unsafe { core::ptr::read_volatile(p) }
}
fn wr(p: *mut u32, v: u32) {
    unsafe { core::ptr::write_volatile(p, v) }
}

unsafe fn td_set(i: usize, last: bool, pid: u32, toggle: u32, len: u32, buf: u32) {
    let next = if last {
        1
    } else {
        (core::ptr::addr_of!(TDS[i + 1]) as u32) | 4
    };
    let ls = if LS { 1 << 26 } else { 0 };
    wr(core::ptr::addr_of_mut!(TDS[i].link), next);
    wr(core::ptr::addr_of_mut!(TDS[i].buf), buf);
    wr(
        core::ptr::addr_of_mut!(TDS[i].token),
        pid | (ADDR << 8) | (toggle << 19) | ((len.wrapping_sub(1) & 0x7FF) << 21),
    );
    wr(core::ptr::addr_of_mut!(TDS[i].cs), (3 << 27) | ls | (1 << 23));
}

/// One control transfer on device ADDR's default pipe (8-byte packets).
unsafe fn control(req: [u8; 8], len: usize, dir_in: bool) -> bool {
    let sp = core::ptr::addr_of_mut!(SETUP.0) as *mut u8;
    for i in 0..8 {
        *sp.add(i) = req[i];
    }
    let db = core::ptr::addr_of_mut!(DBUF_U.0) as u32;
    let mut n = 0usize;
    td_set(n, false, 0x2D, 0, 8, sp as u32);
    n += 1;
    let mut off = 0usize;
    let mut tog = 1u32;
    while off < len {
        let c = (len - off).min(8);
        td_set(n, false, if dir_in { 0x69 } else { 0xE1 }, tog, c as u32, db + off as u32);
        n += 1;
        off += c;
        tog ^= 1;
    }
    let last_pid = if dir_in && len > 0 { 0xE1 } else { 0x69 };
    td_set(n, true, last_pid, 1, 0, 0);
    wr(
        core::ptr::addr_of_mut!(TDS[n].token),
        (rd(core::ptr::addr_of!(TDS[n].token)) & !(0x7FF << 21)) | (0x7FF << 21),
    );
    wr(core::ptr::addr_of_mut!(QH_CTRL.elem), core::ptr::addr_of!(TDS[0]) as u32);
    let mut spins = 0u32;
    loop {
        if rd(core::ptr::addr_of!(TDS[n].cs)) & (1 << 23) == 0 {
            break;
        }
        let mut bad = false;
        for k in 0..=n {
            let cs = rd(core::ptr::addr_of!(TDS[k].cs));
            if cs & (1 << 23) == 0 && cs & 0x760000 != 0 {
                bad = true;
            }
        }
        if bad {
            wr(core::ptr::addr_of_mut!(QH_CTRL.elem), 1);
            return false;
        }
        spins += 1;
        if spins > 2000 {
            wr(core::ptr::addr_of_mut!(QH_CTRL.elem), 1);
            return false;
        }
        delay_ms(1);
    }
    wr(core::ptr::addr_of_mut!(QH_CTRL.elem), 1);
    for k in 0..=n {
        if rd(core::ptr::addr_of!(TDS[k].cs)) & 0x760000 != 0 {
            return false;
        }
    }
    true
}

unsafe fn port_reset(po: u16) -> bool {
    w16(po, 1 << 9);
    delay_ms(60);
    w16(po, 0);
    delay_ms(10);
    for _ in 0..10 {
        w16(po, (1 << 2) | 0x0A);
        delay_ms(10);
        if r16(po) & 4 != 0 {
            return true;
        }
    }
    false
}

unsafe fn uarm() {
    wr(core::ptr::addr_of_mut!(INT_TD.link), 1);
    wr(core::ptr::addr_of_mut!(INT_TD.buf), core::ptr::addr_of!(RBUF_U) as u32);
    wr(
        core::ptr::addr_of_mut!(INT_TD.token),
        0x69 | (ADDR << 8) | (EP << 15) | (TOGGLE << 19) | ((RLEN - 1) << 21),
    );
    wr(
        core::ptr::addr_of_mut!(INT_TD.cs),
        (3 << 27) | (if LS { 1 << 26 } else { 0 }) | (1 << 23),
    );
    wr(core::ptr::addr_of_mut!(QH_INT.elem), core::ptr::addr_of!(INT_TD) as u32);
}

unsafe fn uhci_init() -> u8 {
    let Some(io) = pci::find_uhci() else { return 0 };
    IO = io;
    w16(0, 4);
    delay_ms(20);
    w16(0, 0);
    w16(0, 2);
    delay_ms(20);
    w16(0, 0);
    for i in 0..1024 {
        FRAMES.0[i] = (core::ptr::addr_of!(QH_CTRL) as u32) | 2;
    }
    wr(core::ptr::addr_of_mut!(QH_CTRL.head), (core::ptr::addr_of!(QH_INT) as u32) | 2);
    wr(core::ptr::addr_of_mut!(QH_CTRL.elem), 1);
    wr(core::ptr::addr_of_mut!(QH_INT.head), 1);
    wr(core::ptr::addr_of_mut!(QH_INT.elem), 1);
    w16(6, 0);
    w32io(8, core::ptr::addr_of!(FRAMES) as u32);
    wb(0x0C, 0x40);
    w16(2, 0x3F);
    w16(4, 0);
    w16(0, 0x81);
    delay_ms(20);
    for po in [0x10u16, 0x12] {
        if r16(po) & 1 == 0 {
            continue;
        }
        LS = r16(po) & 0x100 != 0;
        if !port_reset(po) {
            continue;
        }
        ADDR = 0;
        if !control([0x00, 0x05, 1, 0, 0, 0, 0, 0], 0, false) {
            continue;
        }
        ADDR = 1;
        delay_ms(5);
        if !control([0x80, 0x06, 0, 2, 0, 0, 9, 0], 9, true) {
            continue;
        }
        let tot = (((DBUF_U.0[3] as usize) << 8) | DBUF_U.0[2] as usize).min(64);
        let cfgv = DBUF_U.0[5];
        if !control([0x80, 0x06, 0, 2, 0, 0, tot as u8, 0], tot, true) {
            continue;
        }
        let (mut proto, mut ep, mut mps, mut inhid) = (0u8, 0u8, 0u8, false);
        let mut i = 0usize;
        while i + 2 <= tot && DBUF_U.0[i] >= 2 {
            let (l, t) = (DBUF_U.0[i] as usize, DBUF_U.0[i + 1]);
            if t == 4 {
                inhid = DBUF_U.0[i + 5] == 3;
                if inhid && ep == 0 {
                    proto = DBUF_U.0[i + 7];
                }
            } else if t == 5
                && inhid
                && ep == 0
                && DBUF_U.0[i + 2] & 0x80 != 0
                && DBUF_U.0[i + 3] & 3 == 3
            {
                ep = DBUF_U.0[i + 2] & 15;
                mps = DBUF_U.0[i + 4];
            }
            i += l;
        }
        if ep == 0 {
            continue;
        }
        if !control([0x00, 0x09, cfgv, 0, 0, 0, 0, 0], 0, false) {
            continue;
        }
        TABLET = proto == 0;
        EP = ep as u32;
        RLEN = if TABLET { 6 } else { 4 };
        if RLEN > mps as u32 {
            RLEN = mps as u32;
        }
        TOGGLE = 0;
        uarm();
        UACTIVE = true;
        crate::serial_println!(
            "  usb: UHCI port {} low-speed={} HID endpoint {} report {} bytes -> {}",
            if po == 0x10 { 1 } else { 2 },
            LS as u8,
            ep,
            RLEN,
            if TABLET { "absolute tablet" } else { "boot mouse" }
        );
        return if TABLET { 2 } else { 1 };
    }
    0
}

// ------------------------------------------------------------- interface ----

/// LIVE session: configure the first pointer found, UHCI first (the
/// controller QEMU's default machine and most pre-2012 PCs expose), then
/// xHCI. Returns 0 = nothing bound, 1 = boot mouse, 2 = tablet.
pub fn init() -> u8 {
    unsafe {
        KIND = uhci_init();
        if KIND == 0 {
            KIND = xhci_init();
        }
        KIND
    }
}

/// Called from the pointer loop: reap a finished report (if any), turn it
/// into PS/2 bytes, and queue the next transfer.
/// Non-reentrancy latch. `poll` is called from IRQ0 (the pointer service)
/// AND from the live shell's own loop; a tick landing inside a poll would
/// otherwise enqueue and reap on the same rings at the same time and leave
/// the event-ring indices disagreeing with the controller -- after which
/// no report is ever reaped again, with every register still looking sane.
static IN_POLL: AtomicBool = AtomicBool::new(false);

pub fn poll() {
    if IN_POLL.swap(true, Ordering::AcqRel) {
        return; // a tick landed inside another poll: it will try again.
    }
    poll_inner();
    IN_POLL.store(false, Ordering::Release);
}

fn poll_inner() {
    unsafe {
        if XACTIVE {
            let mut reaped = false;
            while let Some(ev) = next_event(0) {
                if (ev[3] >> 10) & 63 != 32 {
                    continue;
                }
                reaped = true;
                PENDING = PENDING.saturating_sub(1);
                let cc = ev[2] >> 24;
                if cc == 1 || cc == 13 {
                    deliver(pool(RBUF) as *const u8, TABLET);
                }
            }
            // An idle mouse leaves one transfer armed indefinitely: that is
            // normal, not a stall, so nothing here tries to guess at a lost
            // completion. What this DOES guarantee is that a completion which
            // was reaped (or an event of another kind) leaves exactly one
            // report request armed, whichever rate the caller polls at.
            let _ = reaped;
            if PENDING == 0 {
                queue_report();
            }
        }
        if !UACTIVE {
            return;
        }
        let cs = rd(core::ptr::addr_of!(INT_TD.cs));
        if cs & (1 << 23) != 0 {
            return;
        }
        if cs & 0x760000 == 0 {
            deliver(core::ptr::addr_of!(RBUF_U.0) as *const u8, TABLET);
            TOGGLE ^= 1;
        }
        uarm();
    }
}
