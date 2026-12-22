//! Boot self-test for the Dalvik interpreter core.
//!
//! The positive side runs the real compiler-produced `Beacon` class:
//! construction (wide field), a loop in `advance`, two independent instances,
//! and a `stamp()` wide return. The negative side requires typed refusals for
//! a non-DEX input, a native method with no body, a missing method, a null
//! receiver, a wrong argument count, and the interpreter's five refusal paths
//! (unsupported opcode, external call, field index out of bounds, step limit,
//! and depth limit), the last five reached by patching the real DEX in memory.

use crate::experimental::dalvik::{DalvikError, Vm};
use crate::experimental::dex;
use crate::serial_println;

static D8_DEX: &[u8] = include_bytes!("../../userprog/classes_d8.dex");
static METHOD_DEX: &[u8] = include_bytes!("../../userprog/classes_methods.dex");

const BEACON: &[u8] = b"Ldev/nyrqis/probe/Beacon;";
const HELLO: &[u8] = b"Lnyrqis/hello/Hello;";

/// The DEX header's `method_ids_off` field and the fixed `method_id_item` size.
const DEX_METHOD_IDS_OFF: usize = 92;
const DEX_METHOD_ID_SIZE: usize = 8;

fn put_u16(data: &mut [u8], off: usize, value: u16) {
    data[off..off + 2].copy_from_slice(&value.to_le_bytes());
}

fn read_u32(data: &[u8], off: usize) -> u32 {
    u32::from_le_bytes([data[off], data[off + 1], data[off + 2], data[off + 3]])
}

/// The `code_item` offset of a method declared by the D8 fixture's one class.
fn beacon_code(data: &[u8], name: &[u8]) -> usize {
    let members = dex::class_data(data, 0)
        .expect("Beacon class_data")
        .expect("Beacon has class_data");
    for member in members
        .direct_methods
        .iter()
        .chain(members.virtual_methods.iter())
    {
        let method = dex::method_id(data, member.index).expect("Beacon method_id");
        if dex::string(data, method.name_idx).expect("Beacon method name") == name {
            return member.code_off.expect("Beacon method code") as usize;
        }
    }
    panic!("Beacon method not found");
}

fn method_index(data: &[u8], class: &[u8], name: &[u8]) -> u32 {
    let info = dex::parse(data).expect("DEX info");
    for index in 0..info.method_ids_count {
        let method = dex::method_id(data, index).expect("method_id");
        if dex::type_descriptor(data, method.class_idx).ok() == Some(class)
            && dex::string(data, method.name_idx).ok() == Some(name)
        {
            return index;
        }
    }
    panic!("method not found");
}

fn type_index(data: &[u8], descriptor: &[u8]) -> u32 {
    let info = dex::parse(data).expect("DEX info");
    for index in 0..info.type_ids_count {
        if dex::type_descriptor(data, index).ok() == Some(descriptor) {
            return index;
        }
    }
    panic!("type not found");
}

fn invoke_method(data: &[u8], method: &[u8], args: &[u64]) -> Result<u64, DalvikError> {
    let mut vm = Vm::new(data)?;
    let object = vm.new_instance(BEACON)?;
    vm.invoke_instance(object, method, args)
}

pub fn run() -> bool {
    let mut vm = match Vm::new(D8_DEX) {
        Ok(vm) => vm,
        Err(_) => {
            serial_println!("  experimental dalvik-demo: loading classes_d8.dex refused -- FAILED");
            return false;
        }
    };

    let stamp_value: u64 = 0x1234_5678_9abc_def0;
    let raw_first = vm.new_instance(BEACON);
    let constructor = raw_first.and_then(|object| {
        vm.invoke_instance(object, b"<init>", &[stamp_value])?;
        Ok(object)
    });
    let first = match constructor {
        Ok(object) => object,
        Err(_) => {
            serial_println!("  experimental dalvik-demo: constructing Beacon refused -- FAILED");
            return false;
        }
    };

    let advance_10 = vm.invoke_instance(first, b"advance", &[10]);
    let advance_4 = vm.invoke_instance(first, b"advance", &[4]);
    let advance_0 = vm.invoke_instance(first, b"advance", &[0]);
    let stamp = vm.invoke_instance(first, b"stamp", &[]);

    let second = vm.new_instance(BEACON).and_then(|object| {
        vm.invoke_instance(object, b"<init>", &[7])?;
        Ok(object)
    });
    let second_advance = second.and_then(|object| vm.invoke_instance(object, b"advance", &[3]));
    let first_still = vm.invoke_instance(first, b"advance", &[0]);
    let static_counter = vm.static_field(BEACON, b"counter");
    let static_label = vm.static_field(BEACON, b"label");

    let advance_ok = advance_10 == Ok(90)
        && advance_4 == Ok(102)
        && advance_0 == Ok(102)
        && stamp == Ok(stamp_value);
    let instances_ok = second_advance == Ok(6)
        && first_still == Ok(102)
        && matches!(static_counter, Ok(0))
        && matches!(static_label, Ok(handle) if handle != 0);

    let bad_file = matches!(Vm::new(b"not a dex file"), Err(DalvikError::BadDex));
    let native_refusal = Vm::new(METHOD_DEX).and_then(|mut probe_vm| {
        probe_vm.invoke_static(HELLO, b"main", &[0])
    });
    let missing_refusal = vm.invoke_instance(first, b"noSuchMethod", &[]);
    let null_refusal = vm.invoke_instance(0, b"stamp", &[]);
    let arity_refusal = vm.invoke_instance(first, b"advance", &[1, 2]);
    let refusals_ok = bad_file
        && matches!(native_refusal, Err(DalvikError::MethodHasNoCode))
        && matches!(missing_refusal, Err(DalvikError::MethodNotFound))
        && matches!(null_refusal, Err(DalvikError::NullReference))
        && matches!(arity_refusal, Err(DalvikError::BadArguments));

    // The interpreter's five refusal paths, each on a patched copy of the real
    // DEX. `Vm::new` parses and resolves but does not verify the checksum, so
    // no re-signing is needed for these in-memory code edits.
    let advance_code = beacon_code(D8_DEX, b"advance");
    let stamp_code = beacon_code(D8_DEX, b"stamp");
    let field_count = dex::parse(D8_DEX).expect("DEX info").field_ids_count;

    // Unsupported opcode: `move v0, v0` (0x01) replaces advance's first
    // instruction; the decoder accepts it and the interpreter refuses it.
    let mut unsupported_dex = D8_DEX.to_vec();
    put_u16(&mut unsupported_dex, advance_code + 16, 0x0001);
    let unsupported_refusal = invoke_method(&unsupported_dex, b"advance", &[0]);

    // External call: retarget the constructor's Object.<init>()V method_ids
    // entry at String.<init>()V, an external method with no known body. The
    // String type index sorts after Object, so the method_ids order stays valid.
    let mut external_dex = D8_DEX.to_vec();
    let external_index = method_index(D8_DEX, b"Ljava/lang/Object;", b"<init>");
    let method_ids_off = read_u32(D8_DEX, DEX_METHOD_IDS_OFF) as usize;
    put_u16(
        &mut external_dex,
        method_ids_off + external_index as usize * DEX_METHOD_ID_SIZE,
        type_index(D8_DEX, b"Ljava/lang/String;") as u16,
    );
    let external_refusal = invoke_method(&external_dex, b"<init>", &[1]);

    // Field index out of bounds: stamp's iget-wide names field index
    // `field_count`, one past the last field_ids entry.
    let mut field_dex = D8_DEX.to_vec();
    put_u16(&mut field_dex, stamp_code + 18, field_count as u16);
    let field_refusal = invoke_method(&field_dex, b"stamp", &[]);

    // Step limit: advance's first instruction becomes `goto +0`, an infinite
    // loop that reaches MAX_STEPS.
    let mut step_dex = D8_DEX.to_vec();
    put_u16(&mut step_dex, advance_code + 16, 0x0028);
    let step_refusal = invoke_method(&step_dex, b"advance", &[0]);

    // Depth limit: stamp's three code units become one `invoke-direct {v2}` on
    // itself (its receiver register), with outs_size raised to the one word it
    // passes. The call recurses with a valid receiver until MAX_DEPTH.
    let mut depth_dex = D8_DEX.to_vec();
    let stamp_index = method_index(D8_DEX, BEACON, b"stamp");
    put_u16(&mut depth_dex, stamp_code + 4, 1);
    put_u16(&mut depth_dex, stamp_code + 16, 0x1070);
    put_u16(&mut depth_dex, stamp_code + 18, stamp_index as u16);
    put_u16(&mut depth_dex, stamp_code + 20, 0x0002);
    let depth_refusal = invoke_method(&depth_dex, b"stamp", &[]);

    let unsupported_ok =
        matches!(unsupported_refusal, Err(DalvikError::UnsupportedOpcode(0x01)));
    let external_ok =
        matches!(external_refusal, Err(DalvikError::ExternalCall(index)) if index == external_index);
    let field_ok =
        matches!(field_refusal, Err(DalvikError::FieldIndexOutOfBounds(index)) if index == field_count);
    let step_ok = matches!(step_refusal, Err(DalvikError::StepLimit));
    let depth_ok = matches!(depth_refusal, Err(DalvikError::DepthLimit));
    let limits_ok = unsupported_ok && external_ok && field_ok && step_ok && depth_ok;

    let ok = advance_ok && instances_ok && refusals_ok && limits_ok;
    serial_println!(
        "  experimental dalvik-demo self-test: Beacon.advance(10,4,0) returned {:?}/{:?}/{:?} (expected 90/102/102), stamp() returned {:#x} (expected {:#x}), a second instance advanced to {:?} while the first stayed {:?}, static fields counter/label = {:?}/{:?}, native body refused {}, missing method refused {}, null receiver refused {}, wrong arity refused {}, bad DEX refused {}, unsupported opcode refused {}, external call refused {}, field index refused {}, step limit refused {}, depth limit refused {} -- {}",
        advance_10,
        advance_4,
        advance_0,
        stamp.map(|v| v as i64).unwrap_or(-1),
        stamp_value as i64,
        second_advance,
        first_still,
        static_counter,
        static_label,
        matches!(native_refusal, Err(DalvikError::MethodHasNoCode)),
        matches!(missing_refusal, Err(DalvikError::MethodNotFound)),
        matches!(null_refusal, Err(DalvikError::NullReference)),
        matches!(arity_refusal, Err(DalvikError::BadArguments)),
        bad_file,
        unsupported_ok,
        external_ok,
        field_ok,
        step_ok,
        depth_ok,
        if ok { "OK" } else { "FAILED" }
    );
    ok
}
