//! APK boot proof: a real APK archive is opened, decompressed, its binary
//! manifest parsed, and the DEX inside executed by the Dalvik core.
//!
//! The fixture `userprog/hello.apk` is built by `tools/make_apk_fixture.py`.
//! It is a real ZIP archive with two DEFLATE-compressed entries
//! (`AndroidManifest.xml`, `classes.dex`) and one stored entry
//! (`META-INF/MANIFEST.MF`). The manifest is compiled binary XML with a
//! UTF-8 string pool; the DEX calls two framework methods through the
//! Dalvik core's native bridge (`Log.d` and `String.length`).
//!
//! Every negative control below runs on every boot on a copy of the real
//! fixture, and each expects a specific typed refusal.

use alloc::vec::Vec;

use crate::experimental::apk::{self, Apk, ApkError, Archive};
use crate::experimental::dalvik::{DalvikError, Vm};
use crate::experimental::dex;
use crate::serial_println;

static APK: &[u8] = include_bytes!("../../userprog/hello.apk");
static LAUNCH_APK: &[u8] = include_bytes!("../../userprog/launch.apk");
static APK_DEX: &[u8] = include_bytes!("../../userprog/classes_apk.dex");
static D8_DEX: &[u8] = include_bytes!("../../userprog/classes_d8.dex");
static ARRAY_DEX: &[u8] = include_bytes!("../../userprog/classes_arrays.dex");
static FLOW_DEX: &[u8] = include_bytes!("../../userprog/classes_flow.dex");
static THROW_DEX: &[u8] = include_bytes!("../../userprog/classes_throw.dex");
static SUPER_DEX: &[u8] = include_bytes!("../../userprog/classes_super.dex");
static INTERFACE_DEX: &[u8] = include_bytes!("../../userprog/classes_interface.dex");
static TYPE_DEX: &[u8] = include_bytes!("../../userprog/classes_type.dex");
static COV_DEX: &[u8] = include_bytes!("../../userprog/classes_cov.dex");
static MOVEEXC_DEX: &[u8] = include_bytes!("../../userprog/classes_moveexc.dex");
static MONITOR_DEX: &[u8] = include_bytes!("../../userprog/classes_monitor.dex");
static STRINGOPS_DEX: &[u8] = include_bytes!("../../userprog/classes_stringops.dex");
static BUILDER_DEX: &[u8] = include_bytes!("../../userprog/classes_builder.dex");
static INTEGER_DEX: &[u8] = include_bytes!("../../userprog/classes_integer.dex");
static MATH_DEX: &[u8] = include_bytes!("../../userprog/classes_math.dex");
static MATHOPS_DEX: &[u8] = include_bytes!("../../userprog/classes_mathops.dex");
static BOXEDBITS_DEX: &[u8] = include_bytes!("../../userprog/classes_boxedbits.dex");
static ROTBITS_DEX: &[u8] = include_bytes!("../../userprog/classes_rotbits.dex");
static BOXEDTEXT_DEX: &[u8] = include_bytes!("../../userprog/classes_boxedtext.dex");
static MATHFP_DEX: &[u8] = include_bytes!("../../userprog/classes_mathfp.dex");
static MATHROUND_DEX: &[u8] = include_bytes!("../../userprog/classes_mathround.dex");
static MATHSQRT_DEX: &[u8] = include_bytes!("../../userprog/classes_mathsqrt.dex");
static FLOATBITS_DEX: &[u8] = include_bytes!("../../userprog/classes_floatbits.dex");
static MATHACT_DEX: &[u8] = include_bytes!("../../userprog/classes_mathexact.dex");
static MATHSOFT_DEX: &[u8] = include_bytes!("../../userprog/classes_mathsoft.dex");
static SYSTEM_DEX: &[u8] = include_bytes!("../../userprog/classes_system.dex");
static STRSEARCH_DEX: &[u8] = include_bytes!("../../userprog/classes_strsearch.dex");
static STRCONV_DEX: &[u8] = include_bytes!("../../userprog/classes_strconv.dex");
static STRFIND_DEX: &[u8] = include_bytes!("../../userprog/classes_strfind.dex");
static STRREGION_DEX: &[u8] = include_bytes!("../../userprog/classes_strregion.dex");
static STRCHARS_DEX: &[u8] = include_bytes!("../../userprog/classes_strchars.dex");
static BOXEDFLOAT_DEX: &[u8] = include_bytes!("../../userprog/classes_boxedfloat.dex");
static FLOATCONST_DEX: &[u8] = include_bytes!("../../userprog/classes_floatconst.dex");
static BUILDER2_DEX: &[u8] = include_bytes!("../../userprog/classes_builder2.dex");
static LONG_DEX: &[u8] = include_bytes!("../../userprog/classes_long.dex");
static BUILDER3_DEX: &[u8] = include_bytes!("../../userprog/classes_builder3.dex");
static BUILDER4_DEX: &[u8] = include_bytes!("../../userprog/classes_builder4.dex");
static BUILDER5_DEX: &[u8] = include_bytes!("../../userprog/classes_builder5.dex");
static BUILDER6_DEX: &[u8] = include_bytes!("../../userprog/classes_builder6.dex");
static BUILDER7_DEX: &[u8] = include_bytes!("../../userprog/classes_builder7.dex");
static BUILDER8_DEX: &[u8] = include_bytes!("../../userprog/classes_builder8.dex");
static BUILDER9_DEX: &[u8] = include_bytes!("../../userprog/classes_builder9.dex");
static STRLOCALE_DEX: &[u8] = include_bytes!("../../userprog/classes_strlocale.dex");
static CHARSETOBJ_DEX: &[u8] = include_bytes!("../../userprog/classes_charsetobj.dex");
static MATHEDGE_DEX: &[u8] = include_bytes!("../../userprog/classes_mathedge.dex");
static STRINGCODEPOINTS_DEX: &[u8] = include_bytes!("../../userprog/classes_stringcodepoints.dex");
static BUILDER10_DEX: &[u8] = include_bytes!("../../userprog/classes_builder10.dex");
static STRINGINDENT_DEX: &[u8] = include_bytes!("../../userprog/classes_stringindent.dex");
static STRIPINDENT_DEX: &[u8] = include_bytes!("../../userprog/classes_stringstripindent.dex");
static STRINGFORMAT_DEX: &[u8] = include_bytes!("../../userprog/classes_stringformat.dex");
static CHARACTER_DEX: &[u8] = include_bytes!("../../userprog/classes_character.dex");
static CHARACTER2_DEX: &[u8] = include_bytes!("../../userprog/classes_character2.dex");
static CHARACTER3_DEX: &[u8] = include_bytes!("../../userprog/classes_character3.dex");
static REGEX_DEX: &[u8] = include_bytes!("../../userprog/classes_regex.dex");
static REGEX2_DEX: &[u8] = include_bytes!("../../userprog/classes_regex2.dex");
static REGEX3_DEX: &[u8] = include_bytes!("../../userprog/classes_regex3.dex");
static REGEX4_DEX: &[u8] = include_bytes!("../../userprog/classes_regex4.dex");
static REGEX5_DEX: &[u8] = include_bytes!("../../userprog/classes_regex5.dex");
static FORMATLOCALE_DEX: &[u8] = include_bytes!("../../userprog/classes_formatlocale.dex");
static CHARACTER4_DEX: &[u8] = include_bytes!("../../userprog/classes_character4.dex");
static CHARACTER5_DEX: &[u8] = include_bytes!("../../userprog/classes_character5.dex");
static CHARACTER6_DEX: &[u8] = include_bytes!("../../userprog/classes_character6.dex");
static CHARACTER7_DEX: &[u8] = include_bytes!("../../userprog/classes_character7.dex");
static CHARACTER8_DEX: &[u8] = include_bytes!("../../userprog/classes_character8.dex");
static INTSTREAM_DEX: &[u8] = include_bytes!("../../userprog/classes_intstream.dex");
static STREAMPIPE_DEX: &[u8] = include_bytes!("../../userprog/classes_streampipeline.dex");
static STREAMSORT_DEX: &[u8] = include_bytes!("../../userprog/classes_streamsort.dex");
static STREAMCOLLECT_DEX: &[u8] = include_bytes!("../../userprog/classes_streamcollect.dex");
static STREAMTERMINAL_DEX: &[u8] = include_bytes!("../../userprog/classes_streamterminal.dex");
static OPTIONAL_DEX: &[u8] = include_bytes!("../../userprog/classes_optional.dex");
static STREAMFACTORY_DEX: &[u8] = include_bytes!("../../userprog/classes_streamfactory.dex");
static STRCHARSET_DEX: &[u8] = include_bytes!("../../userprog/classes_strcharset.dex");
static STRCASE_DEX: &[u8] = include_bytes!("../../userprog/classes_strcase.dex");
static STRJOIN_DEX: &[u8] = include_bytes!("../../userprog/classes_strjoin.dex");
static STRLINES_DEX: &[u8] = include_bytes!("../../userprog/classes_strlines.dex");
static STRIP_DEX: &[u8] = include_bytes!("../../userprog/classes_strip.dex");
static STRVALUEOF_DEX: &[u8] = include_bytes!("../../userprog/classes_strvalueof.dex");
static LOG_DEX: &[u8] = include_bytes!("../../userprog/classes_log.dex");
static BOOLEAN_DEX: &[u8] = include_bytes!("../../userprog/classes_boolean.dex");
static INTRADIX_DEX: &[u8] = include_bytes!("../../userprog/classes_intradix.dex");
static LONGRADIX_DEX: &[u8] = include_bytes!("../../userprog/classes_longradix.dex");
static BOXED_DEX: &[u8] = include_bytes!("../../userprog/classes_boxed.dex");
static STRBYTES_DEX: &[u8] = include_bytes!("../../userprog/classes_strbytes.dex");
static STRBYTES2_DEX: &[u8] = include_bytes!("../../userprog/classes_strbytes2.dex");

const EOCD_OFF: usize = 970;
// AndroidManifest.xml: local header 0, data 49..265.
// classes.dex: local header 265, method field 273, name 295..306, data 306..689.
// META-INF/MANIFEST.MF: local header 689, stored data 739..782.
// Central directory: entry 0 at 782, entry 1 at 847, entry 2 at 904.
const DEX_CENTRAL: usize = 847;
const DEX_FLAGS_OFF: usize = DEX_CENTRAL + 8;
const DEX_METHOD_OFF: usize = DEX_CENTRAL + 10;
const DEX_CRC_OFF: usize = DEX_CENTRAL + 16;
const DEX_UNCOMP_OFF: usize = DEX_CENTRAL + 24;
const DEX_NAME_CENTRAL: usize = DEX_CENTRAL + 46;
const META_CENTRAL: usize = 904;
const META_CRC_OFF: usize = META_CENTRAL + 16;
const DEX_LOCAL: usize = 265;
const DEX_LOCAL_METHOD_OFF: usize = DEX_LOCAL + 8;
const DEX_LOCAL_NAME: usize = DEX_LOCAL + 30;
const DEX_DATA_OFF: usize = 306;

// EOCD fields: disk 974, cd_disk 976, entries-on-disk 978, total 980,
// cd_size 982, cd_offset 986.
const EOCD_DISK_OFF: usize = EOCD_OFF + 4;
const EOCD_TOTAL_OFF: usize = EOCD_OFF + 10;
const EOCD_CD_OFF_OFF: usize = EOCD_OFF + 16;

// RFC 1951 fixed-Huffman raw DEFLATE stream for
// "fixed huffman probe 0123456789" (zlib, wbits=-15, Z_FIXED).
const FIXED_PROBE_PLAIN: &[u8] = b"fixed huffman probe 0123456789";
const FIXED_PROBE_DEFLATE: &[u8] = &[
    0x4b, 0xcb, 0xac, 0x48, 0x4d, 0x51, 0xc8, 0x28, 0x4d, 0x4b, 0xcb, 0x4d, 0xcc, 0x53, 0x28,
    0x28, 0xca, 0x4f, 0x4a, 0x55, 0x30, 0x30, 0x34, 0x32, 0x36, 0x31, 0x35, 0x33, 0xb7, 0xb0,
    0x04, 0x00,
];

fn verdict(ok: bool) -> &'static str {
    if ok {
        "PASS"
    } else {
        "FAILED"
    }
}

fn patched(source: &[u8], at: usize, bytes: &[u8]) -> Vec<u8> {
    let mut out = source.to_vec();
    out[at..at + bytes.len()].copy_from_slice(bytes);
    out
}

fn find_bytes(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    if needle.is_empty() || needle.len() > haystack.len() {
        return None;
    }
    (0..=haystack.len() - needle.len()).find(|&at| haystack.get(at..at + needle.len()) == Some(needle))
}

fn run_container() -> bool {
    let archive = match Archive::new(APK) {
        Ok(archive) => archive,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to open hello.apk: {:?}", error);
            return false;
        }
    };
    let entries = archive.entries();
    let names_ok = entries.len() == 3
        && entries[0].name == b"AndroidManifest.xml"
        && entries[1].name == b"classes.dex"
        && entries[2].name == b"META-INF/MANIFEST.MF";
    let methods_ok = entries[0].method == 8
        && entries[0].compressed_size == 216
        && entries[0].uncompressed_size == 344
        && entries[1].method == 8
        && entries[1].compressed_size == 383
        && entries[1].uncompressed_size == 668
        && entries[2].method == 0
        && entries[2].compressed_size == 43;
    let dex_bytes = match archive.extract(b"classes.dex") {
        Ok(bytes) => bytes,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to extract classes.dex: {:?}", error);
            return false;
        }
    };
    let dex_ok = dex_bytes == APK_DEX && dex::verify(&dex_bytes).is_ok();
    let manifest_bytes = match archive.extract(b"AndroidManifest.xml") {
        Ok(bytes) => bytes,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to extract AndroidManifest.xml: {:?}",
                error
            );
            return false;
        }
    };
    let manifest_ok = match apk::parse_manifest(&manifest_bytes) {
        Ok(manifest) => {
            manifest.element == b"manifest" && manifest.package == b"dev.nyrqis.hello"
        }
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to parse AndroidManifest.xml: {:?}",
                error
            );
            false
        }
    };
    let stored_ok = archive.extract(b"META-INF/MANIFEST.MF").as_deref()
        == Ok(b"Manifest-Version: 1.0\r\nCreated-By: nyrqis\r\n".as_slice());
    let missing_ok = archive.extract(b"not-there").err() == Some(ApkError::MissingEntry);
    let apk_helper_ok = match Apk::new(APK) {
        Ok(apk) => {
            apk.primary_dex().as_deref() == Ok(APK_DEX)
                && matches!(apk.manifest(), Ok(manifest) if manifest.package == b"dev.nyrqis.hello")
        }
        Err(_) => false,
    };
    entries.len() == 3
        && names_ok
        && methods_ok
        && dex_ok
        && manifest_ok
        && stored_ok
        && missing_ok
        && apk_helper_ok
}

fn run_dalvik_from_apk() -> bool {
    let apk = match Apk::new(APK) {
        Ok(apk) => apk,
        Err(_) => return false,
    };
    let dex_bytes = match apk.primary_dex() {
        Ok(bytes) => bytes,
        Err(_) => return false,
    };
    if dex_bytes != APK_DEX {
        return false;
    }
    let mut vm = match Vm::new(&dex_bytes) {
        Ok(vm) => vm,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load DEX VM: {:?}", error);
            return false;
        }
    };
    let run_result = vm.invoke_static(b"Lnyrqis/apk/Hello;", b"run", &[]);
    let len_result = vm.invoke_static(b"Lnyrqis/apk/Hello;", b"len", &[]);
    let bad_args = vm.invoke_static(b"Lnyrqis/apk/Hello;", b"run", &[1])
        == Err(DalvikError::BadArguments);
    let missing_method = vm.invoke_static(b"Lnyrqis/apk/Hello;", b"nope", &[])
        == Err(DalvikError::MethodNotFound);
    let ok = run_result == Ok(42) && len_result == Ok(3) && bad_args && missing_method;
    serial_println!(
        "  experimental apk-demo: DEX from the APK -- run()={:?} (expect 42: Log.d returned 14, +28), len()={:?} (expect 3), wrong arity refused {}, missing method refused {} -- {}",
        run_result,
        len_result,
        verdict(bad_args),
        verdict(missing_method),
        verdict(ok)
    );
    ok
}

fn run_third_party_dex() -> bool {
    let mut vm = match Vm::new(D8_DEX) {
        Ok(vm) => vm,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_d8.dex: {:?}", error);
            return false;
        }
    };
    let object = match vm.new_instance(b"Ldev/nyrqis/probe/Beacon;") {
        Ok(object) => object,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED new_instance Beacon: {:?}", error);
            return false;
        }
    };
    let stamp: u64 = 0x1122_3344_5566_7788;
    let ctor = vm.invoke_instance(object, b"<init>", &[stamp]);
    let first = vm.invoke_instance(object, b"advance", &[5]);
    let second = vm.invoke_instance(object, b"advance", &[2]);
    let got_stamp = vm.invoke_instance(object, b"stamp", &[]);
    let label_handle = vm.static_field(b"Ldev/nyrqis/probe/Beacon;", b"label");
    let label_ok = matches!(label_handle, Ok(handle) if vm.string_bytes(handle) == Some(b"beacon"));
    let ok = ctor == Ok(0)
        && first == Ok(20)
        && second == Ok(22)
        && got_stamp == Ok(stamp)
        && label_ok;
    serial_println!(
        "  experimental apk-demo: third-party DEX execution -- d8-compiled Beacon: <init>(stamp)={:?}, advance(5)={:?} (expect 20), advance(2)={:?} (expect 22), stamp()={:#x}, static label={} -- {}",
        ctor,
        first,
        second,
        got_stamp.unwrap_or(0),
        if label_ok { "beacon" } else { "MISMATCH" },
        verdict(ok)
    );
    ok
}

fn run_inflate_vectors() -> bool {
    let fixed_ok = apk::inflate(FIXED_PROBE_DEFLATE, FIXED_PROBE_PLAIN.len())
        .as_deref()
        == Ok(FIXED_PROBE_PLAIN);
    // A hand-built stored block: BFINAL=1, BTYPE=00, LEN=3, NLEN=~3, "abc".
    let stored = [0x01u8, 0x03, 0x00, 0xFC, 0xFF, b'a', b'b', b'c'];
    let stored_ok = apk::inflate(&stored, 3).as_deref() == Ok(b"abc".as_slice());
    let stored_limit_ok = apk::inflate(&stored, 2).err()
        == Some(ApkError::BadDeflate("output exceeds declared size"));
    let bad_nlen = [0x01u8, 0x03, 0x00, 0x00, 0x00, b'a', b'b', b'c'];
    let bad_nlen_ok = apk::inflate(&bad_nlen, 3).err()
        == Some(ApkError::BadDeflate("stored length check failed"));
    let reserved = [0x07u8, 0, 0, 0, 0, 0, 0, 0];
    let reserved_ok = apk::inflate(&reserved, 8).err()
        == Some(ApkError::BadDeflate("reserved block type"));
    let ok = fixed_ok && stored_ok && stored_limit_ok && bad_nlen_ok && reserved_ok;
    serial_println!(
        "  experimental apk-demo: DEFLATE vectors -- fixed-Huffman {}, stored block {}, stored output limit {}, stored length check {}, reserved block type {} -- {}",
        verdict(fixed_ok),
        verdict(stored_ok),
        verdict(stored_limit_ok),
        verdict(bad_nlen_ok),
        verdict(reserved_ok),
        verdict(ok)
    );
    ok
}

fn run_container_refusals() -> bool {
    let bad_eocd = Archive::new(&patched(APK, EOCD_OFF, &[0, 0, 0, 0])).err()
        == Some(ApkError::NoEndOfCentralDirectory);
    let truncated = Archive::new(APK.get(..500).unwrap_or(&[])).err()
        == Some(ApkError::NoEndOfCentralDirectory);
    let bad_cd = match Archive::new(&patched(APK, EOCD_CD_OFF_OFF, &0x000F_FFF0u32.to_le_bytes())) {
        Ok(archive) => archive.extract(b"classes.dex").err() == Some(ApkError::BadCentralDirectory),
        Err(error) => error == ApkError::BadCentralDirectory,
    };
    let multi_disk = Archive::new(&patched(APK, EOCD_DISK_OFF, &1u16.to_le_bytes())).err()
        == Some(ApkError::MultiDiskUnsupported);
    let zip64 = Archive::new(&patched(APK, EOCD_TOTAL_OFF, &0xFFFFu16.to_le_bytes())).err()
        == Some(ApkError::Zip64Unsupported);

    let bad_crc = Archive::new(&patched(APK, DEX_CRC_OFF, &[0, 0, 0, 0]))
        .and_then(|archive| archive.extract(b"classes.dex"))
        .err()
        == Some(ApkError::CrcMismatch(0, 0x6557_C497));
    let encrypted = Archive::new(&patched(APK, DEX_FLAGS_OFF, &1u16.to_le_bytes()))
        .and_then(|archive| archive.extract(b"classes.dex"))
        .err()
        == Some(ApkError::Encrypted);
    let unsupported_method = {
        let mut file = patched(APK, DEX_METHOD_OFF, &12u16.to_le_bytes());
        file[DEX_LOCAL_METHOD_OFF..DEX_LOCAL_METHOD_OFF + 2].copy_from_slice(&12u16.to_le_bytes());
        Archive::new(&file)
            .and_then(|archive| archive.extract(b"classes.dex"))
            .err()
            == Some(ApkError::UnsupportedMethod(12))
    };
    let bad_local = Archive::new(&patched(APK, DEX_LOCAL, &[0, 0, 0, 0]))
        .and_then(|archive| archive.extract(b"classes.dex"))
        .err()
        == Some(ApkError::BadLocalHeader);
    let corrupt_deflate = Archive::new(&patched(APK, DEX_DATA_OFF, &[0xFF]))
        .and_then(|archive| archive.extract(b"classes.dex"))
        .err()
        == Some(ApkError::BadDeflate("reserved block type"));
    let length_mismatch = Archive::new(&patched(APK, DEX_UNCOMP_OFF, &700u32.to_le_bytes()))
        .and_then(|archive| archive.extract(b"classes.dex"))
        .err()
        == Some(ApkError::LengthMismatch);
    let missing_dex = {
        let mut file = patched(APK, DEX_NAME_CENTRAL, b"x");
        file[DEX_LOCAL_NAME] = b'x';
        Archive::new(&file)
            .and_then(|archive| archive.extract(b"classes.dex"))
            .err()
            == Some(ApkError::MissingEntry)
    };
    let stored_crc = Archive::new(&patched(APK, META_CRC_OFF, &[0, 0, 0, 0]))
        .and_then(|archive| archive.extract(b"META-INF/MANIFEST.MF"))
        .err()
        == Some(ApkError::CrcMismatch(0, 0x15F1_F0A4));
    let ok = bad_eocd
        && truncated
        && bad_cd
        && multi_disk
        && zip64
        && bad_crc
        && encrypted
        && unsupported_method
        && bad_local
        && corrupt_deflate
        && length_mismatch
        && missing_dex
        && stored_crc;
    serial_println!(
        "  experimental apk-demo: container refusals -- bad EOCD {}, truncated {}, bad central directory {}, multi-disk {}, ZIP64 {}, CRC mismatch {}, encrypted {}, unsupported method {}, bad local header {}, corrupt DEFLATE {}, length mismatch {}, missing classes.dex {}, stored-entry CRC {} -- {}",
        verdict(bad_eocd),
        verdict(truncated),
        verdict(bad_cd),
        verdict(multi_disk),
        verdict(zip64),
        verdict(bad_crc),
        verdict(encrypted),
        verdict(unsupported_method),
        verdict(bad_local),
        verdict(corrupt_deflate),
        verdict(length_mismatch),
        verdict(missing_dex),
        verdict(stored_crc),
        verdict(ok)
    );
    ok
}

fn run_manifest_refusals() -> bool {
    let manifest_bytes = match Archive::new(APK).and_then(|archive| archive.extract(b"AndroidManifest.xml")) {
        Ok(bytes) => bytes,
        Err(_) => return false,
    };
    let bad_magic = apk::parse_manifest(&patched(&manifest_bytes, 0, &[0, 0]))
        .err()
        == Some(ApkError::BadManifest);
    let truncated = apk::parse_manifest(manifest_bytes.get(..20).unwrap_or(&[])).err()
        == Some(ApkError::BadManifest);
    let no_package = match find_bytes(&manifest_bytes, b"package") {
        Some(at) => {
            let file = patched(&manifest_bytes, at, b"packagX");
            apk::parse_manifest(&file).err() == Some(ApkError::ManifestMissingPackage)
        }
        None => false,
    };
    let bad_chunk_size = {
        // Manifest: root header 8, then the string pool chunk header at 8;
        // its size field is at 8 + 4 = 12. Make it larger than the document.
        let mut file = manifest_bytes.clone();
        let size = u32::from_le_bytes([file[12], file[13], file[14], file[15]]);
        let too_big = size.saturating_add(4096).to_le_bytes();
        file[12..16].copy_from_slice(&too_big);
        apk::parse_manifest(&file).err() == Some(ApkError::BadManifest)
    };
    let ok = bad_magic && truncated && no_package && bad_chunk_size;
    serial_println!(
        "  experimental apk-demo: manifest refusals -- bad root chunk {}, truncated {}, missing package {}, chunk past document {} -- {}",
        verdict(bad_magic),
        verdict(truncated),
        verdict(no_package),
        verdict(bad_chunk_size),
        verdict(ok)
    );
    ok
}

fn run_arrays() -> bool {
    let mut vm = match Vm::new(ARRAY_DEX) {
        Ok(vm) => vm,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_arrays.dex: {:?}", error);
            return false;
        }
    };
    let class = b"Lnyrqis/apk/Arrays;";
    let make_and_sum = vm.invoke_static(class, b"makeAndSum", &[]);
    let filled = vm.invoke_static(class, b"filled", &[]);
    let wide = vm.invoke_static(class, b"wide", &[]);
    let object = vm.invoke_static(class, b"object", &[]);
    let bad_length = vm.invoke_static(class, b"badLength", &[]);
    let out_of_bounds = vm.invoke_static(class, b"outOfBounds", &[]);
    let null_array = vm.invoke_static(class, b"nullArray", &[]);
    let too_large = vm.invoke_static(class, b"tooLarge", &[]);
    let bad_type = vm.invoke_static(class, b"badType", &[]);
    let not_an_array = vm.invoke_static(class, b"notAnArray", &[]);
    let ok = make_and_sum == Ok(104)
        && filled == Ok(12)
        && wide == Ok(0x1122_3344_5566_7788)
        && object == Ok(1)
        && bad_length == Err(DalvikError::NegativeArrayLength)
        && out_of_bounds == Err(DalvikError::ArrayIndexOutOfBounds)
        && null_array == Err(DalvikError::NullReference)
        && too_large == Err(DalvikError::ArrayTooLarge)
        && bad_type == Err(DalvikError::BadArrayType)
        && not_an_array == Err(DalvikError::NotAnArray);
    serial_println!(
        "  experimental apk-demo: Dalvik arrays -- new-array+aput+aget+array-length {} (expect 104), filled-new-array {} (expect 12), wide {} (expect 0x1122334455667788), object array+String.length {} (expect 1), negative length {}, out of bounds {}, null array {}, too large {}, bad type {}, not an array {} -- {}",
        verdict(make_and_sum == Ok(104)),
        verdict(filled == Ok(12)),
        verdict(wide == Ok(0x1122_3344_5566_7788)),
        verdict(object == Ok(1)),
        verdict(bad_length == Err(DalvikError::NegativeArrayLength)),
        verdict(out_of_bounds == Err(DalvikError::ArrayIndexOutOfBounds)),
        verdict(null_array == Err(DalvikError::NullReference)),
        verdict(too_large == Err(DalvikError::ArrayTooLarge)),
        verdict(bad_type == Err(DalvikError::BadArrayType)),
        verdict(not_an_array == Err(DalvikError::NotAnArray)),
        verdict(ok)
    );
    ok
}

fn run_flow() -> bool {
    let mut vm = match Vm::new(FLOW_DEX) {
        Ok(vm) => vm,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_flow.dex: {:?}", error);
            return false;
        }
    };
    let class = b"Lnyrqis/apk/Flow;";
    let fill_sum = vm.invoke_static(class, b"fillSum", &[]);
    let fill_short = vm.invoke_static(class, b"fillShort", &[]);
    let dispatch = vm.invoke_static(class, b"dispatch", &[]);
    let base_value = vm.invoke_static(class, b"baseValue", &[]);
    let packed_hit = vm.invoke_static(class, b"packed", &[10]);
    let packed_last = vm.invoke_static(class, b"packed", &[12]);
    let packed_below = vm.invoke_static(class, b"packed", &[9]);
    let packed_above = vm.invoke_static(class, b"packed", &[13]);
    let sparse_first = vm.invoke_static(class, b"sparse", &[100]);
    let sparse_mid = vm.invoke_static(class, b"sparse", &[200]);
    let sparse_last = vm.invoke_static(class, b"sparse", &[300]);
    let sparse_miss = vm.invoke_static(class, b"sparse", &[150]);
    let switches_ok = packed_hit == Ok(100)
        && packed_last == Ok(102)
        && packed_below == Ok(999)
        && packed_above == Ok(999)
        && sparse_first == Ok(100)
        && sparse_mid == Ok(101)
        && sparse_last == Ok(102)
        && sparse_miss == Ok(999);
    let ok = fill_sum == Ok(24)
        && fill_short == Err(DalvikError::ArrayIndexOutOfBounds)
        && dispatch == Ok(20)
        && base_value == Ok(10)
        && switches_ok;
    serial_println!(
        "  experimental apk-demo: Dalvik flow -- fill-array-data sum {} (expect 24), too-short target {} (expect ArrayIndexOutOfBounds), virtual Base.value on Derived {} (expect 20), virtual Base.value on Base {} (expect 10), packed switch 10/12/9/13 -> {}/{} {}/{} (expect 100/102/999/999), sparse switch 100/200/300/150 -> {}/{}/{}/{} (expect 100/101/102/999) -- {}",
        verdict(fill_sum == Ok(24)),
        verdict(fill_short == Err(DalvikError::ArrayIndexOutOfBounds)),
        verdict(dispatch == Ok(20)),
        verdict(base_value == Ok(10)),
        verdict(packed_hit == Ok(100)),
        verdict(packed_last == Ok(102)),
        verdict(packed_below == Ok(999)),
        verdict(packed_above == Ok(999)),
        verdict(sparse_first == Ok(100)),
        verdict(sparse_mid == Ok(101)),
        verdict(sparse_last == Ok(102)),
        verdict(sparse_miss == Ok(999)),
        verdict(ok)
    );
    ok
}

fn run_throw() -> bool {
    let mut vm = match Vm::new(THROW_DEX) {
        Ok(vm) => vm,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_throw.dex: {:?}", error);
            return false;
        }
    };
    let class = b"Lnyrqis/apk/ThrowFlow;";
    let thrower = vm.invoke_static(class, b"thrower", &[]);
    let catch_super = vm.invoke_static(class, b"catchSuper", &[]);
    let catch_exact = vm.invoke_static(class, b"catchExact", &[]);
    let catch_order = vm.invoke_static(class, b"catchOrder", &[]);
    let catch_runtime = vm.invoke_static(class, b"catchRuntime", &[]);
    let catch_bounds = vm.invoke_static(class, b"catchBounds", &[]);
    let catch_null = vm.invoke_static(class, b"catchNull", &[]);
    let catch_all = vm.invoke_static(class, b"catchAll", &[]);
    let propagate = vm.invoke_static(class, b"propagate", &[]);
    let catch_mismatch = vm.invoke_static(class, b"catchMismatch", &[]);
    let uncaught = vm.invoke_static(class, b"uncaught", &[]);
    let uncaught_null = vm.invoke_static(class, b"uncaughtNull", &[]);
    let thrown = |result: &Result<u64, DalvikError>| matches!(result, Err(DalvikError::Thrown(handle)) if *handle != 0);
    let mismatch_ok = thrown(&catch_mismatch);
    let uncaught_ok = thrown(&uncaught);
    let ok = thrown(&thrower)
        && catch_super == Ok(11)
        && catch_exact == Ok(12)
        && catch_order == Ok(21)
        && catch_runtime == Ok(13)
        && catch_bounds == Ok(14)
        && catch_null == Ok(15)
        && catch_all == Ok(16)
        && propagate == Ok(17)
        && mismatch_ok
        && uncaught_ok
        && uncaught_null == Err(DalvikError::NullReference);
    serial_println!(
        "  experimental apk-demo: Dalvik throw -- thrower {} (expect Thrown), sub caught as super {} (expect 11), exact {} (expect 12), first typed match {} (expect 21), divide-by-zero caught {} (expect 13), out-of-bounds caught {} (expect 14), throw null caught {} (expect 15), catch-all {} (expect 16), callee throw caught by caller {} (expect 17), wrong catch propagates {}, uncaught propagates {}, uncaught null {} -- {}",
        verdict(thrown(&thrower)),
        verdict(catch_super == Ok(11)),
        verdict(catch_exact == Ok(12)),
        verdict(catch_order == Ok(21)),
        verdict(catch_runtime == Ok(13)),
        verdict(catch_bounds == Ok(14)),
        verdict(catch_null == Ok(15)),
        verdict(catch_all == Ok(16)),
        verdict(propagate == Ok(17)),
        verdict(mismatch_ok),
        verdict(uncaught_ok),
        verdict(uncaught_null == Err(DalvikError::NullReference)),
        verdict(ok)
    );
    ok
}

fn run_super() -> bool {
    let mut vm = match Vm::new(SUPER_DEX) {
        Ok(vm) => vm,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_super.dex: {:?}", error);
            return false;
        }
    };
    let class = b"Lnyrqis/apk/SuperFlow;";
    let derived_value = vm.invoke_static(class, b"derivedValue", &[]);
    let base_value = vm.invoke_static(class, b"baseValue", &[]);
    let grand_value = vm.invoke_static(class, b"grandValue", &[]);
    let call_grand_on_derived = vm.invoke_static(class, b"callGrandOnDerived", &[]);
    let dispatch_through_base = vm.invoke_static(class, b"dispatchThroughBase", &[]);
    let skip_chain = vm.invoke_static(class, b"skipChain", &[]);
    let super_null = vm.invoke_static(class, b"superNull", &[]);
    let ok = derived_value == Ok(22)
        && base_value == Ok(20)
        && grand_value == Ok(10)
        && call_grand_on_derived == Ok(10)
        && dispatch_through_base == Ok(22)
        && skip_chain == Ok(34)
        && super_null == Err(DalvikError::NullReference);
    serial_println!(
        "  experimental apk-demo: Dalvik invoke-super -- Derived.value {} (expect 22), Base.value {} (expect 20), GrandBase.value {} (expect 10), Base.callGrand on Derived {} (expect 10), Base.dispatch on Derived {} (expect 22), skip through chain {} (expect 34), super on null {} (expect NullReference) -- {}",
        verdict(derived_value == Ok(22)),
        verdict(base_value == Ok(20)),
        verdict(grand_value == Ok(10)),
        verdict(call_grand_on_derived == Ok(10)),
        verdict(dispatch_through_base == Ok(22)),
        verdict(skip_chain == Ok(34)),
        verdict(super_null == Err(DalvikError::NullReference)),
        verdict(ok)
    );
    ok
}

fn run_interface() -> bool {
    let mut vm = match Vm::new(INTERFACE_DEX) {
        Ok(vm) => vm,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_interface.dex: {:?}", error);
            return false;
        }
    };
    let class = b"Lnyrqis/apk/InterfaceFlow;";
    let default_greet = vm.invoke_static(class, b"defaultGreet", &[]);
    let override_greet = vm.invoke_static(class, b"overrideGreet", &[]);
    let sub_default_extra = vm.invoke_static(class, b"subDefaultExtra", &[]);
    let inherited_default = vm.invoke_static(class, b"inheritedInterfaceDefault", &[]);
    let superclass_default = vm.invoke_static(class, b"inheritedFromSuperclassInterface", &[]);
    let abstract_call = vm.invoke_static(class, b"abstractCall", &[]);
    let ok = default_greet == Ok(7)
        && override_greet == Ok(20)
        && sub_default_extra == Ok(9)
        && inherited_default == Ok(7)
        && superclass_default == Ok(7)
        && abstract_call == Err(DalvikError::MethodHasNoCode);
    serial_println!(
        "  experimental apk-demo: Dalvik interfaces -- default greet {} (expect 7), class override {} (expect 20), sub-interface default {} (expect 9), inherited interface default {} (expect 7), superclass interface default {} (expect 7), abstract declaration {} (expect MethodHasNoCode) -- {}",
        verdict(default_greet == Ok(7)),
        verdict(override_greet == Ok(20)),
        verdict(sub_default_extra == Ok(9)),
        verdict(inherited_default == Ok(7)),
        verdict(superclass_default == Ok(7)),
        verdict(abstract_call == Err(DalvikError::MethodHasNoCode)),
        verdict(ok)
    );
    ok
}

fn run_type() -> bool {
    let mut vm = match Vm::new(TYPE_DEX) {
        Ok(vm) => vm,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_type.dex: {:?}", error);
            return false;
        }
    };
    let class = b"Lnyrqis/apk/TypeFlow;";
    let cast_ok = vm.invoke_static(class, b"castOk", &[]);
    let cast_null = vm.invoke_static(class, b"castNull", &[]);
    let cast_bad = vm.invoke_static(class, b"castBad", &[]);
    let cast_catch = vm.invoke_static(class, b"castCatch", &[]);
    let is_animal = vm.invoke_static(class, b"isAnimal", &[]);
    let is_interface = vm.invoke_static(class, b"isInterface", &[]);
    let is_not_cat = vm.invoke_static(class, b"isNotCat", &[]);
    let null_instance = vm.invoke_static(class, b"nullInstance", &[]);
    let class_is_class = vm.invoke_static(class, b"classLiteralIsClass", &[]);
    let class_is_object = vm.invoke_static(class, b"classLiteralIsObject", &[]);
    let class_identity = vm.invoke_static(class, b"classIdentity", &[]);
    let string_is_string = vm.invoke_static(class, b"stringIsString", &[]);
    let string_is_animal = vm.invoke_static(class, b"stringIsAnimal", &[]);
    let array_is_int = vm.invoke_static(class, b"arrayIsIntArray", &[]);
    let array_is_not_long = vm.invoke_static(class, b"arrayIsNotLongArray", &[]);
    let array_is_object = vm.invoke_static(class, b"arrayIsObject", &[]);
    let ok = cast_ok == Ok(1)
        && cast_null == Ok(2)
        && cast_bad == Err(DalvikError::ClassCast)
        && cast_catch == Ok(7)
        && is_animal == Ok(1)
        && is_interface == Ok(1)
        && is_not_cat == Ok(0)
        && null_instance == Ok(0)
        && class_is_class == Ok(1)
        && class_is_object == Ok(1)
        && class_identity == Ok(1)
        && string_is_string == Ok(1)
        && string_is_animal == Ok(0)
        && array_is_int == Ok(1)
        && array_is_not_long == Ok(0)
        && array_is_object == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik type checks -- cast Dog as Animal {} (expect 1), cast null {} (expect 2), bad cast {} (expect ClassCast), caught bad cast {} (expect 7), Dog instanceof Animal {} (expect 1), Dog instanceof Speaker through Talker {} (expect 1), Dog instanceof Cat {} (expect 0), null instanceof Dog {} (expect 0), const-class instanceof Class {} (expect 1), const-class instanceof Object {} (expect 1), const-class identity {} (expect 1), String instanceof String {} (expect 1), String instanceof Animal {} (expect 0), int[] instanceof int[] {} (expect 1), int[] instanceof long[] {} (expect 0), int[] instanceof Object {} (expect 1) -- {}",
        verdict(cast_ok == Ok(1)),
        verdict(cast_null == Ok(2)),
        verdict(cast_bad == Err(DalvikError::ClassCast)),
        verdict(cast_catch == Ok(7)),
        verdict(is_animal == Ok(1)),
        verdict(is_interface == Ok(1)),
        verdict(is_not_cat == Ok(0)),
        verdict(null_instance == Ok(0)),
        verdict(class_is_class == Ok(1)),
        verdict(class_is_object == Ok(1)),
        verdict(class_identity == Ok(1)),
        verdict(string_is_string == Ok(1)),
        verdict(string_is_animal == Ok(0)),
        verdict(array_is_int == Ok(1)),
        verdict(array_is_not_long == Ok(0)),
        verdict(array_is_object == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_strsearch() -> bool {
    let mut vm = match Vm::new(STRSEARCH_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_strsearch.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StrSearchFlow;";
    let starts_true = vm.invoke_static(flow, b"startsTrue", &[]);
    let starts_false = vm.invoke_static(flow, b"startsFalse", &[]);
    let ends_true = vm.invoke_static(flow, b"endsTrue", &[]);
    let ends_false = vm.invoke_static(flow, b"endsFalse", &[]);
    let index_of = vm.invoke_static(flow, b"indexOfTest", &[]);
    let last_index = vm.invoke_static(flow, b"lastIndexOfTest", &[]);
    let missing = vm.invoke_static(flow, b"indexMissing", &[]);
    let unicode = vm.invoke_static(flow, b"indexUnicode", &[]);
    let contains_true = vm.invoke_static(flow, b"containsTrue", &[]);
    let contains_false = vm.invoke_static(flow, b"containsFalse", &[]);
    let minus_one = (-1i64) as u64;
    let ok = starts_true == Ok(1)
        && starts_false == Ok(0)
        && ends_true == Ok(1)
        && ends_false == Ok(0)
        && index_of == Ok(2)
        && last_index == Ok(3)
        && missing == Ok(minus_one)
        && unicode == Ok(1)
        && contains_true == Ok(1)
        && contains_false == Ok(0);
    serial_println!(
        "  experimental apk-demo: Dalvik String search -- startsWith true/false {}/{}, endsWith true/false {}/{}, indexOf {} (expect 2), lastIndexOf {} (expect 3), missing {} (expect -1), non-ASCII index {} (expect 1), contains true/false {}/{} -- {}",
        verdict(starts_true == Ok(1)),
        verdict(starts_false == Ok(0)),
        verdict(ends_true == Ok(1)),
        verdict(ends_false == Ok(0)),
        verdict(index_of == Ok(2)),
        verdict(last_index == Ok(3)),
        verdict(missing == Ok(minus_one)),
        verdict(unicode == Ok(1)),
        verdict(contains_true == Ok(1)),
        verdict(contains_false == Ok(0)),
        verdict(ok)
    );
    ok
}

fn run_strconv() -> bool {
    let mut vm = match Vm::new(STRCONV_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_strconv.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StrConvFlow;";
    let value_of_int = vm.invoke_static(flow, b"valueOfInt", &[]);
    let value_of_long = vm.invoke_static(flow, b"valueOfLong", &[]);
    let value_of_char = vm.invoke_static(flow, b"valueOfChar", &[]);
    let value_of_true = vm.invoke_static(flow, b"valueOfBoolTrue", &[]);
    let value_of_false = vm.invoke_static(flow, b"valueOfBoolFalse", &[]);
    let value_of_string = vm.invoke_static(flow, b"valueOfString", &[]);
    let value_of_null = vm.invoke_static(flow, b"valueOfNull", &[]);
    let trim = vm.invoke_static(flow, b"trimTest", &[]);
    let trim_empty = vm.invoke_static(flow, b"trimEmpty", &[]);
    let replace_char = vm.invoke_static(flow, b"replaceChar", &[]);
    let replace_string = vm.invoke_static(flow, b"replaceString", &[]);
    let replace_empty = vm.invoke_static(flow, b"replaceEmpty", &[]);
    let ok = value_of_int == Ok(1)
        && value_of_long == Ok(1)
        && value_of_char == Ok(1)
        && value_of_true == Ok(1)
        && value_of_false == Ok(1)
        && value_of_string == Ok(1)
        && value_of_null == Ok(1)
        && trim == Ok(1)
        && trim_empty == Ok(1)
        && replace_char == Ok(1)
        && replace_string == Ok(1)
        && replace_empty == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik String conversion -- valueOf int/long/char/bool true/bool false/object/null {}/{}/{}/{}/{}/{}/{}, trim {}/{}, replace char/string/empty {}/{}/{} -- {}",
        verdict(value_of_int == Ok(1)),
        verdict(value_of_long == Ok(1)),
        verdict(value_of_char == Ok(1)),
        verdict(value_of_true == Ok(1)),
        verdict(value_of_false == Ok(1)),
        verdict(value_of_string == Ok(1)),
        verdict(value_of_null == Ok(1)),
        verdict(trim == Ok(1)),
        verdict(trim_empty == Ok(1)),
        verdict(replace_char == Ok(1)),
        verdict(replace_string == Ok(1)),
        verdict(replace_empty == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_strfind() -> bool {
    let mut vm = match Vm::new(STRFIND_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_strfind.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StrFindFlow;";
    let index_string = vm.invoke_static(flow, b"indexString", &[]);
    let index_missing = vm.invoke_static(flow, b"indexMissing", &[]);
    let index_from = vm.invoke_static(flow, b"indexFrom", &[]);
    let index_from_neg = vm.invoke_static(flow, b"indexFromNeg", &[]);
    let index_empty_end = vm.invoke_static(flow, b"indexEmptyEnd", &[]);
    let last_string = vm.invoke_static(flow, b"lastString", &[]);
    let last_from = vm.invoke_static(flow, b"lastFrom", &[]);
    let last_missing = vm.invoke_static(flow, b"lastMissing", &[]);
    let last_empty = vm.invoke_static(flow, b"lastEmpty", &[]);
    let index_unicode = vm.invoke_static(flow, b"indexUnicode", &[]);
    let minus_one = (-1i64) as u64;
    let ok = index_string == Ok(4)
        && index_missing == Ok(minus_one)
        && index_from == Ok(3)
        && index_from_neg == Ok(1)
        && index_empty_end == Ok(3)
        && last_string == Ok(3)
        && last_from == Ok(1)
        && last_missing == Ok(minus_one)
        && last_empty == Ok(1)
        && index_unicode == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik String find -- indexOf string {} (expect 4), missing {} (expect -1), fromIndex {} (expect 3), negative fromIndex {} (expect 1), empty at end {} (expect 3), lastIndexOf {} (expect 3), lastIndex fromIndex {} (expect 1), lastIndex missing {} (expect -1), lastIndex empty {} (expect 1), non-ASCII needle {} (expect 1) -- {}",
        verdict(index_string == Ok(4)),
        verdict(index_missing == Ok(minus_one)),
        verdict(index_from == Ok(3)),
        verdict(index_from_neg == Ok(1)),
        verdict(index_empty_end == Ok(3)),
        verdict(last_string == Ok(3)),
        verdict(last_from == Ok(1)),
        verdict(last_missing == Ok(minus_one)),
        verdict(last_empty == Ok(1)),
        verdict(index_unicode == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_builder2() -> bool {
    let mut vm = match Vm::new(BUILDER2_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_builder2.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Builder2Flow;";
    let append_long = vm.invoke_static(flow, b"appendLong", &[]);
    let append_long_neg = vm.invoke_static(flow, b"appendLongNeg", &[]);
    let append_true = vm.invoke_static(flow, b"appendBoolTrue", &[]);
    let append_false = vm.invoke_static(flow, b"appendBoolFalse", &[]);
    let char_at = vm.invoke_static(flow, b"charAtTest", &[]);
    let set_char_at = vm.invoke_static(flow, b"setCharAtTest", &[]);
    let set_char_bounds = vm.invoke_static(flow, b"setCharAtBounds", &[]);
    let reverse = vm.invoke_static(flow, b"reverseTest", &[]);
    let ok = append_long == Ok(1)
        && append_long_neg == Ok(1)
        && append_true == Ok(1)
        && append_false == Ok(1)
        && char_at == Ok(98)
        && set_char_at == Ok(1)
        && set_char_bounds == Ok(1)
        && reverse == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik StringBuilder methods -- append long {} (expect 1), long negative {} (expect 1), bool true/false {}/{}, charAt {} (expect 98), setCharAt {} (expect 1), setCharAt bounds catch {} (expect 1), reverse {} (expect 1) -- {}",
        verdict(append_long == Ok(1)),
        verdict(append_long_neg == Ok(1)),
        verdict(append_true == Ok(1)),
        verdict(append_false == Ok(1)),
        verdict(char_at == Ok(98)),
        verdict(set_char_at == Ok(1)),
        verdict(set_char_bounds == Ok(1)),
        verdict(reverse == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_long() -> bool {
    let mut vm = match Vm::new(LONG_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_long.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/LongFlow;";
    let positive = vm.invoke_static(flow, b"parsePositive", &[]);
    let negative = vm.invoke_static(flow, b"parseNegative", &[]);
    let zero = vm.invoke_static(flow, b"parseZero", &[]);
    let max = vm.invoke_static(flow, b"parseMax", &[]);
    let min = vm.invoke_static(flow, b"parseMin", &[]);
    let bad = vm.invoke_static(flow, b"parseBad", &[]);
    let overflow = vm.invoke_static(flow, b"parseOverflow", &[]);
    let to_string = vm.invoke_static(flow, b"toStringMin", &[]);
    let ok = positive == Ok(1)
        && negative == Ok(1)
        && zero == Ok(1)
        && max == Ok(1)
        && min == Ok(1)
        && bad == Ok(1)
        && overflow == Ok(1)
        && to_string == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik Long -- parse positive {} (expect 1), negative {}, zero {}, max {}, min {}; bad text catch {} (expect 1), overflow catch {} (expect 1), toString long min {} (expect 1) -- {}",
        verdict(positive == Ok(1)),
        verdict(negative == Ok(1)),
        verdict(zero == Ok(1)),
        verdict(max == Ok(1)),
        verdict(min == Ok(1)),
        verdict(bad == Ok(1)),
        verdict(overflow == Ok(1)),
        verdict(to_string == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_builder3() -> bool {
    let mut vm = match Vm::new(BUILDER3_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_builder3.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Builder3Flow;";
    let insert_string = vm.invoke_static(flow, b"insertString", &[]);
    let insert_end = vm.invoke_static(flow, b"insertStringAtEnd", &[]);
    let insert_null = vm.invoke_static(flow, b"insertStringNull", &[]);
    let insert_char = vm.invoke_static(flow, b"insertChar", &[]);
    let insert_bounds = vm.invoke_static(flow, b"insertBounds", &[]);
    let delete_range = vm.invoke_static(flow, b"deleteRange", &[]);
    let delete_clamp = vm.invoke_static(flow, b"deleteClamp", &[]);
    let delete_bounds = vm.invoke_static(flow, b"deleteBounds", &[]);
    let delete_noop = vm.invoke_static(flow, b"deleteNoop", &[]);
    let delete_char_at = vm.invoke_static(flow, b"deleteCharAtTest", &[]);
    let delete_char_bounds = vm.invoke_static(flow, b"deleteCharAtBounds", &[]);
    let ok = insert_string == Ok(1)
        && insert_end == Ok(1)
        && insert_null == Ok(1)
        && insert_char == Ok(1)
        && insert_bounds == Ok(1)
        && delete_range == Ok(1)
        && delete_clamp == Ok(1)
        && delete_bounds == Ok(1)
        && delete_noop == Ok(1)
        && delete_char_at == Ok(1)
        && delete_char_bounds == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik StringBuilder mutators -- insert string {}, at end {}, null text {}, char {}; insert bounds catch {}; delete range {}, clamp {}, bounds catch {}, noop {}; deleteCharAt {}, bounds catch {} -- {}",
        verdict(insert_string == Ok(1)),
        verdict(insert_end == Ok(1)),
        verdict(insert_null == Ok(1)),
        verdict(insert_char == Ok(1)),
        verdict(insert_bounds == Ok(1)),
        verdict(delete_range == Ok(1)),
        verdict(delete_clamp == Ok(1)),
        verdict(delete_bounds == Ok(1)),
        verdict(delete_noop == Ok(1)),
        verdict(delete_char_at == Ok(1)),
        verdict(delete_char_bounds == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_builder4() -> bool {
    let mut vm = match Vm::new(BUILDER4_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_builder4.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Builder4Flow;";
    let append_float = vm.invoke_static(flow, b"appendFloat", &[]);
    let append_double = vm.invoke_static(flow, b"appendDouble", &[]);
    let append_float_specials = vm.invoke_static(flow, b"appendFloatSpecials", &[]);
    let append_chars = vm.invoke_static(flow, b"appendChars", &[]);
    let append_chars_null = vm.invoke_static(flow, b"appendCharsNull", &[]);
    let append_chars_range = vm.invoke_static(flow, b"appendCharsRange", &[]);
    let append_chars_range_null = vm.invoke_static(flow, b"appendCharsRangeNull", &[]);
    let append_chars_range_bounds = vm.invoke_static(flow, b"appendCharsRangeBounds", &[]);
    let append_chars_range_neg = vm.invoke_static(flow, b"appendCharsRangeNeg", &[]);
    let ok = append_float == Ok(1)
        && append_double == Ok(1)
        && append_float_specials == Ok(1)
        && append_chars == Ok(1)
        && append_chars_null == Ok(1)
        && append_chars_range == Ok(1)
        && append_chars_range_null == Ok(1)
        && append_chars_range_bounds == Ok(1)
        && append_chars_range_neg == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik StringBuilder text overloads -- append float {}, double {}, float specials {}, chars {}, chars null {}, chars range {}, range null {}, range bounds catch {}, range negative catch {} -- {}",
        verdict(append_float == Ok(1)),
        verdict(append_double == Ok(1)),
        verdict(append_float_specials == Ok(1)),
        verdict(append_chars == Ok(1)),
        verdict(append_chars_null == Ok(1)),
        verdict(append_chars_range == Ok(1)),
        verdict(append_chars_range_null == Ok(1)),
        verdict(append_chars_range_bounds == Ok(1)),
        verdict(append_chars_range_neg == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_builder5() -> bool {
    let mut vm = match Vm::new(BUILDER5_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_builder5.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Builder5Flow;";
    let ctor_string = vm.invoke_static(flow, b"ctorString", &[]);
    let ctor_char_seq = vm.invoke_static(flow, b"ctorCharSeq", &[]);
    let ctor_capacity = vm.invoke_static(flow, b"ctorCapacity", &[]);
    let ctor_null = vm.invoke_static(flow, b"ctorNull", &[]);
    let ctor_negative = vm.invoke_static(flow, b"ctorNegative", &[]);
    let append_builder = vm.invoke_static(flow, b"appendBuilder", &[]);
    let append_builder_obj = vm.invoke_static(flow, b"appendBuilderObj", &[]);
    let append_seq_null = vm.invoke_static(flow, b"appendSeqNull", &[]);
    let ok = ctor_string == Ok(1)
        && ctor_char_seq == Ok(1)
        && ctor_capacity == Ok(1)
        && ctor_null == Ok(1)
        && ctor_negative == Ok(1)
        && append_builder == Ok(1)
        && append_builder_obj == Ok(1)
        && append_seq_null == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik StringBuilder constructors -- ctor String {}, ctor CharSequence {}, ctor capacity {}, ctor null catch {}, ctor negative catch {}, append builder {}, append builder Object {}, append null CharSequence {} -- {}",
        verdict(ctor_string == Ok(1)),
        verdict(ctor_char_seq == Ok(1)),
        verdict(ctor_capacity == Ok(1)),
        verdict(ctor_null == Ok(1)),
        verdict(ctor_negative == Ok(1)),
        verdict(append_builder == Ok(1)),
        verdict(append_builder_obj == Ok(1)),
        verdict(append_seq_null == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_builder6() -> bool {
    let mut vm = match Vm::new(BUILDER6_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_builder6.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Builder6Flow;";
    let cases: [&[u8]; 15] = [
        b"insertInt",
        b"insertLong",
        b"insertFloat",
        b"insertDouble",
        b"insertBoolean",
        b"insertChars",
        b"insertCharsNull",
        b"insertCharsRange",
        b"insertCharsRangeNull",
        b"insertCharsRangeBounds",
        b"insertObjectBuilder",
        b"insertCharSeq",
        b"insertCharSeqRange",
        b"insertCharSeqNull",
        b"insertCharSeqBounds",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!("  experimental apk-demo: StringBuilder insert case {} FAILED: {:?}", text, result);
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik StringBuilder insert overloads -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_builder7() -> bool {
    let mut vm = match Vm::new(BUILDER7_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_builder7.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Builder7Flow;";
    let cases: [(&[u8], u64); 18] = [
        (b"indexOfString", 1),
        (b"indexOfStringFrom", 3),
        (b"indexOfStringMissing", (-1i64) as u64),
        (b"indexOfStringNull", 1),
        (b"indexOfInt", 0),
        (b"indexOfIntFrom", 3),
        (b"lastIndexOfString", 3),
        (b"lastIndexOfStringFrom", 1),
        (b"lastIndexOfInt", 5),
        (b"lastIndexOfIntFrom", 1),
        (b"substringOpen", 1),
        (b"substringRange", 1),
        (b"substringBounds", 1),
        (b"subSequenceRange", 1),
        (b"replaceBasic", 1),
        (b"replaceClampEnd", 1),
        (b"replaceBounds", 1),
        (b"replaceNull", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: StringBuilder search case {} FAILED: {:?}",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik StringBuilder search -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_builder8() -> bool {
    let mut vm = match Vm::new(BUILDER8_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_builder8.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Builder8Flow;";
    let cases: [(&[u8], u64); 18] = [
        (b"getCharsBasic", 1),
        (b"getCharsBounds", 1),
        (b"getCharsNull", 1),
        (b"getCharsDstBounds", 1),
        (b"setLengthShrink", 1),
        (b"setLengthGrow", 1),
        (b"setLengthNegative", 1),
        (b"ensureCapacityNoop", 1),
        (b"trimToSizeNoop", 1),
        (b"appendCodePointBmp", 1),
        (b"appendCodePointPair", 1),
        (b"appendCodePointBad", 1),
        (b"codePointAtPair", 1),
        (b"codePointBeforePair", 1),
        (b"codePointCountRange", 1),
        (b"offsetByCodePointsFwd", 1),
        (b"offsetByCodePointsBack", 1),
        (b"offsetByCodePointsBounds", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: StringBuilder range case {} FAILED: {:?}",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik StringBuilder range -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_builder9() -> bool {
    let mut vm = match Vm::new(BUILDER9_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_builder9.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Builder9Flow;";
    let cases: [(&[u8], u64); 12] = [
        (b"appendStringRange", 1),
        (b"appendBuilderRange", 1),
        (b"appendNullRange", 1),
        (b"appendUnicodeRange", 1),
        (b"appendEmptyRange", 1),
        (b"appendBoundsStartNeg", 1),
        (b"appendBoundsEndBig", 1),
        (b"appendBoundsStartAfterEnd", 1),
        (b"isEmptyEmpty", 1),
        (b"isEmptyNonEmpty", 0),
        (b"isEmptyAfterDelete", 1),
        (b"appendChain", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: StringBuilder append range case {} FAILED: {:?}",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik StringBuilder append range -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_stringindent() -> bool {
    let mut vm = match Vm::new(STRINGINDENT_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_stringindent.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/IndentFlow;";
    let cases: [(&[u8], u64); 20] = [
        (b"indentPositive", 1),
        (b"indentCrlf", 1),
        (b"indentCr", 1),
        (b"indentTrailing", 1),
        (b"indentEmpty", 1),
        (b"indentBlank", 1),
        (b"indentNegative", 1),
        (b"indentNegativeAll", 1),
        (b"indentNegativeTab", 1),
        (b"indentBlankNegative", 1),
        (b"indentMin", 1),
        (b"escapesBasic", 1),
        (b"escapesQuotes", 1),
        (b"escapesOctal", 1),
        (b"escapesLineCont", 1),
        (b"escapesMixed", 1),
        (b"escapesEmpty", 1),
        (b"escapesInvalid", 42),
        (b"escapesTrailing", 42),
        (b"escapesUnicodeInvalid", 42),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String indent case {} FAILED: {:?} (expect {})",
                text,
                result,
                expected
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String indent -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_stripindent() -> bool {
    let mut vm = match Vm::new(STRIPINDENT_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_stringstripindent.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StripIndentFlow;";
    let cases: [&[u8]; 18] = [
        b"stripBasic",
        b"stripTrailingLF",
        b"stripTrailingCRLF",
        b"stripTrailingCR",
        b"stripNormalizeNoTrail",
        b"stripBlankMiddle",
        b"stripBlankSpaces",
        b"stripTrailingSpaces",
        b"stripTabs",
        b"stripMixedTabSpace",
        b"stripNoIndent",
        b"stripAllBlank",
        b"stripAllBlankTrail",
        b"stripEmpty",
        b"stripSingle",
        b"stripLastBlankSpaces",
        b"stripTwoTrailingLF",
        b"stripOnlyLF",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String stripIndent case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String stripIndent -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_stringformat() -> bool {
    let mut vm = match Vm::new(STRINGFORMAT_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_stringformat.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/FormatFlow;";
    let cases: [&[u8]; 27] = [
        b"formatString",
        b"formatMultiple",
        b"formatNullString",
        b"formatBoolean",
        b"formatUpper",
        b"formatNegativeInt",
        b"formatSigns",
        b"formatZeroWidth",
        b"formatLeftWidth",
        b"formatPrecision",
        b"formatGrouping",
        b"formatParen",
        b"formatLong",
        b"formatHex",
        b"formatHexNegative",
        b"formatOctal",
        b"formatPercent",
        b"formatNewline",
        b"formatIndex",
        b"formattedBasic",
        b"formatUnknownConv",
        b"formatFloatRefused",
        b"formatMissingArg",
        b"formatNullArray",
        b"formatWrongType",
        b"formatBadTrailing",
        b"formattedNullValues",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String format case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String format -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_character() -> bool {
    let mut vm = match Vm::new(CHARACTER_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_character.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/CharFlow;";
    let cases: [&[u8]; 71] = [
        b"isDigitFive",
        b"isDigitLetter",
        b"isDigitArabicFive",
        b"isLetterUpper",
        b"isLetterDigit",
        b"isLetterHan",
        b"isLetterOrDigitLetter",
        b"isLetterOrDigitSymbol",
        b"isWhitespaceTab",
        b"isWhitespaceNewline",
        b"isWhitespaceNbsp",
        b"isSpaceCharNbsp",
        b"isSpaceCharSpace",
        b"isSpaceCharTab",
        b"isUpperCaseAscii",
        b"isUpperCaseLower",
        b"isUpperCaseAccent",
        b"isLowerCaseLower",
        b"isLowerCaseUpper",
        b"isLowerCaseAccent",
        b"isIsoControlUnitSep",
        b"isIsoControlSpace",
        b"isIsoControlNextLine",
        b"isSurrogateHigh",
        b"isSurrogateLetter",
        b"isHighSurrogateTrue",
        b"isLowSurrogateTrue",
        b"isHighSurrogateFalse",
        b"isSurrogatePairTrue",
        b"isSurrogatePairFalse",
        b"isSupplementaryEmoji",
        b"isSupplementaryBmp",
        b"isValidMax",
        b"isValidTooHigh",
        b"isValidNegative",
        b"charCountEmoji",
        b"charCountBmp",
        b"toCodePointEmoji",
        b"toUpperCaseAscii",
        b"toLowerCaseAscii",
        b"toUpperCaseSharpS",
        b"toUpperCaseAccent",
        b"toLowerCaseAccent",
        b"reverseBytes",
        b"digitAsciiA",
        b"digitAsciiF",
        b"digitAsciiG",
        b"digitDecimal",
        b"digitArabic",
        b"digitBadRadix",
        b"forDigitA",
        b"forDigitF",
        b"forDigitOverRadix",
        b"forDigitNegative",
        b"getNumericValueDigit",
        b"getNumericValueLetter",
        b"getNumericValueSymbol",
        b"getNumericValueArabic",
        b"compareLess",
        b"compareEqual",
        b"compareGreater",
        b"hashCodeStatic",
        b"toStringAscii",
        b"toStringHan",
        b"valueOfCharValue",
        b"boxedToString",
        b"boxedEqualsTrue",
        b"boxedEqualsFalse",
        b"boxedEqualsOther",
        b"boxedCompareTo",
        b"boxedHashCode",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Character case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Character -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_character2() -> bool {
    let mut vm = match Vm::new(CHARACTER2_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_character2.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Char2Flow;";
    let cases: [&[u8]; 36] = [
        b"isDigitIntMath",
        b"isLetterIntDeseret",
        b"isTitleCaseTitle",
        b"isTitleCaseLower",
        b"isTitleCaseInt",
        b"isDefinedLetter",
        b"isDefinedUnassigned",
        b"isDefinedPrivateUse",
        b"isDefinedIntDeseret",
        b"getTypeUpper",
        b"getTypeLower",
        b"getTypeDigit",
        b"getTypeSpace",
        b"getTypeTitle",
        b"getTypeMark",
        b"getTypeHan",
        b"getTypeEmoji",
        b"getTypeSurrogate",
        b"getTypeUnassigned",
        b"toUpperCaseIntDeseret",
        b"toLowerCaseIntDeseret",
        b"toUpperCaseIntSharpS",
        b"isDigitIntInvalidCatch",
        b"isLetterIntInvalidCatch",
        b"isDefinedIntInvalidCatch",
        b"getTypeInvalidCatch",
        b"toUpperCaseIntInvalidCatch",
        b"fieldMinRadix",
        b"fieldMaxRadix",
        b"fieldMinSupplementary",
        b"fieldMaxCodePoint",
        b"fieldMinHighSurrogate",
        b"fieldSize",
        b"fieldBytes",
        b"fieldUpperLetter",
        b"fieldOtherSymbol",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Character extras case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Character extras -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_character3() -> bool {
    let mut vm = match Vm::new(CHARACTER3_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_character3.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Char3Flow;";
    let cases: [&[u8]; 8] = [
        b"isAlphabeticUpper",
        b"isAlphabeticDigit",
        b"isAlphabeticHan",
        b"isAlphabeticLetterNumber",
        b"isAlphabeticCombiningMark",
        b"isAlphabeticNonAlphaMark",
        b"isAlphabeticSupplementary",
        b"isAlphabeticInvalidCatch",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Character alphabetic case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Character alphabetic -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_regex() -> bool {
    let mut vm = match Vm::new(REGEX_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_regex.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/RegexFlow;";
    let cases: [&[u8]; 54] = [
        b"matchesLiteral",
        b"matchesAnchored",
        b"matchesDot",
        b"matchesDotNewline",
        b"matchesStar",
        b"matchesPlusFalse",
        b"matchesOptional",
        b"matchesClassRange",
        b"matchesClassNeg",
        b"matchesClassNegFalse",
        b"matchesAlt",
        b"matchesAltFalse",
        b"matchesWord",
        b"matchesWordSpace",
        b"matchesSpace",
        b"matchesBoundary",
        b"matchesBoundaryFalse",
        b"matchesBraceExact",
        b"matchesBraceRangeTrue",
        b"matchesBraceRangeFalse",
        b"matchesLazy",
        b"matchesEscapedDot",
        b"matchesEscapedDotFalse",
        b"matchesEmpty",
        b"matchesEmptyFalse",
        b"matchesNonCapturing",
        b"replaceAllDigits",
        b"replaceGroupSwap",
        b"replaceFirstOnly",
        b"replaceAllEscapedDot",
        b"replaceAllLazy",
        b"replaceAllEmpty",
        b"replaceAllGroups",
        b"replaceAllUnmatched",
        b"replaceAllSpace",
        b"replaceAllDollarLiteral",
        b"splitBasic",
        b"splitRegex",
        b"splitTrailingDefault",
        b"splitLimitNeg",
        b"splitLimitTwo",
        b"splitLimitOne",
        b"splitEmptyInput",
        b"splitNoMatch",
        b"splitEmptyRegex",
        b"splitAllMatch",
        b"splitCaret",
        b"splitLeadingDelim",
        b"replaceAllBadPattern",
        b"replaceAllLookbehindVar",
        b"replaceAllUnknownGroup",
        b"replaceAllBadGroup",
        b"matchesNullPattern",
        b"splitNullPattern",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String regex case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String regex -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_regex2() -> bool {
    let mut vm = match Vm::new(REGEX2_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_regex2.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Regex2Flow;";
    let cases: [&[u8]; 51] = [
        b"lookaheadPos",
        b"lookaheadPosMiss",
        b"lookaheadNeg",
        b"lookaheadNegMiss",
        b"lookaheadCapture",
        b"lookaheadAlt",
        b"lookaheadStart",
        b"lookaheadNested",
        b"lookbehindSimple",
        b"lookbehindEnd",
        b"lookbehindNeg",
        b"lookbehindNegMiss",
        b"lookbehindAlt",
        b"lookbehindCapture",
        b"lookbehindTwo",
        b"lookbehindStartFail",
        b"backrefSimple",
        b"backrefMiss",
        b"backrefWord",
        b"backrefAlt",
        b"backrefUnmatched",
        b"backrefGroupTwo",
        b"namedGroup",
        b"namedGroupMiss",
        b"namedGroupWord",
        b"namedGroupMixed",
        b"namedGroupOrder",
        b"replaceLookaheadInsert",
        b"replaceLookaheadNegNoMatch",
        b"replaceLookaheadNegMatch",
        b"replaceLookaheadAll",
        b"replaceLookbehind",
        b"replaceLookbehindNeg",
        b"replaceLookbehindNegMatch",
        b"replaceLookbehindCapture",
        b"replaceBackref",
        b"replaceBackrefGroup",
        b"replaceNamedBackref",
        b"replaceNamedGroupsNumbered",
        b"replaceNamedGroupsBraced",
        b"replaceNamedLookahead",
        b"replaceFirstLookahead",
        b"catchLookbehindVar",
        b"catchLookbehindDot",
        b"catchUnknownNamedBackref",
        b"catchBadGroupNumber",
        b"catchDuplicateNamed",
        b"catchEmptyGroupName",
        b"catchBadGroupName",
        b"catchNamedLookbehindVar",
        b"catchMatchesNullPattern",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String regex lookaround case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String regex lookaround -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_regex3() -> bool {
    let mut vm = match Vm::new(REGEX3_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_regex3.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Regex3Flow;";
    let cases: [&[u8]; 50] = [
        b"inlineInsensitive",
        b"inlineInsensitiveUpper",
        b"inlineInsensitiveMiss",
        b"insensitiveMixed",
        b"negateInsensitive",
        b"negateInsensitiveMiss",
        b"scopedInsensitive",
        b"scopedMiddle",
        b"scopedMiddleOutside",
        b"multilineDot",
        b"dotall",
        b"dotallScoped",
        b"combinedFlags",
        b"flagLookahead",
        b"flagBackref",
        b"flagBackrefMiss",
        b"flagClass",
        b"flagClassSensitive",
        b"flagNamedGroup",
        b"commentsMode",
        b"commentsWithHash",
        b"commentsScoped",
        b"commentsEscapeSpace",
        b"inputStartAnchor",
        b"inputEndAnchor",
        b"inputEndTermAnchor",
        b"inputEndZNoFinal",
        b"inputEndZOnTerm",
        b"nonCapturingFlagNoLeakTrue",
        b"nonCapturingFlagNoLeakFalse",
        b"flagApplyAlternation",
        b"multilineCaret",
        b"multilineDollar",
        b"multilineCrlf",
        b"inputStart",
        b"inputEnd",
        b"inputFinalTerm",
        b"inputEndNoFinalTermNewline",
        b"inputEndNotBeforeMiddle",
        b"insensitiveReplace",
        b"flagScopedGroups",
        b"flagLookaheadReplace",
        b"commentsReplace",
        b"multilineAlternation",
        b"flagUnknownUpper",
        b"flagScopedUnknown",
        b"flagUnknown",
        b"flagMissingTerminator",
        b"flagMissingGroupParen",
        b"flagDoubleNegate",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String regex flags case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String regex flags -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_regex4() -> bool {
    let mut vm = match Vm::new(REGEX4_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_regex4.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Regex4Flow;";
    let cases: [&[u8]; 26] = [
        b"unicodeInsensitiveAscii",
        b"unicodeInsensitiveAumlaut",
        b"unicodeInsensitiveAumlautReverse",
        b"asciiOnlyMissAumlaut",
        b"unicodeInsensitiveGreekSigma",
        b"unicodeInsensitiveGreekFinal",
        b"unicodeInsensitiveCyrillic",
        b"unicodeClassRange",
        b"unicodeClassRangeMiss",
        b"unicodeKelvinSign",
        b"negateUnicodeKeepInsensitive",
        b"negateUnicodeMiss",
        b"scopedUnicodeOnlyInside",
        b"scopedUnicodeOutsideAsciiOnly",
        b"unicodeLookahead",
        b"unicodeBackref",
        b"unicodeBackrefMiss",
        b"unicodeFlagAloneCaseSensitive",
        b"unicodeFlagAloneExact",
        b"unicodeInsensitiveSharpSExact",
        b"unicodeInsensitiveReplace",
        b"unicodeClassReplace",
        b"unicodeNamedReplace",
        b"catchUnknownFlag",
        b"catchUnclosedUnixFlag",
        b"catchMalformedUnicodeFlag",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String regex unicode case case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String regex unicode case -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_regex5() -> bool {
    let mut vm = match Vm::new(REGEX5_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_regex5.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Regex5Flow;";
    let cases: [&[u8]; 36] = [
        b"unicodeDigitArabic",
        b"unicodeDigitAscii",
        b"defaultDigitMissArabic",
        b"unicodeWordGreek",
        b"defaultWordMissGreek",
        b"unicodeSpaceNbsp",
        b"defaultSpaceMissNbsp",
        b"unicodeWordGreekRun",
        b"unicodeWordJoiner",
        b"unicodeWordMark",
        b"unicodeWordConnector",
        b"unicodeCaseImplied",
        b"unicodeScoped",
        b"unicodeNegated",
        b"unixDotCarriageReturn",
        b"defaultDotCarriageReturn",
        b"unixDotNEL",
        b"unixDotLineSeparator",
        b"unixDotStillSkipsLF",
        b"unixScopedDot",
        b"unixNegatedDot",
        b"unicodeWordReplace",
        b"defaultMultilineCaretReplace",
        b"unixMultilineCaretReplace",
        b"defaultMultilineLineReplace",
        b"unixMultilineCRLineReplace",
        b"unixMultilineLFLineReplace",
        b"defaultDollarReplace",
        b"unixDollarReplace",
        b"unixDollarLFReplace",
        b"defaultEndReplace",
        b"unixEndReplace",
        b"defaultDotReplaceTerminators",
        b"unixDotReplaceTerminators",
        b"catchUnknownFlag",
        b"catchUnclosedUnixFlag",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String regex unicode class case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String regex unicode class -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_formatlocale() -> bool {
    let mut vm = match Vm::new(FORMATLOCALE_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_formatlocale.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/FormatLocaleFlow;";
    let cases: [&[u8]; 12] = [
        b"formatUsInt",
        b"formatUsComma",
        b"formatUsGroupLarge",
        b"formatTrUpper",
        b"formatRootUpper",
        b"formatUsZeroPad",
        b"formatUsArgsOrder",
        b"formatDePlainInt",
        b"formattedBasic",
        b"formatDeGroupRefused",
        b"formatNullLocaleCatch",
        b"formatNullFormatCatch",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String format locale case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String format locale -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_character4() -> bool {
    let mut vm = match Vm::new(CHARACTER4_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_character4.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Char4Flow;";
    let cases: [&[u8]; 41] = [
        b"constDirectionalityUndefined",
        b"constDirectionalityLtr",
        b"constDirectionalityRtl",
        b"constDirectionalityArabic",
        b"constDirectionalityWhitespace",
        b"constDirectionalityIsolate",
        b"mirroredOpenParen",
        b"mirroredCloseParen",
        b"mirroredLetter",
        b"mirroredSupplementary",
        b"mirroredInvalid",
        b"ideographicHan",
        b"ideographicLetter",
        b"ideographicMark",
        b"ideographicInvalid",
        b"dirLetterLtr",
        b"dirHebrewRtl",
        b"dirArabicAlef",
        b"dirDigitEn",
        b"dirPlusEs",
        b"dirDollarEt",
        b"dirArabicDigitAn",
        b"dirCommaCs",
        b"dirAcuteNsm",
        b"dirZwspBn",
        b"dirParagraphSep",
        b"dirTabSeg",
        b"dirSpaceWs",
        b"dirBangOn",
        b"dirLre",
        b"dirLro",
        b"dirRle",
        b"dirRlo",
        b"dirPdf",
        b"dirLri",
        b"dirRli",
        b"dirFsi",
        b"dirPdi",
        b"dirIntLetter",
        b"dirIntLri",
        b"dirIntInvalid",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Character direction case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Character direction -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_character5() -> bool {
    let mut vm = match Vm::new(CHARACTER5_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_character5.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Char5Flow;";
    let cases: [&[u8]; 60] = [
        b"jisLetter",
        b"jisDollar",
        b"jisUnderscore",
        b"jisDigitStart",
        b"jisSpace",
        b"jisRomanOne",
        b"jisEuro",
        b"jisDeseret",
        b"jisInvalid",
        b"jisCombining",
        b"isJavaLetterAlias",
        b"jipLetter",
        b"jipUnderscore",
        b"jipDollar",
        b"jipDigit",
        b"jipSpace",
        b"jipAcute",
        b"jipVisarga",
        b"jipEnclosing",
        b"jipZeroWidth",
        b"jipBell",
        b"jipInvalid",
        b"isJavaLetterOrDigitAlias",
        b"uisLetter",
        b"uisUnderscore",
        b"uisDollar",
        b"uisDigit",
        b"uisRomanOne",
        b"uisAcute",
        b"uisVerticalTilde",
        b"uisOtherIdStart",
        b"uisDeseret",
        b"uisInvalid",
        b"uipLetter",
        b"uipUnderscore",
        b"uipDollar",
        b"uipDigit",
        b"uipSpace",
        b"uipAcute",
        b"uipEnclosing",
        b"uipZeroWidth",
        b"uipBell",
        b"uipVerticalTilde",
        b"uipOtherIdContinue",
        b"uipOtherIdStart",
        b"uipInvalid",
        b"iiNul",
        b"iiBackspace",
        b"iiTab",
        b"iiSo",
        b"iiEsc",
        b"iiFs",
        b"iiDel",
        b"iiNel",
        b"iiNbsp",
        b"iiSoftHyphen",
        b"iiZeroWidth",
        b"iiBom",
        b"iiLetter",
        b"iiInvalid",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Character identifier case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Character identifiers -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_character6() -> bool {
    let mut vm = match Vm::new(CHARACTER6_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_character6.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Char6Flow;";
    let cases: [(&[u8], u64); 60] = [
        (b"bmpAscii", 1),
        (b"bmpMax", 1),
        (b"bmpSupplementary", 0),
        (b"bmpDeseret", 0),
        (b"bmpNegative", 0),
        (b"bmpAbove", 0),
        (b"highMin", 0xD800),
        (b"highDeseret", 0xD801),
        (b"highMax", 0xDBFF),
        (b"lowMin", 0xDC00),
        (b"lowStep", 0xDC01),
        (b"lowMax", 0xDFFF),
        (b"toCharsBmpLength", 1),
        (b"toCharsBmpValue", 0x41),
        (b"toCharsSuppLength", 2),
        (b"toCharsSuppHigh", 0xD83D),
        (b"toCharsSuppLow", 0xDE00),
        (b"toCharsInvalidCatch", 42),
        (b"toCharsNegativeCatch", 42),
        (b"toCharsDstBmpCount", 1),
        (b"toCharsDstBmpValue", 0x41),
        (b"toCharsDstSuppCount", 2),
        (b"toCharsDstSuppHigh", 0xD83D),
        (b"toCharsDstSuppLow", 0xDE00),
        (b"toCharsDstNullCatch", 42),
        (b"toCharsDstBoundsCatch", 42),
        (b"toCharsDstNegativeCatch", 42),
        (b"toCharsDstInvalidCatch", 42),
        (b"cpAtAscii", 98),
        (b"cpAtSurrogate", 0x1F600),
        (b"cpAtLowSurrogate", 0xDE00),
        (b"cpAtLast", 66),
        (b"cpAtNullCatch", 42),
        (b"cpAtBadCatch", 42),
        (b"cpAtNegCatch", 42),
        (b"cpAtBuilder", 98),
        (b"cpBeforeAscii", 98),
        (b"cpBeforeSurrogate", 0x1F600),
        (b"cpBeforeStartCatch", 42),
        (b"cpBeforeNullCatch", 42),
        (b"cpBeforePastCatch", 42),
        (b"cpCountAscii", 3),
        (b"cpCountSurrogate", 3),
        (b"cpCountEmpty", 0),
        (b"cpCountRangeSurrogate", 1),
        (b"cpCountBadRouteCatch", 42),
        (b"cpCountNegCatch", 42),
        (b"cpCountPastCatch", 42),
        (b"cpCountNullCatch", 42),
        (b"cpCountBuilder", 3),
        (b"cpOffsetAscii", 2),
        (b"cpOffsetSurrogate", 3),
        (b"cpOffsetNegative", 1),
        (b"cpOffsetZero", 2),
        (b"cpOffsetPastCatch", 42),
        (b"cpOffsetNegCatch", 42),
        (b"cpOffsetIndexCatch", 42),
        (b"cpOffsetNullCatch", 42),
        (b"cpOffsetIndexPastCatch", 42),
        (b"cpOffsetBuilder", 2),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Character code point case {} FAILED: {:?} (expect {})",
                text,
                result,
                expected
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Character code points -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}


fn run_character7() -> bool {
    let mut vm = match Vm::new(CHARACTER7_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_character7.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Char7Flow;";
    let cases: [(&[u8], u64); 25] = [
        (b"getNameHangulGa", 1),
        (b"getNameHangulGag", 1),
        (b"getNameHangulA", 1),
        (b"getNameHangulHih", 1),
        (b"getNameCjkStart", 1),
        (b"getNameCjkCommon", 1),
        (b"getNameCjkBmpEnd", 1),
        (b"getNameCjkSuppStart", 1),
        (b"getNameCjkExtBEnd", 1),
        (b"getNameCjkExtBStart", 1),
        (b"getNameCjkExtH", 1),
        (b"getNameCompatBmp", 1),
        (b"getNameCompatBmpEnd", 1),
        (b"getNameCompatSupp", 1),
        (b"getNameTangutComponentFirst", 1),
        (b"getNameTangutComponentMid", 1),
        (b"getNameTangutComponentLast", 1),
        (b"getNameKhitanFirst", 1),
        (b"getNameKhitanLast", 1),
        (b"getNameNushuFirst", 1),
        (b"getNameNushuLast", 1),
        (b"getNameLatinUnsupported", 1),
        (b"getNameHangulGapUnsupported", 1),
        (b"getNameNegativeCatch", 1),
        (b"getNameTooLargeCatch", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Character name case {} FAILED: {:?} (expect {})",
                text,
                result,
                expected
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Character names -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}


fn run_character8() -> bool {
    let mut vm = match Vm::new(CHARACTER8_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_character8.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Char8Flow;";
    let cases: [(&[u8], u64); 41] = [
        (b"cpAtAscii", 65),
        (b"cpAtSurrogate", 128512),
        (b"cpAtLow", 56832),
        (b"cpAtNullCatch", 1),
        (b"cpAtNegCatch", 1),
        (b"cpAtLimitMid", 55357),
        (b"cpAtLimitFull", 128512),
        (b"cpAtLimitBadCatch", 1),
        (b"cpAtLimitZeroCatch", 1),
        (b"cpAtLimitNullCatch", 1),
        (b"cpBeforeAscii", 65),
        (b"cpBeforeSurrogate", 128512),
        (b"cpBeforeStartCatch", 1),
        (b"cpBeforePastCatch", 1),
        (b"cpBeforeNullCatch", 1),
        (b"cpBeforeStartArg", 56832),
        (b"cpBeforeStartArgMid", 65),
        (b"cpBeforeStartEqCatch", 1),
        (b"cpBeforeStartNegCatch", 1),
        (b"cpCountAscii", 2),
        (b"cpCountSurrogateRange", 1),
        (b"cpCountSplitPair", 1),
        (b"cpCountEmpty", 0),
        (b"cpCountNullCatch", 1),
        (b"cpCountNegOffsetCatch", 1),
        (b"cpCountNegCountCatch", 1),
        (b"cpCountPastCatch", 1),
        (b"cpOffsetAscii", 2),
        (b"cpOffsetSurrogate", 2),
        (b"cpOffsetSurrogateBack", 2),
        (b"cpOffsetPairBack", 0),
        (b"cpOffsetZero", 1),
        (b"cpOffsetSubStart", 3),
        (b"cpOffsetOutCatch", 1),
        (b"cpOffsetIndexBeforeStartCatch", 1),
        (b"cpOffsetIndexPastEndCatch", 1),
        (b"cpOffsetNegStartCatch", 1),
        (b"cpOffsetNegCountCatch", 1),
        (b"cpOffsetSubPastCatch", 1),
        (b"cpOffsetNullCatch", 1),
        (b"cpOffsetIndexEndZero", 2),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Character char array case {} FAILED: {:?} (expect {})",
                text,
                result,
                expected
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Character char arrays -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}


fn run_intstream() -> bool {
    let mut vm = match Vm::new(INTSTREAM_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_intstream.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/IntStreamFlow;";
    let cases: [(&[u8], u64); 38] = [
        (b"charsPlainCount", 3),
        (b"charsPlainSum", 198),
        (b"charsEmptyCount", 0),
        (b"charsEmptySum", 0),
        (b"charsToArrayLen", 3),
        (b"charsToArrayElem0", 65),
        (b"charsToArrayElem2", 67),
        (b"charsSurrogateCount", 3),
        (b"charsSurrogateSum", 112254),
        (b"charsSurrogateArrayElem0", 55357),
        (b"charsForEachCount", 3),
        (b"charsForEachNullCatch", 1),
        (b"charsIteratorHasNext", 1),
        (b"charsIteratorNext", 65),
        (b"charsIteratorSecond", 66),
        (b"charsIteratorEnd", 0),
        (b"charsIteratorEndCatch", 1),
        (b"charsIteratorRemoveCatch", 1),
        (b"codepointsPlainCount", 3),
        (b"codepointsPlainSum", 198),
        (b"codepointsSurrogateCount", 2),
        (b"codepointsSurrogateSum", 128577),
        (b"codepointsSurrogateArrayLen", 2),
        (b"codepointsSurrogateArrayElem0", 128512),
        (b"codepointsSurrogateArrayElem1", 65),
        (b"codepointsEmptyCount", 0),
        (b"codepointsForEachCount", 3),
        (b"codepointsForEachNullCatch", 1),
        (b"codepointsIteratorNext", 128512),
        (b"codepointsIteratorSecond", 65),
        (b"codepointsIteratorEnd", 0),
        (b"codepointsIteratorEndCatch", 1),
        (b"charsDistinctRefused", 1),
        (b"builderCharsCount", 3),
        (b"builderCharsSum", 198),
        (b"builderCodePointsCount", 2),
        (b"builderCodePointsSum", 128577),
        (b"builderEmptyCharsCount", 0),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: IntStream case {} FAILED: {:?} (expect {})",
                text,
                result,
                expected
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String/Builder IntStream -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_streampipeline() -> bool {
    let mut vm = match Vm::new(STREAMPIPE_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_streampipeline.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StreamPipeFlow;";
    let cases: [(&[u8], u64); 49] = [
        (b"filterCount", 1),
        (b"filterToListString", 1),
        (b"filterNoneCount", 1),
        (b"filterEmptyCount", 1),
        (b"filterRepeatCount", 1),
        (b"mapToListString", 1),
        (b"mapCount", 1),
        (b"mapThenFilterCount", 1),
        (b"filterThenMapString", 1),
        (b"toArrayLen", 3),
        (b"toArrayFirst", 1),
        (b"toArrayLast", 1),
        (b"toArrayEmptyLen", 0),
        (b"toArrayMappedSecond", 1),
        (b"anyMatchTrue", 1),
        (b"anyMatchFalse", 0),
        (b"anyMatchEmpty", 0),
        (b"allMatchMixed", 0),
        (b"allMatchTrue", 1),
        (b"allMatchEmpty", 1),
        (b"noneMatchTrue", 1),
        (b"noneMatchFalse", 0),
        (b"noneMatchEmpty", 1),
        (b"anyShortResult", 1),
        (b"anyShortCalls", 1),
        (b"allShortResult", 0),
        (b"allShortCalls", 1),
        (b"noneShortResult", 0),
        (b"noneShortCalls", 1),
        (b"limitTwoString", 1),
        (b"limitTwoCount", 1),
        (b"limitZeroCount", 1),
        (b"limitLargeCount", 1),
        (b"limitNegativeCatch", 1),
        (b"limitMapString", 1),
        (b"skipOneString", 1),
        (b"skipOneCount", 1),
        (b"skipAllCount", 1),
        (b"skipLargeCount", 1),
        (b"skipNegativeCatch", 1),
        (b"skipMapString", 1),
        (b"skipLimitCombo", 1),
        (b"filterNullCatch", 1),
        (b"mapNullCatch", 1),
        (b"anyNullCatch", 1),
        (b"allNullCatch", 1),
        (b"noneNullCatch", 1),
        (b"flatMapRefusedCatch", 1),
        (b"collectRefusedCatch", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Stream pipeline case {} FAILED: {:?} (expect {})",
                text,
                result,
                expected
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Stream pipeline -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_streamsort() -> bool {
    let mut vm = match Vm::new(STREAMSORT_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_streamsort.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StreamSortFlow;";
    let cases: [(&[u8], u64); 34] = [
        (b"sortedLinesString", 1),
        (b"sortedEmptyString", 1),
        (b"sortedSingleString", 1),
        (b"sortedDuplicatesString", 1),
        (b"sortedCaseString", 1),
        (b"sortedPrefixString", 1),
        (b"sortedAccentString", 1),
        (b"sortedCount", 1),
        (b"sortedThenFilterCount", 1),
        (b"sortedThenMapString", 1),
        (b"mapThenSortedString", 1),
        (b"sortedLimitTwoString", 1),
        (b"sortedSkipOneString", 1),
        (b"distinctString", 1),
        (b"distinctOrderString", 1),
        (b"distinctEmptyString", 1),
        (b"distinctSingleString", 1),
        (b"distinctAllSameString", 1),
        (b"distinctCount", 1),
        (b"distinctThenSortedString", 1),
        (b"sortedThenDistinctString", 1),
        (b"distinctAfterFilterString", 1),
        (b"distinctAfterMapString", 1),
        (b"distinctMappedNullsString", 1),
        (b"distinctLimitCombo", 1),
        (b"distinctSkipString", 1),
        (b"sortedCmpReverseString", 1),
        (b"sortedCmpEmptyString", 1),
        (b"sortedCmpCount", 1),
        (b"sortedCmpDuplicatesString", 1),
        (b"sortedCmpThenMapString", 1),
        (b"sortedCmpNullCatch", 1),
        (b"sortedMappedNullCatch", 1),
        (b"sortedCmpLimitString", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Stream sort case {} FAILED: {:?} (expect {})",
                text,
                result,
                expected
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Stream sort/distinct -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_streamcollect() -> bool {
    let mut vm = match Vm::new(STREAMCOLLECT_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_streamcollect.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StreamCollectFlow;";
    let cases: [(&[u8], u64); 41] = [
        (b"flatMapSplitString", 1),
        (b"flatMapEmptyString", 1),
        (b"flatMapCount", 1),
        (b"flatMapSingleString", 1),
        (b"flatMapThenFilterCount", 1),
        (b"flatMapThenMapString", 1),
        (b"mapThenFlatMapString", 1),
        (b"flatMapThenSortedString", 1),
        (b"flatMapThenDistinctString", 1),
        (b"flatMapThenLimitString", 1),
        (b"flatMapThenSkipString", 1),
        (b"flatMapChainedString", 1),
        (b"flatMapNullResultString", 1),
        (b"flatMapNullFnCatch", 1),
        (b"flatMapNonStreamCatch", 1),
        (b"collectToListString", 1),
        (b"collectToListEmptyString", 1),
        (b"collectToListSize", 1),
        (b"collectToListAfterFilterString", 1),
        (b"collectToListAfterSortedString", 1),
        (b"collectToListAfterMapString", 1),
        (b"collectToSetString", 1),
        (b"collectToSetEmptyString", 1),
        (b"collectToSetSize", 1),
        (b"collectToSetAfterFilterString", 1),
        (b"collectJoiningPlainString", 1),
        (b"collectJoiningEmptyString", 1),
        (b"collectJoiningDelimiterString", 1),
        (b"collectJoiningSingleString", 1),
        (b"collectJoiningDelimiterEmptyString", 1),
        (b"collectJoiningAffixString", 1),
        (b"collectJoiningAffixEmptyString", 1),
        (b"collectJoiningNullItemString", 1),
        (b"collectJoiningAfterSortedString", 1),
        (b"collectJoiningAfterFlatMapString", 1),
        (b"collectJoiningAfterDistinctString", 1),
        (b"collectNullCatch", 1),
        (b"collectNonCollectorCatch", 1),
        (b"joiningNullDelimiterCatch", 1),
        (b"joiningNullAffixCatch", 1),
        (b"collectorsCountingCatch", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Stream collect case {} FAILED: {:?} (expect {})",
                text,
                result,
                expected
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Stream flatMap/collect -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_streamterminal() -> bool {
    let mut vm = match Vm::new(STREAMTERMINAL_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_streamterminal.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StreamTerminalFlow;";
    let cases: [(&[u8], u64); 44] = [
        (b"findFirstPresentString", 1),
        (b"findFirstEmptyString", 1),
        (b"findFirstPresentFlag", 1),
        (b"findFirstEmptyFlag", 0),
        (b"findFirstGetString", 1),
        (b"findFirstOrElseString", 1),
        (b"findFirstOrElsePresentString", 1),
        (b"findFirstEmptyGetCatch", 1),
        (b"findFirstAfterFilterString", 1),
        (b"findFirstAfterMapString", 1),
        (b"findFirstAfterSortedString", 1),
        (b"findAnyPresentString", 1),
        (b"findAnyEmptyString", 1),
        (b"findAnyGetString", 1),
        (b"findAnySingleString", 1),
        (b"minString", 1),
        (b"maxString", 1),
        (b"minSingleString", 1),
        (b"maxSingleString", 1),
        (b"minEmptyString", 1),
        (b"maxEmptyString", 1),
        (b"minDuplicatesString", 1),
        (b"minNullCmpCatch", 1),
        (b"maxNullCmpCatch", 1),
        (b"reduceIdentityString", 1),
        (b"reduceIdentityEmptyString", 1),
        (b"reduceIdentitySingleString", 1),
        (b"reduceIdentityOrderString", 1),
        (b"reduceNoIdentityString", 1),
        (b"reduceNoIdentitySingleString", 1),
        (b"reduceNoIdentityEmptyString", 1),
        (b"reduceNoIdentityTwoString", 1),
        (b"reduceNullOpCatch", 1),
        (b"reduceNoIdentityNullOpCatch", 1),
        (b"reduceAfterFilterString", 1),
        (b"reduceAfterMapString", 1),
        (b"reduceNullItemCatch", 1),
        (b"peekCount", 1),
        (b"peekCalls", 3),
        (b"peekMatches", 1),
        (b"peekEmptyCalls", 0),
        (b"peekThenToListString", 1),
        (b"peekThenFilterCount", 1),
        (b"peekNullCatch", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Stream terminal case {} FAILED: {:?} (expect {})",
                text,
                result,
                expected
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Stream terminal/Optional -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_optional() -> bool {
    let mut vm = match Vm::new(OPTIONAL_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_optional.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/OptionalFlow;";
    let cases: [(&[u8], u64); 57] = [
        (b"ofPresentString", 1),
        (b"ofPresentFlag", 1),
        (b"ofPresentGetString", 1),
        (b"ofNullCatch", 1),
        (b"ofNullableNullEmptyFlag", 1),
        (b"ofNullableNullString", 1),
        (b"ofNullablePresentString", 1),
        (b"emptyFlag", 1),
        (b"emptyString", 1),
        (b"emptyGetCatch", 1),
        (b"mapPresentString", 1),
        (b"mapEmptyString", 1),
        (b"mapNullResultEmptyFlag", 1),
        (b"mapNullFnCatch", 1),
        (b"mapEmptyNullFnCatch", 1),
        (b"mapChainString", 1),
        (b"filterTrueString", 1),
        (b"filterFalseString", 1),
        (b"filterEmptyString", 1),
        (b"filterNullCatch", 1),
        (b"filterEmptyNullCatch", 1),
        (b"flatMapPresentString", 1),
        (b"flatMapEmptyString", 1),
        (b"flatMapNullResultCatch", 1),
        (b"flatMapNullFnCatch", 1),
        (b"flatMapNonOptionalCatch", 1),
        (b"flatMapChainString", 1),
        (b"ifPresentCalls", 1),
        (b"ifPresentMatches", 1),
        (b"ifPresentEmptyCalls", 0),
        (b"ifPresentNullCatch", 1),
        (b"ifPresentOrElsePresentCalls", 1),
        (b"ifPresentOrElsePresentRuns", 0),
        (b"ifPresentOrElseEmptyCalls", 0),
        (b"ifPresentOrElseEmptyRuns", 1),
        (b"ifPresentOrElseNullConsumerCatch", 1),
        (b"ifPresentOrElseNullActionCatch", 1),
        (b"orElseGetPresentString", 1),
        (b"orElseGetEmptyString", 1),
        (b"orElseGetNullSupplierPresentString", 1),
        (b"orElseGetEmptyNullCatch", 1),
        (b"orElseThrowPresentString", 1),
        (b"orElseThrowEmptyCatch", 1),
        (b"orElseThrowSupplierPresentString", 1),
        (b"orElseThrowSupplierEmptyCatch", 1),
        (b"orElseThrowSupplierNullCatch", 1),
        (b"equalsSameString", 1),
        (b"equalsDifferentString", 0),
        (b"equalsEmptyBoth", 1),
        (b"equalsEmptyPresent", 0),
        (b"equalsPresentEmpty", 0),
        (b"equalsNonOptional", 0),
        (b"equalsNull", 0),
        (b"hashCodeEmpty", 1),
        (b"hashCodeString", 1),
        (b"orElsePresentString", 1),
        (b"orElseEmptyString", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Optional case {} FAILED: {:?} (expect {})",
                text,
                result,
                expected
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Optional -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_streamfactory() -> bool {
    let mut vm = match Vm::new(STREAMFACTORY_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_streamfactory.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StreamFactoryFlow;";
    let cases: [(&[u8], u64); 35] = [
        (b"streamEmptyCount", 1),
        (b"streamEmptyString", 1),
        (b"streamOfOneString", 1),
        (b"streamOfOneCount", 1),
        (b"streamOfVarargsString", 1),
        (b"streamOfVarargsCount", 1),
        (b"streamOfVarargsEmptyString", 1),
        (b"streamOfNullArrayCatch", 1),
        (b"streamOfSingleNullString", 1),
        (b"streamOfNullableNullString", 1),
        (b"streamOfNullablePresentString", 1),
        (b"streamFactoryFilterMapString", 1),
        (b"streamFactorySortedString", 1),
        (b"streamFactoryDistinctString", 1),
        (b"streamFactoryFlatMapString", 1),
        (b"streamFactoryFindFirstString", 1),
        (b"streamFactoryEmptyFindFirstString", 1),
        (b"streamConcatString", 1),
        (b"streamConcatCount", 1),
        (b"streamConcatEmptyLeft", 1),
        (b"streamConcatEmptyRight", 1),
        (b"streamConcatBothEmpty", 1),
        (b"streamConcatNullLeftCatch", 1),
        (b"streamConcatNullRightCatch", 1),
        (b"streamConcatNonStreamCatch", 1),
        (b"optionalStreamEmptyString", 1),
        (b"optionalStreamEmptyCount", 1),
        (b"optionalStreamPresentString", 1),
        (b"optionalStreamPresentCount", 1),
        (b"optionalStreamFindFirstString", 1),
        (b"optionalStreamEmptyFindFirstString", 1),
        (b"optionalStreamMapString", 1),
        (b"optionalStreamFilterFalseString", 1),
        (b"optionalStreamConcatCount", 1),
        (b"optionalStreamConcatString", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Stream factory case {} FAILED: {:?} (expect {})",
                text,
                result,
                expected
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Stream factory/Optional.stream -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_builder10() -> bool {
    let mut vm = match Vm::new(BUILDER10_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_builder10.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/Builder10Flow;";
    let cases: [(&[u8], u64); 11] = [
        (b"defaultCapacity", 16),
        (b"capacityCtor", 32),
        (b"capacityCtorZero", 0),
        (b"stringCtorCapacity", 19),
        (b"appendWithin", 16),
        (b"appendGrow", 20),
        (b"ensureGrow", 128),
        (b"ensureNegative", 16),
        (b"trimToSizeCase", 6),
        (b"trimThenAppend", 26),
        (b"ctorNegativeCatch", 42),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: StringBuilder capacity case {} FAILED: {:?} (expect {})",
                text,
                result,
                expected
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik StringBuilder capacity -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_stringcodepoints() -> bool {
    let mut vm = match Vm::new(STRINGCODEPOINTS_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_stringcodepoints.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/CodePointFlow;";
    let cases: [(&[u8], u64); 16] = [
        (b"atAscii", 98),
        (b"atSurrogate", 128512),
        (b"atLowSurrogate", 56832),
        (b"atLast", 66),
        (b"beforeAscii", 98),
        (b"beforeSurrogate", 128512),
        (b"beforeStartCatch", 42),
        (b"countAscii", 3),
        (b"countSurrogate", 3),
        (b"countEmpty", 0),
        (b"countBadRangeCatch", 42),
        (b"offsetAscii", 2),
        (b"offsetSurrogate", 3),
        (b"offsetNegative", 1),
        (b"offsetBadCatch", 42),
        (b"atBadCatch", 42),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String code points case {} FAILED: {:?} (expect {})",
                text,
                result,
                expected
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String code points -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_mathedge() -> bool {
    let mut vm = match Vm::new(MATHEDGE_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_mathedge.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/MathEdgeFlow;";
    let cases: [&[u8]; 35] = [
        b"ulpOne",
        b"ulpZero",
        b"ulpMax",
        b"ulpNegInf",
        b"nextUpOne",
        b"nextUpZero",
        b"nextUpNegOne",
        b"nextUpNegInf",
        b"nextDownOne",
        b"nextDownZero",
        b"nextDownNegOne",
        b"nextDownInf",
        b"nextAfterDoubleUp",
        b"nextAfterDoubleDown",
        b"nextAfterDoubleEqual",
        b"nextAfterZeroNeg",
        b"nextAfterNeg",
        b"ieeeRem5_3",
        b"ieeeRem7_3",
        b"ieeeRemNeg5_3",
        b"ieeeRemTieEven",
        b"ieeeRemTieOdd",
        b"ieeeRemYInf",
        b"ulpFloatOne",
        b"ulpFloatZero",
        b"ulpFloatMax",
        b"nextUpFloatOne",
        b"nextUpFloatZero",
        b"nextUpFloatNegOne",
        b"nextDownFloatOne",
        b"nextDownFloatNegOne",
        b"nextDownFloatInf",
        b"nextAfterFloatUp",
        b"nextAfterFloatDown",
        b"nextAfterFloatEqual",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(0) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Math edge case {} FAILED: {:?}",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Math edge -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_charsetobj() -> bool {
    let mut vm = match Vm::new(CHARSETOBJ_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_charsetobj.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/CharsetFlow;";
    let cases: [(&[u8], u64); 26] = [
        (b"stdUtf8Name", 1),
        (b"stdAsciiName", 1),
        (b"stdLatin1Name", 1),
        (b"stdUtf16Name", 1),
        (b"stdUtf16BeName", 1),
        (b"stdUtf16LeName", 1),
        (b"forNameUtf8Alias", 1),
        (b"forNameLatin1Alias", 1),
        (b"isSupportedYes", 1),
        (b"isSupportedNo", 0),
        (b"defaultCharsetName", 1),
        (b"charsetToString", 1),
        (b"charsetEqualsSame", 1),
        (b"charsetEqualsDiff", 0),
        (b"charsetEqualsNotCharset", 0),
        (b"stringBytesLatin1", 1),
        (b"stringBytesUtf8", 1),
        (b"stringBytesRange", 1),
        (b"getBytesLatin1Roundtrip", 1),
        (b"getBytesUtf8Roundtrip", 1),
        (b"forNameUnknownThrows", 1),
        (b"forNameIllegalThrows", 1),
        (b"isSupportedIllegalThrows", 1),
        (b"forNameNullThrows", 1),
        (b"stringNullCharsetThrows", 1),
        (b"getBytesNullCharsetThrows", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Charset objects case {} FAILED: {:?}",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Charset objects -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_strlocale() -> bool {
    let mut vm = match Vm::new(STRLOCALE_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_strlocale.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StrLocaleFlow;";
    let cases: [(&[u8], u64); 31] = [
        (b"turkishLowerDotless", 1),
        (b"turkishUpperDotted", 1),
        (b"turkishLowerDotted", 1),
        (b"turkishUpperDotless", 1),
        (b"turkishWordLower", 1),
        (b"turkishWordUpper", 1),
        (b"turkishLowerDotAbove", 1),
        (b"azeriLowerDotless", 1),
        (b"azeriUpperDotted", 1),
        (b"greekFinalSigmaEnd", 1),
        (b"greekFinalSigmaMiddle", 1),
        (b"greekSigmaAlone", 1),
        (b"greekDoubleSigma", 1),
        (b"greekSigmaPunct", 1),
        (b"greekUpper", 1),
        (b"lithuanianLowerIDot", 1),
        (b"lithuanianLowerJDot", 1),
        (b"lithuanianLowerIgrave", 1),
        (b"lithuanianLowerPlain", 1),
        (b"rootLowerI", 1),
        (b"usUpperSharp", 1),
        (b"englishLower", 1),
        (b"localeTagParsing", 1),
        (b"localeConstructorRegion", 1),
        (b"localeConstructorLanguage", 1),
        (b"localeDefault", 1),
        (b"localeEquals", 1),
        (b"localeRootNotEqual", 0),
        (b"localeEmptyTag", 1),
        (b"localeRootLanguageEmpty", 1),
        (b"localeInvalidTag", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String locale case {} FAILED: {:?}",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String locale case -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_strcharset() -> bool {
    let mut vm = match Vm::new(STRCHARSET_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_strcharset.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/CharsetFlow;";
    let cases: [(&[u8], u64); 21] = [
        (b"ctorLatin1", 1),
        (b"ctorLatinRange", 1),
        (b"ctorAscii", 1),
        (b"ctorUtf16Be", 1),
        (b"ctorUtf16Le", 1),
        (b"ctorUtf16BomBe", 1),
        (b"ctorUtf16BomLe", 1),
        (b"ctorUtf16Pair", 1),
        (b"ctorCaseInsensitive", 1),
        (b"ctorUnknown", 1),
        (b"ctorNullName", 1),
        (b"ctorNullBytes", 1),
        (b"ctorRangeBounds", 1),
        (b"ctorRangeNull", 1),
        (b"getBytesLatin1", 1),
        (b"getBytesAsciiReplace", 1),
        (b"getBytesUtf16Be", 1),
        (b"getBytesUtf16Bom", 1),
        (b"getBytesPairUtf8", 1),
        (b"getBytesUnknown", 1),
        (b"getBytesNullName", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String charset case {} FAILED: {:?}",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String charset -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_strcase() -> bool {
    let mut vm = match Vm::new(STRCASE_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_strcase.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/CaseFlow;";
    let cases: [(&[u8], u64); 18] = [
        (b"upperAscii", 1),
        (b"lowerAscii", 1),
        (b"upperLatin", 1),
        (b"lowerLatin", 1),
        (b"upperSharp", 1),
        (b"lowerSharp", 1),
        (b"upperGreek", 1),
        (b"lowerGreek", 1),
        (b"upperCyrillic", 1),
        (b"lowerCyrillic", 1),
        (b"upperMixed", 1),
        (b"upperDeseret", 1),
        (b"ignoreAscii", 1),
        (b"ignoreLatin", 1),
        (b"ignoreGreek", 1),
        (b"ignoreSharp", 0),
        (b"regionLatin", 1),
        (b"ignoreNull", 0),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String case case {} FAILED: {:?}",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String case -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_strjoin() -> bool {
    let mut vm = match Vm::new(STRJOIN_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_strjoin.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StrJoinFlow;";
    let cases: [(&[u8], u64); 17] = [
        (b"compareEqual", 1),
        (b"compareDiff", 1),
        (b"compareUnicode", 1),
        (b"compareLen", 1),
        (b"contentEqual", 1),
        (b"contentDiff", 1),
        (b"contentBuilder", 1),
        (b"contentNull", 1),
        (b"repeatZero", 1),
        (b"repeatThree", 1),
        (b"repeatUnicode", 1),
        (b"repeatNegative", 1),
        (b"joinBasic", 1),
        (b"joinEmpty", 1),
        (b"joinEmptyElem", 1),
        (b"joinNullDelim", 1),
        (b"joinNullElem", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String join case {} FAILED: {:?}",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String join -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_strlines() -> bool {
    let mut vm = match Vm::new(STRLINES_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!(
                "  experimental apk-demo: FAILED to load classes_strlines.dex: {:?}",
                error
            );
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StrLinesFlow;";
    let cases: [&[u8]; 27] = [
        b"linesCount",
        b"linesEmptyCount",
        b"linesTrailingEmpty",
        b"linesNoFinalNewline",
        b"linesCrlf",
        b"linesCr",
        b"linesToListSize",
        b"linesToListGet",
        b"linesListIsEmpty",
        b"linesListContains",
        b"linesListMissing",
        b"linesListToString",
        b"linesListGetOutOfBounds",
        b"linesIteratorHasNext",
        b"linesIteratorNext",
        b"linesIteratorSecond",
        b"linesIteratorEnd",
        b"linesIteratorRemoveRefused",
        b"linesForEach",
        b"linesForEachNull",
        b"listAddRefused",
        b"joinIterableBasic",
        b"joinIterableEmpty",
        b"joinIterableNullElem",
        b"joinIterableNullDelim",
        b"joinIterableNullElements",
        b"joinIterableRepeated",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(1) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String lines case {} FAILED: {:?} (expect 1)",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String lines -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_strstrip() -> bool {
    let mut vm = match Vm::new(STRIP_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_strip.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StripFlow;";
    let cases: [(&[u8], u64); 13] = [
        (b"stripBasic", 1),
        (b"stripUnicode", 1),
        (b"stripControls", 1),
        (b"stripNbsp", 1),
        (b"stripFigureNbsp", 1),
        (b"stripLeadingCase", 1),
        (b"stripTrailingCase", 1),
        (b"stripAll", 1),
        (b"isBlankEmpty", 1),
        (b"isBlankSpaces", 1),
        (b"isBlankText", 0),
        (b"isBlankNbsp", 0),
        (b"isBlankSpacesOnly", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String strip case {} FAILED: {:?}",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String strip -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_strvalueof() -> bool {
    let mut vm = match Vm::new(STRVALUEOF_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_strvalueof.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StrValueOfFlow;";
    let cases: [(&[u8], u64); 19] = [
        (b"floatBasic", 1),
        (b"floatWhole", 1),
        (b"floatNegZero", 1),
        (b"floatSci", 1),
        (b"floatNaN", 1),
        (b"floatPosInf", 1),
        (b"floatNegInf", 1),
        (b"floatSmall", 1),
        (b"floatPrecision", 1),
        (b"doubleBasic", 1),
        (b"doubleWhole", 1),
        (b"doubleNegZero", 1),
        (b"doubleSci", 1),
        (b"doubleSmall", 1),
        (b"doubleNaN", 1),
        (b"doublePosInf", 1),
        (b"doubleNegInf", 1),
        (b"doublePi", 1),
        (b"doubleRoundTrip", 1),
    ];
    let mut passed = 0usize;
    for (name, expected) in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(expected) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: String valueOf case {} FAILED: {:?}",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik String valueOf -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_mathsoft() -> bool {
    let mut vm = match Vm::new(MATHSOFT_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_mathsoft.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/MathSoftFlow;";
    let cases: [&[u8]; 35] = [
        b"expZero",
        b"expOne",
        b"expNegInf",
        b"logOne",
        b"logTwo",
        b"log10Thousand",
        b"log10Ten",
        b"sinZero",
        b"sinOne",
        b"cosZero",
        b"cosPi",
        b"tanOne",
        b"tanZero",
        b"asinHalf",
        b"acosHalf",
        b"asinOne",
        b"atanOne",
        b"sinhOne",
        b"coshOne",
        b"tanhOne",
        b"tanhInf",
        b"expm1Zero",
        b"log1pOne",
        b"cbrt27",
        b"cbrtNeg8",
        b"toRadians",
        b"toDegrees",
        b"pow2_10",
        b"pow2_05",
        b"powNegBase",
        b"powEven",
        b"atan2_3_4",
        b"atan2_1_0",
        b"atan2_0_neg1",
        b"hypot34",
    ];
    let mut passed = 0usize;
    for name in cases {
        let result = vm.invoke_static(flow, name, &[]);
        if result == Ok(0) {
            passed += 1;
        } else if let Ok(text) = core::str::from_utf8(name) {
            serial_println!(
                "  experimental apk-demo: Math transcendentals case {} FAILED: {:?}",
                text,
                result
            );
        }
    }
    let ok = passed == cases.len();
    serial_println!(
        "  experimental apk-demo: Dalvik Math transcendentals -- {}/{} cases passed -- {}",
        passed,
        cases.len(),
        verdict(ok)
    );
    ok
}

fn run_intradix() -> bool {
    let mut vm = match Vm::new(INTRADIX_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_intradix.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/RadixFlow;";
    let hex255 = vm.invoke_static(flow, b"hex255", &[]);
    let hex_minus_one = vm.invoke_static(flow, b"hexMinusOne", &[]);
    let binary_ten = vm.invoke_static(flow, b"binaryTen", &[]);
    let binary_zero = vm.invoke_static(flow, b"binaryZero", &[]);
    let octal_eight = vm.invoke_static(flow, b"octalEight", &[]);
    let octal_minus_one = vm.invoke_static(flow, b"octalMinusOne", &[]);
    let to_string_hex = vm.invoke_static(flow, b"toStringHex", &[]);
    let to_string_neg_hex = vm.invoke_static(flow, b"toStringNegHex", &[]);
    let to_string_bad_radix = vm.invoke_static(flow, b"toStringBadRadix", &[]);
    let parse_hex = vm.invoke_static(flow, b"parseIntHex", &[]);
    let parse_bin_neg = vm.invoke_static(flow, b"parseIntBinNeg", &[]);
    let parse_bad_radix = vm.invoke_static(flow, b"parseIntBadRadix", &[]);
    let parse_bad_digit = vm.invoke_static(flow, b"parseIntBadDigit", &[]);
    let parse_overflow = vm.invoke_static(flow, b"parseIntOverflow", &[]);
    let neg_ten = (-10i64) as u64;
    let ok = hex255 == Ok(2)
        && hex_minus_one == Ok(8)
        && binary_ten == Ok(4)
        && binary_zero == Ok(1)
        && octal_eight == Ok(2)
        && octal_minus_one == Ok(11)
        && to_string_hex == Ok(2)
        && to_string_neg_hex == Ok(3)
        && to_string_bad_radix == Ok(3)
        && parse_hex == Ok(255)
        && parse_bin_neg == Ok(neg_ten)
        && parse_bad_radix == Ok(1)
        && parse_bad_digit == Ok(1)
        && parse_overflow == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik Integer radix -- hex length {} (expect 2), hex -1 length {} (expect 8), binary length {} (expect 4), binary 0 length {} (expect 1), octal length {} (expect 2), octal -1 length {} (expect 11), toString hex {} (expect 2), toString -255 hex {} (expect 3), toString radix 0 {} (expect 3), parseInt ff {} (expect 255), parseInt -1010 base 2 {} (expect -10), bad radix {} (expect 1), bad digit {} (expect 1), overflow {} (expect 1) -- {}",
        verdict(hex255 == Ok(2)),
        verdict(hex_minus_one == Ok(8)),
        verdict(binary_ten == Ok(4)),
        verdict(binary_zero == Ok(1)),
        verdict(octal_eight == Ok(2)),
        verdict(octal_minus_one == Ok(11)),
        verdict(to_string_hex == Ok(2)),
        verdict(to_string_neg_hex == Ok(3)),
        verdict(to_string_bad_radix == Ok(3)),
        verdict(parse_hex == Ok(255)),
        verdict(parse_bin_neg == Ok(neg_ten)),
        verdict(parse_bad_radix == Ok(1)),
        verdict(parse_bad_digit == Ok(1)),
        verdict(parse_overflow == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_longradix() -> bool {
    let mut vm = match Vm::new(LONGRADIX_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_longradix.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/LongRadixFlow;";
    let hex_max = vm.invoke_static(flow, b"hexMax", &[]);
    let binary_max = vm.invoke_static(flow, b"binaryMax", &[]);
    let octal_max = vm.invoke_static(flow, b"octalMax", &[]);
    let to_string_hex = vm.invoke_static(flow, b"toStringHex", &[]);
    let to_string_neg_hex = vm.invoke_static(flow, b"toStringNegHex", &[]);
    let to_string_bad_radix = vm.invoke_static(flow, b"toStringBadRadix", &[]);
    let parse_hex = vm.invoke_static(flow, b"parseHex", &[]);
    let parse_bin_neg = vm.invoke_static(flow, b"parseBinNeg", &[]);
    let parse_bad_radix = vm.invoke_static(flow, b"parseBadRadix", &[]);
    let parse_bad_digit = vm.invoke_static(flow, b"parseBadDigit", &[]);
    let parse_overflow = vm.invoke_static(flow, b"parseOverflow", &[]);
    let ok = hex_max == Ok(16)
        && binary_max == Ok(64)
        && octal_max == Ok(22)
        && to_string_hex == Ok(2)
        && to_string_neg_hex == Ok(3)
        && to_string_bad_radix == Ok(3)
        && parse_hex == Ok(1)
        && parse_bin_neg == Ok(1)
        && parse_bad_radix == Ok(1)
        && parse_bad_digit == Ok(1)
        && parse_overflow == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik Long radix -- hex -1 length {} (expect 16), binary -1 length {} (expect 64), octal -1 length {} (expect 22), toString hex {} (expect 2), toString -255 hex {} (expect 3), toString radix 0 {} (expect 3), parseLong ff base 16 {} (expect 1), parseLong -1010 base 2 {} (expect 1), bad radix {}, bad digit {}, overflow {} (expect 1 each) -- {}",
        verdict(hex_max == Ok(16)),
        verdict(binary_max == Ok(64)),
        verdict(octal_max == Ok(22)),
        verdict(to_string_hex == Ok(2)),
        verdict(to_string_neg_hex == Ok(3)),
        verdict(to_string_bad_radix == Ok(3)),
        verdict(parse_hex == Ok(1)),
        verdict(parse_bin_neg == Ok(1)),
        verdict(parse_bad_radix == Ok(1)),
        verdict(parse_bad_digit == Ok(1)),
        verdict(parse_overflow == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_boxed() -> bool {
    let mut vm = match Vm::new(BOXED_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_boxed.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/BoxedFlow;";
    let int_round_trip = vm.invoke_static(flow, b"intRoundTrip", &[]);
    let int_to_string_len = vm.invoke_static(flow, b"intToStringLen", &[]);
    let int_equals = vm.invoke_static(flow, b"intEquals", &[]);
    let int_not_equals = vm.invoke_static(flow, b"intNotEquals", &[]);
    let int_hash = vm.invoke_static(flow, b"intHash", &[]);
    let int_ctor = vm.invoke_static(flow, b"intCtor", &[]);
    let int_compare = vm.invoke_static(flow, b"intCompare", &[]);
    let long_round_trip = vm.invoke_static(flow, b"longRoundTrip", &[]);
    let long_to_string_len = vm.invoke_static(flow, b"longToStringLen", &[]);
    let long_equals = vm.invoke_static(flow, b"longEquals", &[]);
    let bool_value = vm.invoke_static(flow, b"boolValue", &[]);
    let bool_false = vm.invoke_static(flow, b"boolFalse", &[]);
    let bool_equals = vm.invoke_static(flow, b"boolEquals", &[]);
    let bool_cross = vm.invoke_static(flow, b"boolCross", &[]);
    let bool_ctor = vm.invoke_static(flow, b"boolCtor", &[]);
    let string_value_of_boxed = vm.invoke_static(flow, b"stringValueOfBoxed", &[]);
    let ok = int_round_trip == Ok(42)
        && int_to_string_len == Ok(4)
        && int_equals == Ok(1)
        && int_not_equals == Ok(0)
        && int_hash == Ok((-5i64 as u64))
        && int_ctor == Ok(55)
        && int_compare == Ok((-1i64 as u64))
        && long_round_trip == Ok(1)
        && long_to_string_len == Ok(14)
        && long_equals == Ok(1)
        && bool_value == Ok(1)
        && bool_false == Ok(0)
        && bool_equals == Ok(1)
        && bool_cross == Ok(0)
        && bool_ctor == Ok(1)
        && string_value_of_boxed == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik boxed wrappers -- Integer round trip {} (expect 42), toString length {} (expect 4), equals {} (expect 1), not equals {} (expect 0), hashCode {} (expect -5), ctor {} (expect 55), compareTo {} (expect -1), Long round trip {} (expect 1), Long toString length {} (expect 14), Long equals {} (expect 1), Boolean value {} (expect 1), false {} (expect 0), equals {} (expect 1), cross equals {} (expect 0), ctor {} (expect 1), String.valueOf {} (expect 1) -- {}",
        verdict(int_round_trip == Ok(42)),
        verdict(int_to_string_len == Ok(4)),
        verdict(int_equals == Ok(1)),
        verdict(int_not_equals == Ok(0)),
        verdict(int_hash == Ok((-5i64 as u64))),
        verdict(int_ctor == Ok(55)),
        verdict(int_compare == Ok((-1i64 as u64))),
        verdict(long_round_trip == Ok(1)),
        verdict(long_to_string_len == Ok(14)),
        verdict(long_equals == Ok(1)),
        verdict(bool_value == Ok(1)),
        verdict(bool_false == Ok(0)),
        verdict(bool_equals == Ok(1)),
        verdict(bool_cross == Ok(0)),
        verdict(bool_ctor == Ok(1)),
        verdict(string_value_of_boxed == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_strbytes() -> bool {
    let mut vm = match Vm::new(STRBYTES_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_strbytes.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StrBytesFlow;";
    let empty_ctor = vm.invoke_static(flow, b"emptyCtor", &[]);
    let char_array_ctor = vm.invoke_static(flow, b"charArrayCtor", &[]);
    let string_ctor = vm.invoke_static(flow, b"stringCtor", &[]);
    let bytes_round_trip = vm.invoke_static(flow, b"bytesRoundTrip", &[]);
    let bytes_ctor = vm.invoke_static(flow, b"bytesCtor", &[]);
    let get_bytes_len = vm.invoke_static(flow, b"getBytesLen", &[]);
    let char_array_text = vm.invoke_static(flow, b"charArrayText", &[]);
    let value_of_chars = vm.invoke_static(flow, b"valueOfChars", &[]);
    let compare_prefix = vm.invoke_static(flow, b"comparePrefix", &[]);
    let compare_diff = vm.invoke_static(flow, b"compareDiff", &[]);
    let utf8_len = vm.invoke_static(flow, b"utf8Len", &[]);
    let utf8_round_trip = vm.invoke_static(flow, b"utf8RoundTrip", &[]);
    let ok = empty_ctor == Ok(0)
        && char_array_ctor == Ok(3)
        && string_ctor == Ok(1)
        && bytes_round_trip == Ok(1)
        && bytes_ctor == Ok(1)
        && get_bytes_len == Ok(3)
        && char_array_text == Ok(1)
        && value_of_chars == Ok(1)
        && compare_prefix == Ok((-1i64 as u64))
        && compare_diff == Ok(1)
        && utf8_len == Ok(2)
        && utf8_round_trip == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik String bytes -- empty ctor {} (expect 0), char[] ctor length {} (expect 3), String ctor equals {} (expect 1), byte[] round trip {} (expect 1), byte[] ctor {} (expect 1), getBytes length {} (expect 3), toCharArray round trip {} (expect 1), valueOf char[] {} (expect 1), compareTo prefix {} (expect -1), compareTo diff {} (expect 1), UTF-8 bytes length {} (expect 2), UTF-8 round trip {} (expect 1) -- {}",
        verdict(empty_ctor == Ok(0)),
        verdict(char_array_ctor == Ok(3)),
        verdict(string_ctor == Ok(1)),
        verdict(bytes_round_trip == Ok(1)),
        verdict(bytes_ctor == Ok(1)),
        verdict(get_bytes_len == Ok(3)),
        verdict(char_array_text == Ok(1)),
        verdict(value_of_chars == Ok(1)),
        verdict(compare_prefix == Ok((-1i64 as u64))),
        verdict(compare_diff == Ok(1)),
        verdict(utf8_len == Ok(2)),
        verdict(utf8_round_trip == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_strbytes2() -> bool {
    let mut vm = match Vm::new(STRBYTES2_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_strbytes2.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StrBytes2Flow;";
    let ctor_range = vm.invoke_static(flow, b"ctorRange", &[]);
    let ctor_range_utf8 = vm.invoke_static(flow, b"ctorRangeUtf8", &[]);
    let ctor_range_null = vm.invoke_static(flow, b"ctorRangeNull", &[]);
    let ctor_range_bounds = vm.invoke_static(flow, b"ctorRangeBounds", &[]);
    let ctor_range_negative = vm.invoke_static(flow, b"ctorRangeNegative", &[]);
    let ok = ctor_range == Ok(1)
        && ctor_range_utf8 == Ok(1)
        && ctor_range_null == Ok(1)
        && ctor_range_bounds == Ok(1)
        && ctor_range_negative == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik String byte ranges -- ctorRange {}, ctorRangeUtf8 {}, ctorRangeNull catch {}, ctorRangeBounds catch {}, ctorRangeNegative catch {} -- {}",
        verdict(ctor_range == Ok(1)),
        verdict(ctor_range_utf8 == Ok(1)),
        verdict(ctor_range_null == Ok(1)),
        verdict(ctor_range_bounds == Ok(1)),
        verdict(ctor_range_negative == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_boolean() -> bool {
    let mut vm = match Vm::new(BOOLEAN_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_boolean.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/BoolFlow;";
    let parse_true = vm.invoke_static(flow, b"parseTrue", &[]);
    let parse_upper = vm.invoke_static(flow, b"parseUpper", &[]);
    let parse_mixed = vm.invoke_static(flow, b"parseMixed", &[]);
    let parse_other = vm.invoke_static(flow, b"parseOther", &[]);
    let parse_null = vm.invoke_static(flow, b"parseNull", &[]);
    let to_string_true = vm.invoke_static(flow, b"toStringTrue", &[]);
    let to_string_false = vm.invoke_static(flow, b"toStringFalse", &[]);
    let ok = parse_true == Ok(1)
        && parse_upper == Ok(1)
        && parse_mixed == Ok(1)
        && parse_other == Ok(0)
        && parse_null == Ok(0)
        && to_string_true == Ok(4)
        && to_string_false == Ok(5);
    serial_println!(
        "  experimental apk-demo: Dalvik Boolean -- parse true {} (expect 1), TRUE {} (expect 1), TrUe {} (expect 1), yes {} (expect 0), null {} (expect 0), toString true length {} (expect 4), false length {} (expect 5) -- {}",
        verdict(parse_true == Ok(1)),
        verdict(parse_upper == Ok(1)),
        verdict(parse_mixed == Ok(1)),
        verdict(parse_other == Ok(0)),
        verdict(parse_null == Ok(0)),
        verdict(to_string_true == Ok(4)),
        verdict(to_string_false == Ok(5)),
        verdict(ok)
    );
    ok
}

fn run_log() -> bool {
    let mut vm = match Vm::new(LOG_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_log.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/LogFlow;";
    let verbose = vm.invoke_static(flow, b"logVerbose", &[]);
    let debug = vm.invoke_static(flow, b"logDebug", &[]);
    let info = vm.invoke_static(flow, b"logInfo", &[]);
    let warn = vm.invoke_static(flow, b"logWarn", &[]);
    let error = vm.invoke_static(flow, b"logError", &[]);
    let with_throwable = vm.invoke_static(flow, b"logWithThrowable", &[]);
    let ok = verbose == Ok(5)
        && debug == Ok(2)
        && info == Ok(4)
        && warn == Ok(4)
        && error == Ok(3)
        && with_throwable == Ok(3);
    serial_println!(
        "  experimental apk-demo: Dalvik Log -- v {} (expect 5), d {} (expect 2), i {} (expect 4), w {} (expect 4), e {} (expect 3), e with throwable {} (expect 3) -- {}",
        verdict(verbose == Ok(5)),
        verdict(debug == Ok(2)),
        verdict(info == Ok(4)),
        verdict(warn == Ok(4)),
        verdict(error == Ok(3)),
        verdict(with_throwable == Ok(3)),
        verdict(ok)
    );
    ok
}

fn run_system() -> bool {
    let mut vm = match Vm::new(SYSTEM_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_system.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/SystemFlow;";
    let overlap = vm.invoke_static(flow, b"overlapTest", &[]);
    let null = vm.invoke_static(flow, b"nullTest", &[]);
    let bounds = vm.invoke_static(flow, b"boundsTest", &[]);
    let type_mismatch = vm.invoke_static(flow, b"typeMismatchTest", &[]);
    let element_mismatch = vm.invoke_static(flow, b"elementMismatchTest", &[]);
    let ref_copy = vm.invoke_static(flow, b"refCopyTest", &[]);
    let ok = overlap == Ok(4)
        && null == Ok(1)
        && bounds == Ok(1)
        && type_mismatch == Ok(1)
        && element_mismatch == Ok(1)
        && ref_copy == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik arraycopy -- overlap {} (expect 4), null source catch {} (expect 1), bounds catch {} (expect 1), primitive/reference mismatch catch {} (expect 1), element mismatch catch {} (expect 1), reference copy {} (expect 1) -- {}",
        verdict(overlap == Ok(4)),
        verdict(null == Ok(1)),
        verdict(bounds == Ok(1)),
        verdict(type_mismatch == Ok(1)),
        verdict(element_mismatch == Ok(1)),
        verdict(ref_copy == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_math() -> bool {
    let mut vm = match Vm::new(MATH_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_math.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/MathFlow;";
    let abs_neg = vm.invoke_static(flow, b"absNeg", &[]);
    let abs_min = vm.invoke_static(flow, b"absMin", &[]);
    let min = vm.invoke_static(flow, b"minTest", &[]);
    let max = vm.invoke_static(flow, b"maxTest", &[]);
    let abs_long = vm.invoke_static(flow, b"absLongTest", &[]);
    let min_expected = (-3i64) as u64;
    let min_int_expected = (i32::MIN as i64) as u64;
    let ok = abs_neg == Ok(42)
        && abs_min == Ok(min_int_expected)
        && min == Ok(min_expected)
        && max == Ok(min_expected)
        && abs_long == Ok(1234);
    serial_println!(
        "  experimental apk-demo: Dalvik Math bridge -- abs(-42) {} (expect 42), abs(MIN_VALUE) {} (expect MIN_VALUE), min(7,-3) {} (expect -3), max(-7,-3) {} (expect -3), abs(-1234L) {} (expect 1234) -- {}",
        verdict(abs_neg == Ok(42)),
        verdict(abs_min == Ok(min_int_expected)),
        verdict(min == Ok(min_expected)),
        verdict(max == Ok(min_expected)),
        verdict(abs_long == Ok(1234)),
        verdict(ok)
    );
    ok
}

fn run_mathops() -> bool {
    let mut vm = match Vm::new(MATHOPS_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_mathops.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/MathOpsFlow;";
    let min_long = vm.invoke_static(flow, b"minLong", &[]);
    let max_long = vm.invoke_static(flow, b"maxLong", &[]);
    let floor_div_neg = vm.invoke_static(flow, b"floorDivNeg", &[]);
    let floor_div_pos_opp = vm.invoke_static(flow, b"floorDivPosOpp", &[]);
    let floor_div_overflow = vm.invoke_static(flow, b"floorDivOverflow", &[]);
    let floor_mod_neg = vm.invoke_static(flow, b"floorModNeg", &[]);
    let floor_mod_pos_opp = vm.invoke_static(flow, b"floorModPosOpp", &[]);
    let floor_div_long = vm.invoke_static(flow, b"floorDivLong", &[]);
    let floor_mod_long = vm.invoke_static(flow, b"floorModLong", &[]);
    let floor_div_zero = vm.invoke_static(flow, b"floorDivZero", &[]);
    let min_int_expected = (i32::MIN as i64) as u64;
    let ok = min_long == Ok((-3i64) as u64)
        && max_long == Ok(5000000000)
        && floor_div_neg == Ok((-3i64) as u64)
        && floor_div_pos_opp == Ok((-3i64) as u64)
        && floor_div_overflow == Ok(min_int_expected)
        && floor_mod_neg == Ok(2)
        && floor_mod_pos_opp == Ok((-2i64) as u64)
        && floor_div_long == Ok((-3i64) as u64)
        && floor_mod_long == Ok(2000000000)
        && floor_div_zero == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik Math ops -- min long {} (expect -3), max long {} (expect 5000000000), floorDiv(-7,3) {} (expect -3), floorDiv(7,-3) {} (expect -3), floorDiv(MIN,-1) {} (expect MIN_VALUE), floorMod(-7,3) {} (expect 2), floorMod(7,-3) {} (expect -2), floorDiv long {} (expect -3), floorMod long {} (expect 2000000000), floorDiv by zero catch {} (expect 1) -- {}",
        verdict(min_long == Ok((-3i64) as u64)),
        verdict(max_long == Ok(5000000000)),
        verdict(floor_div_neg == Ok((-3i64) as u64)),
        verdict(floor_div_pos_opp == Ok((-3i64) as u64)),
        verdict(floor_div_overflow == Ok(min_int_expected)),
        verdict(floor_mod_neg == Ok(2)),
        verdict(floor_mod_pos_opp == Ok((-2i64) as u64)),
        verdict(floor_div_long == Ok((-3i64) as u64)),
        verdict(floor_mod_long == Ok(2000000000)),
        verdict(floor_div_zero == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_boxedbits() -> bool {
    let mut vm = match Vm::new(BOXEDBITS_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_boxedbits.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/BoxedBitsFlow;";
    let compare_int = vm.invoke_static(flow, b"compareInt", &[]);
    let compare_long = vm.invoke_static(flow, b"compareLong", &[]);
    let sum_long = vm.invoke_static(flow, b"sumLong", &[]);
    let sum_int_wrap = vm.invoke_static(flow, b"sumIntWrap", &[]);
    let signum_neg = vm.invoke_static(flow, b"signumNeg", &[]);
    let signum_zero = vm.invoke_static(flow, b"signumZero", &[]);
    let bit_count = vm.invoke_static(flow, b"bitCountInt", &[]);
    let leading_zeros = vm.invoke_static(flow, b"leadingZerosLong", &[]);
    let trailing_zeros = vm.invoke_static(flow, b"trailingZerosInt", &[]);
    let highest_one = vm.invoke_static(flow, b"highestOneBitLong", &[]);
    let lowest_one = vm.invoke_static(flow, b"lowestOneBitLong", &[]);
    let min_int_expected = (i32::MIN as i64) as u64;
    let ok = compare_int == Ok((-1i64) as u64)
        && compare_long == Ok(1)
        && sum_long == Ok(7000000000)
        && sum_int_wrap == Ok(min_int_expected)
        && signum_neg == Ok((-1i64) as u64)
        && signum_zero == Ok(0)
        && bit_count == Ok(16)
        && leading_zeros == Ok(63)
        && trailing_zeros == Ok(31)
        && highest_one == Ok(4294967296)
        && lowest_one == Ok(4);
    serial_println!(
        "  experimental apk-demo: Dalvik Integer/Long bits -- Integer.compare(5,9) {} (expect -1), Long.compare(7e9,3e9) {} (expect 1), Long.sum(3e9,4e9) {} (expect 7000000000), Integer.sum(MAX,1) {} (expect MIN_VALUE), Long.signum(-7e9) {} (expect -1), Integer.signum(0) {} (expect 0), Integer.bitCount(0x55555555) {} (expect 16), Long.numberOfLeadingZeros(1) {} (expect 63), Integer.numberOfTrailingZeros(MIN) {} (expect 31), Long.highestOneBit(5e9) {} (expect 4294967296), Long.lowestOneBit(12) {} (expect 4) -- {}",
        verdict(compare_int == Ok((-1i64) as u64)),
        verdict(compare_long == Ok(1)),
        verdict(sum_long == Ok(7000000000)),
        verdict(sum_int_wrap == Ok(min_int_expected)),
        verdict(signum_neg == Ok((-1i64) as u64)),
        verdict(signum_zero == Ok(0)),
        verdict(bit_count == Ok(16)),
        verdict(leading_zeros == Ok(63)),
        verdict(trailing_zeros == Ok(31)),
        verdict(highest_one == Ok(4294967296)),
        verdict(lowest_one == Ok(4)),
        verdict(ok)
    );
    ok
}

fn run_rotbits() -> bool {
    let mut vm = match Vm::new(ROTBITS_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_rotbits.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/RotBitsFlow;";
    let rot_left_int = vm.invoke_static(flow, b"rotLeftInt", &[]);
    let rot_left_int_mask = vm.invoke_static(flow, b"rotLeftIntMask", &[]);
    let rot_right_int = vm.invoke_static(flow, b"rotRightInt", &[]);
    let rot_left_long = vm.invoke_static(flow, b"rotLeftLong", &[]);
    let rot_right_long = vm.invoke_static(flow, b"rotRightLong", &[]);
    let reverse_int = vm.invoke_static(flow, b"reverseInt", &[]);
    let reverse_long = vm.invoke_static(flow, b"reverseLong", &[]);
    let reverse_bytes_int = vm.invoke_static(flow, b"reverseBytesInt", &[]);
    let reverse_bytes_long = vm.invoke_static(flow, b"reverseBytesLong", &[]);
    let min_int_expected = (i32::MIN as i64) as u64;
    let min_long_expected = (i64::MIN) as u64;
    let ok = rot_left_int == Ok(878082066)
        && rot_left_int_mask == Ok(min_int_expected)
        && rot_right_int == Ok(min_int_expected)
        && rot_left_long == Ok(4)
        && rot_right_long == Ok(81985529216486895)
        && reverse_int == Ok(510274632)
        && reverse_long == Ok(min_long_expected)
        && reverse_bytes_int == Ok(2018915346)
        && reverse_bytes_long == Ok(578437695752307201);
    serial_println!(
        "  experimental apk-demo: Dalvik Integer/Long rotations -- rotateLeft(0x12345678,8) {} (expect 878082066), rotateLeft(1,63) {} (expect MIN_VALUE), rotateRight(1,1) {} (expect MIN_VALUE), Long.rotateLeft(MIN,67) {} (expect 4), Long.rotateRight(0x123456789ABCDEF0,4) {} (expect 0x0123456789ABCDEF), Integer.reverse(0x12345678) {} (expect 510274632), Long.reverse(1) {} (expect MIN_VALUE), Integer.reverseBytes(0x12345678) {} (expect 2018915346), Long.reverseBytes(0x0102030405060708) {} (expect 0x0807060504030201) -- {}",
        verdict(rot_left_int == Ok(878082066)),
        verdict(rot_left_int_mask == Ok(min_int_expected)),
        verdict(rot_right_int == Ok(min_int_expected)),
        verdict(rot_left_long == Ok(4)),
        verdict(rot_right_long == Ok(81985529216486895)),
        verdict(reverse_int == Ok(510274632)),
        verdict(reverse_long == Ok(min_long_expected)),
        verdict(reverse_bytes_int == Ok(2018915346)),
        verdict(reverse_bytes_long == Ok(578437695752307201)),
        verdict(ok)
    );
    ok
}

fn run_boxedtext() -> bool {
    let mut vm = match Vm::new(BOXEDTEXT_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_boxedtext.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/BoxedTextFlow;";
    let value_of_int = vm.invoke_static(flow, b"valueOfInt", &[]);
    let value_of_radix = vm.invoke_static(flow, b"valueOfRadix", &[]);
    let value_of_bad = vm.invoke_static(flow, b"valueOfBad", &[]);
    let decode_hex = vm.invoke_static(flow, b"decodeHex", &[]);
    let decode_neg_hex = vm.invoke_static(flow, b"decodeNegHex", &[]);
    let decode_octal = vm.invoke_static(flow, b"decodeOctal", &[]);
    let parse_unsigned_int = vm.invoke_static(flow, b"parseUnsignedInt", &[]);
    let parse_unsigned_long = vm.invoke_static(flow, b"parseUnsignedLong", &[]);
    let parse_unsigned_neg = vm.invoke_static(flow, b"parseUnsignedNeg", &[]);
    let to_unsigned_string_int = vm.invoke_static(flow, b"toUnsignedStringInt", &[]);
    let to_unsigned_string_long = vm.invoke_static(flow, b"toUnsignedStringLong", &[]);
    let to_unsigned_long = vm.invoke_static(flow, b"toUnsignedLong", &[]);
    let minus_one = (-1i64) as u64;
    let ok = value_of_int == Ok(42)
        && value_of_radix == Ok(255)
        && value_of_bad == Ok(1)
        && decode_hex == Ok(31)
        && decode_neg_hex == Ok((-16i64) as u64)
        && decode_octal == Ok(63)
        && parse_unsigned_int == Ok(minus_one)
        && parse_unsigned_long == Ok(minus_one)
        && parse_unsigned_neg == Ok(1)
        && to_unsigned_string_int == Ok(1)
        && to_unsigned_string_long == Ok(1)
        && to_unsigned_long == Ok(4294967295);
    serial_println!(
        "  experimental apk-demo: Dalvik Integer/Long text -- valueOf int {} (expect 42), valueOf radix {} (expect 255), valueOf bad catch {} (expect 1), decode hex {} (expect 31), decode neg hex {} (expect -16), decode octal {} (expect 63), parseUnsignedInt MAX {} (expect -1), parseUnsignedLong MAX {} (expect -1), parseUnsignedInt -1 catch {} (expect 1), toUnsignedString int {} (expect 1), toUnsignedString long radix 16 {} (expect 1), toUnsignedLong {} (expect 4294967295) -- {}",
        verdict(value_of_int == Ok(42)),
        verdict(value_of_radix == Ok(255)),
        verdict(value_of_bad == Ok(1)),
        verdict(decode_hex == Ok(31)),
        verdict(decode_neg_hex == Ok((-16i64) as u64)),
        verdict(decode_octal == Ok(63)),
        verdict(parse_unsigned_int == Ok(minus_one)),
        verdict(parse_unsigned_long == Ok(minus_one)),
        verdict(parse_unsigned_neg == Ok(1)),
        verdict(to_unsigned_string_int == Ok(1)),
        verdict(to_unsigned_string_long == Ok(1)),
        verdict(to_unsigned_long == Ok(4294967295)),
        verdict(ok)
    );
    ok
}

fn run_mathfp() -> bool {
    let mut vm = match Vm::new(MATHFP_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_mathfp.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/MathFpFlow;";
    let abs_float = vm.invoke_static(flow, b"absFloat", &[]);
    let abs_double = vm.invoke_static(flow, b"absDouble", &[]);
    let min_float = vm.invoke_static(flow, b"minFloat", &[]);
    let max_float = vm.invoke_static(flow, b"maxFloat", &[]);
    let min_double = vm.invoke_static(flow, b"minDouble", &[]);
    let max_double = vm.invoke_static(flow, b"maxDouble", &[]);
    let signum_float = vm.invoke_static(flow, b"signumFloat", &[]);
    let signum_double = vm.invoke_static(flow, b"signumDouble", &[]);
    let copy_sign_float = vm.invoke_static(flow, b"copySignFloat", &[]);
    let copy_sign_double = vm.invoke_static(flow, b"copySignDouble", &[]);
    let min_float_nan = vm.invoke_static(flow, b"minFloatNaN", &[]);
    let min_double_nan = vm.invoke_static(flow, b"minDoubleNaN", &[]);
    let max_float_zero = vm.invoke_static(flow, b"maxFloatZero", &[]);
    let nan_cmp = (-1i64) as u64;
    let ok = abs_float == Ok(0)
        && abs_double == Ok(0)
        && min_float == Ok(0)
        && max_float == Ok(0)
        && min_double == Ok(0)
        && max_double == Ok(0)
        && signum_float == Ok(0)
        && signum_double == Ok(0)
        && copy_sign_float == Ok(0)
        && copy_sign_double == Ok(0)
        && min_float_nan == Ok(nan_cmp)
        && min_double_nan == Ok(nan_cmp)
        && max_float_zero == Ok(0);
    serial_println!(
        "  experimental apk-demo: Dalvik Math float/double -- abs(float) cmp {} (expect 0), abs(double) cmp {} (expect 0), min(float) cmp {} (expect 0), max(float) cmp {} (expect 0), min(double) cmp {} (expect 0), max(double) cmp {} (expect 0), signum(float) cmp {} (expect 0), signum(double) cmp {} (expect 0), copySign(float) cmp {} (expect 0), copySign(double) cmp {} (expect 0), min(float,NaN) NaN cmp {} (expect -1), min(double,NaN) NaN cmp {} (expect -1), max(-0.0f,+0.0f) bits {} (expect 0) -- {}",
        verdict(abs_float == Ok(0)),
        verdict(abs_double == Ok(0)),
        verdict(min_float == Ok(0)),
        verdict(max_float == Ok(0)),
        verdict(min_double == Ok(0)),
        verdict(max_double == Ok(0)),
        verdict(signum_float == Ok(0)),
        verdict(signum_double == Ok(0)),
        verdict(copy_sign_float == Ok(0)),
        verdict(copy_sign_double == Ok(0)),
        verdict(min_float_nan == Ok(nan_cmp)),
        verdict(min_double_nan == Ok(nan_cmp)),
        verdict(max_float_zero == Ok(0)),
        verdict(ok)
    );
    ok
}

fn run_mathround() -> bool {
    let mut vm = match Vm::new(MATHROUND_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_mathround.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/MathRoundFlow;";
    let floor_double = vm.invoke_static(flow, b"floorDouble", &[]);
    let floor_float = vm.invoke_static(flow, b"floorFloat", &[]);
    let ceil_double = vm.invoke_static(flow, b"ceilDouble", &[]);
    let ceil_float = vm.invoke_static(flow, b"ceilFloat", &[]);
    let ceil_neg_zero = vm.invoke_static(flow, b"ceilNegZero", &[]);
    let round_double = vm.invoke_static(flow, b"roundDouble", &[]);
    let round_double_neg = vm.invoke_static(flow, b"roundDoubleNeg", &[]);
    let round_double_nan = vm.invoke_static(flow, b"roundDoubleNaN", &[]);
    let round_float = vm.invoke_static(flow, b"roundFloat", &[]);
    let round_float_neg = vm.invoke_static(flow, b"roundFloatNeg", &[]);
    let ok = floor_double == Ok(0)
        && floor_float == Ok(0)
        && ceil_double == Ok(0)
        && ceil_float == Ok(0)
        && ceil_neg_zero == Ok(0x8000000000000000)
        && round_double == Ok(3)
        && round_double_neg == Ok((-2i64) as u64)
        && round_double_nan == Ok(0)
        && round_float == Ok(3)
        && round_float_neg == Ok(0);
    serial_println!(
        "  experimental apk-demo: Dalvik Math floor/ceil/round -- floor(-2.1) cmp {} (expect 0), floor(-2.5f) cmp {} (expect 0), ceil(-2.1) cmp {} (expect 0), ceil(2.1f) cmp {} (expect 0), ceil(-0.5) bits {} (expect 0x8000000000000000), round(2.5) {} (expect 3), round(-2.5) {} (expect -2), round(NaN) {} (expect 0), round(2.5f) {} (expect 3), round(-0.5f) {} (expect 0) -- {}",
        verdict(floor_double == Ok(0)),
        verdict(floor_float == Ok(0)),
        verdict(ceil_double == Ok(0)),
        verdict(ceil_float == Ok(0)),
        verdict(ceil_neg_zero == Ok(0x8000000000000000)),
        verdict(round_double == Ok(3)),
        verdict(round_double_neg == Ok((-2i64) as u64)),
        verdict(round_double_nan == Ok(0)),
        verdict(round_float == Ok(3)),
        verdict(round_float_neg == Ok(0)),
        verdict(ok)
    );
    ok
}

fn run_mathsqrt() -> bool {
    let mut vm = match Vm::new(MATHSQRT_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_mathsqrt.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/MathSqrtFlow;";
    let sqrt_double = vm.invoke_static(flow, b"sqrtDouble", &[]);
    let sqrt_float = vm.invoke_static(flow, b"sqrtFloat", &[]);
    let sqrt_neg = vm.invoke_static(flow, b"sqrtNeg", &[]);
    let sqrt_neg_zero = vm.invoke_static(flow, b"sqrtNegZero", &[]);
    let sqrt_inf = vm.invoke_static(flow, b"sqrtInf", &[]);
    let sqrt_float_neg = vm.invoke_static(flow, b"sqrtFloatNeg", &[]);
    let ok = sqrt_double == Ok(0)
        && sqrt_float == Ok(0)
        && sqrt_neg == Ok((-1i64) as u64)
        && sqrt_neg_zero == Ok(0x8000000000000000)
        && sqrt_inf == Ok(0)
        && sqrt_float_neg == Ok((-1i64) as u64);
    serial_println!(
        "  experimental apk-demo: Dalvik Math sqrt -- sqrt(2.0) cmp {} (expect 0), sqrt(9.0f) cmp {} (expect 0), sqrt(-1.0) cmpl {} (expect -1), sqrt(-0.0) bits {} (expect 0x8000000000000000), sqrt(Infinity) cmp {} (expect 0), sqrt(-4.0f) cmpl {} (expect -1) -- {}",
        verdict(sqrt_double == Ok(0)),
        verdict(sqrt_float == Ok(0)),
        verdict(sqrt_neg == Ok((-1i64) as u64)),
        verdict(sqrt_neg_zero == Ok(0x8000000000000000)),
        verdict(sqrt_inf == Ok(0)),
        verdict(sqrt_float_neg == Ok((-1i64) as u64)),
        verdict(ok)
    );
    ok
}

fn run_floatbits() -> bool {
    let mut vm = match Vm::new(FLOATBITS_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_floatbits.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/FloatBitsFlow;";
    let float_nan = vm.invoke_static(flow, b"floatNaN", &[]);
    let float_infinite = vm.invoke_static(flow, b"floatInfinite", &[]);
    let float_finite = vm.invoke_static(flow, b"floatFinite", &[]);
    let float_to_bits = vm.invoke_static(flow, b"floatToBits", &[]);
    let float_to_bits_canon = vm.invoke_static(flow, b"floatToBitsCanon", &[]);
    let float_raw_bits = vm.invoke_static(flow, b"floatRawBits", &[]);
    let int_to_float = vm.invoke_static(flow, b"intToFloat", &[]);
    let double_to_bits = vm.invoke_static(flow, b"doubleToBits", &[]);
    let double_to_bits_canon = vm.invoke_static(flow, b"doubleToBitsCanon", &[]);
    let double_raw_bits = vm.invoke_static(flow, b"doubleRawBits", &[]);
    let long_to_double = vm.invoke_static(flow, b"longToDouble", &[]);
    let double_nan = vm.invoke_static(flow, b"doubleNaN", &[]);
    let float_compare_zero = vm.invoke_static(flow, b"floatCompareZero", &[]);
    let double_compare_nan = vm.invoke_static(flow, b"doubleCompareNan", &[]);
    let double_compare_nan_nan = vm.invoke_static(flow, b"doubleCompareNanNan", &[]);
    let double_hash = vm.invoke_static(flow, b"doubleHash", &[]);
    let ok = float_nan == Ok(1)
        && float_infinite == Ok(1)
        && float_finite == Ok(0)
        && float_to_bits == Ok(0xFFFF_FFFF_C020_0000)
        && float_to_bits_canon == Ok(0x7FC0_0000)
        && float_raw_bits == Ok(0x7FA0_0000)
        && int_to_float == Ok(0)
        && double_to_bits == Ok(0xC004_0000_0000_0000)
        && double_to_bits_canon == Ok(0x7FF8_0000_0000_0000)
        && double_raw_bits == Ok(0x7FF0_0000_0000_0001)
        && long_to_double == Ok(0x4004_0000_0000_0000)
        && double_nan == Ok(1)
        && float_compare_zero == Ok(0xFFFF_FFFF_FFFF_FFFF)
        && double_compare_nan == Ok(1)
        && double_compare_nan_nan == Ok(0)
        && double_hash == Ok(0x4004_0000);
    serial_println!(
        "  experimental apk-demo: Dalvik Float/Double bits -- float NaN/inf/finite {}/{}/{}, floatToIntBits(-2.5f) {}, canonical NaN {}, raw NaN {}, intBitsToFloat cmp {}, doubleToLongBits(-2.5) {}, canonical NaN {}, raw NaN {}, longBitsToDouble {}, double NaN {}, compare(-0.0f, 0.0f) {}, compare(NaN, 1.0) {}, compare(NaN, NaN) {}, double hash {} -- {}",
        verdict(float_nan == Ok(1)),
        verdict(float_infinite == Ok(1)),
        verdict(float_finite == Ok(0)),
        verdict(float_to_bits == Ok(0xFFFF_FFFF_C020_0000)),
        verdict(float_to_bits_canon == Ok(0x7FC0_0000)),
        verdict(float_raw_bits == Ok(0x7FA0_0000)),
        verdict(int_to_float == Ok(0)),
        verdict(double_to_bits == Ok(0xC004_0000_0000_0000)),
        verdict(double_to_bits_canon == Ok(0x7FF8_0000_0000_0000)),
        verdict(double_raw_bits == Ok(0x7FF0_0000_0000_0001)),
        verdict(long_to_double == Ok(0x4004_0000_0000_0000)),
        verdict(double_nan == Ok(1)),
        verdict(float_compare_zero == Ok(0xFFFF_FFFF_FFFF_FFFF)),
        verdict(double_compare_nan == Ok(1)),
        verdict(double_compare_nan_nan == Ok(0)),
        verdict(double_hash == Ok(0x4004_0000)),
        verdict(ok)
    );
    ok
}

fn run_mathextact() -> bool {
    let mut vm = match Vm::new(MATHACT_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_mathexact.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/MathExactFlow;";
    let add_int = vm.invoke_static(flow, b"addInt", &[]);
    let sub_int = vm.invoke_static(flow, b"subInt", &[]);
    let mul_int = vm.invoke_static(flow, b"mulInt", &[]);
    let neg_int = vm.invoke_static(flow, b"negInt", &[]);
    let inc_int = vm.invoke_static(flow, b"incInt", &[]);
    let dec_int = vm.invoke_static(flow, b"decInt", &[]);
    let abs_int = vm.invoke_static(flow, b"absInt", &[]);
    let add_long = vm.invoke_static(flow, b"addLong", &[]);
    let sub_long = vm.invoke_static(flow, b"subLong", &[]);
    let mul_long = vm.invoke_static(flow, b"mulLong", &[]);
    let neg_long = vm.invoke_static(flow, b"negLong", &[]);
    let inc_long = vm.invoke_static(flow, b"incLong", &[]);
    let dec_long = vm.invoke_static(flow, b"decLong", &[]);
    let abs_long = vm.invoke_static(flow, b"absLong", &[]);
    let to_int = vm.invoke_static(flow, b"toInt", &[]);
    let add_int_overflow = vm.invoke_static(flow, b"addIntOverflow", &[]);
    let mul_long_overflow = vm.invoke_static(flow, b"mulLongOverflow", &[]);
    let to_int_overflow = vm.invoke_static(flow, b"toIntOverflow", &[]);
    let abs_int_overflow = vm.invoke_static(flow, b"absIntOverflow", &[]);
    let ok = add_int == Ok(2100000000)
        && sub_int == Ok((-150i64) as u64)
        && mul_int == Ok(200000000)
        && neg_int == Ok((-42i64) as u64)
        && inc_int == Ok((-4i64) as u64)
        && dec_int == Ok((-1i64) as u64)
        && abs_int == Ok(123)
        && add_long == Ok(7500000000)
        && sub_long == Ok((-2i64) as u64)
        && mul_long == Ok(1000000000000)
        && neg_long == Ok((-5i64) as u64)
        && inc_long == Ok(10)
        && dec_long == Ok((-3i64) as u64)
        && abs_long == Ok(99)
        && to_int == Ok(123456789)
        && add_int_overflow == Err(DalvikError::ArithmeticOverflow)
        && mul_long_overflow == Err(DalvikError::ArithmeticOverflow)
        && to_int_overflow == Err(DalvikError::ArithmeticOverflow)
        && abs_int_overflow == Err(DalvikError::ArithmeticOverflow);
    serial_println!(
        "  experimental apk-demo: Dalvik Math exact -- addInt {}, subInt {}, mulInt {}, negInt {}, incInt {}, decInt {}, absInt {}, addLong {}, subLong {}, mulLong {}, negLong {}, incLong {}, decLong {}, absLong {}, toInt {}, addIntOverflow {}, mulLongOverflow {}, toIntOverflow {}, absIntOverflow {} -- {}",
        verdict(add_int == Ok(2100000000)),
        verdict(sub_int == Ok((-150i64) as u64)),
        verdict(mul_int == Ok(200000000)),
        verdict(neg_int == Ok((-42i64) as u64)),
        verdict(inc_int == Ok((-4i64) as u64)),
        verdict(dec_int == Ok((-1i64) as u64)),
        verdict(abs_int == Ok(123)),
        verdict(add_long == Ok(7500000000)),
        verdict(sub_long == Ok((-2i64) as u64)),
        verdict(mul_long == Ok(1000000000000)),
        verdict(neg_long == Ok((-5i64) as u64)),
        verdict(inc_long == Ok(10)),
        verdict(dec_long == Ok((-3i64) as u64)),
        verdict(abs_long == Ok(99)),
        verdict(to_int == Ok(123456789)),
        verdict(add_int_overflow == Err(DalvikError::ArithmeticOverflow)),
        verdict(mul_long_overflow == Err(DalvikError::ArithmeticOverflow)),
        verdict(to_int_overflow == Err(DalvikError::ArithmeticOverflow)),
        verdict(abs_int_overflow == Err(DalvikError::ArithmeticOverflow)),
        verdict(ok)
    );
    ok
}

fn run_strregion() -> bool {
    let mut vm = match Vm::new(STRREGION_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_strregion.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StrRegionFlow;";
    let starts_offset_true = vm.invoke_static(flow, b"startsOffsetTrue", &[]);
    let starts_offset_false = vm.invoke_static(flow, b"startsOffsetFalse", &[]);
    let starts_neg_offset = vm.invoke_static(flow, b"startsNegOffset", &[]);
    let starts_past_end = vm.invoke_static(flow, b"startsPastEnd", &[]);
    let region_true = vm.invoke_static(flow, b"regionTrue", &[]);
    let region_false = vm.invoke_static(flow, b"regionFalse", &[]);
    let region_ignore_true = vm.invoke_static(flow, b"regionIgnoreTrue", &[]);
    let region_ignore_false = vm.invoke_static(flow, b"regionIgnoreFalse", &[]);
    let region_bounds = vm.invoke_static(flow, b"regionBounds", &[]);
    let equals_ignore_true = vm.invoke_static(flow, b"equalsIgnoreTrue", &[]);
    let equals_ignore_false = vm.invoke_static(flow, b"equalsIgnoreFalse", &[]);
    let equals_ignore_null = vm.invoke_static(flow, b"equalsIgnoreNull", &[]);
    let ok = starts_offset_true == Ok(1)
        && starts_offset_false == Ok(0)
        && starts_neg_offset == Ok(0)
        && starts_past_end == Ok(0)
        && region_true == Ok(1)
        && region_false == Ok(0)
        && region_ignore_true == Ok(1)
        && region_ignore_false == Ok(0)
        && region_bounds == Ok(0)
        && equals_ignore_true == Ok(1)
        && equals_ignore_false == Ok(0)
        && equals_ignore_null == Ok(0);
    serial_println!(
        "  experimental apk-demo: Dalvik String region -- startsOffsetTrue {}, startsOffsetFalse {}, startsNegOffset {}, startsPastEnd {}, regionTrue {}, regionFalse {}, regionIgnoreTrue {}, regionIgnoreFalse {}, regionBounds {}, equalsIgnoreTrue {}, equalsIgnoreFalse {}, equalsIgnoreNull {} -- {}",
        verdict(starts_offset_true == Ok(1)),
        verdict(starts_offset_false == Ok(0)),
        verdict(starts_neg_offset == Ok(0)),
        verdict(starts_past_end == Ok(0)),
        verdict(region_true == Ok(1)),
        verdict(region_false == Ok(0)),
        verdict(region_ignore_true == Ok(1)),
        verdict(region_ignore_false == Ok(0)),
        verdict(region_bounds == Ok(0)),
        verdict(equals_ignore_true == Ok(1)),
        verdict(equals_ignore_false == Ok(0)),
        verdict(equals_ignore_null == Ok(0)),
        verdict(ok)
    );
    ok
}

fn run_strchars() -> bool {
    let mut vm = match Vm::new(STRCHARS_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_strchars.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/StrCharsFlow;";
    let value_of_range = vm.invoke_static(flow, b"valueOfRange", &[]);
    let copy_value_of_all = vm.invoke_static(flow, b"copyValueOfAll", &[]);
    let copy_value_of_range = vm.invoke_static(flow, b"copyValueOfRange", &[]);
    let ctor_range = vm.invoke_static(flow, b"ctorRange", &[]);
    let value_of_null = vm.invoke_static(flow, b"valueOfNull", &[]);
    let value_of_bounds = vm.invoke_static(flow, b"valueOfBounds", &[]);
    let value_of_negative = vm.invoke_static(flow, b"valueOfNegative", &[]);
    let ctor_bounds = vm.invoke_static(flow, b"ctorBounds", &[]);
    let ok = value_of_range == Ok(1)
        && copy_value_of_all == Ok(1)
        && copy_value_of_range == Ok(1)
        && ctor_range == Ok(1)
        && value_of_null == Ok(1)
        && value_of_bounds == Ok(1)
        && value_of_negative == Ok(1)
        && ctor_bounds == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik String char arrays -- valueOfRange {}, copyValueOfAll {}, copyValueOfRange {}, ctorRange {}, valueOfNull catch {}, valueOfBounds catch {}, valueOfNegative catch {}, ctorBounds catch {} -- {}",
        verdict(value_of_range == Ok(1)),
        verdict(copy_value_of_all == Ok(1)),
        verdict(copy_value_of_range == Ok(1)),
        verdict(ctor_range == Ok(1)),
        verdict(value_of_null == Ok(1)),
        verdict(value_of_bounds == Ok(1)),
        verdict(value_of_negative == Ok(1)),
        verdict(ctor_bounds == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_boxedfloat() -> bool {
    let mut vm = match Vm::new(BOXEDFLOAT_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_boxedfloat.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/BoxedFloatFlow;";
    let float_round_trip = vm.invoke_static(flow, b"floatRoundTrip", &[]);
    let float_text = vm.invoke_static(flow, b"floatText", &[]);
    let float_text_zero = vm.invoke_static(flow, b"floatTextZero", &[]);
    let float_text_neg_zero = vm.invoke_static(flow, b"floatTextNegZero", &[]);
    let float_text_sci = vm.invoke_static(flow, b"floatTextSci", &[]);
    let double_text_plain = vm.invoke_static(flow, b"doubleTextPlain", &[]);
    let double_text_small = vm.invoke_static(flow, b"doubleTextSmall", &[]);
    let double_text_nan = vm.invoke_static(flow, b"doubleTextNaN", &[]);
    let double_text_inf = vm.invoke_static(flow, b"doubleTextInf", &[]);
    let float_ctor_number = vm.invoke_static(flow, b"floatCtorNumber", &[]);
    let float_nan_equals = vm.invoke_static(flow, b"floatNanEquals", &[]);
    let float_zero_not_equals = vm.invoke_static(flow, b"floatZeroNotEquals", &[]);
    let float_hash = vm.invoke_static(flow, b"floatHash", &[]);
    let float_compare = vm.invoke_static(flow, b"floatCompare", &[]);
    let float_int_value = vm.invoke_static(flow, b"floatIntValue", &[]);
    let double_round_trip = vm.invoke_static(flow, b"doubleRoundTrip", &[]);
    let double_hash = vm.invoke_static(flow, b"doubleHash", &[]);
    let double_int_value = vm.invoke_static(flow, b"doubleIntValue", &[]);
    let double_ctor = vm.invoke_static(flow, b"doubleCtor", &[]);
    let ok = float_round_trip == Ok(0x3FC00000)
        && float_text == Ok(1)
        && float_text_zero == Ok(1)
        && float_text_neg_zero == Ok(1)
        && float_text_sci == Ok(1)
        && double_text_plain == Ok(1)
        && double_text_small == Ok(1)
        && double_text_nan == Ok(1)
        && double_text_inf == Ok(1)
        && float_ctor_number == Ok(0x40200000)
        && float_nan_equals == Ok(1)
        && float_zero_not_equals == Ok(0)
        && float_hash == Ok(0x3FC00000)
        && float_compare == Ok((-1i64) as u64)
        && float_int_value == Ok((-2i64) as u64)
        && double_round_trip == Ok(0x4004000000000000)
        && double_hash == Ok(0x40040000)
        && double_int_value == Ok(123)
        && double_ctor == Ok(0x4004000000000000);
    serial_println!(
        "  experimental apk-demo: Dalvik boxed Float/Double -- floatRoundTrip {}, floatText {}, floatTextZero {}, floatTextNegZero {}, floatTextSci {}, doubleTextPlain {}, doubleTextSmall {}, doubleTextNaN {}, doubleTextInf {}, floatCtorNumber {}, floatNanEquals {}, floatZeroNotEquals {}, floatHash {}, floatCompare {}, floatIntValue {}, doubleRoundTrip {}, doubleHash {}, doubleIntValue {}, doubleCtor {} -- {}",
        verdict(float_round_trip == Ok(0x3FC00000)),
        verdict(float_text == Ok(1)),
        verdict(float_text_zero == Ok(1)),
        verdict(float_text_neg_zero == Ok(1)),
        verdict(float_text_sci == Ok(1)),
        verdict(double_text_plain == Ok(1)),
        verdict(double_text_small == Ok(1)),
        verdict(double_text_nan == Ok(1)),
        verdict(double_text_inf == Ok(1)),
        verdict(float_ctor_number == Ok(0x40200000)),
        verdict(float_nan_equals == Ok(1)),
        verdict(float_zero_not_equals == Ok(0)),
        verdict(float_hash == Ok(0x3FC00000)),
        verdict(float_compare == Ok((-1i64) as u64)),
        verdict(float_int_value == Ok((-2i64) as u64)),
        verdict(double_round_trip == Ok(0x4004000000000000)),
        verdict(double_hash == Ok(0x40040000)),
        verdict(double_int_value == Ok(123)),
        verdict(double_ctor == Ok(0x4004000000000000)),
        verdict(ok)
    );
    ok
}

fn run_floatconst() -> bool {
    let mut vm = match Vm::new(FLOATCONST_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_floatconst.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/FloatConstFlow;";
    let float_nan_field = vm.invoke_static(flow, b"floatNaNField", &[]);
    let float_pos_inf_field = vm.invoke_static(flow, b"floatPosInfField", &[]);
    let float_max_field = vm.invoke_static(flow, b"floatMaxField", &[]);
    let float_min_field = vm.invoke_static(flow, b"floatMinField", &[]);
    let float_min_normal_field = vm.invoke_static(flow, b"floatMinNormalField", &[]);
    let float_max_exp = vm.invoke_static(flow, b"floatMaxExp", &[]);
    let float_min_exp = vm.invoke_static(flow, b"floatMinExp", &[]);
    let double_max_field = vm.invoke_static(flow, b"doubleMaxField", &[]);
    let double_min_field = vm.invoke_static(flow, b"doubleMinField", &[]);
    let double_min_normal_field = vm.invoke_static(flow, b"doubleMinNormalField", &[]);
    let double_neg_inf_field = vm.invoke_static(flow, b"doubleNegInfField", &[]);
    let double_nan_field = vm.invoke_static(flow, b"doubleNaNField", &[]);
    let int_max_field = vm.invoke_static(flow, b"intMaxField", &[]);
    let long_min_field = vm.invoke_static(flow, b"longMinField", &[]);
    let parse_float_plain = vm.invoke_static(flow, b"parseFloatPlain", &[]);
    let parse_float_suffix = vm.invoke_static(flow, b"parseFloatSuffix", &[]);
    let parse_float_trim = vm.invoke_static(flow, b"parseFloatTrim", &[]);
    let parse_float_nan = vm.invoke_static(flow, b"parseFloatNaN", &[]);
    let parse_float_neg_inf = vm.invoke_static(flow, b"parseFloatNegInf", &[]);
    let parse_float_bad = vm.invoke_static(flow, b"parseFloatBad", &[]);
    let parse_double_plain = vm.invoke_static(flow, b"parseDoublePlain", &[]);
    let parse_double_exp = vm.invoke_static(flow, b"parseDoubleExp", &[]);
    let parse_double_suffix = vm.invoke_static(flow, b"parseDoubleSuffix", &[]);
    let parse_double_bad = vm.invoke_static(flow, b"parseDoubleBad", &[]);
    let boxed_parse_float = vm.invoke_static(flow, b"boxedParseFloat", &[]);
    let ok = float_nan_field == Ok(0x7FC00000)
        && float_pos_inf_field == Ok(0x7F800000)
        && float_max_field == Ok(0x7F7FFFFF)
        && float_min_field == Ok(1)
        && float_min_normal_field == Ok(0x00800000)
        && float_max_exp == Ok(127)
        && float_min_exp == Ok((-126i64) as u64)
        && double_max_field == Ok(0x7FEFFFFFFFFFFFFF)
        && double_min_field == Ok(1)
        && double_min_normal_field == Ok(0x0010000000000000)
        && double_neg_inf_field == Ok(0xFFF0000000000000)
        && double_nan_field == Ok(0x7FF8000000000000)
        && int_max_field == Ok(2147483647)
        && long_min_field == Ok(0x8000000000000000)
        && parse_float_plain == Ok(0x40200000)
        && parse_float_suffix == Ok(0xFFFF_FFFF_BFC0_0000)
        && parse_float_trim == Ok(0x40500000)
        && parse_float_nan == Ok(0x7FC00000)
        && parse_float_neg_inf == Ok(0xFFFF_FFFF_FF80_0000)
        && parse_float_bad == Err(DalvikError::NumberFormat)
        && parse_double_plain == Ok(0x405EE00000000000)
        && parse_double_exp == Ok(0x3F1A36E2EB1C432D)
        && parse_double_suffix == Ok(0x4004000000000000)
        && parse_double_bad == Err(DalvikError::NumberFormat)
        && boxed_parse_float == Ok(0x3FC00000);
    serial_println!(
        "  experimental apk-demo: Dalvik Float/Double constants -- floatNaNField {}, floatPosInfField {}, floatMaxField {}, floatMinField {}, floatMinNormalField {}, floatMaxExp {}, floatMinExp {}, doubleMaxField {}, doubleMinField {}, doubleMinNormalField {}, doubleNegInfField {}, doubleNaNField {}, intMaxField {}, longMinField {}, parseFloatPlain {}, parseFloatSuffix {}, parseFloatTrim {}, parseFloatNaN {}, parseFloatNegInf {}, parseFloatBad {}, parseDoublePlain {}, parseDoubleExp {}, parseDoubleSuffix {}, parseDoubleBad {}, boxedParseFloat {} -- {}",
        verdict(float_nan_field == Ok(0x7FC00000)),
        verdict(float_pos_inf_field == Ok(0x7F800000)),
        verdict(float_max_field == Ok(0x7F7FFFFF)),
        verdict(float_min_field == Ok(1)),
        verdict(float_min_normal_field == Ok(0x00800000)),
        verdict(float_max_exp == Ok(127)),
        verdict(float_min_exp == Ok((-126i64) as u64)),
        verdict(double_max_field == Ok(0x7FEFFFFFFFFFFFFF)),
        verdict(double_min_field == Ok(1)),
        verdict(double_min_normal_field == Ok(0x0010000000000000)),
        verdict(double_neg_inf_field == Ok(0xFFF0000000000000)),
        verdict(double_nan_field == Ok(0x7FF8000000000000)),
        verdict(int_max_field == Ok(2147483647)),
        verdict(long_min_field == Ok(0x8000000000000000)),
        verdict(parse_float_plain == Ok(0x40200000)),
        verdict(parse_float_suffix == Ok(0xFFFF_FFFF_BFC0_0000)),
        verdict(parse_float_trim == Ok(0x40500000)),
        verdict(parse_float_nan == Ok(0x7FC00000)),
        verdict(parse_float_neg_inf == Ok(0xFFFF_FFFF_FF80_0000)),
        verdict(parse_float_bad == Err(DalvikError::NumberFormat)),
        verdict(parse_double_plain == Ok(0x405EE00000000000)),
        verdict(parse_double_exp == Ok(0x3F1A36E2EB1C432D)),
        verdict(parse_double_suffix == Ok(0x4004000000000000)),
        verdict(parse_double_bad == Err(DalvikError::NumberFormat)),
        verdict(boxed_parse_float == Ok(0x3FC00000)),
        verdict(ok)
    );
    ok
}

fn run_integer() -> bool {
    let mut vm = match Vm::new(INTEGER_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_integer.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/IntegerFlow;";
    let parse = vm.invoke_static(flow, b"parseTest", &[]);
    let parse_neg = vm.invoke_static(flow, b"parseNegTest", &[]);
    let to_string = vm.invoke_static(flow, b"toStringTest", &[]);
    let bad = vm.invoke_static(flow, b"badParse", &[]);
    let overflow = vm.invoke_static(flow, b"overflowParse", &[]);
    let ok = parse == Ok(123)
        && parse_neg == Ok((-42i64) as u64)
        && to_string == Ok(1)
        && bad == Ok(1)
        && overflow == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik Integer bridge -- parseInt 123 {} (expect 123), parseInt -42 {} (expect -42), toString -42 equals {} (expect 1), parse bad text catch {} (expect 1), parse overflow catch {} (expect 1) -- {}",
        verdict(parse == Ok(123)),
        verdict(parse_neg == Ok((-42i64) as u64)),
        verdict(to_string == Ok(1)),
        verdict(bad == Ok(1)),
        verdict(overflow == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_builder() -> bool {
    let mut vm = match Vm::new(BUILDER_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_builder.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/BuilderFlow;";
    let build = vm.invoke_static(flow, b"buildTest", &[]);
    let append_char = vm.invoke_static(flow, b"appendCharTest", &[]);
    let length = vm.invoke_static(flow, b"lengthTest", &[]);
    let type_test = vm.invoke_static(flow, b"typeTest", &[]);
    let ok = build == Ok(1)
        && append_char == Ok(233)
        && length == Ok(3)
        && type_test == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik StringBuilder -- append text+int+toString {} (expect 1), append char+charAt {} (expect 233), length {} (expect 3), instanceof CharSequence {} (expect 1) -- {}",
        verdict(build == Ok(1)),
        verdict(append_char == Ok(233)),
        verdict(length == Ok(3)),
        verdict(type_test == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_stringops() -> bool {
    let mut vm = match Vm::new(STRINGOPS_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_stringops.dex: {:?}", error);
            return false;
        }
    };
    let ops = b"Lnyrqis/apk/StringOps;";
    let char_at = vm.invoke_static(ops, b"charAtTest", &[]);
    let hash = vm.invoke_static(ops, b"hashTest", &[]);
    let same = vm.invoke_static(ops, b"equalsSame", &[]);
    let other = vm.invoke_static(ops, b"equalsOther", &[]);
    let null_equals = vm.invoke_static(ops, b"equalsNull", &[]);
    let char_bad = vm.invoke_static(ops, b"charAtBad", &[]);
    let substring = vm.invoke_static(ops, b"substringTest", &[]);
    let substring_open = vm.invoke_static(ops, b"substringOpenTest", &[]);
    let concat = vm.invoke_static(ops, b"concatTest", &[]);
    let substring_bad = vm.invoke_static(ops, b"substringBad", &[]);
    let ok = char_at == Ok(233)
        && hash == Ok(64578)
        && same == Ok(1)
        && other == Ok(0)
        && null_equals == Ok(0)
        && char_bad == Ok(1)
        && substring == Ok(1)
        && substring_open == Ok(1)
        && concat == Ok(1)
        && substring_bad == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik String bridge -- charAt non-ASCII {} (expect 233), hashCode {} (expect 64578), equals same {} (expect 1), equals other {} (expect 0), equals null {} (expect 0), charAt out of range catch {} (expect 1), substring range {} (expect 1), substring open end {} (expect 1), concat {} (expect 1), substring bad range catch {} (expect 1) -- {}",
        verdict(char_at == Ok(233)),
        verdict(hash == Ok(64578)),
        verdict(same == Ok(1)),
        verdict(other == Ok(0)),
        verdict(null_equals == Ok(0)),
        verdict(char_bad == Ok(1)),
        verdict(substring == Ok(1)),
        verdict(substring_open == Ok(1)),
        verdict(concat == Ok(1)),
        verdict(substring_bad == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_monitor() -> bool {
    let mut vm = match Vm::new(MONITOR_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_monitor.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/MonitorFlow;";
    let ok_result = vm.invoke_static(flow, b"monitorOk", &[]);
    let reentrant = vm.invoke_static(flow, b"monitorReentrant", &[]);
    let unlocked = vm.invoke_static(flow, b"monitorUnlocked", &[]);
    let partial = vm.invoke_static(flow, b"monitorPartialExit", &[]);
    let null_enter = vm.invoke_static(flow, b"monitorNullEnter", &[]);
    let null_exit = vm.invoke_static(flow, b"monitorNullExit", &[]);
    let ok = ok_result == Ok(1)
        && reentrant == Ok(2)
        && unlocked == Ok(1)
        && partial == Ok(1)
        && null_enter == Ok(1)
        && null_exit == Ok(1);
    serial_println!(
        "  experimental apk-demo: Dalvik monitors -- enter/exit {} (expect 1), reentrant {} (expect 2), exit without enter {} (expect 1), extra exit after two enters {} (expect 1), null enter {} (expect 1), null exit {} (expect 1) -- {}",
        verdict(ok_result == Ok(1)),
        verdict(reentrant == Ok(2)),
        verdict(unlocked == Ok(1)),
        verdict(partial == Ok(1)),
        verdict(null_enter == Ok(1)),
        verdict(null_exit == Ok(1)),
        verdict(ok)
    );
    ok
}

fn run_moveexc() -> bool {
    let mut vm = match Vm::new(MOVEEXC_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_moveexc.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/MoveFlow;";
    let thrown_move = vm.invoke_static(flow, b"thrownMove", &[]);
    let thrown_instance = vm.invoke_static(flow, b"thrownInstance", &[]);
    let runtime_move = vm.invoke_static(flow, b"runtimeMove", &[]);
    let bad_move = vm.invoke_static(flow, b"badMove", &[]);
    let ok = thrown_move == Ok(21)
        && thrown_instance == Ok(1)
        && runtime_move == Ok(1)
        && bad_move == Err(DalvikError::BadCode);
    serial_println!(
        "  experimental apk-demo: Dalvik move-exception -- thrown object moved and virtual tag {} (expect 21), thrown object instanceof AppException {} (expect 1), runtime fault moved and instanceof ArithmeticException {} (expect 1), move-exception with no exception {} (expect BadCode) -- {}",
        verdict(thrown_move == Ok(21)),
        verdict(thrown_instance == Ok(1)),
        verdict(runtime_move == Ok(1)),
        verdict(bad_move == Err(DalvikError::BadCode)),
        verdict(ok)
    );
    ok
}

fn run_cov() -> bool {
    let mut vm = match Vm::new(COV_DEX) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load classes_cov.dex: {:?}", error);
            return false;
        }
    };
    let flow = b"Lnyrqis/apk/CovFlow;";
    let store = vm.invoke_static(flow, b"covStore", &[]);
    let store_ok = vm.invoke_static(flow, b"covStoreOk", &[]);
    let types = vm.invoke_static(flow, b"covType", &[]);
    let cast_bad = vm.invoke_static(flow, b"covCastBad", &[]);
    let ok = store == Ok(11)
        && store_ok == Ok(5)
        && types == Ok(4)
        && cast_bad == Ok(12);
    serial_println!(
        "  experimental apk-demo: Dalvik array covariance -- Dog[] cast Animal[] storing Cat {} (expect 11), storing Dog {} (expect 5), covariance instanceof sum {} (expect 4), Dog[] cast Cat[] {} (expect 12) -- {}",
        verdict(store == Ok(11)),
        verdict(store_ok == Ok(5)),
        verdict(types == Ok(4)),
        verdict(cast_bad == Ok(12)),
        verdict(ok)
    );
    ok
}

fn run_launch() -> bool {
    let launch = match Archive::new(LAUNCH_APK) {
        Ok(archive) => archive,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to open launch.apk: {:?}", error);
            return false;
        }
    };
    let manifest_bytes = match launch.extract(b"AndroidManifest.xml") {
        Ok(bytes) => bytes,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to extract launch manifest: {:?}", error);
            return false;
        }
    };
    let manifest = match apk::parse_manifest(&manifest_bytes) {
        Ok(manifest) => manifest,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to parse launch manifest: {:?}", error);
            return false;
        }
    };
    let package_ok = manifest.element == b"manifest" && manifest.package == b"dev.nyrqis.hello";
    let activity = manifest.launchable_activity();
    let activity_ok =
        activity.as_deref() == Some(b"dev.nyrqis.hello.MainActivity".as_slice());
    let hello_manifest = match Archive::new(APK).and_then(|a| a.extract(b"AndroidManifest.xml")) {
        Ok(bytes) => bytes,
        Err(_) => return false,
    };
    let hello_no_launcher = matches!(apk::parse_manifest(&hello_manifest), Ok(m) if m.launchable_activity().is_none());
    let broken_category = match find_bytes(&manifest_bytes, b"android.intent.category.LAUNCHER") {
        Some(at) => {
            let mut file = manifest_bytes.clone();
            file[at] = b'X';
            matches!(apk::parse_manifest(&file), Ok(m) if m.launchable_activity().is_none())
        }
        None => false,
    };
    let truncated_xml = apk::parse_manifest(
        manifest_bytes
            .get(..manifest_bytes.len().saturating_sub(12))
            .unwrap_or(&[]),
    )
    .err()
        == Some(ApkError::BadManifest);
    let dex_bytes = match launch.extract(b"classes.dex") {
        Ok(bytes) => bytes,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to extract launch classes.dex: {:?}", error);
            return false;
        }
    };
    let mut vm = match Vm::new(&dex_bytes) {
        Ok(value) => value,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED to load launch DEX: {:?}", error);
            return false;
        }
    };
    let descriptor = apk::class_descriptor(b"dev.nyrqis.hello.MainActivity");
    let object = match vm.new_instance(&descriptor) {
        Ok(object) => object,
        Err(error) => {
            serial_println!("  experimental apk-demo: FAILED new_instance MainActivity: {:?}", error);
            return false;
        }
    };
    let ctor = vm.invoke_instance(object, b"<init>", &[]);
    let created = vm.invoke_instance(object, b"onCreate", &[]);
    let hello_dex = match Archive::new(APK).and_then(|a| a.extract(b"classes.dex")) {
        Ok(bytes) => bytes,
        Err(_) => return false,
    };
    let mut hello_vm = match Vm::new(&hello_dex) {
        Ok(value) => value,
        Err(_) => return false,
    };
    let missing_activity = matches!(
        hello_vm.new_instance(&descriptor),
        Err(DalvikError::ClassNotFound(_))
    );
    let ok = package_ok
        && activity_ok
        && ctor == Ok(0)
        && created == Ok(77)
        && hello_no_launcher
        && broken_category
        && truncated_xml
        && missing_activity;
    serial_println!(
        "  experimental apk-demo: Dalvik launch -- manifest tree package {} (expect dev.nyrqis.hello), launchable activity {} (expect dev.nyrqis.hello.MainActivity), <init> {} (expect 0), onCreate {} (expect 77), manifest without launcher {} (expect none), broken LAUNCHER category {} (expect none), truncated element tree {} (expect BadManifest), activity absent from other DEX {} (expect ClassNotFound) -- {}",
        verdict(package_ok),
        verdict(activity_ok),
        verdict(ctor == Ok(0)),
        verdict(created == Ok(77)),
        verdict(hello_no_launcher),
        verdict(broken_category),
        verdict(truncated_xml),
        verdict(missing_activity),
        verdict(ok)
    );
    ok
}

pub fn run() -> bool {
    let container_ok = run_container();
    let inflate_ok = run_inflate_vectors();
    let dalvik_ok = run_dalvik_from_apk();
    let arrays_ok = run_arrays();
    let flow_ok = run_flow();
    let throw_ok = run_throw();
    let super_ok = run_super();
    let interface_ok = run_interface();
    let type_ok = run_type();
    let cov_ok = run_cov();
    let moveexc_ok = run_moveexc();
    let monitor_ok = run_monitor();
    let stringops_ok = run_stringops();
    let builder_ok = run_builder();
    let builder2_ok = run_builder2();
    let builder3_ok = run_builder3();
    let builder4_ok = run_builder4();
    let builder5_ok = run_builder5();
    let builder6_ok = run_builder6();
    let builder7_ok = run_builder7();
    let builder8_ok = run_builder8();
    let builder9_ok = run_builder9();
    let stringindent_ok = run_stringindent();
    let stripindent_ok = run_stripindent();
    let stringformat_ok = run_stringformat();
    let character_ok = run_character();
    let character2_ok = run_character2();
    let character3_ok = run_character3();
    let regex_ok = run_regex();
    let regex2_ok = run_regex2();
    let regex3_ok = run_regex3();
    let regex4_ok = run_regex4();
    let regex5_ok = run_regex5();
    let formatlocale_ok = run_formatlocale();
    let character4_ok = run_character4();
    let character5_ok = run_character5();
    let character6_ok = run_character6();
    let character7_ok = run_character7();
    let character8_ok = run_character8();
    let intstream_ok = run_intstream();
    let streampipe_ok = run_streampipeline();
    let streamsort_ok = run_streamsort();
    let streamcollect_ok = run_streamcollect();
    let streamterminal_ok = run_streamterminal();
    let optional_ok = run_optional();
    let streamfactory_ok = run_streamfactory();
    let builder10_ok = run_builder10();
    let stringcodepoints_ok = run_stringcodepoints();
    let mathedge_ok = run_mathedge();
    let charsetobj_ok = run_charsetobj();
    let strlocale_ok = run_strlocale();
    let strcharset_ok = run_strcharset();
    let strcase_ok = run_strcase();
    let strjoin_ok = run_strjoin();
    let strlines_ok = run_strlines();
    let strstrip_ok = run_strstrip();
    let strvalueof_ok = run_strvalueof();
    let integer_ok = run_integer();
    let long_ok = run_long();
    let intradix_ok = run_intradix();
    let longradix_ok = run_longradix();
    let boxed_ok = run_boxed();
    let strbytes_ok = run_strbytes();
    let boolean_ok = run_boolean();
    let log_ok = run_log();
    let math_ok = run_math();
    let mathops_ok = run_mathops();
    let boxedbits_ok = run_boxedbits();
    let rotbits_ok = run_rotbits();
    let boxedtext_ok = run_boxedtext();
    let mathfp_ok = run_mathfp();
    let mathround_ok = run_mathround();
    let mathsqrt_ok = run_mathsqrt();
    let floatbits_ok = run_floatbits();
    let mathexact_ok = run_mathextact();
    let mathsoft_ok = run_mathsoft();
    let strregion_ok = run_strregion();
    let strchars_ok = run_strchars();
    let strbytes2_ok = run_strbytes2();
    let boxedfloat_ok = run_boxedfloat();
    let floatconst_ok = run_floatconst();
    let system_ok = run_system();
    let strsearch_ok = run_strsearch();
    let strconv_ok = run_strconv();
    let strfind_ok = run_strfind();
    let launch_ok = run_launch();
    let third_party_ok = run_third_party_dex();
    let refusals_ok = run_container_refusals();
    let manifest_refusals_ok = run_manifest_refusals();
    let ok = container_ok
        && inflate_ok
        && dalvik_ok
        && arrays_ok
        && flow_ok
        && throw_ok
        && super_ok
        && interface_ok
        && type_ok
        && cov_ok
        && moveexc_ok
        && monitor_ok
        && stringops_ok
        && builder_ok
        && builder2_ok
        && builder3_ok
        && builder4_ok
        && builder5_ok
        && builder6_ok
        && builder7_ok
        && builder8_ok
        && builder9_ok
        && stringindent_ok
        && stripindent_ok
        && builder10_ok
        && stringcodepoints_ok
        && mathedge_ok
        && charsetobj_ok
        && strlocale_ok
        && strcharset_ok
        && strcase_ok
        && strjoin_ok
        && strlines_ok
        && strstrip_ok
        && strvalueof_ok
        && integer_ok
        && long_ok
        && intradix_ok
        && longradix_ok
        && boxed_ok
        && strbytes_ok
        && boolean_ok
        && log_ok
        && math_ok
        && mathops_ok
        && boxedbits_ok
        && rotbits_ok
        && boxedtext_ok
        && mathfp_ok
        && mathround_ok
        && mathsqrt_ok
        && floatbits_ok
        && mathexact_ok
        && mathsoft_ok
        && strregion_ok
        && strchars_ok
        && strbytes2_ok
        && boxedfloat_ok
        && floatconst_ok
        && system_ok
        && strsearch_ok
        && strconv_ok
        && strfind_ok
        && stringformat_ok
        && character_ok
        && character2_ok
        && character3_ok
        && regex_ok
        && regex2_ok
        && regex3_ok
        && regex4_ok
        && regex5_ok
        && formatlocale_ok
        && character4_ok
        && character5_ok
        && character6_ok
        && character7_ok
        && character8_ok
        && intstream_ok
        && streampipe_ok
        && streamsort_ok
        && streamcollect_ok
        && streamterminal_ok
        && optional_ok
        && streamfactory_ok
        && launch_ok
        && third_party_ok
        && refusals_ok
        && manifest_refusals_ok;
    serial_println!(
        "  experimental apk-demo self-test: archive entries+CRC {}, DEFLATE vectors {}, DEX from APK executed {}, Dalvik arrays {}, Dalvik flow {}, Dalvik throw {}, Dalvik invoke-super {}, Dalvik interfaces {}, Dalvik type checks {}, Dalvik array covariance {}, Dalvik move-exception {}, Dalvik monitors {}, Dalvik String bridge {}, Dalvik StringBuilder {}, Dalvik StringBuilder methods {}, Dalvik StringBuilder mutators {}, Dalvik StringBuilder text overloads {}, Dalvik StringBuilder constructors {}, Dalvik StringBuilder insert overloads {}, Dalvik StringBuilder search {}, Dalvik StringBuilder range {}, Dalvik StringBuilder append range {}, Dalvik String charset {}, Dalvik Charset objects {}, Dalvik String case {}, Dalvik String locale case {}, Dalvik String join {}, Dalvik String lines {}, Dalvik String strip {}, Dalvik String valueOf {}, Dalvik Integer {}, Dalvik Long {}, Dalvik Integer radix {}, Dalvik Long radix {}, Dalvik boxed wrappers {}, Dalvik String bytes {}, Dalvik Boolean {}, Dalvik Log {}, Dalvik Math {}, Dalvik Math ops {}, Dalvik Integer/Long bits {}, Dalvik Integer/Long rotations {}, Dalvik Integer/Long text {}, Dalvik Math float/double {}, Dalvik Math floor/ceil/round {}, Dalvik Math sqrt {}, Dalvik Float/Double bits {}, Dalvik Math exact {}, Dalvik Math transcendentals {}, Dalvik Math edge {}, Dalvik String indent {}, Dalvik String stripIndent {}, Dalvik StringBuilder capacity {}, Dalvik String code points {}, Dalvik String region {}, Dalvik String char arrays {}, Dalvik String byte ranges {}, Dalvik boxed Float/Double {}, Dalvik Float/Double constants {}, Dalvik arraycopy {}, Dalvik String search {}, Dalvik String conversion {}, Dalvik String find {}, Dalvik String format {}, Dalvik Character {}, Dalvik Character extras {}, Dalvik Character alphabetic {}, Dalvik String regex {}, Dalvik String regex lookaround {}, Dalvik String regex flags {}, Dalvik String regex unicode case {}, Dalvik String regex unicode class {}, Dalvik String format locale {}, Dalvik Character direction {}, Dalvik Character identifiers {}, Dalvik Character code points {}, Dalvik Character names {}, Dalvik Character char arrays {}, Dalvik String/Builder IntStream {}, Dalvik Stream pipeline {}, Dalvik Stream sort/distinct {}, Dalvik Stream flatMap/collect {}, Dalvik Stream terminal/Optional {}, Dalvik Optional {}, Dalvik Stream factory/Optional.stream {}, Dalvik launch {}, third-party d8 DEX executed {}, container refusals {}, manifest refusals {} -- {}",
        verdict(container_ok),
        verdict(inflate_ok),
        verdict(dalvik_ok),
        verdict(arrays_ok),
        verdict(flow_ok),
        verdict(throw_ok),
        verdict(super_ok),
        verdict(interface_ok),
        verdict(type_ok),
        verdict(cov_ok),
        verdict(moveexc_ok),
        verdict(monitor_ok),
        verdict(stringops_ok),
        verdict(builder_ok),
        verdict(builder2_ok),
        verdict(builder3_ok),
        verdict(builder4_ok),
        verdict(builder5_ok),
        verdict(builder6_ok),
        verdict(builder7_ok),
        verdict(builder8_ok),
        verdict(builder9_ok),
        verdict(charsetobj_ok),
        verdict(strlocale_ok),
        verdict(strcharset_ok),
        verdict(strcase_ok),
        verdict(strjoin_ok),
        verdict(strlines_ok),
        verdict(strstrip_ok),
        verdict(strvalueof_ok),
        verdict(integer_ok),
        verdict(long_ok),
        verdict(intradix_ok),
        verdict(longradix_ok),
        verdict(boxed_ok),
        verdict(strbytes_ok),
        verdict(boolean_ok),
        verdict(log_ok),
        verdict(math_ok),
        verdict(mathops_ok),
        verdict(boxedbits_ok),
        verdict(rotbits_ok),
        verdict(boxedtext_ok),
        verdict(mathfp_ok),
        verdict(mathround_ok),
        verdict(mathsqrt_ok),
        verdict(floatbits_ok),
        verdict(mathexact_ok),
        verdict(mathsoft_ok),
        verdict(mathedge_ok),
        verdict(stringindent_ok),
        verdict(stripindent_ok),
        verdict(builder10_ok),
        verdict(stringcodepoints_ok),
        verdict(strregion_ok),
        verdict(strchars_ok),
        verdict(strbytes2_ok),
        verdict(boxedfloat_ok),
        verdict(floatconst_ok),
        verdict(system_ok),
        verdict(strsearch_ok),
        verdict(strconv_ok),
        verdict(strfind_ok),
        verdict(stringformat_ok),
        verdict(character_ok),
        verdict(character2_ok),
        verdict(character3_ok),
        verdict(regex_ok),
        verdict(regex2_ok),
        verdict(regex3_ok),
        verdict(regex4_ok),
        verdict(regex5_ok),
        verdict(formatlocale_ok),
        verdict(character4_ok),
        verdict(character5_ok),
        verdict(character6_ok),
        verdict(character7_ok),
        verdict(character8_ok),
        verdict(intstream_ok),
        verdict(streampipe_ok),
        verdict(streamsort_ok),
        verdict(streamcollect_ok),
        verdict(streamterminal_ok),
        verdict(optional_ok),
        verdict(streamfactory_ok),
        verdict(launch_ok),
        verdict(third_party_ok),
        verdict(refusals_ok),
        verdict(manifest_refusals_ok),
        verdict(ok)
    );
    ok
}
