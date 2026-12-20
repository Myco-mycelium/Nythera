//! Linear framebuffer driver -- the display *output* path.
//!
//! Ported from release 1-71's `src/experimental/framebuffer.rs` (same
//! project, same `x86_64` mapping conventions) and kept under
//! `devices::` because it is now a driver the autoloader binds, not an
//! experiment the demo chain calls. The change from the release version
//! is ownership: `init` is called once by `devices::autoload` and the
//! resulting handle is owned by whoever was granted it, so the mode
//! renderer and any later shell share one mapping instead of each
//! re-mapping the same physical range (`MapToError::PageAlreadyMapped`
//! on the second attempt was the release's failure mode for that).
//!
//! Scope, unchanged and stated plainly: direct-RGB 32bpp only; a
//! palette or EGA-text mode is reported and refused, never drawn into
//! blind. This is not a GPU command-submission path (no command
//! buffers, no validation fast path, no preemption) -- those remain the
//! open Phase 7 work, and FIND-KERNEL-002 (GPU memory clearing between
//! containers) is untouched by a framebuffer driver.

use core::sync::atomic::{AtomicU32, AtomicU64, Ordering};


use x86_64::structures::paging::{
    Mapper, OffsetPageTable, Page, PageTableFlags, PhysFrame, Size4KiB,
};
use x86_64::{PhysAddr, VirtAddr};

use crate::identity_window::IDENTITY_WINDOW_BYTES;
use crate::memory::frame_allocator::BumpFrameAllocator;
use crate::multiboot::FramebufferInfo;

#[derive(Debug)]
pub enum FbError {
    UnsupportedFormat,
    BadGeometry,
    MapFailed,
}



/// The bound display mode, published for the `0x84` gfx call: `(w << 32) |
/// h` semantics without either field needing a lock. Zero means no
/// framebuffer is bound, which is a different fact from a 0x0 display.
static BOUND_W: AtomicU32 = AtomicU32::new(0);
static BOUND_H: AtomicU32 = AtomicU32::new(0);
/// The bound scan-out mapping, published for the capability gate's
/// FrameBuffer DATA-PLANE rows: the base address the kernel mapped at
/// virtual == physical and its pitch in PIXELS. Zero means no mapping.
static SURFACE_BASE: AtomicU64 = AtomicU64::new(0);
static SURFACE_STRIDE: AtomicU32 = AtomicU32::new(0);
/// The bound mode's pixel width in bits: 24 or 32. Published beside the
/// base/stride so a second handle reads a 24bpp word the same way the
/// boot session's handle does.
static SURFACE_BPP: AtomicU32 = AtomicU32::new(0);
/// The loader's scan-out order, published for the same reason: a second
/// handle onto the bound surface must write the same channel order the
/// boot session's handle does.
static SURFACE_RGB_FIRST: AtomicU32 = AtomicU32::new(0);

pub fn bound_mode() -> Option<(u32, u32)> {
    let w = BOUND_W.load(Ordering::Relaxed);
    let h = BOUND_H.load(Ordering::Relaxed);
    if w == 0 || h == 0 {
        None
    } else {
        Some((w, h))
    }
}

/// A second handle onto the BOUND surface, for kernel code that must
/// draw without owning the boot session's handle. The `0x84` identity
/// row is exactly that case: a ring-3 caller asks the kernel to switch
/// the session identity, and the gate has no `&mut Framebuffer` of its
/// own. The handle shares the one mapping and the one scan-out order.
///
/// # Safety
/// The caller must not hold another `&mut Framebuffer` over the surface
/// at the same time. In this kernel that is true by construction: the
/// gate is entered from a trap, while the boot session's handle is not
/// borrowed across the trap.
pub unsafe fn from_bound() -> Option<Framebuffer> {
    let (w, h) = bound_mode()?;
    let base = SURFACE_BASE.load(Ordering::Relaxed);
    let stride = SURFACE_STRIDE.load(Ordering::Relaxed);
    let bytes_pp = (SURFACE_BPP.load(Ordering::Relaxed) / 8) as usize;
    if base == 0 || stride == 0 || bytes_pp < 3 {
        return None;
    }
    Some(Framebuffer {
        base: base as *mut u8,
        width: w,
        height: h,
        stride_px: stride as usize,
        bytes_pp: bytes_pp as u8,
        rgb_first: SURFACE_RGB_FIRST.load(Ordering::Relaxed) != 0,
    })
}

pub struct Framebuffer {
    base: *mut u8,
    pub width: u32,
    pub height: u32,
    stride_px: usize,
    /// 3 or 4: how many bytes one scan-out pixel occupies. The renderer
    /// always speaks 0x00RRGGBB; this is only about storage.
    bytes_pp: u8,
    /// The loader's scan-out order: true when memory holds R,G,B,X
    /// (UEFI GOP's RGBX mode), false for Multiboot2's B,G,R,X. Both
    /// boot paths land here, so the one bit travels in the vendor tag
    /// rather than each path growing its own renderer.
    rgb_first: bool,
}

/// Maps the framebuffer at virtual == physical and returns a drawing
/// handle.
///
/// # Safety
/// `info` must describe a real framebuffer region (it comes from the
/// loader); the mapper/allocator must be the live kernel ones.
pub unsafe fn init(
    info: FramebufferInfo,
    mapper: &mut OffsetPageTable<'static>,
    fa: &mut BumpFrameAllocator,
) -> Result<Framebuffer, FbError> {
    if info.kind != 1 || (info.bpp != 32 && info.bpp != 24) {
        return Err(FbError::UnsupportedFormat);
    }
    let bytes_pp = (info.bpp / 8) as u32;
    if info.width == 0
        || info.height == 0
        || info.pitch < info.width * bytes_pp
        || info.addr & 0xfff != 0
    {
        return Err(FbError::BadGeometry);
    }
    // A second init over the surface THIS driver already published is the
    // same display, not a second mapping. The boot screen maps it before
    // `devices::autoload` does, and remapping would fail -- a 4K page over
    // the identity window's 2MiB entry is PageAlreadyMapped, and outside the
    // window the same error would refuse a display that is in fact working.
    // One mapping, two handles, is the documented ownership model here.
    if SURFACE_BASE.load(Ordering::Relaxed) == info.addr
        && SURFACE_STRIDE.load(Ordering::Relaxed) == (info.pitch / bytes_pp) as u32
        && SURFACE_BPP.load(Ordering::Relaxed) == info.bpp as u32
        && bound_mode() == Some((info.width, info.height))
    {
        return Ok(Framebuffer {
            base: info.addr as *mut u8,
            width: info.width,
            height: info.height,
            stride_px: (info.pitch / bytes_pp) as usize,
            bytes_pp: bytes_pp as u8,
            rgb_first: info.rgb_first,
        });
    }
    let bytes = info.pitch as u64 * info.height as u64;
    // Inside the identity window the surface is already mapped (writable,
    // 2MiB huge pages), and mapping 4K pages over a huge entry fails, so
    // there is nothing to do but hand back a handle onto it. Outside the
    // window -- e.g. a BAR above 4GiB -- the kernel maps it itself.
    let inside_window = info
        .addr
        .checked_add(bytes)
        .is_some_and(|end| end <= IDENTITY_WINDOW_BYTES);
    if !inside_window {
        let pages = (bytes + 4095) / 4096;
        let flags = PageTableFlags::PRESENT
            | PageTableFlags::WRITABLE
            | PageTableFlags::NO_EXECUTE
            | PageTableFlags::NO_CACHE
            | PageTableFlags::WRITE_THROUGH;
        for i in 0..pages {
            let phys =
                PhysFrame::<Size4KiB>::containing_address(PhysAddr::new(info.addr + i * 4096));
            let page =
                Page::<Size4KiB>::containing_address(VirtAddr::new(info.addr + i * 4096));
            match mapper.map_to(page, phys, flags, fa) {
                Ok(f) => f.flush(),
                Err(_) => return Err(FbError::MapFailed),
            }
        }
    }
    BOUND_W.store(info.width, Ordering::Relaxed);
    BOUND_H.store(info.height, Ordering::Relaxed);
    SURFACE_BASE.store(info.addr, Ordering::Relaxed);
    let px_bytes = (info.bpp / 8) as usize;
    SURFACE_STRIDE.store((info.pitch / px_bytes as u32) as u32, Ordering::Relaxed);
    SURFACE_BPP.store(info.bpp as u32, Ordering::Relaxed);
    SURFACE_RGB_FIRST.store(if info.rgb_first { 1 } else { 0 }, Ordering::Relaxed);
    Ok(Framebuffer {
        base: info.addr as *mut u8,
        width: info.width,
        height: info.height,
        stride_px: (info.pitch / px_bytes as u32) as usize,
        bytes_pp: px_bytes as u8,
        rgb_first: info.rgb_first,
    })
}

/// Read one RAW scan-out word. The capability gate checks the holder's
/// row window and rights first; this function only enforces the display's
/// own geometry, and answers `None` rather than touching a pixel the
/// display does not have. The value is the display's word as stored
/// (channel order already applied), so a read of a word the gate wrote is
/// the same word back.
pub fn kernel_read_pixel(x: u32, y: u32) -> Option<u32> {
    let (w, h) = bound_mode()?;
    if x >= w || y >= h {
        return None;
    }
    let base = SURFACE_BASE.load(Ordering::Relaxed) as *mut u8;
    let stride = SURFACE_STRIDE.load(Ordering::Relaxed) as usize;
    let bytes_pp = (SURFACE_BPP.load(Ordering::Relaxed) / 8) as usize;
    if base.is_null() || stride == 0 || bytes_pp < 3 {
        return None;
    }
    Some(unsafe { load_word(base, (y as usize * stride + x as usize) * bytes_pp, bytes_pp) })
}

/// Store one RAW scan-out word, under the same geometry guard.
/// Returns false when the display does not have that pixel or no mapping
/// is published.
pub fn kernel_write_pixel(x: u32, y: u32, argb: u32) -> bool {
    let (w, h) = match bound_mode() {
        Some(v) => v,
        None => return false,
    };
    if x >= w || y >= h {
        return false;
    }
    let base = SURFACE_BASE.load(Ordering::Relaxed) as *mut u8;
    let stride = SURFACE_STRIDE.load(Ordering::Relaxed) as usize;
    let bytes_pp = (SURFACE_BPP.load(Ordering::Relaxed) / 8) as usize;
    if base.is_null() || stride == 0 || bytes_pp < 3 {
        return false;
    }
    unsafe { store_word(base, (y as usize * stride + x as usize) * bytes_pp, bytes_pp, argb) };
    true
}

/// Stores one raw scan-out word at a byte offset. 32bpp is one aligned
/// word write; 24bpp is three byte writes (little-endian B,G,R, which is
/// what both VBE and Multiboot2 mean by 24bpp direct colour).
#[inline]
unsafe fn store_word(base: *mut u8, off: usize, bytes_pp: usize, v: u32) {
    if bytes_pp == 4 {
        core::ptr::write_volatile(base.add(off) as *mut u32, v);
    } else {
        core::ptr::write_volatile(base.add(off), v as u8);
        core::ptr::write_volatile(base.add(off + 1), (v >> 8) as u8);
        core::ptr::write_volatile(base.add(off + 2), (v >> 16) as u8);
    }
}

/// The matching read, back in 0x00RRGGBB form (alpha is not stored in
/// 24bpp, so the top byte reads back zero on both paths).
#[inline]
unsafe fn load_word(base: *const u8, off: usize, bytes_pp: usize) -> u32 {
    if bytes_pp == 4 {
        core::ptr::read_volatile(base.add(off) as *const u32)
    } else {
        core::ptr::read_volatile(base.add(off)) as u32
            | ((core::ptr::read_volatile(base.add(off + 1)) as u32) << 8)
            | ((core::ptr::read_volatile(base.add(off + 2)) as u32) << 16)
    }
}

impl Framebuffer {
    /// The loader's scan-out order, for the boot transcript: a display
    /// that comes up in the wrong channel order is otherwise reported
    /// as "working".
    pub fn rgb_first(&self) -> bool {
        self.rgb_first
    }

    /// The bound mode's pixel width in bits (24 or 32), for the boot
    /// transcript: a 24bpp surface must not be reported as 32bpp.
    pub fn bpp(&self) -> u32 {
        self.bytes_pp as u32 * 8
    }

    /// The raw mapping, for a renderer that writes 0x00RRGGBB pixels
    /// straight into the buffer (release 1-71's `shell::Fb` is exactly
    /// that contract: a base pointer and a pitch in pixels). The caller
    /// MUST call `convert_scanout_region` over whatever it wrote, or the
    /// pixels keep this renderer's channel order rather than the
    /// display's -- that call is the one place the order is applied.
    pub fn surface(&mut self) -> (*mut u8, usize, u32) {
        (self.base, self.stride_px, self.bytes_pp as u32 * 8)
    }

    /// Byte offset of a pixel in the scan-out.
    #[inline]
    fn offset(&self, x: u32, y: u32) -> usize {
        (y as usize * self.stride_px + x as usize) * self.bytes_pp as usize
    }

    /// Applies the loader's channel order to a region a raw renderer
    /// wrote into, and to nothing else. R/B swap is its own inverse, so
    /// this is idempotent: converting the same region twice is a no-op
    /// in effect, and a region converted zero times on a BGRX display
    /// needs no conversion at all.
    pub fn convert_scanout_region(&mut self, x: u32, y: u32, w: u32, h: u32) {
        if !self.rgb_first {
            return;
        }
        let x_end = x.saturating_add(w).min(self.width);
        let y_end = y.saturating_add(h).min(self.height);
        for yy in y..y_end {
            for xx in x..x_end {
                let off = self.offset(xx, yy);
                unsafe {
                    let v = load_word(self.base, off, self.bytes_pp as usize);
                    store_word(self.base, off, self.bytes_pp as usize, self.encode(v));
                }
            }
        }
    }

    /// Swaps R and B for an RGBX scan-out; a no-op on the BGRX path.
    /// Callers always speak 0x00RRGGBB, so there is exactly one place
    /// the loader's channel order is applied.
    #[inline]
    fn encode(&self, argb: u32) -> u32 {
        if self.rgb_first {
            (argb & 0xff00_ff00) | ((argb & 0xff) << 16) | ((argb >> 16) & 0xff)
        } else {
            argb
        }
    }

    #[inline]
    pub fn put(&mut self, x: u32, y: u32, argb: u32) {
        if x < self.width && y < self.height {
            let px = self.encode(argb);
            let off = self.offset(x, y);
            unsafe { store_word(self.base, off, self.bytes_pp as usize, px) };
        }
    }

    /// Reads a pixel back in the renderer's own 0x00RRGGBB space, so a
    /// read-back comparison means the same thing on both scan-out
    /// orders instead of silently passing on one and failing on the
    /// other.
    pub fn get(&self, x: u32, y: u32) -> Option<u32> {
        if x < self.width && y < self.height {
            let raw = unsafe { load_word(self.base, self.offset(x, y), self.bytes_pp as usize) };
            Some(self.encode(raw))
        } else {
            None
        }
    }

    pub fn fill_rect(&mut self, x: u32, y: u32, w: u32, h: u32, argb: u32) {
        let x_end = x.saturating_add(w).min(self.width);
        let y_end = y.saturating_add(h).min(self.height);
        let px = self.encode(argb);
        for yy in y..y_end {
            for xx in x..x_end {
                let off = self.offset(xx, yy);
                unsafe { store_word(self.base, off, self.bytes_pp as usize, px) };
            }
        }
    }

    /// A 1px outline, drawn as four rects so it never loops per-pixel
    /// twice over the same cells.
    pub fn stroke_rect(&mut self, x: u32, y: u32, w: u32, h: u32, argb: u32) {
        self.fill_rect(x, y, w, 1, argb);
        self.fill_rect(x, y.saturating_add(h).saturating_sub(1), w, 1, argb);
        self.fill_rect(x, y, 1, h, argb);
        self.fill_rect(x.saturating_add(w).saturating_sub(1), y, 1, h, argb);
    }

    /// Fills a centred circle by scanline -- the FAB / gesture pill /
    /// touch-target shape. Radius is in pixels; a zero radius draws
    /// nothing rather than dividing by zero. `f64::sqrt` is std-only, so
    /// the span comes from an integer square root (Newton, on u64).
    pub fn fill_circle(&mut self, cx: u32, cy: u32, r: u32, argb: u32) {
        if r == 0 {
            return;
        }
        let r2 = (r * r) as i64;
        let ri = r as i64;
        let px = self.encode(argb);
        let mut dy = -ri;
        while dy <= ri {
            let span = isqrt((r2 - dy * dy) as u64) as i64;
            let y = cy as i64 + dy;
            if y >= 0 && (y as u32) < self.height {
                let x0 = (cx as i64 - span).max(0) as u32;
                let x1 = (cx as i64 + span).min(self.width as i64 - 1) as u32;
                if x0 <= x1 {
                    for x in x0..=x1 {
                        let off = self.offset(x, y as u32);
                        unsafe { store_word(self.base, off, self.bytes_pp as usize, px) };
                    }
                }
            }
            dy += 1;
        }
    }
}

/// Integer square root (Newton's method), for circle spans without
/// pulling a float library into the kernel.
fn isqrt(n: u64) -> u64 {
    if n < 2 {
        return n;
    }
    let mut x = n;
    let mut y = (x + 1) / 2;
    while y < x {
        x = y;
        y = (x + n / x) / 2;
    }
    x
}

/// Reads the framebuffer back and reports whether a known pattern
/// survived the mapping, exactly as the release's self-test did. This
/// is what makes "the display is up" a measured fact rather than a
/// claim: a wrong mapping either faults or reads back other memory.
pub fn read_back_ok(fb: &Framebuffer, probe: &[(u32, u32, u32)]) -> bool {
    probe.iter().all(|&(x, y, want)| fb.get(x, y) == Some(want))
}
