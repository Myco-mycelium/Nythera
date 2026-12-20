//! PS/2 keyboard (i8042) IRQ1 -- a real input IRQ line with a real
//! handler, proven deterministically without any human input.
//!
//! Closes the "keyboard IRQ" half of the "more IRQ lines with real
//! handlers" gap named in IMPLEMENTATION_STATUS.md. An input IRQ looks
//! untestable automatically -- it "only fires on human input" -- but
//! that reasoning is about needing a *real* keystroke, not about the
//! keyboard line being untestable in principle. The 8042 keyboard
//! controller can be told to
//! **write a byte straight into its output buffer** (command `0xD2`,
//! "Write Keyboard Output Buffer"); with the keyboard interrupt
//! enabled, that raises IRQ1 exactly as a real keystroke would. So the
//! guest can inject a known scancode and observe its own handler
//! receive it -- a genuine, input-free, every-boot proof.
//!
//! (This is the same controller-conformance property a PC firmware
//! self-test relies on; it uses no external input and no QEMU monitor
//! scripting, so it works in a headless automated run.)
//!
//! IRQ1 is a master-PIC line, so unlike the RTC it needs no cascade:
//! `pic::unmask(IRQ_KEYBOARD)` alone is enough once a handler is
//! installed. Per `pic.rs`'s rule, the handler is installed by
//! `idt::init` *before* the line is ever unmasked.

use core::sync::atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering};
use x86_64::instructions::port::Port;

const PS2_DATA: u16 = 0x60; // read: output buffer; write: data to device
const PS2_STATUS: u16 = 0x64; // read: status; write: command

/// Output Buffer Full -- a byte is waiting at `PS2_DATA`.
const STATUS_OBF: u8 = 0x01;
/// Input Buffer Full -- the controller has not consumed the last write yet.
const STATUS_IBF: u8 = 0x02;

const CMD_READ_CONFIG: u8 = 0x20;
const CMD_WRITE_CONFIG: u8 = 0x60;
const CMD_ENABLE_KEYBOARD: u8 = 0xAE;
/// Write the next data-port byte directly into the controller's output
/// buffer (and therefore raise IRQ1 if enabled) -- the injection trick
/// this module's self-test is built on.
const CMD_WRITE_OUTBUF: u8 = 0xD2;
/// Controller-configuration bit 0: enable the keyboard interrupt (IRQ1).
const CONFIG_IRQ1_ENABLE: u8 = 0x01;

/// IRQ line this module owns. 1 = keyboard on the master 8259.
pub const IRQ_KEYBOARD: u8 = 1;

/// Bounded waits, so a controller that never responds can't hang the
/// boot forever -- a timeout is a reportable failure, not an infinite
/// silent spin.
const MAX_WAIT_SPINS: u32 = 1_000_000;

/// Incremented once per keyboard IRQ handled.
static SCANCODES: AtomicU64 = AtomicU64::new(0);
/// The most recently read scancode (`0xFF` until one arrives).
static LAST_SCANCODE: AtomicU64 = AtomicU64::new(0xFF);
/// Modifier state and the extended-code prefix, for the session's
/// Ctrl+Alt+Del (reboot) and Ctrl+Alt+P (power off) requests.
static CTRL_DOWN: AtomicBool = AtomicBool::new(false);
static ALT_DOWN: AtomicBool = AtomicBool::new(false);
static EXT_NEXT: AtomicBool = AtomicBool::new(false);
static REBOOT_WANTED: AtomicBool = AtomicBool::new(false);
static POWEROFF_WANTED: AtomicBool = AtomicBool::new(false);

/// Scancode ring for the live shell's key reader. The IRQ handler is the
/// only producer and `pop_scancode` the only consumer, so one key of a fast
/// make/break pair cannot overwrite the other before the loop runs. Bounded:
/// a full ring drops the newest byte rather than corrupting the oldest.
const KEY_RING_LEN: usize = 64;
static mut KEY_RING: [u8; KEY_RING_LEN] = [0; KEY_RING_LEN];
static KEY_HEAD: AtomicUsize = AtomicUsize::new(0);
static KEY_TAIL: AtomicUsize = AtomicUsize::new(0);

fn push_key_ring(byte: u8) {
    let head = KEY_HEAD.load(Ordering::Relaxed);
    let next = (head + 1) % KEY_RING_LEN;
    if next == KEY_TAIL.load(Ordering::Acquire) {
        return;
    }
    let slot = core::ptr::addr_of_mut!(KEY_RING) as *mut u8;
    unsafe {
        slot.add(head).write(byte);
    }
    KEY_HEAD.store(next, Ordering::Release);
}

/// Drops every scancode queued so far. The live shell calls this once at
/// start so boot-time proof injections cannot act as session keys.
pub fn clear_ring() {
    let head = KEY_HEAD.load(Ordering::Acquire);
    KEY_TAIL.store(head, Ordering::Release);
}

/// Pops the oldest raw scancode byte the IRQ queued, or `None` when empty.
pub fn pop_scancode() -> Option<u8> {
    let tail = KEY_TAIL.load(Ordering::Relaxed);
    if tail == KEY_HEAD.load(Ordering::Acquire) {
        return None;
    }
    let slot = core::ptr::addr_of!(KEY_RING) as *const u8;
    let byte = unsafe { slot.add(tail).read() };
    KEY_TAIL.store((tail + 1) % KEY_RING_LEN, Ordering::Release);
    Some(byte)
}

/// Takes and clears a Ctrl+Alt+Del request seen by the keyboard IRQ.
pub fn take_reboot_request() -> bool {
    REBOOT_WANTED.swap(false, Ordering::AcqRel)
}

/// Takes and clears a Ctrl+Alt+P request seen by the keyboard IRQ.
pub fn take_poweroff_request() -> bool {
    POWEROFF_WANTED.swap(false, Ordering::AcqRel)
}

pub fn scancodes_received() -> u64 {
    SCANCODES.load(Ordering::Relaxed)
}

pub fn last_scancode() -> u8 {
    LAST_SCANCODE.load(Ordering::Relaxed) as u8
}

unsafe fn read_status() -> u8 {
    Port::<u8>::new(PS2_STATUS).read()
}

unsafe fn read_data() -> u8 {
    Port::<u8>::new(PS2_DATA).read()
}

unsafe fn wait_input_empty() {
    let mut spins = 0u32;
    while read_status() & STATUS_IBF != 0 && spins < MAX_WAIT_SPINS {
        spins += 1;
    }
}

unsafe fn wait_output_full() {
    let mut spins = 0u32;
    while read_status() & STATUS_OBF == 0 && spins < MAX_WAIT_SPINS {
        spins += 1;
    }
}

unsafe fn write_command(byte: u8) {
    wait_input_empty();
    Port::<u8>::new(PS2_STATUS).write(byte);
}

unsafe fn write_data(byte: u8) {
    wait_input_empty();
    Port::<u8>::new(PS2_DATA).write(byte);
}

/// Reads and discards whatever is currently in the output buffer
/// (bounded, so a stuck OBF bit can't loop forever). Used to clear any
/// power-on/stale byte before the self-test so the injected scancode is
/// unambiguously the one observed.
unsafe fn drain() {
    let mut n = 0;
    while read_status() & STATUS_OBF != 0 && n < 16 {
        let _ = read_data();
        n += 1;
    }
}

/// Enables the keyboard interface and the keyboard interrupt (IRQ1) at
/// the controller. Does NOT touch the PIC mask -- `kernel_main` unmasks
/// IRQ1 only after `idt::init` has installed the vector-0x21 handler,
/// so there is no window where IRQ1 could fire with nothing to handle
/// it.
///
/// # Safety
/// Must be called after `idt::init` and at most once.
pub unsafe fn init() {
    // Clear any byte left in the output buffer (QEMU's emulated 8042,
    // like real hardware, may have a self-test byte waiting).
    drain();

    // Make sure the keyboard interface itself is enabled; firmware can
    // leave it disabled.
    write_command(CMD_ENABLE_KEYBOARD);
    drain();

    // Read the controller configuration byte, set the keyboard-IRQ
    // enable bit, and write it back. Reading the config puts it in the
    // output buffer *before* bit 0 is set, so this cannot itself raise
    // a spurious IRQ1: the line is only asserted once OBF is set *and*
    // the enable bit is set.
    write_command(CMD_READ_CONFIG);
    wait_output_full();
    let config = read_data();

    write_command(CMD_WRITE_CONFIG);
    write_data(config | CONFIG_IRQ1_ENABLE);
    drain();
}

/// Injects `scancode` through the controller's own output buffer, which
/// raises IRQ1 exactly as a real keystroke would. This is the guest
/// generating its own deterministic input -- no human, no QEMU monitor.
///
/// # Safety
/// IRQ1 must be unmasked (or about to be) with the vector-0x21 handler
/// installed, so the injected byte is consumed.
pub unsafe fn inject(scancode: u8) {
    write_command(CMD_WRITE_OUTBUF);
    write_data(scancode);
}

/// Called from the vector-0x21 handler on every keyboard interrupt:
/// read the scancode out of the output buffer (which also deasserts the
/// controller's IRQ line) and count it, AND queue it raw in the input
/// ring (`experimental::input`) -- the kernel does not decode it; the
/// `0x84` gate's INPUT_POLL row hands the oldest raw byte to the holder
/// of an Input capability.
pub fn handle() {
    unsafe {
        if read_status() & STATUS_OBF != 0 {
            let scancode = read_data();
            if EXT_NEXT.swap(false, Ordering::AcqRel) {
                // Extended key: Delete is 0x53. Only Ctrl+Alt+Del asks for a
                // reboot; the release code (0xD3) does not.
                if scancode == 0x53 && CTRL_DOWN.load(Ordering::Acquire) && ALT_DOWN.load(Ordering::Acquire) {
                    REBOOT_WANTED.store(true, Ordering::Release);
                }
            } else if scancode == 0xe0 {
                EXT_NEXT.store(true, Ordering::Release);
            } else {
                match scancode {
                    0x1d => CTRL_DOWN.store(true, Ordering::Release),
                    0x9d => CTRL_DOWN.store(false, Ordering::Release),
                    0x38 => ALT_DOWN.store(true, Ordering::Release),
                    0xb8 => ALT_DOWN.store(false, Ordering::Release),
                    // P (0x19) with Ctrl+Alt asks for a clean power off.
                    0x19 if CTRL_DOWN.load(Ordering::Acquire) && ALT_DOWN.load(Ordering::Acquire) => {
                        POWEROFF_WANTED.store(true, Ordering::Release);
                    }
                    _ => {}
                }
            }
            LAST_SCANCODE.store(scancode as u64, Ordering::Relaxed);
            push_key_ring(scancode);
            crate::experimental::input::push_keyboard_byte(scancode);
        }
    }
    SCANCODES.fetch_add(1, Ordering::Relaxed);
}
