//! The ONE definition of the boot paths' identity window.
//!
//! Both boot paths build the same early paging structure before any Rust
//! allocator exists: an identity map of physical `0..IDENTITY_WINDOW_BYTES`
//! using 2MiB pages (one page directory per 1GiB span). Everything the
//! kernel touches before its own page tables are live -- the kernel image,
//! the heap's backing frames, the framebuffer when it sits low -- must fall
//! inside that window, because outside it a plain physical address is an
//! unmapped page and the first write triple-faults.
//!
//! The consumers of this value are deliberately not allowed their own copy:
//!
//!   * `boot/boot.s` sizes its static page tables from
//!     `IDENTITY_WINDOW_BYTES`; `build.sh` reads this file's constant and
//!     hands it to `as` as `--defsym` (the assembler cannot read Rust), and
//!     boot.s `.error`s if the symbol is missing.
//!   * `memory::frame_allocator` refuses to hand out a frame at or above it.
//!   * `devices::framebuffer` uses it to decide whether a surface is
//!     already mapped by the boot tables or needs its own 4K mapping.
//!   * the UEFI stub compiles this same file (`#[path]` from
//!     `uefi/src/main.rs`) to size its allocated tables and to refuse a
//!     firmware allocation or memory-map buffer outside the window.
//!
//! That last point is the bug this file exists to prevent: the window used
//! to be four independent literals, and they drifted. The BIOS path mapped
//! 1GiB while the frame allocator happily walked past it (a triple fault on
//! any machine with more than 1GiB of RAM), the UEFI stub's own limit said
//! 1GiB and refused machines the firmware had plenty of low RAM on, and the
//! framebuffer driver refused every surface below 1GiB because 4K remapping
//! over the huge pages fails. One value, one place, four consumers.
//!
//! 4GiB is a hard ceiling for the BIOS path as written: its page-table fill
//! addresses each 2MiB page through 32-bit `%eax`, and a 4GiB window's last
//! page base is `0xFFE0_0000`. Widening the window means widening that fill
//! first (boot.s refuses to assemble a larger one). It is also why a machine
//! with more than 4GiB of RAM still only gets the RAM below 4GiB: the rest
//! is outside the map and the frame allocator leaves it alone rather than
//! writing into an unmapped page.

/// Top (exclusive) of the identity map both boot paths build: 4GiB.
pub const IDENTITY_WINDOW_BYTES: u64 = 0x1_0000_0000;

/// The huge-page size the window is built from: 2MiB.
pub const IDENTITY_PAGE_BYTES: u64 = 0x20_0000;

/// Entries in one page table page (PDPT or PD): 512 x 8 bytes.
pub const IDENTITY_PT_ENTRIES: usize = 512;

/// Page directories the window needs: one per 1GiB span (4 for 4GiB).
pub const IDENTITY_PD_COUNT: usize =
    ((IDENTITY_WINDOW_BYTES / IDENTITY_PAGE_BYTES) as usize) / IDENTITY_PT_ENTRIES;

/// Static paging-structure pages the UEFI stub allocates: PML4 + PDPT + one
/// page directory per GiB span (6 for a 4GiB window).
pub const IDENTITY_TABLE_PAGES: usize = 2 + IDENTITY_PD_COUNT;

// The two shapes the assembly and the stub's table builder assume: the
// window is a whole number of 2MiB pages, and each GiB span is a whole
// number of page-directory entries. A constant that breaks either would
// silently size the tables wrong, so it fails the build instead.
const _: () = assert!(IDENTITY_WINDOW_BYTES % IDENTITY_PAGE_BYTES == 0);
const _: () = assert!(
    (IDENTITY_PD_COUNT * IDENTITY_PT_ENTRIES) as u64 * IDENTITY_PAGE_BYTES
        == IDENTITY_WINDOW_BYTES
);
