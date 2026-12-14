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
//!   clock once a second, so the time on screen is the machine's time.
//!
//! Scope, stated plainly: there is no command line, no window manager and no
//! click handling yet -- a click is decoded by `ps2_aux` but no widget
//! consumes it. What this session claims is only what it does: keys switch
//! identity, the clock ticks, and the pointer moves.

use core::sync::atomic::{AtomicU32, Ordering};

use x86_64::instructions::port::Port;

use crate::devices::framebuffer::Framebuffer;
use crate::platform_mode::Platform;

/// One clock repaint per second, counted so the transcript can show it.
static CLOCK_REPAINTS: AtomicU32 = AtomicU32::new(0);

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

/// Number of clock repaints so far, for the boot transcript and tests.
pub fn clock_repaints() -> u32 {
    CLOCK_REPAINTS.load(Ordering::Relaxed)
}

/// Shows a new clock reading. Only the top bar is repainted: the clock is
/// part of the status group, so the renderer lays the battery out to the LEFT
/// of the wider text instead of the text covering it -- and the bar alone is
/// cheap enough to do every second, where a whole-chrome render made the
/// session unresponsive on a slow host.
fn repaint_clock(fb: &mut Framebuffer, publish: bool) -> bool {
    if publish {
        let (h, m, s) = read_clock();
        crate::shell::set_clock(&format(h, m, s));
    }
    let accent = crate::platform_mode::current().palette().accent;
    let posture = crate::device_mode::posture_for(mode_of(fb));
    let bar_h = crate::shell::top_bar_height(posture).max(1) as u32;
    // The bar is painted over any arrow, so its saved pixels are stale.
    crate::cursor::forget_arrow();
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
    CLOCK_REPAINTS.fetch_add(1, Ordering::Relaxed);
    true
}

/// The device mode the session was started with (the posture does not change
/// during a session; only the identity does).
fn mode_of(_fb: &Framebuffer) -> crate::device_mode::DeviceMode {
    crate::device_mode::current()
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
    let mut clock = format(h, m, s);
    crate::shell::set_clock(&clock);
    let skin = crate::platform_mode::switch(&mut fb, mode, identity);
    // A whole-chrome repaint paints over any arrow the pointer left on
    // screen; tell the tick service so it does not restore stale pixels.
    crate::cursor::forget_arrow();

    x86_64::instructions::interrupts::enable();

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
            clock = format(h, m, s);
            repaint_clock(&mut fb, true);
            // One line per minute, so a log (and a test) can see the bar's
            // clock change without a screenshot.
            if minute_changed {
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
