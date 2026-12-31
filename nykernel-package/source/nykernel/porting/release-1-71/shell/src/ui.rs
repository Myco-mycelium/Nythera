//! The Nyrqis shell: a pixel port of the delivered HTML/CSS mock.
//!
//! The mock is one compositor with four postures (`data-mode` on `#shell`):
//! a top bar over a tide-band wallpaper, a keel dock, a launcher lattice, the
//! control centre, windows with a 36 px bar and a snap popover, a phone gesture
//! pill and a console hint bar. This file reproduces that DOM and its
//! stylesheet, measurement for measurement, in the framebuffer:
//!
//! * CSS pixels are framebuffer pixels. The mock is fluid, and its breakpoints
//!   (`<640` phone, `<1040` tablet, otherwise desktop) are the device modes the
//!   kernel already selects, so a mode is simply the posture this file draws.
//! * Colours, radii, paddings, gaps and font sizes are the stylesheet's own
//!   numbers, read from the mock's `:root` tokens and rules; the comments name
//!   the rule each block ports.
//! * Type is the mock's real typefaces. Bricolage Grotesque and IBM Plex Sans /
//!   Mono are rasterised at their CSS sizes by `tools/gen_font_atlas.py` into
//!   `assets/fonts.bin` and blended per pixel here, because the kernel has no
//!   font engine. That is the one substitution this port needs no apology for:
//!   the letterforms are the mock's.
//! * The mock's `rgba()` glass is composited here for real (alpha blending over
//!   the wallpaper). Its `backdrop-filter` blur is not: a blur needs a second
//!   off-screen pass this renderer does not have, and over the smooth wallpaper
//!   gradient the difference is invisible -- recorded as a known limit.
//! * The brand is Nyrqis. The mock's name appears nowhere on screen.
//!
//! The live shell fills the app surfaces from kernel state (heap, files,
//! tasks, clock and the notes file) where the kernel is present. The host
//! renderer keeps the same layout with preview placeholders.

/// `#shell{--top:34px}` / `[data-mode=phone]{--top:30px}`.
pub const TOP: i32 = 34;

/// App name shown in the bar. `repaint_top_bar` and `render_named` share
/// it so the per-second clock repaint cannot change the title.
const BAR_TITLE: &[u8] = b"Session";

#[cfg(target_os = "none")]
use alloc::format;
#[cfg(target_os = "none")]
use alloc::string::String;

const TOP_PHONE: i32 = 30;

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Theme {
    Light,
    Dark,
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Posture {
    Desktop,
    Tablet,
    Phone,
    Console,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SizeClass {
    Compact,
    Medium,
    Expanded,
}

pub struct Fb {
    pub base: *mut u32,
    pub pitch: usize,
    pub w: i32,
    pub h: i32,
}

impl Fb {
    #[inline]
    fn poke(&mut self, x: i32, y: i32, c: u32) {
        if x < 0 || y < 0 || x >= self.w || y >= self.h {
            return;
        }
        unsafe { core::ptr::write_volatile(self.base.add(y as usize * self.pitch + x as usize), c) };
    }

    #[inline]
    fn peek(&self, x: i32, y: i32) -> u32 {
        if x < 0 || y < 0 || x >= self.w || y >= self.h {
            return 0;
        }
        unsafe { core::ptr::read_volatile(self.base.add(y as usize * self.pitch + x as usize)) }
    }

    /// Source-over compositing, exactly what the browser does for the mock's
    /// translucent surfaces: `out = src*a + dst*(1-a)`.
    fn blend(&mut self, x: i32, y: i32, c: u32, a: u32) {
        if a == 0 {
            return;
        }
        if a >= 255 {
            self.poke(x, y, c);
            return;
        }
        let d = self.peek(x, y);
        let mix = |s: u32, d: u32| -> u32 {
            ((s * a + d * (255 - a) + 127) / 255) & 0xff
        };
        let out = (mix((c >> 16) & 0xff, (d >> 16) & 0xff) << 16)
            | (mix((c >> 8) & 0xff, (d >> 8) & 0xff) << 8)
            | mix(c & 0xff, d & 0xff);
        self.poke(x, y, out);
    }

    pub fn rect(&mut self, x: i32, y: i32, w: i32, h: i32, c: u32) {
        self.rect_a(x, y, w, h, c, 255);
    }

    fn rect_a(&mut self, x: i32, y: i32, w: i32, h: i32, c: u32, a: u32) {
        let x1 = (x + w).min(self.w);
        let y1 = (y + h).min(self.h);
        let mut yy = y.max(0);
        while yy < y1 {
            let mut xx = x.max(0);
            while xx < x1 {
                self.blend(xx, yy, c, a);
                xx += 1;
            }
            yy += 1;
        }
    }

    /// A rounded rectangle (`border-radius` in the mock). Corners are filled by
    /// circle test, which is what `border-radius` is.
    pub fn round(&mut self, x: i32, y: i32, w: i32, h: i32, r: i32, c: u32) {
        self.round_a(x, y, w, h, r, c, 255);
    }

    fn round_a(&mut self, x: i32, y: i32, w: i32, h: i32, r: i32, c: u32, a: u32) {
        if w <= 0 || h <= 0 {
            return;
        }
        let r = r.min(w / 2).min(h / 2).max(0);
        if r == 0 {
            self.rect_a(x, y, w, h, c, a);
            return;
        }
        // One span per row, inset to the radius. Painting bands plus four corner
        // DISCS is the obvious form, but a disc at a corner lies inside the box as
        // well as in the corner square, so a translucent fill composited those
        // corners twice -- the tablet's new 24px panel showed it as a dark disc in
        // every corner. A scanline touches each pixel once.
        let mut py = y;
        while py < y + h {
            let mut inset = 0;
            while inset < r && !Fb::inside(x, y, w, h, r, x + inset, py) {
                inset += 1;
            }
            self.rect_a(x + inset, py, w - 2 * inset, 1, c, a);
            py += 1;
        }
    }

    /// `border:1px solid` on a rounded box: the border ring is composited first,
    /// then the interior is painted back in the surface colour the caller names.
    fn frame(&mut self, x: i32, y: i32, w: i32, h: i32, r: i32, c: u32, a: u32, fill: u32) {
        self.round_a(x, y, w, h, r, c, a);
        self.round(x + 1, y + 1, w - 2, h - 2, (r - 1).max(0), fill);
    }

    /// Whether a pixel is inside the rounded box `round_a` paints. `dx`/`dy` are
    /// how far the pixel sits into a corner square, 0 along the straight edges,
    /// so one rule covers both: a pixel is in the shape within `r` of the arc's
    /// centre. `round_a` and `edge` both measure with this, which is why the fill
    /// and its border cannot disagree by a pixel.
    #[inline]
    fn inside(x: i32, y: i32, w: i32, h: i32, r: i32, px: i32, py: i32) -> bool {
        if px < x || py < y || px >= x + w || py >= y + h {
            return false;
        }
        let dx = if px < x + r {
            x + r - px
        } else if px > x + w - r - 1 {
            px - (x + w - r - 1)
        } else {
            0
        };
        let dy = if py < y + r {
            y + r - py
        } else if py > y + h - r - 1 {
            py - (y + h - r - 1)
        } else {
            0
        };
        dx * dx + dy * dy <= r * r
    }

    /// `border:1px solid` on a TRANSLUCENT surface: only the 1px perimeter is
    /// composited. `frame` cannot be used for glass, because it repaints the
    /// interior with an opaque fill -- that put the panel over black instead of
    /// over the wallpaper and double-composited the border ring (alpha 0.94
    /// instead of the stylesheet's 0.76).
    fn edge(&mut self, x: i32, y: i32, w: i32, h: i32, r: i32, c: u32, a: u32) {
        let r = r.min(w / 2).min(h / 2).max(0);
        let mut py = y;
        while py < y + h {
            let mut px = x;
            while px < x + w {
                if Fb::inside(x, y, w, h, r, px, py)
                    && (!Fb::inside(x, y, w, h, r, px + 1, py)
                        || !Fb::inside(x, y, w, h, r, px - 1, py)
                        || !Fb::inside(x, y, w, h, r, px, py + 1)
                        || !Fb::inside(x, y, w, h, r, px, py - 1))
                {
                    self.blend(px, py, c, a);
                }
                px += 1;
            }
            py += 1;
        }
    }

    /// A glass panel with its 1px border: the surface a dock, a launcher panel
    /// or a popover is, in the stylesheet's own painting order.
    fn panel(&mut self, x: i32, y: i32, w: i32, h: i32, r: i32, fill: u32, fa: u32, line: u32, la: u32) {
        self.round_a(x, y, w, h, r, fill, fa);
        self.edge(x, y, w, h, r, line, la);
    }

    /// `inset 0 1px 0`: the highlight is the box's own first painted row in each
    /// column, so it follows the corner radius. A 2px bar at the tile's top edge
    /// is not clipped by the radius -- at a 20px corner its ends hung 1-3px
    /// outside the fill, on a row of background, and read as a dashed hanger
    /// above every icon.
    fn top_edge(&mut self, x: i32, y: i32, w: i32, h: i32, r: i32, c: u32, a: u32) {
        let r = r.min(w / 2).min(h / 2).max(0);
        let mut px = x;
        while px < x + w {
            let mut py = y;
            while py < y + h {
                if Fb::inside(x, y, w, h, r, px, py) {
                    self.blend(px, py, c, a);
                    break;
                }
                py += 1;
            }
            px += 1;
        }
    }

    fn circle_a(&mut self, cx: i32, cy: i32, r: i32, c: u32, a: u32) {
        let mut dy = -r;
        while dy <= r {
            let mut dx = -r;
            while dx <= r {
                if dx * dx + dy * dy <= r * r {
                    self.blend(cx + dx, cy + dy, c, a);
                }
                dx += 1;
            }
            dy += 1;
        }
    }

    pub fn circle(&mut self, cx: i32, cy: i32, r: i32, c: u32) {
        self.circle_a(cx, cy, r, c, 255);
    }

    fn line(&mut self, x0: i32, y0: i32, x1: i32, y1: i32, c: u32) {
        let dx = (x1 - x0).abs();
        let dy = -(y1 - y0).abs();
        let sx = if x0 < x1 { 1 } else { -1 };
        let sy = if y0 < y1 { 1 } else { -1 };
        let mut err = dx + dy;
        let (mut x, mut y) = (x0, y0);
        loop {
            self.poke(x, y, c);
            if x == x1 && y == y1 {
                break;
            }
            let e2 = 2 * err;
            if e2 >= dy {
                err += dy;
                x += sx;
            }
            if e2 <= dx {
                err += dx;
                y += sy;
            }
        }
    }

    fn stroke_line(&mut self, x0: i32, y0: i32, x1: i32, y1: i32, c: u32) {
        self.line(x0, y0, x1, y1, c);
        self.line(x0 + 1, y0, x1 + 1, y1, c);
    }
}

// ---------------------------------------------------------------------------
// Type: the mock's own faces, rasterised by tools/gen_font_atlas.py.
// ---------------------------------------------------------------------------

static ATLAS: &[u8] = include_bytes!("../assets/fonts.bin");

#[derive(Clone, Copy)]
pub enum Font {
    Display700,
    Body400,
    Body500,
    Body600,
    Mono400,
    Mono500,
}

impl Font {
    fn name(self) -> &'static str {
        match self {
            Font::Display700 => "display700",
            Font::Body400 => "body400",
            Font::Body500 => "body500",
            Font::Body600 => "body600",
            Font::Mono400 => "mono400",
            Font::Mono500 => "mono500",
        }
    }
}

fn rd16(d: &[u8], o: usize) -> usize {
    (d[o] as usize) | ((d[o + 1] as usize) << 8)
}
fn rd32(d: &[u8], o: usize) -> usize {
    rd16(d, o) | (rd16(d, o + 2) << 16)
}
fn rd_i16(d: &[u8], o: usize) -> i32 {
    rd16(d, o) as i16 as i32
}

struct Face {
    px: i32,
    ascent: i32,
    glyphs: usize,
}

/// Finds a face by family name and CSS pixel size. The atlas holds 18 faces,
/// so a linear walk is cheaper than any index.
fn face(font: Font, px: i32) -> Option<Face> {
    if ATLAS.len() < 12 || &ATLAS[0..4] != b"NYFA" {
        return None;
    }
    let n = rd32(ATLAS, 8);
    let mut o = 12;
    let want = font.name().as_bytes();
    for _ in 0..n {
        let len = rd16(ATLAS, o);
        let name = &ATLAS[o + 2..o + 2 + len];
        o += 2 + len;
        let sizes = rd16(ATLAS, o);
        let ascent = rd_i16(ATLAS, o + 2);
        let glyphs = o + 10;
        if name == want && sizes as i32 == px {
            return Some(Face { px, ascent, glyphs });
        }
        // skip this face's glyph table
        let mut g = glyphs;
        let count = rd16(ATLAS, g - 2);
        for _ in 0..count {
            let dl = rd32(ATLAS, g + 7);
            g += 11 + dl;
        }
        o = g;
    }
    None
}

/// Glyph metrics + alpha slice. The atlas records a 16ths-of-a-pixel advance and
/// a baseline-relative box, exactly as FreeType reported it. The advance stays
/// in 16ths: a browser accumulates fractional pen positions across a run, so
/// truncating each glyph to whole pixels drifts a long line by up to a pixel per
/// character -- which moved every right-aligned and centred run in the shell.
fn glyph(f: &Face, ch: u8) -> Option<(i32, i32, i32, i32, i32, &'static [u8])> {
    if ch < 32 || ch > 126 {
        return None;
    }
    let idx = (ch - 32) as usize;
    let mut o = f.glyphs;
    let count = rd16(ATLAS, o - 2);
    if idx >= count {
        return None;
    }
    for _ in 0..idx {
        let dl = rd32(ATLAS, o + 7);
        o += 11 + dl;
    }
    let present = ATLAS[o];
    let adv = rd_i16(ATLAS, o + 1);
    let w = ATLAS[o + 3] as i32;
    let h = ATLAS[o + 4] as i32;
    let ox = ATLAS[o + 5] as i8 as i32;
    let oy = ATLAS[o + 6] as i8 as i32;
    let dl = rd32(ATLAS, o + 7);
    if present == 0 {
        return Some((adv, 0, 0, 0, 0, &[]));
    }
    Some((adv, w, h, ox, oy, &ATLAS[o + 11..o + 11 + dl]))
}

/// Draws a run with its TOP at `y` (the box top, as CSS positions it) and its
/// left at `x`. `y + ascent` is the baseline the atlas was measured against.
fn atype(fb: &mut Fb, x: i32, y: i32, s: &[u8], font: Font, px: i32, color: u32) {
    let Some(f) = face(font, px) else { return };
    let base = y + f.ascent;
    // Sub-pixel pen in 16ths, as the browser's text layout carries it.
    let mut pen = 0i32;
    for &ch in s {
        let Some((adv, w, h, ox, oy, data)) = glyph(&f, ch) else { continue };
        let cx = x + pen / 16;
        if w > 0 && h > 0 {
            for row in 0..h {
                for col in 0..w {
                    let a = data[(row * w + col) as usize] as u32;
                    if a > 8 {
                        fb.blend(cx + ox + col, base + oy + row, color, a);
                    }
                }
            }
        }
        pen += adv;
    }
}

fn atype_w(s: &[u8], font: Font, px: i32) -> i32 {
    let Some(f) = face(font, px) else { return 0 };
    let mut pen = 0i32;
    for &ch in s {
        if let Some((adv, ..)) = glyph(&f, ch) {
            pen += adv;
        }
    }
    (pen + 8) / 16
}

fn atype_c(fb: &mut Fb, cx: i32, y: i32, s: &[u8], font: Font, px: i32, color: u32) {
    atype(fb, cx - atype_w(s, font, px) / 2, y, s, font, px, color);
}

fn atype_r(fb: &mut Fb, right: i32, y: i32, s: &[u8], font: Font, px: i32, color: u32) {
    atype(fb, right - atype_w(s, font, px), y, s, font, px, color);
}

/// `atype` with the whole run faded by `alpha` (0..=255): the glyph coverage
/// and the fade multiply, so a fading card's text fades with it.
fn atype_a(fb: &mut Fb, x: i32, y: i32, s: &[u8], font: Font, px: i32, color: u32, alpha: u32) {
    if alpha == 0 {
        return;
    }
    let Some(f) = face(font, px) else { return };
    let base = y + f.ascent;
    let mut pen = 0i32;
    for &ch in s {
        let Some((adv, w, h, ox, oy, data)) = glyph(&f, ch) else { continue };
        let cx = x + pen / 16;
        if w > 0 && h > 0 {
            for row in 0..h {
                for col in 0..w {
                    let a = data[(row * w + col) as usize] as u32;
                    if a > 8 {
                        let a = (a * alpha + 127) / 255;
                        fb.blend(cx + ox + col, base + oy + row, color, a);
                    }
                }
            }
        }
        pen += adv;
    }
}

fn atype_a_r(
    fb: &mut Fb,
    right: i32,
    y: i32,
    s: &[u8],
    font: Font,
    px: i32,
    color: u32,
    alpha: u32,
) {
    atype_a(fb, right - atype_w(s, font, px), y, s, font, px, color, alpha);
}

// ---------------------------------------------------------------------------
// Palette: the mock's `:root` and its `prefers-color-scheme:dark` block.
// ---------------------------------------------------------------------------

#[derive(Clone, Copy)]
pub struct Colors {
    pub paper: u32,
    /// `--glass: rgba(...,.76)` -- alpha is applied by the compositor.
    pub glass: u32,
    pub line: u32,
    pub fg: u32,
    pub fg2: u32,
    pub accent: u32,
    pub accent_fg: u32,
    pub accent_soft: u32,
    pub warm: u32,
    pub danger: u32,
    pub ok: u32,
    pub win: u32,
    pub win_bar: u32,
    pub field: u32,
    pub term_bg: u32,
    pub term_fg: u32,
    pub w0: u32,
    pub w1: u32,
    pub w2: u32,
    pub w3: u32,
    pub w4: u32,
    /// Opaque names kept for the device-mode probes: the glass over the top-left
    /// wallpaper pixel, win-bar, and the accent, as the boot reads them back.
    pub surface: u32,
    pub container: u32,
    pub container_high: u32,
    pub container_highest: u32,
    pub primary: u32,
    pub primary_container: u32,
    pub on_primary: u32,
    pub on_primary_container: u32,
    pub on_surface: u32,
    pub on_surface_variant: u32,
    pub outline_variant: u32,
}

pub const GLASS_A: u32 = 194; // .76 * 255
const LINE_A: u32 = 36; // .14 * 255
const SOFT_A: u32 = 41; // .16 * 255

pub const DARK: Colors = Colors {
    paper: 0x0b171e,
    glass: 0x0e1e26,
    line: 0xbee1eb,
    fg: 0xe4eff3,
    fg2: 0x8fa8b5,
    accent: 0x3cc8c0,
    accent_fg: 0x052321,
    accent_soft: 0x3cc8c0,
    warm: 0xf0b84a,
    danger: 0xef7a6c,
    ok: 0x52c98a,
    win: 0x13252e,
    win_bar: 0x1a323d,
    field: 0x0f1e26,
    term_bg: 0x0a161c,
    term_fg: 0xcfe8e8,
    w0: 0x09161d,
    w1: 0x0e3340,
    w2: 0x114a53,
    w3: 0x12625f,
    w4: 0x187d73,
    surface: 0x0c1b23,
    container: 0x0c1b23,
    container_high: 0x13252e,
    container_highest: 0x1a323d,
    primary: 0x3cc8c0,
    primary_container: 0x153c40,
    on_primary: 0x052321,
    on_primary_container: 0xcdf4f1,
    on_surface: 0xe4eff3,
    on_surface_variant: 0x8fa8b5,
    outline_variant: 0x2b444f,
};

pub const LIGHT: Colors = Colors {
    paper: 0xe8eff1,
    glass: 0xf7fbfb,
    line: 0x10242e,
    fg: 0x10242e,
    fg2: 0x53697a,
    accent: 0x0b8f8c,
    accent_fg: 0xffffff,
    accent_soft: 0x0b8f8c,
    warm: 0xe8a62b,
    danger: 0xd4493b,
    ok: 0x2e9d62,
    win: 0xf8fbfc,
    win_bar: 0xe1eaed,
    field: 0xeef3f5,
    term_bg: 0x10242e,
    term_fg: 0xcfe8e8,
    w0: 0xd4e6e8,
    w1: 0xa6d3d1,
    w2: 0x64b3b3,
    w3: 0x32909a,
    w4: 0x1d6c7c,
    surface: 0xf0f6f7,
    container: 0xf0f6f7,
    container_high: 0xf8fbfc,
    container_highest: 0xe1eaed,
    primary: 0x0b8f8c,
    primary_container: 0xd6eeed,
    on_primary: 0xffffff,
    on_primary_container: 0x083f3e,
    on_surface: 0x10242e,
    on_surface_variant: 0x53697a,
    outline_variant: 0xa9bcc4,
};

/// Source-over of one opaque colour on another, the same arithmetic the
/// compositor uses -- exported so the boot's read-back can name the exact pixel
/// the glass produces over the wallpaper without duplicating the blend.
pub fn overlay(base: u32, c: u32, a: u32) -> u32 {
    let mix = |s: u32, d: u32| ((s * a + d * (255 - a) + 127) / 255) & 0xff;
    (mix((c >> 16) & 0xff, (base >> 16) & 0xff) << 16)
        | (mix((c >> 8) & 0xff, (base >> 8) & 0xff) << 8)
        | mix(c & 0xff, base & 0xff)
}

pub fn theme_colors(theme: Theme) -> &'static Colors {
    match theme {
        Theme::Light => &LIGHT,
        Theme::Dark => &DARK,
    }
}

// ---------------------------------------------------------------------------
// Wallpaper: the mock's `paint()` -- a vertical gradient plus four tide bands.
// ---------------------------------------------------------------------------

/// Bhaskara's sine, good to ~0.0016 rad over [-pi,pi]: the wallpaper only needs
/// the mock's band shapes, and `core` has no libm.
fn fsin(x: f32) -> f32 {
    let two_pi = 6.283_185_5f32;
    let mut t = x % two_pi;
    if t > 3.141_592_7 {
        t -= two_pi;
    } else if t < -3.141_592_7 {
        t += two_pi;
    }
    let b = 4.0 / 3.141_592_7;
    let c = -4.0 / (3.141_592_7 * 3.141_592_7);
    let y = b * t + c * t * t.abs();
    0.775 * y + 0.225 * y * y.abs()
}

fn lerp(a: u32, b: u32, t: u32) -> u32 {
    let mix = |s: u32, d: u32| ((s * (255 - t) + d * t) / 255) & 0xff;
    (mix((a >> 16) & 0xff, (b >> 16) & 0xff) << 16)
        | (mix((a >> 8) & 0xff, (b >> 8) & 0xff) << 8)
        | mix(a & 0xff, b & 0xff)
}

fn wallpaper(fb: &mut Fb, k: &Colors) {
    let (w, h) = (fb.w, fb.h);
    let bands = [k.w0, k.w1, k.w2, k.w3, k.w4];
    let mut x = 0;
    while x < w {
        // gradient stop 0 -> stop 1 down the column, then the four bands layered
        // over it; later bands paint over earlier ones, as in the mock.
        let mut y = 0;
        while y < h {
            let t = ((y as f32 / h as f32) * 255.0) as u32;
            fb.poke(x, y, lerp(bands[0], bands[1], t));
            y += 1;
        }
        x += 1;
    }
    let mut i = 1;
    while i <= 4 {
        let base = h as f32 * (0.34 + i as f32 * 0.15);
        let amp = 12.0 + i as f32 * 7.0;
        let f = 0.0042 / (1.0 + i as f32 * 0.18);
        let mut x = 0;
        while x < w {
            let yf = base + fsin(x as f32 * f * 2.0 + i as f32 * 1.7) * amp
                + fsin(x as f32 * f * 5.3 + i as f32) * amp * 0.4;
            let mut y = (yf as i32).max(0);
            while y < h {
                fb.poke(x, y, bands[i as usize]);
                y += 1;
            }
            x += 1;
        }
        i += 1;
    }
}

// ---------------------------------------------------------------------------
// Icons: the mock's inline SVGs, stroke-drawn on their 24-unit grid.
// ---------------------------------------------------------------------------

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Icon {
    Wave,
    Terminal,
    Files,
    Monitor,
    Notes,
    Settings,
    Drift,
    Apps,
    Min,
    Max,
    Close,
}

fn icon(fb: &mut Fb, ic: Icon, x: i32, y: i32, s: i32, c: u32) {
    let u = |v: i32| x + v * s / 24;
    let v = |q: i32| y + q * s / 24;
    match ic {
        Icon::Wave => {
            // M2 9c3-3 5-3 8 0s5 3 8 0 3-2 4-1M2 16... (two crests, stroke 2.2)
            for row in 0..2 {
                let yy = v(if row == 0 { 8 } else { 15 });
                let mut px = u(2);
                while px < u(22) {
                    let t = (px - u(2)) as f32 / (u(22) - u(2)) as f32;
                    let dy = (fsin(t * 12.56) * s as f32 * 0.11) as i32;
                    fb.stroke_line(px, yy + dy, px + 1, yy + dy, c);
                    px += 1;
                }
            }
        }
        Icon::Terminal => {
            fb.stroke_line(u(4), v(6), u(10), v(12), c);
            fb.stroke_line(u(10), v(12), u(4), v(18), c);
            fb.stroke_line(u(12), v(18), u(20), v(18), c);
        }
        Icon::Files => {
            fb.stroke_line(u(3), v(19), u(3), v(7), c);
            fb.stroke_line(u(3), v(7), u(9), v(7), c);
            fb.stroke_line(u(9), v(7), u(11), v(9), c);
            fb.stroke_line(u(3), v(7), u(21), v(9), c);
            fb.stroke_line(u(21), v(9), u(21), v(19), c);
            fb.stroke_line(u(21), v(19), u(3), v(19), c);
        }
        Icon::Monitor => {
            fb.stroke_line(u(3), v(12), u(7), v(12), c);
            fb.stroke_line(u(7), v(12), u(10), v(5), c);
            fb.stroke_line(u(10), v(5), u(14), v(19), c);
            fb.stroke_line(u(14), v(19), u(17), v(12), c);
            fb.stroke_line(u(17), v(12), u(21), v(12), c);
        }
        Icon::Notes => {
            fb.stroke_line(u(6), v(3), u(15), v(3), c);
            fb.stroke_line(u(15), v(3), u(19), v(7), c);
            fb.stroke_line(u(19), v(7), u(19), v(21), c);
            fb.stroke_line(u(19), v(21), u(6), v(21), c);
            fb.stroke_line(u(6), v(21), u(6), v(3), c);
            fb.stroke_line(u(14), v(3), u(14), v(8), c);
            fb.stroke_line(u(14), v(8), u(19), v(8), c);
            fb.stroke_line(u(9), v(13), u(16), v(13), c);
            fb.stroke_line(u(9), v(17), u(14), v(17), c);
        }
        Icon::Settings => {
            fb.circle(u(12), v(12), s / 6, c);
            fb.stroke_line(u(12), v(2), u(12), v(5), c);
            fb.stroke_line(u(12), v(19), u(12), v(22), c);
            fb.stroke_line(u(2), v(12), u(5), v(12), c);
            fb.stroke_line(u(19), v(12), u(22), v(12), c);
            fb.stroke_line(u(5), v(5), u(7), v(7), c);
            fb.stroke_line(u(17), v(17), u(19), v(19), c);
            fb.stroke_line(u(19), v(5), u(17), v(7), c);
            fb.stroke_line(u(7), v(17), u(5), v(19), c);
        }
        Icon::Drift => {
            fb.stroke_line(u(12), v(3), u(6), v(13), c);
            fb.stroke_line(u(6), v(13), u(12), v(21), c);
            fb.stroke_line(u(12), v(21), u(18), v(13), c);
            fb.stroke_line(u(18), v(13), u(12), v(3), c);
        }
        Icon::Apps => {
            let g = s / 3;
            fb.rect(x, y, g, g, c);
            fb.rect(x + 2 * g, y, g, g, c);
            fb.rect(x, y + 2 * g, g, g, c);
            fb.rect(x + 2 * g, y + 2 * g, g, g, c);
        }
        Icon::Min => fb.stroke_line(u(6), v(18), u(18), v(18), c),
        Icon::Max => {
            fb.stroke_line(u(5), v(5), u(19), v(5), c);
            fb.stroke_line(u(19), v(5), u(19), v(19), c);
            fb.stroke_line(u(19), v(19), u(5), v(19), c);
            fb.stroke_line(u(5), v(19), u(5), v(5), c);
        }
        Icon::Close => {
            fb.stroke_line(u(6), v(6), u(18), v(18), c);
            fb.stroke_line(u(18), v(6), u(6), v(18), c);
        }
    }
}

// ---------------------------------------------------------------------------
// Chrome pieces, each written against the mock's rule of the same name.
// ---------------------------------------------------------------------------

struct App {
    name: &'static [u8],
    col: u32,
    icon: Icon,
}

const APPS: [App; 6] = [
    App { name: b"Terminal", col: 0x27414f, icon: Icon::Terminal },
    App { name: b"Files", col: 0xc98512, icon: Icon::Files },
    App { name: b"Monitor", col: 0x0e7d78, icon: Icon::Monitor },
    App { name: b"Notes", col: 0x2f6fb0, icon: Icon::Notes },
    App { name: b"Drift", col: 0xcf4f38, icon: Icon::Drift },
    App { name: b"Settings", col: 0x566b79, icon: Icon::Settings },
];

fn top_h(posture: Posture) -> i32 {
    if posture == Posture::Phone {
        TOP_PHONE
    } else {
        TOP
    }
}

fn mode_name(posture: Posture) -> &'static [u8] {
    match posture {
        Posture::Desktop => b"desktop",
        Posture::Tablet => b"tablet",
        Posture::Phone => b"phone",
        Posture::Console => b"console",
    }
}

/// The top bar's clock text, as the model's atomics: the mock hard-coded
/// `12:30`, but a live session shows the machine's own time, and the
/// status group must lay out AROUND it -- the battery moves left when
/// the text is wider, instead of being painted over.
static CLOCK_BITS: core::sync::atomic::AtomicU64 = core::sync::atomic::AtomicU64::new(0);

/// Sets the bar's clock text (up to 8 ASCII bytes: `HH:MM` or
/// `HH:MM:SS`). Shorter text is space-padded to 8; the status group
/// trims trailing spaces before measuring.
pub fn set_clock(text: &[u8]) {
    let mut bytes = [b' '; 8];
    for (slot, ch) in bytes.iter_mut().zip(text.iter().take(8)) {
        *slot = *ch;
    }
    let mut bits = 0u64;
    for (i, ch) in bytes.iter().enumerate() {
        bits |= (*ch as u64) << (8 * i);
    }
    CLOCK_BITS.store(bits, core::sync::atomic::Ordering::Relaxed);
}

/// The bar's clock text, trimmed of the padding `set_clock` adds.
pub fn clock_text() -> alloc::vec::Vec<u8> {
    let bits = CLOCK_BITS.load(core::sync::atomic::Ordering::Relaxed);
    if bits == 0 {
        return b"12:30".to_vec();
    }
    let mut out = alloc::vec::Vec::with_capacity(8);
    for i in 0..8 {
        let ch = (bits >> (8 * i)) as u8;
        if ch != b' ' {
            out.push(ch);
        }
    }
    out
}

/// The home screen's `#hhead` date line, as three atomics (24 ASCII bytes).
/// The mock hard-codes `Thursday 21 November`; a live session sets the
/// machine's own date, and the renderer keeps the mock's text until it does.
static HOME_DATE: [core::sync::atomic::AtomicU64; 3] = [
    core::sync::atomic::AtomicU64::new(0),
    core::sync::atomic::AtomicU64::new(0),
    core::sync::atomic::AtomicU64::new(0),
];

/// Sets the home screen's date line (up to 24 ASCII bytes, e.g.
/// `Thursday 21 November`). Shorter text is space-padded; the reader trims
/// the padding.
pub fn set_home_date(text: &[u8]) {
    let mut bytes = [b' '; 24];
    for (slot, ch) in bytes.iter_mut().zip(text.iter().take(24)) {
        *slot = *ch;
    }
    for (w, word) in HOME_DATE.iter().enumerate() {
        let mut bits = 0u64;
        for i in 0..8 {
            bits |= (bytes[w * 8 + i] as u64) << (8 * i);
        }
        word.store(bits, core::sync::atomic::Ordering::Relaxed);
    }
}

/// The home screen's date line, trimmed of the padding `set_home_date` adds.
/// Empty until a live session sets it.
pub fn home_date_text() -> alloc::vec::Vec<u8> {
    let mut out = alloc::vec::Vec::with_capacity(24);
    for word in HOME_DATE.iter() {
        let bits = word.load(core::sync::atomic::Ordering::Relaxed);
        for i in 0..8 {
            out.push((bits >> (8 * i)) as u8);
        }
    }
    while matches!(out.last(), Some(b' ')) {
        out.pop();
    }
    out
}

/// The home clock's size in a posture.
const fn home_clock_px(posture: Posture) -> i32 {
    match posture {
        Posture::Console => 64,
        _ => 40,
    }
}

/// Where `home` draws its clock: left edge, top edge and clock size. The live
/// session saves the pixels under that corner and redraws the minute there,
/// so a new minute does not need a whole-chrome render.
pub fn home_clock_rect(posture: Posture, w: i32) -> (i32, i32, i32) {
    let t = top_h(posture);
    let console = posture == Posture::Console;
    let full = console || posture == Posture::Phone;
    let panel_w = if full { w } else { (w - 44).min(880) };
    let px = if console { 0 } else { (w - panel_w) / 2 };
    let gutter = if console { 44 } else { 22 };
    let py = if console { t } else { t + 22 };
    (px + gutter, py, home_clock_px(posture))
}

/// The corner the home clock occupies, as the live session must name it when
/// it hands the repainted band to the display.
pub const HOME_BAND_W: i32 = 460;

/// The rows that corner needs: the clock, the date line under it, and a little
/// clear space. It must stop before the search field, which the phone puts
/// directly below the date (a taller band erased the field's top edge).
pub const fn home_band_h(posture: Posture) -> i32 {
    home_clock_px(posture) + 26
}

/// Repaints ONLY the home screen's clock and date. The colours are the dark
/// theme's, which is what every live chrome renders with (an identity
/// changes the accent, not the text colours).
fn draw_home_clock(fb: &mut Fb, posture: Posture, clock: &[u8], date: &[u8]) {
    let k = *theme_colors(Theme::Dark);
    let (x, y, clock_px) = home_clock_rect(posture, fb.w);
    atype(fb, x, y, clock, Font::Display700, clock_px, k.fg);
    atype(fb, x, y + clock_px + 6, date, Font::Body500, 13, k.fg2);
}

/// The pixels under the home clock, saved just before the clock is drawn. The
/// array is the tallest band any posture needs (the console's 64px clock).
static mut HOME_BAND: [u32; (HOME_BAND_W as usize) * (home_band_h(Posture::Console) as usize)] =
    [0; (HOME_BAND_W as usize) * (home_band_h(Posture::Console) as usize)];

fn home_band() -> *mut u32 {
    core::ptr::addr_of_mut!(HOME_BAND) as *mut u32
}

/// Saves the corner the clock is about to be drawn into. `home` calls this
/// before the clock's own pixels exist, so the copy is pure background.
fn save_home_band(fb: &Fb, posture: Posture, x: i32, y: i32) {
    let mut out = home_band();
    for row in 0..home_band_h(posture) {
        for col in 0..HOME_BAND_W {
            let px = fb.peek(x + col, y + row);
            unsafe {
                core::ptr::write(out, px);
                out = out.add(1);
            }
        }
    }
}

/// Redraws the home screen's clock and date over that saved corner, so the
/// minute ticks without a whole-chrome render -- that render takes most of a
/// minute on a slow host and left the clock a minute behind.
pub fn repaint_home_clock(fb: &mut Fb, posture: Posture, clock: &[u8], date: &[u8]) {
    let (x, y, _) = home_clock_rect(posture, fb.w);
    let mut saved = home_band();
    for row in 0..home_band_h(posture) {
        for col in 0..HOME_BAND_W {
            let px = unsafe { core::ptr::read(saved) };
            fb.poke(x + col, y + row, px);
            unsafe { saved = saved.add(1) }
        }
    }
    draw_home_clock(fb, posture, clock, date);
}

/// How far below its resting place the welcome popup starts while it slides
/// up. The saved rect under the popup covers this travel as well.
pub const WELCOME_RISE: i32 = 24;

/// The welcome popup card's resting rect on a display `w` wide: centred near
/// the top, just below the top bar. The returned height includes the slide
/// travel below the resting place, so it is the whole area the popup touches.
pub fn welcome_rect(w: i32, _h: i32, posture: Posture) -> (i32, i32, i32, i32) {
    let cw = if w - 44 < 360 { w - 44 } else { 360 };
    let cw = if cw < 160 { 160 } else { cw };
    let ch = 80;
    let x = (w - cw) / 2;
    let y = top_h(posture) + 12;
    (x, y, cw, ch + WELCOME_RISE)
}

/// The welcome popup: a glass card with the identity wordmark, the clock and
/// the date, drawn `rise` pixels below its resting place and faded as a whole
/// by `alpha` (0..=255). The caller saves and restores the rect underneath.
pub fn welcome_popup(
    fb: &mut Fb,
    posture: Posture,
    name: &[u8],
    clock: &[u8],
    date: &[u8],
    rise: i32,
    alpha: u32,
) {
    if alpha == 0 {
        return;
    }
    let k = *theme_colors(Theme::Dark);
    let (x, y0, w, rh) = welcome_rect(fb.w, fb.h, posture);
    let h = rh - WELCOME_RISE;
    let y = y0 + rise;
    fb.panel(x, y, w, h, 20, k.win, alpha, k.line, alpha);
    atype_a(fb, x + 22, y + 16, name, Font::Display700, 22, k.fg, alpha);
    atype_a_r(fb, x + w - 22, y + 14, clock, Font::Display700, 26, k.fg, alpha);
    atype_a(fb, x + 22, y + 46, date, Font::Body500, 13, k.fg2, alpha);
    fb.rect_a(x + 22, y + 40, 28, 3, k.accent, alpha);
}

/// Height of the top bar for a posture -- the strip a live session must
/// repaint when only the clock changed.
pub fn top_bar_height(posture: Posture) -> i32 {
    top_h(posture)
}

/// Repaints ONLY the top bar with the current clock text. The bar is a
/// glass blend over the wallpaper, so the caller MUST restore the pixels
/// beneath the bar first (two blends would darken it more every
/// second); `crate::shell_live` saves exactly that band at session start.
pub fn repaint_top_bar(
    fb: &mut Fb,
    theme: Theme,
    posture: Posture,
    accent: Option<u32>,
) {
    let mut k = *theme_colors(theme);
    if let Some(a) = accent {
        k.accent = a;
        k.primary = a;
    }
    let (w, h) = (fb.w, top_h(posture));
    // OPAQUE, not another glass blend: the strip is a blend over a
    // wallpaper whose top row IS `DARK.w0`, so this is the bar's own
    // colour. Filling it lets a one-per-second clock repaint run
    // without darkening the bar each time.
    fb.rect(0, 0, w, h, overlay(DARK.w0, DARK.glass, GLASS_A));
    fb.rect_a(0, h - 1, w, 1, k.line, LINE_A);
    top_bar_body(fb, &k, posture, Some(BAR_TITLE));
}

/// `#top` -- glass bar, brand, app name, menus, chip, battery placeholder, clock.
fn top_bar(fb: &mut Fb, k: &Colors, posture: Posture, app: Option<&[u8]>) {
    let (w, h) = (fb.w, top_h(posture));
    fb.rect_a(0, 0, w, h, k.glass, GLASS_A);
    fb.rect_a(0, h - 1, w, 1, k.line, LINE_A);
    top_bar_body(fb, k, posture, app);
}

/// The bar's contents, over a strip that is already painted. Split out
/// so a live session can repaint the clock without re-blending the glass
/// underneath it.
fn top_bar_body(fb: &mut Fb, k: &Colors, posture: Posture, app: Option<&[u8]>) {
    let (w, h) = (fb.w, top_h(posture));
    let pad = if posture == Posture::Phone { 14 } else { 8 };
    let mut x = pad;
    if posture == Posture::Phone {
        // `#top .brand{order:2}` and `#clock{order:0}`: the status group comes
        // first on a phone (left-aligned), the brand is pushed to the right edge.
        let by = (h - 24) / 2;
        let chip = mode_name(posture);
        let chip_w = atype_w(chip, Font::Mono500, 11) + 12;
        fb.round_a(pad, (h - 16) / 2, chip_w, 16, 5, k.accent, SOFT_A);
        atype(fb, pad + 6, (h - 16) / 2 + 2, chip, Font::Mono500, 11, k.accent);
        let bat = b"N/A";
        atype(fb, pad + chip_w + 6, by + 5, bat, Font::Body500, 13, k.fg);
        let clock_live = clock_text();
        let clock: &[u8] = &clock_live;
        atype(
            fb,
            pad + chip_w + 6 + atype_w(bat, Font::Body500, 13) + 6,
            by + 5,
            clock,
            Font::Body500,
            13,
            k.fg,
        );
        let iy = (h - 18) / 2;
        icon(fb, Icon::Wave, w - pad - 18, iy, 18, k.accent);
        return;
    }

    // .tb.brand: 24px-high button with 9px side padding, 6px gap, 18px mark
    let brand_icon = posture != Posture::Console;
    let show_word = posture == Posture::Desktop || posture == Posture::Console;
    let by = (h - 24) / 2;
    if brand_icon {
        let iy = (h - 18) / 2;
        icon(fb, Icon::Wave, x + 9, iy, 18, k.accent);
        if show_word {
            atype(fb, x + 9 + 18 + 6, iy - 1, b"Nyrqis", Font::Display700, 14, k.fg);
            x += 9 + 18 + 6 + atype_w(b"Nyrqis", Font::Display700, 14) + 9;
        } else {
            x += 9 + 18 + 9;
        }
    }

    // .appname: 13/700 display; hidden on phone and console
    if posture == Posture::Desktop || posture == Posture::Tablet {
        let name = app.unwrap_or(b"Nyrqis");
        atype(fb, x + 4, by + 5, name, Font::Display700, 13, k.fg);
        x += 4 + atype_w(name, Font::Display700, 13) + 4;
    }

    // .menus (desktop and tablet only)
    if posture == Posture::Desktop || posture == Posture::Tablet {
        for label in [&b"Window"[..], &b"Mode"[..]] {
            let tw = atype_w(label, Font::Body500, 13);
            atype(fb, x + 9, by + 5, label, Font::Body500, 13, k.fg);
            x += tw + 18 + 2;
        }
    }

    status_group(fb, k, posture, x, w - pad);
}

/// The mock's `#statusBtn`: mode chip, battery placeholder, clock, right-aligned.
fn status_group(fb: &mut Fb, k: &Colors, posture: Posture, _left: i32, right_edge: i32) {
    let h = top_h(posture);
    let clock_live = clock_text();
    let clock: &[u8] = &clock_live;
    let bat = b"N/A";
    let chip = mode_name(posture);
    let chip_w = atype_w(chip, Font::Mono500, 11) + 12;
    let clock_w = atype_w(clock, Font::Body500, 13);
    let bat_w = atype_w(bat, Font::Body500, 13);
    let right = right_edge - 9; // .tb padding
    let clock_x = right - clock_w;
    let bat_x = clock_x - 6 - bat_w;
    let chip_x = bat_x - 6 - chip_w;
    // No load sampler exists yet, so the bar does not draw a fake load wave.
    // The brand icon and the phone's wave icon still carry the accent.

    // .chip: 10.5/500 mono, uppercase, .06em tracking, accent-soft, radius 5
    let chip_h = 16;
    let cy = (h - chip_h) / 2;
    // .chip has background accent-soft, i.e. the accent at 16%
    fb.round_a(chip_x, cy, chip_w, chip_h, 5, k.accent, SOFT_A);
    atype(fb, chip_x + 6, cy + 2, chip, Font::Mono500, 11, k.accent);

    let by = (h - 24) / 2;
    atype(fb, bat_x, by + 5, bat, Font::Body500, 13, k.fg);
    atype(fb, clock_x, by + 5, clock, Font::Body500, 13, k.fg);
}

/// The dock's metrics -- (tile, gap, padx, pady, bottom, radius) -- shared with
/// `home`, so the tablet's launcher panel can stop above the dock instead of
/// repeating the numbers and drifting from them.
fn dock_metrics(posture: Posture) -> (i32, i32, i32, i32, i32, i32) {
    if posture == Posture::Tablet {
        (50, 10, 12, 9, 14, 26)
    } else {
        (42, 6, 7, 7, 12, 20)
    }
}

/// The dock's top edge, from the same metrics `keel` paints with.
fn dock_top(h: i32, posture: Posture) -> i32 {
    let (tile, _, _, pady, bottom, _) = dock_metrics(posture);
    h - bottom - (pady * 2 + tile)
}

/// `#keel` -- the glass dock: launcher, hairline separator, six app tiles.
fn keel(fb: &mut Fb, k: &Colors, posture: Posture, active: Option<usize>) {
    let (w, h) = (fb.w, fb.h);
    let tablet = posture == Posture::Tablet;
    let (tile, gap, padx, pady, bottom, radius) = dock_metrics(posture);
    let tr = if tablet { 15 } else { 12 };
    let sep = 1;
    let n = APPS.len() as i32;
    // Launcher tile, separator, then n tiles with gaps only BETWEEN them. The old
    // form added a gap after the last tile too, so the dock's right padding was
    // `padx + gap` (13px) against the stylesheet's 7px on the left -- the tiles
    // sat 6px off-centre inside a panel that looked right-edged.
    let pw = padx * 2 + tile + gap + sep + gap + tile * n + gap * (n - 1);
    let ph = pady * 2 + tile;
    let px = (w - pw) / 2;
    let py = h - bottom - ph;
    fb.panel(px, py, pw, ph, radius, k.glass, GLASS_A, k.line, LINE_A);

    let mut x = px + padx;
    // launcher tile: accent, apps glyph in accent-fg
    fb.round(x, py + pady, tile, tile, tr, k.accent);
    icon(fb, Icon::Apps, x + tile / 2 - 9, py + pady + tile / 2 - 9, 18, k.accent_fg);
    x += tile + gap;
    // separator
    fb.rect_a(x, py + pady + (tile - 28) / 2, sep, 28, k.line, LINE_A);
    x += sep + gap;

    for (i, a) in APPS.iter().enumerate() {
        let ty = py + pady;
        fb.round(x, ty, tile, tile, tr, a.col);
        // the tile's own top highlight: inset 0 1px 0 rgba(255,255,255,.28)
        fb.top_edge(x, ty, tile, tile, tr, 0xffffff, 40);
        icon(fb, a.icon, x + tile / 2 - 9, ty + tile / 2 - 9, 18, 0xffffff);
        // running / active dot under the tile, inside the panel's bottom padding
        // (4px below the tile + 4px tall = the 7px padding, not 2px past it)
        if active == Some(i) {
            fb.round(x + tile / 2 - 8, ty + tile + 2, 16, 4, 2, k.accent);
        } else if i == 3 {
            // Notes is open at boot (it is one of the three start windows)
            fb.circle(x + tile / 2, ty + tile + 6, 2, k.fg2);
        }
        x += tile + gap;
    }
}

fn win_frame(fb: &mut Fb, k: &Colors, x: i32, y: i32, w: i32, h: i32, app: usize, snap_open: bool) -> i32 {
    let a = &APPS[app];
    // .win: dark win surface, 1px line, radius 12, shadow (approximated by two
    // soft passes below the rect -- a blurred shadow is a second pass the
    // framebuffer does not have; recorded as a limit)
    for i in 0..3 {
        let g = 6 + i * 8;
        fb.round_a(x - g / 2, y + 6 + i * 4, w + g, h + g, 12 + g / 2, 0x000000, 14);
    }
    fb.round(x, y, w, h, 12, k.win);
    // .wbar: 36px, win-bar, icon 18 radius 5, title 12/700 display, controls.
    // The bar is inset by the border's 1px: painting it over the full box erased
    // the window's border along the whole top edge (the left, right and bottom
    // edges kept theirs), so the outline stopped at the title bar.
    fb.round(x + 1, y + 1, w - 2, 35, 11, k.win_bar);
    fb.rect(x + 1, y + 19, w - 2, 17, k.win_bar);
    fb.rect_a(x + 1, y + 35, w - 2, 1, k.line, LINE_A);
    fb.edge(x, y, w, h, 12, k.line, LINE_A);
    fb.round(x + 12, y + 9, 18, 18, 5, a.col);
    icon(fb, a.icon, x + 12 + 4, y + 9 + 4, 10, 0xffffff);
    atype(fb, x + 12 + 18 + 8, y + 11, a.name, Font::Display700, 12, k.fg);

    // .wctl: 30x26 buttons at y+5 with 6px radius, right aligned, 2px gap. A
    // 12px glyph centres in 26px at y+12, not at the button's top edge.
    let mut cx = x + w - 6 - 30;
    icon(fb, Icon::Close, cx + 9, y + 12, 12, k.fg);
    cx -= 2 + 30;
    icon(fb, Icon::Max, cx + 9, y + 12, 12, k.fg);
    cx -= 2 + 30;
    icon(fb, Icon::Min, cx + 9, y + 12, 12, k.fg);

    // .snap popover under the maximise button when open
    if snap_open {
        let sy = y + 26;
        let sx = x + w - 6 - 30 - 2 - 30 - 120;
        fb.panel(sx, sy, 132, 38, 10, k.glass, GLASS_A, k.line, LINE_A);
        for i in 0..3 {
            let bx = sx + 6 + i * 42;
            fb.round(bx, sy + 6, 38, 26, 5, k.field);
            let (ax, aw) = match i {
                0 => (bx + 3, 17),
                1 => (bx + 18, 17),
                _ => (bx + 3, 32),
            };
            fb.round(ax, sy + 9, aw, 20, 2, k.accent);
        }
    }
    y + 36
}

fn draw_wrapped_text(
    fb: &mut Fb,
    x: i32,
    mut y: i32,
    max_w: i32,
    bottom: i32,
    text: &[u8],
    font: Font,
    px: i32,
    line_h: i32,
    color: u32,
) {
    // Greedy byte wrapping measured with the same atlas advances the draw
    // uses, so live file text stays inside the window instead of guessing a
    // fixed character count for a proportional face.
    for raw in text.split(|&b| b == b'\n') {
        if raw.is_empty() {
            y += line_h;
            if y + px > bottom {
                return;
            }
            continue;
        }
        let mut start = 0usize;
        while start < raw.len() {
            let mut end = start + 1;
            while end < raw.len() && atype_w(&raw[start..=end], font, px) <= max_w {
                end += 1;
            }
            if y + px > bottom {
                return;
            }
            atype(fb, x, y, &raw[start..end], font, px, color);
            y += line_h;
            start = end;
        }
    }
}

fn notes_body(fb: &mut Fb, k: &Colors, x: i32, y: i32, w: i32, h: i32) {
    fb.rect(x, y, w, h, k.win);
    let tx = x + 18;
    let max_w = (w - 36).max(40);
    let bottom = y + h - 12;
    #[cfg(target_os = "none")]
    {
        match crate::memfs::read(b"notes.txt") {
            Ok(data) => {
                draw_wrapped_text(
                    fb,
                    tx,
                    y + 16,
                    max_w,
                    bottom,
                    &data,
                    Font::Body400,
                    15,
                    24,
                    k.fg,
                );
            }
            Err(_) => {
                draw_wrapped_text(
                    fb,
                    tx,
                    y + 16,
                    max_w,
                    bottom,
                    b"No notes in memory.\n\nPress F2 to open the file console.\nSave one with:\nsave notes.txt your text\nIt will show up in this window.",
                    Font::Body400,
                    15,
                    24,
                    k.fg,
                );
            }
        }
    }
    #[cfg(not(target_os = "none"))]
    {
        draw_wrapped_text(
            fb,
            tx,
            y + 16,
            max_w,
            bottom,
            b"Host preview.\nThe kernel shows notes.txt from its in-memory filesystem here.",
            Font::Body400,
            15,
            24,
            k.fg,
        );
    }
}

fn terminal_body(fb: &mut Fb, k: &Colors, x: i32, y: i32, w: i32, h: i32) {
    fb.rect(x, y, w, h, k.term_bg);
    let tx = x + 12;
    let mut ty = y + 10;
    #[cfg(target_os = "none")]
    {
        let used_kb = crate::memory::heap::used_bytes() / 1024;
        let total_kb = crate::memory::heap::HEAP_SIZE_BYTES / 1024;
        let platform = crate::platform_mode::current().as_str();
        let mode = crate::device_mode::current().as_str();
        let ticks = crate::idt::timer_ticks();
        let files = crate::memfs::list().len();
        let bytes = crate::memfs::total_bytes();
        let lines = [
            String::from("Nyrqis live shell (tty0)"),
            format!("identity {} -- mode {}", platform, mode),
            format!("heap {} / {} KB used", used_kb, total_kb),
            format!("memory files {} -- {} byte(s)", files, bytes),
            format!("timer {} tick(s) since boot", ticks),
            String::new(),
            String::from("F2 opens the file console;"),
            String::from("type help there for commands."),
            String::from("Keys 1..5 switch identity."),
            String::from("Ctrl+Alt+Del reboot  Ctrl+Alt+P off."),
        ];
        for line in lines.iter() {
            atype(fb, tx, ty, line.as_bytes(), Font::Mono400, 13, k.term_fg);
            ty += 19;
            if ty > y + h - 24 {
                break;
            }
        }
    }
    #[cfg(not(target_os = "none"))]
    {
        let lines: [&[u8]; 6] = [
            b"Nyrqis shell (host preview)",
            b"The kernel shows live heap, file and timer values here.",
            b"",
            b"Press F2 for the file console in the live session.",
            b"Type help there for commands.",
            b"Keys 1..5 switch identity.",
        ];
        for line in lines {
            atype(fb, tx, ty, line, Font::Mono400, 13, k.term_fg);
            ty += 19;
            if ty > y + h - 24 {
                break;
            }
        }
    }
    // the prompt row: warm "$" then input with its caret
    let py = ty + 2;
    atype(fb, tx, py, b"nyrqis ~", Font::Mono400, 13, k.warm);
    let px = tx + atype_w(b"nyrqis ~", Font::Mono400, 13) + 6;
    atype(fb, px, py, b"$", Font::Mono400, 13, k.warm);
    fb.rect(px + 12, py + 2, 8, 15, k.term_fg);
}

fn draw_monitor_cards(
    fb: &mut Fb,
    k: &Colors,
    x: i32,
    y: i32,
    cw: i32,
    cards: &[(&[u8], &[u8], u32)],
) {
    for (i, (title, value, fill)) in cards.iter().enumerate() {
        let cx = x + 14 + (i as i32 % 2) * (cw + 14);
        let cy = y + 14 + (i as i32 / 2) * 96;
        fb.round(cx, cy, cw, 82, 12, k.field);
        fb.frame(cx, cy, cw, 82, 12, k.line, LINE_A, k.field);
        atype(fb, cx + 12, cy + 10, title, Font::Mono400, 11, k.fg2);
        atype(fb, cx + 12, cy + 28, value, Font::Display700, 26, k.fg);
        fb.round(cx + 12, cy + 66, cw - 24, 8, 4, k.win_bar);
        fb.round(cx + 12, cy + 66, (cw - 24) * *fill as i32 / 100, 8, 4, k.accent);
    }
}

fn draw_monitor_table(
    fb: &mut Fb,
    k: &Colors,
    x: i32,
    y: i32,
    w: i32,
    h: i32,
    rows: &[(&[u8], &[u8], &[u8], &[u8], u32)],
) {
    let mut ty = y + 14 + 96 * 2 + 6;
    let cols = [x + 14, x + 74, x + 150, x + w - 90];
    for (i, header) in [&b"METRIC"[..], b"DETAIL", b"STATE", b"VALUE"].iter().enumerate() {
        atype(fb, cols[i], ty, header, Font::Mono500, 11, k.fg2);
    }
    ty += 20;
    for (metric, detail, state, value, color) in rows {
        atype(fb, cols[0], ty, metric, Font::Body400, 14, k.fg);
        atype(fb, cols[1], ty, detail, Font::Body400, 14, k.fg);
        atype(fb, cols[2], ty, state, Font::Body600, 13, *color);
        atype(fb, cols[3], ty, value, Font::Body400, 14, k.fg);
        fb.rect_a(x + 14, ty + 20, w - 28, 1, k.line, LINE_A);
        ty += 24;
        if ty > y + h - 20 {
            break;
        }
    }
}

fn monitor_body(fb: &mut Fb, k: &Colors, x: i32, y: i32, w: i32, h: i32) {
    fb.rect(x, y, w, h, k.win);
    let cw = (w - 28 - 14) / 2;
    #[cfg(target_os = "none")]
    {
        let heap_used = crate::memory::heap::used_bytes();
        let heap_total = crate::memory::heap::HEAP_SIZE_BYTES.max(1);
        let entries = crate::memfs::list();
        let file_bytes = crate::memfs::total_bytes();
        let (tasks, live, blocked, _done) =
            crate::experimental::scheduler::lifecycle_summary();
        let heap_pct = (heap_used.saturating_mul(100) / heap_total).min(100) as u32;
        let files_pct = (entries
            .len()
            .saturating_mul(100)
            / crate::memfs::MAX_FILES.max(1))
        .min(100) as u32;
        let task_pct = if tasks > 0 {
            (live.saturating_mul(100) / tasks).min(100) as u32
        } else {
            0
        };
        let heap_value = format!("{} KB", heap_used / 1024);
        let heap_free = format!("{} KB", heap_total.saturating_sub(heap_used) / 1024);
        let files_value = format!("{}", entries.len());
        let file_bytes_value = format!("{} B", file_bytes);
        let tasks_value = format!("{}", tasks);
        let blocked_value = format!("{}", blocked);
        let cards: [(&[u8], &[u8], u32); 3] = [
            (b"HEAP", heap_value.as_bytes(), heap_pct),
            (b"FILES", files_value.as_bytes(), files_pct),
            (b"TASKS", tasks_value.as_bytes(), task_pct),
        ];
        draw_monitor_cards(fb, k, x, y, cw, &cards);
        let rows: [(&[u8], &[u8], &[u8], &[u8], u32); 4] = [
            (b"heap", b"used", b"live", heap_value.as_bytes(), k.ok),
            (b"heap", b"free", b"ready", heap_free.as_bytes(), k.fg2),
            (
                b"files",
                b"bytes",
                if entries.is_empty() { b"empty" } else { b"stored" },
                file_bytes_value.as_bytes(),
                if entries.is_empty() { k.fg2 } else { k.ok },
            ),
            (
                b"tasks",
                b"blocked",
                b"live",
                blocked_value.as_bytes(),
                if blocked > 0 { k.warm } else { k.fg2 },
            ),
        ];
        draw_monitor_table(fb, k, x, y, w, h, &rows);
    }
    #[cfg(not(target_os = "none"))]
    {
        let cards: [(&[u8], &[u8], u32); 3] = [
            (b"HEAP", b"0 KB", 0),
            (b"FILES", b"0", 0),
            (b"TASKS", b"0", 0),
        ];
        draw_monitor_cards(fb, k, x, y, cw, &cards);
        let rows: [(&[u8], &[u8], &[u8], &[u8], u32); 4] = [
            (b"heap", b"used", b"preview", b"0 KB", k.fg2),
            (b"heap", b"free", b"preview", b"0 KB", k.fg2),
            (b"files", b"bytes", b"preview", b"0 B", k.fg2),
            (b"tasks", b"blocked", b"preview", b"0", k.fg2),
        ];
        draw_monitor_table(fb, k, x, y, w, h, &rows);
    }
}

fn window(fb: &mut Fb, k: &Colors, x: i32, y: i32, w: i32, h: i32, app: usize, snap_open: bool) {
    let by = win_frame(fb, k, x, y, w, h, app, snap_open);
    let bh = h - 36;
    match app {
        3 => notes_body(fb, k, x + 1, by, w - 2, bh - 1),
        0 => terminal_body(fb, k, x + 1, by, w - 2, bh - 1),
        2 => monitor_body(fb, k, x + 1, by, w - 2, bh - 1),
        _ => fb.rect(x + 1, by, w - 2, bh - 1, k.win),
    }
}

/// The three desktop windows in paint order (Notes, Terminal, Monitor):
/// start(): notes at 5% W / y 30, terminal at 12% W / 36% H, monitor at
/// max(20, W-620) / 46. Sizes are the apps' own.
fn desktop_windows(w: i32, h: i32, t: i32) -> [(i32, i32, i32, i32); 3] {
    let nw = 500.min(w - 40);
    let nh = 360.min(h - t - 60);
    let tx = w * 12 / 100;
    let tw = 580.min(w - tx - 24);
    let th = 380.min(h - t - h * 36 / 100 - 20);
    let mx = 20.max(w - 620);
    let mw = 580.min(w - mx - 20);
    let mh = 430.min(h - t - 46 - 90);
    [
        (w * 5 / 100, t + 30, nw, nh),
        (tx, t + h * 36 / 100, tw, th),
        (mx, t + 46, mw, mh),
    ]
}

/// The inner body of a desktop window (below its 36px title bar): the only
/// part that reads live files or system state.
fn desktop_body_rect(rect: (i32, i32, i32, i32)) -> (i32, i32, i32, i32) {
    (rect.0 + 1, rect.1 + 36, rect.2 - 2, rect.3 - 37)
}

/// Geometry of the home screen's Recent Files block: (left, header top,
/// inner width). Only the tablet and phone postures draw it.
fn recents_geom(posture: Posture, w: i32, t: i32) -> Option<(i32, i32, i32)> {
    let phone = posture == Posture::Phone;
    let panel = posture == Posture::Tablet;
    if !phone && !panel {
        return None;
    }
    let panel_w = if phone { w } else { (w - 44).min(880) };
    let px = (w - panel_w) / 2;
    let inner = if phone { w - 28 } else { panel_w - 44 };
    let py = t + 22;
    let clock_px = home_clock_px(posture);
    let gy = py + if phone { clock_px + 92 } else { clock_px + 46 };
    let (cols, tile) = if phone { (4, 54) } else { ((inner / 104).max(1), 68) };
    let rows = (APPS.len() as i32 + cols - 1) / cols;
    let gx = if phone { px + 14 } else { px + 22 };
    Some((gx, gy + rows * (tile + 46) + 10, inner))
}

const RECENT_ROW_H: i32 = 34;
const RECENT_ROWS_H: i32 = 3 * RECENT_ROW_H;
const RECENT_BAND_MAX_W: usize = 1024;
static mut RECENT_BAND: [u32; RECENT_BAND_MAX_W * RECENT_ROWS_H as usize] =
    [0; RECENT_BAND_MAX_W * RECENT_ROWS_H as usize];
/// (left, top of the entries rows, saved width) of the last home render.
static mut RECENT_GEOM: (i32, i32, i32) = (0, 0, 0);

fn recent_band() -> *mut u32 {
    core::ptr::addr_of_mut!(RECENT_BAND) as *mut u32
}

/// Saves the background under the Recent Files entries before they are drawn,
/// so a later file change can repaint just that block without a full render.
fn save_recent_band(fb: &Fb, x: i32, rec_y: i32, inner: i32) {
    let y = rec_y + 24;
    let width = inner.clamp(0, RECENT_BAND_MAX_W as i32);
    let mut out = recent_band();
    for row in 0..RECENT_ROWS_H {
        for col in 0..width {
            let px = fb.peek(x + col, y + row);
            unsafe {
                core::ptr::write(out, px);
                out = out.add(1);
            }
        }
    }
    unsafe {
        RECENT_GEOM = (x, y, width);
    }
}

fn draw_recent_entries(fb: &mut Fb, k: &Colors, gx: i32, rec_y: i32, inner: i32) {
    #[cfg(target_os = "none")]
    {
        let entries = crate::memfs::list();
        if entries.is_empty() {
            atype(
                fb,
                gx + 10,
                rec_y + 24 + 7,
                b"no files in memory -- F2 opens the console",
                Font::Body400,
                14,
                k.fg2,
            );
        } else {
            for (i, entry) in entries.iter().rev().take(3).enumerate() {
                let ry = rec_y + 24 + i as i32 * RECENT_ROW_H;
                atype(fb, gx + 10, ry + 7, &entry.name, Font::Body400, 14, k.fg);
                let size = format!("{} B", entry.len);
                atype_r(
                    fb,
                    gx + inner - 10,
                    ry + 9,
                    size.as_bytes(),
                    Font::Mono400,
                    11,
                    k.fg2,
                );
            }
        }
    }
    #[cfg(not(target_os = "none"))]
    {
        let _ = inner;
        atype(
            fb,
            gx + 10,
            rec_y + 24 + 7,
            b"host preview -- no live files",
            Font::Body400,
            14,
            k.fg2,
        );
    }
}

/// `#home .hpanel` -- the launcher lattice.
///
/// Returns the lattice it composed -- (columns, rows, tiles) -- so the caller
/// reports what was drawn instead of re-deriving it from the width (the old
/// report claimed nine columns on the tablet while the layout drew eight).
fn home(fb: &mut Fb, k: &Colors, posture: Posture, t: i32) -> (i32, i32, i32) {
    let (w, h) = (fb.w, fb.h);
    let console = posture == Posture::Console;
    let phone = posture == Posture::Phone;
    // Only the tablet floats its launcher on a panel; the phone and the console
    // card row are full-bleed. (The phone once took the 880px panel width while
    // `inner` was `w - 28`, which sized four columns against 996px and pushed
    // the recents' right-aligned column past the screen edge.)
    let panel = posture == Posture::Tablet;
    let panel_w = if console || phone { w } else { (w - 44).min(880) };
    let px = if console { 0 } else { (w - panel_w) / 2 };
    let gutter = if console { 44 } else { 22 };
    let py = if console { t } else { t + 22 };
    if panel {
        // The panel wraps the lattice and stops one content gutter above the
        // dock; a vertically centred 88% box would run ~37px under it, and two
        // glass surfaces are never drawn into each other.
        let ph = dock_top(h, posture) - 22 - py;
        fb.panel(px, py, panel_w, ph, 24, k.glass, GLASS_A, k.line, LINE_A);
    }
    let inner = if phone { w - 28 } else { panel_w - 44 };

    // .hhead: 40px display clock, date under it, search field to the right.
    // The bar's clock is the same reading: `HH:MM`, without the seconds the
    // bar keeps, and the date line follows it once a session has set one.
    let (clock_px, clock_x, clock_y) = {
        let (x, y, px_size) = home_clock_rect(posture, w);
        (px_size, x, y)
    };
    let clock_home: alloc::vec::Vec<u8> = clock_text().into_iter().take(5).collect();
    // Before the clock's glyphs land: keep the corner a live session draws back
    // over when only the minute changed.
    save_home_band(fb, posture, clock_x, clock_y);
    atype(fb, clock_x, clock_y, &clock_home, Font::Display700, clock_px, k.fg);
    let cw = atype_w(&clock_home, Font::Display700, clock_px);
    let date_home = home_date_text();
    let date: &[u8] = if date_home.is_empty() {
        b"Thursday 21 November"
    } else {
        &date_home
    };
    atype(fb, clock_x, clock_y + clock_px + 6, date, Font::Body500, 13, k.fg2);
    if posture != Posture::Console {
        let (qw, qx, qy) = if posture == Posture::Phone {
            (inner, px + 14, py + clock_px + 44)
        } else {
            let qw = inner.min(320) - cw - 40;
            (qw, px + panel_w - 22 - qw, py + clock_px - 38)
        };
        fb.round(qx, qy, qw, 38, 19, k.field);
        fb.frame(qx, qy, qw, 38, 19, k.line, LINE_A, k.field);
        atype(fb, qx + 14, qy + 8, b"F2 console", Font::Body400, 14, k.fg2);
    }

    // .grid: 6 app tiles. desktop 88px min columns, tablet 104, phone 4 columns,
    // console a horizontal row of 210x270 cards.
    let gy = py + match posture {
        Posture::Console => clock_px + 92,
        Posture::Phone => clock_px + 92,
        _ => clock_px + 46,
    };
    if console {
        // A horizontal row of 210x270 cards, as many as fit; the rest are cut.
        let (card_w, card_h, gap) = (210, 270, 22);
        let mut drawn = 0;
        for (i, a) in APPS.iter().enumerate() {
            let cx = gutter + i as i32 * (card_w + gap);
            if cx + card_w > w {
                break;
            }
            fb.round(cx, gy, card_w, card_h, 26, k.win);
            fb.frame(cx, gy, card_w, card_h, 26, k.line, LINE_A, k.win);
            fb.round(cx + 16, gy + 22, 96, 96, 26, a.col);
            icon(fb, a.icon, cx + 16 + 30, gy + 22 + 30, 36, 0xffffff);
            atype(fb, cx + 16, gy + card_h - 52, a.name, Font::Display700, 22, k.fg);
            atype(fb, cx + 16, gy + card_h - 24, b"READY", Font::Mono500, 11, k.fg2);
            drawn += 1;
        }
        return (drawn, 1, drawn);
    }

    // A phone is four fixed columns; a tablet is as many 104px columns as its
    // panel holds, with the wider posture's 68px tiles and 20px corners. (The
    // console has returned above and the desktop arranges windows instead.) The
    // phone's lattice is inset 14px, which is what `inner = w - 28` assumes;
    // 22px there left the first column 8px right of the search field.
    let (cols, tile, tr, isz, gx) = if phone {
        (4, 54, 17, 26, px + 14)
    } else {
        ((inner / 104).max(1), 68, 20, 30, px + 22)
    };
    let cell_w = inner / cols;
    let rows = (APPS.len() as i32 + cols - 1) / cols;
    for (i, a) in APPS.iter().enumerate() {
        let col = i as i32 % cols;
        let row = i as i32 / cols;
        // Tablet: the lattice is a centred block. The 104px column minimum
        // yields eight columns, so six tiles would hug the panel's left gutter
        // with two empty columns of dead space on the right. A phone keeps CSS
        // grid's left-aligned partial row (its last row is two of four).
        let start = if panel {
            let row_items = (APPS.len() as i32 - row * cols).min(cols);
            gx + (inner - row_items * cell_w) / 2
        } else {
            gx
        };
        let cx = start + col * cell_w;
        let cy = gy + row * (tile + 46);
        let tile_x = cx + (cell_w - tile) / 2;
        fb.round(tile_x, cy, tile, tile, tr, a.col);
        fb.top_edge(tile_x, cy, tile, tile, tr, 0xffffff, 40);
        icon(fb, a.icon, tile_x + tile / 2 - isz / 2, cy + tile / 2 - isz / 2, isz, 0xffffff);
        atype_c(fb, cx + cell_w / 2, cy + tile + 7, a.name, Font::Body500, 12, k.fg);
    }

    // .hrec: "Recent files" with three entries
    // One row pitch per row the grid actually drew. The old form reserved two
    // rows always, so on the tablet -- one row of six -- RECENT FILES floated a
    // phantom row (151px) below the labels.
    let Some((rgx, rec_y, rinner)) = recents_geom(posture, w, t) else {
        return (cols, rows, APPS.len() as i32);
    };
    save_recent_band(fb, rgx, rec_y, rinner);
    atype(fb, rgx, rec_y, b"RECENT FILES", Font::Mono500, 11, k.fg2);
    draw_recent_entries(fb, k, rgx, rec_y, rinner);
    (cols, rows, APPS.len() as i32)
}

/// `#hints` -- console hint bar.
fn hints(fb: &mut Fb, k: &Colors) {
    let (w, h) = (fb.w, fb.h);
    let y = h - 52;
    fb.rect_a(0, y, w, 52, k.glass, GLASS_A);
    fb.rect_a(0, y, w, 1, k.line, LINE_A);
    let items: [(&[u8], &[u8]); 4] = [(b"A", b"Open"), (b"B", b"Back"), (b"Y", b"Controls"), (b"", b"Home")];
    // Four items, gaps only BETWEEN them: the bar used to be 28px wider than it
    // painted, so it sat 14px left of centre on every console boot.
    let mut total = 0;
    for (_, l) in items {
        total += 24 + 8 + atype_w(l, Font::Mono500, 12) + 28;
    }
    total -= 28;
    let mut x = (w - total) / 2;
    for (b, l) in items {
        fb.circle(x + 12, y + 26, 12, k.accent);
        if b.is_empty() {
            for r in 0..3 {
                fb.rect(x + 7, y + 22 + r * 4, 11, 2, k.accent_fg);
            }
        } else {
            atype_c(fb, x + 12, y + 18, b, Font::Mono500, 11, k.accent_fg);
        }
        atype(fb, x + 32, y + 19, l, Font::Mono500, 12, k.fg2);
        x += 24 + 8 + atype_w(l, Font::Mono500, 12) + 28;
    }
}

fn gesture(fb: &mut Fb, k: &Colors) {
    let (w, h) = (fb.w, fb.h);
    let x = w / 2 - 60;
    let y = h - 7 - 22;
    fb.round_a(x + 10, y + 9, 100, 5, 3, k.fg, 140);
}

/// `#boot` -- the mock's boot console, kept as the locked screen: it is a screen
/// the mock really draws, and it is what a session with no owner can show.
fn boot_screen(fb: &mut Fb) {
    let (w, h) = (fb.w, fb.h);
    fb.rect(0, 0, w, h, 0x071319);
    // The boot log is a terminal grid, so it is composed from its parts instead
    // of hand-padded literals: the label owns columns 0-9, the figure is
    // right-aligned in 11-12 (so `4` and `46` share an edge), then `MB` at 14 and
    // `ok` at 20. A literal cannot hold that grid -- `compositor` is two
    // characters wider than `init` and its `ok` sat 23px left of the rest, while
    // the widest labels ran into the figure.
    let rows: [(&[u8], &[u8]); 6] = [
        (b"init", b"4"),
        (b"compositor", b"46"),
        (b"inputd", b"6"),
        (b"netd", b"14"),
        (b"audiod", b"9"),
        (b"storaged", b"11"),
    ];
    atype(fb, 24, 24, b"keel 0.9.2  (tty0)", Font::Mono400, 13, 0xf0b84a);
    let mut y = 24 + 19 * 2;
    for (label, mb) in rows {
        let mut line = [b' '; 22];
        line[..label.len()].copy_from_slice(label);
        line[13 - mb.len()..13].copy_from_slice(mb);
        line[14..16].copy_from_slice(b"MB");
        line[20..22].copy_from_slice(b"ok");
        atype(fb, 24, y, &line, Font::Mono400, 13, 0x9fd9d4);
        y += 19;
    }
    y += 19;
    atype(fb, 24, y, b"mount /home  ok", Font::Mono400, 13, 0x9fd9d4);
    y += 19;
    atype(fb, 24, y, b"shell: nyrqis 4 postures", Font::Mono400, 13, 0x9fd9d4);
    y += 19;
    atype(fb, 24, y, b"ready.", Font::Mono400, 13, 0xf0b84a);
}

/// What the render actually composed: the size class it chose, and its lattice --
/// the columns and rows it used and the tiles or cards it placed. `home` returns
/// these while drawing, so the report cannot drift from the layout the way a
/// second derivation from the width did.
pub struct Info {
    pub class: SizeClass,
    pub cols: i32,
    pub rows: i32,
    pub tiles: i32,
}

pub fn size_class(w: i32) -> SizeClass {
    if w < 640 {
        SizeClass::Compact
    } else if w < 1040 {
        SizeClass::Medium
    } else {
        SizeClass::Expanded
    }
}

/// Bounding rects of every live panel that reads memory files or system state:
/// (name, Some(x, y, w, h)) when the posture shows it, otherwise None.
/// The live session publishes these so the boot gate can compare exactly the
/// pixels a panel repaint is meant to change.
pub fn live_panel_rects(
    posture: Posture,
    w: i32,
    h: i32,
) -> [(&'static str, Option<(i32, i32, i32, i32)>); 4] {
    let t = top_h(posture);
    let (notes, terminal, monitor) = if posture == Posture::Desktop {
        let rects = desktop_windows(w, h, t);
        let nb = desktop_body_rect(rects[0]);
        // The part of the Notes body that no later window (Terminal below,
        // Monitor to the right) paints over, so a screenshot diff sees only
        // the Notes text.
        let nw = (rects[2].0 - nb.0).clamp(1, nb.2);
        let nh = (rects[1].1 - nb.1).clamp(1, nb.3);
        (
            Some((nb.0, nb.1, nw, nh)),
            Some(desktop_body_rect(rects[1])),
            Some(desktop_body_rect(rects[2])),
        )
    } else {
        (None, None, None)
    };
    let recents = recents_geom(posture, w, t)
        .map(|(gx, rec_y, inner)| (gx, rec_y + 24, inner, RECENT_ROWS_H));
    [
        ("notes", notes),
        ("terminal", terminal),
        ("monitor", monitor),
        ("recents", recents),
    ]
}

/// Redraws one desktop panel body in paint order: 0 = Notes, 1 = Terminal,
/// 2 = Monitor. The body is opaque across its whole rect, so the caller can
/// draw it straight onto the framebuffer surface and then apply the scan-out
/// order to the returned rect before the next (possibly overlapping) panel.
/// Returns None for other postures or an index out of range.
pub fn repaint_desktop_panel(
    surface: &mut Fb,
    theme: Theme,
    posture: Posture,
    identity: Option<(&[u8], u32)>,
    index: usize,
) -> Option<(i32, i32, i32, i32)> {
    if posture != Posture::Desktop || index > 2 {
        return None;
    }
    let mut k = *theme_colors(theme);
    if let Some((_, accent)) = identity {
        k.accent = accent;
        k.primary = accent;
    }
    let rects = desktop_windows(surface.w, surface.h, top_h(posture));
    let rect = rects[index];
    let (bx, by, bw, bh) = desktop_body_rect(rect);
    match index {
        0 => notes_body(surface, &k, bx, by, bw, bh),
        1 => terminal_body(surface, &k, bx, by, bw, bh),
        _ => monitor_body(surface, &k, bx, by, bw, bh),
    }
    Some((bx, by, bw, bh))
}

/// Repaints only the home screen's Recent Files entries from current memory
/// files: restores the saved background under that block, then draws the
/// entries again. Writes logical pixels straight into `fb`; the caller must
/// apply the scan-out order to the returned rect. Returns None when the
/// posture has no Recent Files block or it was never saved.
pub fn repaint_home_recents(
    fb: &mut Fb,
    theme: Theme,
    posture: Posture,
    identity: Option<(&[u8], u32)>,
) -> Option<(i32, i32, i32, i32)> {
    if posture != Posture::Tablet && posture != Posture::Phone {
        return None;
    }
    let (x, y, width) = unsafe { RECENT_GEOM };
    if width <= 0 || x < 0 || y < 0 || x + width > fb.w || y + RECENT_ROWS_H > fb.h {
        return None;
    }
    let mut k = *theme_colors(theme);
    if let Some((_, accent)) = identity {
        k.accent = accent;
        k.primary = accent;
    }
    let mut saved = recent_band();
    for row in 0..RECENT_ROWS_H {
        for col in 0..width {
            let px = unsafe { core::ptr::read(saved) };
            fb.poke(x + col, y + row, px);
            unsafe {
                saved = saved.add(1);
            }
        }
    }
    draw_recent_entries(fb, &k, x, y - 24, width);
    Some((x, y, width, RECENT_ROWS_H))
}

pub fn render(fb: &mut Fb, theme: Theme) -> Info {
    render_posture(fb, theme, Posture::Desktop)
}

pub fn render_posture(fb: &mut Fb, theme: Theme, posture: Posture) -> Info {
    render_named(fb, theme, posture, None)
}

/// Renders the shell as a session identity wears it. The mock has one identity,
/// Nyrqis, so an identity can only change the accent and the name chip; the
/// layout is untouched. This keeps the kernel's five personas speaking through
/// one shell instead of painting a second one.
pub fn render_named(
    fb: &mut Fb,
    theme: Theme,
    posture: Posture,
    identity: Option<(&[u8], u32)>,
) -> Info {
    let mut k = *theme_colors(theme);
    if let Some((_, accent)) = identity {
        k.accent = accent;
        k.primary = accent;
    }
    let (w, h) = (fb.w, fb.h);
    let class = size_class(w);
    wallpaper(fb, &k);
    top_bar(fb, &k, posture, Some(BAR_TITLE));
    let t = top_h(posture);

    let (cols, rows, tiles) = match posture {
        Posture::Desktop => {
            let rects = desktop_windows(w, h, t);
            for (i, app) in [3usize, 0, 2].iter().enumerate() {
                let r = rects[i];
                window(fb, &k, r.0, r.1, r.2, r.3, *app, false);
            }
            keel(fb, &k, posture, Some(3));
            // A window arrangement, not a lattice: nothing to report as one.
            (0, 0, 0)
        }
        Posture::Tablet => {
            // home paints the tablet's floating panel itself, and reports the
            // lattice it drew.
            let lattice = home(fb, &k, posture, t);
            keel(fb, &k, posture, Some(3));
            lattice
        }
        Posture::Phone => {
            let lattice = home(fb, &k, posture, t);
            gesture(fb, &k);
            lattice
        }
        Posture::Console => {
            let lattice = home(fb, &k, posture, t);
            hints(fb, &k);
            lattice
        }
    };

    Info { class, cols, rows, tiles }
}

pub fn render_lockscreen(fb: &mut Fb, _theme: Theme) -> Info {
    boot_screen(fb);
    Info { class: size_class(fb.w), cols: 0, rows: 0, tiles: 0 }
}

/// FNV-1a over every 13th pixel: the boot proof that a render is deterministic
/// and that two postures are different pictures.
pub fn hash(fb: &Fb) -> u32 {
    let mut h = 0x811c_9dc5u32;
    let (w, hh) = (fb.w, fb.h);
    let mut idx = 0i32;
    let total = w * hh;
    while idx < total {
        let x = idx % w;
        let y = idx / w;
        for b in fb.peek(x, y).to_le_bytes() {
            h ^= b as u32;
            h = h.wrapping_mul(0x0100_0193);
        }
        idx += 13;
    }
    h
}

/// The tree's 5x7 glyph table: still the kernel's console font
/// (`device_mode::draw_text` and the platform wordmarks use it). The shell's
/// own chrome no longer draws with it -- it uses the mock's typefaces above.
pub fn text(fb: &mut Fb, x: i32, y: i32, s: &[u8], scale: i32, color: u32) {
    if scale <= 0 {
        return;
    }
    let mut cx = x;
    for &ch in s {
        let g = glyph5x7(ch);
        for (row, bits) in g.iter().enumerate() {
            for col in 0..5 {
                if bits & (1 << (4 - col)) != 0 {
                    let px = cx + col * scale;
                    let py = y + row as i32 * scale;
                    fb.rect(px, py, scale, scale, color);
                }
            }
        }
        cx += 6 * scale;
    }
}

pub fn text_w(s: &[u8], scale: i32) -> i32 {
    s.len() as i32 * 6 * scale
}

fn glyph5x7(ch: u8) -> [u8; 7] {
    use super::font_data::{EXT_CHARS, GLYPHS};
    match ch {
        b'A'..=b'Z' => GLYPHS[(ch - b'A') as usize],
        b'a'..=b'z' => GLYPHS[(ch - b'a') as usize],
        _ => match EXT_CHARS.iter().position(|&c| c == ch) {
            Some(i) => GLYPHS[27 + i],
            None => GLYPHS[26],
        },
    }
}
