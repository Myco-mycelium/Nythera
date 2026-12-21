//! The Win32 `gdi32.dll` pixel surface, v0.
//!
//! Four exports are performed by this kernel behind a real PE32+ provider
//! (`userprog/prog_win32_gdi32.s`): `GetDC`, `ReleaseDC`, `SetPixel`, and
//! `GetPixel`. They operate on the bound scan-out framebuffer in
//! [`crate::devices::framebuffer`], with the desktop DC (`GetDC(NULL)`) as the
//! only drawable surface.
//!
//! This is a real pixel surface, not display-list GDI: there are no windows,
//! pens, brushes, bitmaps, clipping regions, text output, or user32 message
//! loop. A non-NULL `HWND` is refused rather than pretending a window exists.
//! Out-of-range pixels return `CLR_INVALID`, as Windows does, instead of
//! touching memory outside the display.
//!
//! The provider has its own `.data` call block and its own pinned `.text`
//! window. [`crate::experimental::win32::service`] routes the shared `int
//! $0x90` gate here only when the trapping RIP lies inside that window, so a
//! kernel32 stub cannot invoke a GDI export by changing its index word and a
//! GDI stub cannot invoke a kernel32 export the same way.

use crate::devices::framebuffer;
use crate::serial_println;
use core::sync::atomic::{AtomicU64, Ordering};

use x86_64::structures::idt::InterruptStackFrame;

/// Where `userprog/gdi32.dll` loads (its own `ImageBase`).
pub const IMAGE_BASE: u64 = 0x1903_0000_0000;

/// Pinned `.text` window of `userprog/gdi32.dll`.
pub const TEXT_RVA: u64 = 0x1000;
pub const TEXT_SIZE: u64 = 0xa0;

/// `.data`, holding `gdi_call_block`.
pub const BLOCK_RVA: u64 = 0x2000;
/// `"NYRGDI_1"` as the block's first word.
pub const BLOCK_MAGIC: u64 = 0x4e59_5247_4449_5f31;

const OFF_ARG0: u64 = 8;
const OFF_ARG1: u64 = 16;
const OFF_ARG2: u64 = 24;
const OFF_ARG3: u64 = 32;
const OFF_RESULT: u64 = 40;
const OFF_INDEX: u64 = 48;

/// The desktop DC handle returned by `GetDC(NULL)`.
pub const DC_HANDLE: u64 = 0x1001;
/// Windows' `CLR_INVALID` failure value for the `COLORREF`-returning calls.
pub const CLR_INVALID: u64 = 0xffff_ffff;

static REFUSALS: AtomicU64 = AtomicU64::new(0);

#[derive(Debug, PartialEq, Eq)]
pub enum GdiError {
    /// The trapping RIP is outside `gdi32.dll`'s pinned `.text` window.
    CallerOutsideGdi32,
    /// The call-block index is not one of the four exports.
    UnknownFunction,
    /// Only `GetDC(NULL)` has a surface; there is no window manager.
    WindowUnsupported,
    /// The HDC is not the desktop DC this surface issued.
    InvalidDc,
}

/// Number of typed GDI refusals recorded so far.
pub fn refusals() -> u64 {
    REFUSALS.load(Ordering::Relaxed)
}

/// True when `rip` lies inside the provider's pinned `.text` window.
pub fn owns_caller(rip: u64) -> bool {
    let start = IMAGE_BASE + TEXT_RVA;
    (start..start + TEXT_SIZE).contains(&rip)
}

/// The Windows failure result for a refused call to export `index`.
pub const fn failure_value(index: u64) -> u64 {
    if matches!(index, 2 | 3) {
        CLR_INVALID
    } else {
        0
    }
}

/// Performs one GDI export. `rip` is the trapping instruction pointer: an
/// index is only a claim, and the caller must be inside the provider. Every
/// refusal is counted; a Windows failure value (`CLR_INVALID`, FALSE) is not a
/// refusal and is not counted.
pub fn dispatch(index: u64, args: [u64; 4], rip: u64) -> Result<u64, GdiError> {
    let outcome = dispatch_uncounted(index, args, rip);
    if outcome.is_err() {
        REFUSALS.fetch_add(1, Ordering::Relaxed);
    }
    outcome
}

fn dispatch_uncounted(index: u64, args: [u64; 4], rip: u64) -> Result<u64, GdiError> {
    if !owns_caller(rip) {
        return Err(GdiError::CallerOutsideGdi32);
    }
    match index {
        // GetDC(HWND): only the desktop DC is available.
        0 => {
            if args[0] != 0 {
                return Err(GdiError::WindowUnsupported);
            }
            Ok(DC_HANDLE)
        }
        // ReleaseDC(HWND, HDC): both must name the desktop DC.
        1 => {
            if args[0] != 0 {
                return Err(GdiError::WindowUnsupported);
            }
            if args[1] != DC_HANDLE {
                return Err(GdiError::InvalidDc);
            }
            Ok(1)
        }
        // SetPixel(HDC, int X, int Y, COLORREF): write one pixel.
        2 => {
            if args[0] != DC_HANDLE {
                return Err(GdiError::InvalidDc);
            }
            let x = args[1] as u32 as i32;
            let y = args[2] as u32 as i32;
            let color = (args[3] as u32) & 0x00ff_ffff;
            if x < 0 || y < 0 {
                return Ok(CLR_INVALID);
            }
            if framebuffer::kernel_write_argb(x as u32, y as u32, color) {
                Ok(color as u64)
            } else {
                Ok(CLR_INVALID)
            }
        }
        // GetPixel(HDC, int X, int Y): read one pixel in 0x00RRGGBB order.
        3 => {
            if args[0] != DC_HANDLE {
                return Err(GdiError::InvalidDc);
            }
            let x = args[1] as u32 as i32;
            let y = args[2] as u32 as i32;
            if x < 0 || y < 0 {
                return Ok(CLR_INVALID);
            }
            Ok(framebuffer::kernel_read_argb(x as u32, y as u32)
                .map(u64::from)
                .unwrap_or(CLR_INVALID))
        }
        _ => Err(GdiError::UnknownFunction),
    }
}

/// The `int $0x90` handler for traps whose RIP is inside `gdi32.dll`.
///
/// # Safety
/// Called from the installed IDT entry while ring 3 is suspended.
pub unsafe fn service(frame: &InterruptStackFrame) {
    let block = IMAGE_BASE + BLOCK_RVA;
    if core::ptr::read_volatile(block as *const u64) != BLOCK_MAGIC {
        REFUSALS.fetch_add(1, Ordering::Relaxed);
        return;
    }
    let index = core::ptr::read_volatile((block + OFF_INDEX) as *const u64);
    let args = [
        core::ptr::read_volatile((block + OFF_ARG0) as *const u64),
        core::ptr::read_volatile((block + OFF_ARG1) as *const u64),
        core::ptr::read_volatile((block + OFF_ARG2) as *const u64),
        core::ptr::read_volatile((block + OFF_ARG3) as *const u64),
    ];
    let result = match dispatch(index, args, frame.instruction_pointer.as_u64()) {
        Ok(value) => value,
        Err(e) => {
            serial_println!("  experimental win32-demo: GDI service refusal {:?}", e);
            failure_value(index)
        }
    };
    core::ptr::write_volatile((block + OFF_RESULT) as *mut u64, result);
}
