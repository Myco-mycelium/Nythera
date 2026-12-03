//! Hand-rolled UEFI firmware interface (Phase 10).
//!
//! Zero dependencies by an explicit choice recorded in Cargo.toml: this
//! module declares, at the exact layouts the UEFI spec fixes for
//! x86_64, only the slice of the firmware surface this stub uses --
//! console output, the boot-services memory/exit primitives, the
//! runtime-services variable reader, and the configuration table walk
//! for the ACPI RSDP. Everything here is C-ABI: the EFI calling
//! convention on x86_64 is the Microsoft x64 ABI, which is exactly
//! what Rust's stable `efiapi` ABI compiles to on this target, so the
//! function pointer types below are declared `extern "efiapi"`.
//!
//! Rule kept from every other hand-written module in this kernel: a
//! malformed or adversarial firmware surface must refuse loudly, never
//! dereference a pointer past the bounds the structure itself declares.

use core::ffi::c_void;

pub type Handle = *mut c_void;
/// EFI_STATUS is UINTN: 64-bit on x86_64. (A u32-typed status field
/// would silently truncate the high-bit failure namespace.)
pub type Status = u64;

pub const EFI_SUCCESS: Status = 0;
pub const EFI_BUFFER_TOO_SMALL: Status = 0x8000_0000_0000_0005;
pub const EFI_INVALID_PARAMETER: Status = 0x8000_0000_0000_0002;
pub const EFI_NOT_FOUND: Status = 0x8000_0000_0000_000E;
pub const EFI_SECURITY_VIOLATION: Status = 0x8000_0000_0000_001A;

// EFI System Table's own header signature, read back as a fact.
pub const EFI_SYSTEM_TABLE_SIGNATURE: u64 = 0x5453_5953_2049_4249; // "IBI SYST"

// Memory types (UEFI spec, EFI_MEMORY_TYPE).
pub const MT_RESERVED: u32 = 0;
pub const MT_LOADER_CODE: u32 = 1;
pub const MT_LOADER_DATA: u32 = 2;
pub const MT_BS_CODE: u32 = 3;
pub const MT_BS_DATA: u32 = 4;
pub const MT_RT_CODE: u32 = 5;
pub const MT_RT_DATA: u32 = 6;
pub const MT_CONVENTIONAL: u32 = 7;
pub const MT_UNUSABLE: u32 = 8;
pub const MT_ACPI_RECLAIM: u32 = 9;
pub const MT_ACPI_NVS: u32 = 10;
pub const MT_MMIO: u32 = 11;

// GetMemoryMap's required descriptor version.
pub const MEMORY_DESCRIPTOR_VERSION: u32 = 1;

// AllocatePages types.
pub const ALLOC_ANY: u32 = 0;
pub const ALLOC_MAX_ADDRESS: u32 = 1;
pub const ALLOC_ADDRESS: u32 = 2;

// Variable attributes: SecureBoot's read requires nonvolatile presence;
// the round-trip check's own scratch variable is deliberately VOLATILE
// (no NON_VOLATILE bit) so the boot never writes firmware NVRAM.
pub const VARIABLE_ATTRIBUTE_NONVOLATILE: u32 = 0x1;
pub const VARIABLE_ATTRIBUTE_BOOTSERVICE: u32 = 0x2;
pub const VARIABLE_ATTRIBUTE_RUNTIME: u32 = 0x4;
/// EFI_VARIABLE_TIME_BASED_AUTHENTICATED_WRITE_ACCESS (0x20): the
/// attribute bit edk2's auth-variable service requires on every
/// db/dbx/dbt/KEK/PK update (see boot.rs's enrollment for the exact
/// SetupMode contract).
pub const VARIABLE_ATTRIBUTE_TIME_BASED_AUTHENTICATED: u32 = 0x20;

/// One entry of the boot-services memory map (40 bytes as the spec
/// fixes it for x86_64).
#[repr(C)]
#[derive(Clone, Copy)]
pub struct MemoryDescriptor {
    pub r#type: u32,
    pub pad: u32,
    pub physical_start: u64,
    pub virtual_start: u64,
    pub number_of_pages: u64,
    pub attribute: u64,
}

/// EFI_LOADED_IMAGE_PROTOCOL (UEFI 2.10 section 9.2), truncated at
/// `image_size`: the two facts this stub needs are where firmware
/// actually put the image and how big it is. The leading members exist
/// only to put those two at the spec's offsets and are never read.
#[repr(C)]
pub struct LoadedImage {
    pub _revision: u32,
    pub _pad: u32,
    pub _parent_handle: Handle,
    pub _system_table: *const SystemTable,
    pub _device_handle: Handle,
    pub _file_path: *const c_void,
    pub _reserved: *mut c_void,
    pub _load_options_size: u32,
    pub _pad2: u32,
    pub _load_options: *const c_void,
    pub image_base: u64,
    pub image_size: u64,
}

/// A 128-bit GUID, stored in the spec's little-endian mixed form.
#[repr(C)]
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Guid([u8; 16]);

impl Guid {
    /// Builds from the "canonical" compact string form
    /// (`time-low`/`time-mid`/`time-high-and-version`/clock-seq-and-node)
    /// the spec prints everywhere.
    /// The 16 GUID bytes in wire order (first-struct-field first):
    /// the byte layout signature-list entries and variable names use.
    pub const fn bytes(&self) -> [u8; 16] {
        self.0
    }

    pub const fn new(time_low: u32, time_mid: u16, time_hi: u16, rest: [u8; 8]) -> Self {
        Guid([
            time_low as u8,
            (time_low >> 8) as u8,
            (time_low >> 16) as u8,
            (time_low >> 24) as u8,
            time_mid as u8,
            (time_mid >> 8) as u8,
            time_hi as u8,
            (time_hi >> 8) as u8,
            rest[0],
            rest[1],
            rest[2],
            rest[3],
            rest[4],
            rest[5],
            rest[6],
            rest[7],
        ])
    }
}

/// EFI_GLOBAL_VARIABLE -- the vendor GUID firmware-owned variables live in.
pub const GLOBAL_VARIABLE_GUID: Guid =
    Guid::new(0x8be4df61, 0x93ca, 0x11d2, [0xaa, 0x0d, 0x00, 0xe0, 0x98, 0x03, 0x2b, 0x8c]);

/// ACPI 2.0 configuration-table GUID (RSDP ≥ rev 2 carrier's table).
pub const ACPI_20_TABLE_GUID: Guid =
    // ACPI 2.0 table GUID: {8868e871-e4f1-11d3-bc22-0080c73c8881}
    Guid::new(0x8868e871, 0xe4f1, 0x11d3, [0xbc, 0x22, 0x00, 0x80, 0xc7, 0x3c, 0x88, 0x81]);

/// ACPI 1.0 configuration-table GUID.
pub const ACPI_10_TABLE_GUID: Guid =
    Guid::new(0xeb9d2d31, 0x2d88, 0x11d3, [0x9a, 0x16, 0x00, 0x90, 0x27, 0x3f, 0xc1, 0x4d]);

/// This stub's OWN vendor GUID for the variable-services round trip's
/// scratch variable. DELIBERATELY NOT EFI_GLOBAL_VARIABLE: that GUID
/// namespace is reserved for spec-defined names, and edk2 firmware
/// (OVMF included) refuses SetVariable of an unknown name there with
/// EFI_INVALID_PARAMETER. A vendor-owned namespace is the spec-legal
/// home for a stub-created variable.
pub const VARCHK_VENDOR_GUID: Guid =
    Guid::new(0x6e1d14a1, 0x2b4f, 0x4b8a, [0x9c, 0xd1, 0x37, 0x4a, 0xd1, 0x94, 0x0f, 0x2b]);

/// EFI_IMAGE_SECURITY_DATABASE_GUID -- the `db` (and `dbx`) variable
/// GUID: the authorized-signature database UEFI secure boot validates
/// images against (UEFI 2.10 section 32.4.1).
pub const IMAGE_SECURITY_DATABASE_GUID: Guid =
    Guid::new(0xd719b2cb, 0x3d3a, 0x4596, [0xa3, 0xbc, 0xda, 0xd0, 0x0e, 0x67, 0x65, 0x6f]);

/// EFI_LOADED_IMAGE_PROTOCOL_GUID -- {5b1b31a1-9562-11d2-8e3f-00a0c969723b}.
pub const LOADED_IMAGE_GUID: Guid =
    Guid::new(0x5b1b31a1, 0x9562, 0x11d2, [0x8e, 0x3f, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b]);

/// EFI_CERT_X509_GUID -- the signature-list entry type for a wrapped
/// X.509 certificate (the shape the stub enrolls its anchor in).
pub const CERT_X509_GUID: Guid =
    // NOTE on the byte order this constructor serializes: the spec's
    // EFI_GUID is little-endian per field on the wire, so time_mid is
    // 0x94e4 (canonical edk2) and NOT "0xe494" -- a prior constant in
    // this slot read 0xe494, whose LE bytes are (94, e4) instead of the
    // (e4, 94) every real store carries. The self-consistent-but-wrong
    // pair it made with the host-side generators passed every
    // generated control and the OVMF dbx NEGATIVES, and only exposed
    // itself when a REAL firmware-served MokList (the ".ms"-
    // composition's 932-byte leaf enrollment) failed the compare this
    // wrong constant -- see the 2026-10-29 increment in
    // IMPLEMENTATION_STATUS.md.
    Guid::new(0xa5c059a1, 0x94e4, 0x4aa7, [0x87, 0xb5, 0xab, 0x15, 0x5c, 0x2b, 0xf0, 0x72]);

/// EFI_CERT_X509_SHA256_GUID -- the signature-list entry type for a
/// *revocation by hash*: the entry carries `EFI_TIME RevocationDate`
/// (16 bytes) followed by the SHA-256 of the certificate's
/// To-Be-Signed content (UEFI 2.10 section 32.4.1, the
/// EFI_CERT_X509_SHA256 row of the signature-data table: "a signature
/// containing the SHA256 hash of an X.509 certificate's To-Be-Signed
/// contents, and a time of revocation"). This is the form real-world
/// Microsoft dbx updates use for revoked CA certificates.
pub const CERT_X509_SHA256_GUID: Guid =
    // Canonical edk2 {{?)): 3bd2a492-96c0-4079-b420-fcf98ef103ed -- a
    // prior constant in this slot was a GUID that exists nowhere in
    // the spec (44689f75-9e64-...), self-consistent only with the
    // host-side blob generators that carried the same wrong bytes.
    Guid::new(0x3bd2a492, 0x96c0, 0x4079, [0xb4, 0x20, 0xfc, 0xf9, 0x8e, 0xf1, 0x03, 0xed]);
/// shim's vendor GUID -- the namespace shim's own MokList (and
/// MokListX etc.) variables live under; the stub's MOK trust
/// extension reads `MokList` there (mok.rs).
/// EFI_GRAPHICS_OUTPUT_PROTOCOL_GUID (9042a9de-23dc-4a38-96fb-7aded080516a).
/// Located BEFORE ExitBootServices so the kernel can bind its framebuffer
/// driver on this boot path too (the BIOS path gets the same fact from
/// Multiboot2 tag 8; here there is no Multiboot2 loader, so the stub
/// writes the tag itself).
pub const GOP_GUID: Guid = Guid::new(
    0x9042_a9de,
    0x23dc,
    0x4a38,
    [0x96, 0xfb, 0x7a, 0xde, 0xd0, 0x80, 0x51, 0x6a],
);

/// EFI_GRAPHICS_OUTPUT_PROTOCOL, typed only as far as the mode pointer.
#[repr(C)]
pub struct GraphicsOutputProtocol {
    pub query_mode: usize,
    pub set_mode: usize,
    pub blt: usize,
    pub mode: *const GraphicsOutputMode,
}

#[repr(C)]
pub struct GraphicsOutputMode {
    pub max_mode: u32,
    pub mode: u32,
    pub info: *const GraphicsOutputModeInfo,
    pub size_of_info: usize,
    pub frame_buffer_base: u64,
    pub frame_buffer_size: usize,
}

/// EFI_GRAPHICS_OUTPUT_MODE_INFORMATION. `pixel_format` is 0 for
/// PixelRedGreenBlueReserved8BitPerColor, 1 for the blue-first variant,
/// 2 for PixelBitMask, 3 for PixelBltOnly.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct GraphicsOutputModeInfo {
    pub version: u32,
    pub horizontal_resolution: u32,
    pub vertical_resolution: u32,
    pub pixel_format: u32,
    pub red_mask: u32,
    pub green_mask: u32,
    pub blue_mask: u32,
    pub reserved_mask: u32,
    pub pixels_per_scan_line: u32,
}

pub const MOK_SHIM_GUID: Guid =
    Guid::new(0x605dab50, 0xe046, 0x4300, [0xab, 0xb6, 0x3d, 0xd8, 0x10, 0xdd, 0x8b, 0x23]);

/// EFI_CERT_TYPE_PKCS7_GUID -- the CertType an EFI_WIN_CERTIFICATE_UEFI_GUID
/// descriptor claims; edk2 expects exactly it on an auth2 package.
pub const CERT_TYPE_PKCS7_GUID: Guid =
    Guid::new(0x4aafd29d, 0x68df, 0x49ee, [0x8a, 0xa9, 0x34, 0x7d, 0x37, 0x56, 0x65, 0xa7]);

/// EFI_TIME as the spec fixes it: 16 bytes (2+1+1+1+1+1+1 + 4 + 2+1+1).
#[repr(C)]
#[derive(Clone, Copy)]
pub struct EfiTime {
    pub year: u16,
    pub month: u8,
    pub day: u8,
    pub hour: u8,
    pub minute: u8,
    pub second: u8,
    pub pad1: u8,
    pub nanosecond: u32,
    pub time_zone: u16,
    pub daylight: u8,
    pub pad2: u8,
}

impl EfiTime {
    pub const fn zero() -> Self {
        EfiTime {
            year: 0,
            month: 0,
            day: 0,
            hour: 0,
            minute: 0,
            second: 0,
            pad1: 0,
            nanosecond: 0,
            time_zone: 0,
            daylight: 0,
            pad2: 0,
        }
    }
}

#[repr(C)]
pub struct TableHeader {
    pub signature: u64,
    pub revision: u32,
    pub header_size: u32,
    pub crc32: u32,
    pub _reserved: u32,
}

/// `UINTN` is `usize` on x86_64.

/// The EFI_SYSTEM_TABLE: typed only where this stub reads it.
#[repr(C)]
pub struct SystemTable {
    pub hdr: TableHeader,
    pub firmware_vendor: usize,
    /// u32 + pad3 to the next 8-byte field (spec: FirmwareRevision at 32,
    /// ConsoleInHandle at 40). A clean record of the pad, not an accident.
    pub firmware_revision_and_pad: u64,
    pub console_in_handle: Handle,
    pub con_in: usize,
    pub console_out_handle: Handle,
    pub con_out: *const SimpleTextOut,
    pub standard_error_handle: Handle,
    pub std_err: usize,
    pub runtime_services: *const RuntimeServices,
    pub boot_services: *const BootServices,
    pub number_of_table_entries: usize,
    pub configuration_table: *const ConfigurationTable,
}

#[repr(C)]
pub struct ConfigurationTable {
    pub vendor_guid: Guid,
    pub vendor_table: *mut c_void,
}

/// The SIMPLE_TEXT_OUTPUT_PROTOCOL surface used: `output_string` and
/// `clear_screen`-slot filler so the struct layout is explicit.
#[repr(C)]
pub struct SimpleTextOut {
    pub reset: unsafe extern "efiapi" fn(*const SimpleTextOut, u8) -> Status,
    pub output_string: unsafe extern "efiapi" fn(*const SimpleTextOut, *const u16) -> Status,
    pub test_string: usize,
    pub query_mode: usize,
    pub set_mode: usize,
    pub enable_cursor: usize,
    pub clear_screen: usize,
    pub set_attribute: usize,
}

/// EFI_BOOT_SERVICES, typed only at the three functions this stub uses;
/// every other slot is carried as an opaque pointer so the offsets stay
/// conversion-visible if the spec ever grows above.
#[repr(C)]
pub struct BootServices {
    pub hdr: TableHeader,
    pub raise_tpl: usize,
    pub restore_tpl: usize,
    pub allocate_pages: unsafe extern "efiapi" fn(
        // EFI_BOOT_SERVICES functions are free functions: they carry no
        // `This` parameter (unlike protocol member functions such as
        // SimpleTextOut.OutputString). Passing one probed as EINVAL on
        // every boot-services call; the register shift WAS the bug.
        u32,
        u32,
        usize,
        *mut u64,
    ) -> Status,
    pub free_pages: usize,
    /// (map_size bytes, mmap, key, desc_size, desc_version)
    pub get_memory_map: unsafe extern "efiapi" fn(
        *mut usize,
        *mut MemoryDescriptor,
        *mut u64,
        *mut usize,
        *mut u32,
    ) -> Status,
    pub allocate_pool: unsafe extern "efiapi" fn(
        u32,
        usize,
        *mut c_void,
    ) -> Status,
    pub free_pool: usize,
    pub create_event: usize,
    pub set_timer: usize,
    pub wait_for_event: usize,
    pub signal_event: usize,
    pub close_event: usize,
    pub check_event: usize,
    pub install_protocol_interface: usize,
    pub reinstall_protocol_interface: usize,
    pub uninstall_protocol_interface: usize,
    pub handle_protocol: usize,
    pub reserved: usize,
    pub register_protocol_notify: usize,
    pub locate_handle: usize,
    pub locate_device_path: usize,
    pub install_configuration_table: usize,
    pub load_image: usize,
    pub start_image: usize,
    pub exit: usize,
    pub unload_image: usize,
    pub exit_boot_services:
        unsafe extern "efiapi" fn(Handle, u64) -> Status,
    pub get_next_monotonic_count: usize,
    pub stall: usize,
    /// (count, code, data, extended)
    pub set_watchdog_timer:
        unsafe extern "efiapi" fn(usize, u64, u64) -> Status,
    pub connect_controller: usize,
    pub disconnect_controller: usize,
    pub open_protocol: usize,
    pub close_protocol: usize,
    pub open_protocol_information: usize,
    pub protocols_per_handle: usize,
    pub locate_handle_buffer: usize,
    pub locate_protocol: usize,
    pub install_multiple_protocol_interfaces: usize,
    pub uninstall_multiple_protocol_interfaces: usize,
    pub calculate_crc32: usize,
    pub copy_mem: usize,
    pub set_mem: usize,
    pub create_event_ex: usize,
}

/// EFI_RUNTIME_SERVICES, typed at `get_variable`.
#[repr(C)]
pub struct RuntimeServices {
    pub hdr: TableHeader,
    /// (time: *mut EfiTime) -- the enrollment's AUTH2 TimeStamp comes
    /// from here, so the firmware's own clock datums the write.
    pub get_time: unsafe extern "efiapi" fn(*mut EfiTime) -> Status,
    pub set_time: usize,
    pub get_wakeup_time: usize,
    pub set_wakeup_time: usize,
    pub set_virtual_address_map: usize,
    pub convert_pointer: usize,
    /// (variable_name: *const u16, guid: *const Guid, attributes: *mut u32,
    ///  data_size: *mut usize, data: *mut c_void)
    pub get_variable: unsafe extern "efiapi" fn(
        *const u16,
        *const Guid,
        *mut u32,
        *mut usize,
        *mut c_void,
    ) -> Status,
    pub get_next_variable_name: usize,
    /// (variable_name: *const u16, guid: *const Guid, attributes: u32,
    ///  data_size: usize, data: *mut c_void); a data_size 0 with a null
    /// data pointer deletes the variable (spec: SetVariable semantics).
    pub set_variable: unsafe extern "efiapi" fn(
        *const u16,
        *const Guid,
        u32,
        usize,
        *const c_void,
    ) -> Status,
    pub get_next_high_monotonic_count: usize,
    pub reset_system: usize,
    pub update_capsule: usize,
    pub query_capsule_capabilities: usize,
    pub query_variable_info: usize,
}

// ---- offset assertions: the spec fixes these, so the compiler enforces
// that the hand-rolled layout cannot silently drift. ----
const _: () = assert!(core::mem::size_of::<TableHeader>() == 24);
const _: () = assert!(core::mem::size_of::<EfiTime>() == 16);
const _: () = assert!(core::mem::size_of::<MemoryDescriptor>() == 40);
const _: () = assert!(core::mem::size_of::<RuntimeServices>() == 24 + 14 * 8);
const _: () = assert!(core::mem::size_of::<BootServices>() == 376);
const _: () = assert!(core::mem::offset_of!(SystemTable, con_out) == 64);
const _: () = assert!(core::mem::offset_of!(SystemTable, runtime_services) == 88);
const _: () = assert!(core::mem::offset_of!(SystemTable, boot_services) == 96);

pub fn status_string(status: Status) -> &'static str {
    match status {
        EFI_SUCCESS => "EFI_SUCCESS",
        EFI_INVALID_PARAMETER => "EFI_INVALID_PARAMETER",
        EFI_BUFFER_TOO_SMALL => "EFI_BUFFER_TOO_SMALL",
        EFI_NOT_FOUND => "EFI_NOT_FOUND",
        EFI_SECURITY_VIOLATION => "EFI_SECURITY_VIOLATION",
        _ => "<other>",
    }
}
