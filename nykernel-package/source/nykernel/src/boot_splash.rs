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
//! boot that stops somewhere says WHERE it stopped.
//!
//! THE LABEL IS MEASURED, NOT PREDICTED. An earlier version extrapolated a
//! "seconds left" from the ticks elapsed per permille so far. That number was
//! a lie on the machine it was measured on: it read "2 SEC LEFT" about 30 s
//! before the shell painted, because the slow step (the shell's own first
//! frame) had not started when the estimate was made. Nothing can bound a
//! step that has not run, so the label now reports only what the timer has
//! measured: "NN SEC SO FAR" while the checkpoints still come, and a plain
//! "FINISHING" once the last checkpoint (800) is passed -- no number at all
//! while the shell paints its first frame. Before the timer runs, and at the
//! first and last positions, the label is absent rather than guessed.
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
//! block, so the facets stay smooth). The bar sits DIRECTLY UNDER the mark
//! and is exactly the mark's width, so the two read as one object; the
//! measured-time label is drawn under the bar at scale 2. Mark, bar and label
//! are centred as one block. Earlier the bar spanned 30% of the screen at
//! the bottom edge, far from the mark it belongs to.
//!
//! THE BAR MOVES INSIDE A WAIT. The timer and RTC self-tests hand their own
//! progress to `step`, so the bar advances as their ticks arrive instead of
//! holding one position for the whole wait -- a boot that looks stopped is
//! the failure this screen exists to prevent.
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
/// From this checkpoint on, the only step left is the shell's first frame,
/// whose duration nothing has measured yet: the label names that step
/// instead of counting towards it.
const FINISH_FROM: u32 = 800;
/// The longest label this module draws: "999 SEC SO FAR".
const LABEL_LEN: usize = 14;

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
/// origin the label measures from.
static PAINTED: AtomicU32 = AtomicU32::new(0);
static FIRST_TICK: AtomicU64 = AtomicU64::new(0);
/// One bit per [`Note`] this boot has failed to prove.
static NOTES: AtomicU32 = AtomicU32::new(0);

/// Where the boot screen puts things, in screen pixels: the mark, the bar
/// directly under it, the label under the bar, then the note list.
/// The bar is the mark's own width, so mark and bar read as one object.
struct Layout {
    logo_x: u32,
    logo_y: u32,
    bar_x: u32,
    bar_y: u32,
    bar_w: u32,
    bar_h: u32,
    label_y: u32,
    notes_y: u32,
    /// Every row a later checkpoint may repaint: everything below the mark.
    band_top: u32,
    band_bottom: u32,
}

fn layout(w: u32, h: u32) -> Layout {
    let logo_w = LOGO_W / LOGO_DIV;
    let logo_h = LOGO_H / LOGO_DIV;
    // The gap between the mark, the bar and the label, scaled to the display
    // and never below 12 px so the three never touch on a small panel.
    let gap = (h / 48).max(12);
    let bar_h = (h / 128).max(4);
    let label_h = ROW_H * LABEL_SCALE as u32;
    // The bar is the mark's width -- it fits the mark above it instead of
    // spanning a fraction of the screen.
    let bar_w = logo_w;
    // The whole group (mark, bar, label) is centred as one block, so the bar
    // sits under the mark rather than at the bottom of the screen.
    let block_h = logo_h + gap + bar_h + gap / 2 + label_h;
    let top = h.saturating_sub(block_h) / 2;
    let bar_y = top + logo_h + gap;
    let label_y = bar_y + bar_h + gap / 2;
    let notes_y = label_y + label_h + gap;
    Layout {
        logo_x: w.saturating_sub(logo_w) / 2,
        logo_y: top,
        bar_x: w.saturating_sub(bar_w) / 2,
        bar_y,
        bar_w,
        bar_h,
        label_y,
        notes_y,
        band_top: bar_y.saturating_sub(4),
        band_bottom: notes_y
            .saturating_add(note_line_h() * Note::ALL.len() as u32)
            .saturating_add(4)
            .min(h),
    }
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
    let lay = layout(w, h);

    if first {
        fb.fill_rect(0, 0, w, h, BG);
        blit(fb, lay.logo_x, lay.logo_y);
    } else {
        // The mark and the backdrop are already right; only the rows under the
        // mark change from one checkpoint to the next.
        fb.fill_rect(0, lay.band_top, w, lay.band_bottom.saturating_sub(lay.band_top), BG);
    }

    fb.fill_rect(lay.bar_x, lay.bar_y, lay.bar_w, lay.bar_h, TRACK);
    let filled = ((lay.bar_w as u64) * (done as u64) / (FULL as u64)) as u32;
    if filled > 0 {
        fb.fill_rect(lay.bar_x, lay.bar_y, filled, lay.bar_h, ACCENT);
    }

    if let Some((label, len)) = label(done) {
        let text = &label[..len];
        let tw = crate::shell::text_w(text, LABEL_SCALE).max(0) as u32;
        crate::device_mode::draw_text(
            fb,
            w.saturating_sub(tw) / 2,
            lay.label_y,
            text,
            LABEL_SCALE,
            LABEL,
        );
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
    let lay = layout(w, h);
    let top = lay.notes_y;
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

/// The label under the bar: the time the timer has MEASURED, never a guess at
/// the time still to come.
///
/// "SEC SO FAR", not a lone `s` in its place: at this size the kernel's own
/// glyph for `s` reads as a `5`, and the line looked like a three-digit number.
/// The length comes back with the bytes because the kernel's text width
/// measures the glyphs it is given, so a shorter string is a shorter row
/// rather than a padded one.
///
/// Absent where a measurement cannot exist: position 0 is the origin, the last
/// position is the shell taking the screen, and a first frame painted before
/// the timer runs has no ticks to read. From [`FINISH_FROM`] on the label is
/// the word "FINISHING" alone, because the remaining step has not run and any
/// number for it would be a prediction.
fn label(done: u32) -> Option<([u8; LABEL_LEN], usize)> {
    if done == 0 {
        return None;
    }
    let mut buf = [b' '; LABEL_LEN];
    // At FULL the bar is full and the shell is about to take the screen. The
    // frame painted at FULL is the one a visitor looks at while the shell
    // paints, so it keeps the word rather than going blank.
    if done >= FINISH_FROM {
        buf[..9].copy_from_slice(b"FINISHING");
        return Some((buf, 9));
    }
    let now = crate::idt::timer_ticks();
    let elapsed = now.saturating_sub(FIRST_TICK.load(Ordering::Relaxed));
    if elapsed == 0 {
        return None;
    }
    // Rounded up: the label says how long the timer has run, to the second.
    let secs = ((elapsed + TICKS_PER_SEC - 1) / TICKS_PER_SEC).min(999);
    let mut n = 0;
    if secs >= 100 {
        buf[n] = b'0' + (secs / 100) as u8;
        n += 1;
    }
    if secs >= 10 {
        buf[n] = b'0' + ((secs / 10) % 10) as u8;
        n += 1;
    }
    buf[n] = b'0' + (secs % 10) as u8;
    n += 1;
    buf[n..n + 11].copy_from_slice(b" SEC SO FAR");
    Some((buf, n + 11))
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
