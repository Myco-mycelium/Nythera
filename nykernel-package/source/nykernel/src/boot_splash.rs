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
//! THE BAR IS A POSITION IN BRING-UP, NOT A CLOCK. Callers pass a permille of
//! bring-up done (200 = the heap is live, 400 = interrupts are live, ...),
//! and the checkpoints between those are small steps inside one phase, so a
//! boot that stops somewhere says WHERE it stopped. The label above the bar
//! is the measured time left: timer ticks since the first frame the timer
//! could time, extrapolated by the fraction still to go. Before the timer
//! runs, and at the first and last positions, the label is absent rather
//! than guessed.
//!
//! EVERY FAILED PROOF STAYS ON SCREEN. `note` records a [`Note`] in a bitmask
//! and redraws the whole list, so a machine that loses the timer line AND the
//! clock line reads both under the mark instead of only the last one. The
//! list lives above the bar and below the mark, in the order the kernel
//! proves those lines, and it is redrawn after any later paint.
//!
//! ONE FONT. Every line this module draws goes through
//! `device_mode::draw_text`, which is the kernel's own 5x7 glyph table
//! (`shell::text`) at one scale, `LABEL_SCALE`. The label and the notes are
//! therefore the same typeface and the same size as each other and as the
//! kernel's console text; a boot screen with its own font would be a second
//! typographic system to keep in step.
//!
//! SIZE. The sheet's own pixels are larger than a boot screen wants: the
//! mark is blitted at half size (each output pixel the mean of a 2x2 source
//! block, so the facets stay smooth), the bar is 30% of the width and a few
//! pixels tall, and the label is drawn at scale 2 over a 4 px track. Earlier
//! this painted the mark at full size with a 60%-wide bar, which read as a
//! splash poster rather than a boot screen.
//!
//! THE MARK, NOT THE WORDMARK. `assets/boot-logo.rgba` is the brand sheet
//! cropped to the saturated mark: the crop is chosen by colour (the blue
//! facets hold B far above R; the wordmark under them is grey), so the text
//! cannot survive it, and alpha comes from brightness so the glow fades into
//! the backdrop instead of sitting in a visible box. The producer is
//! `tools/make_logo_asset.ps1` (WIC decode -> saturation crop -> bicubic
//! scale -> R,G,B,A bytes); the file is 256x243 pixels.
//!
//! COST. The first frame fills the whole screen and blits the mark. Every
//! later checkpoint repaints ONLY the band that holds the bar and its label:
//! a full-screen repaint per checkpoint measured enough guest work to cross a
//! 600 s gate on this tree's TCG host, and the mark does not change between
//! checkpoints.

use core::sync::atomic::{AtomicU32, AtomicU64, Ordering};

use crate::devices::framebuffer::Framebuffer;

/// The cropped mark: R,G,B,A rows, [`LOGO_W`] pixels each.
const LOGO: &[u8] = include_bytes!("../assets/boot-logo.rgba");
const LOGO_W: u32 = 256;
const LOGO_H: u32 = 243;
/// Each output pixel is the mean of this many source pixels across, so the
/// mark lands at 1/2 the sheet's size.
const LOGO_DIV: u32 = 2;

/// The backdrop, sampled from the brand sheet's own corner, so the mark sits
/// on the colour it was drawn on.
const BG: u32 = 0x0009_0c17;
const TRACK: u32 = 0x0016_2436;
const ACCENT: u32 = 0x0032_86e6;
const LABEL: u32 = 0x008f_a8b5;
const WARN: u32 = 0x00d1_9a3c;

/// The bar's fill at the last checkpoint: the shell is taking the screen.
pub const FULL: u32 = 1000;

/// The PIT's rate: `crate::pic` runs it at the BIOS default divisor, and
/// `idt::timer_ticks` counts its interrupts. The win32 `GetTickCount` row
/// converts the same ticks to 55 ms.
const TICKS_PER_SEC: u64 = 18;

/// One text size for everything this screen says, in screen pixels per glyph
/// pixel: the label and the notes share it, and it is the kernel's own font.
const LABEL_SCALE: i32 = 2;
/// One text row, in screen pixels.
const ROW_H: u32 = 7;

/// A failed proof the boot screen has to report.
///
/// The screen keeps EVERY note it is given, in this order, so a boot that
/// lost the timer line and the clock line says both instead of replacing one
/// with the other.
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Note {
    NoTimerIrq = 0,
    NoRtcIrq = 1,
    RtcUnreadable = 2,
    NoKeyboardIrq = 3,
    AtaFailed = 4,
}

impl Note {
    /// Every note, in the order the kernel proves those lines.
    const ALL: [Note; 5] = [
        Note::NoTimerIrq,
        Note::NoRtcIrq,
        Note::RtcUnreadable,
        Note::NoKeyboardIrq,
        Note::AtaFailed,
    ];

    fn text(self) -> &'static [u8] {
        match self {
            Note::NoTimerIrq => b"no timer irq",
            Note::NoRtcIrq => b"no rtc irq",
            Note::RtcUnreadable => b"rtc unreadable",
            Note::NoKeyboardIrq => b"no keyboard irq",
            Note::AtaFailed => b"ata self-test failed",
        }
    }
}

/// The boot screen has painted at least once: its first frame fixes the
/// origin the time-left label measures from.
static PAINTED: AtomicU32 = AtomicU32::new(0);
static FIRST_TICK: AtomicU64 = AtomicU64::new(0);
/// One bit per [`Note`] this boot has failed to prove.
static NOTES: AtomicU32 = AtomicU32::new(0);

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

fn bar(w: u32, h: u32) -> Bar {
    // 30% of the width, centred: half of the 60% this used to be.
    let bar_w = (w * 3) / 10;
    let bar_h = (h / 192).max(4);
    let x = w.saturating_sub(bar_w) / 2;
    let y = h.saturating_sub(h / 10);
    Bar {
        x,
        y,
        w: bar_w,
        h: bar_h,
        // The label sits 8 px above the bar's top edge; 4 px of slack below
        // the bar keeps its own bottom row inside the band.
        band_top: y.saturating_sub(ROW_H * LABEL_SCALE as u32 + 8),
        band_bottom: y.saturating_add(bar_h).saturating_add(4).min(h),
    }
}

/// The first row of the note list: below the mark's band, well above the
/// label, so the two never collide.
fn notes_top(h: u32) -> u32 {
    (h * 11) / 20
}

/// One note's row, including the gap under it.
fn note_line_h() -> u32 {
    ROW_H * LABEL_SCALE as u32 + 4
}

/// Paints the boot screen at `done` permille of bring-up and remembers the
/// time of the first frame. Returns false when the surface cannot carry the
/// mark, so a caller can report that instead of claiming a frame it did not
/// draw.
pub fn paint(fb: &mut Framebuffer, done: u32) -> bool {
    let (w, h) = (fb.width, fb.height);
    if LOGO.len() != (LOGO_W * LOGO_H * 4) as usize || w < 96 || h < 96 {
        return false;
    }
    let now = crate::idt::timer_ticks();
    let first = PAINTED.swap(1, Ordering::Relaxed) == 0;
    if first {
        // The origin is this frame. Before `sti` the tick counter reads 0, so
        // a first frame painted before interrupts is timed from the instant
        // the timer starts -- microseconds later, and still a measurement
        // rather than a guess.
        FIRST_TICK.store(now, Ordering::Relaxed);
    }
    let done = done.min(FULL);
    let b = bar(w, h);

    if first {
        fb.fill_rect(0, 0, w, h, BG);
        let lw = LOGO_W / LOGO_DIV;
        let lh = LOGO_H / LOGO_DIV;
        let lx = w.saturating_sub(lw) / 2;
        let ly = (h.saturating_sub(lh) / 2).saturating_sub(h / 10);
        blit(fb, lx, ly);
    } else {
        // The mark and the backdrop are already right; only the bar's band
        // changes from one checkpoint to the next.
        fb.fill_rect(0, b.band_top, w, b.band_bottom.saturating_sub(b.band_top), BG);
    }

    fb.fill_rect(b.x, b.y, b.w, b.h, TRACK);
    let filled = ((b.w as u64) * (done as u64) / (FULL as u64)) as u32;
    if filled > 0 {
        fb.fill_rect(b.x, b.y, filled, b.h, ACCENT);
    }

    if let Some(label) = label(done) {
        let tw = crate::shell::text_w(&label, LABEL_SCALE).max(0) as u32;
        let tx = w.saturating_sub(tw) / 2;
        let ty = b.y.saturating_sub(ROW_H * LABEL_SCALE as u32 + 8);
        crate::device_mode::draw_text(fb, tx, ty, &label, LABEL_SCALE, LABEL);
    }
    // A failed proof is part of the screen, so a later paint redraws it
    // rather than leaving an earlier frame's list to be overpainted.
    draw_notes(fb);
    true
}

/// Paints the boot screen at `done` permille through the BOUND surface, for
/// the checkpoints that run before `devices::autoload` hands the boot session
/// its own handle.
///
/// # Safety
/// No other `&mut Framebuffer` over the surface may be borrowed. The
/// checkpoints that call this run before the boot session has one.
pub unsafe fn step(done: u32) -> bool {
    match unsafe { crate::devices::framebuffer::from_bound() } {
        Some(mut fb) => paint(&mut fb, done),
        None => false,
    }
}

/// Records a failed proof and redraws the list, so the screen keeps every
/// failure instead of the last one. Called through the bound surface so a
/// self-test can report before the boot session holds a handle.
///
/// # Safety
/// As [`step`]: no other `&mut Framebuffer` over the surface may be borrowed.
pub unsafe fn note(which: Note) -> bool {
    NOTES.fetch_or(1 << which as u32, Ordering::Relaxed);
    match unsafe { crate::devices::framebuffer::from_bound() } {
        Some(mut fb) => draw_notes(&mut fb),
        None => false,
    }
}

/// Draws every recorded note, one per row, clearing the whole list area
/// first so a shorter list can never leave the tail of a longer one.
fn draw_notes(fb: &mut Framebuffer) -> bool {
    let (w, h) = (fb.width, fb.height);
    let recorded = NOTES.load(Ordering::Relaxed);
    if recorded == 0 || w < 96 || h < 96 {
        return false;
    }
    let top = notes_top(h);
    let line = note_line_h();
    fb.fill_rect(0, top, w, line * Note::ALL.len() as u32, BG);
    let mut y = top;
    for note in Note::ALL {
        if recorded & (1 << note as u32) != 0 {
            let msg = note.text();
            let tw = crate::shell::text_w(msg, LABEL_SCALE).max(0) as u32;
            crate::device_mode::draw_text(fb, w.saturating_sub(tw) / 2, y, msg, LABEL_SCALE, WARN);
        }
        y += line;
    }
    true
}

/// The time-left label, as "NNs left". Absent where the measurement cannot
/// exist: position 0 is the origin, the last position is "no time left", and
/// a first frame painted before the timer runs has no ticks to read.
fn label(done: u32) -> Option<[u8; 9]> {
    if done == 0 || done >= FULL {
        return None;
    }
    let now = crate::idt::timer_ticks();
    let elapsed = now.saturating_sub(FIRST_TICK.load(Ordering::Relaxed));
    if elapsed == 0 {
        return None;
    }
    let left_ticks = elapsed.saturating_mul((FULL - done) as u64) / done as u64;
    let secs = (left_ticks + TICKS_PER_SEC - 1) / TICKS_PER_SEC;
    let secs = secs.clamp(1, 99) as u8;
    let tens = b'0' + secs / 10;
    let ones = b'0' + secs % 10;
    Some([tens, ones, b's', b' ', b'l', b'e', b'f', b't', b' '])
}

/// Blits the mark at half size: each output pixel is the mean of a 2x2 source
/// block, alpha-composed over the backdrop. Pixels outside the surface are
/// skipped by `put` itself, so an off-panel mark is clipped, never a fault.
fn blit(fb: &mut Framebuffer, x0: u32, y0: u32) {
    let row_len = (LOGO_W * 4) as usize;
    let (out_w, out_h) = (LOGO_W / LOGO_DIV, LOGO_H / LOGO_DIV);
    let br = (BG >> 16) & 0xff;
    let bg = (BG >> 8) & 0xff;
    let bb = BG & 0xff;
    for sy in 0..out_h {
        for sx in 0..out_w {
            let (mut r, mut g, mut b, mut a) = (0u32, 0u32, 0u32, 0u32);
            for (dy, dx) in [(0u32, 0u32), (0, 1), (1, 0), (1, 1)] {
                let ox = sx * LOGO_DIV + dx;
                let oy = sy * LOGO_DIV + dy;
                if ox >= LOGO_W || oy >= LOGO_H {
                    continue;
                }
                let off = oy as usize * row_len + ox as usize * 4;
                match LOGO.get(off..off + 4) {
                    Some([pr, pg, pb, pa]) => {
                        r += *pr as u32;
                        g += *pg as u32;
                        b += *pb as u32;
                        a += *pa as u32;
                    }
                    _ => continue,
                }
            }
            let a = a / 4;
            if a == 0 {
                continue;
            }
            let (r, g, b) = (r / 4, g / 4, b / 4);
            let inv = 255 - a;
            let nr = (r * a + br * inv) / 255;
            let ng = (g * a + bg * inv) / 255;
            let nb = (b * a + bb * inv) / 255;
            fb.put(x0 + sx, y0 + sy, (nr << 16) | (ng << 8) | nb);
        }
    }
}
