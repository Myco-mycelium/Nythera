//! Boot screen -- the brand mark and a progress bar, on the display from
//! the moment a framebuffer can be mapped until the shell owns the screen.
//!
//! WHY IT EXISTS. The kernel's first frame used to be the shell, drawn after
//! most of bring-up: the framebuffer only bound inside `devices::autoload`,
//! so a machine that stopped before that point -- an unexpected ATA answer,
//! an RTC that did not tick, a display the loader never granted -- showed a
//! BLACK screen with no way to tell "still working" from "dead". This module
//! paints at the first moment a surface exists and fills a bar as the named
//! checkpoints of bring-up pass. The shell's own render covers the whole
//! screen afterwards, and that is the boot screen's end.
//!
//! WHAT EACH PAINT COSTS, AND WHY IT MATTERS. The first frame fills the
//! whole screen and blits the mark. Every later checkpoint repaints ONLY the
//! band that holds the bar and its label: a full-screen repaint per
//! checkpoint measured ~10 s each under QEMU's TCG on this tree's host (six
//! paints added ~60 s to a boot whose full demo-chain gate has a 600 s cap),
//! and a progress update that costs a tenth of a second of guest work is the
//! only kind this kernel can afford. The band is derived from the same
//! geometry the bar uses, so a repaint can never leave a stale label behind.
//!
//! THE MARK, NOT THE WORDMARK. `assets/boot-logo.rgba` is the brand sheet
//! cropped to the saturated mark: the crop is chosen by colour (the blue
//! facets hold B far above R; the wordmark under them is grey), so the text
//! cannot survive it, and alpha comes from brightness so the glow fades into
//! the backdrop instead of sitting in a visible box. The producer is
//! `tools/make_logo_asset.ps1` (WIC decode -> saturation crop -> bicubic
//! scale -> R,G,B,A bytes); the file is 256x243 pixels.
//!
//! THE BAR IS HONEST. Its fill is the checkpoint count, not a clock. The
//! label above it is the measured time left: the timer ticks that elapsed
//! since the first frame the timer could time, extrapolated by the fraction
//! still to go. Before the timer runs, and on the first and last
//! checkpoints, the label is absent rather than guessed.

use core::sync::atomic::{AtomicU32, AtomicU64, Ordering};

use crate::devices::framebuffer::Framebuffer;

/// The cropped mark: R,G,B,A rows, [`LOGO_W`] pixels each.
const LOGO: &[u8] = include_bytes!("../assets/boot-logo.rgba");
const LOGO_W: u32 = 256;
const LOGO_H: u32 = 243;

/// The backdrop, sampled from the brand sheet's own corner, so the mark sits
/// on the colour it was drawn on.
const BG: u32 = 0x0009_0c17;
const TRACK: u32 = 0x0016_2436;
const ACCENT: u32 = 0x0032_86e6;
const LABEL: u32 = 0x008f_a8b5;

/// Named checkpoints of bring-up, in the order `kernel_main` passes them:
/// 0 the display is mapped, 1 the heap is live, 2 interrupts are live,
/// 3 storage is probed, 4 the drivers are autoloaded, 5 the display is about
/// to be handed to the shell. The bar's fill is `step / STEPS`.
pub const STEPS: u32 = 5;

/// The PIT's rate: `crate::pic` runs it at the BIOS default divisor, and
/// `idt::timer_ticks` counts its interrupts. The win32 `GetTickCount` row
/// converts the same ticks to 55 ms.
const TICKS_PER_SEC: u64 = 18;

/// The boot screen has painted at least once: its first frame fixes the
/// origin the time-left label measures from.
static PAINTED: AtomicU32 = AtomicU32::new(0);
static FIRST_TICK: AtomicU64 = AtomicU64::new(0);

/// Where the bar and its label sit on a `w` x `h` display, and the band a
/// repaint must cover to leave no stale pixels of either.
struct Bar {
    x: u32,
    y: u32,
    w: u32,
    h: u32,
    band_top: u32,
    band_bottom: u32,
}

/// The label's scale: two 5x7 glyphs wide, readable at arm's length on a
/// 1024x768 panel.
const LABEL_SCALE: i32 = 2;

fn bar(w: u32, h: u32) -> Bar {
    let bar_w = (w * 3) / 5;
    let bar_h = (h / 96).max(8);
    let x = w.saturating_sub(bar_w) / 2;
    let y = h.saturating_sub(h / 8);
    let label_h = (7 * LABEL_SCALE) as u32;
    Bar {
        x,
        y,
        w: bar_w,
        h: bar_h,
        // The label sits 10 px above the bar's top edge; 6 px of slack below
        // the bar keeps its own bottom row inside the band.
        band_top: y.saturating_sub(label_h + 10),
        band_bottom: y.saturating_add(bar_h).saturating_add(6).min(h),
    }
}

/// Paints the boot screen at `step` and remembers the time of the first
/// frame. Returns false when the surface cannot carry the mark, so a caller
/// can report that instead of claiming a frame it did not draw.
pub fn paint(fb: &mut Framebuffer, step: u32) -> bool {
    let (w, h) = (fb.width, fb.height);
    if LOGO.len() != (LOGO_W * LOGO_H * 4) as usize || w < 96 || h < 96 {
        return false;
    }
    let now = crate::idt::timer_ticks();
    let first = PAINTED.swap(1, Ordering::Relaxed) == 0;
    if first {
        FIRST_TICK.store(now, Ordering::Relaxed);
    } else if FIRST_TICK.load(Ordering::Relaxed) == 0 && now > 0 {
        // The first frame was painted before `sti`; the origin is the first
        // frame the timer could actually time.
        FIRST_TICK.store(now, Ordering::Relaxed);
    }
    let step = step.min(STEPS);
    let b = bar(w, h);

    if first {
        fb.fill_rect(0, 0, w, h, BG);
        // Integer scale, so the facets stay crisp on any panel: the largest
        // whole multiple of the mark that fits the middle of the screen.
        let mut scale = 1u32;
        while LOGO_W * (scale + 1) <= (w * 2) / 5 && LOGO_H * (scale + 1) <= h / 2 {
            scale += 1;
        }
        let lw = LOGO_W * scale;
        let lh = LOGO_H * scale;
        let lx = w.saturating_sub(lw) / 2;
        let ly = (h.saturating_sub(lh) / 2).saturating_sub(h / 12);
        blit(fb, lx, ly, scale);
    } else {
        // The mark and the backdrop are already right; only the bar's band
        // changes from one checkpoint to the next.
        fb.fill_rect(0, b.band_top, w, b.band_bottom.saturating_sub(b.band_top), BG);
    }

    fb.fill_rect(b.x, b.y, b.w, b.h, TRACK);
    let done = ((b.w as u64) * (step as u64) / (STEPS as u64)) as u32;
    if done > 0 {
        fb.fill_rect(b.x, b.y, done, b.h, ACCENT);
    }

    if let Some(label) = label(step) {
        let tw = crate::shell::text_w(&label, LABEL_SCALE).max(0) as u32;
        let tx = w.saturating_sub(tw) / 2;
        let ty = b.y.saturating_sub((7 * LABEL_SCALE) as u32 + 10);
        crate::device_mode::draw_text(fb, tx, ty, &label, LABEL_SCALE, LABEL);
    }
    true
}

/// Paints the boot screen at `step` through the BOUND surface, for the
/// checkpoints that run before `devices::autoload` hands the boot session its
/// own handle.
///
/// # Safety
/// No other `&mut Framebuffer` over the surface may be borrowed. The
/// checkpoints that call this run before the boot session has one.
pub unsafe fn step(n: u32) -> bool {
    match unsafe { crate::devices::framebuffer::from_bound() } {
        Some(mut fb) => paint(&mut fb, n),
        None => false,
    }
}

/// The time-left label, as "NNs left". Absent where the measurement cannot
/// exist: checkpoint 0 is the origin, the last checkpoint is "no time left",
/// and a first frame painted before the timer runs has no ticks to read.
fn label(step: u32) -> Option<[u8; 9]> {
    if step == 0 || step >= STEPS {
        return None;
    }
    let now = crate::idt::timer_ticks();
    let elapsed = now.saturating_sub(FIRST_TICK.load(Ordering::Relaxed));
    if elapsed == 0 {
        return None;
    }
    let permille = (step as u64) * 1000 / (STEPS as u64);
    let left_ticks = elapsed.saturating_mul(1000 - permille) / permille;
    let secs = (left_ticks + TICKS_PER_SEC - 1) / TICKS_PER_SEC;
    let secs = secs.clamp(1, 99) as u8;
    let tens = b'0' + secs / 10;
    let ones = b'0' + secs % 10;
    Some([tens, ones, b's', b' ', b'l', b'e', b'f', b't', b' '])
}

/// Blits the mark at `(x0, y0)` at an integer scale, alpha-composing every
/// source pixel over the backdrop. Pixels outside the surface are skipped by
/// `put` itself, so an off-panel mark is clipped, never a fault.
fn blit(fb: &mut Framebuffer, x0: u32, y0: u32, scale: u32) {
    let row_len = (LOGO_W * 4) as usize;
    for (sy, row) in LOGO.chunks_exact(row_len).enumerate() {
        for (sx, px) in row.chunks_exact(4).enumerate() {
            let (r, g, b, a) = match px {
                [r, g, b, a] => (*r as u32, *g as u32, *b as u32, *a as u32),
                _ => continue,
            };
            if a == 0 {
                continue;
            }
            let dx = x0 + (sx as u32) * scale;
            let dy = y0 + (sy as u32) * scale;
            let inv = 255 - a;
            let br = (BG >> 16) & 0xff;
            let bg = (BG >> 8) & 0xff;
            let bb = BG & 0xff;
            let nr = (r * a + br * inv) / 255;
            let ng = (g * a + bg * inv) / 255;
            let nb = (b * a + bb * inv) / 255;
            let out = (nr << 16) | (ng << 8) | nb;
            for yy in 0..scale {
                for xx in 0..scale {
                    fb.put(dx + xx, dy + yy, out);
                }
            }
        }
    }
}
