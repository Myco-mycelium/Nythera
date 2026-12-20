//! Minimal ACPI bring-up: RSDP validation and RSDT/XSDT table
//! enumeration -- just enough to justify reclaiming the memory the
//! firmware labelled `AcpiReclaimable`.
//!
//! Closes the "ACPI-reclaimable memory reuse" gap named in
//! IMPLEMENTATION_STATUS.md. Per the ACPI spec, memory the firmware
//! reports as *reclaimable* holds ACPI tables that the OS may reuse
//! only once it is finished reading them. The frame allocator
//! (`crate::memory::frame_allocator`) deliberately refuses those
//! regions until [`crate::acpi`] says it's done with them -- which is
//! exactly what this module does: it reaches the tables via the RSDP
//! the loader handed off, validates them, and only then does
//! `kernel_main` release the regions back to the allocator.
//!
//! Honest scope: this kernel does **not** yet *interpret* any ACPI
//! table (no MADT/APIC setup, no FADT power management, no AML). It
//! reads the table headers to prove the tables are reachable and
//! valid, then frees the reclaimable regions. If a later subsystem
//! needs a table's contents, it must be copied before the reclaim --
//! stated here so the reclaim isn't mistaken for "ACPI is supported".
//!
//! Every read is against physical addresses (== virtual under this
//! kernel's identity map), so the bounds checks here are real
//! memory-safety checks, not formalities: lengths are capped and
//! table pointers are validated before the header is trusted.

use core::sync::atomic::{AtomicU16, AtomicU32, Ordering};
use x86_64::instructions::port::Port;

use crate::multiboot::AcpiRsdp;
use crate::serial_println;

/// PM1a/PM1b control-block ports and the \_S5 sleep type, read from the FADT
/// and DSDT before the reclaimable tables are released. Zero means the
/// table was absent or unreadable, so `poweroff` answers false.
static PM1A_CNT: AtomicU32 = AtomicU32::new(0);
static PM1B_CNT: AtomicU32 = AtomicU32::new(0);
static S5_TYPE: AtomicU16 = AtomicU16::new(0xffff);
static OEM_ID: [AtomicU32; 2] = [AtomicU32::new(0), AtomicU32::new(0)];
static OEM_TABLE: [AtomicU32; 2] = [AtomicU32::new(0), AtomicU32::new(0)];
static FADT_FOUND: core::sync::atomic::AtomicBool = core::sync::atomic::AtomicBool::new(false);

/// The firmware identity recorded at boot, for the live session's report.
pub fn reported_oem_id() -> [u8; 6] {
    let lo = OEM_ID[0].load(Ordering::Relaxed).to_le_bytes();
    let hi = OEM_ID[1].load(Ordering::Relaxed).to_le_bytes();
    [lo[0], lo[1], lo[2], lo[3], hi[0], hi[1]]
}

/// The firmware table id recorded at boot, for the live session's report.
pub fn reported_oem_table() -> [u8; 8] {
    let a = OEM_TABLE[0].load(Ordering::Relaxed).to_le_bytes();
    let b = OEM_TABLE[1].load(Ordering::Relaxed).to_le_bytes();
    [a[0], a[1], a[2], a[3], b[0], b[1], b[2], b[3]]
}

pub fn reported_fadt_found() -> bool {
    FADT_FOUND.load(Ordering::Relaxed)
}

/// Whether ACPI S5 was found and poweroff can be attempted.
pub fn poweroff_available() -> bool {
    PM1A_CNT.load(Ordering::Relaxed) != 0 && S5_TYPE.load(Ordering::Relaxed) != 0xffff
}

/// Requests ACPI S5 (soft off). Returns false when the firmware did not name
/// a usable PM1 control block and \_S5 package.
pub fn poweroff() -> bool {
    if !poweroff_available() {
        return false;
    }
    let pm1a = PM1A_CNT.load(Ordering::Relaxed);
    let ty = S5_TYPE.load(Ordering::Relaxed);
    let value = (ty << 10) | (1 << 13);
    let pm1b = PM1B_CNT.load(Ordering::Relaxed);
    unsafe {
        Port::<u16>::new(pm1a as u16).write(value);
        if pm1b != 0 {
            Port::<u16>::new(pm1b as u16).write(value);
        }
    }
    true
}

/// Resets the machine through the PCI reset-control register, with the 8042
/// keyboard-controller pulse as a fallback.
pub fn reboot() -> ! {
    unsafe {
        Port::<u8>::new(0xcf9).write(0x02);
        Port::<u8>::new(0xcf9).write(0x06);
        Port::<u8>::new(0x64).write(0xfe);
    }
    crate::hlt_loop();
}

/// Reads a package element value at `pos`, advancing past it. Handles the
/// AML integer encodings used for sleep type values: Zero/One/Ones, and the
/// Byte, Word, DWord and QWord prefixes.
unsafe fn aml_int(bytes: &[u8], pos: &mut usize) -> Option<u64> {
    let op = *bytes.get(*pos)?;
    *pos += 1;
    let value = match op {
        0x00 => 0,
        0x01 => 1,
        0xff => 0xffff_ffff,
        0x0a => {
            let v = *bytes.get(*pos)? as u64;
            *pos += 1;
            v
        }
        0x0b => {
            let lo = *bytes.get(*pos)? as u64;
            let hi = *bytes.get(*pos + 1)? as u64;
            *pos += 2;
            lo | (hi << 8)
        }
        0x0c => {
            let v = u32::from_le_bytes([
                *bytes.get(*pos)?,
                *bytes.get(*pos + 1)?,
                *bytes.get(*pos + 2)?,
                *bytes.get(*pos + 3)?,
            ]) as u64;
            *pos += 4;
            v
        }
        0x0e => {
            let mut raw = [0u8; 8];
            for byte in &mut raw {
                *byte = *bytes.get(*pos)?;
                *pos += 1;
            }
            u64::from_le_bytes(raw)
        }
        _ => return None,
    };
    Some(value)
}

/// Finds `\_S5` in a DSDT and returns SLP_TYPa (the first package element).
/// Accepts an optional root or parent prefix on the name segment and the
/// common AML integer forms, with bounds checks on every read; anything else
/// is `None`, never a guessed sleep type.
fn s5_sleep_type(dsdt: u64) -> Option<u16> {
    let len = read_table_length(dsdt)?;
    if !table_checksum_ok(dsdt) {
        return None;
    }
    let bytes = unsafe { core::slice::from_raw_parts(dsdt as *const u8, len as usize) };
    let name = [b'_', b'S', b'5', b'_'];
    for start in 0..bytes.len() {
        if bytes[start] != 0x08 {
            continue;
        }
        let mut pos = start + 1;
        // NameString can carry a root prefix ('\\', 0x5c) or parent prefixes
        // ('^', 0x5e) before the single NameSeg this parser accepts.
        while let Some(byte) = bytes.get(pos) {
            if *byte != 0x5c && *byte != 0x5e {
                break;
            }
            pos += 1;
        }
        if bytes.get(pos..pos.saturating_add(4)) != Some(&name[..]) {
            continue;
        }
        pos += 4;
        if *bytes.get(pos)? != 0x12 {
            continue;
        }
        pos += 1;
        // PkgLength includes its own bytes, so the package ends at pkg_start
        // plus the decoded length, not at the position after those bytes.
        let pkg_start = pos;
        let lead = *bytes.get(pos)?;
        pos += 1;
        let extra = (lead >> 6) as usize;
        let mut pkg_len = (lead & 0x0f) as usize;
        for i in 0..extra {
            pkg_len |= (*bytes.get(pos)? as usize) << (4 + 8 * i);
            pos += 1;
        }
        let end = pkg_start.saturating_add(pkg_len);
        if end > bytes.len() || pos >= end {
            continue;
        }
        let _num = *bytes.get(pos)?;
        pos += 1;
        if let Some(v) = unsafe { aml_int(bytes, &mut pos) } {
            if pos <= end && v < 8 {
                return Some(v as u16);
            }
        }
    }
    None
}

/// Reads the PM1 control blocks and DSDT address from a validated FADT.
fn read_fadt_power(fadt: u64, fadt_len: u32) {
    let base = fadt as *const u8;
    if fadt_len < 72 {
        return;
    }
    let rd32 = |off: usize| -> u32 {
        unsafe { core::ptr::read_unaligned(base.add(off) as *const u32) }
    };
    // FADT offsets 64 and 68 are PM1a_CNT_BLK and PM1b_CNT_BLK. Offsets 72
    // and 76 are PM2_CNT_BLK and PM_TMR_BLK, not the sleep control ports.
    let pm1a = rd32(64);
    let pm1b = rd32(68);
    if pm1a == 0 {
        return;
    }
    let mut dsdt = rd32(40) as u64;
    if fadt_len >= 148 {
        let xdsdt = unsafe { core::ptr::read_unaligned(base.add(140) as *const u64) };
        if xdsdt != 0 {
            dsdt = xdsdt;
        }
    }
    if dsdt == 0 {
        return;
    }
    if let Some(ty) = s5_sleep_type(dsdt) {
        PM1A_CNT.store(pm1a, Ordering::Relaxed);
        PM1B_CNT.store(pm1b, Ordering::Relaxed);
        S5_TYPE.store(ty, Ordering::Relaxed);
    }
}

/// ACPI table header: signature[4], length u32, revision u8, checksum
/// u8, then OEM id/table id/revisions. 36 bytes for every table type
/// this module reads.
const TABLE_HEADER_LEN: u32 = 36;

/// Upper bound on a single table's claimed length. Real ACPI tables are
/// small (a few KiB at most); this stops a malformed length from
/// walking this kernel across arbitrary memory while checksumming.
const MAX_TABLE_LEN: u32 = 64 * 1024;

/// Upper bound on how many tables we'll enumerate from the root table.
const MAX_TABLES: u32 = 128;

#[derive(Debug, Clone, Copy)]
pub struct AcpiInfo {
    pub revision: u8,
    pub table_count: u32,
    /// One of these is non-zero; which root table was used.
    pub used_xsdt: bool,
    /// The FADT's OEM ID (header bytes 10..16): the firmware vendor's
    /// own signature. `crate::platform_mode` reads this to tell an
    /// Apple or Microsoft machine from a generic one by what the
    /// firmware says about itself, not by guessing from the display.
    pub oem_id: [u8; 6],
    /// The FADT's OEM TABLE ID (header bytes 16..24): the board or
    /// product name the OEM wrote, for the boot transcript.
    pub oem_table_id: [u8; 8],
    /// Whether a FADT ("FACP") was found at all. The OEM fields are
    /// zero when it was not -- a fact the caller can see.
    pub fadt_found: bool,
}

impl AcpiInfo {
    pub fn oem_id(&self) -> &[u8] {
        &self.oem_id
    }

    pub fn oem_table_id(&self) -> &[u8] {
        &self.oem_table_id
    }
}

/// A table header's 4-byte signature.
fn table_signature(addr: u64) -> [u8; 4] {
    let p = addr as *const u8;
    unsafe { [*p, *p.add(1), *p.add(2), *p.add(3)] }
}

/// Validates the RSDP and enumerates the tables reachable from it.
/// Returns `None` if the RSDP checksum is wrong or the root table is
/// unusable -- in which case the caller must **not** reclaim the
/// reclaimable regions (we can't claim we've read them).
pub fn validate_and_enumerate(rsdp: &AcpiRsdp) -> Option<AcpiInfo> {
    if !validate_rsdp_checksum(rsdp) {
        return None;
    }

    let (root_addr, entry_size, used_xsdt) = if rsdp.xsdt_address != 0 {
        (rsdp.xsdt_address, 8u64, true)
    } else if rsdp.rsdt_address != 0 {
        (rsdp.rsdt_address as u64, 4u64, false)
    } else {
        return None;
    };

    let root_len = read_table_length(root_addr)?;
    if root_len < TABLE_HEADER_LEN {
        return None;
    }
    let entries = ((root_len - TABLE_HEADER_LEN) as u64) / entry_size;
    let entries = core::cmp::min(entries, MAX_TABLES as u64) as u32;

    let mut valid = 0u32;
    let mut oem_id = [0u8; 6];
    let mut oem_table_id = [0u8; 8];
    let mut fadt_found = false;
    for i in 0..entries {
        let entry_ptr = (root_addr + TABLE_HEADER_LEN as u64 + i as u64 * entry_size) as *const u8;
        let table_addr: u64 = if used_xsdt {
            unsafe { core::ptr::read_unaligned(entry_ptr as *const u64) }
        } else {
            (unsafe { core::ptr::read_unaligned(entry_ptr as *const u32) }) as u64
        };
        if table_addr == 0 {
            continue;
        }
        if table_checksum_ok(table_addr) {
            valid += 1;
            // The FADT is mandatory on every ACPI system and carries the
            // OEM identity fields in its header, so it is the one table
            // worth reading beyond counting. Its checksum was already
            // verified above, so a signature match here is trustworthy.
            if !fadt_found && table_signature(table_addr) == *b"FACP" {
                fadt_found = true;
                let base = table_addr as *const u8;
                // `b` for a byte within the header field: `i` is the table
                // index of the enclosing loop, and reusing it here read as
                // if these bytes belonged to that iteration.
                for b in 0..6 {
                    oem_id[b] = unsafe { *base.add(10 + b) };
                }
                for b in 0..8 {
                    oem_table_id[b] = unsafe { *base.add(16 + b) };
                }
                FADT_FOUND.store(true, Ordering::Relaxed);
                OEM_ID[0].store(u32::from_le_bytes([oem_id[0], oem_id[1], oem_id[2], oem_id[3]]), Ordering::Relaxed);
                OEM_ID[1].store(u32::from_le_bytes([oem_id[4], oem_id[5], 0, 0]), Ordering::Relaxed);
                OEM_TABLE[0].store(
                    u32::from_le_bytes([oem_table_id[0], oem_table_id[1], oem_table_id[2], oem_table_id[3]]),
                    Ordering::Relaxed,
                );
                OEM_TABLE[1].store(
                    u32::from_le_bytes([oem_table_id[4], oem_table_id[5], oem_table_id[6], oem_table_id[7]]),
                    Ordering::Relaxed,
                );
                if let Some(len) = read_table_length(table_addr) {
                    read_fadt_power(table_addr, len);
                }
            }
        }
    }

    Some(AcpiInfo {
        revision: rsdp.revision,
        table_count: valid,
        used_xsdt,
        oem_id,
        oem_table_id,
        fadt_found,
    })
}

/// The RSDP's own checksum: the first 20 bytes sum to zero (mod 256).
/// For ACPI 2.0+ RSDPs the extended checksum covering the full length
/// is a separate field; the 20-byte checksum is required in both forms
/// and is what we validate here (documented, not an oversight).
fn validate_rsdp_checksum(rsdp: &AcpiRsdp) -> bool {
    let base = rsdp.address as *const u8;
    let mut sum: u8 = 0;
    for i in 0..20 {
        sum = sum.wrapping_add(unsafe { *base.add(i) });
    }
    sum == 0
}

/// Reads a table's length field after validating the signature area is
/// minimally present. Returns `None` for an implausible length.
fn read_table_length(addr: u64) -> Option<u32> {
    let len = unsafe { core::ptr::read_unaligned((addr + 4) as *const u32) };
    if (TABLE_HEADER_LEN..=MAX_TABLE_LEN).contains(&len) {
        Some(len)
    } else {
        None
    }
}

/// Checks that a table's length is plausible and that every byte of the
/// table sums to zero (the ACPI table checksum contract).
fn table_checksum_ok(addr: u64) -> bool {
    let Some(len) = read_table_length(addr) else {
        return false;
    };
    let ptr = addr as *const u8;
    let mut sum: u8 = 0;
    for i in 0..len as u64 {
        sum = sum.wrapping_add(unsafe { *ptr.add(i as usize) });
    }
    sum == 0
}

/// Convenience wrapper: validate the RSDP carried by `multiboot` and
/// enumerate its tables, printing a one-line summary. Returns the parsed
/// info (or `None` plus a printed reason) so `kernel_main` can decide
/// whether reclaiming is justified.
pub fn init(rsdp: Option<AcpiRsdp>) -> Option<AcpiInfo> {
    let Some(rsdp) = rsdp else {
        serial_println!("  acpi: no RSDP tag supplied by the loader -- ACPI-reclaimable memory will not be reused");
        return None;
    };
    match validate_and_enumerate(&rsdp) {
        Some(info) => {
            serial_println!(
                "  acpi: RSDP v{} validated ({} root table), {} tables enumerated and checksum-verified",
                info.revision,
                if info.used_xsdt { "XSDT" } else { "RSDT" },
                info.table_count
            );
            if info.fadt_found {
                let oem = core::str::from_utf8(info.oem_id()).unwrap_or("??????").trim_end();
                let table = core::str::from_utf8(info.oem_table_id())
                    .unwrap_or("????????")
                    .trim_end();
                serial_println!(
                    "  acpi: FADT OEM ID \"{}\", OEM table ID \"{}\" (the firmware names its vendor)",
                    oem,
                    table
                );
                serial_println!(
                    "  acpi: S5 poweroff {}",
                    if poweroff_available() { "available" } else { "unavailable" }
                );
            }
            Some(info)
        }
        None => {
            serial_println!("  acpi: RSDP present but failed validation (checksum/root table unusable) -- not reclaiming");
            None
        }
    }
}
