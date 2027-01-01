//! The live shell -- what the machine does once every boot proof has passed.
//!
//! Until this module existed, a normal boot ended in `hlt_loop()` with the
//! shell's chrome on screen: a picture. The pointer was served from the timer
//! tick (`crate::cursor::service`), but nothing read the keyboard and the
//! clock in the top bar was the ported mock's fixed `12:30`.
//!
//! This session is the fix. It owns the screen after `memory::guard_demo`'s
//! last proof and answers three inputs:
//!
//! * the pointer -- not here: IRQ0's `cursor::service` moves and draws it, so
//!   it works in this loop and everywhere before it;
//! * the keyboard -- keys `1..5` switch the session identity through the same
//!   `platform_mode::switch` path the boot's hotkey window uses, and redraw
//!   the whole chrome; `F2` opens the file console;
//! * the filesystem -- the console saves, reads, lists and deletes files
//!   in `crate::memfs`, a writable in-memory filesystem whose files last
//!   for the boot and survive closing the console;
//! * the clock -- the top bar's clock is repainted from the CMOS real-time
//!   clock once a second, and the home screen's big clock and date line
//!   read the same registers, so the time on screen is the machine's time.
//!
//! Scope, stated plainly: there is no command line outside the file
//! console, no window manager and no click handling yet -- a click is
//! decoded by `ps2_aux` but no widget consumes it. The files are in RAM
//! only: power off and they are gone.

use alloc::format;
use alloc::string::String;
use alloc::vec::Vec;
use x86_64::instructions::port::Port;

use crate::devices::framebuffer::Framebuffer;
use crate::platform_mode::Platform;

/// CMOS register reads. Index 0x70 selects, 0x71 returns -- the same two
/// ports `crate::rtc` uses for its own test.
fn cmos(reg: u8) -> u8 {
    unsafe {
        let mut idx: Port<u8> = Port::new(0x70);
        let mut data: Port<u8> = Port::new(0x71);
        idx.write(reg);
        data.read()
    }
}

fn bcd(v: u8) -> u8 {
    (v & 0x0f) + ((v >> 4) & 0x0f) * 10
}

/// The wall clock as (hour, minute, second), 24-hour. Reads the registers
/// twice around the update-in-progress flag only for the second, which is the
/// one that can roll over mid-read; a hand is not watching that closely, and
/// a wrong second is corrected by the next tick.
fn read_clock() -> (u8, u8, u8) {
    // Read the three registers until two consecutive reads agree. The RTC
    // updates once a second and each register is read separately, so a
    // single pass can pair a stale minute with a fresh second -- which put
    // the displayed clock a minute backwards now and then.
    let mut last = (0u8, 0u8, 0u8);
    let mut raw = (0u8, 0u8, 0u8);
    for _ in 0..8 {
        for _ in 0..1_000_000 {
            if cmos(0x0a) & 0x80 == 0 {
                break;
            }
        }
        raw = (cmos(0x00), cmos(0x02), cmos(0x04));
        if raw == last {
            break;
        }
        last = raw;
    }
    let status_b = cmos(0x0b);
    let mut sec = raw.0;
    let mut min = raw.1;
    let mut hour = raw.2;
    let pm = hour & 0x80 != 0;
    hour &= 0x7f;
    if status_b & 0x04 == 0 {
        sec = bcd(sec);
        min = bcd(min);
        hour = bcd(hour);
    }
    if status_b & 0x02 == 0 {
        // 12-hour mode: 12 AM is 0, 12 PM is 12.
        hour = hour % 12;
        if pm {
            hour += 12;
        }
    }
    (hour, min, sec)
}

/// The date as (weekday 1..=7 with 1 = Sunday, day, month). The weekday is
/// the RTC's own register, so no year and no calendar arithmetic is needed;
/// status B's bit 2 says whether the registers hold BCD, as for the clock.
fn read_date() -> (u8, u8, u8) {
    let status_b = cmos(0x0b);
    let (mut wd, mut day, mut mon) = (cmos(0x06), cmos(0x07), cmos(0x08));
    if status_b & 0x04 == 0 {
        wd = bcd(wd);
        day = bcd(day);
        mon = bcd(mon);
    }
    (wd & 7, day, mon)
}

const WEEKDAYS: [&[u8]; 7] = [
    b"Sunday",
    b"Monday",
    b"Tuesday",
    b"Wednesday",
    b"Thursday",
    b"Friday",
    b"Saturday",
];
const MONTHS: [&[u8]; 12] = [
    b"January",
    b"February",
    b"March",
    b"April",
    b"May",
    b"June",
    b"July",
    b"August",
    b"September",
    b"October",
    b"November",
    b"December",
];

fn put(buf: &mut [u8; 24], n: &mut usize, text: &[u8]) {
    for &ch in text {
        if *n < buf.len() {
            buf[*n] = ch;
            *n += 1;
        }
    }
}

/// `Thursday 21 November` from the RTC's own fields. The longest real date
/// (`Wednesday 30 September`, 22 bytes) fits the shell's 24-byte line.
fn format_date(wd: u8, day: u8, mon: u8) -> ([u8; 24], usize) {
    let weekday = WEEKDAYS[wd.clamp(1, 7) as usize - 1];
    let month = MONTHS[mon.clamp(1, 12) as usize - 1];
    let mut buf = [0u8; 24];
    let mut n = 0usize;
    let day = day.min(31);
    put(&mut buf, &mut n, weekday);
    put(&mut buf, &mut n, b" ");
    if day >= 10 {
        put(&mut buf, &mut n, &[b'0' + day / 10]);
    }
    put(&mut buf, &mut n, &[b'0' + day % 10, b' ']);
    put(&mut buf, &mut n, month);
    (buf, n)
}

/// Hands the home screen its date line through the same statics the bar's
/// clock uses; the chrome reads it on its next render, and the minute repaint
/// reads it back out of the same place.
fn publish_date(date: (u8, u8, u8)) {
    let (buf, n) = format_date(date.0, date.1, date.2);
    crate::shell::set_home_date(&buf[..n]);
}

/// Draws the new minute and date over the corner the shell saved under the
/// home clock. A whole-chrome render per minute was the first version, and it
/// left the clock a minute behind on this host: drawing a frame takes most of
/// that minute. The desktop posture draws windows instead of a home screen, so
/// it has no corner to repaint.
fn repaint_home_clock(fb: &mut Framebuffer, clock: &[u8; 8]) {
    let mode = crate::device_mode::current();
    if mode == crate::device_mode::DeviceMode::Desktop {
        return;
    }
    let posture = crate::device_mode::posture_of(mode);
    let date = crate::shell::home_date_text();
    let (base, pitch) = fb.surface();
    let mut surface = crate::shell::Fb {
        base,
        pitch,
        w: fb.width as i32,
        h: fb.height as i32,
    };
    crate::shell::repaint_home_clock(&mut surface, posture, &clock[..5], &date);
    let (x, y, _) = crate::shell::home_clock_rect(posture, fb.width as i32);
    fb.convert_scanout_region(
        x.max(0) as u32,
        y.max(0) as u32,
        crate::shell::HOME_BAND_W as u32,
        crate::shell::home_band_h(posture) as u32,
    );
}

/// Popup timing, in milliseconds.
const POPUP_FADE_MS: u64 = 300;
const POPUP_HOLD_MS: u64 = 2000;

/// The welcome popup shown once when the home screen appears: a glass card
/// with the identity wordmark, the clock and the date. It slides up
/// `WELCOME_RISE` pixels and fades in over 300 ms, stays 2 s, then fades out
/// over 300 ms. Every pixel it covers is saved first and put back before it
/// returns, so the home screen is left exactly as it was.
fn welcome_popup_animate(fb: &mut Framebuffer, posture: crate::shell::Posture) {
    if crate::device_mode::lock_screen() {
        return;
    }
    let (x, y, w, h) = crate::shell::welcome_rect(fb.width as i32, fb.height as i32, posture);
    // Name the popup's whole rect (card plus slide travel) before the first
    // frame, so the gate can screenshot the card and the pixels it restores.
    crate::serial_println!(
        "  shell: welcome popup -- rect {},{},{},{}, slides {}px, fades in 300 ms, holds 2000 ms, fades out 300 ms",
        x,
        y,
        w,
        h,
        crate::shell::WELCOME_RISE
    );
    let (cx, cy, cw, ch) = (x as u32, y as u32, w as u32, h as u32);
    let was = crate::cursor::suspend_arrow(fb);
    let mut saved: Vec<u32> = Vec::new();
    saved.reserve((w as usize).saturating_mul(h as usize));
    for yy in cy..cy.saturating_add(ch) {
        for xx in cx..cx.saturating_add(cw) {
            saved.push(fb.get(xx, yy).unwrap_or(0));
        }
    }
    let platform = crate::platform_mode::current();
    let name = platform.wordmark();
    let clock_all = crate::shell::clock_text();
    let clock: Vec<u8> = clock_all.into_iter().take(5).collect();
    let date = crate::shell::home_date_text();
    // The RTC periodic interrupt runs at 1024 Hz, so one tick is about 1 ms.
    let start = crate::rtc::ticks();
    let fade_ticks = POPUP_FADE_MS * 1024 / 1000;
    let hold_ticks = POPUP_HOLD_MS * 1024 / 1000;
    let total = hold_ticks + 2 * fade_ticks;
    let rise = crate::shell::WELCOME_RISE;
    let mut shown: Option<(i32, u32)> = None;
    let mut hold_printed = false;
    let mut next = start + 34;
    loop {
        let elapsed = crate::rtc::ticks().saturating_sub(start);
        if elapsed >= total {
            break;
        }
        // Fade in: four steps of 75 ms each, the card rising 6 px per step.
        // Hold: fully opaque at rest. Fade out: two steps of 150 ms.
        let state = if elapsed < fade_ticks {
            let step = ((elapsed * 4) / fade_ticks).min(3) as i32;
            (rise - rise * (step + 1) / 4, ((step + 1) * 64) as u32)
        } else if elapsed < fade_ticks + hold_ticks {
            (0, 255)
        } else if total - elapsed > fade_ticks / 2 {
            (0, 170)
        } else {
            (0, 85)
        };
        if shown != Some(state) {
            // Put the home pixels back, then draw the card at this frame.
            write_console_pixels(fb, cx, cy, cw, ch, &saved);
            let (base, pitch) = fb.surface();
            let mut surface = crate::shell::Fb {
                base,
                pitch,
                w: fb.width as i32,
                h: fb.height as i32,
            };
            crate::shell::welcome_popup(
                &mut surface,
                posture,
                name,
                &clock,
                &date,
                state.0,
                state.1,
            );
            fb.convert_scanout_region(cx, cy, cw, ch);
            shown = Some(state);
            // Name the fully drawn hold frame once, after the card is on
            // screen, so the gate screenshots the card without a fixed sleep.
            if state == (0, 255) && !hold_printed {
                hold_printed = true;
                crate::serial_println!("  shell: welcome popup -- card at rest");
            }
        }
        while crate::rtc::ticks() < next {
            x86_64::instructions::hlt();
        }
        next = next.saturating_add(34);
    }
    if shown.is_some() {
        write_console_pixels(fb, cx, cy, cw, ch, &saved);
        fb.convert_scanout_region(cx, cy, cw, ch);
    }
    crate::cursor::resume_arrow(fb, was);
}

fn format(h: u8, m: u8, s: u8) -> [u8; 8] {
    [
        b'0' + h / 10,
        b'0' + h % 10,
        b':',
        b'0' + m / 10,
        b'0' + m % 10,
        b':',
        b'0' + s / 10,
        b'0' + s % 10,
    ]
}

/// Shows a new clock reading. Only the top bar is repainted: the clock is
/// part of the status group, so the renderer lays the battery out to the LEFT
/// of the wider text instead of the text covering it -- and the bar alone is
/// cheap enough to do every second, where a whole-chrome render made the
/// session unresponsive on a slow host.
fn repaint_clock(fb: &mut Framebuffer, clock: &[u8; 8]) {
    crate::shell::set_clock(clock);
    let accent = crate::platform_mode::current().palette().accent;
    let posture = crate::device_mode::posture_of(crate::device_mode::current());
    let bar_h = crate::shell::top_bar_height(posture).max(1) as u32;
    // Restore the pixels under the arrow first, so the bar does not leave a
    // ghost arrow behind; the arrow is drawn again after the repaint.
    let arrow_drawn = crate::cursor::suspend_arrow(fb);
    let (base, pitch) = fb.surface();
    let mut surface = crate::shell::Fb {
        base,
        pitch,
        w: fb.width as i32,
        h: fb.height as i32,
    };
    crate::shell::repaint_top_bar(
        &mut surface,
        crate::shell::Theme::Dark,
        posture,
        Some(accent),
    );
    fb.convert_scanout_region(0, 0, fb.width, bar_h);
    crate::cursor::resume_arrow(fb, arrow_drawn);
}

const CONSOLE_BG: u32 = 0x000d_1115;
const CONSOLE_FG: u32 = 0x00e6_edf3;
const CONSOLE_MAX_INPUT: usize = 96;
const CONSOLE_MAX_OUTPUT_LINES: usize = 6;
const CONSOLE_MAX_HISTORY: usize = 16;
/// Largest count `fill NAME COUNT` builds; memfs still checks its own limits.
const FILL_MAX_COUNT: usize = 64 * 1024;

/// State of the file console overlaid on the live shell. `saved` holds the
/// pixels under the panel so closing it restores the chrome underneath
/// without a whole-chrome repaint.
struct Console {
    open: bool,
    /// Set when a command changes the in-memory files, so closing the
    /// console repaints the panels it covered with fresh kernel state.
    files_changed: bool,
    input: Vec<u8>,
    cursor: usize,
    history: Vec<Vec<u8>>,
    /// History row being viewed; `history.len()` means the live input line.
    hist_index: usize,
    /// The input line saved before stepping back into history.
    draft: Vec<u8>,
    output: Vec<u8>,
    rect: (u32, u32, u32, u32),
    saved: Vec<u32>,
}

impl Console {
    fn new() -> Self {
        Console {
            open: false,
            files_changed: false,
            input: Vec::new(),
            cursor: 0,
            history: Vec::new(),
            hist_index: 0,
            draft: Vec::new(),
            output: Vec::new(),
            rect: (0, 0, 0, 0),
            saved: Vec::new(),
        }
    }
}

/// Scancode set 1 make code -> the typed byte (US layout). Every printable
/// ASCII symbol the shell's 5x7 font draws is reachable; Shift selects the
/// upper symbol of each key, including capital letters.
fn scancode_char(code: u8, shift: bool) -> Option<u8> {
    let ch = match code {
        0x10 => b'q', 0x11 => b'w', 0x12 => b'e', 0x13 => b'r', 0x14 => b't',
        0x15 => b'y', 0x16 => b'u', 0x17 => b'i', 0x18 => b'o', 0x19 => b'p',
        0x1e => b'a', 0x1f => b's', 0x20 => b'd', 0x21 => b'f', 0x22 => b'g',
        0x23 => b'h', 0x24 => b'j', 0x25 => b'k', 0x26 => b'l',
        0x2c => b'z', 0x2d => b'x', 0x2e => b'c', 0x2f => b'v', 0x30 => b'b',
        0x31 => b'n', 0x32 => b'm',
        0x02 => b'1', 0x03 => b'2', 0x04 => b'3', 0x05 => b'4', 0x06 => b'5',
        0x07 => b'6', 0x08 => b'7', 0x09 => b'8', 0x0a => b'9', 0x0b => b'0',
        0x39 => b' ',
        0x0c => b'-',
        0x0d => b'=',
        0x1a => b'[',
        0x1b => b']',
        0x27 => b';',
        0x28 => b'\'',
        0x29 => b'`',
        0x2b => b'\\',
        0x33 => b',',
        0x34 => b'.',
        0x35 => b'/',
        _ => return None,
    };
    if !shift {
        return Some(ch);
    }
    Some(match ch {
        b'a'..=b'z' => ch.to_ascii_uppercase(),
        b'1' => b'!',
        b'2' => b'@',
        b'3' => b'#',
        b'4' => b'$',
        b'5' => b'%',
        b'6' => b'^',
        b'7' => b'&',
        b'8' => b'*',
        b'9' => b'(',
        b'0' => b')',
        b'-' => b'_',
        b'=' => b'+',
        b'[' => b'{',
        b']' => b'}',
        b';' => b':',
        b'\'' => b'"',
        b'`' => b'~',
        b'\\' => b'|',
        b',' => b'<',
        b'.' => b'>',
        b'/' => b'?',
        other => other,
    })
}

fn trim_spaces(mut text: &[u8]) -> &[u8] {
    while let Some((&first, rest)) = text.split_first() {
        if first != b' ' {
            break;
        }
        text = rest;
    }
    while let Some((&last, rest)) = text.split_last() {
        if last != b' ' {
            break;
        }
        text = rest;
    }
    text
}

fn take_word(text: &[u8]) -> (&[u8], &[u8]) {
    let text = trim_spaces(text);
    let end = match text.iter().position(|&byte| byte == b' ') {
        Some(pos) => pos,
        None => text.len(),
    };
    let (word, tail) = text.split_at(end);
    (word, tail)
}

fn push_output(out: &mut Vec<u8>, line: &[u8]) {
    out.extend_from_slice(line);
    out.push(b'\n');
    let mut newlines = out.iter().filter(|&&byte| byte == b'\n').count();
    while newlines > CONSOLE_MAX_OUTPUT_LINES {
        if let Some(pos) = out.iter().position(|&byte| byte == b'\n') {
            out.drain(..=pos);
        }
        newlines -= 1;
    }
}

fn wrapped_lines(text: &[u8], cols: usize) -> Vec<Vec<u8>> {
    let mut lines: Vec<Vec<u8>> = Vec::new();
    let mut current: Vec<u8> = Vec::new();
    for &byte in text {
        if byte == b'\n' {
            lines.push(core::mem::take(&mut current));
        } else {
            if current.len() >= cols {
                lines.push(core::mem::take(&mut current));
            }
            current.push(byte);
        }
    }
    if !current.is_empty() {
        lines.push(current);
    }
    lines
}

/// Paints the console panel. Every draw stays inside `console.rect`, so the
/// saved pixels underneath are enough to restore the chrome exactly.
fn paint_console(fb: &mut Framebuffer, console: &Console) {
    let (x, y, w, h) = console.rect;
    if w < 64 || h < 64 {
        return;
    }
    let accent = crate::platform_mode::current().palette().accent;
    fb.fill_rect(x, y, w, h, CONSOLE_BG);
    fb.stroke_rect(x, y, w, h, accent);
    crate::device_mode::draw_text(fb, x + 16, y + 14, b"FILES IN MEMORY", 2, accent);
    // Narrow panels drop the hint lines to scale 1 so they cannot draw
    // past the panel edge and leave pixels a close cannot restore.
    let hints: [&[u8]; 3] = [
        b"SAVE NAME TEXT  READ NAME  LIST  DELETE NAME  HELP",
        b"A-Z 0-9 . - _ / \\ ' \" * ?  SHIFT: CAPITALS AND SYMBOLS",
        b"LEFT/RIGHT EDIT  UP/DOWN HISTORY  ESC: CLOSE AND REFRESH",
    ];
    let max_hint = hints.iter().map(|line| line.len()).max().unwrap_or(0) as u32;
    let scale = if 32 + max_hint * 12 <= w { 2 } else { 1 };
    let hint_y = if scale == 2 { y + 42 } else { y + 46 };
    let hint_step = if scale == 2 { 24 } else { 12 };
    for (i, line) in hints.iter().enumerate() {
        crate::device_mode::draw_text(fb, x + 16, hint_y + i as u32 * hint_step, line, scale, CONSOLE_FG);
    }
    let body_y = hint_y + 3 * hint_step + if scale == 2 { 8 } else { 6 };
    let cols = (w.saturating_sub(40) / 12).max(8) as usize;
    let max_rows = (h.saturating_sub(body_y - y + 40) / 20).max(1) as usize;
    let lines = wrapped_lines(&console.output, cols);
    let skip = lines.len().saturating_sub(max_rows);
    let mut row_y = body_y;
    for line in lines.iter().skip(skip) {
        crate::device_mode::draw_text(fb, x + 16, row_y, line, 2, CONSOLE_FG);
        row_y = row_y.saturating_add(20);
    }
    let input_y = y + h - 36;
    crate::device_mode::draw_text(fb, x + 16, input_y, b":", 2, accent);
    // Show the window of input around the cursor, so the caret and nearby
    // keys stay visible and nothing spills outside the panel.
    let input_cols = (w.saturating_sub(40) / 12).max(1) as usize;
    let len = console.input.len();
    let cursor = console.cursor.min(len);
    let mut start = len.saturating_sub(input_cols);
    if cursor < start {
        start = cursor;
    }
    if cursor > start + input_cols.saturating_sub(1) {
        start = cursor.saturating_sub(input_cols.saturating_sub(1));
    }
    let end = len.min(start.saturating_add(input_cols));
    let visible = &console.input[start..end];
    crate::device_mode::draw_text(fb, x + 40, input_y, visible, 2, CONSOLE_FG);
    let cursor_x = x + 40 + ((cursor - start) as u32).saturating_mul(12);
    fb.fill_rect(cursor_x.min(x + w - 12), input_y, 10, 14, accent);
}

fn draw_console(fb: &mut Framebuffer, console: &Console) {
    let was = crate::cursor::suspend_arrow(fb);
    paint_console(fb, console);
    crate::cursor::resume_arrow(fb, was);
}

/// Shows one line in the console panel and prints the same line on serial,
/// so the screen and the gate's log cannot drift apart.
fn report(console: &mut Console, msg: &str) {
    push_output(&mut console.output, msg.as_bytes());
    crate::serial_println!("memfs: {}", msg);
}

fn run_console_command(console: &mut Console) {
    let line = trim_spaces(&console.input).to_vec();
    let (cmd, rest) = take_word(&line);
    if cmd == b"save" {
        let (name, text) = take_word(rest);
        let data = trim_spaces(text);
        let name_str = core::str::from_utf8(name).unwrap_or("?");
        if name.is_empty() {
            push_output(&mut console.output, b"save needs a name and text");
            crate::serial_println!("memfs: save failed: file name is empty");
        } else {
            match crate::memfs::write(name, data) {
                Ok(count) => {
                    console.files_changed = true;
                    report(console, &format!("saved {} ({} bytes)", name_str, count));
                }
                Err(err) => report(
                    console,
                    &format!("save {} failed: {}", name_str, err.as_str()),
                ),
            }
        }
    } else if cmd == b"fill" {
        let (name, count_text) = take_word(rest);
        let (count_word, _) = take_word(count_text);
        let name_str = core::str::from_utf8(name).unwrap_or("?");
        if name.is_empty() {
            push_output(&mut console.output, b"fill needs a name and count");
            crate::serial_println!("memfs: fill failed: file name is empty");
        } else {
            let count = core::str::from_utf8(count_word)
                .ok()
                .and_then(|text| text.parse::<usize>().ok())
                .filter(|&count| count >= 1 && count <= FILL_MAX_COUNT);
            match count {
                Some(count) => match crate::memfs::write(name, &alloc::vec![b'x'; count]) {
                    Ok(bytes) => {
                        console.files_changed = true;
                        report(console, &format!("filled {} ({} bytes)", name_str, bytes));
                    }
                    Err(err) => report(
                        console,
                        &format!("fill {} failed: {}", name_str, err.as_str()),
                    ),
                },
                None => {
                    let msg = format!("fill needs a count from 1 to {}", FILL_MAX_COUNT);
                    push_output(&mut console.output, msg.as_bytes());
                    crate::serial_println!(
                        "memfs: fill {} failed: count must be 1 to {}",
                        name_str,
                        FILL_MAX_COUNT
                    );
                }
            }
        }
    } else if cmd == b"read" {
        let (name, _) = take_word(rest);
        let name_str = core::str::from_utf8(name).unwrap_or("?");
        if name.is_empty() {
            push_output(&mut console.output, b"read needs a name");
            crate::serial_println!("memfs: read failed: file name is empty");
        } else {
            match crate::memfs::read(name) {
                Ok(data) => {
                    let text = core::str::from_utf8(&data).unwrap_or("?");
                    report(
                        console,
                        &format!("read {} ({} bytes): {}", name_str, data.len(), text),
                    );
                }
                Err(err) => report(
                    console,
                    &format!("read {} failed: {}", name_str, err.as_str()),
                ),
            }
        }
    } else if cmd == b"delete" {
        let (name, _) = take_word(rest);
        let name_str = core::str::from_utf8(name).unwrap_or("?");
        if name.is_empty() {
            push_output(&mut console.output, b"delete needs a name");
            crate::serial_println!("memfs: delete failed: file name is empty");
        } else {
            match crate::memfs::remove(name) {
                Ok(()) => {
                    console.files_changed = true;
                    report(console, &format!("deleted {}", name_str));
                }
                Err(err) => report(
                    console,
                    &format!("delete {} failed: {}", name_str, err.as_str()),
                ),
            }
        }
    } else if cmd == b"list" {
        let entries = crate::memfs::list();
        let total = crate::memfs::total_bytes();
        let mut names = String::new();
        for entry in &entries {
            if !names.is_empty() {
                names.push_str(", ");
            }
            names.push_str(core::str::from_utf8(&entry.name).unwrap_or("?"));
        }
        if names.is_empty() {
            names.push_str("none");
        }
        report(
            console,
            &format!(
                "list -- {} file(s), {} bytes, names: {}",
                entries.len(),
                total,
                names
            ),
        );
    } else if cmd == b"help" {
        push_output(&mut console.output, b"commands -- save NAME TEXT, fill NAME COUNT, read NAME, list, delete NAME");
        push_output(&mut console.output, b"clock -- date, time, uptime");
        push_output(&mut console.output, b"system -- mem, identity, mode");
        push_output(&mut console.output, b"console -- clear, help");
        crate::serial_println!("memfs: help -- listed commands");
    } else if cmd == b"clear" {
        console.output.clear();
        crate::serial_println!("memfs: console output cleared");
    } else if cmd == b"date" {
        let (wd, day, mon) = read_date();
        let (buf, n) = format_date(wd, day, mon);
        report(
            console,
            &format!("date -- {}", core::str::from_utf8(&buf[..n]).unwrap_or("?")),
        );
    } else if cmd == b"time" {
        let (h, m, s) = read_clock();
        report(console, &format!("time -- {:02}:{:02}:{:02}", h, m, s));
    } else if cmd == b"uptime" {
        let ticks = crate::idt::timer_ticks();
        report(
            console,
            &format!(
                "uptime -- {} timer tick(s), about {} second(s)",
                ticks,
                ticks / 18
            ),
        );
    } else if cmd == b"mem" {
        let heap_used = crate::memory::heap::used_bytes();
        let heap_total = crate::memory::heap::HEAP_SIZE_BYTES;
        let entries = crate::memfs::list();
        let bytes = crate::memfs::total_bytes();
        let (tasks, live, blocked, done) = crate::experimental::scheduler::lifecycle_summary();
        report(
            console,
            &format!(
                "mem -- heap {} / {} KB used, files {} ({} bytes), tasks {} (live {}, blocked {}, done {})",
                heap_used / 1024,
                heap_total / 1024,
                entries.len(),
                bytes,
                tasks,
                live,
                blocked,
                done
            ),
        );
    } else if cmd == b"identity" {
        let platform = crate::platform_mode::current();
        report(
            console,
            &format!(
                "identity -- {} ({}) -- keys 1..5 switch it",
                platform.as_str(),
                core::str::from_utf8(platform.wordmark()).unwrap_or("?")
            ),
        );
    } else if cmd == b"mode" {
        report(
            console,
            &format!("mode -- {}", crate::device_mode::current().as_str()),
        );
    } else if !cmd.is_empty() {
        let cmd_str = core::str::from_utf8(cmd).unwrap_or("?");
        let msg = format!("unknown command {} -- type help for the command list", cmd_str);
        push_output(&mut console.output, msg.as_bytes());
        crate::serial_println!("memfs: unknown command {}", cmd_str);
    }
    console.input.clear();
}

/// Steps the input line through command history. Up moves to older commands
/// and Down back toward the live draft; changing the line ends history browse.
fn console_history_step(console: &mut Console, up: bool) -> bool {
    if up {
        if console.hist_index == 0 {
            return false;
        }
        if console.hist_index == console.history.len() {
            console.draft = console.input.clone();
        }
        console.hist_index -= 1;
        console.input = console.history[console.hist_index].clone();
    } else {
        if console.hist_index >= console.history.len() {
            return false;
        }
        console.hist_index += 1;
        if console.hist_index == console.history.len() {
            console.input = console.draft.clone();
        } else {
            console.input = console.history[console.hist_index].clone();
        }
    }
    console.cursor = console.input.len();
    true
}

/// Applies one console key and returns true when the panel needs a redraw.
/// The caller redraws once after draining the scancode ring, so a fast type
/// cannot fill the 64-byte ring with make/break pairs while the panel is
/// being painted one key at a time.
fn console_key(console: &mut Console, fb: &mut Framebuffer, code: u8, shift: bool, ext: bool) -> bool {
    match code {
        0x01 => {
            console_close(console, fb);
            false
        }
        0x0e => {
            if console.cursor > 0 {
                console.cursor -= 1;
                console.input.remove(console.cursor);
                console.hist_index = console.history.len();
                true
            } else {
                false
            }
        }
        0x1c => {
            let entry = trim_spaces(&console.input).to_vec();
            run_console_command(console);
            if !entry.is_empty()
                && console.history.last().map(Vec::as_slice) != Some(entry.as_slice())
            {
                if console.history.len() >= CONSOLE_MAX_HISTORY {
                    console.history.remove(0);
                }
                console.history.push(entry);
            }
            console.cursor = 0;
            console.hist_index = console.history.len();
            console.draft.clear();
            true
        }
        0x48 if ext => console_history_step(console, true),
        0x50 if ext => console_history_step(console, false),
        0x4b if ext => {
            if console.cursor > 0 {
                console.cursor -= 1;
                true
            } else {
                false
            }
        }
        0x4d if ext => {
            if console.cursor < console.input.len() {
                console.cursor += 1;
                true
            } else {
                false
            }
        }
        0x47 if ext => {
            if console.cursor != 0 {
                console.cursor = 0;
                true
            } else {
                false
            }
        }
        0x4f if ext => {
            if console.cursor != console.input.len() {
                console.cursor = console.input.len();
                true
            } else {
                false
            }
        }
        0x53 if ext => {
            if console.cursor < console.input.len() {
                console.input.remove(console.cursor);
                console.hist_index = console.history.len();
                true
            } else {
                false
            }
        }
        _ => {
            if let Some(ch) = scancode_char(code, shift) {
                if console.input.len() < CONSOLE_MAX_INPUT {
                    console.input.insert(console.cursor, ch);
                    console.cursor += 1;
                    console.hist_index = console.history.len();
                    true
                } else {
                    false
                }
            } else if !ext && !matches!(code, 0x1d | 0x38) {
                report(console, "key has no character in this console");
                true
            } else {
                false
            }
        }
    }
}

fn console_open(console: &mut Console, fb: &mut Framebuffer, mode: crate::device_mode::DeviceMode) {
    let posture = crate::device_mode::posture_of(mode);
    let bar_h = crate::shell::top_bar_height(posture).max(0) as u32;
    let w = fb.width.saturating_sub(64).min(880).max(320).min(fb.width);
    let h = fb
        .height
        .saturating_sub(bar_h + 96)
        .min(420)
        .max(220)
        .min(fb.height);
    let x = fb.width.saturating_sub(w) / 2;
    let y = bar_h + fb.height.saturating_sub(bar_h + h) / 2;
    console.rect = (x, y, w, h);
    // Hide the arrow before saving the pixels underneath: the saved copy
    // must not carry arrow pixels that a later close would restore as a
    // ghost. The arrow is drawn again over the panel before returning.
    let was = crate::cursor::suspend_arrow(fb);
    console.saved.clear();
    console.saved.reserve((w as usize).saturating_mul(h as usize));
    for yy in y..y.saturating_add(h) {
        for xx in x..x.saturating_add(w) {
            console.saved.push(fb.get(xx, yy).unwrap_or(0));
        }
    }
    console.open = true;
    console.files_changed = false;
    console.input.clear();
    console.cursor = 0;
    console.hist_index = console.history.len();
    console.draft.clear();
    console.output.clear();
    let ready = format!(
        "ready -- {} file(s), {} bytes in memory",
        crate::memfs::list().len(),
        crate::memfs::total_bytes()
    );
    push_output(&mut console.output, ready.as_bytes());
    paint_console(fb, console);
    crate::cursor::resume_arrow(fb, was);
    crate::serial_println!(
        "shell: file console opened -- type help for commands, Esc closes"
    );
}

fn write_console_pixels(
    fb: &mut Framebuffer,
    x: u32,
    y: u32,
    w: u32,
    h: u32,
    pixels: &[u32],
) {
    let mut idx = 0usize;
    for row in 0..h {
        for col in 0..w {
            if let Some(&px) = pixels.get(idx) {
                fb.put(x.saturating_add(col), y.saturating_add(row), px);
            }
            idx = idx.saturating_add(1);
        }
    }
}

/// What the panels should show after a file change, printed with the refresh
/// line so the gate can match the screen change against kernel memory state.
fn panel_summary() -> String {
    let notes = match crate::memfs::read(b"notes.txt") {
        Ok(data) => format!("notes.txt/{}", data.len()),
        Err(_) => String::from("none"),
    };
    let entries = crate::memfs::list();
    let mut recents = String::new();
    for entry in entries.iter().rev().take(3) {
        if !recents.is_empty() {
            recents.push(',');
        }
        recents.push_str(core::str::from_utf8(&entry.name).unwrap_or("?"));
    }
    if recents.is_empty() {
        recents.push_str("none");
    }
    format!("targeted; notes:{}; recents:{}", notes, recents)
}

/// Repaints only the panels that read memory files: the desktop windows
/// inside the console's rect (Notes, Terminal, Monitor), or the home screen's
/// Recent Files block. Other pixels keep the saved chrome and the arrow is
/// preserved, so closing the console no longer needs a whole-chrome render.
fn refresh_panels(console: &mut Console, fb: &mut Framebuffer) {
    let mode = crate::device_mode::current();
    let posture = crate::device_mode::posture_of(mode);
    let platform = crate::platform_mode::current();
    let identity = (platform.wordmark(), platform.palette().accent);
    let theme = crate::shell::Theme::Dark;
    let (x, y, w, h) = console.rect;
    let was = crate::cursor::suspend_arrow(fb);
    write_console_pixels(fb, x, y, w, h, &console.saved);
    if posture == crate::shell::Posture::Desktop {
        for index in 0..3 {
            let (base, pitch) = fb.surface();
            let mut surface = crate::shell::Fb {
                base,
                pitch,
                w: fb.width as i32,
                h: fb.height as i32,
            };
            if let Some((rx, ry, rw, rh)) = crate::shell::repaint_desktop_panel(
                &mut surface,
                theme,
                posture,
                Some(identity),
                index,
            ) {
                fb.convert_scanout_region(rx as u32, ry as u32, rw as u32, rh as u32);
            }
        }
    } else {
        let (base, pitch) = fb.surface();
        let mut surface = crate::shell::Fb {
            base,
            pitch,
            w: fb.width as i32,
            h: fb.height as i32,
        };
        if let Some((rx, ry, rw, rh)) =
            crate::shell::repaint_home_recents(&mut surface, theme, posture, Some(identity))
        {
            fb.convert_scanout_region(rx as u32, ry as u32, rw as u32, rh as u32);
        }
    }
    crate::cursor::resume_arrow(fb, was);
    crate::serial_println!("shell: panels refreshed ({})", panel_summary());
}

fn console_close(console: &mut Console, fb: &mut Framebuffer) {
    if !console.open {
        return;
    }
    if console.files_changed {
        // The saved pixels carry the panels from before the file changes;
        // repaint those panels from kernel state instead of restoring them.
        console.open = false;
        refresh_panels(console, fb);
    } else {
        let (x, y, w, h) = console.rect;
        let was = crate::cursor::suspend_arrow(fb);
        write_console_pixels(fb, x, y, w, h, &console.saved);
        crate::cursor::resume_arrow(fb, was);
        console.open = false;
    }
    console.files_changed = false;
    console.input.clear();
    console.cursor = 0;
    console.output.clear();
    console.saved.clear();
    crate::serial_println!("shell: file console closed");
}

/// Hands the machine to the shell. Never returns: this IS the last state of a
/// normal boot. Called from `memory::guard_demo`'s success path, i.e. after
/// every proof in `kernel_main`'s chain has reported -- so the shell is the
/// hand-off, not a replacement for anything.
pub fn run() -> ! {
    let Some(mut fb) = (unsafe { crate::devices::framebuffer::from_bound() }) else {
        crate::serial_println!("  shell: no display is bound -- nothing to drive, halting");
        crate::hlt_loop();
    };
    let mode = crate::device_mode::current();

    // The boot already painted the home screen once with this identity in
    // it; the session hand-off reads those pixels back instead of painting
    // the same home screen a second time.
    let identity = crate::platform_mode::current();
    let (mut h, mut m, mut s) = read_clock();
    crate::shell::set_clock(&format(h, m, s));
    // The home screen's clock reads the bar's text and its date line reads
    // the same RTC, so the first chrome frame is already the real time.
    publish_date(read_date());
    let skin = crate::platform_mode::verify_drawn(&fb, identity);
    // No repaint happened, so tell the tick service the pointer arrow on
    // screen (none at boot) is still what it drew.
    crate::cursor::forget_arrow();

    x86_64::instructions::interrupts::enable();

    // Publish the areas the clock repaints change by design, so a screenshot
    // check can skip them without copying the layout constants. Sourced from
    // the same shell functions that draw the chrome.
    let posture = crate::device_mode::posture_of(mode);
    let bar_h = crate::shell::top_bar_height(posture);
    if mode == crate::device_mode::DeviceMode::Desktop {
        crate::serial_println!("  shell: ignore-areas top={} clock=none", bar_h);
    } else {
        let (cx, cy, _) = crate::shell::home_clock_rect(posture, fb.width as i32);
        crate::serial_println!(
            "  shell: ignore-areas top={} clock={},{},{},{}",
            bar_h,
            cx,
            cy,
            crate::shell::HOME_BAND_W,
            crate::shell::home_band_h(posture)
        );
    }
    let mut panel_text = String::new();
    for (name, rect) in crate::shell::live_panel_rects(posture, fb.width as i32, fb.height as i32) {
        if !panel_text.is_empty() {
            panel_text.push(' ');
        }
        match rect {
            Some((rx, ry, rw, rh)) => {
                panel_text.push_str(&format!("{}={},{},{},{}", name, rx, ry, rw, rh))
            }
            None => {
                panel_text.push_str(name);
                panel_text.push_str("=none");
            }
        }
    }
    crate::serial_println!("  shell: live panels {}", panel_text);

    // A short hardware report for the serial log: what this machine showed
    // the session, so a real-hardware test needs no debugger to be useful.
    let oem = crate::acpi::reported_oem_id();
    let oem_table = crate::acpi::reported_oem_table();
    let posture_name = match posture {
        crate::shell::Posture::Desktop => "desktop",
        crate::shell::Posture::Tablet => "tablet",
        crate::shell::Posture::Phone => "phone",
        crate::shell::Posture::Console => "console",
    };
    crate::serial_println!(
        "  shell: hardware report -- panel {}x{}, posture {}, identity {}, pointer {} ({}), firmware {}{} / {}, ACPI poweroff {}",
        fb.width,
        fb.height,
        posture_name,
        identity.as_str(),
        if crate::usb_hid::pointer_kind() != 0 { "USB" } else { "PS/2" },
        crate::usb_hid::name(),
        core::str::from_utf8(&oem).unwrap_or("??????").trim_end(),
        if crate::acpi::reported_fadt_found() { "" } else { " (no FADT)" },
        core::str::from_utf8(&oem_table).unwrap_or("????????").trim_end(),
        if crate::acpi::poweroff_available() { "available" } else { "unavailable" }
    );

    // The welcome popup runs once before the session line: it restores the
    // home screen before the gate (or a user) sees the session as live.
    welcome_popup_animate(&mut fb, posture);

    crate::serial_println!(
        "  shell: live session -- identity {} (read-back {}), keys 1..5 switch it, F2 opens the file console, the pointer is served by IRQ0, clock {}:{:02} follows the CMOS RTC",
        identity.as_str(),
        if skin.verified { "verified" } else { "MISMATCH" },
        h,
        m
    );

    // Drop scancodes queued by boot-time proofs so they cannot act as
    // session keys or console input.
    crate::keyboard::clear_ring();

    let mut console = Console::new();
    let mut ext_next = false;
    let mut shift_down = false;
    let mut last_beat = s / 10;
    let mut last_painted_min = m;
    let mut clock_dirty = false;
    loop {
        // The pointer, reaped here as well as on the tick: the shell loop is
        // woken by the RTC's periodic line, so a hand moving the mouse is
        // answered at wakeup rate even on a machine whose IRQ0 is quiet.
        crate::cursor::service();

        if crate::keyboard::take_reboot_request() {
            crate::serial_println!("  shell: Ctrl+Alt+Del -- rebooting");
            crate::acpi::reboot();
        }
        if crate::keyboard::take_poweroff_request() {
            if crate::acpi::poweroff_available() {
                crate::serial_println!("  shell: Ctrl+Alt+P -- power off requested");
                crate::acpi::poweroff();
            } else {
                crate::serial_println!("  shell: Ctrl+Alt+P -- no ACPI S5 path named, halting");
            }
            crate::hlt_loop();
        }

        // Drain every queued scancode, not only the last one: a fast type
        // sends make and break back to back, and the ring keeps their order.
        // The console is redrawn once after the drain, not once per key, so
        // the ring cannot overflow while the panel is painted.
        let mut console_redraw = false;
        while let Some(code) = crate::keyboard::pop_scancode() {
            let ext = if ext_next {
                ext_next = false;
                true
            } else if code == 0xe0 {
                ext_next = true;
                continue;
            } else {
                false
            };
            if !ext {
                match code {
                    0x2a | 0x36 => {
                        shift_down = true;
                        continue;
                    }
                    0xaa | 0xb6 => {
                        shift_down = false;
                        continue;
                    }
                    _ => {}
                }
            }
            if code & 0x80 != 0 {
                continue;
            }
            if console.open {
                console_redraw |= console_key(&mut console, &mut fb, code, shift_down, ext);
            } else if !ext && code == 0x3c {
                console_open(&mut console, &mut fb, mode);
                console_redraw = false;
            } else if !ext {
                let index = match code {
                    0x02 => Some(0),
                    0x03 => Some(1),
                    0x04 => Some(2),
                    0x05 => Some(3),
                    0x06 => Some(4),
                    _ => None,
                };
                if let Some(i) = index {
                    if let Some(&platform) = Platform::ALL.get(i) {
                        let sk = crate::platform_mode::switch(&mut fb, mode, platform);
                        crate::cursor::forget_arrow();
                        crate::serial_println!(
                            "  shell: key {} switched the session to {} (surface hash {:#010x}, read-back {})",
                            i + 1,
                            platform.as_str(),
                            sk.hash,
                            if sk.verified { "verified" } else { "MISMATCH" }
                        );
                    }
                }
            }
        }
        if console.open && console_redraw {
            draw_console(&mut fb, &console);
        }

        let (nh, nm, ns) = read_clock();
        if (nh, nm, ns) != (h, m, s) {
            h = nh;
            m = nm;
            s = ns;
            clock_dirty = true;
        }
        // While the file console is open its panel owns the middle of the
        // screen, so repaints wait; the dirty flag catches up the moment it
        // closes, including a minute that changed while it was open.
        if clock_dirty && !console.open {
            clock_dirty = false;
            let clock = format(h, m, s);
            repaint_clock(&mut fb, &clock);
            // One line per minute, so a log (and a test) can see the bar's
            // clock change without a screenshot. The home screen's own clock
            // is drawn back over its saved corner, not through a chrome
            // render: the chrome takes most of a minute to draw here, so a
            // per-minute re-render left the clock a minute behind.
            if m != last_painted_min {
                last_painted_min = m;
                publish_date(read_date());
                repaint_home_clock(&mut fb, &clock);
                crate::serial_println!("  shell: clock {}", core::str::from_utf8(&clock).unwrap_or("?"));
            }
            // One heartbeat every ten seconds: proof the session is still
            // running, with the pointer's own tally beside it.
            let beat = s / 10;
            if beat != last_beat {
                last_beat = beat;
                let (moves, at, drawn) = crate::cursor::stats();
                crate::serial_println!(
                    "  shell: alive at {} -- {} motion packet(s), pointer ({},{}) {}",
                    core::str::from_utf8(&clock).unwrap_or("?"),
                    moves,
                    at.0,
                    at.1,
                    if drawn { "drawn" } else { "hidden" }
                );
            }
        }

        x86_64::instructions::hlt();
    }
}
