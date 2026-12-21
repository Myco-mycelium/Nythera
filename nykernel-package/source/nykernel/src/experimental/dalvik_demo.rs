//! Boot self-test for the Dalvik interpreter core.
//!
//! The positive side runs the real compiler-produced `Beacon` class:
//! construction (wide field), a loop in `advance`, two independent instances,
//! and a `stamp()` wide return. The negative side requires typed refusals for
//! a non-DEX input, a native method with no body, a missing method, a null
//! receiver, and a wrong argument count.

use crate::experimental::dalvik::{DalvikError, Vm};
use crate::serial_println;

static D8_DEX: &[u8] = include_bytes!("../../userprog/classes_d8.dex");
static METHOD_DEX: &[u8] = include_bytes!("../../userprog/classes_methods.dex");

const BEACON: &[u8] = b"Ldev/nyrqis/probe/Beacon;";
const HELLO: &[u8] = b"Lnyrqis/hello/Hello;";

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

    let ok = advance_ok && instances_ok && refusals_ok;
    serial_println!(
        "  experimental dalvik-demo self-test: Beacon.advance(10,4,0) returned {:?}/{:?}/{:?} (expected 90/102/102), stamp() returned {:#x} (expected {:#x}), a second instance advanced to {:?} while the first stayed {:?}, static fields counter/label = {:?}/{:?}, native body refused {}, missing method refused {}, null receiver refused {}, wrong arity refused {}, bad DEX refused {} -- {}",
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
        if ok { "OK" } else { "FAILED" }
    );
    ok
}
