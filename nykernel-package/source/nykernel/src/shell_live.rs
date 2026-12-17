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
//!   the whole chrome;
//! * the clock -- the top bar's clock is repainted from the CMOS real-time
//!   clock once a second, and the home screen's big clock and date line
//!   read the same registers, so the time on screen is the machine's time.
//!
//! Scope, stated plainly: there is no command line, no window manager and no
//! click handling yet -- a click is decoded by `ps2_aux` but no widget
//! consumes it. What this session claims is only what it does: keys switch
//! identity, the clock ticks, and the pointer moves.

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

    // One clean chrome for the session: the same switch path a hotkey uses,
    // so the identity read-back is re-verified here rather than assumed.
    let identity = crate::platform_mode::current();
    let (mut h, mut m, mut s) = read_clock();
    crate::shell::set_clock(&format(h, m, s));
    // The home screen's clock reads the bar's text and its date line reads
    // the same RTC, so the first chrome frame is already the real time.
    publish_date(read_date());
    let skin = crate::platform_mode::switch(&mut fb, mode, identity);
    // A whole-chrome repaint paints over any arrow the pointer left on
    // screen; tell the tick service so it does not restore stale pixels.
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

    let mut seen = crate::keyboard::scancodes_received();
    crate::serial_println!(
        "  shell: live session -- identity {} (read-back {}), keys 1..5 switch it, the pointer is served by IRQ0, clock {}:{:02} follows the CMOS RTC",
        identity.as_str(),
        if skin.verified { "verified" } else { "MISMATCH" },
        h,
        m
    );

    let mut last_beat = s / 10;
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

        let keys = crate::keyboard::scancodes_received();
        if keys != seen {
            seen = keys;
            let code = crate::keyboard::last_scancode();
            // Make codes only: releasing 1..5 must not switch back.
            if code & 0x80 == 0 {
                let index = match code {
                    0x02 => Some(0),
                    0x03 => Some(1),
                    0x04 => Some(2),
                    0x05 => Some(3),
                    0x06 => Some(4),
                    _ => None,
                };
                if let Some(i) = index {
                    let platform = Platform::ALL[i];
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

        let (nh, nm, ns) = read_clock();
        if (nh, nm, ns) != (h, m, s) {
            let minute_changed = nm != m;
            h = nh;
            m = nm;
            s = ns;
            let clock = format(h, m, s);
            repaint_clock(&mut fb, &clock);
            // One line per minute, so a log (and a test) can see the bar's
            // clock change without a screenshot. The home screen's own clock
            // is drawn back over its saved corner, not through a chrome
            // render: the chrome takes most of a minute to draw here, so a
            // per-minute re-render left the clock a minute behind.
            if minute_changed {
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
