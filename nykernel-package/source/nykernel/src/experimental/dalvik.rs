//! A small Dalvik bytecode interpreter core.
//!
//! This module executes a bounded subset of the instruction stream that
//! [`crate::experimental::dex`] decodes. It is a real interpreter: each
//! supported instruction changes the register frame, object heap, or static
//! field table, and unsupported input returns a typed error instead of a
//! pretend success.
//!
//! What it can do today:
//!
//! - instantiate classes with `new-instance` and run their constructors;
//! - run static initializers (`<clinit>`) once per class;
//! - execute integer, long, float, and double arithmetic and conversions;
//! - execute moves, constants, branches, comparisons, `iget`/`iput`,
//!   `sget`/`sput`, `const-string`, and in-file `invoke-*` calls;
//! - allocate and use arrays with `new-array`, `filled-new-array`,
//!   `fill-array-data`, `array-length`, and `aget`/`aput` (int/float, wide,
//!   object, boolean, byte, char, short); array bounds, null arrays, negative
//!   or oversized lengths and non-array descriptors are typed errors;
//! - resolve `invoke-virtual` and `invoke-interface` against the receiver's
//!   actual class and its superclass chain, so an override is called; when
//!   no class or superclass declares the method, fall back to a default
//!   method with code declared by an implemented interface (or one of its
//!   super-interfaces or a superclass's interface);
//! - resolve `invoke-super` against the superclass chain of the class that
//!   declares the executing method, so an override reaches its parent
//!   implementation even when the receiver is a subclass;
//! - run `packed-switch` and `sparse-switch` over their decoded payloads,
//!   with the default path taken when the key is outside the table;
//! - execute `throw` of a real object and transfer to the matching handler in
//!   the method's decoded try items: typed catches match the thrown object's
//!   class through its superclass chain, and the runtime faults this core
//!   raises (`ArithmeticException`, `ArrayIndexOutOfBoundsException`,
//!   `NullPointerException`, `NegativeArraySizeException`) match a catch whose
//!   type descriptor is exactly that class name; a catch-all takes the rest;
//!   an unmatched exception propagates out of the frame as `Thrown`;
//! - execute `const-class`, `check-cast`, and `instance-of`: a class literal
//!   is a real heap handle that is an instance of `java.lang.Class`, and a
//!   type test walks the class's superclass chain and implemented interfaces.
//!   Arrays match their exact descriptor, `java.lang.Object`, and covariant
//!   reference array types (element assignability through the same class and
//!   interface rules, recursively for nested arrays); strings match
//!   `java.lang.String` and `java.lang.Object`. A failed `check-cast` raises
//!   `ClassCastException` (caught like any other runtime fault); null passes
//!   any cast and is never an instance. `aput-object` checks the stored
//!   reference against the array's element type and raises a catchable
//!   `ArrayStoreException` on a mismatch; null is always stored.
//! - reject external methods, except the narrow native bridges this kernel
//!   can make real without pretending to be Android: `Object.<init>`, the
//!   `String` and `StringBuilder` methods, `Integer`/`Long`/`Boolean` text
//!   conversion, `Math` `abs`/`min`/`max`, `System.arraycopy`, and
//!   `android.util.Log` `v`/`d`/`i`/`w`/`e` for `(String, String)` and
//!   `(String, String, Throwable)` (writes the message to the kernel serial
//!   log and returns its byte count; the Throwable overload adds the class
//!   name, not stack frames). Every other external call is `ExternalCall`,
//!   never a pretend success.
//!
//! What it does NOT provide: an Android framework, JNI, APK loading, threads,
//! garbage collection, or the ART compiler/runtime. Those missing pieces
//! return errors or do not exist here; no app is claimed to run on this core
//! alone.

use alloc::format;
use alloc::vec;
use alloc::vec::Vec;

use crate::experimental::dex::{self, DecodedCode, Instruction, IndexSpace};
use crate::experimental::math_soft;

/// Maximum instructions one method activation may execute.
pub const MAX_STEPS: u32 = 1_000_000;
/// Maximum nested method calls.
pub const MAX_DEPTH: u32 = 64;
/// Maximum number of elements one array allocation may request.
pub const MAX_ARRAY_LENGTH: usize = 65_536;
/// Maximum bytes one repeated string may allocate.
pub const MAX_STRING_BYTES: usize = 1_048_576;

const ACC_STATIC: u32 = 0x0000_0008;
const NO_TYPE: u32 = u32::MAX;

#[derive(Debug, PartialEq, Eq)]
pub enum DalvikError {
    /// The file is not a DEX file this runtime can load.
    BadDex,
    /// No method with that class and name is declared in the file.
    MethodNotFound,
    /// The method is native or abstract and has no Dalvik code item.
    MethodHasNoCode,
    /// The decoder accepted the opcode, but this interpreter does not implement it.
    UnsupportedOpcode(u8),
    /// A call leaves this DEX file and is not a known empty Object constructor.
    ExternalCall(u32),
    /// A field or method instruction used a null object reference.
    NullReference,
    /// A field index does not exist in the file's field table.
    FieldIndexOutOfBounds(u32),
    /// A type index does not name a class defined by this DEX file.
    ClassNotFound(u32),
    /// The caller supplied a different number of arguments than the prototype.
    BadArguments,
    /// Integer or long division/remainder by zero.
    DivideByZero,
    /// An exact integer helper detected overflow.
    ArithmeticOverflow,
    /// A method exceeded [`MAX_STEPS`].
    StepLimit,
    /// Calls nested deeper than [`MAX_DEPTH`].
    DepthLimit,
    /// A decoded instruction or target did not fit the verified method shape.
    BadCode,
    /// `new-array` was given a negative length.
    NegativeArrayLength,
    /// An array allocation exceeded [`MAX_ARRAY_LENGTH`].
    ArrayTooLarge,
    /// `new-array`/`filled-new-array` named a type that is not an array.
    BadArrayType,
    /// `array-length`/`aget`/`aput` used a value that is not an array.
    NotAnArray,
    /// An array index was negative or at/past the array's length.
    ArrayIndexOutOfBounds,
    /// A `throw` instruction threw this heap handle. The method's try items
    /// may catch it; if none matches, the error leaves the frame.
    Thrown(u64),
    /// `check-cast` found an object that is not assignable to the target type.
    ClassCast,
    /// `aput-object` tried to store a value not assignable to the array's
    /// element type.
    ArrayStore,
    /// `monitor-exit` ran on an object whose monitor is not held.
    MonitorUnderflow,
    /// `String.charAt` used an index outside the string.
    StringIndexOutOfBounds,
    /// `Integer.parseInt` received text that is not a valid int.
    NumberFormat,
    /// A `StringBuilder` index was outside its UTF-16 buffer.
    IndexOutOfBounds,
    /// An argument was outside the range a Java method accepts.
    IllegalArgument,
    /// A charset name given to a String conversion is not supported.
    UnsupportedEncoding,
    /// `Charset.forName` received an unknown charset name.
    UnsupportedCharset,
    /// `Charset.forName` or `Charset.isSupported` received an illegal name.
    IllegalCharsetName,
    /// A string operation would allocate more than the runtime limit.
    OutOfMemory,
    /// A known method on a synthetic collection handle has no implementation.
    UnsupportedOperation,
    /// An iterator has no further element.
    NoSuchElement,
}

#[derive(Debug)]
struct Object {
    /// Index into `class_defs`, not a type index.
    class_def: u32,
    /// Values for every `field_ids` entry; zero means the default value.
    fields: Vec<u64>,
    /// Set only for a `const-string` handle: the DEX string index it names.
    string_index: Option<u32>,
    /// Set for a string built at runtime (substring, concat): its MUTF-8 bytes.
    owned_string: Option<Vec<u8>>,
    /// Set for a synthetic `java.lang.StringBuilder` handle: its byte buffer.
    builder_text: Option<Vec<u8>>,
    /// Set for a synthetic `java.lang.StringBuilder` handle: its character capacity.
    builder_capacity: Option<usize>,
    /// Set for a synthetic `java.util.Locale` handle: its normalized language tag
    /// (empty for the root locale, for example `tr` or `en-US`).
    locale_tag: Option<Vec<u8>>,
    /// Set for a synthetic `java.nio.charset.Charset` handle: canonical name.
    charset_name: Option<Vec<u8>>,
    /// Set for a synthetic external-class handle (not defined in the DEX).
    external_class: Option<&'static [u8]>,
    /// Set for a boxed wrapper handle (Integer/Long/Boolean): its raw value.
    boxed_value: Option<u64>,
    /// Set only for an array handle: one slot per element.
    array: Option<Vec<u64>>,
    /// Set only for an array handle: its array type index in `type_ids`.
    array_type: Option<u32>,
    /// Set only for a `const-class` handle: the type index it names.
    class_object: Option<u32>,
    /// Set for a synthetic runtime-exception handle whose descriptor has no
    /// class definition in this DEX file.
    exception_descriptor: Option<&'static [u8]>,
    /// Items held by a synthetic Stream, List or Iterator handle.
    items: Option<Vec<u64>>,
    /// Cursor of a synthetic Iterator handle.
    cursor: usize,
    /// Nesting depth of the object's intrinsic monitor; zero means unlocked.
    monitor_depth: u32,
}

/// A Dalvik execution context for one DEX file.
///
/// The interpreter owns its heap, static fields, class-initialization state,
/// and string handles. The DEX bytes stay borrowed; any DEX value that names
/// another table is resolved against those same bytes before use.
pub struct Vm<'a> {
    data: &'a [u8],
    class_count: u32,
    type_count: u32,
    field_count: u32,
    heap: Vec<Object>,
    statics: Vec<u64>,
    /// 0 = not initialized, 1 = initializing, 2 = initialized.
    class_state: Vec<u8>,
    string_handles: Vec<Option<u64>>,
    /// One cached class-literal handle per `type_ids` entry.
    class_handles: Vec<Option<u64>>,
    pending_result: Option<u64>,
    pending_exception: Option<u64>,
}

impl<'a> Vm<'a> {
    /// Loads one DEX file after running the parser's structural checks.
    pub fn new(data: &'a [u8]) -> Result<Self, DalvikError> {
        let info = dex::parse(data).map_err(|_| DalvikError::BadDex)?;
        dex::resolve(data).map_err(|_| DalvikError::BadDex)?;
        Ok(Vm {
            data,
            class_count: info.class_defs_count,
            type_count: info.type_ids_count,
            field_count: info.field_ids_count,
            heap: Vec::new(),
            statics: vec![0; info.field_ids_count as usize],
            class_state: vec![0; info.class_defs_count as usize],
            string_handles: vec![None; info.string_ids_count as usize],
            class_handles: vec![None; info.type_ids_count as usize],
            pending_result: None,
            pending_exception: None,
        })
    }

    /// Allocates an instance of the named class. The constructor is not called.
    pub fn new_instance(&mut self, class_descriptor: &[u8]) -> Result<u64, DalvikError> {
        let class_def = self
            .class_def_index_for_descriptor(class_descriptor)
            .ok_or(DalvikError::ClassNotFound(NO_TYPE))?;
        self.ensure_class_initialized(class_def)?;
        Ok(self.allocate(class_def))
    }

    /// Invokes an instance method directly on `object`.
    pub fn invoke_instance(
        &mut self,
        object: u64,
        method_name: &[u8],
        args: &[u64],
    ) -> Result<u64, DalvikError> {
        let class_def = self.object(object)?.class_def;
        let method = self
            .find_method_in_class(class_def, method_name)
            .ok_or(DalvikError::MethodNotFound)?;
        self.invoke_with_values(method, Some(object), args, 0)
    }

    /// Invokes a static method, initializing its class first.
    pub fn invoke_static(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        args: &[u64],
    ) -> Result<u64, DalvikError> {
        let class_def = self
            .class_def_index_for_descriptor(class_descriptor)
            .ok_or(DalvikError::ClassNotFound(NO_TYPE))?;
        let method = self
            .find_method_in_class(class_def, method_name)
            .ok_or(DalvikError::MethodNotFound)?;
        self.invoke_with_values(method, None, args, 0)
    }

    /// Reads a static field by its declaring class descriptor and field name.
    pub fn static_field(
        &mut self,
        class_descriptor: &[u8],
        field_name: &[u8],
    ) -> Result<u64, DalvikError> {
        let class_def = self
            .class_def_index_for_descriptor(class_descriptor)
            .ok_or(DalvikError::ClassNotFound(NO_TYPE))?;
        self.ensure_class_initialized(class_def)?;
        let class_idx = dex::class_def(self.data, class_def)
            .map_err(|_| DalvikError::BadDex)?
            .class_idx;
        let count = dex::parse(self.data)
            .map_err(|_| DalvikError::BadDex)?
            .field_ids_count;
        for index in 0..count {
            let field = dex::field_id(self.data, index).map_err(|_| DalvikError::BadDex)?;
            if field.class_idx == class_idx
                && dex::string(self.data, field.name_idx).map_err(|_| DalvikError::BadDex)?
                    == field_name
            {
                return self
                    .statics
                    .get(index as usize)
                    .copied()
                    .ok_or(DalvikError::FieldIndexOutOfBounds(index));
            }
        }
        Err(DalvikError::FieldIndexOutOfBounds(NO_TYPE))
    }

    fn object(&self, handle: u64) -> Result<&Object, DalvikError> {
        if handle == 0 {
            return Err(DalvikError::NullReference);
        }
        self.heap
            .get(handle as usize - 1)
            .ok_or(DalvikError::NullReference)
    }

    fn allocate(&mut self, class_def: u32) -> u64 {
        self.heap.push(Object {
            class_def,
            fields: vec![0; self.field_count as usize],
            string_index: None,
            owned_string: None,
            builder_text: None,
            builder_capacity: None,
            locale_tag: None,
            charset_name: None,
            external_class: None,
            boxed_value: None,
            array: None,
            array_type: None,
            class_object: None,
            exception_descriptor: None,
            items: None,
            cursor: 0,
            monitor_depth: 0,
        });
        self.heap.len() as u64
    }

    fn allocate_string(&mut self, string_index: u32) -> u64 {
        self.heap.push(Object {
            class_def: NO_TYPE,
            fields: Vec::new(),
            string_index: Some(string_index),
            owned_string: None,
            builder_text: None,
            builder_capacity: None,
            locale_tag: None,
            charset_name: None,
            external_class: None,
            boxed_value: None,
            array: None,
            array_type: None,
            class_object: None,
            exception_descriptor: None,
            items: None,
            cursor: 0,
            monitor_depth: 0,
        });
        self.heap.len() as u64
    }

    fn allocate_string_builder(&mut self) -> u64 {
        self.heap.push(Object {
            class_def: NO_TYPE,
            fields: Vec::new(),
            string_index: None,
            owned_string: None,
            builder_text: Some(Vec::new()),
            builder_capacity: Some(16),
            locale_tag: None,
            charset_name: None,
            external_class: Some(b"Ljava/lang/StringBuilder;"),
            boxed_value: None,
            array: None,
            array_type: None,
            class_object: None,
            exception_descriptor: None,
            items: None,
            cursor: 0,
            monitor_depth: 0,
        });
        self.heap.len() as u64
    }

    fn allocate_locale(&mut self, tag: Vec<u8>) -> u64 {
        self.heap.push(Object {
            class_def: NO_TYPE,
            fields: Vec::new(),
            string_index: None,
            owned_string: None,
            builder_text: None,
            builder_capacity: None,
            locale_tag: Some(tag),
            charset_name: None,
            external_class: Some(b"Ljava/util/Locale;"),
            boxed_value: None,
            array: None,
            array_type: None,
            class_object: None,
            exception_descriptor: None,
            items: None,
            cursor: 0,
            monitor_depth: 0,
        });
        self.heap.len() as u64
    }

    fn allocate_charset(&mut self, name: Vec<u8>) -> u64 {
        self.heap.push(Object {
            class_def: NO_TYPE,
            fields: Vec::new(),
            string_index: None,
            owned_string: None,
            builder_text: None,
            builder_capacity: None,
            locale_tag: None,
            charset_name: Some(name),
            external_class: Some(b"Ljava/nio/charset/Charset;"),
            boxed_value: None,
            array: None,
            array_type: None,
            class_object: None,
            exception_descriptor: None,
            items: None,
            cursor: 0,
            monitor_depth: 0,
        });
        self.heap.len() as u64
    }

    fn allocate_boxed(&mut self, descriptor: &'static [u8], value: u64) -> u64 {
        self.heap.push(Object {
            class_def: NO_TYPE,
            fields: Vec::new(),
            string_index: None,
            owned_string: None,
            builder_text: None,
            builder_capacity: None,
            locale_tag: None,
            charset_name: None,
            external_class: Some(descriptor),
            boxed_value: Some(value),
            array: None,
            array_type: None,
            class_object: None,
            exception_descriptor: None,
            items: None,
            cursor: 0,
            monitor_depth: 0,
        });
        self.heap.len() as u64
    }

    fn allocate_owned_string(&mut self, bytes: Vec<u8>) -> u64 {
        self.heap.push(Object {
            class_def: NO_TYPE,
            fields: Vec::new(),
            string_index: None,
            owned_string: Some(bytes),
            builder_text: None,
            builder_capacity: None,
            locale_tag: None,
            charset_name: None,
            external_class: None,
            boxed_value: None,
            array: None,
            array_type: None,
            class_object: None,
            exception_descriptor: None,
            items: None,
            cursor: 0,
            monitor_depth: 0,
        });
        self.heap.len() as u64
    }

    fn allocate_array(&mut self, length: usize, array_type: u32) -> u64 {
        self.allocate_array_with(vec![0; length], array_type)
    }

    fn allocate_array_with(&mut self, data: Vec<u64>, array_type: u32) -> u64 {
        self.heap.push(Object {
            class_def: NO_TYPE,
            fields: Vec::new(),
            string_index: None,
            owned_string: None,
            builder_text: None,
            builder_capacity: None,
            locale_tag: None,
            charset_name: None,
            external_class: None,
            boxed_value: None,
            array: Some(data),
            array_type: Some(array_type),
            class_object: None,
            exception_descriptor: None,
            items: None,
            cursor: 0,
            monitor_depth: 0,
        });
        self.heap.len() as u64
    }

    fn allocate_class_object(&mut self, type_index: u32) -> u64 {
        self.heap.push(Object {
            class_def: NO_TYPE,
            fields: Vec::new(),
            string_index: None,
            owned_string: None,
            builder_text: None,
            builder_capacity: None,
            locale_tag: None,
            charset_name: None,
            external_class: None,
            boxed_value: None,
            array: None,
            array_type: None,
            class_object: Some(type_index),
            exception_descriptor: None,
            items: None,
            cursor: 0,
            monitor_depth: 0,
        });
        self.heap.len() as u64
    }

    /// Returns the one class-literal handle for `type_index`, allocating it on
    /// first use so two `const-class` instructions on the same type compare
    /// equal, as they do in Dalvik.
    fn class_object_handle(&mut self, type_index: u32) -> Option<u64> {
        if let Some(handle) = self
            .class_handles
            .get(type_index as usize)
            .copied()
            .flatten()
        {
            return Some(handle);
        }
        let handle = self.allocate_class_object(type_index);
        if let Some(slot) = self.class_handles.get_mut(type_index as usize) {
            *slot = Some(handle);
        }
        Some(handle)
    }

    fn array(&self, handle: u64) -> Result<&Vec<u64>, DalvikError> {
        self.object(handle)?.array.as_ref().ok_or(DalvikError::NotAnArray)
    }

    fn array_mut(&mut self, handle: u64) -> Result<&mut Vec<u64>, DalvikError> {
        self.object_mut(handle)?
            .array
            .as_mut()
            .ok_or(DalvikError::NotAnArray)
    }

    /// Returns the MUTF-8 bytes behind a `const-string` handle.
    pub fn string_bytes(&self, handle: u64) -> Option<&[u8]> {
        let object = self.object(handle).ok()?;
        if let Some(bytes) = &object.owned_string {
            return Some(bytes);
        }
        let index = object.string_index?;
        dex::string(self.data, index).ok()
    }

    /// Returns the real UTF-16 text of a String or synthetic StringBuilder
    /// handle (`CharSequence`), or `None` when the handle has no text.
    fn char_sequence_units(&self, handle: u64) -> Option<Vec<u16>> {
        if let Some(bytes) = self.string_bytes(handle) {
            return Some(mutf8_utf16_units(bytes));
        }
        let object = self.object(handle).ok()?;
        let bytes = object.builder_text.as_ref()?;
        Some(mutf8_utf16_units(bytes))
    }

    fn class_def_index_for_type(&self, type_idx: u32) -> Option<u32> {
        for class_def in 0..self.class_count {
            let def = dex::class_def(self.data, class_def).ok()?;
            if def.class_idx == type_idx {
                return Some(class_def);
            }
        }
        None
    }

    fn type_index_for_descriptor(&self, descriptor: &[u8]) -> Option<u32> {
        for index in 0..self.type_count {
            if let Ok(candidate) = dex::type_descriptor(self.data, index) {
                if candidate == descriptor {
                    return Some(index);
                }
            }
        }
        None
    }

    fn class_def_index_for_descriptor(&self, descriptor: &[u8]) -> Option<u32> {
        for class_def in 0..self.class_count {
            if dex::class_descriptor(self.data, class_def).ok()? == descriptor {
                return Some(class_def);
            }
        }
        None
    }

    fn find_method_in_class(&self, class_def: u32, method_name: &[u8]) -> Option<u32> {
        let members = dex::class_data(self.data, class_def).ok()??;
        for member in members
            .direct_methods
            .iter()
            .chain(members.virtual_methods.iter())
        {
            let method = dex::method_id(self.data, member.index).ok()?;
            if dex::string(self.data, method.name_idx).ok()? == method_name {
                return Some(member.index);
            }
        }
        None
    }

    /// Returns `(class_def, code_off, access_flags)` for a method this file defines.
    fn method_member(&self, method_idx: u32) -> Option<(u32, Option<u32>, u32)> {
        let method = dex::method_id(self.data, method_idx).ok()?;
        let class_def = self.class_def_index_for_type(method.class_idx)?;
        let members = dex::class_data(self.data, class_def).ok()??;
        for member in members
            .direct_methods
            .iter()
            .chain(members.virtual_methods.iter())
        {
            if member.index == method_idx {
                return Some((class_def, member.code_off, member.access_flags));
            }
        }
        None
    }

    fn param_types(&self, method_idx: u32) -> Result<Vec<u32>, DalvikError> {
        let method = dex::method_id(self.data, method_idx).map_err(|_| DalvikError::BadDex)?;
        let proto = dex::proto_id(self.data, method.proto_idx).map_err(|_| DalvikError::BadDex)?;
        dex::type_list(self.data, proto.parameters_off).map_err(|_| DalvikError::BadDex)
    }

    fn ensure_class_initialized(&mut self, class_def: u32) -> Result<(), DalvikError> {
        let state = *self
            .class_state
            .get(class_def as usize)
            .ok_or(DalvikError::ClassNotFound(NO_TYPE))?;
        if state != 0 {
            return Ok(());
        }
        self.class_state[class_def as usize] = 1;
        if let Some(initializer) = self.find_method_in_class(class_def, b"<clinit>") {
            self.invoke_with_values(initializer, None, &[], 1)?;
        }
        self.class_state[class_def as usize] = 2;
        Ok(())
    }

    /// Lowers typed arguments into the method's incoming register words and
    /// executes it. Each `J`/`D` argument occupies two incoming words.
    fn invoke_with_values(
        &mut self,
        method_idx: u32,
        receiver: Option<u64>,
        args: &[u64],
        depth: u32,
    ) -> Result<u64, DalvikError> {
        if depth > MAX_DEPTH {
            return Err(DalvikError::DepthLimit);
        }
        let (class_def, code_off, flags) =
            self.method_member(method_idx).ok_or(DalvikError::MethodNotFound)?;
        let code_off = code_off.ok_or(DalvikError::MethodHasNoCode)?;
        let static_method = flags & ACC_STATIC != 0;
        if static_method && receiver.is_some() {
            return Err(DalvikError::BadArguments);
        }
        if !static_method {
            self.ensure_class_initialized(class_def)?;
        } else {
            self.ensure_class_initialized(class_def)?;
        }
        let params = self.param_types(method_idx)?;
        if params.len() != args.len() || (!static_method && receiver.is_none()) {
            return Err(DalvikError::BadArguments);
        }
        let code = dex::code_item(self.data, code_off).map_err(|_| DalvikError::BadDex)?;
        let mut incoming = vec![0u64; code.ins_size as usize];
        let mut word = 0usize;
        if let Some(receiver) = receiver {
            if word >= incoming.len() {
                return Err(DalvikError::BadArguments);
            }
            incoming[word] = receiver;
            word += 1;
        }
        for (param, value) in params.iter().zip(args.iter()) {
            let descriptor = dex::type_descriptor(self.data, *param)
                .map_err(|_| DalvikError::BadDex)?;
            let wide = descriptor == b"J" || descriptor == b"D";
            if wide {
                if word + 1 >= incoming.len() {
                    return Err(DalvikError::BadArguments);
                }
                // A wide value occupies a register pair. Store the whole value
                // in the low register and its high 32 bits in the next one, so
                // both typed reads and pair moves see the same bits.
                incoming[word] = *value;
                incoming[word + 1] = *value >> 32;
                word += 2;
            } else {
                if word >= incoming.len() {
                    return Err(DalvikError::BadArguments);
                }
                incoming[word] = *value;
                word += 1;
            }
        }
        if word != incoming.len() {
            return Err(DalvikError::BadArguments);
        }
        self.execute(class_def, code_off, incoming, depth)
    }

    /// Decodes and executes one method activation declared by `owner_class`.
    fn execute(
        &mut self,
        owner_class: u32,
        code_off: u32,
        incoming: Vec<u64>,
        depth: u32,
    ) -> Result<u64, DalvikError> {
        if depth > MAX_DEPTH {
            return Err(DalvikError::DepthLimit);
        }
        let code: DecodedCode = dex::decode(self.data, code_off).map_err(|_| DalvikError::BadDex)?;
        let mut regs = vec![0u64; code.registers_size as usize];
        let base = code.registers_size as usize - code.ins_size as usize;
        if incoming.len() != code.ins_size as usize {
            return Err(DalvikError::BadArguments);
        }
        regs[base..].copy_from_slice(&incoming);

        let mut pc = 0u32;
        let mut instruction_index = 0usize;
        let mut steps = 0u32;
        self.pending_result = None;
        self.pending_exception = None;

        while instruction_index < code.instructions.len() {
            steps += 1;
            if steps > MAX_STEPS {
                return Err(DalvikError::StepLimit);
            }
            let decoded = &code.instructions[instruction_index];
            if decoded.pc != pc {
                return Err(DalvikError::BadCode);
            }
            let mut next_pc = pc + decoded.len;

            let step: Result<Option<u64>, DalvikError> = (|| {
                match &decoded.instruction {
                Instruction::Plain { opcode } => match *opcode {
                    0x00 => {}
                    0x0e => return Ok(Some(0)),
                    other => return Err(DalvikError::UnsupportedOpcode(other)),
                },
                Instruction::Register { opcode, register } => {
                    let r = *register as usize;
                    let value = *regs.get(r).ok_or(DalvikError::BadCode)?;
                    match *opcode {
                        0x0a => {
                            let result = self.pending_result.take().ok_or(DalvikError::BadCode)?;
                            regs[r] = result;
                        }
                        0x0b => {
                            let result = self.pending_result.take().ok_or(DalvikError::BadCode)?;
                            regs[r] = result;
                            if r + 1 < regs.len() {
                                regs[r + 1] = result >> 32;
                            }
                        }
                        0x0c => {
                            let result = self.pending_result.take().ok_or(DalvikError::BadCode)?;
                            regs[r] = result;
                        }
                        0x0d => {
                            let exception = self
                                .pending_exception
                                .take()
                                .ok_or(DalvikError::BadCode)?;
                            regs[r] = exception;
                        }
                        0x1d => {
                            // monitor-enter vAA: reentrant on the same object.
                            let object = self.object_mut(value)?;
                            object.monitor_depth = object
                                .monitor_depth
                                .checked_add(1)
                                .ok_or(DalvikError::BadCode)?;
                        }
                        0x1e => {
                            // monitor-exit vAA: must match an earlier enter.
                            let object = self.object_mut(value)?;
                            if object.monitor_depth == 0 {
                                return Err(DalvikError::MonitorUnderflow);
                            }
                            object.monitor_depth -= 1;
                        }
                        0x0f => return Ok(Some((value as u32 as i32 as i64) as u64)),
                        0x10 => return Ok(Some(value)),
                        0x11 => return Ok(Some(value)),
                        0x27 => {
                            // throw vAA: a null handle raises NullPointerException;
                            // any other thrown value must be an object this file
                            // defines, so its class can be matched by a catch.
                            if value == 0 {
                                return Err(DalvikError::NullReference);
                            }
                            let object = self.object(value)?;
                            if object.class_def == NO_TYPE && object.exception_descriptor.is_none() {
                                return Err(DalvikError::BadCode);
                            }
                            return Err(DalvikError::Thrown(value));
                        }
                        other => return Err(DalvikError::UnsupportedOpcode(other)),
                    }
                }
                Instruction::Registers { opcode, registers } => {
                    let a = registers[0] as usize;
                    let b = registers[1] as usize;
                    if *opcode >= 0x01 && *opcode <= 0x09 {
                        let value = *regs.get(b).ok_or(DalvikError::BadCode)?;
                        regs[a] = value;
                        match *opcode {
                            0x04..=0x06 => {
                                if a + 1 >= regs.len() || b + 1 >= regs.len() {
                                    return Err(DalvikError::BadCode);
                                }
                                regs[a + 1] = regs[b + 1];
                            }
                            0x07..=0x09 => {}
                            _ => {}
                        }
                    } else {
                        let av = *regs.get(a).ok_or(DalvikError::BadCode)?;
                        let bv = *regs.get(b).ok_or(DalvikError::BadCode)?;
                        match *opcode {
                            0x21 => {
                                // array-length vA, vB
                                regs[a] = self.array(bv)?.len() as u64;
                            }
                            0x44..=0x4a => {
                                // aget / aget-wide / aget-object / aget-{boolean,byte,char,short}
                                let c = *registers.get(2).ok_or(DalvikError::BadCode)? as usize;
                                let index = *regs.get(c).ok_or(DalvikError::BadCode)? as u32 as i32;
                                let array = self.array(bv)?;
                                if index < 0 || index as usize >= array.len() {
                                    return Err(DalvikError::ArrayIndexOutOfBounds);
                                }
                                let value = *array
                                    .get(index as usize)
                                    .ok_or(DalvikError::ArrayIndexOutOfBounds)?;
                                match *opcode {
                                    0x44 => regs[a] = (value as u32 as i32 as i64) as u64,
                                    0x45 => {
                                        if a + 1 >= regs.len() {
                                            return Err(DalvikError::BadCode);
                                        }
                                        regs[a] = value;
                                        regs[a + 1] = value >> 32;
                                    }
                                    0x46 => regs[a] = value,
                                    0x47 => regs[a] = value & 1,
                                    0x48 => regs[a] = (value as i8 as i64) as u64,
                                    0x49 => regs[a] = (value as u16) as u64,
                                    0x4a => regs[a] = (value as i16 as i64) as u64,
                                    _ => {}
                                }
                            }
                            0x4b..=0x51 => {
                                // aput / aput-wide / aput-object / aput-{boolean,byte,char,short}
                                let c = *registers.get(2).ok_or(DalvikError::BadCode)? as usize;
                                let index = *regs.get(c).ok_or(DalvikError::BadCode)? as u32 as i32;
                                let normalized = match *opcode {
                                    0x4b => (av as u32 as i32 as i64) as u64,
                                    0x4c | 0x4d => av,
                                    0x4e => av & 1,
                                    0x4f => (av as i8 as i64) as u64,
                                    0x50 => (av as u16) as u64,
                                    0x51 => (av as i16 as i64) as u64,
                                    _ => av,
                                };
                                if *opcode == 0x4d && av != 0 {
                                    let array_type = self
                                        .object(bv)?
                                        .array_type
                                        .ok_or(DalvikError::NotAnArray)?;
                                    let descriptor = dex::type_descriptor(self.data, array_type)
                                        .map_err(|_| DalvikError::BadDex)?;
                                    let element =
                                        descriptor.get(1..).ok_or(DalvikError::BadArrayType)?;
                                    if !(element.starts_with(b"L") || element.starts_with(b"[")) {
                                        return Err(DalvikError::BadCode);
                                    }
                                    if !self.value_is_descriptor_instance(av, element)? {
                                        return Err(DalvikError::ArrayStore);
                                    }
                                }
                                let array = self.array_mut(bv)?;
                                if index < 0 || index as usize >= array.len() {
                                    return Err(DalvikError::ArrayIndexOutOfBounds);
                                }
                                let slot = array
                                    .get_mut(index as usize)
                                    .ok_or(DalvikError::ArrayIndexOutOfBounds)?;
                                *slot = normalized;
                            }
                            0x2d..=0x31 => {
                                // 23x: the two compared operands are B and C.
                                let c = *registers.get(2).ok_or(DalvikError::BadCode)? as usize;
                                let cv = *regs.get(c).ok_or(DalvikError::BadCode)?;
                                let cmp = match *opcode {
                                    0x2d => float_cmp(f32::from_bits(bv as u32), f32::from_bits(cv as u32), true),
                                    0x2e => float_cmp(f32::from_bits(bv as u32), f32::from_bits(cv as u32), false),
                                    0x2f => double_cmp(f64::from_bits(bv), f64::from_bits(cv), true),
                                    0x30 => double_cmp(f64::from_bits(bv), f64::from_bits(cv), false),
                                    _ => (bv as i64).cmp(&(cv as i64)) as i64,
                                };
                                regs[a] = (cmp as i32) as u32 as u64;
                            }
                            0x7b..=0x8f => {
                                let result = unary_op(*opcode, av)?;
                                regs[a] = result;
                                if matches!(*opcode, 0x7d | 0x7e | 0x80 | 0x81 | 0x83 | 0x86 | 0x88 | 0x89 | 0x8b) {
                                    if a + 1 < regs.len() {
                                        regs[a + 1] = result >> 32;
                                    }
                                }
                            }
                            0xb0..=0xcf => {
                                let result = binary_op(*opcode - 0x20, av, bv)?;
                                regs[a] = result;
                                if matches!(*opcode, 0xbb..=0xc5 | 0xcb..=0xcf) {
                                    if a + 1 < regs.len() {
                                        regs[a + 1] = result >> 32;
                                    }
                                }
                            }
                            0x90..=0xaf => {
                                // 23x: the third register operand is C.
                                let c = *registers.get(2).ok_or(DalvikError::BadCode)? as usize;
                                let cv = *regs.get(c).ok_or(DalvikError::BadCode)?;
                                let result = binary_op(*opcode, bv, cv)?;
                                regs[a] = result;
                                if matches!(*opcode, 0x9b..=0xa5 | 0xab..=0xaf) {
                                    if a + 1 < regs.len() {
                                        regs[a + 1] = result >> 32;
                                    }
                                }
                            }
                            other => return Err(DalvikError::UnsupportedOpcode(other)),
                        }
                    }
                }
                Instruction::Literal {
                    opcode,
                    registers,
                    literal,
                } => {
                    let a = registers[0] as usize;
                    match *opcode {
                        0x12..=0x15 => {
                            regs[a] = match *opcode {
                                0x12 | 0x13 => (*literal as i32 as i64) as u64,
                                0x14 => (*literal as i32 as i64) as u64,
                                _ => *literal as u64,
                            };
                        }
                        0x16..=0x19 => {
                            if a + 1 >= regs.len() {
                                return Err(DalvikError::BadCode);
                            }
                            regs[a] = *literal as u64;
                            regs[a + 1] = (*literal as u64) >> 32;
                        }
                        0xd0..=0xd7 => {
                            let b = registers[1] as usize;
                            let rhs = *literal as i32 as i64;
                            let bv = *regs.get(b).ok_or(DalvikError::BadCode)?;
                            regs[a] = int_literal_op(*opcode, bv, rhs)?;
                        }
                        0xd8..=0xe2 => {
                            let b = registers[1] as usize;
                            let bv = *regs.get(b).ok_or(DalvikError::BadCode)?;
                            regs[a] = int_literal_op(*opcode, bv, *literal)?;
                        }
                        other => return Err(DalvikError::UnsupportedOpcode(other)),
                    }
                }
                Instruction::Indexed {
                    opcode,
                    registers,
                    index,
                    space,
                } => {
                    let a = registers[0] as usize;
                    match *opcode {
                        0x1a | 0x1b if *space == IndexSpace::String => {
                            let string_index = *index as usize;
                            let handle = if let Some(handle) = self
                                .string_handles
                                .get(string_index)
                                .copied()
                                .flatten()
                            {
                                handle
                            } else {
                                let handle = self.allocate_string(*index);
                                if let Some(slot) = self.string_handles.get_mut(string_index) {
                                    *slot = Some(handle);
                                }
                                handle
                            };
                            regs[a] = handle;
                        }
                        0x22 if *space == IndexSpace::Type => {
                            let descriptor = dex::type_descriptor(self.data, *index)
                                .map_err(|_| DalvikError::BadDex)?;
                            if let Some(class_def) = self.class_def_index_for_type(*index) {
                                self.ensure_class_initialized(class_def)?;
                                regs[a] = self.allocate(class_def);
                            } else if descriptor == b"Ljava/lang/StringBuilder;" {
                                regs[a] = self.allocate_string_builder();
                            } else if descriptor == b"Ljava/lang/String;" {
                                regs[a] = self.allocate_owned_string(Vec::new());
                            } else if descriptor == b"Ljava/util/Locale;" {
                                regs[a] = self.allocate_locale(Vec::new());
                            } else if descriptor == b"Ljava/lang/Integer;"
                                || descriptor == b"Ljava/lang/Long;"
                                || descriptor == b"Ljava/lang/Boolean;"
                                || descriptor == b"Ljava/lang/Float;"
                                || descriptor == b"Ljava/lang/Double;"
                            {
                                let boxed: &'static [u8] = if descriptor == b"Ljava/lang/Integer;" {
                                    b"Ljava/lang/Integer;"
                                } else if descriptor == b"Ljava/lang/Long;" {
                                    b"Ljava/lang/Long;"
                                } else if descriptor == b"Ljava/lang/Boolean;" {
                                    b"Ljava/lang/Boolean;"
                                } else if descriptor == b"Ljava/lang/Float;" {
                                    b"Ljava/lang/Float;"
                                } else {
                                    b"Ljava/lang/Double;"
                                };
                                regs[a] = self.allocate_boxed(boxed, 0);
                            } else {
                                return Err(DalvikError::ClassNotFound(*index));
                            }
                        }
                        0x23 if *space == IndexSpace::Type => {
                            // new-array vA, vB, type@CCCC
                            let b = *registers.get(1).ok_or(DalvikError::BadCode)? as usize;
                            let length_bits = *regs.get(b).ok_or(DalvikError::BadCode)? as u32 as i32;
                            if length_bits < 0 {
                                return Err(DalvikError::NegativeArrayLength);
                            }
                            let length = length_bits as usize;
                            if length > MAX_ARRAY_LENGTH {
                                return Err(DalvikError::ArrayTooLarge);
                            }
                            let descriptor =
                                dex::type_descriptor(self.data, *index).map_err(|_| DalvikError::BadDex)?;
                            if !descriptor.starts_with(b"[") || descriptor.len() < 2 {
                                return Err(DalvikError::BadArrayType);
                            }
                            regs[a] = self.allocate_array(length, *index);
                        }
                        0x52..=0x5f => {
                            let object = registers[1] as usize;
                            let object_ref = *regs.get(object).ok_or(DalvikError::BadCode)?;
                            let field = *index as usize;
                            if field >= self.field_count as usize {
                                return Err(DalvikError::FieldIndexOutOfBounds(*index));
                            }
                            let obj = self.object_mut(object_ref)?;
                            if *opcode <= 0x58 {
                                regs[a] = obj.fields[field];
                                if matches!(*opcode, 0x53) {
                                    if a + 1 >= regs.len() {
                                        return Err(DalvikError::BadCode);
                                    }
                                    regs[a + 1] = obj.fields[field] >> 32;
                                }
                            } else {
                                obj.fields[field] = regs[a];
                            }
                        }
                        0x60..=0x6d => {
                            let field = *index as usize;
                            if field >= self.field_count as usize {
                                return Err(DalvikError::FieldIndexOutOfBounds(*index));
                            }
                            // Static instructions may appear inside <clinit>;
                            // the class-state guard makes re-entry harmless.
                            if *opcode <= 0x66 {
                                let value = if *opcode <= 0x66 {
                                    match self.external_static_constant(*index) {
                                        Some(constant) => constant,
                                        None => self.statics[field],
                                    }
                                } else {
                                    self.statics[field]
                                };
                                regs[a] = value;
                                if matches!(*opcode, 0x61) {
                                    if a + 1 >= regs.len() {
                                        return Err(DalvikError::BadCode);
                                    }
                                    regs[a + 1] = value >> 32;
                                }
                            } else {
                                self.statics[field] = regs[a];
                            }
                        }
                        0x1c => {
                            // const-class vAA, type@BBBB: check that the type
                            // index resolves, then make a class-literal handle.
                            dex::type_descriptor(self.data, *index)
                                .map_err(|_| DalvikError::BadDex)?;
                            regs[a] = self
                                .class_object_handle(*index)
                                .ok_or(DalvikError::BadDex)?;
                        }
                        0x1f => {
                            // check-cast vAA, type@BBBB: null passes any cast; a
                            // non-null value must be assignable to the target.
                            let value = *regs.get(a).ok_or(DalvikError::BadCode)?;
                            if value != 0 && !self.value_is_instance(value, *index)? {
                                return Err(DalvikError::ClassCast);
                            }
                        }
                        0x20 => {
                            // instance-of vA, vB, type@CCCC: null is never an
                            // instance; otherwise test assignability.
                            let b = registers[1] as usize;
                            let value = *regs.get(b).ok_or(DalvikError::BadCode)?;
                            regs[a] = if self.value_is_instance(value, *index)? {
                                1
                            } else {
                                0
                            };
                        }
                        other => return Err(DalvikError::UnsupportedOpcode(other)),
                    }
                }
                Instruction::Branch {
                    opcode,
                    registers,
                    target,
                } => {
                    let taken = match *opcode {
                        0x28..=0x2a => true,
                        0x32..=0x37 => {
                            let a = *regs.get(registers[0] as usize).ok_or(DalvikError::BadCode)?;
                            let b = *regs.get(registers[1] as usize).ok_or(DalvikError::BadCode)?;
                            let (a, b) = (a as u32 as i32, b as u32 as i32);
                            match *opcode {
                                0x32 => a == b,
                                0x33 => a != b,
                                0x34 => a < b,
                                0x35 => a >= b,
                                0x36 => a > b,
                                0x37 => a <= b,
                                _ => false,
                            }
                        }
                        0x38..=0x3d => {
                            let a = *regs.get(registers[0] as usize).ok_or(DalvikError::BadCode)?;
                            let a = a as u32 as i32;
                            match *opcode {
                                0x38 => a == 0,
                                0x39 => a != 0,
                                0x3a => a < 0,
                                0x3b => a >= 0,
                                0x3c => a > 0,
                                0x3d => a <= 0,
                                _ => false,
                            }
                        }
                        other => return Err(DalvikError::UnsupportedOpcode(other)),
                    };
                    if taken {
                        next_pc = *target;
                    }
                }
                Instruction::Invoke {
                    opcode,
                    registers,
                    method,
                } => {
                    let is_static = matches!(*opcode, 0x71 | 0x77);
                    let result = self.invoke_from_registers(
                        *method,
                        *opcode,
                        registers,
                        &regs,
                        is_static,
                        owner_class,
                        depth + 1,
                    )?;
                    self.pending_result = Some(result);
                }
                Instruction::Switch {
                    opcode,
                    register,
                    payload,
                } => {
                    let key = *regs.get(*register as usize).ok_or(DalvikError::BadCode)?
                        as u32 as i32;
                    let payload_instruction = code
                        .instructions
                        .iter()
                        .find(|entry| entry.pc == *payload)
                        .map(|entry| &entry.instruction);
                    let target = match (*opcode, payload_instruction) {
                        (0x2b, Some(Instruction::PackedSwitch(packed))) => {
                            let index = key.wrapping_sub(packed.first_key);
                            if index >= 0 {
                                packed.targets.get(index as usize).copied()
                            } else {
                                None
                            }
                        }
                        (0x2c, Some(Instruction::SparseSwitch(sparse))) => sparse
                            .keys
                            .binary_search(&key)
                            .ok()
                            .and_then(|index| sparse.targets.get(index).copied()),
                        _ => return Err(DalvikError::BadCode),
                    };
                    if let Some(target) = target {
                        if target < 0 {
                            return Err(DalvikError::BadCode);
                        }
                        next_pc = target as u32;
                    }
                }
                Instruction::FillArrayData { register, payload, .. } => {
                    let payload_instruction = code
                        .instructions
                        .iter()
                        .find(|entry| entry.pc == *payload)
                        .map(|entry| &entry.instruction);
                    let (width, count, data) = match payload_instruction {
                        Some(Instruction::FillArray(fill)) => (
                            fill.element_width as usize,
                            fill.element_count as usize,
                            fill.data.as_slice(),
                        ),
                        _ => return Err(DalvikError::BadCode),
                    };
                    if !matches!(width, 1 | 2 | 4 | 8) {
                        return Err(DalvikError::BadCode);
                    }
                    let needed = count.checked_mul(width).ok_or(DalvikError::BadCode)?;
                    if data.len() < needed {
                        return Err(DalvikError::BadCode);
                    }
                    let array_handle = *regs
                        .get(*register as usize)
                        .ok_or(DalvikError::BadCode)?;
                    let array = self.array_mut(array_handle)?;
                    if count > array.len() {
                        return Err(DalvikError::ArrayIndexOutOfBounds);
                    }
                    for index in 0..count {
                        let mut value: u64 = 0;
                        for byte_index in 0..width {
                            let byte = *data
                                .get(index * width + byte_index)
                                .ok_or(DalvikError::BadCode)?;
                            value |= (byte as u64) << (8 * byte_index);
                        }
                        let slot = array
                            .get_mut(index)
                            .ok_or(DalvikError::ArrayIndexOutOfBounds)?;
                        *slot = value;
                    }
                }
                Instruction::FilledNewArray {
                    array_type,
                    registers,
                    ..
                } => {
                    let descriptor =
                        dex::type_descriptor(self.data, *array_type).map_err(|_| DalvikError::BadDex)?;
                    if !descriptor.starts_with(b"[") || descriptor.len() < 2 {
                        return Err(DalvikError::BadArrayType);
                    }
                    let element = *descriptor.get(1).ok_or(DalvikError::BadArrayType)?;
                    let wide = element == b'J' || element == b'D';
                    let words = registers.len();
                    if wide && words % 2 != 0 {
                        return Err(DalvikError::BadArguments);
                    }
                    let count = if wide { words / 2 } else { words };
                    if count > MAX_ARRAY_LENGTH {
                        return Err(DalvikError::ArrayTooLarge);
                    }
                    let mut data = Vec::with_capacity(count);
                    let mut word = 0usize;
                    while word < words {
                        let reg = *registers.get(word).ok_or(DalvikError::BadCode)? as usize;
                        let value = *regs.get(reg).ok_or(DalvikError::BadCode)?;
                        let normalized = match element {
                            b'Z' => value & 1,
                            b'B' => (value as i8 as i64) as u64,
                            b'C' => (value as u16) as u64,
                            b'S' => (value as i16 as i64) as u64,
                            b'I' | b'F' => (value as u32 as i32 as i64) as u64,
                            _ => value,
                        };
                        data.push(normalized);
                        word += if wide { 2 } else { 1 };
                    }
                    let handle = self.allocate_array_with(data, *array_type);
                    self.pending_result = Some(handle);
                }
                Instruction::InvokeCustom { opcode, .. } => {
                    return Err(DalvikError::UnsupportedOpcode(*opcode));
                }
                Instruction::InvokePolymorphic { opcode, .. } => {
                    return Err(DalvikError::UnsupportedOpcode(*opcode));
                }
                Instruction::PackedSwitch(_)
                | Instruction::SparseSwitch(_)
                | Instruction::FillArray(_) => {
                    return Err(DalvikError::BadCode);
                }
                }
                Ok(None)
            })();

            match step {
                Ok(Some(value)) => return Ok(value),
                Ok(None) => {}
                Err(error) => {
                    if let Some(target) = self.catch_target(&code, pc, &error) {
                        self.pending_result = None;
                        self.pending_exception = self.exception_handle_for(&error);
                        next_pc = target;
                    } else {
                        return Err(error);
                    }
                }
            }

            pc = next_pc;
            if next_pc != decoded.pc + decoded.len {
                instruction_index = code
                    .instructions
                    .iter()
                    .position(|candidate| candidate.pc == next_pc)
                    .ok_or(DalvikError::BadCode)?;
            } else {
                instruction_index += 1;
            }
        }
        // Falling off the end is not a return in verified Dalvik code.
        Err(DalvikError::BadCode)
    }

    /// Finds the handler for `error` raised at `pc`: the try item covering
    /// that instruction is asked for a typed catch (or the catch-all). A
    /// thrown object matches when its class, or a superclass this file
    /// defines, has the catch's descriptor. A runtime fault matches only the
    /// catch whose descriptor is exactly that runtime exception class.
    fn catch_target(&self, code: &DecodedCode, pc: u32, error: &DalvikError) -> Option<u32> {
        let covered = code.tries.iter().find(|item| {
            pc >= item.start_addr
                && pc < item.start_addr.saturating_add(item.insn_count as u32)
        })?;
        let (thrown_class, thrown_descriptor) = match error {
            DalvikError::Thrown(handle) => {
                let object = self.object(*handle).ok()?;
                if object.class_def != NO_TYPE {
                    (Some(object.class_def), None)
                } else if let Some(descriptor) = object.exception_descriptor {
                    (None, Some(descriptor))
                } else {
                    return None;
                }
            }
            _ => (None, None),
        };
        for catch in &covered.handler.catches {
            let descriptor = dex::type_descriptor(self.data, catch.type_idx).ok()?;
            let matched = match thrown_class {
                Some(class_def) => self.class_chain_matches(class_def, descriptor),
                None => {
                    let exception = thrown_descriptor.or_else(|| runtime_exception_descriptor(error));
                    exception == Some(descriptor)
                }
            };
            if matched {
                return Some(catch.addr);
            }
        }
        covered.handler.catch_all
    }

    /// Returns the heap handle a catch handler sees through `move-exception`:
    /// the thrown object itself, or a fresh exception object for a runtime
    /// fault. A runtime exception uses its class definition when the DEX
    /// defines that class, otherwise a synthetic handle carries the descriptor.
    fn exception_handle_for(&mut self, error: &DalvikError) -> Option<u64> {
        match error {
            DalvikError::Thrown(handle) => Some(*handle),
            other => {
                let descriptor = runtime_exception_descriptor(other)?;
                if let Some(class_def) = self.class_def_index_for_descriptor(descriptor) {
                    return Some(self.allocate(class_def));
                }
                self.heap.push(Object {
                    class_def: NO_TYPE,
                    fields: Vec::new(),
                    string_index: None,
                    owned_string: None,
                    builder_text: None,
                    builder_capacity: None,
                    locale_tag: None,
                    charset_name: None,
                    external_class: None,
                    boxed_value: None,
                    array: None,
                    array_type: None,
                    class_object: None,
                    exception_descriptor: Some(descriptor),
                    items: None,
            cursor: 0,
            monitor_depth: 0,
                });
                Some(self.heap.len() as u64)
            }
        }
    }

    /// True when the descriptor of `class_def`, one of its superclasses
    /// defined in this file, or one of their interfaces or super-interfaces
    /// equals `descriptor`.
    fn class_chain_matches(&self, class_def: u32, descriptor: &[u8]) -> bool {
        let mut current = Some(class_def);
        for _ in 0..64 {
            let def_index = match current {
                Some(index) => index,
                None => return false,
            };
            if dex::class_descriptor(self.data, def_index).ok() == Some(descriptor) {
                return true;
            }
            let item = match dex::class_def(self.data, def_index) {
                Ok(item) => item,
                Err(_) => return false,
            };
            if self.interfaces_match(item.interfaces_off, descriptor, 0) {
                return true;
            }
            current = item
                .superclass_idx
                .and_then(|super_idx| self.class_def_index_for_type(super_idx));
        }
        false
    }

    /// True when one of the interfaces in `interfaces_off`, or one of their
    /// super-interfaces, has `descriptor`.
    fn interfaces_match(&self, interfaces_off: u32, descriptor: &[u8], depth: u32) -> bool {
        if interfaces_off == 0 || depth > 32 {
            return false;
        }
        let interfaces = match dex::type_list(self.data, interfaces_off) {
            Ok(list) => list,
            Err(_) => return false,
        };
        for interface_idx in interfaces {
            let iface_desc = match dex::type_descriptor(self.data, interface_idx) {
                Ok(desc) => desc,
                Err(_) => continue,
            };
            if iface_desc == descriptor {
                return true;
            }
            if let Some(iface_def) = self.class_def_index_for_type(interface_idx) {
                if let Ok(item) = dex::class_def(self.data, iface_def) {
                    if self.interfaces_match(item.interfaces_off, descriptor, depth + 1) {
                        return true;
                    }
                }
            }
        }
        false
    }

    /// True when the heap value `handle` is an instance of the type named by
    /// `target_idx`. Zero (null) is never an instance. A value outside the
    /// heap is a bad code reference, not an instance.
    fn value_is_instance(&self, handle: u64, target_idx: u32) -> Result<bool, DalvikError> {
        let target = dex::type_descriptor(self.data, target_idx).map_err(|_| DalvikError::BadDex)?;
        self.value_is_descriptor_instance(handle, target)
    }

    /// True when the heap value `handle` is an instance of `target`.
    fn value_is_descriptor_instance(&self, handle: u64, target: &[u8]) -> Result<bool, DalvikError> {
        if handle == 0 {
            return Ok(false);
        }
        let object = self
            .heap
            .get(handle as usize - 1)
            .ok_or(DalvikError::BadCode)?;
        if object.class_object.is_some() {
            return Ok(target == b"Ljava/lang/Class;" || target == b"Ljava/lang/Object;");
        }
        if let Some(array_type) = object.array_type {
            if target == b"Ljava/lang/Object;" {
                return Ok(true);
            }
            if !target.starts_with(b"[") {
                return Ok(false);
            }
            let source = dex::type_descriptor(self.data, array_type).map_err(|_| DalvikError::BadDex)?;
            if source == target {
                return Ok(true);
            }
            let source_element = source.get(1..).ok_or(DalvikError::BadArrayType)?;
            let target_element = target.get(1..).ok_or(DalvikError::BadArrayType)?;
            return self.array_element_assignable(source_element, target_element);
        }
        if let Some(descriptor) = object.external_class {
            if target == descriptor || target == b"Ljava/lang/Object;" {
                return Ok(true);
            }
            if descriptor == b"Ljava/lang/StringBuilder;"
                && target == b"Ljava/lang/CharSequence;"
            {
                return Ok(true);
            }
            if (descriptor == b"Ljava/lang/Integer;"
                || descriptor == b"Ljava/lang/Long;"
                || descriptor == b"Ljava/lang/Float;"
                || descriptor == b"Ljava/lang/Double;")
                && target == b"Ljava/lang/Number;"
            {
                return Ok(true);
            }
            return Ok(false);
        }
        if object.string_index.is_some() || object.owned_string.is_some() {
            return Ok(target == b"Ljava/lang/String;" || target == b"Ljava/lang/Object;");
        }
        if let Some(descriptor) = object.exception_descriptor {
            return Ok(target == descriptor || target == b"Ljava/lang/Object;");
        }
        if object.class_def == NO_TYPE {
            return Err(DalvikError::BadCode);
        }
        if target == b"Ljava/lang/Object;" {
            return Ok(true);
        }
        Ok(self.class_chain_matches(object.class_def, target))
    }

    /// True when an array whose element type is `source` is assignable to an
    /// array whose element type is `target`: equal types, target
    /// `java.lang.Object`, covariant reference arrays, and class/interface
    /// element assignability through the defined class hierarchy. Primitive
    /// element types match only when equal.
    fn array_element_assignable(
        &self,
        mut source: &[u8],
        mut target: &[u8],
    ) -> Result<bool, DalvikError> {
        loop {
            if source == target {
                return Ok(true);
            }
            let source_is_reference = source.starts_with(b"L") || source.starts_with(b"[");
            if target == b"Ljava/lang/Object;" {
                return Ok(source_is_reference);
            }
            let source_is_array = source.starts_with(b"[");
            let target_is_array = target.starts_with(b"[");
            if target_is_array {
                if !source_is_array {
                    return Ok(false);
                }
                source = source.get(1..).ok_or(DalvikError::BadArrayType)?;
                target = target.get(1..).ok_or(DalvikError::BadArrayType)?;
                continue;
            }
            if source_is_array {
                return Ok(false);
            }
            if !source.starts_with(b"L") || !target.starts_with(b"L") {
                return Ok(false);
            }
            if let Some(class_def) = self.class_def_index_for_descriptor(source) {
                return Ok(self.class_chain_matches(class_def, target));
            }
            return Ok(false);
        }
    }

    fn object_mut(&mut self, handle: u64) -> Result<&mut Object, DalvikError> {
        if handle == 0 {
            return Err(DalvikError::NullReference);
        }
        self.heap
            .get_mut(handle as usize - 1)
            .ok_or(DalvikError::NullReference)
    }

    /// Finds the method that handles a virtual call on `class_def`: the
    /// class's own declaration first, then each superclass defined in this
    /// DEX. Returns the first member whose name and prototype match.
    fn find_virtual_method(&self, class_def: u32, name_idx: u32, proto_idx: u32) -> Option<u32> {
        let mut current = Some(class_def);
        for _ in 0..64 {
            let def_index = current?;
            if let Ok(Some(members)) = dex::class_data(self.data, def_index) {
                for member in members
                    .direct_methods
                    .iter()
                    .chain(members.virtual_methods.iter())
                {
                    if let Ok(candidate) = dex::method_id(self.data, member.index) {
                        if candidate.name_idx == name_idx && candidate.proto_idx == proto_idx {
                            return Some(member.index);
                        }
                    }
                }
            }
            let class_def_item = dex::class_def(self.data, def_index).ok()?;
            current = class_def_item
                .superclass_idx
                .and_then(|super_idx| self.class_def_index_for_type(super_idx));
        }
        None
    }

    /// Finds a default method with code declared by an interface that
    /// `class_def` implements, directly or through a superclass or a
    /// super-interface. Abstract interface declarations are skipped: they
    /// have no code to run.
    fn find_interface_default(
        &self,
        class_def: u32,
        name_idx: u32,
        proto_idx: u32,
    ) -> Option<u32> {
        let mut current = Some(class_def);
        for _ in 0..64 {
            let owner = current?;
            let item = dex::class_def(self.data, owner).ok()?;
            if let Some(found) =
                self.find_in_interfaces(item.interfaces_off, name_idx, proto_idx, 0)
            {
                return Some(found);
            }
            current = item
                .superclass_idx
                .and_then(|super_idx| self.class_def_index_for_type(super_idx));
        }
        None
    }

    /// Searches one `interfaces_off` list and each listed interface's own
    /// super-interfaces for a matching method that carries a code item.
    fn find_in_interfaces(
        &self,
        interfaces_off: u32,
        name_idx: u32,
        proto_idx: u32,
        depth: u32,
    ) -> Option<u32> {
        if interfaces_off == 0 || depth > 32 {
            return None;
        }
        let interfaces = dex::type_list(self.data, interfaces_off).ok()?;
        for interface_idx in interfaces {
            let iface_def = match self.class_def_index_for_type(interface_idx) {
                Some(index) => index,
                None => continue,
            };
            if let Ok(Some(members)) = dex::class_data(self.data, iface_def) {
                for member in members
                    .direct_methods
                    .iter()
                    .chain(members.virtual_methods.iter())
                {
                    if member.code_off.is_none() {
                        continue;
                    }
                    if let Ok(candidate) = dex::method_id(self.data, member.index) {
                        if candidate.name_idx == name_idx && candidate.proto_idx == proto_idx {
                            return Some(member.index);
                        }
                    }
                }
            }
            if let Ok(item) = dex::class_def(self.data, iface_def) {
                if let Some(found) = self.find_in_interfaces(
                    item.interfaces_off,
                    name_idx,
                    proto_idx,
                    depth + 1,
                ) {
                    return Some(found);
                }
            }
        }
        None
    }

    /// Returns the superclass of `class_def` when this file defines it.
    fn super_class_def(&self, class_def: u32) -> Option<u32> {
        let def = dex::class_def(self.data, class_def).ok()?;
        def.superclass_idx
            .and_then(|super_idx| self.class_def_index_for_type(super_idx))
    }

    /// Resolves an `invoke-*` instruction's register list into typed arguments.
    #[allow(clippy::too_many_arguments)]
    fn invoke_from_registers(
        &mut self,
        method_idx: u32,
        opcode: u8,
        arg_registers: &[u16],
        caller_regs: &[u64],
        static_call: bool,
        caller_class: u32,
        depth: u32,
    ) -> Result<u64, DalvikError> {
        if depth > MAX_DEPTH {
            return Err(DalvikError::DepthLimit);
        }
        let method = dex::method_id(self.data, method_idx).map_err(|_| DalvikError::BadDex)?;
        let class_descriptor =
            dex::type_descriptor(self.data, method.class_idx).map_err(|_| DalvikError::BadDex)?;
        let method_name =
            dex::string(self.data, method.name_idx).map_err(|_| DalvikError::BadDex)?;
        let params = self.param_types(method_idx)?;

        let mut cursor = 0usize;
        let receiver = if static_call {
            None
        } else {
            let register = *arg_registers.get(cursor).ok_or(DalvikError::BadArguments)?;
            cursor += 1;
            Some(
                *caller_regs
                    .get(register as usize)
                    .ok_or(DalvikError::BadCode)?,
            )
        };
        let mut args = Vec::with_capacity(params.len());
        for param in &params {
            let descriptor =
                dex::type_descriptor(self.data, *param).map_err(|_| DalvikError::BadDex)?;
            let wide = descriptor == b"J" || descriptor == b"D";
            let register = *arg_registers.get(cursor).ok_or(DalvikError::BadArguments)?;
            let value = *caller_regs
                .get(register as usize)
                .ok_or(DalvikError::BadCode)?;
            args.push(value);
            cursor += if wide { 2 } else { 1 };
        }
        if cursor != arg_registers.len() {
            return Err(DalvikError::BadArguments);
        }
        if !static_call && receiver == Some(0) {
            return Err(DalvikError::NullReference);
        }

        // `invoke-virtual` and `invoke-interface` call the receiver's own
        // implementation of the named method, not necessarily the method id's
        // declaring class. A class or superclass declaration wins; when none
        // exists, an implemented interface's default method runs. String and
        // array handles have no class_def and fall through to the external
        // bridge below.
        let mut target_method = method_idx;
        if matches!(opcode, 0x6e | 0x72 | 0x74 | 0x78) {
            if let Some(receiver_handle) = receiver {
                if let Ok(object) = self.object(receiver_handle) {
                    if object.class_def != NO_TYPE {
                        if let Some(dispatched) = self.find_virtual_method(
                            object.class_def,
                            method.name_idx,
                            method.proto_idx,
                        ) {
                            target_method = dispatched;
                        } else if let Some(dispatched) = self.find_interface_default(
                            object.class_def,
                            method.name_idx,
                            method.proto_idx,
                        ) {
                            target_method = dispatched;
                        }
                    }
                }
            }
        } else if opcode == 0x6f || opcode == 0x75 {
            // `invoke-super` starts at the superclass of the class that
            // declares the executing method, not at the receiver's class. A
            // parent override in that chain wins over a grandparent one.
            if let Some(super_def) = self.super_class_def(caller_class) {
                if let Some(dispatched) = self.find_virtual_method(
                    super_def,
                    method.name_idx,
                    method.proto_idx,
                ) {
                    target_method = dispatched;
                }
            }
        }
        if self.method_member(target_method).is_none() {
            return self.invoke_external(
                method_idx,
                class_descriptor,
                method_name,
                &params,
                receiver,
                &args,
                static_call,
                depth,
            );
        }
        self.invoke_with_values(target_method, receiver, &args, depth)
    }

    /// java.lang.Integer radix methods: parseInt(String,int),
    /// toString(int,int), toHexString, toBinaryString and toOctalString.
    /// Kept out of `invoke_external` so the unoptimized kernel build does not
    /// carry these locals in that already-large stack frame.
    #[inline(never)]
    fn invoke_integer_radix(
        &mut self,
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
    ) -> Option<Result<u64, DalvikError>> {
        if method_name == b"parseInt" && params.len() == 2 && args.len() == 2 {
            let param0 = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            let param1 = match dex::type_descriptor(self.data, params[1]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param0 != b"Ljava/lang/String;" || param1 != b"I" {
                return None;
            }
            let radix = args[1] as u32 as i32;
            if !(2..=36).contains(&radix) {
                return Some(Err(DalvikError::NumberFormat));
            }
            let bytes = match self.string_bytes(args[0]) {
                Some(value) => value,
                None => return Some(Err(DalvikError::BadArguments)),
            };
            let text = match core::str::from_utf8(bytes) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::NumberFormat)),
            };
            let value = match i32::from_str_radix(text, radix as u32) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::NumberFormat)),
            };
            return Some(Ok(value as u32 as u64));
        }
        if method_name == b"toString" && params.len() == 2 && args.len() == 2 {
            let param0 = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            let param1 = match dex::type_descriptor(self.data, params[1]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param0 != b"I" || param1 != b"I" {
                return None;
            }
            let value = args[0] as u32 as i32;
            let given_radix = args[1] as u32 as i32;
            let radix = if (2..=36).contains(&given_radix) {
                given_radix as u32
            } else {
                10
            };
            let mut text = Vec::new();
            append_i32_radix(&mut text, value, radix);
            return Some(Ok(self.allocate_owned_string(text)));
        }
        if (method_name == b"toHexString"
            || method_name == b"toBinaryString"
            || method_name == b"toOctalString")
            && params.len() == 1
            && args.len() == 1
        {
            let param = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param != b"I" {
                return None;
            }
            let radix = match method_name {
                b"toHexString" => 16,
                b"toBinaryString" => 2,
                _ => 8,
            };
            let mut text = Vec::new();
            append_u32_radix(&mut text, args[0] as u32, radix);
            return Some(Ok(self.allocate_owned_string(text)));
        }
        None
    }

    /// java.lang.Long radix methods: parseLong(String,int),
    /// toString(long,int), toHexString, toBinaryString and toOctalString.
    /// Kept out of `invoke_external` so the unoptimized kernel build does not
    /// carry these locals in that already-large stack frame.
    #[inline(never)]
    fn invoke_long_radix(
        &mut self,
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
    ) -> Option<Result<u64, DalvikError>> {
        if method_name == b"parseLong" && params.len() == 2 && args.len() == 2 {
            let param0 = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            let param1 = match dex::type_descriptor(self.data, params[1]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param0 != b"Ljava/lang/String;" || param1 != b"I" {
                return None;
            }
            let radix = args[1] as u32 as i32;
            if !(2..=36).contains(&radix) {
                return Some(Err(DalvikError::NumberFormat));
            }
            let bytes = match self.string_bytes(args[0]) {
                Some(value) => value,
                None => return Some(Err(DalvikError::BadArguments)),
            };
            let text = match core::str::from_utf8(bytes) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::NumberFormat)),
            };
            let value = match i64::from_str_radix(text, radix as u32) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::NumberFormat)),
            };
            return Some(Ok(value as u64));
        }
        if method_name == b"toString" && params.len() == 2 && args.len() == 2 {
            let param0 = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            let param1 = match dex::type_descriptor(self.data, params[1]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param0 != b"J" || param1 != b"I" {
                return None;
            }
            let value = args[0] as i64;
            let given_radix = args[1] as u32 as i32;
            let radix = if (2..=36).contains(&given_radix) {
                given_radix as u32
            } else {
                10
            };
            let mut text = Vec::new();
            append_i64_radix(&mut text, value, radix);
            return Some(Ok(self.allocate_owned_string(text)));
        }
        if (method_name == b"toHexString"
            || method_name == b"toBinaryString"
            || method_name == b"toOctalString")
            && params.len() == 1
            && args.len() == 1
        {
            let param = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param != b"J" {
                return None;
            }
            let radix = match method_name {
                b"toHexString" => 16,
                b"toBinaryString" => 2,
                _ => 8,
            };
            let mut text = Vec::new();
            append_u64_radix(&mut text, args[0], radix);
            return Some(Ok(self.allocate_owned_string(text)));
        }
        None
    }

    fn array_descriptor(&self, handle: u64) -> Result<&[u8], DalvikError> {
        let array_type = self
            .object(handle)?
            .array_type
            .ok_or(DalvikError::NotAnArray)?;
        dex::type_descriptor(self.data, array_type).map_err(|_| DalvikError::BadDex)
    }

    fn char_array_units(&self, handle: u64) -> Result<Vec<u16>, DalvikError> {
        if self.array_descriptor(handle)? != b"[C" {
            return Err(DalvikError::BadArguments);
        }
        let array = self.array(handle)?;
        Ok(array.iter().map(|value| *value as u16).collect())
    }

    fn byte_array_bytes(&self, handle: u64) -> Result<Vec<u8>, DalvikError> {
        if self.array_descriptor(handle)? != b"[B" {
            return Err(DalvikError::BadArguments);
        }
        let array = self.array(handle)?;
        Ok(array.iter().map(|value| *value as u8).collect())
    }

    /// Synthetic java.lang.String constructors and byte/char conversions:
    /// `<init>()`, `<init>(String)`, `<init>(char[])`, `<init>(byte[])`,
    /// `getBytes()`, `toCharArray()`, `compareTo(String)` and
    /// `String.valueOf(char[])`. This dispatcher stays small and calls
    /// separate `#[inline(never)]` helpers so the unoptimized kernel build
    /// does not grow the stack of `invoke_external` callers.
    #[inline(never)]
    fn invoke_string_bytes(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        receiver: Option<u64>,
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        if class_descriptor != b"Ljava/lang/String;" {
            return None;
        }
        if static_call {
            if (method_name == b"valueOf" || method_name == b"copyValueOf")
                && ((params.len() == 1 && args.len() == 1)
                    || (params.len() == 3 && args.len() == 3))
            {
                return self.invoke_string_value_of_chars(params, args);
            }
            return None;
        }
        if method_name == b"<init>" {
            return self.invoke_string_init(receiver, params, args);
        }
        if params.is_empty() && args.is_empty() {
            if method_name == b"getBytes" {
                return match receiver {
                    Some(handle) => self.invoke_string_get_bytes(handle),
                    None => Some(Err(DalvikError::BadArguments)),
                };
            }
            if method_name == b"toCharArray" {
                return match receiver {
                    Some(handle) => self.invoke_string_to_chars(handle),
                    None => Some(Err(DalvikError::BadArguments)),
                };
            }
        }
        if method_name == b"getBytes" && params.len() == 1 && args.len() == 1 {
            let param = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param != b"Ljava/lang/String;" && param != b"Ljava/nio/charset/Charset;" {
                return None;
            }
            return match receiver {
                Some(handle) => self.invoke_string_get_bytes_charset(handle, args[0]),
                None => Some(Err(DalvikError::BadArguments)),
            };
        }
        if method_name == b"compareTo" && params.len() == 1 && args.len() == 1 {
            return match receiver {
                Some(handle) => self.invoke_string_compare_to(handle, params, args),
                None => Some(Err(DalvikError::BadArguments)),
            };
        }
        None
    }

    #[inline(never)]
    fn invoke_string_init(
        &mut self,
        receiver: Option<u64>,
        params: &[u32],
        args: &[u64],
    ) -> Option<Result<u64, DalvikError>> {
        let handle = match receiver {
            Some(value) => value,
            None => return Some(Err(DalvikError::BadArguments)),
        };
        if params.is_empty() && args.is_empty() {
            let object = match self.object_mut(handle) {
                Ok(value) => value,
                Err(error) => return Some(Err(error)),
            };
            match object.owned_string.as_mut() {
                Some(bytes) => bytes.clear(),
                None => return Some(Err(DalvikError::BadArguments)),
            }
            return Some(Ok(0));
        }
        if params.len() == 3 && args.len() == 3 {
            let array = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            let offset_type = match dex::type_descriptor(self.data, params[1]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            let count_type = match dex::type_descriptor(self.data, params[2]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if (array != b"[C" && array != b"[B")
                || offset_type != b"I"
                || count_type != b"I"
            {
                return None;
            }
            if args[0] == 0 {
                return Some(Err(DalvikError::NullReference));
            }
            let char_units = if array == b"[C" {
                match self.char_array_units(args[0]) {
                    Ok(value) => Some(value),
                    Err(error) => return Some(Err(error)),
                }
            } else {
                None
            };
            let byte_units = if array == b"[B" {
                match self.byte_array_bytes(args[0]) {
                    Ok(value) => Some(value),
                    Err(error) => return Some(Err(error)),
                }
            } else {
                None
            };
            let total = match (&char_units, &byte_units) {
                (Some(units), _) => units.len(),
                (_, Some(bytes)) => bytes.len(),
                _ => return Some(Err(DalvikError::BadArguments)),
            };
            let offset = args[1] as u32 as i32;
            let count = args[2] as u32 as i32;
            if offset < 0
                || count < 0
                || offset as usize > total
                || count as usize > total - offset as usize
            {
                return Some(Err(DalvikError::StringIndexOutOfBounds));
            }
            let bytes = match (&char_units, &byte_units) {
                (Some(units), _) => {
                    mutf8_from_units(&units[offset as usize..offset as usize + count as usize])
                }
                (_, Some(raw)) => {
                    let units = utf8_bytes_to_utf16_units(
                        &raw[offset as usize..offset as usize + count as usize],
                    );
                    mutf8_from_units(&units)
                }
                _ => return Some(Err(DalvikError::BadArguments)),
            };
            let object = match self.object_mut(handle) {
                Ok(value) => value,
                Err(error) => return Some(Err(error)),
            };
            match object.owned_string.as_mut() {
                Some(slot) => *slot = bytes,
                None => return Some(Err(DalvikError::BadArguments)),
            }
            return Some(Ok(0));
        }
        if (params.len() == 2 && args.len() == 2) || (params.len() == 4 && args.len() == 4) {
            let array_type = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if array_type != b"[B" {
                return None;
            }
            let (offset, count, charset_handle) = if params.len() == 2 {
                let charset_type = match dex::type_descriptor(self.data, params[1]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                if charset_type != b"Ljava/lang/String;"
                    && charset_type != b"Ljava/nio/charset/Charset;"
                {
                    return None;
                }
                (0i32, None, args[1])
            } else {
                let offset_type = match dex::type_descriptor(self.data, params[1]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                let count_type = match dex::type_descriptor(self.data, params[2]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                let charset_type = match dex::type_descriptor(self.data, params[3]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                if offset_type != b"I"
                    || count_type != b"I"
                    || (charset_type != b"Ljava/lang/String;"
                        && charset_type != b"Ljava/nio/charset/Charset;")
                {
                    return None;
                }
                (
                    args[1] as u32 as i32,
                    Some(args[2] as u32 as i32),
                    args[3],
                )
            };
            if args[0] == 0 || charset_handle == 0 {
                return Some(Err(DalvikError::NullReference));
            }
            let raw = match self.byte_array_bytes(args[0]) {
                Ok(value) => value,
                Err(error) => return Some(Err(error)),
            };
            let (start, length) = match count {
                None => (0usize, raw.len()),
                Some(count) => {
                    if offset < 0
                        || count < 0
                        || offset as usize > raw.len()
                        || count as usize > raw.len() - offset as usize
                    {
                        return Some(Err(DalvikError::StringIndexOutOfBounds));
                    }
                    (offset as usize, count as usize)
                }
            };
            let name = match self.charset_name_for_handle(charset_handle) {
                Ok(value) => value,
                Err(error) => return Some(Err(error)),
            };
            let units = match decode_charset(&name, &raw[start..start + length]) {
                Some(value) => value,
                None => return Some(Err(DalvikError::UnsupportedEncoding)),
            };
            let bytes = mutf8_from_units(&units);
            let object = match self.object_mut(handle) {
                Ok(value) => value,
                Err(error) => return Some(Err(error)),
            };
            match object.owned_string.as_mut() {
                Some(slot) => *slot = bytes,
                None => return Some(Err(DalvikError::BadArguments)),
            }
            return Some(Ok(0));
        }
        if params.len() != 1 || args.len() != 1 {
            return None;
        }
        let param = match dex::type_descriptor(self.data, params[0]) {
            Ok(value) => value,
            Err(_) => return Some(Err(DalvikError::BadDex)),
        };
        let bytes = match param {
            b"Ljava/lang/String;" => {
                if args[0] == 0 {
                    return Some(Err(DalvikError::NullReference));
                }
                match self.string_bytes(args[0]) {
                    Some(value) => value.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                }
            }
            b"[C" => {
                if args[0] == 0 {
                    return Some(Err(DalvikError::NullReference));
                }
                let units = match self.char_array_units(args[0]) {
                    Ok(value) => value,
                    Err(error) => return Some(Err(error)),
                };
                mutf8_from_units(&units)
            }
            b"[B" => {
                if args[0] == 0 {
                    return Some(Err(DalvikError::NullReference));
                }
                let raw = match self.byte_array_bytes(args[0]) {
                    Ok(value) => value,
                    Err(error) => return Some(Err(error)),
                };
                let units = utf8_bytes_to_utf16_units(&raw);
                mutf8_from_units(&units)
            }
            _ => return None,
        };
        let object = match self.object_mut(handle) {
            Ok(value) => value,
            Err(error) => return Some(Err(error)),
        };
        match object.owned_string.as_mut() {
            Some(slot) => *slot = bytes,
            None => return Some(Err(DalvikError::BadArguments)),
        }
        Some(Ok(0))
    }

    fn charset_name_for_handle(&self, handle: u64) -> Result<Vec<u8>, DalvikError> {
        if handle == 0 {
            return Err(DalvikError::NullReference);
        }
        if let Some(bytes) = self.string_bytes(handle) {
            return Ok(bytes.to_vec());
        }
        let object = self.object(handle)?;
        object
            .charset_name
            .clone()
            .ok_or(DalvikError::BadArguments)
    }

    #[inline(never)]
    fn invoke_string_get_bytes(&mut self, handle: u64) -> Option<Result<u64, DalvikError>> {
        let units = match self.string_bytes(handle) {
            Some(bytes) => mutf8_utf16_units(bytes),
            None => return Some(Err(DalvikError::BadArguments)),
        };
        let utf8 = utf16_units_to_utf8(&units);
        Some(self.allocate_byte_array_from_raw(&utf8))
    }

    #[inline(never)]
    fn invoke_string_get_bytes_charset(
        &mut self,
        handle: u64,
        charset_handle: u64,
    ) -> Option<Result<u64, DalvikError>> {
        if charset_handle == 0 {
            return Some(Err(DalvikError::NullReference));
        }
        let name = match self.charset_name_for_handle(charset_handle) {
            Ok(bytes) => bytes,
            Err(error) => return Some(Err(error)),
        };
        let units = match self.string_bytes(handle) {
            Some(bytes) => mutf8_utf16_units(bytes),
            None => return Some(Err(DalvikError::BadArguments)),
        };
        let raw = match encode_charset(&name, &units) {
            Some(value) => value,
            None => return Some(Err(DalvikError::UnsupportedEncoding)),
        };
        Some(self.allocate_byte_array_from_raw(&raw))
    }

    fn allocate_byte_array_from_raw(&mut self, raw: &[u8]) -> Result<u64, DalvikError> {
        let type_index = self
            .type_index_for_descriptor(b"[B")
            .ok_or(DalvikError::BadDex)?;
        let data: Vec<u64> = raw
            .iter()
            .map(|byte| (*byte as i8 as i64) as u64)
            .collect();
        Ok(self.allocate_array_with(data, type_index))
    }

    #[inline(never)]
    fn invoke_string_to_chars(&mut self, handle: u64) -> Option<Result<u64, DalvikError>> {
        let units = match self.string_bytes(handle) {
            Some(bytes) => mutf8_utf16_units(bytes),
            None => return Some(Err(DalvikError::BadArguments)),
        };
        let type_index = match self.type_index_for_descriptor(b"[C") {
            Some(value) => value,
            None => return Some(Err(DalvikError::BadDex)),
        };
        let data: Vec<u64> = units.iter().map(|unit| *unit as u64).collect();
        Some(Ok(self.allocate_array_with(data, type_index)))
    }

    #[inline(never)]
    fn invoke_string_compare_to(
        &mut self,
        handle: u64,
        params: &[u32],
        args: &[u64],
    ) -> Option<Result<u64, DalvikError>> {
        let param = match dex::type_descriptor(self.data, params[0]) {
            Ok(value) => value,
            Err(_) => return Some(Err(DalvikError::BadDex)),
        };
        if param != b"Ljava/lang/String;" {
            return None;
        }
        if args[0] == 0 {
            return Some(Err(DalvikError::NullReference));
        }
        let other = match self.string_bytes(args[0]) {
            Some(bytes) => bytes.to_vec(),
            None => return Some(Err(DalvikError::BadArguments)),
        };
        let left = match self.string_bytes(handle) {
            Some(bytes) => mutf8_utf16_units(bytes),
            None => return Some(Err(DalvikError::BadArguments)),
        };
        let right = mutf8_utf16_units(&other);
        let shortest = if left.len() < right.len() {
            left.len()
        } else {
            right.len()
        };
        let mut index = 0usize;
        let mut result: i32 = 0;
        while index < shortest {
            if left[index] != right[index] {
                result = left[index] as i32 - right[index] as i32;
                break;
            }
            index += 1;
        }
        if result == 0 {
            result = left.len() as i32 - right.len() as i32;
        }
        Some(Ok(result as u32 as u64))
    }

    #[inline(never)]
    fn invoke_string_value_of_chars(
        &mut self,
        params: &[u32],
        args: &[u64],
    ) -> Option<Result<u64, DalvikError>> {
        let param = match dex::type_descriptor(self.data, params[0]) {
            Ok(value) => value,
            Err(_) => return Some(Err(DalvikError::BadDex)),
        };
        if param != b"[C" {
            return None;
        }
        if args[0] == 0 {
            return Some(Err(DalvikError::NullReference));
        }
        let units = match self.char_array_units(args[0]) {
            Ok(value) => value,
            Err(error) => return Some(Err(error)),
        };
        let bytes = if params.len() == 3 && args.len() == 3 {
            let offset_type = match dex::type_descriptor(self.data, params[1]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            let count_type = match dex::type_descriptor(self.data, params[2]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if offset_type != b"I" || count_type != b"I" {
                return None;
            }
            let offset = args[1] as u32 as i32;
            let count = args[2] as u32 as i32;
            if offset < 0
                || count < 0
                || offset as usize > units.len()
                || count as usize > units.len() - offset as usize
            {
                return Some(Err(DalvikError::StringIndexOutOfBounds));
            }
            mutf8_from_units(&units[offset as usize..offset as usize + count as usize])
        } else {
            mutf8_from_units(&units)
        };
        Some(Ok(self.allocate_owned_string(bytes)))
    }

    /// String offset and region methods over real MUTF-8 text:
    /// `startsWith(String, int)`, `regionMatches(int, String, int, int)`,
    /// `regionMatches(boolean, int, String, int, int)`, `equalsIgnoreCase(String)`,
    /// the no-locale `toUpperCase()`/`toLowerCase()` full Unicode case
    /// conversion (BMP and supplementary planes), and the `Locale` overloads
    /// with Turkish/Azeri dotted and dotless I, Greek final sigma and
    /// Lithuanian dot-above rules.
    #[inline(never)]
    fn invoke_string_region(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        receiver: Option<u64>,
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        if static_call || class_descriptor != b"Ljava/lang/String;" {
            return None;
        }
        let handle = match receiver {
            Some(value) => value,
            None => return Some(Err(DalvikError::BadArguments)),
        };
        match (method_name, params.len(), args.len()) {
            (b"equalsIgnoreCase", 1, 1) => {
                let other = match self.string_bytes(args[0]) {
                    Some(value) => value.to_vec(),
                    None => return Some(Ok(0)),
                };
                let text = match self.string_bytes(handle) {
                    Some(value) => value.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                let left = mutf8_utf16_units(&text);
                let right = mutf8_utf16_units(&other);
                if left.len() != right.len() {
                    return Some(Ok(0));
                }
                let same = left
                    .iter()
                    .zip(right.iter())
                    .all(|(first, second)| fold_unit(*first) == fold_unit(*second));
                Some(Ok(u64::from(same)))
            }
            (b"toUpperCase", 0, 0) | (b"toLowerCase", 0, 0) => {
                let text = match self.string_bytes(handle) {
                    Some(value) => value.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                let converted = case_convert_text(&text, method_name == b"toUpperCase");
                Some(Ok(self.allocate_owned_string(converted)))
            }
            (b"toUpperCase", 1, 1) | (b"toLowerCase", 1, 1) => {
                let param = match dex::type_descriptor(self.data, params[0]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                if param != b"Ljava/util/Locale;" {
                    return None;
                }
                if args[0] == 0 {
                    return Some(Err(DalvikError::NullReference));
                }
                let tag = match self.object(args[0]) {
                    Ok(object) => match &object.locale_tag {
                        Some(tag) => tag.clone(),
                        None => return Some(Err(DalvikError::BadArguments)),
                    },
                    Err(error) => return Some(Err(error)),
                };
                let text = match self.string_bytes(handle) {
                    Some(value) => value.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                let converted = case_convert_text_locale(
                    &text,
                    method_name == b"toUpperCase",
                    &locale_language(&tag),
                );
                Some(Ok(self.allocate_owned_string(converted)))
            }
            (b"compareToIgnoreCase", 1, 1) => {
                let param = match dex::type_descriptor(self.data, params[0]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                if param != b"Ljava/lang/String;" {
                    return None;
                }
                if args[0] == 0 {
                    return Some(Err(DalvikError::NullReference));
                }
                let other_bytes = match self.string_bytes(args[0]) {
                    Some(value) => value.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                let text = match self.string_bytes(handle) {
                    Some(value) => value.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                let left = mutf8_utf16_units(&text);
                let right = mutf8_utf16_units(&other_bytes);
                let shortest = if left.len() < right.len() {
                    left.len()
                } else {
                    right.len()
                };
                let mut result: i32 = 0;
                for index in 0..shortest {
                    let first = fold_unit(left[index]) as i32;
                    let second = fold_unit(right[index]) as i32;
                    if first != second {
                        result = first - second;
                        break;
                    }
                }
                if result == 0 {
                    result = left.len() as i32 - right.len() as i32;
                }
                Some(Ok(result as u32 as u64))
            }
            (b"contentEquals", 1, 1) => {
                let param = match dex::type_descriptor(self.data, params[0]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                if param != b"Ljava/lang/CharSequence;" {
                    return None;
                }
                if args[0] == 0 {
                    return Some(Err(DalvikError::NullReference));
                }
                let other = match self.char_sequence_units(args[0]) {
                    Some(value) => value,
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                let text = match self.string_bytes(handle) {
                    Some(value) => value.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                let units = mutf8_utf16_units(&text);
                Some(Ok(u64::from(units == other)))
            }
            (b"repeat", 1, 1) => {
                let count = args[0] as u32 as i32;
                if count < 0 {
                    return Some(Err(DalvikError::IllegalArgument));
                }
                let text = match self.string_bytes(handle) {
                    Some(value) => value.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                if count == 0 || text.is_empty() {
                    return Some(Ok(self.allocate_owned_string(Vec::new())));
                }
                let total = match text.len().checked_mul(count as usize) {
                    Some(value) if value <= MAX_STRING_BYTES => value,
                    _ => return Some(Err(DalvikError::OutOfMemory)),
                };
                let mut repeated = Vec::with_capacity(total);
                for _ in 0..count {
                    repeated.extend_from_slice(&text);
                }
                Some(Ok(self.allocate_owned_string(repeated)))
            }
            (b"startsWith", 2, 2) => {
                if args[0] == 0 {
                    return Some(Err(DalvikError::NullReference));
                }
                let prefix_bytes = match self.string_bytes(args[0]) {
                    Some(value) => value.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                let text_bytes = match self.string_bytes(handle) {
                    Some(value) => value.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                let offset = args[1] as u32 as i32;
                let units = mutf8_utf16_units(&text_bytes);
                let prefix = mutf8_utf16_units(&prefix_bytes);
                if offset < 0 {
                    return Some(Ok(0));
                }
                let start = offset as usize;
                if start > units.len() || units.len() - start < prefix.len() {
                    return Some(Ok(0));
                }
                let match_prefix = units[start..start + prefix.len()] == prefix[..];
                Some(Ok(u64::from(match_prefix)))
            }
            (b"regionMatches", 4, 4) | (b"regionMatches", 5, 5) => {
                let (ignore_case, base) = if params.len() == 5 {
                    let flag = match dex::type_descriptor(self.data, params[0]) {
                        Ok(b"Z") => args[0] != 0,
                        Ok(_) => return None,
                        Err(_) => return Some(Err(DalvikError::BadDex)),
                    };
                    let other_type = match dex::type_descriptor(self.data, params[2]) {
                        Ok(value) => value,
                        Err(_) => return Some(Err(DalvikError::BadDex)),
                    };
                    if other_type != b"Ljava/lang/String;" {
                        return None;
                    }
                    (flag, 1usize)
                } else {
                    let other_type = match dex::type_descriptor(self.data, params[1]) {
                        Ok(value) => value,
                        Err(_) => return Some(Err(DalvikError::BadDex)),
                    };
                    if other_type != b"Ljava/lang/String;" {
                        return None;
                    }
                    (false, 0usize)
                };
                let other_handle = args[base + 1];
                if other_handle == 0 {
                    return Some(Err(DalvikError::NullReference));
                }
                let other_bytes = match self.string_bytes(other_handle) {
                    Some(value) => value.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                let text_bytes = match self.string_bytes(handle) {
                    Some(value) => value.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                let toffset = args[base] as u32 as i32;
                let ooffset = args[base + 2] as u32 as i32;
                let length = args[base + 3] as u32 as i32;
                let units = mutf8_utf16_units(&text_bytes);
                let other = mutf8_utf16_units(&other_bytes);
                if toffset < 0 || ooffset < 0 {
                    return Some(Ok(0));
                }
                let to = toffset as i64;
                let oo = ooffset as i64;
                let len = length as i64;
                if to > units.len() as i64 - len || oo > other.len() as i64 - len {
                    return Some(Ok(0));
                }
                if len <= 0 {
                    return Some(Ok(1));
                }
                let start_this = to as usize;
                let start_other = oo as usize;
                let count = len as usize;
                let same = (0..count).all(|index| {
                    let first = units[start_this + index];
                    let second = other[start_other + index];
                    if ignore_case {
                        fold_unit(first) == fold_unit(second)
                    } else {
                        first == second
                    }
                });
                Some(Ok(u64::from(same)))
            }
            _ => None,
        }
    }

    /// Real `String.format(String, Object[])` and `String.formatted(Object[])`.
    /// Supports conversions `%s %S %b %B %d %o %x %X %n` and `%%`, the
    /// flags `- + space 0 , ( #`, width, precision for `%s`, argument index
    /// `n$` and the `<` previous-argument flag. A conversion the runtime does
    /// not implement (floating point, date/time, hash codes) is refused with
    /// `IllegalArgumentException` instead of being guessed.
    #[inline(never)]
    /// `String.matches`, `replaceAll`, `replaceFirst` and `split` through the
    /// bounded regex engine. Kept out of `invoke_external` for stack size.
    #[inline(never)]
    fn invoke_string_regex(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        receiver: Option<u64>,
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        if class_descriptor != b"Ljava/lang/String;" || static_call {
            return None;
        }
        let handle = receiver?;
        let pattern_arg = |index: usize| -> bool {
            char_param_is(self.data, params, index, b"Ljava/lang/String;")
        };
        if method_name == b"matches"
            && params.len() == 1
            && args.len() == 1
            && pattern_arg(0)
        {
            let input = match self.char_sequence_units(handle) {
                Some(value) => value,
                None => return Some(Err(DalvikError::BadArguments)),
            };
            if args[0] == 0 {
                return Some(Err(DalvikError::NullReference));
            }
            let pattern = match self.char_sequence_units(args[0]) {
                Some(value) => value,
                None => return Some(Err(DalvikError::NullReference)),
            };
            let regex = match crate::experimental::regex::compile(&pattern) {
                Ok(value) => value,
                Err(()) => return Some(Err(DalvikError::IllegalArgument)),
            };
            return Some(match regex.is_full_match(&input) {
                Ok(matched) => Ok(u64::from(matched)),
                Err(()) => Err(DalvikError::IllegalArgument),
            });
        }
        if (method_name == b"replaceAll" || method_name == b"replaceFirst")
            && params.len() == 2
            && args.len() == 2
            && pattern_arg(0)
            && pattern_arg(1)
        {
            let input = match self.char_sequence_units(handle) {
                Some(value) => value,
                None => return Some(Err(DalvikError::BadArguments)),
            };
            if args[0] == 0 || args[1] == 0 {
                return Some(Err(DalvikError::NullReference));
            }
            let pattern = match self.char_sequence_units(args[0]) {
                Some(value) => value,
                None => return Some(Err(DalvikError::NullReference)),
            };
            let replacement = match self.char_sequence_units(args[1]) {
                Some(value) => value,
                None => return Some(Err(DalvikError::NullReference)),
            };
            let regex = match crate::experimental::regex::compile(&pattern) {
                Ok(value) => value,
                Err(()) => return Some(Err(DalvikError::IllegalArgument)),
            };
            let all = method_name == b"replaceAll";
            let result = match crate::experimental::regex::replace(
                &input,
                &regex,
                &replacement,
                all,
            ) {
                Ok(value) => value,
                Err(()) => return Some(Err(DalvikError::IllegalArgument)),
            };
            let text = mutf8_from_units(&result);
            return Some(Ok(self.allocate_owned_string(text)));
        }
        let split_with_limit = params.len() == 2
            && args.len() == 2
            && pattern_arg(0)
            && char_param_is(self.data, params, 1, b"I");
        if method_name == b"split"
            && ((params.len() == 1 && args.len() == 1 && pattern_arg(0))
                || split_with_limit)
        {
            let input = match self.char_sequence_units(handle) {
                Some(value) => value,
                None => return Some(Err(DalvikError::BadArguments)),
            };
            if args[0] == 0 {
                return Some(Err(DalvikError::NullReference));
            }
            let pattern = match self.char_sequence_units(args[0]) {
                Some(value) => value,
                None => return Some(Err(DalvikError::NullReference)),
            };
            let regex = match crate::experimental::regex::compile(&pattern) {
                Ok(value) => value,
                Err(()) => return Some(Err(DalvikError::IllegalArgument)),
            };
            let limit = if split_with_limit {
                args[1] as u32 as i32
            } else {
                0
            };
            let pieces = match crate::experimental::regex::split(&input, &regex, limit) {
                Ok(value) => value,
                Err(()) => return Some(Err(DalvikError::IllegalArgument)),
            };
            let array_type = match self.type_index_for_descriptor(b"[Ljava/lang/String;") {
                Some(index) => index,
                None => return Some(Err(DalvikError::BadDex)),
            };
            let mut handles = Vec::new();
            for piece in pieces {
                let text = mutf8_from_units(&piece);
                handles.push(self.allocate_owned_string(text));
            }
            return Some(Ok(self.allocate_array_with(handles, array_type)));
        }
        None
    }

    fn find_declared_method_named(
        &self,
        class_def: u32,
        method_name: &[u8],
        arg_count: usize,
    ) -> Option<u32> {
        let members = dex::class_data(self.data, class_def).ok()??;
        for member in members
            .direct_methods
            .iter()
            .chain(members.virtual_methods.iter())
        {
            let method = dex::method_id(self.data, member.index).ok()?;
            if dex::string(self.data, method.name_idx).ok()? != method_name {
                continue;
            }
            let params = self.param_types(member.index).ok()?;
            if params.len() == arg_count {
                return Some(member.index);
            }
        }
        None
    }

    /// Calls a method the object's own class defines, using the receiver's
    /// class chain. Used for Iterable/Iterator/Consumer callbacks.
    fn call_object_named(
        &mut self,
        receiver: u64,
        method_name: &[u8],
        args: &[u64],
        depth: u32,
    ) -> Result<Option<u64>, DalvikError> {
        let class_def = match self.object(receiver) {
            Ok(object) => object.class_def,
            Err(_) => return Ok(None),
        };
        if class_def == NO_TYPE {
            return Ok(None);
        }
        let mut current = Some(class_def);
        for _ in 0..64 {
            let def_index = match current {
                Some(value) => value,
                None => break,
            };
            if let Some(method) =
                self.find_declared_method_named(def_index, method_name, args.len())
            {
                let result =
                    self.invoke_with_values(method, Some(receiver), args, depth + 1)?;
                return Ok(Some(result));
            }
            current = dex::class_def(self.data, def_index)
                .ok()
                .and_then(|item| item.superclass_idx)
                .and_then(|super_idx| self.class_def_index_for_type(super_idx));
        }
        Ok(None)
    }

    fn allocate_synthetic_items(
        &mut self,
        descriptor: &'static [u8],
        items: Vec<u64>,
        cursor: usize,
    ) -> u64 {
        self.heap.push(Object {
            class_def: NO_TYPE,
            fields: Vec::new(),
            string_index: None,
            owned_string: None,
            builder_text: None,
            builder_capacity: None,
            locale_tag: None,
            charset_name: None,
            external_class: Some(descriptor),
            boxed_value: None,
            array: None,
            array_type: None,
            class_object: None,
            exception_descriptor: None,
            items: Some(items),
            cursor,
            monitor_depth: 0,
        });
        self.heap.len() as u64
    }

    /// Compares two stream items by their UTF-16 text for `sorted()`.
    /// A null element is a NullPointerException and a non-text item is not
    /// Comparable, which Java reports as ClassCastException.
    fn compare_stream_text(
        &self,
        left: u64,
        right: u64,
    ) -> Result<core::cmp::Ordering, DalvikError> {
        if left == 0 || right == 0 {
            return Err(DalvikError::NullReference);
        }
        let left_text = self.char_sequence_units(left).ok_or(DalvikError::ClassCast)?;
        let right_text = self.char_sequence_units(right).ok_or(DalvikError::ClassCast)?;
        Ok(left_text.cmp(&right_text))
    }

    /// Removes repeated stream items, keeping the first occurrence in
    /// encounter order. Items are equal when their handles match or their
    /// text matches, as `distinct()` and `Collectors.toSet()` require.
    fn unique_stream_items(&self, items: &[u64]) -> Vec<u64> {
        let mut kept: Vec<u64> = Vec::new();
        for item in items {
            let mut seen = false;
            for previous in &kept {
                if *previous == *item {
                    seen = true;
                    break;
                }
                if let (Some(left), Some(right)) =
                    (self.string_bytes(*previous), self.string_bytes(*item))
                {
                    if left == right {
                        seen = true;
                        break;
                    }
                }
            }
            if !seen {
                kept.push(*item);
            }
        }
        kept
    }

    /// Serves the static factory methods of `java.util.stream.Collectors`
    /// that `Stream.collect()` understands: `toList()`, `toSet()` and the
    /// three `joining()` overloads. The collector handle stores its kind in
    /// the cursor (0 = list, 1 = set, 2 = joining) and, for `joining`, the
    /// delimiter, prefix and suffix handles in `items` (0 means empty).
    #[inline(never)]
    fn invoke_collectors(
        &mut self,
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
    ) -> Result<u64, DalvikError> {
        let (kind, parts): (usize, Vec<u64>) = match (method_name, params.len(), args.len()) {
            (b"toList", 0, 0) => (0, Vec::new()),
            (b"toSet", 0, 0) => (1, Vec::new()),
            (b"joining", 0, 0) => (2, vec![0, 0, 0]),
            (b"joining", 1, 1) => {
                if args[0] == 0 {
                    return Err(DalvikError::NullReference);
                }
                (2, vec![args[0], 0, 0])
            }
            (b"joining", 3, 3) => {
                if args[0] == 0 || args[1] == 0 || args[2] == 0 {
                    return Err(DalvikError::NullReference);
                }
                (2, vec![args[0], args[1], args[2]])
            }
            _ => return Err(DalvikError::UnsupportedOperation),
        };
        if kind == 2 {
            for part in &parts {
                if *part != 0 && self.char_sequence_units(*part).is_none() {
                    return Err(DalvikError::ClassCast);
                }
            }
        }
        Ok(self.allocate_synthetic_items(
            b"Ljava/util/stream/Collector;",
            parts,
            kind,
        ))
    }

    fn allocate_int_stream_units(&mut self, units: &[u16], code_points: bool) -> u64 {
        let items = if code_points {
            code_point_items_from_units(units)
        } else {
            units.iter().map(|unit| u64::from(*unit)).collect()
        };
        self.allocate_synthetic_items(b"Ljava/util/stream/IntStream;", items, 0)
    }

    /// `String.join(CharSequence, Iterable)` walks a real user object that
    /// implements `iterator()`, calling `hasNext()` and `next()` on its
    /// iterator. A null element appends the text `null`, as Java does.
    #[inline(never)]
    fn invoke_string_join_iterable(
        &mut self,
        delimiter_handle: u64,
        elements: u64,
        depth: u32,
    ) -> Result<u64, DalvikError> {
        let delimiter = self
            .char_sequence_units(delimiter_handle)
            .ok_or(DalvikError::BadArguments)?;
        let iterator = self
            .call_object_named(elements, b"iterator", &[], depth)?
            .ok_or(DalvikError::ClassCast)?;
        if iterator == 0 {
            return Err(DalvikError::NullReference);
        }
        let mut units: Vec<u16> = Vec::new();
        let mut count = 0usize;
        loop {
            let has_next = self
                .call_object_named(iterator, b"hasNext", &[], depth)?
                .ok_or(DalvikError::ClassCast)?;
            if has_next == 0 {
                break;
            }
            count += 1;
            if count > MAX_ARRAY_LENGTH {
                return Err(DalvikError::OutOfMemory);
            }
            let element = self
                .call_object_named(iterator, b"next", &[], depth)?
                .ok_or(DalvikError::ClassCast)?;
            if count > 1 {
                units.extend_from_slice(&delimiter);
            }
            if element == 0 {
                for byte in b"null" {
                    units.push(*byte as u16);
                }
            } else {
                let text = self
                    .char_sequence_units(element)
                    .ok_or(DalvikError::ClassCast)?;
                units.extend_from_slice(&text);
            }
            if units.len() > MAX_STRING_BYTES {
                return Err(DalvikError::OutOfMemory);
            }
        }
        let bytes = mutf8_from_units(&units);
        Ok(self.allocate_owned_string(bytes))
    }

    /// Serves the real subset of `java.util.stream.Stream`, `java.util.List`
    /// and `java.util.Iterator` handles that String.lines() produces. Unknown
    /// methods throw a catchable UnsupportedOperationException.
    #[inline(never)]
    fn invoke_collections(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        receiver: Option<u64>,
        args: &[u64],
        depth: u32,
    ) -> Option<Result<u64, DalvikError>> {
        if class_descriptor == b"Ljava/util/stream/Collectors;" && receiver.is_none() {
            return Some(self.invoke_collectors(method_name, params, args));
        }
        if class_descriptor == b"Ljava/util/stream/Stream;" && receiver.is_none() {
            return Some(match (method_name, params.len(), args.len()) {
                (b"empty", 0, 0) => Ok(self.allocate_synthetic_items(
                    b"Ljava/util/stream/Stream;",
                    Vec::new(),
                    0,
                )),
                (b"of", 1, 1) => {
                    let is_array = match dex::type_descriptor(self.data, params[0]) {
                        Ok(desc) => desc.starts_with(b"["),
                        Err(_) => return Some(Err(DalvikError::BadDex)),
                    };
                    if !is_array {
                        Ok(self.allocate_synthetic_items(
                            b"Ljava/util/stream/Stream;",
                            vec![args[0]],
                            0,
                        ))
                    } else if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        match self.object(args[0]) {
                            Ok(object) => match &object.array {
                                Some(array) => {
                                    let elements = array.clone();
                                    Ok(self.allocate_synthetic_items(
                                        b"Ljava/util/stream/Stream;",
                                        elements,
                                        0,
                                    ))
                                }
                                None => Err(DalvikError::ClassCast),
                            },
                            Err(error) => Err(error),
                        }
                    }
                }
                (b"ofNullable", 1, 1) => {
                    let present = if args[0] == 0 {
                        Vec::new()
                    } else {
                        vec![args[0]]
                    };
                    Ok(self.allocate_synthetic_items(
                        b"Ljava/util/stream/Stream;",
                        present,
                        0,
                    ))
                }
                (b"concat", 2, 2) => {
                    if args[0] == 0 || args[1] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        let left = match self.object(args[0]) {
                            Ok(object) => {
                                if object.external_class
                                    == Some(b"Ljava/util/stream/Stream;")
                                {
                                    match &object.items {
                                        Some(items) => items.clone(),
                                        None => Vec::new(),
                                    }
                                } else {
                                    return Some(Err(DalvikError::ClassCast));
                                }
                            }
                            Err(error) => return Some(Err(error)),
                        };
                        let right = match self.object(args[1]) {
                            Ok(object) => {
                                if object.external_class
                                    == Some(b"Ljava/util/stream/Stream;")
                                {
                                    match &object.items {
                                        Some(items) => items.clone(),
                                        None => Vec::new(),
                                    }
                                } else {
                                    return Some(Err(DalvikError::ClassCast));
                                }
                            }
                            Err(error) => return Some(Err(error)),
                        };
                        let mut joined = left;
                        joined.extend_from_slice(&right);
                        Ok(self.allocate_synthetic_items(
                            b"Ljava/util/stream/Stream;",
                            joined,
                            0,
                        ))
                    }
                }
                _ => Err(DalvikError::UnsupportedOperation),
            });
        }
        if class_descriptor == b"Ljava/util/Optional;" && receiver.is_none() {
            return Some(match (method_name, params.len(), args.len()) {
                (b"of", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        Ok(self.allocate_synthetic_items(
                            b"Ljava/util/Optional;",
                            vec![args[0]],
                            0,
                        ))
                    }
                }
                (b"ofNullable", 1, 1) => {
                    let present = if args[0] == 0 {
                        Vec::new()
                    } else {
                        vec![args[0]]
                    };
                    Ok(self.allocate_synthetic_items(
                        b"Ljava/util/Optional;",
                        present,
                        0,
                    ))
                }
                (b"empty", 0, 0) => Ok(self.allocate_synthetic_items(
                    b"Ljava/util/Optional;",
                    Vec::new(),
                    0,
                )),
                _ => Err(DalvikError::UnsupportedOperation),
            });
        }
        let kind = if class_descriptor == b"Ljava/util/stream/Stream;" {
            0u8
        } else if class_descriptor == b"Ljava/util/List;" {
            1u8
        } else if class_descriptor == b"Ljava/util/Iterator;" {
            2u8
        } else if class_descriptor == b"Ljava/util/stream/IntStream;" {
            3u8
        } else if class_descriptor == b"Ljava/util/PrimitiveIterator$OfInt;" {
            4u8
        } else if class_descriptor == b"Ljava/util/Set;" {
            5u8
        } else if class_descriptor == b"Ljava/util/Optional;" {
            6u8
        } else {
            return None;
        };
        let handle = match receiver {
            Some(value) => value,
            None => return Some(Err(DalvikError::BadArguments)),
        };
        let (items, cursor) = match self.object(handle) {
            Ok(object) => match &object.items {
                Some(items) => (items.clone(), object.cursor),
                None => return Some(Err(DalvikError::BadArguments)),
            },
            Err(error) => return Some(Err(error)),
        };
        let result = match kind {
            0 => match (method_name, params.len(), args.len()) {
                (b"count", 0, 0) => Ok(items.len() as u64),
                (b"toList", 0, 0) => Ok(self.allocate_synthetic_items(
                    b"Ljava/util/List;",
                    items,
                    0,
                )),
                (b"iterator", 0, 0) => Ok(self.allocate_synthetic_items(
                    b"Ljava/util/Iterator;",
                    items,
                    0,
                )),
                (b"forEach", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        let mut outcome = Ok(0);
                        for item in items {
                            match self.call_object_named(args[0], b"accept", &[item], depth) {
                                Ok(Some(_)) => {}
                                Ok(None) => {
                                    outcome = Err(DalvikError::ClassCast);
                                    break;
                                }
                                Err(error) => {
                                    outcome = Err(error);
                                    break;
                                }
                            }
                        }
                        outcome
                    }
                }
                (b"filter", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        let mut kept = Vec::new();
                        let mut outcome = Ok(0);
                        for item in items {
                            match self.call_object_named(args[0], b"test", &[item], depth) {
                                Ok(Some(value)) => {
                                    if value != 0 {
                                        kept.push(item);
                                    }
                                }
                                Ok(None) => {
                                    outcome = Err(DalvikError::ClassCast);
                                    break;
                                }
                                Err(error) => {
                                    outcome = Err(error);
                                    break;
                                }
                            }
                        }
                        if outcome.is_ok() {
                            outcome = Ok(self.allocate_synthetic_items(
                                b"Ljava/util/stream/Stream;",
                                kept,
                                0,
                            ));
                        }
                        outcome
                    }
                }
                (b"map", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        let mut mapped = Vec::new();
                        let mut outcome = Ok(0);
                        for item in items {
                            match self.call_object_named(args[0], b"apply", &[item], depth) {
                                Ok(Some(value)) => mapped.push(value),
                                Ok(None) => {
                                    outcome = Err(DalvikError::ClassCast);
                                    break;
                                }
                                Err(error) => {
                                    outcome = Err(error);
                                    break;
                                }
                            }
                        }
                        if outcome.is_ok() {
                            outcome = Ok(self.allocate_synthetic_items(
                                b"Ljava/util/stream/Stream;",
                                mapped,
                                0,
                            ));
                        }
                        outcome
                    }
                }
                (b"toArray", 0, 0) => {
                    match self.type_index_for_descriptor(b"[Ljava/lang/Object;") {
                        Some(array_type) => Ok(self.allocate_array_with(items, array_type)),
                        None => Err(DalvikError::UnsupportedOperation),
                    }
                }
                (b"limit", 1, 1) => {
                    let count = args[0] as i64;
                    if count < 0 {
                        Err(DalvikError::IllegalArgument)
                    } else {
                        let take = if count as u64 >= items.len() as u64 {
                            items.len()
                        } else {
                            count as usize
                        };
                        Ok(self.allocate_synthetic_items(
                            b"Ljava/util/stream/Stream;",
                            items[..take].to_vec(),
                            0,
                        ))
                    }
                }
                (b"skip", 1, 1) => {
                    let count = args[0] as i64;
                    if count < 0 {
                        Err(DalvikError::IllegalArgument)
                    } else {
                        let start = if count as u64 >= items.len() as u64 {
                            items.len()
                        } else {
                            count as usize
                        };
                        Ok(self.allocate_synthetic_items(
                            b"Ljava/util/stream/Stream;",
                            items[start..].to_vec(),
                            0,
                        ))
                    }
                }
                (b"sorted", 0, 0) => {
                    match stable_sort_stream_items(items, |a, b| {
                        self.compare_stream_text(a, b)
                    }) {
                        Ok(sorted) => Ok(self.allocate_synthetic_items(
                            b"Ljava/util/stream/Stream;",
                            sorted,
                            0,
                        )),
                        Err(error) => Err(error),
                    }
                }
                (b"sorted", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        let comparator = args[0];
                        match stable_sort_stream_items(items, |a, b| {
                            match self.call_object_named(
                                comparator,
                                b"compare",
                                &[a, b],
                                depth,
                            ) {
                                Ok(Some(value)) => {
                                    let order = value as u32 as i32;
                                    Ok(if order < 0 {
                                        core::cmp::Ordering::Less
                                    } else if order > 0 {
                                        core::cmp::Ordering::Greater
                                    } else {
                                        core::cmp::Ordering::Equal
                                    })
                                }
                                Ok(None) => Err(DalvikError::ClassCast),
                                Err(error) => Err(error),
                            }
                        }) {
                            Ok(sorted) => Ok(self.allocate_synthetic_items(
                                b"Ljava/util/stream/Stream;",
                                sorted,
                                0,
                            )),
                            Err(error) => Err(error),
                        }
                    }
                }
                (b"distinct", 0, 0) => {
                    let kept = self.unique_stream_items(&items);
                    Ok(self.allocate_synthetic_items(
                        b"Ljava/util/stream/Stream;",
                        kept,
                        0,
                    ))
                }
                (b"flatMap", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        let mut flattened: Vec<u64> = Vec::new();
                        let mut outcome = Ok(0);
                        for item in items {
                            match self.call_object_named(args[0], b"apply", &[item], depth) {
                                Ok(Some(mapped)) => {
                                    // Java treats a null mapped stream as empty.
                                    if mapped == 0 {
                                        continue;
                                    }
                                    let nested = match self.object(mapped) {
                                        Ok(object) => match (&object.external_class, &object.items) {
                                            (Some(class), Some(nested_items))
                                                if *class == b"Ljava/util/stream/Stream;" =>
                                            {
                                                Some(nested_items.clone())
                                            }
                                            _ => None,
                                        },
                                        Err(_) => None,
                                    };
                                    match nested {
                                        Some(nested_items) => {
                                            if flattened.len() + nested_items.len()
                                                > MAX_ARRAY_LENGTH
                                            {
                                                outcome = Err(DalvikError::OutOfMemory);
                                                break;
                                            }
                                            flattened.extend(nested_items);
                                        }
                                        None => {
                                            outcome = Err(DalvikError::ClassCast);
                                            break;
                                        }
                                    }
                                }
                                Ok(None) => {
                                    outcome = Err(DalvikError::ClassCast);
                                    break;
                                }
                                Err(error) => {
                                    outcome = Err(error);
                                    break;
                                }
                            }
                        }
                        if outcome.is_ok() {
                            outcome = Ok(self.allocate_synthetic_items(
                                b"Ljava/util/stream/Stream;",
                                flattened,
                                0,
                            ));
                        }
                        outcome
                    }
                }
                (b"collect", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        let collector = match self.object(args[0]) {
                            Ok(object) => match (&object.external_class, &object.items) {
                                (Some(class), Some(parts))
                                    if *class == b"Ljava/util/stream/Collector;" =>
                                {
                                    Some((object.cursor, parts.clone()))
                                }
                                _ => None,
                            },
                            Err(error) => return Some(Err(error)),
                        };
                        match collector {
                            None => Err(DalvikError::ClassCast),
                            Some((0, _)) => Ok(self.allocate_synthetic_items(
                                b"Ljava/util/List;",
                                items,
                                0,
                            )),
                            Some((1, _)) => {
                                let kept = self.unique_stream_items(&items);
                                Ok(self.allocate_synthetic_items(
                                    b"Ljava/util/Set;",
                                    kept,
                                    0,
                                ))
                            }
                            Some((2, parts)) if parts.len() == 3 => {
                                let mut outcome = Ok(0);
                                let mut units: Vec<u16> = Vec::new();
                                let mut texts = Vec::with_capacity(3);
                                for part in &parts {
                                    if *part == 0 {
                                        texts.push(Vec::new());
                                    } else {
                                        match self.char_sequence_units(*part) {
                                            Some(text) => texts.push(text),
                                            None => {
                                                outcome = Err(DalvikError::ClassCast);
                                                break;
                                            }
                                        }
                                    }
                                }
                                if outcome.is_ok() {
                                    let delimiter = texts.remove(0);
                                    units.extend_from_slice(&texts.remove(0));
                                    let suffix = texts.remove(0);
                                    for (index, item) in items.iter().enumerate() {
                                        if index > 0 {
                                            units.extend_from_slice(&delimiter);
                                        }
                                        match self.char_sequence_units(*item) {
                                            Some(text) => units.extend_from_slice(&text),
                                            None => {
                                                for byte in b"null" {
                                                    units.push(*byte as u16);
                                                }
                                            }
                                        }
                                    }
                                    units.extend_from_slice(&suffix);
                                    outcome =
                                        Ok(self.allocate_owned_string(mutf8_from_units(&units)));
                                }
                                outcome
                            }
                            _ => Err(DalvikError::UnsupportedOperation),
                        }
                    }
                }
                (b"peek", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        let mut outcome = Ok(0);
                        for item in &items {
                            match self.call_object_named(args[0], b"accept", &[*item], depth) {
                                Ok(Some(_)) => {}
                                Ok(None) => {
                                    outcome = Err(DalvikError::ClassCast);
                                    break;
                                }
                                Err(error) => {
                                    outcome = Err(error);
                                    break;
                                }
                            }
                        }
                        if outcome.is_ok() {
                            outcome = Ok(self.allocate_synthetic_items(
                                b"Ljava/util/stream/Stream;",
                                items,
                                0,
                            ));
                        }
                        outcome
                    }
                }
                (b"findFirst", 0, 0) | (b"findAny", 0, 0) => {
                    let found = if items.is_empty() {
                        Vec::new()
                    } else {
                        vec![items[0]]
                    };
                    Ok(self.allocate_synthetic_items(
                        b"Ljava/util/Optional;",
                        found,
                        0,
                    ))
                }
                (b"min", 1, 1) | (b"max", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else if items.is_empty() {
                        Ok(self.allocate_synthetic_items(
                            b"Ljava/util/Optional;",
                            Vec::new(),
                            0,
                        ))
                    } else {
                        let comparator = args[0];
                        let take_smaller = method_name == b"min";
                        let mut best = items[0];
                        let mut outcome = Ok(0);
                        for item in items.iter().skip(1) {
                            match self.call_object_named(
                                comparator,
                                b"compare",
                                &[*item, best],
                                depth,
                            ) {
                                Ok(Some(value)) => {
                                    let order = value as u32 as i32;
                                    if (take_smaller && order < 0)
                                        || (!take_smaller && order > 0)
                                    {
                                        best = *item;
                                    }
                                }
                                Ok(None) => {
                                    outcome = Err(DalvikError::ClassCast);
                                    break;
                                }
                                Err(error) => {
                                    outcome = Err(error);
                                    break;
                                }
                            }
                        }
                        if outcome.is_ok() {
                            outcome = Ok(self.allocate_synthetic_items(
                                b"Ljava/util/Optional;",
                                vec![best],
                                0,
                            ));
                        }
                        outcome
                    }
                }
                (b"reduce", 2, 2) => {
                    if args[1] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        let mut accumulator = args[0];
                        let mut outcome = Ok(0);
                        for item in &items {
                            match self.call_object_named(
                                args[1],
                                b"apply",
                                &[accumulator, *item],
                                depth,
                            ) {
                                Ok(Some(value)) => accumulator = value,
                                Ok(None) => {
                                    outcome = Err(DalvikError::ClassCast);
                                    break;
                                }
                                Err(error) => {
                                    outcome = Err(error);
                                    break;
                                }
                            }
                        }
                        if outcome.is_ok() {
                            outcome = Ok(accumulator);
                        }
                        outcome
                    }
                }
                (b"reduce", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else if items.is_empty() {
                        Ok(self.allocate_synthetic_items(
                            b"Ljava/util/Optional;",
                            Vec::new(),
                            0,
                        ))
                    } else {
                        let mut accumulator = items[0];
                        let mut outcome = Ok(0);
                        for item in items.iter().skip(1) {
                            match self.call_object_named(
                                args[0],
                                b"apply",
                                &[accumulator, *item],
                                depth,
                            ) {
                                Ok(Some(value)) => accumulator = value,
                                Ok(None) => {
                                    outcome = Err(DalvikError::ClassCast);
                                    break;
                                }
                                Err(error) => {
                                    outcome = Err(error);
                                    break;
                                }
                            }
                        }
                        if outcome.is_ok() {
                            outcome = Ok(self.allocate_synthetic_items(
                                b"Ljava/util/Optional;",
                                vec![accumulator],
                                0,
                            ));
                        }
                        outcome
                    }
                }
                (b"anyMatch", 1, 1)
                | (b"allMatch", 1, 1)
                | (b"noneMatch", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        let mut result = method_name != b"anyMatch";
                        let mut outcome = Ok(0);
                        for item in items {
                            match self.call_object_named(args[0], b"test", &[item], depth) {
                                Ok(Some(value)) => {
                                    if value != 0 {
                                        if method_name == b"anyMatch" {
                                            result = true;
                                            break;
                                        }
                                        if method_name == b"noneMatch" {
                                            result = false;
                                            break;
                                        }
                                    } else if method_name == b"allMatch" {
                                        result = false;
                                        break;
                                    }
                                }
                                Ok(None) => {
                                    outcome = Err(DalvikError::ClassCast);
                                    break;
                                }
                                Err(error) => {
                                    outcome = Err(error);
                                    break;
                                }
                            }
                        }
                        if outcome.is_ok() {
                            outcome = Ok(u64::from(result));
                        }
                        outcome
                    }
                }
                _ => Err(DalvikError::UnsupportedOperation),
            },
            1 | 5 => match (method_name, params.len(), args.len()) {
                (b"size", 0, 0) => Ok(items.len() as u64),
                (b"isEmpty", 0, 0) => Ok(u64::from(items.is_empty())),
                (b"get", 1, 1) => {
                    let index = args[0] as u32 as i32;
                    if index < 0 || index as usize >= items.len() {
                        Err(DalvikError::IndexOutOfBounds)
                    } else {
                        Ok(items[index as usize])
                    }
                }
                (b"contains", 1, 1) => {
                    let target = args[0];
                    let mut found = false;
                    for item in &items {
                        if *item == target {
                            found = true;
                            break;
                        }
                        if let (Some(left), Some(right)) =
                            (self.string_bytes(*item), self.string_bytes(target))
                        {
                            if left == right {
                                found = true;
                                break;
                            }
                        }
                    }
                    Ok(u64::from(found))
                }
                (b"iterator", 0, 0) => Ok(self.allocate_synthetic_items(
                    b"Ljava/util/Iterator;",
                    items,
                    0,
                )),
                (b"toString", 0, 0) => {
                    let mut units: Vec<u16> = Vec::new();
                    units.push(b'[' as u16);
                    for (index, item) in items.iter().enumerate() {
                        if index > 0 {
                            units.push(b',' as u16);
                            units.push(b' ' as u16);
                        }
                        match self.char_sequence_units(*item) {
                            Some(text) => units.extend_from_slice(&text),
                            None => {
                                for byte in b"null" {
                                    units.push(*byte as u16);
                                }
                            }
                        }
                    }
                    units.push(b']' as u16);
                    Ok(self.allocate_owned_string(mutf8_from_units(&units)))
                }
                _ => Err(DalvikError::UnsupportedOperation),
            },
            3 => match (method_name, params.len(), args.len()) {
                (b"count", 0, 0) => Ok(items.len() as u64),
                (b"sum", 0, 0) => {
                    let mut sum = 0i32;
                    for item in &items {
                        sum = sum.wrapping_add(*item as u32 as i32);
                    }
                    Ok(sum as u32 as u64)
                }
                (b"toArray", 0, 0) => match self.type_index_for_descriptor(b"[I") {
                    Some(array_type) => Ok(self.allocate_array_with(items, array_type)),
                    None => Err(DalvikError::UnsupportedOperation),
                },
                (b"iterator", 0, 0) => Ok(self.allocate_synthetic_items(
                    b"Ljava/util/PrimitiveIterator$OfInt;",
                    items,
                    0,
                )),
                (b"forEach", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        let mut outcome = Ok(0);
                        for item in items {
                            match self.call_object_named(args[0], b"accept", &[item], depth) {
                                Ok(Some(_)) => {}
                                Ok(None) => {
                                    outcome = Err(DalvikError::ClassCast);
                                    break;
                                }
                                Err(error) => {
                                    outcome = Err(error);
                                    break;
                                }
                            }
                        }
                        outcome
                    }
                }
                _ => Err(DalvikError::UnsupportedOperation),
            },
            4 => match (method_name, params.len(), args.len()) {
                (b"hasNext", 0, 0) => Ok(u64::from(cursor < items.len())),
                (b"nextInt", 0, 0) => {
                    if cursor >= items.len() {
                        Err(DalvikError::NoSuchElement)
                    } else {
                        let item = items[cursor];
                        if let Ok(object) = self.object_mut(handle) {
                            object.cursor = cursor + 1;
                        }
                        Ok(item)
                    }
                }
                (b"remove", 0, 0) => Err(DalvikError::UnsupportedOperation),
                _ => Err(DalvikError::UnsupportedOperation),
            },
            6 => match (method_name, params.len(), args.len()) {
                (b"isPresent", 0, 0) => Ok(u64::from(!items.is_empty())),
                (b"isEmpty", 0, 0) => Ok(u64::from(items.is_empty())),
                (b"get", 0, 0) => {
                    if items.is_empty() {
                        Err(DalvikError::NoSuchElement)
                    } else {
                        Ok(items[0])
                    }
                }
                (b"orElse", 1, 1) => {
                    if items.is_empty() {
                        Ok(args[0])
                    } else {
                        Ok(items[0])
                    }
                }
                (b"map", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else if items.is_empty() {
                        Ok(self.allocate_synthetic_items(
                            b"Ljava/util/Optional;",
                            Vec::new(),
                            0,
                        ))
                    } else {
                        match self.call_object_named(args[0], b"apply", &[items[0]], depth) {
                            Ok(Some(0)) => Ok(self.allocate_synthetic_items(
                                b"Ljava/util/Optional;",
                                Vec::new(),
                                0,
                            )),
                            Ok(Some(value)) => Ok(self.allocate_synthetic_items(
                                b"Ljava/util/Optional;",
                                vec![value],
                                0,
                            )),
                            Ok(None) => Err(DalvikError::ClassCast),
                            Err(error) => Err(error),
                        }
                    }
                }
                (b"filter", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else if items.is_empty() {
                        Ok(self.allocate_synthetic_items(
                            b"Ljava/util/Optional;",
                            Vec::new(),
                            0,
                        ))
                    } else {
                        match self.call_object_named(args[0], b"test", &[items[0]], depth) {
                            Ok(Some(value)) => {
                                if value != 0 {
                                    Ok(handle)
                                } else {
                                    Ok(self.allocate_synthetic_items(
                                        b"Ljava/util/Optional;",
                                        Vec::new(),
                                        0,
                                    ))
                                }
                            }
                            Ok(None) => Err(DalvikError::ClassCast),
                            Err(error) => Err(error),
                        }
                    }
                }
                (b"flatMap", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else if items.is_empty() {
                        Ok(self.allocate_synthetic_items(
                            b"Ljava/util/Optional;",
                            Vec::new(),
                            0,
                        ))
                    } else {
                        match self.call_object_named(args[0], b"apply", &[items[0]], depth) {
                            Ok(Some(0)) => Err(DalvikError::NullReference),
                            Ok(Some(value)) => match self.object(value) {
                                Ok(object) => {
                                    if object.external_class
                                        == Some(b"Ljava/util/Optional;")
                                    {
                                        Ok(value)
                                    } else {
                                        Err(DalvikError::ClassCast)
                                    }
                                }
                                Err(error) => Err(error),
                            },
                            Ok(None) => Err(DalvikError::ClassCast),
                            Err(error) => Err(error),
                        }
                    }
                }
                (b"ifPresent", 1, 1) => {
                    if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else if items.is_empty() {
                        Ok(0)
                    } else {
                        match self.call_object_named(args[0], b"accept", &[items[0]], depth) {
                            Ok(Some(_)) => Ok(0),
                            Ok(None) => Err(DalvikError::ClassCast),
                            Err(error) => Err(error),
                        }
                    }
                }
                (b"ifPresentOrElse", 2, 2) => {
                    if items.is_empty() {
                        if args[1] == 0 {
                            Err(DalvikError::NullReference)
                        } else {
                            match self.call_object_named(args[1], b"run", &[], depth) {
                                Ok(Some(_)) => Ok(0),
                                Ok(None) => Err(DalvikError::ClassCast),
                                Err(error) => Err(error),
                            }
                        }
                    } else if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        match self.call_object_named(args[0], b"accept", &[items[0]], depth) {
                            Ok(Some(_)) => Ok(0),
                            Ok(None) => Err(DalvikError::ClassCast),
                            Err(error) => Err(error),
                        }
                    }
                }
                (b"orElseGet", 1, 1) => {
                    if !items.is_empty() {
                        Ok(items[0])
                    } else if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        match self.call_object_named(args[0], b"get", &[], depth) {
                            Ok(Some(value)) => Ok(value),
                            Ok(None) => Err(DalvikError::ClassCast),
                            Err(error) => Err(error),
                        }
                    }
                }
                (b"orElseThrow", 0, 0) => {
                    if items.is_empty() {
                        Err(DalvikError::NoSuchElement)
                    } else {
                        Ok(items[0])
                    }
                }
                (b"orElseThrow", 1, 1) => {
                    if !items.is_empty() {
                        Ok(items[0])
                    } else if args[0] == 0 {
                        Err(DalvikError::NullReference)
                    } else {
                        match self.call_object_named(args[0], b"get", &[], depth) {
                            Ok(Some(0)) => Err(DalvikError::NullReference),
                            Ok(Some(value)) => Err(DalvikError::Thrown(value)),
                            Ok(None) => Err(DalvikError::ClassCast),
                            Err(error) => Err(error),
                        }
                    }
                }
                (b"equals", 1, 1) => {
                    if args[0] == 0 {
                        Ok(0)
                    } else if args[0] == handle {
                        Ok(1)
                    } else {
                        let (is_optional, other_items) = match self.object(args[0]) {
                            Ok(other) => (
                                other.external_class == Some(b"Ljava/util/Optional;"),
                                other.items.clone().unwrap_or_default(),
                            ),
                            Err(error) => return Some(Err(error)),
                        };
                        if !is_optional {
                            Ok(0)
                        } else if items.is_empty() || other_items.is_empty() {
                            Ok(u64::from(items.is_empty() && other_items.is_empty()))
                        } else {
                            let left = items[0];
                            let right = other_items[0];
                            if left == 0 || right == 0 {
                                Ok(u64::from(left == right))
                            } else if let (Some(a), Some(b)) =
                                (self.string_bytes(left), self.string_bytes(right))
                            {
                                Ok(u64::from(a == b))
                            } else {
                                match self.call_object_named(left, b"equals", &[right], depth) {
                                    Ok(Some(value)) => Ok(u64::from(value != 0)),
                                    _ => Ok(0),
                                }
                            }
                        }
                    }
                }
                (b"hashCode", 0, 0) => {
                    if items.is_empty() {
                        Ok(0)
                    } else {
                        let item = items[0];
                        if item == 0 {
                            Ok(0)
                        } else if let Some(bytes) = self.string_bytes(item) {
                            let mut hash: i32 = 0;
                            for unit in mutf8_utf16_units(bytes) {
                                hash = hash.wrapping_mul(31).wrapping_add(unit as i32);
                            }
                            Ok(hash as u32 as u64)
                        } else {
                            match self.call_object_named(item, b"hashCode", &[], depth) {
                                Ok(Some(value)) => Ok(value),
                                Ok(None) => Err(DalvikError::UnsupportedOperation),
                                Err(error) => Err(error),
                            }
                        }
                    }
                }
                (b"stream", 0, 0) => Ok(self.allocate_synthetic_items(
                    b"Ljava/util/stream/Stream;",
                    items,
                    0,
                )),
                (b"toString", 0, 0) => {
                    let mut units: Vec<u16> = Vec::new();
                    if items.is_empty() {
                        for byte in b"Optional.empty" {
                            units.push(*byte as u16);
                        }
                    } else {
                        for byte in b"Optional[" {
                            units.push(*byte as u16);
                        }
                        match self.char_sequence_units(items[0]) {
                            Some(text) => units.extend_from_slice(&text),
                            None => {
                                for byte in b"null" {
                                    units.push(*byte as u16);
                                }
                            }
                        }
                        units.push(b']' as u16);
                    }
                    Ok(self.allocate_owned_string(mutf8_from_units(&units)))
                }
                _ => Err(DalvikError::UnsupportedOperation),
            },
            _ => match (method_name, params.len(), args.len()) {
                (b"hasNext", 0, 0) => Ok(u64::from(cursor < items.len())),
                (b"next", 0, 0) => {
                    if cursor >= items.len() {
                        Err(DalvikError::NoSuchElement)
                    } else {
                        let item = items[cursor];
                        if let Ok(object) = self.object_mut(handle) {
                            object.cursor = cursor + 1;
                        }
                        Ok(item)
                    }
                }
                (b"remove", 0, 0) => Err(DalvikError::UnsupportedOperation),
                _ => Err(DalvikError::UnsupportedOperation),
            },
        };
        Some(result)
    }

    fn invoke_string_format(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        receiver: Option<u64>,
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        if class_descriptor != b"Ljava/lang/String;" {
            return None;
        }
        let (format_handle, values_handle, language) = if static_call {
            if method_name != b"format" {
                return None;
            }
            if params.len() == 3 && args.len() == 3 {
                let locale_type = match dex::type_descriptor(self.data, params[0]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                let format_type = match dex::type_descriptor(self.data, params[1]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                let values_type = match dex::type_descriptor(self.data, params[2]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                if locale_type != b"Ljava/util/Locale;"
                    || format_type != b"Ljava/lang/String;"
                    || values_type != b"[Ljava/lang/Object;"
                {
                    return None;
                }
                if args[0] == 0 {
                    return Some(Err(DalvikError::NullReference));
                }
                let tag = match self.object(args[0]) {
                    Ok(object) => match &object.locale_tag {
                        Some(tag) => tag.clone(),
                        None => return Some(Err(DalvikError::BadArguments)),
                    },
                    Err(error) => return Some(Err(error)),
                };
                (args[1], args[2], locale_language(&tag))
            } else if params.len() == 2 && args.len() == 2 {
                let format_type = match dex::type_descriptor(self.data, params[0]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                let values_type = match dex::type_descriptor(self.data, params[1]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                if format_type != b"Ljava/lang/String;" || values_type != b"[Ljava/lang/Object;" {
                    return None;
                }
                (args[0], args[1], Vec::new())
            } else {
                return None;
            }
        } else {
            if method_name != b"formatted" || params.len() != 1 || args.len() != 1 {
                return None;
            }
            let values_type = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if values_type != b"[Ljava/lang/Object;" {
                return None;
            }
            (receiver?, args[0], Vec::new())
        };
        Some(self.format_string_values(format_handle, values_handle, &language))
    }

    fn format_string_values(
        &mut self,
        format_handle: u64,
        values_handle: u64,
        language: &[u8],
    ) -> Result<u64, DalvikError> {
        if format_handle == 0 || values_handle == 0 {
            return Err(DalvikError::NullReference);
        }
        let format_units = self
            .char_sequence_units(format_handle)
            .ok_or(DalvikError::BadArguments)?;
        let (array_type, values) = match self.object(values_handle) {
            Ok(object) => (object.array_type, object.array.clone()),
            Err(error) => return Err(error),
        };
        let array_type = array_type.ok_or(DalvikError::NotAnArray)?;
        let descriptor = dex::type_descriptor(self.data, array_type)
            .map_err(|_| DalvikError::BadDex)?;
        if descriptor != b"[Ljava/lang/Object;" {
            return Err(DalvikError::BadArguments);
        }
        let values = values.ok_or(DalvikError::NotAnArray)?;
        let out = self.format_units(&format_units, &values, language)?;
        Ok(self.allocate_owned_string(mutf8_from_units(&out)))
    }

    fn format_units(
        &self,
        format: &[u16],
        values: &[u64],
        language: &[u8],
    ) -> Result<Vec<u16>, DalvikError> {
        let mut out: Vec<u16> = Vec::new();
        let mut next_arg = 0usize;
        let mut last_arg: Option<usize> = None;
        let mut index = 0usize;
        while index < format.len() {
            if format[index] != b'%' as u16 {
                out.push(format[index]);
                index += 1;
                if out.len() > MAX_STRING_BYTES {
                    return Err(DalvikError::OutOfMemory);
                }
                continue;
            }
            index += 1;
            if index >= format.len() {
                return Err(DalvikError::IllegalArgument);
            }
            let mut arg_index: Option<usize> = None;
            let digits_start = index;
            while index < format.len() && is_ascii_digit_unit(format[index]) {
                index += 1;
            }
            if index > digits_start && index < format.len() && format[index] == b'$' as u16 {
                let number = parse_decimal_units(&format[digits_start..index])
                    .ok_or(DalvikError::IllegalArgument)?;
                if number == 0 {
                    return Err(DalvikError::IllegalArgument);
                }
                arg_index = Some(number - 1);
                index += 1;
            } else {
                index = digits_start;
            }
            let mut spec = FormatSpec::default();
            let mut previous = false;
            while index < format.len() {
                let flag = format[index];
                if flag == b'-' as u16 {
                    spec.left = true;
                } else if flag == b'+' as u16 {
                    spec.plus = true;
                } else if flag == b' ' as u16 {
                    spec.space = true;
                } else if flag == b'0' as u16 {
                    spec.zero = true;
                } else if flag == b',' as u16 {
                    spec.comma = true;
                } else if flag == b'(' as u16 {
                    spec.paren = true;
                } else if flag == b'#' as u16 {
                    spec.alternate = true;
                } else if flag == b'<' as u16 {
                    previous = true;
                } else {
                    break;
                }
                index += 1;
            }
            let width_start = index;
            while index < format.len() && is_ascii_digit_unit(format[index]) {
                index += 1;
            }
            if index > width_start {
                let width = parse_decimal_units(&format[width_start..index])
                    .ok_or(DalvikError::IllegalArgument)?;
                if width > MAX_STRING_BYTES {
                    return Err(DalvikError::OutOfMemory);
                }
                spec.width = Some(width);
            }
            if index < format.len() && format[index] == b'.' as u16 {
                index += 1;
                let precision_start = index;
                while index < format.len() && is_ascii_digit_unit(format[index]) {
                    index += 1;
                }
                if index == precision_start {
                    return Err(DalvikError::IllegalArgument);
                }
                let precision = parse_decimal_units(&format[precision_start..index])
                    .ok_or(DalvikError::IllegalArgument)?;
                if precision > MAX_STRING_BYTES {
                    return Err(DalvikError::OutOfMemory);
                }
                spec.precision = Some(precision);
            }
            if index >= format.len() {
                return Err(DalvikError::IllegalArgument);
            }
            let conversion = format[index];
            index += 1;
            if conversion == b'%' as u16 || conversion == b'n' as u16 {
                if arg_index.is_some()
                    || previous
                    || spec.any_flag()
                    || spec.width.is_some()
                    || spec.precision.is_some()
                {
                    return Err(DalvikError::IllegalArgument);
                }
                out.push(if conversion == b'%' as u16 {
                    b'%' as u16
                } else {
                    0x0A
                });
                if out.len() > MAX_STRING_BYTES {
                    return Err(DalvikError::OutOfMemory);
                }
                continue;
            }
            let value_index = if previous {
                match last_arg {
                    Some(value) => value,
                    None => return Err(DalvikError::IllegalArgument),
                }
            } else if let Some(value) = arg_index {
                value
            } else {
                let value = next_arg;
                next_arg += 1;
                value
            };
            if value_index >= values.len() {
                return Err(DalvikError::IllegalArgument);
            }
            last_arg = Some(value_index);
            let value = self.format_value_of(values[value_index]);
            if spec.left && spec.zero {
                return Err(DalvikError::IllegalArgument);
            }
            if spec.zero && spec.width.is_none() {
                return Err(DalvikError::IllegalArgument);
            }
            match conversion as u8 {
                b's' | b'S' => {
                    if spec.zero
                        || spec.plus
                        || spec.space
                        || spec.comma
                        || spec.paren
                        || spec.alternate
                    {
                        return Err(DalvikError::IllegalArgument);
                    }
                    let mut text = match &value {
                        FormatValue::Null => ascii_units(b"null"),
                        FormatValue::Text(units) => units.clone(),
                        FormatValue::Int32(number) => {
                            let mut bytes = Vec::new();
                            append_i32_decimal(&mut bytes, *number);
                            ascii_units(&bytes)
                        }
                        FormatValue::Int64(number) => {
                            let mut bytes = Vec::new();
                            append_i64_decimal(&mut bytes, *number);
                            ascii_units(&bytes)
                        }
                        FormatValue::Boolean(flag) => {
                            if *flag { ascii_units(b"true") } else { ascii_units(b"false") }
                        }
                        FormatValue::Other => return Err(DalvikError::IllegalArgument),
                    };
                    if let Some(precision) = spec.precision {
                        if text.len() > precision {
                            text.truncate(precision);
                        }
                    }
                    if conversion as u8 == b'S' {
                        let upper =
                            case_convert_text_locale(&mutf8_from_units(&text), true, language);
                        text = mutf8_utf16_units(&upper);
                    }
                    format_append(&mut out, &[], &text, &[], spec.width, spec.left, false)?;
                }
                b'b' | b'B' => {
                    if spec.zero
                        || spec.plus
                        || spec.space
                        || spec.comma
                        || spec.paren
                        || spec.alternate
                        || spec.precision.is_some()
                    {
                        return Err(DalvikError::IllegalArgument);
                    }
                    let flag = match &value {
                        FormatValue::Null => false,
                        FormatValue::Boolean(inner) => *inner,
                        _ => true,
                    };
                    let word: &[u8] = if flag {
                        if conversion as u8 == b'B' { b"TRUE" } else { b"true" }
                    } else if conversion as u8 == b'B' {
                        b"FALSE"
                    } else {
                        b"false"
                    };
                    let text = ascii_units(word);
                    format_append(&mut out, &[], &text, &[], spec.width, spec.left, false)?;
                }
                b'd' => {
                    if spec.alternate || spec.precision.is_some() {
                        return Err(DalvikError::IllegalArgument);
                    }
                    let number = match value {
                        FormatValue::Int32(inner) => inner as i64,
                        FormatValue::Int64(inner) => inner,
                        _ => return Err(DalvikError::IllegalArgument),
                    };
                    let negative = number < 0;
                    let mut digits = numeric_digits_units(number.unsigned_abs(), 10, false);
                    if spec.comma {
                        // Only the comma grouping separator of the root and English
                        // locales is known here; refuse other locales instead of
                        // printing the wrong separator.
                        if !language.is_empty() && language != b"en" {
                            return Err(DalvikError::IllegalArgument);
                        }
                        digits = group_decimal_units(digits);
                    }
                    let mut prefix: Vec<u16> = Vec::new();
                    let mut suffix: Vec<u16> = Vec::new();
                    if negative {
                        if spec.paren {
                            prefix.push(b'(' as u16);
                            suffix.push(b')' as u16);
                        } else {
                            prefix.push(b'-' as u16);
                        }
                    } else if spec.plus {
                        prefix.push(b'+' as u16);
                    } else if spec.space {
                        prefix.push(b' ' as u16);
                    }
                    format_append(
                        &mut out,
                        &prefix,
                        &digits,
                        &suffix,
                        spec.width,
                        spec.left,
                        spec.zero,
                    )?;
                }
                b'o' | b'x' | b'X' => {
                    if spec.plus
                        || spec.space
                        || spec.comma
                        || spec.paren
                        || spec.precision.is_some()
                    {
                        return Err(DalvikError::IllegalArgument);
                    }
                    let (raw, bits) = match value {
                        FormatValue::Int32(inner) => (inner as u32 as u64, 32u32),
                        FormatValue::Int64(inner) => (inner as u64, 64u32),
                        _ => return Err(DalvikError::IllegalArgument),
                    };
                    let mask = if bits == 32 { 0xFFFF_FFFFu64 } else { u64::MAX };
                    let raw = raw & mask;
                    let conversion = conversion as u8;
                    let (radix, uppercase) = if conversion == b'o' {
                        (8u32, false)
                    } else if conversion == b'x' {
                        (16u32, false)
                    } else {
                        (16u32, true)
                    };
                    let digits = numeric_digits_units(raw, radix, uppercase);
                    let mut prefix: Vec<u16> = Vec::new();
                    if spec.alternate {
                        if conversion == b'o' {
                            prefix.push(b'0' as u16);
                        } else if conversion == b'X' {
                            prefix.push(b'0' as u16);
                            prefix.push(b'X' as u16);
                        } else {
                            prefix.push(b'0' as u16);
                            prefix.push(b'x' as u16);
                        }
                    }
                    format_append(
                        &mut out,
                        &prefix,
                        &digits,
                        &[],
                        spec.width,
                        spec.left,
                        spec.zero,
                    )?;
                }
                _ => return Err(DalvikError::IllegalArgument),
            }
        }
        Ok(out)
    }

    fn format_value_of(&self, handle: u64) -> FormatValue {
        if handle == 0 {
            return FormatValue::Null;
        }
        if let Some(bytes) = self.string_bytes(handle) {
            return FormatValue::Text(mutf8_utf16_units(bytes));
        }
        if let Ok(object) = self.object(handle) {
            if let Some(bytes) = object.builder_text.as_ref() {
                return FormatValue::Text(mutf8_utf16_units(bytes));
            }
            if let (Some(value), Some(class)) = (object.boxed_value, object.external_class) {
                match class {
                    b"Ljava/lang/Integer;" => {
                        return FormatValue::Int32(value as u32 as i32);
                    }
                    b"Ljava/lang/Long;" => return FormatValue::Int64(value as i64),
                    b"Ljava/lang/Boolean;" => return FormatValue::Boolean(value != 0),
                    b"Ljava/lang/Float;" => {
                        let text = java_float_text(f32::from_bits(value as u32));
                        return FormatValue::Text(mutf8_utf16_units(&text));
                    }
                    b"Ljava/lang/Double;" => {
                        let text = java_double_text(f64::from_bits(value));
                        return FormatValue::Text(mutf8_utf16_units(&text));
                    }
                    b"Ljava/lang/Character;" => {
                        return FormatValue::Text(vec![value as u16]);
                    }
                    _ => {}
                }
            }
        }
        FormatValue::Other
    }

    /// Returns the real text of a synthetic boxed wrapper handle.
    fn boxed_text(&self, handle: u64) -> Option<Vec<u8>> {
        let object = self.object(handle).ok()?;
        let value = object.boxed_value?;
        let descriptor = object.external_class?;
        let mut text = Vec::new();
        if descriptor == b"Ljava/lang/Integer;" {
            append_i32_decimal(&mut text, value as u32 as i32);
        } else if descriptor == b"Ljava/lang/Long;" {
            append_i64_decimal(&mut text, value as i64);
        } else if descriptor == b"Ljava/lang/Boolean;" {
            text.extend_from_slice(if value != 0 { b"true" } else { b"false" });
        } else if descriptor == b"Ljava/lang/Float;" {
            text.extend_from_slice(&java_float_text(f32::from_bits(value as u32)));
        } else if descriptor == b"Ljava/lang/Double;" {
            text.extend_from_slice(&java_double_text(f64::from_bits(value)));
        } else if descriptor == b"Ljava/lang/Character;" {
            text.extend_from_slice(&mutf8_from_units(&[value as u16]));
        } else {
            return None;
        }
        Some(text)
    }

    /// Boxed java.lang.Integer, Long and Boolean wrappers: valueOf, the
    /// constructors, unboxing, equals, hashCode, compareTo and toString.
    /// Kept out of `invoke_external` so the unoptimized kernel build does not
    /// add these locals to that already-large stack frame.
    #[inline(never)]
    fn invoke_boxed_wrappers(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        receiver: Option<u64>,
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        let integer = class_descriptor == b"Ljava/lang/Integer;";
        let long = class_descriptor == b"Ljava/lang/Long;";
        let boolean = class_descriptor == b"Ljava/lang/Boolean;";
        if !integer && !long && !boolean {
            return None;
        }
        let expected: &[u8] = if integer {
            b"I"
        } else if long {
            b"J"
        } else {
            b"Z"
        };
        if static_call {
            if method_name != b"valueOf" || params.len() != 1 || args.len() != 1 {
                return None;
            }
            let param = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param != expected {
                return None;
            }
            let boxed_value = if integer {
                args[0] as u32 as u64
            } else if boolean {
                u64::from(args[0] as u32 != 0)
            } else {
                args[0]
            };
            let boxed: &'static [u8] = if integer {
                b"Ljava/lang/Integer;"
            } else if long {
                b"Ljava/lang/Long;"
            } else {
                b"Ljava/lang/Boolean;"
            };
            return Some(Ok(self.allocate_boxed(boxed, boxed_value)));
        }
        let handle = match receiver {
            Some(value) => value,
            None => return Some(Err(DalvikError::BadArguments)),
        };
        let stored = match self.object(handle) {
            Ok(object) => {
                if object.external_class != Some(class_descriptor) {
                    return None;
                }
                match object.boxed_value {
                    Some(value) => value,
                    None => return Some(Err(DalvikError::BadArguments)),
                }
            }
            Err(error) => return Some(Err(error)),
        };
        if method_name == b"<init>" && params.len() == 1 && args.len() == 1 {
            let param = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param != expected {
                return None;
            }
            let new_value = if integer {
                args[0] as u32 as u64
            } else if boolean {
                u64::from(args[0] as u32 != 0)
            } else {
                args[0]
            };
            let object = match self.object_mut(handle) {
                Ok(value) => value,
                Err(error) => return Some(Err(error)),
            };
            object.boxed_value = Some(new_value);
            return Some(Ok(0));
        }
        if method_name == b"intValue" && integer && params.is_empty() && args.is_empty() {
            return Some(Ok(stored as u32 as u64));
        }
        if method_name == b"longValue" && params.is_empty() && args.is_empty() {
            if long {
                return Some(Ok(stored));
            }
            if integer {
                return Some(Ok((stored as u32 as i32 as i64) as u64));
            }
            return None;
        }
        if method_name == b"booleanValue" && boolean && params.is_empty() && args.is_empty() {
            return Some(Ok(stored & 1));
        }
        if method_name == b"toString" && params.is_empty() && args.is_empty() {
            let text = match self.boxed_text(handle) {
                Some(text) => text,
                None => return None,
            };
            return Some(Ok(self.allocate_owned_string(text)));
        }
        if method_name == b"hashCode" && params.is_empty() && args.is_empty() {
            let hash = if integer {
                stored as u32 as u64
            } else if long {
                let value = stored;
                ((value ^ (value >> 32)) as u32) as u64
            } else if stored != 0 {
                1231
            } else {
                1237
            };
            return Some(Ok(hash));
        }
        if method_name == b"equals" && params.len() == 1 && args.len() == 1 {
            let param = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param != b"Ljava/lang/Object;" {
                return None;
            }
            if args[0] == 0 {
                return Some(Ok(0));
            }
            let other = match self.object(args[0]) {
                Ok(object) => object,
                Err(error) => return Some(Err(error)),
            };
            let equal =
                other.external_class == Some(class_descriptor) && other.boxed_value == Some(stored);
            return Some(Ok(u64::from(equal)));
        }
        if method_name == b"compareTo" && params.len() == 1 && args.len() == 1 {
            let param = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param != class_descriptor {
                return None;
            }
            let other = match self.object(args[0]) {
                Ok(object) => object,
                Err(error) => return Some(Err(error)),
            };
            if other.external_class != Some(class_descriptor) {
                return Some(Err(DalvikError::BadArguments));
            }
            let other_value = match other.boxed_value {
                Some(value) => value,
                None => return Some(Err(DalvikError::BadArguments)),
            };
            let order: i32 = if integer {
                let a = stored as u32 as i32;
                let b = other_value as u32 as i32;
                if a < b {
                    -1
                } else if a > b {
                    1
                } else {
                    0
                }
            } else if long {
                let a = stored as i64;
                let b = other_value as i64;
                if a < b {
                    -1
                } else if a > b {
                    1
                } else {
                    0
                }
            } else {
                let a = stored != 0;
                let b = other_value != 0;
                if a == b {
                    0
                } else if !a {
                    -1
                } else {
                    1
                }
            };
            return Some(Ok(order as u32 as u64));
        }
        None
    }

    /// `java.lang.Character`: Unicode classification, case conversion,
    /// digit conversion, surrogate helpers and the boxed Character wrapper.
    /// Kept out of `invoke_external` so the unoptimized kernel build does not
    /// add these locals to that already-large stack frame.
    #[inline(never)]
    fn invoke_character(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        receiver: Option<u64>,
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        if class_descriptor != b"Ljava/lang/Character;" {
            return None;
        }
        let char_unit = |raw: u64| (raw as u32 & 0xffff) as u16;
        if static_call {
            let one_char = params.len() == 1
                && args.len() == 1
                && char_param_is(self.data, params, 0, b"C");
            let one_int = params.len() == 1
                && args.len() == 1
                && char_param_is(self.data, params, 0, b"I");
            let any_one = one_char || one_int;
            let bool_result = |value: Result<bool, DalvikError>| -> Option<Result<u64, DalvikError>> {
                match value {
                    Ok(flag) => Some(Ok(u64::from(flag))),
                    Err(error) => Some(Err(error)),
                }
            };
            let int_result = |value: Result<u64, DalvikError>| -> Option<Result<u64, DalvikError>> {
                match value {
                    Ok(number) => Some(Ok(number)),
                    Err(error) => Some(Err(error)),
                }
            };
            match method_name {
                b"isDigit" if any_one => {
                    return bool_result(
                        character_code_point(args, one_int)
                            .map(crate::experimental::char_map::is_digit),
                    );
                }
                b"isLetter" if any_one => {
                    return bool_result(
                        character_code_point(args, one_int)
                            .map(crate::experimental::char_map::is_letter),
                    );
                }
                b"isLetterOrDigit" if any_one => {
                    return bool_result(character_code_point(args, one_int).map(|cp| {
                        crate::experimental::char_map::is_letter(cp)
                            || crate::experimental::char_map::is_digit(cp)
                    }));
                }
                b"isWhitespace" if any_one => {
                    return bool_result(character_code_point(args, one_int).map(|cp| {
                        cp <= 0xffff && is_java_whitespace(cp as u16)
                    }));
                }
                b"isSpaceChar" if any_one => {
                    return bool_result(
                        character_code_point(args, one_int)
                            .map(crate::experimental::char_map::is_space_char),
                    );
                }
                b"isUpperCase" if any_one => {
                    return bool_result(
                        character_code_point(args, one_int)
                            .map(crate::experimental::char_map::is_upper),
                    );
                }
                b"isLowerCase" if any_one => {
                    return bool_result(
                        character_code_point(args, one_int)
                            .map(crate::experimental::char_map::is_lower),
                    );
                }
                b"isTitleCase" if any_one => {
                    return bool_result(
                        character_code_point(args, one_int)
                            .map(crate::experimental::char_map::is_title),
                    );
                }
                b"isDefined" if any_one => {
                    return bool_result(
                        character_code_point(args, one_int)
                            .map(crate::experimental::char_map::is_defined),
                    );
                }
                b"isAlphabetic" if one_int => {
                    return bool_result(
                        character_code_point(args, true)
                            .map(crate::experimental::char_map::is_alphabetic),
                    );
                }
                b"isMirrored" if any_one => {
                    let cp = if one_int {
                        args[0] as u32
                    } else {
                        char_unit(args[0]) as u32
                    };
                    return bool_result(Ok(crate::experimental::char_map::is_mirrored(cp)));
                }
                b"isIdeographic" if one_int => {
                    let cp = args[0] as u32;
                    return bool_result(Ok(crate::experimental::char_map::is_ideographic(cp)));
                }
                b"isJavaIdentifierStart" | b"isJavaLetter" if any_one => {
                    let cp = if one_int {
                        args[0] as u32
                    } else {
                        char_unit(args[0]) as u32
                    };
                    return bool_result(Ok(
                        crate::experimental::char_map::is_java_identifier_start(cp),
                    ));
                }
                b"isJavaIdentifierPart" | b"isJavaLetterOrDigit" if any_one => {
                    let cp = if one_int {
                        args[0] as u32
                    } else {
                        char_unit(args[0]) as u32
                    };
                    return bool_result(Ok(
                        crate::experimental::char_map::is_java_identifier_part(cp),
                    ));
                }
                b"isUnicodeIdentifierStart" if any_one => {
                    let cp = if one_int {
                        args[0] as u32
                    } else {
                        char_unit(args[0]) as u32
                    };
                    return bool_result(Ok(
                        crate::experimental::char_map::is_unicode_identifier_start(cp),
                    ));
                }
                b"isUnicodeIdentifierPart" if any_one => {
                    let cp = if one_int {
                        args[0] as u32
                    } else {
                        char_unit(args[0]) as u32
                    };
                    return bool_result(Ok(
                        crate::experimental::char_map::is_unicode_identifier_part(cp),
                    ));
                }
                b"isIdentifierIgnorable" if any_one => {
                    let cp = if one_int {
                        args[0] as u32
                    } else {
                        char_unit(args[0]) as u32
                    };
                    return bool_result(Ok(
                        crate::experimental::char_map::is_identifier_ignorable(cp),
                    ));
                }
                b"getDirectionality" if any_one => {
                    let cp = if one_int {
                        args[0] as u32
                    } else {
                        char_unit(args[0]) as u32
                    };
                    return Some(Ok(
                        crate::experimental::char_map::directionality(cp) as u32 as u64,
                    ));
                }
                b"isISOControl" if any_one => {
                    return bool_result(character_code_point(args, one_int).map(|cp| {
                        cp <= 0x9f && (cp <= 0x1f || (0x7f..=0x9f).contains(&cp))
                    }));
                }
                b"isHighSurrogate" if one_char => {
                    return bool_result(Ok((0xd800..=0xdbff).contains(&char_unit(args[0]))));
                }
                b"isLowSurrogate" if one_char => {
                    return bool_result(Ok((0xdc00..=0xdfff).contains(&char_unit(args[0]))));
                }
                b"isSurrogate" if one_char => {
                    return bool_result(Ok((0xd800..=0xdfff).contains(&char_unit(args[0]))));
                }
                b"isSurrogatePair"
                    if params.len() == 2
                        && args.len() == 2
                        && char_param_is(self.data, params, 0, b"C")
                        && char_param_is(self.data, params, 1, b"C") =>
                {
                    return bool_result(Ok(
                        (0xd800..=0xdbff).contains(&char_unit(args[0]))
                            && (0xdc00..=0xdfff).contains(&char_unit(args[1])),
                    ));
                }
                b"isSupplementaryCodePoint" if one_int => {
                    let cp = args[0] as u32 as i32;
                    return bool_result(Ok((0x10000..=0x10ffff).contains(&cp)));
                }
                b"isValidCodePoint" if one_int => {
                    let cp = args[0] as u32 as i32;
                    return bool_result(Ok((0..=0x10ffff).contains(&cp)));
                }
                b"charCount" if one_int => {
                    let cp = args[0] as u32 as i32;
                    let count: i32 = if cp >= 0x10000 { 2 } else { 1 };
                    return Some(Ok(count as u32 as u64));
                }
                b"getType" if any_one => {
                    return int_result(
                        character_code_point(args, one_int)
                            .map(|cp| u64::from(crate::experimental::char_map::type_of(cp))),
                    );
                }
                b"toUpperCase" if any_one => {
                    return int_result(character_code_point(args, one_int).map(|cp| {
                        if one_char {
                            u64::from(simple_char_case(cp as u16, true))
                        } else {
                            u64::from(code_point_case(cp, true))
                        }
                    }));
                }
                b"toLowerCase" if any_one => {
                    return int_result(character_code_point(args, one_int).map(|cp| {
                        if one_char {
                            u64::from(simple_char_case(cp as u16, false))
                        } else {
                            u64::from(code_point_case(cp, false))
                        }
                    }));
                }
                b"reverseBytes" if one_char => {
                    let raw_unit = char_unit(args[0]);
                    return Some(Ok(u64::from(raw_unit.rotate_left(8))));
                }
                b"toString" if one_char => {
                    let text = mutf8_from_units(&[char_unit(args[0])]);
                    return Some(Ok(self.allocate_owned_string(text)));
                }
                b"valueOf" if one_char => {
                    return Some(Ok(self.allocate_boxed(
                        b"Ljava/lang/Character;",
                        u64::from(char_unit(args[0])),
                    )));
                }
                b"hashCode" if one_char => return Some(Ok(u64::from(char_unit(args[0])))),
                b"compare"
                    if params.len() == 2
                        && args.len() == 2
                        && char_param_is(self.data, params, 0, b"C")
                        && char_param_is(self.data, params, 1, b"C") =>
                {
                    let left = char_unit(args[0]) as i32;
                    let right = char_unit(args[1]) as i32;
                    let order: i32 = left - right;
                    return Some(Ok(order as u32 as u64));
                }
                b"digit"
                    if params.len() == 2
                        && args.len() == 2
                        && (char_param_is(self.data, params, 0, b"C")
                            || char_param_is(self.data, params, 0, b"I"))
                        && char_param_is(self.data, params, 1, b"I") =>
                {
                    let int_overload = char_param_is(self.data, params, 0, b"I");
                    let cp = match character_code_point(args, int_overload) {
                        Ok(value) => value,
                        Err(error) => return Some(Err(error)),
                    };
                    let radix = args[1] as u32 as i32;
                    let digit_value = if (2..=36).contains(&radix) {
                        character_digit(cp, radix as u32)
                    } else {
                        -1
                    };
                    return Some(Ok(digit_value as u32 as u64));
                }
                b"getNumericValue"
                    if params.len() == 1
                        && args.len() == 1
                        && (char_param_is(self.data, params, 0, b"C")
                            || char_param_is(self.data, params, 0, b"I")) =>
                {
                    let int_overload = char_param_is(self.data, params, 0, b"I");
                    let cp = match character_code_point(args, int_overload) {
                        Ok(value) => value,
                        Err(error) => return Some(Err(error)),
                    };
                    let numeric_value = if crate::experimental::char_map::is_digit(cp) {
                        crate::experimental::char_map::digit_value(cp)
                            .map(|v| v as i32)
                            .unwrap_or(-1)
                    } else if (b'a' as u32..=b'z' as u32).contains(&cp) {
                        (cp - b'a' as u32) as i32 + 10
                    } else if (b'A' as u32..=b'Z' as u32).contains(&cp) {
                        (cp - b'A' as u32) as i32 + 10
                    } else {
                        -1
                    };
                    return Some(Ok(numeric_value as u32 as u64));
                }
                b"forDigit"
                    if params.len() == 2
                        && args.len() == 2
                        && char_param_is(self.data, params, 0, b"I")
                        && char_param_is(self.data, params, 1, b"I") =>
                {
                    let digit = args[0] as u32 as i32;
                    let radix = args[1] as u32 as i32;
                    let digit_unit: u16 =
                        if (2..=36).contains(&radix) && radix > digit && digit >= 0 {
                            if digit < 10 {
                                b'0' as u16 + digit as u16
                            } else {
                                b'a' as u16 + (digit as u16 - 10)
                            }
                        } else {
                            0
                        };
                    return Some(Ok(u64::from(digit_unit)));
                }
                b"toCodePoint"
                    if params.len() == 2
                        && args.len() == 2
                        && char_param_is(self.data, params, 0, b"C")
                        && char_param_is(self.data, params, 1, b"C") =>
                {
                    let high = char_unit(args[0]) as i32;
                    let low = char_unit(args[1]) as i32;
                    let cp = (high.wrapping_sub(0xd800) << 10 | low.wrapping_sub(0xdc00))
                        .wrapping_add(0x10000);
                    return Some(Ok(cp as u32 as u64));
                }
                b"isBmpCodePoint" if one_int => {
                    let cp = args[0] as u32;
                    return bool_result(Ok((cp >> 16) == 0));
                }
                b"highSurrogate" if one_int => {
                    let cp = args[0] as u32;
                    let value = ((cp >> 10) + 0xd7c0) & 0xffff;
                    return Some(Ok(u64::from(value)));
                }
                b"lowSurrogate" if one_int => {
                    let cp = args[0] as u32;
                    let value = ((cp & 0x3ff) + 0xdc00) & 0xffff;
                    return Some(Ok(u64::from(value)));
                }
                b"toChars"
                    if params.len() == 1
                        && args.len() == 1
                        && char_param_is(self.data, params, 0, b"I") =>
                {
                    let cp = args[0] as u32;
                    if cp > 0x10ffff {
                        return Some(Err(DalvikError::IllegalArgument));
                    }
                    let array_type = match self.type_index_for_descriptor(b"[C") {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::BadDex)),
                    };
                    let data = if cp <= 0xffff {
                        vec![cp as u64]
                    } else {
                        vec![
                            u64::from(((cp >> 10) + 0xd7c0) & 0xffff),
                            u64::from(((cp & 0x3ff) + 0xdc00) & 0xffff),
                        ]
                    };
                    return Some(Ok(self.allocate_array_with(data, array_type)));
                }
                b"toChars"
                    if params.len() == 3
                        && args.len() == 3
                        && char_param_is(self.data, params, 0, b"I")
                        && char_param_is(self.data, params, 1, b"[C")
                        && char_param_is(self.data, params, 2, b"I") =>
                {
                    let cp = args[0] as u32;
                    if cp > 0x10ffff {
                        return Some(Err(DalvikError::IllegalArgument));
                    }
                    if args[1] == 0 {
                        return Some(Err(DalvikError::NullReference));
                    }
                    let dst_len = match self.char_array_units(args[1]) {
                        Ok(units) => units.len(),
                        Err(error) => return Some(Err(error)),
                    };
                    let dst_index = args[2] as u32 as i32;
                    let needed = if cp <= 0xffff { 1usize } else { 2usize };
                    if dst_index < 0
                        || (dst_index as usize).checked_add(needed).map_or(true, |end| end > dst_len)
                    {
                        return Some(Err(DalvikError::ArrayIndexOutOfBounds));
                    }
                    let index = dst_index as usize;
                    let array = match self.array_mut(args[1]) {
                        Ok(value) => value,
                        Err(error) => return Some(Err(error)),
                    };
                    if cp <= 0xffff {
                        array[index] = u64::from(cp as u16);
                        return Some(Ok(1));
                    }
                    array[index] = u64::from(((cp >> 10) + 0xd7c0) & 0xffff);
                    array[index + 1] = u64::from(((cp & 0x3ff) + 0xdc00) & 0xffff);
                    return Some(Ok(2));
                }
                b"codePointAt"
                    if params.len() == 2
                        && args.len() == 2
                        && char_param_is(self.data, params, 0, b"[C")
                        && char_param_is(self.data, params, 1, b"I") =>
                {
                    if args[0] == 0 {
                        return Some(Err(DalvikError::NullReference));
                    }
                    let units = match self.char_array_units(args[0]) {
                        Ok(value) => value,
                        Err(error) => return Some(Err(error)),
                    };
                    let index = args[1] as u32 as i32;
                    if index < 0 || index as usize >= units.len() {
                        return Some(Err(DalvikError::IndexOutOfBounds));
                    }
                    let cp = match code_point_at_units(&units, index as usize) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::IndexOutOfBounds)),
                    };
                    return Some(Ok(cp as u32 as u64));
                }
                b"codePointAt"
                    if params.len() == 3
                        && args.len() == 3
                        && char_param_is(self.data, params, 0, b"[C")
                        && char_param_is(self.data, params, 1, b"I")
                        && char_param_is(self.data, params, 2, b"I") =>
                {
                    if args[0] == 0 {
                        return Some(Err(DalvikError::NullReference));
                    }
                    let units = match self.char_array_units(args[0]) {
                        Ok(value) => value,
                        Err(error) => return Some(Err(error)),
                    };
                    let index = args[1] as u32 as i32;
                    let limit = args[2] as u32 as i32;
                    if index < 0
                        || limit < 0
                        || limit as usize > units.len()
                        || index >= limit
                    {
                        return Some(Err(DalvikError::IndexOutOfBounds));
                    }
                    let cp = match code_point_at_units(&units[..limit as usize], index as usize) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::IndexOutOfBounds)),
                    };
                    return Some(Ok(cp as u32 as u64));
                }
                b"codePointBefore"
                    if params.len() == 2
                        && args.len() == 2
                        && char_param_is(self.data, params, 0, b"[C")
                        && char_param_is(self.data, params, 1, b"I") =>
                {
                    if args[0] == 0 {
                        return Some(Err(DalvikError::NullReference));
                    }
                    let units = match self.char_array_units(args[0]) {
                        Ok(value) => value,
                        Err(error) => return Some(Err(error)),
                    };
                    let index = args[1] as u32 as i32;
                    if index < 1 || index as usize > units.len() {
                        return Some(Err(DalvikError::IndexOutOfBounds));
                    }
                    let cp = match code_point_before_units(&units, index as usize) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::IndexOutOfBounds)),
                    };
                    return Some(Ok(cp as u32 as u64));
                }
                b"codePointBefore"
                    if params.len() == 3
                        && args.len() == 3
                        && char_param_is(self.data, params, 0, b"[C")
                        && char_param_is(self.data, params, 1, b"I")
                        && char_param_is(self.data, params, 2, b"I") =>
                {
                    if args[0] == 0 {
                        return Some(Err(DalvikError::NullReference));
                    }
                    let units = match self.char_array_units(args[0]) {
                        Ok(value) => value,
                        Err(error) => return Some(Err(error)),
                    };
                    let index = args[1] as u32 as i32;
                    let start = args[2] as u32 as i32;
                    if index <= start || start < 0 || index as usize > units.len() {
                        return Some(Err(DalvikError::IndexOutOfBounds));
                    }
                    let slice = &units[start as usize..index as usize];
                    let cp = match code_point_before_units(slice, slice.len()) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::IndexOutOfBounds)),
                    };
                    return Some(Ok(cp as u32 as u64));
                }
                b"codePointCount"
                    if params.len() == 3
                        && args.len() == 3
                        && char_param_is(self.data, params, 0, b"[C")
                        && char_param_is(self.data, params, 1, b"I")
                        && char_param_is(self.data, params, 2, b"I") =>
                {
                    if args[0] == 0 {
                        return Some(Err(DalvikError::NullReference));
                    }
                    let units = match self.char_array_units(args[0]) {
                        Ok(value) => value,
                        Err(error) => return Some(Err(error)),
                    };
                    let offset = args[1] as u32 as i32;
                    let count = args[2] as u32 as i32;
                    if offset < 0 || count < 0 {
                        return Some(Err(DalvikError::IndexOutOfBounds));
                    }
                    let begin = offset as usize;
                    let end = match begin.checked_add(count as usize) {
                        Some(value) if value <= units.len() => value,
                        _ => return Some(Err(DalvikError::IndexOutOfBounds)),
                    };
                    let counted = match code_point_count_units(&units, begin, end) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::IndexOutOfBounds)),
                    };
                    return Some(Ok(counted as u32 as u64));
                }
                b"offsetByCodePoints"
                    if params.len() == 5
                        && args.len() == 5
                        && char_param_is(self.data, params, 0, b"[C")
                        && char_param_is(self.data, params, 1, b"I")
                        && char_param_is(self.data, params, 2, b"I")
                        && char_param_is(self.data, params, 3, b"I")
                        && char_param_is(self.data, params, 4, b"I") =>
                {
                    if args[0] == 0 {
                        return Some(Err(DalvikError::NullReference));
                    }
                    let units = match self.char_array_units(args[0]) {
                        Ok(value) => value,
                        Err(error) => return Some(Err(error)),
                    };
                    let start = args[1] as u32 as i32;
                    let count = args[2] as u32 as i32;
                    let index = args[3] as u32 as i32;
                    let offset = args[4] as u32 as i32;
                    if start < 0 || count < 0 || index < start {
                        return Some(Err(DalvikError::IndexOutOfBounds));
                    }
                    let begin = start as usize;
                    let end = match begin.checked_add(count as usize) {
                        Some(value) if value <= units.len() => value,
                        _ => return Some(Err(DalvikError::IndexOutOfBounds)),
                    };
                    if index as usize > end {
                        return Some(Err(DalvikError::IndexOutOfBounds));
                    }
                    let slice = &units[begin..end];
                    let moved = match offset_by_code_points_units(slice, index as usize - begin, offset) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::IndexOutOfBounds)),
                    };
                    return Some(Ok(moved as u32 as u64 + start as u32 as u64));
                }
                b"codePointAt"
                    if params.len() == 2
                        && args.len() == 2
                        && char_param_is(self.data, params, 0, b"Ljava/lang/CharSequence;")
                        && char_param_is(self.data, params, 1, b"I") =>
                {
                    if args[0] == 0 {
                        return Some(Err(DalvikError::NullReference));
                    }
                    let units = match self.char_sequence_units(args[0]) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::BadArguments)),
                    };
                    let index = args[1] as u32 as i32;
                    if index < 0 || index as usize >= units.len() {
                        return Some(Err(DalvikError::IndexOutOfBounds));
                    }
                    let cp = match code_point_at_units(&units, index as usize) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::IndexOutOfBounds)),
                    };
                    return Some(Ok(cp as u32 as u64));
                }
                b"codePointBefore"
                    if params.len() == 2
                        && args.len() == 2
                        && char_param_is(self.data, params, 0, b"Ljava/lang/CharSequence;")
                        && char_param_is(self.data, params, 1, b"I") =>
                {
                    if args[0] == 0 {
                        return Some(Err(DalvikError::NullReference));
                    }
                    let units = match self.char_sequence_units(args[0]) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::BadArguments)),
                    };
                    let index = args[1] as u32 as i32;
                    if index < 1 || index as usize > units.len() {
                        return Some(Err(DalvikError::IndexOutOfBounds));
                    }
                    let cp = match code_point_before_units(&units, index as usize) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::IndexOutOfBounds)),
                    };
                    return Some(Ok(cp as u32 as u64));
                }
                b"codePointCount"
                    if params.len() == 3
                        && args.len() == 3
                        && char_param_is(self.data, params, 0, b"Ljava/lang/CharSequence;")
                        && char_param_is(self.data, params, 1, b"I")
                        && char_param_is(self.data, params, 2, b"I") =>
                {
                    if args[0] == 0 {
                        return Some(Err(DalvikError::NullReference));
                    }
                    let units = match self.char_sequence_units(args[0]) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::BadArguments)),
                    };
                    let begin = args[1] as u32 as i32;
                    let end = args[2] as u32 as i32;
                    if begin < 0 || end < begin || end as usize > units.len() {
                        return Some(Err(DalvikError::IndexOutOfBounds));
                    }
                    let count = match code_point_count_units(&units, begin as usize, end as usize) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::IndexOutOfBounds)),
                    };
                    return Some(Ok(count as u32 as u64));
                }
                b"offsetByCodePoints"
                    if params.len() == 3
                        && args.len() == 3
                        && char_param_is(self.data, params, 0, b"Ljava/lang/CharSequence;")
                        && char_param_is(self.data, params, 1, b"I")
                        && char_param_is(self.data, params, 2, b"I") =>
                {
                    if args[0] == 0 {
                        return Some(Err(DalvikError::NullReference));
                    }
                    let units = match self.char_sequence_units(args[0]) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::BadArguments)),
                    };
                    let index = args[1] as u32 as i32;
                    let offset = args[2] as u32 as i32;
                    if index < 0 || index as usize > units.len() {
                        return Some(Err(DalvikError::IndexOutOfBounds));
                    }
                    let moved = match offset_by_code_points_units(&units, index as usize, offset) {
                        Some(value) => value,
                        None => return Some(Err(DalvikError::IndexOutOfBounds)),
                    };
                    return Some(Ok(moved as u32 as u64));
                }
                b"getName"
                    if params.len() == 1
                        && args.len() == 1
                        && char_param_is(self.data, params, 0, b"I") =>
                {
                    let code_point = args[0] as u32 as i32;
                    if !(0..=0x10FFFF).contains(&code_point) {
                        return Some(Err(DalvikError::IllegalArgument));
                    }
                    let name = match algorithmic_character_name(code_point as u32) {
                        Some(text) => text,
                        None => return Some(Err(DalvikError::UnsupportedOperation)),
                    };
                    return Some(Ok(self.allocate_owned_string(name)));
                }
                _ => return None,
            }
        }
        let handle = receiver?;
        let stored = match self.object(handle) {
            Ok(object) => {
                if object.external_class != Some(b"Ljava/lang/Character;") {
                    return None;
                }
                match object.boxed_value {
                    Some(raw) => char_unit(raw),
                    None => return Some(Err(DalvikError::BadArguments)),
                }
            }
            Err(error) => return Some(Err(error)),
        };
        if method_name == b"<init>"
            && params.len() == 1
            && args.len() == 1
            && char_param_is(self.data, params, 0, b"C")
        {
            let new_value = u64::from(char_unit(args[0]));
            let object = match self.object_mut(handle) {
                Ok(value) => value,
                Err(error) => return Some(Err(error)),
            };
            object.boxed_value = Some(new_value);
            return Some(Ok(0));
        }
        if method_name == b"charValue" && params.is_empty() && args.is_empty() {
            return Some(Ok(u64::from(stored)));
        }
        if method_name == b"toString" && params.is_empty() && args.is_empty() {
            let text = mutf8_from_units(&[stored]);
            return Some(Ok(self.allocate_owned_string(text)));
        }
        if method_name == b"hashCode" && params.is_empty() && args.is_empty() {
            return Some(Ok(u64::from(stored)));
        }
        if method_name == b"equals"
            && params.len() == 1
            && args.len() == 1
            && char_param_is(self.data, params, 0, b"Ljava/lang/Object;")
        {
            if args[0] == 0 {
                return Some(Ok(0));
            }
            let other = match self.object(args[0]) {
                Ok(object) => object,
                Err(error) => return Some(Err(error)),
            };
            let equal = other.external_class == Some(b"Ljava/lang/Character;")
                && other.boxed_value.map(char_unit) == Some(stored);
            return Some(Ok(u64::from(equal)));
        }
        if method_name == b"compareTo"
            && params.len() == 1
            && args.len() == 1
            && char_param_is(self.data, params, 0, b"Ljava/lang/Character;")
        {
            let other = match self.object(args[0]) {
                Ok(object) => object,
                Err(error) => return Some(Err(error)),
            };
            if other.external_class != Some(b"Ljava/lang/Character;") {
                return Some(Err(DalvikError::BadArguments));
            }
            let other_value = match other.boxed_value {
                Some(raw) => char_unit(raw),
                None => return Some(Err(DalvikError::BadArguments)),
            };
            let order: i32 = stored as i32 - other_value as i32;
            return Some(Ok(order as u32 as u64));
        }
        None
    }

    /// Boxed java.lang.Float and Double wrappers: valueOf, numeric and text
    /// constructors, Number conversions, NaN/infinite tests, equals,
    /// hashCode, compareTo, toString and static toString. Kept out of
    /// `invoke_external` so the unoptimized kernel build does not add these
    /// locals to that stack frame.
    #[inline(never)]
    fn invoke_boxed_float(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        receiver: Option<u64>,
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        let float = class_descriptor == b"Ljava/lang/Float;";
        let double = class_descriptor == b"Ljava/lang/Double;";
        if !float && !double {
            return None;
        }
        let expected: &[u8] = if float { b"F" } else { b"D" };
        if static_call {
            if params.len() != 1 || args.len() != 1 {
                return None;
            }
            let param = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            let wants_parse = (float && method_name == b"parseFloat")
                || (double && method_name == b"parseDouble");
            if param == b"Ljava/lang/String;"
                && (method_name == b"valueOf" || wants_parse)
            {
                if args[0] == 0 {
                    return Some(Err(DalvikError::NullReference));
                }
                let parsed = match self.string_bytes(args[0]) {
                    Some(bytes) => parse_java_float_bits(bytes, double),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                let bits = match parsed {
                    Some(value) => value,
                    None => return Some(Err(DalvikError::NumberFormat)),
                };
                if method_name == b"valueOf" {
                    let boxed: &'static [u8] = if float {
                        b"Ljava/lang/Float;"
                    } else {
                        b"Ljava/lang/Double;"
                    };
                    return Some(Ok(self.allocate_boxed(boxed, bits)));
                }
                return Some(Ok(bits));
            }
            if param != expected {
                return None;
            }
            if method_name == b"valueOf" {
                let stored = if float { args[0] as u32 as u64 } else { args[0] };
                let boxed: &'static [u8] = if float {
                    b"Ljava/lang/Float;"
                } else {
                    b"Ljava/lang/Double;"
                };
                return Some(Ok(self.allocate_boxed(boxed, stored)));
            }
            if method_name == b"toString" {
                let text = if float {
                    java_float_text(f32::from_bits(args[0] as u32))
                } else {
                    java_double_text(f64::from_bits(args[0]))
                };
                return Some(Ok(self.allocate_owned_string(text)));
            }
            return None;
        }
        let handle = match receiver {
            Some(value) => value,
            None => return Some(Err(DalvikError::BadArguments)),
        };
        let stored = match self.object(handle) {
            Ok(object) => {
                if object.external_class != Some(class_descriptor) {
                    return None;
                }
                match object.boxed_value {
                    Some(value) => value,
                    None => return Some(Err(DalvikError::BadArguments)),
                }
            }
            Err(error) => return Some(Err(error)),
        };
        if method_name == b"<init>" && params.len() == 1 && args.len() == 1 {
            let param = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param != expected {
                return None;
            }
            let new_value = if float { args[0] as u32 as u64 } else { args[0] };
            let object = match self.object_mut(handle) {
                Ok(value) => value,
                Err(error) => return Some(Err(error)),
            };
            object.boxed_value = Some(new_value);
            return Some(Ok(0));
        }
        if params.is_empty() && args.is_empty() {
            match method_name {
                b"floatValue" => {
                    let bits = if float {
                        stored as u32
                    } else {
                        (f64::from_bits(stored) as f32).to_bits()
                    };
                    return Some(Ok(bits as u64));
                }
                b"doubleValue" => {
                    let bits = if float {
                        (f32::from_bits(stored as u32) as f64).to_bits()
                    } else {
                        stored
                    };
                    return Some(Ok(bits));
                }
                b"intValue" => {
                    let value = if float {
                        f32::from_bits(stored as u32) as i32
                    } else {
                        f64::from_bits(stored) as i32
                    };
                    return Some(Ok(value as u32 as u64));
                }
                b"longValue" => {
                    let value = if float {
                        f32::from_bits(stored as u32) as i64
                    } else {
                        f64::from_bits(stored) as i64
                    };
                    return Some(Ok(value as u64));
                }
                b"isNaN" => {
                    let result = if float {
                        f32::from_bits(stored as u32).is_nan()
                    } else {
                        f64::from_bits(stored).is_nan()
                    };
                    return Some(Ok(u64::from(result)));
                }
                b"isInfinite" => {
                    let result = if float {
                        f32::from_bits(stored as u32).is_infinite()
                    } else {
                        f64::from_bits(stored).is_infinite()
                    };
                    return Some(Ok(u64::from(result)));
                }
                b"hashCode" => {
                    if float {
                        let bits = if f32::from_bits(stored as u32).is_nan() {
                            0x7fc0_0000u32
                        } else {
                            stored as u32
                        };
                        return Some(Ok(bits as u64));
                    }
                    let bits = if f64::from_bits(stored).is_nan() {
                        0x7ff8_0000_0000_0000u64
                    } else {
                        stored
                    };
                    let hash = ((bits ^ (bits >> 32)) as u32) as u64;
                    return Some(Ok(hash));
                }
                b"toString" => {
                    let text = match self.boxed_text(handle) {
                        Some(text) => text,
                        None => return None,
                    };
                    return Some(Ok(self.allocate_owned_string(text)));
                }
                _ => return None,
            }
        }
        if method_name == b"equals" && params.len() == 1 && args.len() == 1 {
            let param = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param != b"Ljava/lang/Object;" {
                return None;
            }
            if args[0] == 0 {
                return Some(Ok(0));
            }
            let other = match self.object(args[0]) {
                Ok(object) => object,
                Err(error) => return Some(Err(error)),
            };
            if other.external_class != Some(class_descriptor) {
                return Some(Ok(0));
            }
            let other_value = match other.boxed_value {
                Some(value) => value,
                None => return Some(Ok(0)),
            };
            let equal = if float {
                let first = if f32::from_bits(stored as u32).is_nan() {
                    0x7fc0_0000u32
                } else {
                    stored as u32
                };
                let second = if f32::from_bits(other_value as u32).is_nan() {
                    0x7fc0_0000u32
                } else {
                    other_value as u32
                };
                first == second
            } else {
                let first = if f64::from_bits(stored).is_nan() {
                    0x7ff8_0000_0000_0000u64
                } else {
                    stored
                };
                let second = if f64::from_bits(other_value).is_nan() {
                    0x7ff8_0000_0000_0000u64
                } else {
                    other_value
                };
                first == second
            };
            return Some(Ok(u64::from(equal)));
        }
        if method_name == b"compareTo" && params.len() == 1 && args.len() == 1 {
            let param = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param != class_descriptor {
                return None;
            }
            let other = match self.object(args[0]) {
                Ok(object) => object,
                Err(error) => return Some(Err(error)),
            };
            if other.external_class != Some(class_descriptor) {
                return Some(Err(DalvikError::BadArguments));
            }
            let other_value = match other.boxed_value {
                Some(value) => value,
                None => return Some(Err(DalvikError::BadArguments)),
            };
            let order = if float {
                java_compare_f32(
                    f32::from_bits(stored as u32),
                    f32::from_bits(other_value as u32),
                )
            } else {
                java_compare_f64(f64::from_bits(stored), f64::from_bits(other_value))
            };
            return Some(Ok(order as u32 as u64));
        }
        None
    }

    /// java.lang.Math exact int/long helpers: addExact, subtractExact,
    /// multiplyExact, negateExact, incrementExact, decrementExact, absExact
    /// and toIntExact. Overflow maps to ArithmeticException. Kept out of
    /// `invoke_external` so the unoptimized kernel build does not add these
    /// locals to that stack frame.
    #[inline(never)]
    fn invoke_math_exact(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        if !static_call
            || class_descriptor != b"Ljava/lang/Math;"
            || params.is_empty()
            || params.len() != args.len()
        {
            return None;
        }
        let param0 = match dex::type_descriptor(self.data, params[0]) {
            Ok(value) => value,
            Err(_) => return Some(Err(DalvikError::BadDex)),
        };
        if params.len() == 1 && param0 == b"I" {
            let value = args[0] as u32 as i32;
            let result = match method_name {
                b"negateExact" => value.checked_neg(),
                b"incrementExact" => value.checked_add(1),
                b"decrementExact" => value.checked_sub(1),
                b"absExact" => value.checked_abs(),
                _ => return None,
            };
            return Some(match result {
                Some(exact) => Ok(exact as u32 as u64),
                None => Err(DalvikError::ArithmeticOverflow),
            });
        }
        if params.len() == 1 && param0 == b"J" {
            let value = args[0] as i64;
            if method_name == b"toIntExact" {
                if value < i32::MIN as i64 || value > i32::MAX as i64 {
                    return Some(Err(DalvikError::ArithmeticOverflow));
                }
                return Some(Ok(value as i32 as u32 as u64));
            }
            let result = match method_name {
                b"negateExact" => value.checked_neg(),
                b"incrementExact" => value.checked_add(1),
                b"decrementExact" => value.checked_sub(1),
                b"absExact" => value.checked_abs(),
                _ => return None,
            };
            return Some(match result {
                Some(exact) => Ok(exact as u64),
                None => Err(DalvikError::ArithmeticOverflow),
            });
        }
        if params.len() != 2 {
            return None;
        }
        let param1 = match dex::type_descriptor(self.data, params[1]) {
            Ok(value) => value,
            Err(_) => return Some(Err(DalvikError::BadDex)),
        };
        if param0 == b"I" && param1 == b"I" {
            let left = args[0] as u32 as i32;
            let right = args[1] as u32 as i32;
            let result = match method_name {
                b"addExact" => left.checked_add(right),
                b"subtractExact" => left.checked_sub(right),
                b"multiplyExact" => left.checked_mul(right),
                _ => return None,
            };
            return Some(match result {
                Some(exact) => Ok(exact as u32 as u64),
                None => Err(DalvikError::ArithmeticOverflow),
            });
        }
        if param0 == b"J" && param1 == b"J" {
            let left = args[0] as i64;
            let right = args[1] as i64;
            let result = match method_name {
                b"addExact" => left.checked_add(right),
                b"subtractExact" => left.checked_sub(right),
                b"multiplyExact" => left.checked_mul(right),
                _ => return None,
            };
            return Some(match result {
                Some(exact) => Ok(exact as u64),
                None => Err(DalvikError::ArithmeticOverflow),
            });
        }
        None
    }

    /// Constant values of external `static final` primitive fields such as
    /// `Float.MAX_VALUE` and `Integer.MAX_VALUE`. Fields the bridge does not
    /// know return `None`, so the normal static slot is read.
    fn external_static_constant(&mut self, field_idx: u32) -> Option<u64> {
        let field = dex::field_id(self.data, field_idx).ok()?;
        let class_descriptor = dex::type_descriptor(self.data, field.class_idx).ok()?;
        let name = dex::string(self.data, field.name_idx).ok()?;
        if class_descriptor == b"Ljava/util/Locale;" {
            let tag = locale_static_tag(name)?;
            return Some(self.allocate_locale(tag.to_vec()));
        }
        if class_descriptor == b"Ljava/nio/charset/StandardCharsets;" {
            let charset = standard_charset_name(name)?;
            return Some(self.allocate_charset(charset.to_vec()));
        }
        let value = match (class_descriptor, name) {
            (b"Ljava/lang/Float;", b"NaN") => f32::NAN.to_bits() as u64,
            (b"Ljava/lang/Float;", b"POSITIVE_INFINITY") => {
                f32::INFINITY.to_bits() as u64
            }
            (b"Ljava/lang/Float;", b"NEGATIVE_INFINITY") => {
                f32::NEG_INFINITY.to_bits() as u64
            }
            (b"Ljava/lang/Float;", b"MAX_VALUE") => f32::MAX.to_bits() as u64,
            (b"Ljava/lang/Float;", b"MIN_VALUE") => f32::from_bits(1).to_bits() as u64,
            (b"Ljava/lang/Float;", b"MIN_NORMAL") => {
                f32::MIN_POSITIVE.to_bits() as u64
            }
            (b"Ljava/lang/Float;", b"MAX_EXPONENT") => 127,
            (b"Ljava/lang/Float;", b"MIN_EXPONENT") => (-126i32) as u32 as u64,
            (b"Ljava/lang/Float;", b"SIZE") => 32,
            (b"Ljava/lang/Float;", b"BYTES") => 4,
            (b"Ljava/lang/Double;", b"NaN") => f64::NAN.to_bits(),
            (b"Ljava/lang/Double;", b"POSITIVE_INFINITY") => f64::INFINITY.to_bits(),
            (b"Ljava/lang/Double;", b"NEGATIVE_INFINITY") => f64::NEG_INFINITY.to_bits(),
            (b"Ljava/lang/Double;", b"MAX_VALUE") => f64::MAX.to_bits(),
            (b"Ljava/lang/Double;", b"MIN_VALUE") => f64::from_bits(1).to_bits(),
            (b"Ljava/lang/Double;", b"MIN_NORMAL") => {
                f64::MIN_POSITIVE.to_bits()
            }
            (b"Ljava/lang/Double;", b"MAX_EXPONENT") => 1023,
            (b"Ljava/lang/Double;", b"MIN_EXPONENT") => (-1022i32) as u32 as u64,
            (b"Ljava/lang/Double;", b"SIZE") => 64,
            (b"Ljava/lang/Double;", b"BYTES") => 8,
            (b"Ljava/lang/Integer;", b"MAX_VALUE") => i32::MAX as u32 as u64,
            (b"Ljava/lang/Integer;", b"MIN_VALUE") => i32::MIN as u32 as u64,
            (b"Ljava/lang/Integer;", b"SIZE") => 32,
            (b"Ljava/lang/Integer;", b"BYTES") => 4,
            (b"Ljava/lang/Long;", b"MAX_VALUE") => i64::MAX as u64,
            (b"Ljava/lang/Long;", b"MIN_VALUE") => i64::MIN as u64,
            (b"Ljava/lang/Long;", b"SIZE") => 64,
            (b"Ljava/lang/Long;", b"BYTES") => 8,
            (b"Ljava/lang/Character;", b"MIN_RADIX") => 2,
            (b"Ljava/lang/Character;", b"MAX_RADIX") => 36,
            (b"Ljava/lang/Character;", b"MIN_CODE_POINT") => 0,
            (b"Ljava/lang/Character;", b"MAX_CODE_POINT") => 0x10ffff,
            (b"Ljava/lang/Character;", b"MIN_SUPPLEMENTARY_CODE_POINT") => 0x10000,
            (b"Ljava/lang/Character;", b"MIN_HIGH_SURROGATE") => 0xd800,
            (b"Ljava/lang/Character;", b"MAX_HIGH_SURROGATE") => 0xdbff,
            (b"Ljava/lang/Character;", b"MIN_LOW_SURROGATE") => 0xdc00,
            (b"Ljava/lang/Character;", b"MAX_LOW_SURROGATE") => 0xdfff,
            (b"Ljava/lang/Character;", b"MIN_SURROGATE") => 0xd800,
            (b"Ljava/lang/Character;", b"MAX_SURROGATE") => 0xdfff,
            (b"Ljava/lang/Character;", b"SIZE") => 16,
            (b"Ljava/lang/Character;", b"BYTES") => 2,
            (b"Ljava/lang/Character;", b"UNASSIGNED") => 0,
            (b"Ljava/lang/Character;", b"UPPERCASE_LETTER") => 1,
            (b"Ljava/lang/Character;", b"LOWERCASE_LETTER") => 2,
            (b"Ljava/lang/Character;", b"TITLECASE_LETTER") => 3,
            (b"Ljava/lang/Character;", b"MODIFIER_LETTER") => 4,
            (b"Ljava/lang/Character;", b"OTHER_LETTER") => 5,
            (b"Ljava/lang/Character;", b"NON_SPACING_MARK") => 6,
            (b"Ljava/lang/Character;", b"ENCLOSING_MARK") => 7,
            (b"Ljava/lang/Character;", b"COMBINING_SPACING_MARK") => 8,
            (b"Ljava/lang/Character;", b"DECIMAL_DIGIT_NUMBER") => 9,
            (b"Ljava/lang/Character;", b"LETTER_NUMBER") => 10,
            (b"Ljava/lang/Character;", b"OTHER_NUMBER") => 11,
            (b"Ljava/lang/Character;", b"SPACE_SEPARATOR") => 12,
            (b"Ljava/lang/Character;", b"LINE_SEPARATOR") => 13,
            (b"Ljava/lang/Character;", b"PARAGRAPH_SEPARATOR") => 14,
            (b"Ljava/lang/Character;", b"CONTROL") => 15,
            (b"Ljava/lang/Character;", b"FORMAT") => 16,
            (b"Ljava/lang/Character;", b"PRIVATE_USE") => 18,
            (b"Ljava/lang/Character;", b"SURROGATE") => 19,
            (b"Ljava/lang/Character;", b"DASH_PUNCTUATION") => 20,
            (b"Ljava/lang/Character;", b"START_PUNCTUATION") => 21,
            (b"Ljava/lang/Character;", b"END_PUNCTUATION") => 22,
            (b"Ljava/lang/Character;", b"CONNECTOR_PUNCTUATION") => 23,
            (b"Ljava/lang/Character;", b"OTHER_PUNCTUATION") => 24,
            (b"Ljava/lang/Character;", b"MATH_SYMBOL") => 25,
            (b"Ljava/lang/Character;", b"CURRENCY_SYMBOL") => 26,
            (b"Ljava/lang/Character;", b"MODIFIER_SYMBOL") => 27,
            (b"Ljava/lang/Character;", b"OTHER_SYMBOL") => 28,
            (b"Ljava/lang/Character;", b"INITIAL_QUOTE_PUNCTUATION") => 29,
            (b"Ljava/lang/Character;", b"FINAL_QUOTE_PUNCTUATION") => 30,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_UNDEFINED") => (-1i32) as u32 as u64,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_LEFT_TO_RIGHT") => 0,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_RIGHT_TO_LEFT") => 1,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_RIGHT_TO_LEFT_ARABIC") => 2,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_EUROPEAN_NUMBER") => 3,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_EUROPEAN_NUMBER_SEPARATOR") => 4,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_EUROPEAN_NUMBER_TERMINATOR") => 5,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_ARABIC_NUMBER") => 6,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_COMMON_NUMBER_SEPARATOR") => 7,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_NONSPACING_MARK") => 8,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_BOUNDARY_NEUTRAL") => 9,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_PARAGRAPH_SEPARATOR") => 10,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_SEGMENT_SEPARATOR") => 11,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_WHITESPACE") => 12,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_OTHER_NEUTRALS") => 13,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_LEFT_TO_RIGHT_EMBEDDING") => 14,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_LEFT_TO_RIGHT_OVERRIDE") => 15,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_RIGHT_TO_LEFT_EMBEDDING") => 16,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_RIGHT_TO_LEFT_OVERRIDE") => 17,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_POP_DIRECTIONAL_FORMAT") => 18,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_LEFT_TO_RIGHT_ISOLATE") => 19,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_RIGHT_TO_LEFT_ISOLATE") => 20,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_FIRST_STRONG_ISOLATE") => 21,
            (b"Ljava/lang/Character;", b"DIRECTIONALITY_POP_DIRECTIONAL_ISOLATE") => 22,
            _ => return None,
        };
        Some(value)
    }

    /// java.lang.Float/Double static bit helpers: isNaN, isInfinite,
    /// isFinite, float/double bit conversions, compare and hashCode.
    /// Kept out of `invoke_external` so the unoptimized kernel build does not
    /// add these locals to that stack frame.
    #[inline(never)]
    fn invoke_float_bits(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        let float = class_descriptor == b"Ljava/lang/Float;";
        let double = class_descriptor == b"Ljava/lang/Double;";
        if !static_call || (!float && !double) || params.len() != args.len() {
            return None;
        }
        if float {
            let param0 = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if params.len() == 1 && param0 == b"F" {
                let value = f32::from_bits(args[0] as u32);
                if method_name == b"isNaN" {
                    return Some(Ok(u64::from(value.is_nan())));
                }
                if method_name == b"isInfinite" {
                    return Some(Ok(u64::from(value.is_infinite())));
                }
                if method_name == b"isFinite" {
                    return Some(Ok(u64::from(value.is_finite())));
                }
                if method_name == b"floatToIntBits" || method_name == b"hashCode" {
                    let bits = if value.is_nan() {
                        0x7fc0_0000
                    } else {
                        value.to_bits()
                    };
                    return Some(Ok(bits as u64));
                }
                if method_name == b"floatToRawIntBits" {
                    return Some(Ok(value.to_bits() as u64));
                }
                return None;
            }
            if params.len() == 1 && param0 == b"I" && method_name == b"intBitsToFloat" {
                let value = f32::from_bits(args[0] as u32);
                return Some(Ok(value.to_bits() as u64));
            }
            if params.len() == 2 && method_name == b"compare" && param0 == b"F" {
                let param1 = match dex::type_descriptor(self.data, params[1]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                if param1 != b"F" {
                    return None;
                }
                let left = f32::from_bits(args[0] as u32);
                let right = f32::from_bits(args[1] as u32);
                let order = java_compare_f32(left, right);
                return Some(Ok(order as u32 as u64));
            }
            return None;
        }
        let param0 = match dex::type_descriptor(self.data, params[0]) {
            Ok(value) => value,
            Err(_) => return Some(Err(DalvikError::BadDex)),
        };
        if params.len() == 1 && param0 == b"D" {
            let value = f64::from_bits(args[0]);
            if method_name == b"isNaN" {
                return Some(Ok(u64::from(value.is_nan())));
            }
            if method_name == b"isInfinite" {
                return Some(Ok(u64::from(value.is_infinite())));
            }
            if method_name == b"isFinite" {
                return Some(Ok(u64::from(value.is_finite())));
            }
            if method_name == b"doubleToLongBits" {
                let bits = if value.is_nan() {
                    0x7ff8_0000_0000_0000
                } else {
                    value.to_bits()
                };
                return Some(Ok(bits));
            }
            if method_name == b"doubleToRawLongBits" {
                return Some(Ok(value.to_bits()));
            }
            if method_name == b"hashCode" {
                let bits = if value.is_nan() {
                    0x7ff8_0000_0000_0000
                } else {
                    value.to_bits()
                };
                let hash = ((bits ^ (bits >> 32)) as u32) as u64;
                return Some(Ok(hash));
            }
            return None;
        }
        if params.len() == 1 && param0 == b"J" && method_name == b"longBitsToDouble" {
            let value = f64::from_bits(args[0]);
            return Some(Ok(value.to_bits()));
        }
        if params.len() == 2 && method_name == b"compare" && param0 == b"D" {
            let param1 = match dex::type_descriptor(self.data, params[1]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param1 != b"D" {
                return None;
            }
            let left = f64::from_bits(args[0]);
            let right = f64::from_bits(args[1]);
            let order = java_compare_f64(left, right);
            return Some(Ok(order as u32 as u64));
        }
        None
    }

    /// java.lang.Integer/Long static bit and arithmetic helpers: compare,
    /// sum, signum, bitCount, numberOfLeadingZeros, numberOfTrailingZeros,
    /// highestOneBit and lowestOneBit. Kept out of `invoke_external` so the
    /// unoptimized kernel build does not add these locals to that stack frame.
    #[inline(never)]
    fn invoke_boxed_bits(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        let integer = class_descriptor == b"Ljava/lang/Integer;";
        let long = class_descriptor == b"Ljava/lang/Long;";
        if !static_call || (!integer && !long) || params.is_empty() {
            return None;
        }
        let expected: &[u8] = if integer { b"I" } else { b"J" };
        let param0 = match dex::type_descriptor(self.data, params[0]) {
            Ok(value) => value,
            Err(_) => return Some(Err(DalvikError::BadDex)),
        };
        if param0 != expected {
            return None;
        }
        let one_arg = params.len() == 1 && args.len() == 1;
        let two_args = params.len() == 2 && args.len() == 2;
        if one_arg {
            if integer {
                let value = args[0] as u32 as i32;
                let result = match method_name {
                    b"signum" => if value > 0 { 1 } else if value < 0 { -1 } else { 0 },
                    b"bitCount" => value.count_ones() as i32,
                    b"numberOfLeadingZeros" => value.leading_zeros() as i32,
                    b"numberOfTrailingZeros" => value.trailing_zeros() as i32,
                    b"highestOneBit" => {
                        let bits = value as u32;
                        if bits == 0 { 0 } else { (1u32 << (31 - bits.leading_zeros())) as i32 }
                    }
                    b"lowestOneBit" => {
                        let bits = value as u32;
                        (bits & bits.wrapping_neg()) as i32
                    }
                    b"reverse" => (value as u32).reverse_bits() as i32,
                    b"reverseBytes" => (value as u32).swap_bytes() as i32,
                    _ => return None,
                };
                return Some(Ok(result as u32 as u64));
            }
            let value = args[0] as i64;
            let result = match method_name {
                b"signum" => (if value > 0 { 1 } else if value < 0 { -1 } else { 0 }) as u32 as u64,
                b"bitCount" => (value.count_ones() as i32) as u32 as u64,
                b"numberOfLeadingZeros" => (value.leading_zeros() as i32) as u32 as u64,
                b"numberOfTrailingZeros" => (value.trailing_zeros() as i32) as u32 as u64,
                b"highestOneBit" => {
                    let bits = value as u64;
                    let out = if bits == 0 {
                        0u64
                    } else {
                        1u64 << (63 - bits.leading_zeros())
                    };
                    out
                }
                b"lowestOneBit" => {
                    let bits = value as u64;
                    bits & bits.wrapping_neg()
                }
                b"reverse" => (value as u64).reverse_bits(),
                b"reverseBytes" => (value as u64).swap_bytes(),
                _ => return None,
            };
            return Some(Ok(result));
        }
        if !two_args {
            return None;
        }
        let param1 = match dex::type_descriptor(self.data, params[1]) {
            Ok(value) => value,
            Err(_) => return Some(Err(DalvikError::BadDex)),
        };
        if long && param1 == b"I" {
            if method_name != b"rotateLeft" && method_name != b"rotateRight" {
                return None;
            }
            let bits = args[0] as u64;
            let distance = ((args[1] as u32 as i32) & 63) as u32;
            let out = if method_name == b"rotateLeft" {
                bits.rotate_left(distance)
            } else {
                bits.rotate_right(distance)
            };
            return Some(Ok(out));
        }
        if param1 != expected {
            return None;
        }
        if integer {
            let a = args[0] as u32 as i32;
            let b = args[1] as u32 as i32;
            let result = match method_name {
                b"compare" => if a < b { -1 } else if a > b { 1 } else { 0 },
                b"sum" => a.wrapping_add(b),
                b"rotateLeft" => (a as u32).rotate_left((b as u32) & 31) as i32,
                b"rotateRight" => (a as u32).rotate_right((b as u32) & 31) as i32,
                _ => return None,
            };
            return Some(Ok(result as u32 as u64));
        }
        let a = args[0] as i64;
        let b = args[1] as i64;
        let result = match method_name {
            b"compare" => (if a < b { -1 } else if a > b { 1 } else { 0 }) as u32 as u64,
            b"sum" => a.wrapping_add(b) as u64,
            _ => return None,
        };
        Some(Ok(result))
    }

    /// java.lang.Integer/Long text helpers: valueOf(String[, int]), decode,
    /// parseUnsignedInt/parseUnsignedLong, toUnsignedString and
    /// Integer.toUnsignedLong. Kept out of `invoke_external` so the
    /// unoptimized kernel build does not add these locals to that stack frame.
    #[inline(never)]
    fn invoke_boxed_text(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        let integer = class_descriptor == b"Ljava/lang/Integer;";
        let long = class_descriptor == b"Ljava/lang/Long;";
        if !static_call || (!integer && !long) || params.len() != args.len() {
            return None;
        }
        let expected: &[u8] = if integer { b"I" } else { b"J" };
        if method_name == b"valueOf" && (params.len() == 1 || params.len() == 2) {
            let param0 = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param0 != b"Ljava/lang/String;" {
                return None;
            }
            let radix = if params.len() == 2 {
                let param1 = match dex::type_descriptor(self.data, params[1]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                if param1 != b"I" {
                    return None;
                }
                let given = args[1] as u32 as i32;
                if !(2..=36).contains(&given) {
                    return Some(Err(DalvikError::NumberFormat));
                }
                given as u32
            } else {
                10
            };
            let bytes = match self.string_bytes(args[0]) {
                Some(value) => value,
                None => return Some(Err(DalvikError::BadArguments)),
            };
            let text = match core::str::from_utf8(bytes) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::NumberFormat)),
            };
            if integer {
                let value = match i32::from_str_radix(text, radix) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::NumberFormat)),
                };
                let handle = self.allocate_boxed(b"Ljava/lang/Integer;", value as u32 as u64);
                return Some(Ok(handle));
            }
            let value = match i64::from_str_radix(text, radix) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::NumberFormat)),
            };
            let handle = self.allocate_boxed(b"Ljava/lang/Long;", value as u64);
            return Some(Ok(handle));
        }
        if method_name == b"decode" && params.len() == 1 {
            let param0 = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param0 != b"Ljava/lang/String;" {
                return None;
            }
            let bytes = match self.string_bytes(args[0]) {
                Some(value) => value,
                None => return Some(Err(DalvikError::BadArguments)),
            };
            let text = match core::str::from_utf8(bytes) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::NumberFormat)),
            };
            let value = match decode_text(text, long) {
                Some(value) => value,
                None => return Some(Err(DalvikError::NumberFormat)),
            };
            let handle = if integer {
                self.allocate_boxed(b"Ljava/lang/Integer;", value as u32 as u64)
            } else {
                self.allocate_boxed(b"Ljava/lang/Long;", value)
            };
            return Some(Ok(handle));
        }
        if (integer && method_name == b"parseUnsignedInt")
            || (long && method_name == b"parseUnsignedLong")
        {
            if params.len() != 1 && params.len() != 2 {
                return None;
            }
            let param0 = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param0 != b"Ljava/lang/String;" {
                return None;
            }
            let radix = if params.len() == 2 {
                let param1 = match dex::type_descriptor(self.data, params[1]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                if param1 != b"I" {
                    return None;
                }
                let given = args[1] as u32 as i32;
                if !(2..=36).contains(&given) {
                    return Some(Err(DalvikError::NumberFormat));
                }
                given as u32
            } else {
                10
            };
            let bytes = match self.string_bytes(args[0]) {
                Some(value) => value,
                None => return Some(Err(DalvikError::BadArguments)),
            };
            let text = match core::str::from_utf8(bytes) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::NumberFormat)),
            };
            if integer {
                let value = match u32::from_str_radix(text, radix) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::NumberFormat)),
                };
                return Some(Ok(value as u64));
            }
            let value = match u64::from_str_radix(text, radix) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::NumberFormat)),
            };
            return Some(Ok(value));
        }
        if method_name == b"toUnsignedString" && (params.len() == 1 || params.len() == 2) {
            let param0 = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param0 != expected {
                return None;
            }
            let radix = if params.len() == 2 {
                let param1 = match dex::type_descriptor(self.data, params[1]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                if param1 != b"I" {
                    return None;
                }
                let given = args[1] as u32 as i32;
                if (2..=36).contains(&given) {
                    given as u32
                } else {
                    10
                }
            } else {
                10
            };
            let mut text = Vec::new();
            if integer {
                append_u32_radix(&mut text, args[0] as u32, radix);
            } else {
                append_u64_radix(&mut text, args[0], radix);
            }
            return Some(Ok(self.allocate_owned_string(text)));
        }
        if integer && method_name == b"toUnsignedLong" && params.len() == 1 {
            let param0 = match dex::type_descriptor(self.data, params[0]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param0 != b"I" {
                return None;
            }
            return Some(Ok(args[0] as u32 as u64));
        }
        None
    }

    /// java.lang.Math integer/long helpers: abs, min, max, floorDiv and
    /// floorMod. Kept out of `invoke_external` so the unoptimized kernel build
    /// does not add these locals to that already-large stack frame.
    #[inline(never)]
    fn invoke_math(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        if !static_call || class_descriptor != b"Ljava/lang/Math;" {
            return None;
        }
        if params.is_empty() {
            return None;
        }
        let param0 = match dex::type_descriptor(self.data, params[0]) {
            Ok(value) => value,
            Err(_) => return Some(Err(DalvikError::BadDex)),
        };
        if method_name == b"abs" && params.len() == 1 && args.len() == 1 {
            if param0 == b"I" {
                let value = args[0] as u32 as i32;
                return Some(Ok(value.wrapping_abs() as u32 as u64));
            }
            if param0 == b"J" {
                let value = args[0] as i64;
                return Some(Ok(value.wrapping_abs() as u64));
            }
            if param0 == b"F" {
                return Some(Ok(((args[0] as u32) & 0x7fff_ffff) as u64));
            }
            if param0 == b"D" {
                return Some(Ok(args[0] & 0x7fff_ffff_ffff_ffff));
            }
            return None;
        }
        if method_name == b"signum" && params.len() == 1 && args.len() == 1 {
            if param0 == b"F" {
                let value = java_signum_f32(f32::from_bits(args[0] as u32));
                return Some(Ok(value.to_bits() as u64));
            }
            if param0 == b"D" {
                let value = java_signum_f64(f64::from_bits(args[0]));
                return Some(Ok(value.to_bits()));
            }
            return None;
        }
        if method_name == b"sqrt" && params.len() == 1 && args.len() == 1 {
            if param0 == b"F" {
                let value = java_sqrt_f32(f32::from_bits(args[0] as u32));
                return Some(Ok(value.to_bits() as u64));
            }
            if param0 == b"D" {
                let value = java_sqrt_f64(f64::from_bits(args[0]));
                return Some(Ok(value.to_bits()));
            }
            return None;
        }
        if (method_name == b"floor" || method_name == b"ceil")
            && params.len() == 1
            && args.len() == 1
        {
            let floor = method_name == b"floor";
            if param0 == b"F" {
                let value = f32::from_bits(args[0] as u32) as f64;
                let out = if floor {
                    java_floor_f64(value)
                } else {
                    java_ceil_f64(value)
                };
                return Some(Ok((out as f32).to_bits() as u64));
            }
            if param0 == b"D" {
                let value = f64::from_bits(args[0]);
                let out = if floor {
                    java_floor_f64(value)
                } else {
                    java_ceil_f64(value)
                };
                return Some(Ok(out.to_bits()));
            }
            return None;
        }
        if method_name == b"round" && params.len() == 1 && args.len() == 1 {
            if param0 == b"F" {
                let out = java_round_f32(f32::from_bits(args[0] as u32));
                return Some(Ok(out as u32 as u64));
            }
            if param0 == b"D" {
                let out = java_round_f64(f64::from_bits(args[0]));
                return Some(Ok(out as u64));
            }
            return None;
        }
        if params.len() != 2 || args.len() != 2 {
            return None;
        }
        let param1 = match dex::type_descriptor(self.data, params[1]) {
            Ok(value) => value,
            Err(_) => return Some(Err(DalvikError::BadDex)),
        };
        if param0 == b"I" && param1 == b"I" {
            let a = args[0] as u32 as i32;
            let b = args[1] as u32 as i32;
            let result = match method_name {
                b"min" => (if a < b { a } else { b }) as u32 as u64,
                b"max" => (if a > b { a } else { b }) as u32 as u64,
                b"floorDiv" => {
                    if b == 0 {
                        return Some(Err(DalvikError::DivideByZero));
                    }
                    let q = a.wrapping_div(b);
                    let floor = if (a ^ b) < 0 && q.wrapping_mul(b) != a {
                        q.wrapping_sub(1)
                    } else {
                        q
                    };
                    floor as u32 as u64
                }
                b"floorMod" => {
                    if b == 0 {
                        return Some(Err(DalvikError::DivideByZero));
                    }
                    let r = a.wrapping_rem(b);
                    let floor = if r != 0 && (a ^ b) < 0 {
                        r.wrapping_add(b)
                    } else {
                        r
                    };
                    floor as u32 as u64
                }
                _ => return None,
            };
            return Some(Ok(result));
        }
        if param0 == b"F" && param1 == b"F" {
            let a = f32::from_bits(args[0] as u32);
            let b = f32::from_bits(args[1] as u32);
            let result = match method_name {
                b"min" => java_min_f32(a, b).to_bits() as u64,
                b"max" => java_max_f32(a, b).to_bits() as u64,
                b"copySign" => {
                    let magnitude = args[0] as u32;
                    let sign = args[1] as u32;
                    ((magnitude & 0x7fff_ffff) | (sign & 0x8000_0000)) as u64
                }
                _ => return None,
            };
            return Some(Ok(result));
        }
        if param0 == b"D" && param1 == b"D" {
            let a = f64::from_bits(args[0]);
            let b = f64::from_bits(args[1]);
            let result = match method_name {
                b"min" => java_min_f64(a, b).to_bits(),
                b"max" => java_max_f64(a, b).to_bits(),
                b"copySign" => {
                    (args[0] & 0x7fff_ffff_ffff_ffff) | (args[1] & 0x8000_0000_0000_0000)
                }
                _ => return None,
            };
            return Some(Ok(result));
        }
        if param0 == b"J" && param1 == b"J" {
            let a = args[0] as i64;
            let b = args[1] as i64;
            let result = match method_name {
                b"min" => (if a < b { a } else { b }) as u64,
                b"max" => (if a > b { a } else { b }) as u64,
                b"floorDiv" => {
                    if b == 0 {
                        return Some(Err(DalvikError::DivideByZero));
                    }
                    let q = a.wrapping_div(b);
                    let floor = if (a ^ b) < 0 && q.wrapping_mul(b) != a {
                        q.wrapping_sub(1)
                    } else {
                        q
                    };
                    floor as u64
                }
                b"floorMod" => {
                    if b == 0 {
                        return Some(Err(DalvikError::DivideByZero));
                    }
                    let r = a.wrapping_rem(b);
                    let floor = if r != 0 && (a ^ b) < 0 {
                        r.wrapping_add(b)
                    } else {
                        r
                    };
                    floor as u64
                }
                _ => return None,
            };
            return Some(Ok(result));
        }
        None
    }

    /// java.lang.Math double transcendental helpers backed by pure software
    /// arithmetic in `math_soft`. Kept out of `invoke_external` so the
    /// unoptimized kernel build does not add these locals to that frame.
    #[inline(never)]
    fn invoke_math_soft(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        if !static_call || class_descriptor != b"Ljava/lang/Math;" || params.len() != args.len()
        {
            return None;
        }
        if params.is_empty() {
            return None;
        }
        let param0 = match dex::type_descriptor(self.data, params[0]) {
            Ok(value) => value,
            Err(_) => return Some(Err(DalvikError::BadDex)),
        };
        if params.len() == 1 && param0 == b"D" {
            let x = f64::from_bits(args[0]);
            let result = match method_name {
                b"exp" => math_soft::exp(x),
                b"log" => math_soft::log(x),
                b"log10" => math_soft::log10(x),
                b"sin" => math_soft::sin(x),
                b"cos" => math_soft::cos(x),
                b"tan" => math_soft::tan(x),
                b"asin" => math_soft::asin(x),
                b"acos" => math_soft::acos(x),
                b"atan" => math_soft::atan(x),
                b"sinh" => math_soft::sinh(x),
                b"cosh" => math_soft::cosh(x),
                b"tanh" => math_soft::tanh(x),
                b"expm1" => math_soft::expm1(x),
                b"log1p" => math_soft::log1p(x),
                b"cbrt" => math_soft::cbrt(x),
                b"toRadians" => math_soft::to_radians(x),
                b"toDegrees" => math_soft::to_degrees(x),
                _ => return None,
            };
            return Some(Ok(result.to_bits()));
        }
        if params.len() == 2 && param0 == b"D" {
            let param1 = match dex::type_descriptor(self.data, params[1]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if param1 != b"D" {
                return None;
            }
            let x = f64::from_bits(args[0]);
            let y = f64::from_bits(args[1]);
            let result = match method_name {
                b"pow" => math_soft::pow(x, y),
                b"atan2" => math_soft::atan2(x, y),
                b"hypot" => math_soft::hypot(x, y),
                _ => return None,
            };
            return Some(Ok(result.to_bits()));
        }
        None
    }

    /// Edge `java.lang.Math` helpers: `ulp`, `nextUp`, `nextDown`, `nextAfter`
    /// and `IEEEremainder` for float and double through pure bit and software
    /// arithmetic. Kept out of `invoke_external` to bound its stack frame.
    #[inline(never)]
    fn invoke_math_edge(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        if !static_call
            || class_descriptor != b"Ljava/lang/Math;"
            || params.is_empty()
            || params.len() != args.len()
        {
            return None;
        }
        let param0 = match dex::type_descriptor(self.data, params[0]) {
            Ok(value) => value,
            Err(_) => return Some(Err(DalvikError::BadDex)),
        };
        if params.len() == 1 && (method_name == b"ulp" || method_name == b"nextUp" || method_name == b"nextDown") {
            if param0 == b"D" {
                let x = f64::from_bits(args[0]);
                let result = match method_name {
                    b"ulp" => math_soft::ulp_double(x),
                    b"nextUp" => math_soft::next_up_double(x),
                    _ => math_soft::next_down_double(x),
                };
                return Some(Ok(result.to_bits()));
            }
            if param0 == b"F" {
                let x = f32::from_bits(args[0] as u32);
                let result = match method_name {
                    b"ulp" => math_soft::ulp_float(x),
                    b"nextUp" => math_soft::next_up_float(x),
                    _ => math_soft::next_down_float(x),
                };
                return Some(Ok(result.to_bits() as u64));
            }
            return None;
        }
        if params.len() == 2 {
            let param1 = match dex::type_descriptor(self.data, params[1]) {
                Ok(value) => value,
                Err(_) => return Some(Err(DalvikError::BadDex)),
            };
            if method_name == b"IEEEremainder" && param0 == b"D" && param1 == b"D" {
                let result = math_soft::ieee_remainder(
                    f64::from_bits(args[0]),
                    f64::from_bits(args[1]),
                );
                return Some(Ok(result.to_bits()));
            }
            if method_name == b"nextAfter" && param0 == b"D" && param1 == b"D" {
                let result = math_soft::next_after_double(
                    f64::from_bits(args[0]),
                    f64::from_bits(args[1]),
                );
                return Some(Ok(result.to_bits()));
            }
            if method_name == b"nextAfter" && param0 == b"F" && param1 == b"D" {
                let result = math_soft::next_after_float(
                    f32::from_bits(args[0] as u32),
                    f64::from_bits(args[1]),
                );
                return Some(Ok(result.to_bits() as u64));
            }
        }
        None
    }

    /// The kernel's small native method bridge. Only methods whose effect the
    /// kernel can really perform are served; everything else is refused.
    /// Synthetic `java.util.Locale`: `forLanguageTag`, `getDefault`, the
    /// `(String)` and `(String, String)` constructors, `getLanguage`,
    /// `getCountry`, `toString`, `toLanguageTag` and `equals`. Kept out of
    /// `invoke_external` so the unoptimized kernel build does not add more
    /// locals to that stack frame.
    #[inline(never)]
    fn invoke_locale(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        receiver: Option<u64>,
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        if class_descriptor != b"Ljava/util/Locale;" {
            return None;
        }
        if static_call {
            if method_name == b"getDefault" && params.is_empty() && args.is_empty() {
                return Some(Ok(self.allocate_locale(b"en-US".to_vec())));
            }
            if method_name == b"forLanguageTag" && params.len() == 1 && args.len() == 1 {
                let param = match dex::type_descriptor(self.data, params[0]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                if param != b"Ljava/lang/String;" {
                    return None;
                }
                if args[0] == 0 {
                    return Some(Err(DalvikError::NullReference));
                }
                let raw = match self.string_bytes(args[0]) {
                    Some(bytes) => bytes.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                return Some(Ok(self.allocate_locale(parse_language_tag(&raw))));
            }
            return None;
        }
        let handle = match receiver {
            Some(value) => value,
            None => return Some(Err(DalvikError::BadArguments)),
        };
        let tag = match self.object(handle) {
            Ok(object) => match &object.locale_tag {
                Some(tag) => tag.clone(),
                None => return Some(Err(DalvikError::BadArguments)),
            },
            Err(error) => return Some(Err(error)),
        };
        match (method_name, params.len(), args.len()) {
            (b"<init>", 1, 1) | (b"<init>", 2, 2) => {
                for param in params {
                    let descriptor = match dex::type_descriptor(self.data, *param) {
                        Ok(value) => value,
                        Err(_) => return Some(Err(DalvikError::BadDex)),
                    };
                    if descriptor != b"Ljava/lang/String;" {
                        return None;
                    }
                }
                if args.iter().any(|value| *value == 0) {
                    return Some(Err(DalvikError::NullReference));
                }
                let language = match self.string_bytes(args[0]) {
                    Some(bytes) => bytes.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                let country = if args.len() == 2 {
                    match self.string_bytes(args[1]) {
                        Some(bytes) => bytes.to_vec(),
                        None => return Some(Err(DalvikError::BadArguments)),
                    }
                } else {
                    Vec::new()
                };
                let normalized = normalize_locale_tag(&language, &country);
                if let Ok(object) = self.object_mut(handle) {
                    object.locale_tag = Some(normalized);
                    return Some(Ok(0));
                }
                return Some(Err(DalvikError::BadArguments));
            }
            (b"getLanguage", 0, 0) => {
                return Some(Ok(self.allocate_owned_string(locale_language(&tag))));
            }
            (b"getCountry", 0, 0) => {
                let country = tag
                    .iter()
                    .position(|byte| *byte == b'-')
                    .map(|at| tag[at + 1..].to_vec())
                    .unwrap_or_default();
                return Some(Ok(self.allocate_owned_string(country)));
            }
            (b"toString", 0, 0) => {
                let mut text = tag.clone();
                for byte in text.iter_mut() {
                    if *byte == b'-' {
                        *byte = b'_';
                    }
                }
                return Some(Ok(self.allocate_owned_string(text)));
            }
            (b"toLanguageTag", 0, 0) => {
                return Some(Ok(self.allocate_owned_string(tag.clone())));
            }
            (b"equals", 1, 1) => {
                if args[0] == 0 {
                    return Some(Ok(0));
                }
                let other = match self.object(args[0]) {
                    Ok(object) => object.locale_tag.as_ref().map(|value| value == &tag),
                    Err(_) => return Some(Ok(0)),
                };
                return Some(Ok(u64::from(other.unwrap_or(false))));
            }
            _ => {}
        }
        None
    }

    /// Synthetic `java.nio.charset.Charset`: `forName`, `isSupported`,
    /// `defaultCharset` (UTF-8), `name`, `toString` and `equals`. Canonical
    /// names cover UTF-8, US-ASCII, ISO-8859-1, UTF-16, UTF-16BE and UTF-16LE.
    #[inline(never)]
    fn invoke_charset(
        &mut self,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        args: &[u64],
        receiver: Option<u64>,
        static_call: bool,
    ) -> Option<Result<u64, DalvikError>> {
        if class_descriptor != b"Ljava/nio/charset/Charset;" {
            return None;
        }
        if static_call {
            if method_name == b"defaultCharset" && params.is_empty() && args.is_empty() {
                return Some(Ok(self.allocate_charset(b"UTF-8".to_vec())));
            }
            if (method_name == b"forName" || method_name == b"isSupported")
                && params.len() == 1
                && args.len() == 1
            {
                let param = match dex::type_descriptor(self.data, params[0]) {
                    Ok(value) => value,
                    Err(_) => return Some(Err(DalvikError::BadDex)),
                };
                if param != b"Ljava/lang/String;" {
                    return None;
                }
                if args[0] == 0 {
                    return Some(Err(DalvikError::NullReference));
                }
                let raw = match self.string_bytes(args[0]) {
                    Some(bytes) => bytes.to_vec(),
                    None => return Some(Err(DalvikError::BadArguments)),
                };
                if !charset_name_valid(&raw) {
                    return Some(Err(DalvikError::IllegalCharsetName));
                }
                let parsed = parse_charset_name(&raw);
                if method_name == b"isSupported" {
                    return Some(Ok(u64::from(parsed.is_some())));
                }
                let kind = match parsed {
                    Some(kind) => kind,
                    None => return Some(Err(DalvikError::UnsupportedCharset)),
                };
                return Some(Ok(self.allocate_charset(charset_canonical_name(kind).to_vec())));
            }
            return None;
        }
        let handle = match receiver {
            Some(value) => value,
            None => return Some(Err(DalvikError::BadArguments)),
        };
        let name = match self.object(handle) {
            Ok(object) => match &object.charset_name {
                Some(name) => name.clone(),
                None => return Some(Err(DalvikError::BadArguments)),
            },
            Err(error) => return Some(Err(error)),
        };
        match (method_name, params.len(), args.len()) {
            (b"name", 0, 0) | (b"toString", 0, 0) => {
                return Some(Ok(self.allocate_owned_string(name)));
            }
            (b"equals", 1, 1) => {
                if args[0] == 0 {
                    return Some(Ok(0));
                }
                let same = match self.object(args[0]) {
                    Ok(object) => object.charset_name.as_ref().map(|value| value == &name),
                    Err(_) => return Some(Ok(0)),
                };
                return Some(Ok(u64::from(same.unwrap_or(false))));
            }
            _ => {}
        }
        None
    }

    #[allow(clippy::too_many_arguments)]
    fn invoke_external(
        &mut self,
        method_idx: u32,
        class_descriptor: &[u8],
        method_name: &[u8],
        params: &[u32],
        receiver: Option<u64>,
        args: &[u64],
        static_call: bool,
        depth: u32,
    ) -> Result<u64, DalvikError> {
        if let Some(result) = self.invoke_string_bytes(
            class_descriptor,
            method_name,
            params,
            args,
            receiver,
            static_call,
        ) {
            return result;
        }
        if let Some(result) = self.invoke_string_region(
            class_descriptor,
            method_name,
            params,
            args,
            receiver,
            static_call,
        ) {
            return result;
        }
        if let Some(result) = self.invoke_string_format(
            class_descriptor,
            method_name,
            params,
            args,
            receiver,
            static_call,
        ) {
            return result;
        }
        if let Some(result) = self.invoke_string_regex(
            class_descriptor,
            method_name,
            params,
            args,
            receiver,
            static_call,
        ) {
            return result;
        }
        if let Some(result) = self.invoke_collections(
            class_descriptor,
            method_name,
            params,
            receiver,
            args,
            depth,
        ) {
            return result;
        }
        if let Some(result) = self.invoke_locale(
            class_descriptor,
            method_name,
            params,
            args,
            receiver,
            static_call,
        ) {
            return result;
        }
        if let Some(result) = self.invoke_charset(
            class_descriptor,
            method_name,
            params,
            args,
            receiver,
            static_call,
        ) {
            return result;
        }
        if let Some(result) = self.invoke_character(
            class_descriptor,
            method_name,
            params,
            args,
            receiver,
            static_call,
        ) {
            return result;
        }
        if let Some(result) = self.invoke_boxed_wrappers(
            class_descriptor,
            method_name,
            params,
            args,
            receiver,
            static_call,
        ) {
            return result;
        }
        if let Some(result) = self.invoke_boxed_float(
            class_descriptor,
            method_name,
            params,
            args,
            receiver,
            static_call,
        ) {
            return result;
        }
        if let Some(result) = self.invoke_boxed_bits(
            class_descriptor,
            method_name,
            params,
            args,
            static_call,
        ) {
            return result;
        }
        if let Some(result) = self.invoke_boxed_text(
            class_descriptor,
            method_name,
            params,
            args,
            static_call,
        ) {
            return result;
        }
        if let Some(result) =
            self.invoke_float_bits(class_descriptor, method_name, params, args, static_call)
        {
            return result;
        }
        if let Some(result) =
            self.invoke_math_exact(class_descriptor, method_name, params, args, static_call)
        {
            return result;
        }
        if let Some(result) =
            self.invoke_math(class_descriptor, method_name, params, args, static_call)
        {
            return result;
        }
        if let Some(result) =
            self.invoke_math_soft(class_descriptor, method_name, params, args, static_call)
        {
            return result;
        }
        if let Some(result) =
            self.invoke_math_edge(class_descriptor, method_name, params, args, static_call)
        {
            return result;
        }
        // java.lang.System.arraycopy copies real array slots with Java's
        // null, bounds, overlap and element-type rules.
        if static_call
            && class_descriptor == b"Ljava/lang/System;"
            && method_name == b"arraycopy"
            && params.len() == 5
            && args.len() == 5
        {
            let descriptors = [
                b"Ljava/lang/Object;".as_slice(),
                b"I",
                b"Ljava/lang/Object;",
                b"I",
                b"I",
            ];
            for (index, param) in params.iter().enumerate() {
                let descriptor = dex::type_descriptor(self.data, *param)
                    .map_err(|_| DalvikError::BadDex)?;
                if descriptor != descriptors[index] {
                    return Err(DalvikError::ExternalCall(method_idx));
                }
            }
            if args[0] == 0 || args[2] == 0 {
                return Err(DalvikError::NullReference);
            }
            let src_pos = args[1] as u32 as i32;
            let dst_pos = args[3] as u32 as i32;
            let length = args[4] as u32 as i32;
            if src_pos < 0 || dst_pos < 0 || length < 0 {
                return Err(DalvikError::ArrayIndexOutOfBounds);
            }
            let (values, src_is_ref) = {
                let src = self.object(args[0])?;
                let src_type = src.array_type.ok_or(DalvikError::ArrayStore)?;
                let src_array = src.array.as_ref().ok_or(DalvikError::ArrayStore)?;
                let src_end = (src_pos as usize)
                    .checked_add(length as usize)
                    .ok_or(DalvikError::ArrayIndexOutOfBounds)?;
                if src_end > src_array.len() {
                    return Err(DalvikError::ArrayIndexOutOfBounds);
                }
                let descriptor = dex::type_descriptor(self.data, src_type)
                    .map_err(|_| DalvikError::BadDex)?;
                let element = descriptor.get(1..).ok_or(DalvikError::BadArrayType)?;
                let is_ref = element.starts_with(b"L") || element.starts_with(b"[");
                (src_array[src_pos as usize..src_end].to_vec(), is_ref)
            };
            let dst_object = self.object(args[2])?;
            let dst_type = dst_object.array_type.ok_or(DalvikError::ArrayStore)?;
            let dst_len = dst_object
                .array
                .as_ref()
                .ok_or(DalvikError::ArrayStore)?
                .len();
            let dst_end = (dst_pos as usize)
                .checked_add(length as usize)
                .ok_or(DalvikError::ArrayIndexOutOfBounds)?;
            if dst_end > dst_len {
                return Err(DalvikError::ArrayIndexOutOfBounds);
            }
            let src_desc = dex::type_descriptor(
                self.data,
                self.object(args[0])?.array_type.ok_or(DalvikError::ArrayStore)?,
            )
            .map_err(|_| DalvikError::BadDex)?;
            let dst_desc = dex::type_descriptor(self.data, dst_type)
                .map_err(|_| DalvikError::BadDex)?;
            let src_element = src_desc.get(1..).ok_or(DalvikError::BadArrayType)?;
            let dst_element = dst_desc.get(1..).ok_or(DalvikError::BadArrayType)?;
            let dst_is_ref = dst_element.starts_with(b"L") || dst_element.starts_with(b"[");
            if dst_is_ref {
                if !src_is_ref {
                    return Err(DalvikError::ArrayStore);
                }
                for value in &values {
                    if *value != 0 && !self.value_is_descriptor_instance(*value, dst_element)? {
                        return Err(DalvikError::ArrayStore);
                    }
                }
            } else if src_element != dst_element {
                return Err(DalvikError::ArrayStore);
            }
            let dst_mut = self.object_mut(args[2])?;
            let dst_array = dst_mut.array.as_mut().ok_or(DalvikError::ArrayStore)?;
            dst_array[dst_pos as usize..dst_end].copy_from_slice(&values);
            return Ok(0);
        }
        // java.lang.Object.<init>()V has an empty Java-defined body.
        if class_descriptor == b"Ljava/lang/Object;"
            && method_name == b"<init>"
            && params.is_empty()
        {
            if static_call || args.len() != 0 {
                return Err(DalvikError::BadArguments);
            }
            if receiver.unwrap_or(0) == 0 {
                return Err(DalvikError::NullReference);
            }
            return Ok(0);
        }
        // Landroid/util/Log;->v/d/i/w/e(tag, message[, throwable])I writes the
        // message to the kernel serial log and returns the message byte count.
        if static_call && class_descriptor == b"Landroid/util/Log;" {
            let level = match method_name {
                b"v" => Some("v"),
                b"d" => Some("d"),
                b"i" => Some("i"),
                b"w" => Some("w"),
                b"e" => Some("e"),
                _ => None,
            };
            if let Some(level_name) = level {
                let two_args = params.len() == 2 && args.len() == 2;
                let three_args = params.len() == 3 && args.len() == 3;
                if two_args || three_args {
                    let param0 = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    let param1 = dex::type_descriptor(self.data, params[1])
                        .map_err(|_| DalvikError::BadDex)?;
                    if param0 != b"Ljava/lang/String;" || param1 != b"Ljava/lang/String;" {
                        return Err(DalvikError::ExternalCall(method_idx));
                    }
                    if three_args {
                        let param2 = dex::type_descriptor(self.data, params[2])
                            .map_err(|_| DalvikError::BadDex)?;
                        if param2 != b"Ljava/lang/Throwable;" {
                            return Err(DalvikError::ExternalCall(method_idx));
                        }
                    }
                    let tag = self
                        .string_bytes(args[0])
                        .ok_or(DalvikError::BadArguments)?;
                    let message = self
                        .string_bytes(args[1])
                        .ok_or(DalvikError::BadArguments)?;
                    let tag_text = core::str::from_utf8(tag).unwrap_or("<non-utf8>");
                    let message_text = core::str::from_utf8(message).unwrap_or("<non-utf8>");
                    let byte_count = message.len() as u64;
                    if three_args && args[2] != 0 {
                        let object = self.object(args[2])?;
                        let descriptor = if object.class_def != NO_TYPE {
                            dex::class_descriptor(self.data, object.class_def)
                                .map_err(|_| DalvikError::BadDex)?
                        } else if let Some(descriptor) = object.exception_descriptor {
                            descriptor
                        } else if let Some(descriptor) = object.external_class {
                            descriptor
                        } else {
                            b"Ljava/lang/Object;".as_slice()
                        };
                        let mut type_name = Vec::new();
                        let start = if descriptor.starts_with(b"L") { 1 } else { 0 };
                        let end = if descriptor.ends_with(b";") {
                            descriptor.len() - 1
                        } else {
                            descriptor.len()
                        };
                        for byte in descriptor[start..end].iter() {
                            if *byte == b'/' {
                                type_name.push(b'.');
                            } else {
                                type_name.push(*byte);
                            }
                        }
                        let type_text = core::str::from_utf8(&type_name).unwrap_or("<non-utf8>");
                        crate::serial_println!(
                            "  android.util.Log.{}: {}: {} [throwable {}]",
                            level_name,
                            tag_text,
                            message_text,
                            type_text
                        );
                    } else {
                        crate::serial_println!(
                            "  android.util.Log.{}: {}: {}",
                            level_name,
                            tag_text,
                            message_text
                        );
                    }
                    return Ok(byte_count);
                }
            }
        }
        // Ljava/lang/String;->length()I answers the UTF-16 code-unit count. In
        // MUTF-8 each code unit is one non-continuation byte.
        if !static_call
            && class_descriptor == b"Ljava/lang/String;"
            && method_name == b"length"
            && params.is_empty()
            && args.is_empty()
        {
            let handle = receiver.ok_or(DalvikError::BadArguments)?;
            let bytes = self
                .string_bytes(handle)
                .ok_or(DalvikError::BadArguments)?;
            let units = bytes
                .iter()
                .filter(|byte| (**byte & 0xC0) != 0x80)
                .count();
            return Ok(units as u64);
        }
        // java.lang.Integer parseInt/toString read and build real text.
        if static_call && class_descriptor == b"Ljava/lang/Integer;" {
            if let Some(result) = self.invoke_integer_radix(method_name, params, args) {
                return result;
            }
            if method_name == b"parseInt" && params.len() == 1 && args.len() == 1 {
                let param = dex::type_descriptor(self.data, params[0])
                    .map_err(|_| DalvikError::BadDex)?;
                if param == b"Ljava/lang/String;" {
                    let bytes = self
                        .string_bytes(args[0])
                        .ok_or(DalvikError::BadArguments)?;
                    let text = core::str::from_utf8(bytes)
                        .map_err(|_| DalvikError::NumberFormat)?;
                    let value = text
                        .parse::<i32>()
                        .map_err(|_| DalvikError::NumberFormat)?;
                    return Ok(value as u32 as u64);
                }
            }
            if method_name == b"toString" && params.len() == 1 && args.len() == 1 {
                let param = dex::type_descriptor(self.data, params[0])
                    .map_err(|_| DalvikError::BadDex)?;
                if param == b"I" {
                    let mut decimal = Vec::new();
                    append_i32_decimal(&mut decimal, args[0] as u32 as i32);
                    return Ok(self.allocate_owned_string(decimal));
                }
            }
        }
        // java.lang.Long parseLong/toString read and build real 64-bit text.
        if static_call && class_descriptor == b"Ljava/lang/Long;" {
            if let Some(result) = self.invoke_long_radix(method_name, params, args) {
                return result;
            }
            if method_name == b"parseLong" && params.len() == 1 && args.len() == 1 {
                let param = dex::type_descriptor(self.data, params[0])
                    .map_err(|_| DalvikError::BadDex)?;
                if param == b"Ljava/lang/String;" {
                    let bytes = self
                        .string_bytes(args[0])
                        .ok_or(DalvikError::BadArguments)?;
                    let text = core::str::from_utf8(bytes)
                        .map_err(|_| DalvikError::NumberFormat)?;
                    let value = text
                        .parse::<i64>()
                        .map_err(|_| DalvikError::NumberFormat)?;
                    return Ok(value as u64);
                }
            }
            if method_name == b"toString" && params.len() == 1 && args.len() == 1 {
                let param = dex::type_descriptor(self.data, params[0])
                    .map_err(|_| DalvikError::BadDex)?;
                if param == b"J" {
                    let mut decimal = Vec::new();
                    append_i64_decimal(&mut decimal, args[0] as i64);
                    return Ok(self.allocate_owned_string(decimal));
                }
            }
        }
        // java.lang.Boolean parseBoolean/toString read and build real values.
        if static_call && class_descriptor == b"Ljava/lang/Boolean;" {
            if method_name == b"parseBoolean" && params.len() == 1 && args.len() == 1 {
                let param = dex::type_descriptor(self.data, params[0])
                    .map_err(|_| DalvikError::BadDex)?;
                if param == b"Ljava/lang/String;" {
                    if args[0] == 0 {
                        return Ok(0);
                    }
                    let bytes = self
                        .string_bytes(args[0])
                        .ok_or(DalvikError::BadArguments)?;
                    return Ok(u64::from(bytes.eq_ignore_ascii_case(b"true")));
                }
            }
            if method_name == b"toString" && params.len() == 1 && args.len() == 1 {
                let param = dex::type_descriptor(self.data, params[0])
                    .map_err(|_| DalvikError::BadDex)?;
                if param == b"Z" {
                    let text = if args[0] != 0 {
                        b"true".to_vec()
                    } else {
                        b"false".to_vec()
                    };
                    return Ok(self.allocate_owned_string(text));
                }
            }
        }
        // java.lang.String static factories build real runtime strings.
        if static_call && class_descriptor == b"Ljava/lang/String;" {
            if method_name == b"join" && params.len() == 2 && args.len() == 2 {
                let delimiter_type = dex::type_descriptor(self.data, params[0])
                    .map_err(|_| DalvikError::BadDex)?;
                let elements_type = dex::type_descriptor(self.data, params[1])
                    .map_err(|_| DalvikError::BadDex)?;
                if delimiter_type != b"Ljava/lang/CharSequence;" {
                    return Err(DalvikError::ExternalCall(method_idx));
                }
                if args[0] == 0 || args[1] == 0 {
                    return Err(DalvikError::NullReference);
                }
                if elements_type == b"Ljava/lang/Iterable;" {
                    return self.invoke_string_join_iterable(args[0], args[1], depth);
                }
                if elements_type != b"[Ljava/lang/CharSequence;" {
                    return Err(DalvikError::ExternalCall(method_idx));
                }
                let delimiter = match self.char_sequence_units(args[0]) {
                    Some(value) => value,
                    None => return Err(DalvikError::BadArguments),
                };
                let (array_type, elements) = match self.object(args[1]) {
                    Ok(object) => (object.array_type, object.array.clone()),
                    Err(error) => return Err(error),
                };
                let array_type = array_type.ok_or(DalvikError::NotAnArray)?;
                let descriptor = dex::type_descriptor(self.data, array_type)
                    .map_err(|_| DalvikError::BadDex)?;
                if descriptor != b"[Ljava/lang/CharSequence;" {
                    return Err(DalvikError::BadArguments);
                }
                let elements = elements.ok_or(DalvikError::NotAnArray)?;
                let mut units = Vec::new();
                for (index, element) in elements.iter().enumerate() {
                    if index > 0 {
                        units.extend_from_slice(&delimiter);
                    }
                    if *element == 0 {
                        for byte in b"null" {
                            units.push(*byte as u16);
                        }
                    } else {
                        let text = match self.char_sequence_units(*element) {
                            Some(value) => value,
                            None => return Err(DalvikError::BadArguments),
                        };
                        units.extend_from_slice(&text);
                        if units.len() > MAX_STRING_BYTES {
                            return Err(DalvikError::OutOfMemory);
                        }
                    }
                }
                let bytes = mutf8_from_units(&units);
                return Ok(self.allocate_owned_string(bytes));
            }
            if method_name == b"valueOf" && params.len() == 1 && args.len() == 1 {
                let param = dex::type_descriptor(self.data, params[0])
                    .map_err(|_| DalvikError::BadDex)?;
                match param {
                    b"I" => {
                        let mut decimal = Vec::new();
                        append_i32_decimal(&mut decimal, args[0] as u32 as i32);
                        return Ok(self.allocate_owned_string(decimal));
                    }
                    b"J" => {
                        let mut decimal = Vec::new();
                        append_i64_decimal(&mut decimal, args[0] as i64);
                        return Ok(self.allocate_owned_string(decimal));
                    }
                    b"F" => {
                        let text = java_float_text(f32::from_bits(args[0] as u32));
                        return Ok(self.allocate_owned_string(text));
                    }
                    b"D" => {
                        let text = java_double_text(f64::from_bits(args[0]));
                        return Ok(self.allocate_owned_string(text));
                    }
                    b"C" => {
                        let text = mutf8_from_units(&[args[0] as u16]);
                        return Ok(self.allocate_owned_string(text));
                    }
                    b"Z" => {
                        let text = if args[0] as u32 != 0 {
                            b"true".to_vec()
                        } else {
                            b"false".to_vec()
                        };
                        return Ok(self.allocate_owned_string(text));
                    }
                    b"Ljava/lang/Object;" | b"Ljava/lang/String;" => {
                        if args[0] == 0 {
                            return Ok(self.allocate_owned_string(b"null".to_vec()));
                        }
                        if self.string_bytes(args[0]).is_some() {
                            return Ok(args[0]);
                        }
                        let builder_text = self
                            .object(args[0])
                            .ok()
                            .and_then(|object| object.builder_text.clone());
                        if let Some(text) = builder_text {
                            return Ok(self.allocate_owned_string(text));
                        }
                        if let Some(text) = self.boxed_text(args[0]) {
                            return Ok(self.allocate_owned_string(text));
                        }
                    }
                    _ => {}
                }
            }
        }
        // java.lang.StringBuilder is a synthetic external class with a real
        // mutable byte buffer on its heap handle.
        if !static_call && class_descriptor == b"Ljava/lang/StringBuilder;" {
            let handle = receiver.ok_or(DalvikError::BadArguments)?;
            match (method_name, params.len(), args.len()) {
                (b"<init>", 0, 0) => {
                    let object = self.object_mut(handle)?;
                    let buffer = object.builder_text.as_mut().ok_or(DalvikError::BadArguments)?;
                    buffer.clear();
                    object.builder_capacity = Some(16);
                    return Ok(0);
                }
                (b"<init>", 1, 1) => {
                    let param = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    let bytes = match param {
                        b"Ljava/lang/String;" => {
                            if args[0] == 0 {
                                return Err(DalvikError::NullReference);
                            }
                            self.string_bytes(args[0])
                                .ok_or(DalvikError::BadArguments)?
                                .to_vec()
                        }
                        b"Ljava/lang/CharSequence;" => {
                            if args[0] == 0 {
                                return Err(DalvikError::NullReference);
                            }
                            if let Some(bytes) = self.string_bytes(args[0]) {
                                bytes.to_vec()
                            } else if let Some(text) = self
                                .object(args[0])
                                .ok()
                                .and_then(|object| object.builder_text.as_ref())
                                .cloned()
                            {
                                text
                            } else {
                                return Err(DalvikError::BadArguments);
                            }
                        }
                        b"I" => {
                            if (args[0] as u32 as i32) < 0 {
                                return Err(DalvikError::NegativeArrayLength);
                            }
                            Vec::new()
                        }
                        _ => return Err(DalvikError::BadArguments),
                    };
                    let capacity = if param == b"I" {
                        args[0] as u32 as i32 as usize
                    } else {
                        mutf8_utf16_units(&bytes).len() + 16
                    };
                    let object = self.object_mut(handle)?;
                    *object.builder_text.as_mut().ok_or(DalvikError::BadArguments)? = bytes;
                    object.builder_capacity = Some(capacity);
                    return Ok(0);
                }
                (b"capacity", 0, 0) => {
                    let object = self.object(handle)?;
                    let text = object.builder_text.as_ref().ok_or(DalvikError::BadArguments)?;
                    let length = mutf8_utf16_units(text).len();
                    let capacity = object.builder_capacity.unwrap_or(16).max(length);
                    return Ok(capacity as u64);
                }
                (b"append", 3, 3) => {
                    let first = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    let second = dex::type_descriptor(self.data, params[1])
                        .map_err(|_| DalvikError::BadDex)?;
                    let third = dex::type_descriptor(self.data, params[2])
                        .map_err(|_| DalvikError::BadDex)?;
                    if second != b"I" || third != b"I" {
                        return Err(DalvikError::BadArguments);
                    }
                    let bytes = if first == b"[C" {
                        if args[0] == 0 {
                            b"null".to_vec()
                        } else {
                            let units = self.char_array_units(args[0])?;
                            let offset = args[1] as u32 as i32;
                            let count = args[2] as u32 as i32;
                            if offset < 0
                                || count < 0
                                || offset as usize > units.len()
                                || offset as usize + count as usize > units.len()
                            {
                                return Err(DalvikError::IndexOutOfBounds);
                            }
                            mutf8_from_units(&units[offset as usize..offset as usize + count as usize])
                        }
                    } else if first == b"Ljava/lang/CharSequence;" {
                        let units = if args[0] == 0 {
                            let mut null_units = Vec::with_capacity(4);
                            null_units.extend_from_slice(&[b'n' as u16, b'u' as u16, b'l' as u16, b'l' as u16]);
                            null_units
                        } else if let Some(text) = self.string_bytes(args[0]) {
                            mutf8_utf16_units(text)
                        } else if let Some(text) = self
                            .object(args[0])
                            .ok()
                            .and_then(|object| object.builder_text.as_ref())
                        {
                            mutf8_utf16_units(text)
                        } else {
                            return Err(DalvikError::BadArguments);
                        };
                        let start = args[1] as u32 as i32;
                        let end = args[2] as u32 as i32;
                        if start < 0 || end < start || end as usize > units.len() {
                            return Err(DalvikError::IndexOutOfBounds);
                        }
                        mutf8_from_units(&units[start as usize..end as usize])
                    } else {
                        return Err(DalvikError::BadArguments);
                    };
                    let object = self.object_mut(handle)?;
                    object
                        .builder_text
                        .as_mut()
                        .ok_or(DalvikError::BadArguments)?
                        .extend_from_slice(&bytes);
                    return Ok(handle);
                }
                (b"append", 1, 1) => {
                    let param = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    let bytes = match param {
                        b"Ljava/lang/String;" => self
                            .string_bytes(args[0])
                            .ok_or(DalvikError::BadArguments)?
                            .to_vec(),
                        b"I" => {
                            let mut decimal = Vec::new();
                            append_i32_decimal(&mut decimal, args[0] as u32 as i32);
                            decimal
                        }
                        b"C" => mutf8_from_units(&[args[0] as u16]),
                        b"J" => {
                            let mut decimal = Vec::new();
                            append_i64_decimal(&mut decimal, args[0] as i64);
                            decimal
                        }
                        b"F" => java_float_text(f32::from_bits(args[0] as u32)),
                        b"D" => java_double_text(f64::from_bits(args[0])),
                        b"[C" => {
                            if args[0] == 0 {
                                b"null".to_vec()
                            } else {
                                let units = self.char_array_units(args[0])?;
                                mutf8_from_units(&units)
                            }
                        }
                        b"Ljava/lang/CharSequence;" => {
                            if args[0] == 0 {
                                b"null".to_vec()
                            } else if let Some(bytes) = self.string_bytes(args[0]) {
                                bytes.to_vec()
                            } else if let Some(text) = self
                                .object(args[0])
                                .ok()
                                .and_then(|object| object.builder_text.as_ref())
                                .cloned()
                            {
                                text
                            } else {
                                return Err(DalvikError::BadArguments);
                            }
                        }
                        b"Z" => {
                            if args[0] as u32 != 0 {
                                b"true".to_vec()
                            } else {
                                b"false".to_vec()
                            }
                        }
                        b"Ljava/lang/Object;" => {
                            if args[0] == 0 {
                                b"null".to_vec()
                            } else if let Some(bytes) = self.string_bytes(args[0]) {
                                bytes.to_vec()
                            } else if let Some(text) = self.boxed_text(args[0]) {
                                text
                            } else if let Some(text) = self
                                .object(args[0])
                                .ok()
                                .and_then(|object| object.builder_text.as_ref())
                                .cloned()
                            {
                                text
                            } else {
                                return Err(DalvikError::BadArguments);
                            }
                        }
                        _ => return Err(DalvikError::BadArguments),
                    };
                    let object = self.object_mut(handle)?;
                    object
                        .builder_text
                        .as_mut()
                        .ok_or(DalvikError::BadArguments)?
                        .extend_from_slice(&bytes);
                    return Ok(handle);
                }
                (b"toString", 0, 0) => {
                    let bytes = self
                        .object(handle)?
                        .builder_text
                        .as_ref()
                        .ok_or(DalvikError::BadArguments)?
                        .clone();
                    return Ok(self.allocate_owned_string(bytes));
                }
                (b"length", 0, 0) => {
                    let bytes = self
                        .object(handle)?
                        .builder_text
                        .as_ref()
                        .ok_or(DalvikError::BadArguments)?;
                    let units = bytes
                        .iter()
                        .filter(|byte| (**byte & 0xC0) != 0x80)
                        .count();
                    return Ok(units as u64);
                }
                (b"isEmpty", 0, 0) => {
                    let bytes = self
                        .object(handle)?
                        .builder_text
                        .as_ref()
                        .ok_or(DalvikError::BadArguments)?;
                    return Ok(u64::from(bytes.is_empty()));
                }
                (b"charAt", 1, 1) => {
                    let bytes = self
                        .object(handle)?
                        .builder_text
                        .as_ref()
                        .ok_or(DalvikError::BadArguments)?;
                    let units = mutf8_utf16_units(bytes);
                    let index = args[0] as u32 as i32;
                    if index < 0 || index as usize >= units.len() {
                        return Err(DalvikError::IndexOutOfBounds);
                    }
                    return Ok(units[index as usize] as u64);
                }
                (b"setCharAt", 2, 2) => {
                    let mut units = {
                        let bytes = self
                            .object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?;
                        mutf8_utf16_units(bytes)
                    };
                    let index = args[0] as u32 as i32;
                    if index < 0 || index as usize >= units.len() {
                        return Err(DalvikError::IndexOutOfBounds);
                    }
                    units[index as usize] = args[1] as u16;
                    let bytes = mutf8_from_units(&units);
                    let object = self.object_mut(handle)?;
                    *object.builder_text.as_mut().ok_or(DalvikError::BadArguments)? = bytes;
                    return Ok(0);
                }
                (b"insert", 2, 2) => {
                    let param = dex::type_descriptor(self.data, params[1])
                        .map_err(|_| DalvikError::BadDex)?;
                    let needle = match param {
                        b"Ljava/lang/String;" => {
                            if args[1] == 0 {
                                b"null".to_vec()
                            } else {
                                self.string_bytes(args[1])
                                    .ok_or(DalvikError::BadArguments)?
                                    .to_vec()
                            }
                        }
                        b"C" => mutf8_from_units(&[args[1] as u16]),
                        b"Z" => {
                            if args[1] as u32 != 0 {
                                b"true".to_vec()
                            } else {
                                b"false".to_vec()
                            }
                        }
                        b"I" => {
                            let mut decimal = Vec::new();
                            append_i32_decimal(&mut decimal, args[1] as u32 as i32);
                            decimal
                        }
                        b"J" => {
                            let mut decimal = Vec::new();
                            append_i64_decimal(&mut decimal, args[1] as i64);
                            decimal
                        }
                        b"F" => java_float_text(f32::from_bits(args[1] as u32)),
                        b"D" => java_double_text(f64::from_bits(args[1])),
                        b"[C" => {
                            if args[1] == 0 {
                                b"null".to_vec()
                            } else {
                                let units = self.char_array_units(args[1])?;
                                mutf8_from_units(&units)
                            }
                        }
                        b"Ljava/lang/CharSequence;" => {
                            if args[1] == 0 {
                                b"null".to_vec()
                            } else if let Some(bytes) = self.string_bytes(args[1]) {
                                bytes.to_vec()
                            } else if let Some(text) = self
                                .object(args[1])
                                .ok()
                                .and_then(|object| object.builder_text.as_ref())
                                .cloned()
                            {
                                text
                            } else {
                                return Err(DalvikError::BadArguments);
                            }
                        }
                        b"Ljava/lang/Object;" => {
                            if args[1] == 0 {
                                b"null".to_vec()
                            } else if let Some(bytes) = self.string_bytes(args[1]) {
                                bytes.to_vec()
                            } else if let Some(text) = self.boxed_text(args[1]) {
                                text
                            } else if let Some(text) = self
                                .object(args[1])
                                .ok()
                                .and_then(|object| object.builder_text.as_ref())
                                .cloned()
                            {
                                text
                            } else {
                                return Err(DalvikError::BadArguments);
                            }
                        }
                        _ => return Err(DalvikError::BadArguments),
                    };
                    let mut units = {
                        let bytes = self
                            .object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?;
                        mutf8_utf16_units(bytes)
                    };
                    let offset = args[0] as u32 as i32;
                    if offset < 0 || offset as usize > units.len() {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    let needle_units = mutf8_utf16_units(&needle);
                    let at = offset as usize;
                    units.splice(at..at, needle_units);
                    let bytes = mutf8_from_units(&units);
                    let object = self.object_mut(handle)?;
                    *object.builder_text.as_mut().ok_or(DalvikError::BadArguments)? = bytes;
                    return Ok(handle);
                }
                (b"insert", 4, 4) => {
                    let first = dex::type_descriptor(self.data, params[1])
                        .map_err(|_| DalvikError::BadDex)?;
                    let second = dex::type_descriptor(self.data, params[2])
                        .map_err(|_| DalvikError::BadDex)?;
                    let third = dex::type_descriptor(self.data, params[3])
                        .map_err(|_| DalvikError::BadDex)?;

                    if second != b"I" || third != b"I" {
                        return Err(DalvikError::BadArguments);
                    }
                    let source_units: Vec<u16>;
                    let source_offset: usize;
                    let source_count: usize;
                    if first == b"[C" {
                        if args[1] == 0 {
                            source_units = vec![b'n' as u16, b'u' as u16, b'l' as u16, b'l' as u16];
                            source_offset = 0;
                            source_count = 4;
                        } else {
                            source_units = self.char_array_units(args[1])?;
                            let offset = args[2] as u32 as i32;
                            let count = args[3] as u32 as i32;
                            if offset < 0
                                || count < 0
                                || offset as usize > source_units.len()
                                || count as usize > source_units.len() - offset as usize
                            {
                                return Err(DalvikError::StringIndexOutOfBounds);
                            }
                            source_offset = offset as usize;
                            source_count = count as usize;
                        }
                    } else if first == b"Ljava/lang/CharSequence;" {
                        let whole = if args[1] == 0 {
                            vec![b'n' as u16, b'u' as u16, b'l' as u16, b'l' as u16]
                        } else if let Some(bytes) = self.string_bytes(args[1]) {
                            mutf8_utf16_units(bytes)
                        } else if let Some(text) = self
                            .object(args[1])
                            .ok()
                            .and_then(|object| object.builder_text.as_ref())
                        {
                            mutf8_utf16_units(text)
                        } else {
                            return Err(DalvikError::BadArguments);
                        };
                        let start = args[2] as u32 as i32;
                        let end = args[3] as u32 as i32;
                        if start < 0 || end < 0 || end as usize > whole.len() || start > end {
                            return Err(DalvikError::IndexOutOfBounds);
                        }
                        source_units = whole;
                        source_offset = start as usize;
                        source_count = (end - start) as usize;
                    } else {
                        return Err(DalvikError::BadArguments);
                    }
                    let needle: Vec<u16> = source_units
                        [source_offset..source_offset + source_count]
                        .to_vec();
                    let mut units = {
                        let bytes = self
                            .object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?;
                        mutf8_utf16_units(bytes)
                    };
                    let offset = args[0] as u32 as i32;
                    if offset < 0 || offset as usize > units.len() {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    let at = offset as usize;
                    units.splice(at..at, needle);
                    let bytes = mutf8_from_units(&units);
                    let object = self.object_mut(handle)?;
                    *object.builder_text.as_mut().ok_or(DalvikError::BadArguments)? = bytes;
                    return Ok(handle);
                }
                (b"delete", 2, 2) => {
                    let mut units = {
                        let bytes = self
                            .object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?;
                        mutf8_utf16_units(bytes)
                    };
                    let len = units.len();
                    let start = args[0] as u32 as i32;
                    let mut end = args[1] as u32 as i32;
                    if end > len as i32 {
                        end = len as i32;
                    }
                    if start < 0 || start > len as i32 || start > end {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    units.drain(start as usize..end as usize);
                    let bytes = mutf8_from_units(&units);
                    let object = self.object_mut(handle)?;
                    *object.builder_text.as_mut().ok_or(DalvikError::BadArguments)? = bytes;
                    return Ok(handle);
                }
                (b"deleteCharAt", 1, 1) => {
                    let mut units = {
                        let bytes = self
                            .object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?;
                        mutf8_utf16_units(bytes)
                    };
                    let index = args[0] as u32 as i32;
                    if index < 0 || index as usize >= units.len() {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    units.remove(index as usize);
                    let bytes = mutf8_from_units(&units);
                    let object = self.object_mut(handle)?;
                    *object.builder_text.as_mut().ok_or(DalvikError::BadArguments)? = bytes;
                    return Ok(handle);
                }
                (b"reverse", 0, 0) => {
                    let mut units = {
                        let bytes = self
                            .object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?;
                        mutf8_utf16_units(bytes)
                    };
                    units.reverse();
                    let mut index = 0usize;
                    while index + 1 < units.len() {
                        let low = units[index];
                        let high = units[index + 1];
                        if (0xDC00..=0xDFFF).contains(&low) && (0xD800..=0xDBFF).contains(&high) {
                            units[index] = high;
                            units[index + 1] = low;
                        }
                        index += 1;
                    }
                    let bytes = mutf8_from_units(&units);
                    let object = self.object_mut(handle)?;
                    *object.builder_text.as_mut().ok_or(DalvikError::BadArguments)? = bytes;
                    return Ok(handle);
                }
                (b"indexOf", 1, 1) => {
                    let param = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    let units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    if param == b"Ljava/lang/String;" {
                        if args[0] == 0 {
                            return Err(DalvikError::NullReference);
                        }
                        let needle_bytes = self
                            .string_bytes(args[0])
                            .ok_or(DalvikError::BadArguments)?
                            .to_vec();
                        let needle = mutf8_utf16_units(&needle_bytes);
                        let index = match find_units(&units, &needle, 0) {
                            Some(value) => value as i32,
                            None => -1,
                        };
                        return Ok(index as u32 as u64);
                    }
                    if param == b"I" {
                        let index = find_code_point(&units, args[0] as u32 as i32, false);
                        return Ok(index as u32 as u64);
                    }
                    return Err(DalvikError::BadArguments);
                }
                (b"indexOf", 2, 2) => {
                    let param = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    let units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    let from = args[1] as u32 as i32;
                    if param == b"Ljava/lang/String;" {
                        if args[0] == 0 {
                            return Err(DalvikError::NullReference);
                        }
                        let needle_bytes = self
                            .string_bytes(args[0])
                            .ok_or(DalvikError::BadArguments)?
                            .to_vec();
                        let needle = mutf8_utf16_units(&needle_bytes);
                        let start = if from < 0 {
                            0usize
                        } else if from as usize > units.len() {
                            units.len()
                        } else {
                            from as usize
                        };
                        let index = match find_units(&units, &needle, start) {
                            Some(value) => value as i32,
                            None => -1,
                        };
                        return Ok(index as u32 as u64);
                    }
                    if param == b"I" {
                        let start = if from < 0 {
                            0usize
                        } else if from as usize > units.len() {
                            return Ok((-1i64) as u64);
                        } else {
                            from as usize
                        };
                        let index = find_code_point(&units[start..], args[0] as u32 as i32, false);
                        if index < 0 {
                            return Ok((-1i64) as u64);
                        }
                        return Ok((start as i32 + index) as u32 as u64);
                    }
                    return Err(DalvikError::BadArguments);
                }
                (b"lastIndexOf", 1, 1) => {
                    let param = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    let units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    if param == b"Ljava/lang/String;" {
                        if args[0] == 0 {
                            return Err(DalvikError::NullReference);
                        }
                        let needle_bytes = self
                            .string_bytes(args[0])
                            .ok_or(DalvikError::BadArguments)?
                            .to_vec();
                        let needle = mutf8_utf16_units(&needle_bytes);
                        let index = match find_units_rev(&units, &needle, units.len()) {
                            Some(value) => value as i32,
                            None => -1,
                        };
                        return Ok(index as u32 as u64);
                    }
                    if param == b"I" {
                        let index = find_code_point(&units, args[0] as u32 as i32, true);
                        return Ok(index as u32 as u64);
                    }
                    return Err(DalvikError::BadArguments);
                }
                (b"lastIndexOf", 2, 2) => {
                    let param = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    let units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    let from = args[1] as u32 as i32;
                    if param == b"Ljava/lang/String;" {
                        if args[0] == 0 {
                            return Err(DalvikError::NullReference);
                        }
                        let needle_bytes = self
                            .string_bytes(args[0])
                            .ok_or(DalvikError::BadArguments)?
                            .to_vec();
                        let needle = mutf8_utf16_units(&needle_bytes);
                        if from < 0 {
                            return Ok((-1i64) as u64);
                        }
                        let start = if from as usize > units.len() {
                            units.len()
                        } else {
                            from as usize
                        };
                        let index = match find_units_rev(&units, &needle, start) {
                            Some(value) => value as i32,
                            None => -1,
                        };
                        return Ok(index as u32 as u64);
                    }
                    if param == b"I" {
                        if from < 0 {
                            return Ok((-1i64) as u64);
                        }
                        let start = if from as usize >= units.len() {
                            units.len().saturating_sub(1)
                        } else {
                            from as usize
                        };
                        let code_point = args[0] as u32 as i32;
                        if code_point < 0 || code_point > 0x10FFFF {
                            return Ok((-1i64) as u64);
                        }
                        if code_point <= 0xFFFF {
                            let target = code_point as u16;
                            for index in (0..=start).rev() {
                                if units[index] == target {
                                    return Ok(index as u32 as u64);
                                }
                            }
                        } else if units.len() >= 2 {
                            let value = (code_point - 0x10000) as u32;
                            let high = (0xD800 + (value >> 10)) as u16;
                            let low = (0xDC00 + (value & 0x3FF)) as u16;
                            let max = if start + 1 < units.len() {
                                start
                            } else {
                                units.len() - 2
                            };
                            for index in (0..=max).rev() {
                                if units[index] == high && units[index + 1] == low {
                                    return Ok(index as u32 as u64);
                                }
                            }
                        }
                        return Ok((-1i64) as u64);
                    }
                    return Err(DalvikError::BadArguments);
                }
                (b"substring", 1, 1) => {
                    let units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    let start = args[0] as u32 as i32;
                    if start < 0 || start as usize > units.len() {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    let slice = mutf8_from_units(&units[start as usize..]);
                    return Ok(self.allocate_owned_string(slice));
                }
                (b"substring", 2, 2) | (b"subSequence", 2, 2) => {
                    let units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    let start = args[0] as u32 as i32;
                    let end = args[1] as u32 as i32;
                    if start < 0 || end < start || end as usize > units.len() {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    let slice = mutf8_from_units(&units[start as usize..end as usize]);
                    return Ok(self.allocate_owned_string(slice));
                }
                (b"replace", 3, 3) => {
                    let mut units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    let start = args[0] as u32 as i32;
                    let end = args[1] as u32 as i32;
                    if start < 0 || start as usize > units.len() || start > end {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    if args[2] == 0 {
                        return Err(DalvikError::NullReference);
                    }
                    let needle_bytes = self
                        .string_bytes(args[2])
                        .ok_or(DalvikError::BadArguments)?
                        .to_vec();
                    let needle = mutf8_utf16_units(&needle_bytes);
                    let clamp_end = if end as usize > units.len() {
                        units.len()
                    } else {
                        end as usize
                    };
                    units.splice(start as usize..clamp_end, needle);
                    let bytes = mutf8_from_units(&units);
                    let object = self.object_mut(handle)?;
                    *object.builder_text.as_mut().ok_or(DalvikError::BadArguments)? = bytes;
                    return Ok(handle);
                }
                (b"getChars", 4, 4) => {
                    if args[2] == 0 {
                        return Err(DalvikError::NullReference);
                    }
                    if self.array_descriptor(args[2])? != b"[C" {
                        return Err(DalvikError::BadArguments);
                    }
                    let units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    let start = args[0] as u32 as i32;
                    let end = args[1] as u32 as i32;
                    let dst_begin = args[3] as u32 as i32;
                    if start < 0 || end < start || end as usize > units.len() {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    let count = (end - start) as usize;
                    let dst_len = self.array(args[2])?.len();
                    if dst_begin < 0 || dst_begin as usize + count > dst_len {
                        return Err(DalvikError::IndexOutOfBounds);
                    }
                    let dst = self.array_mut(args[2])?;
                    for offset in 0..count {
                        dst[dst_begin as usize + offset] = units[start as usize + offset] as u64;
                    }
                    return Ok(0);
                }
                (b"setLength", 1, 1) => {
                    let mut units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    let new_len = args[0] as u32 as i32;
                    if new_len < 0 {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    let new_len = new_len as usize;
                    if new_len < units.len() {
                        units.truncate(new_len);
                    } else {
                        units.resize(new_len, 0);
                    }
                    let bytes = mutf8_from_units(&units);
                    let object = self.object_mut(handle)?;
                    *object.builder_text.as_mut().ok_or(DalvikError::BadArguments)? = bytes;
                    return Ok(0);
                }
                (b"ensureCapacity", 1, 1) => {
                    let minimum = args[0] as u32 as i32;
                    let object = self.object_mut(handle)?;
                    let text = object.builder_text.as_ref().ok_or(DalvikError::BadArguments)?;
                    let length = mutf8_utf16_units(text).len();
                    let current = object.builder_capacity.unwrap_or(16).max(length);
                    if minimum > 0 && minimum as usize > current {
                        let growth = current + current / 2 + 2;
                        let target = if minimum as usize > growth {
                            minimum as usize
                        } else {
                            growth
                        };
                        object.builder_capacity = Some(target);
                    }
                    return Ok(0);
                }
                (b"trimToSize", 0, 0) => {
                    let object = self.object_mut(handle)?;
                    let text = object.builder_text.as_ref().ok_or(DalvikError::BadArguments)?;
                    let length = mutf8_utf16_units(text).len();
                    object.builder_capacity = Some(length);
                    return Ok(0);
                }
                (b"appendCodePoint", 1, 1) => {
                    let code_point = args[0] as u32 as i32;
                    if code_point < 0 || code_point > 0x10FFFF {
                        return Err(DalvikError::IllegalArgument);
                    }
                    let mut units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    if code_point <= 0xFFFF {
                        units.push(code_point as u16);
                    } else {
                        let value = (code_point - 0x10000) as u32;
                        units.push((0xD800 + (value >> 10)) as u16);
                        units.push((0xDC00 + (value & 0x3FF)) as u16);
                    }
                    let bytes = mutf8_from_units(&units);
                    let object = self.object_mut(handle)?;
                    *object.builder_text.as_mut().ok_or(DalvikError::BadArguments)? = bytes;
                    return Ok(handle);
                }
                (b"codePointAt", 1, 1) => {
                    let units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    let index = args[0] as u32 as i32;
                    if index < 0 || index as usize >= units.len() {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    let code_point = code_point_at_units(&units, index as usize)
                        .ok_or(DalvikError::StringIndexOutOfBounds)?;
                    return Ok(code_point as u32 as u64);
                }
                (b"codePointBefore", 1, 1) => {
                    let units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    let index = args[0] as u32 as i32;
                    if index < 1 || index as usize > units.len() {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    let code_point = code_point_before_units(&units, index as usize)
                        .ok_or(DalvikError::StringIndexOutOfBounds)?;
                    return Ok(code_point as u32 as u64);
                }
                (b"codePointCount", 2, 2) => {
                    let units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    let begin = args[0] as u32 as i32;
                    let end = args[1] as u32 as i32;
                    if begin < 0 || end < begin || end as usize > units.len() {
                        return Err(DalvikError::IndexOutOfBounds);
                    }
                    let count = code_point_count_units(&units, begin as usize, end as usize)
                        .ok_or(DalvikError::IndexOutOfBounds)?;
                    return Ok(count as u32 as u64);
                }
                (b"offsetByCodePoints", 2, 2) => {
                    let units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    let index = args[0] as u32 as i32;
                    let offset = args[1] as u32 as i32;
                    if index < 0 || index as usize > units.len() {
                        return Err(DalvikError::IndexOutOfBounds);
                    }
                    let moved = offset_by_code_points_units(&units, index as usize, offset)
                        .ok_or(DalvikError::IndexOutOfBounds)?;
                    return Ok(moved as u32 as u64);
                }
                (b"chars", 0, 0) => {
                    let units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    return Ok(self.allocate_int_stream_units(&units, false));
                }
                (b"codePoints", 0, 0) => {
                    let units = mutf8_utf16_units(
                        self.object(handle)?
                            .builder_text
                            .as_ref()
                            .ok_or(DalvikError::BadArguments)?,
                    );
                    return Ok(self.allocate_int_stream_units(&units, true));
                }
                _ => {}
            }
        }
        // String methods read the real MUTF-8 bytes of the DEX string table or
        // of a runtime-built string handle.
        if !static_call && class_descriptor == b"Ljava/lang/String;" {
            let handle = receiver.ok_or(DalvikError::BadArguments)?;
            let bytes = self
                .string_bytes(handle)
                .ok_or(DalvikError::BadArguments)?
                .to_vec();
            match (method_name, params.len(), args.len()) {
                (b"charAt", 1, 1) => {
                    let index = args[0] as u32 as i32;
                    let units = mutf8_utf16_units(&bytes);
                    if index < 0 || index as usize >= units.len() {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    return Ok(units[index as usize] as u64);
                }
                (b"equals", 1, 1) => {
                    return Ok(match self.string_bytes(args[0]) {
                        Some(other) if other == bytes.as_slice() => 1,
                        _ => 0,
                    });
                }
                (b"hashCode", 0, 0) => {
                    let mut hash: i32 = 0;
                    for unit in mutf8_utf16_units(&bytes) {
                        hash = hash.wrapping_mul(31).wrapping_add(unit as i32);
                    }
                    return Ok(hash as u32 as u64);
                }
                (b"substring", 1, 1) => {
                    let units = mutf8_utf16_units(&bytes);
                    let start = args[0] as u32 as i32;
                    if start < 0 || start as usize > units.len() {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    let slice = mutf8_from_units(&units[start as usize..]);
                    return Ok(self.allocate_owned_string(slice));
                }
                (b"substring", 2, 2) => {
                    let units = mutf8_utf16_units(&bytes);
                    let start = args[0] as u32 as i32;
                    let end = args[1] as u32 as i32;
                    if start < 0
                        || end < start
                        || end as usize > units.len()
                    {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    let slice = mutf8_from_units(&units[start as usize..end as usize]);
                    return Ok(self.allocate_owned_string(slice));
                }
                (b"concat", 1, 1) => {
                    let other = self
                        .string_bytes(args[0])
                        .ok_or(DalvikError::BadArguments)?
                        .to_vec();
                    let mut joined = bytes;
                    joined.extend_from_slice(&other);
                    return Ok(self.allocate_owned_string(joined));
                }
                (b"startsWith", 1, 1) => {
                    if args[0] == 0 {
                        return Err(DalvikError::NullReference);
                    }
                    let prefix = self
                        .string_bytes(args[0])
                        .ok_or(DalvikError::BadArguments)?;
                    return Ok(if bytes.len() >= prefix.len()
                        && &bytes[..prefix.len()] == prefix
                    {
                        1
                    } else {
                        0
                    });
                }
                (b"endsWith", 1, 1) => {
                    if args[0] == 0 {
                        return Err(DalvikError::NullReference);
                    }
                    let suffix = self
                        .string_bytes(args[0])
                        .ok_or(DalvikError::BadArguments)?;
                    return Ok(if bytes.len() >= suffix.len()
                        && &bytes[bytes.len() - suffix.len()..] == suffix
                    {
                        1
                    } else {
                        0
                    });
                }
                (b"indexOf", 1, 1) => {
                    let param = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    if param == b"Ljava/lang/String;" {
                        if args[0] == 0 {
                            return Err(DalvikError::NullReference);
                        }
                        let needle_bytes = self
                            .string_bytes(args[0])
                            .ok_or(DalvikError::BadArguments)?
                            .to_vec();
                        let units = mutf8_utf16_units(&bytes);
                        let needle = mutf8_utf16_units(&needle_bytes);
                        return Ok(match find_units(&units, &needle, 0) {
                            Some(index) => index as u64,
                            None => (-1i64) as u64,
                        });
                    }
                    let units = mutf8_utf16_units(&bytes);
                    let index = find_code_point(&units, args[0] as u32 as i32, false);
                    return Ok(index as u32 as u64);
                }
                (b"indexOf", 2, 2) => {
                    let param = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    if param == b"Ljava/lang/String;" {
                        if args[0] == 0 {
                            return Err(DalvikError::NullReference);
                        }
                        let needle_bytes = self
                            .string_bytes(args[0])
                            .ok_or(DalvikError::BadArguments)?
                            .to_vec();
                        let units = mutf8_utf16_units(&bytes);
                        let needle = mutf8_utf16_units(&needle_bytes);
                        let from = args[1] as u32 as i32;
                        let start = if from < 0 {
                            0usize
                        } else if from as usize > units.len() {
                            units.len()
                        } else {
                            from as usize
                        };
                        return Ok(match find_units(&units, &needle, start) {
                            Some(index) => index as u64,
                            None => (-1i64) as u64,
                        });
                    }
                }
                (b"lastIndexOf", 1, 1) => {
                    let param = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    if param == b"Ljava/lang/String;" {
                        if args[0] == 0 {
                            return Err(DalvikError::NullReference);
                        }
                        let needle_bytes = self
                            .string_bytes(args[0])
                            .ok_or(DalvikError::BadArguments)?
                            .to_vec();
                        let units = mutf8_utf16_units(&bytes);
                        let needle = mutf8_utf16_units(&needle_bytes);
                        let start = units.len();
                        return Ok(match find_units_rev(&units, &needle, start) {
                            Some(index) => index as u64,
                            None => (-1i64) as u64,
                        });
                    }
                    let units = mutf8_utf16_units(&bytes);
                    let index = find_code_point(&units, args[0] as u32 as i32, true);
                    return Ok(index as u32 as u64);
                }
                (b"lastIndexOf", 2, 2) => {
                    let param = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    if param == b"Ljava/lang/String;" {
                        if args[0] == 0 {
                            return Err(DalvikError::NullReference);
                        }
                        let needle_bytes = self
                            .string_bytes(args[0])
                            .ok_or(DalvikError::BadArguments)?
                            .to_vec();
                        let units = mutf8_utf16_units(&bytes);
                        let needle = mutf8_utf16_units(&needle_bytes);
                        let from = args[1] as u32 as i32;
                        if from < 0 {
                            return Ok((-1i64) as u64);
                        }
                        let start = if from as usize > units.len() {
                            units.len()
                        } else {
                            from as usize
                        };
                        return Ok(match find_units_rev(&units, &needle, start) {
                            Some(index) => index as u64,
                            None => (-1i64) as u64,
                        });
                    }
                }
                (b"contains", 1, 1) => {
                    if args[0] == 0 {
                        return Err(DalvikError::NullReference);
                    }
                    let needle = self
                        .string_bytes(args[0])
                        .ok_or(DalvikError::BadArguments)?;
                    return Ok(if needle.is_empty()
                        || bytes.windows(needle.len()).any(|window| window == needle)
                    {
                        1
                    } else {
                        0
                    });
                }
                (b"trim", 0, 0) => {
                    let units = mutf8_utf16_units(&bytes);
                    let mut start = 0usize;
                    let mut end = units.len();
                    while start < end && units[start] <= 0x20 {
                        start += 1;
                    }
                    while end > start && units[end - 1] <= 0x20 {
                        end -= 1;
                    }
                    let text = mutf8_from_units(&units[start..end]);
                    return Ok(self.allocate_owned_string(text));
                }
                (b"strip", 0, 0) | (b"stripLeading", 0, 0) | (b"stripTrailing", 0, 0) => {
                    let units = mutf8_utf16_units(&bytes);
                    let mut start = 0usize;
                    let mut end = units.len();
                    if method_name != b"stripTrailing" {
                        while start < end && is_java_whitespace(units[start]) {
                            start += 1;
                        }
                    }
                    if method_name != b"stripLeading" {
                        while end > start && is_java_whitespace(units[end - 1]) {
                            end -= 1;
                        }
                    }
                    let text = mutf8_from_units(&units[start..end]);
                    return Ok(self.allocate_owned_string(text));
                }
                (b"isBlank", 0, 0) => {
                    let blank = mutf8_utf16_units(&bytes)
                        .into_iter()
                        .all(is_java_whitespace);
                    return Ok(if blank { 1 } else { 0 });
                }
                (b"codePointAt", 1, 1) => {
                    let param = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    if param != b"I" {
                        return Err(DalvikError::ExternalCall(method_idx));
                    }
                    let units = mutf8_utf16_units(&bytes);
                    let index = args[0] as u32 as i32;
                    if index < 0 || index as usize >= units.len() {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    let code_point = code_point_at_units(&units, index as usize)
                        .ok_or(DalvikError::StringIndexOutOfBounds)?;
                    return Ok(code_point as u32 as u64);
                }
                (b"codePointBefore", 1, 1) => {
                    let param = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    if param != b"I" {
                        return Err(DalvikError::ExternalCall(method_idx));
                    }
                    let units = mutf8_utf16_units(&bytes);
                    let index = args[0] as u32 as i32;
                    if index < 1 || index as usize > units.len() {
                        return Err(DalvikError::StringIndexOutOfBounds);
                    }
                    let code_point = code_point_before_units(&units, index as usize)
                        .ok_or(DalvikError::StringIndexOutOfBounds)?;
                    return Ok(code_point as u32 as u64);
                }
                (b"codePointCount", 2, 2) => {
                    for param in params {
                        let descriptor = dex::type_descriptor(self.data, *param)
                            .map_err(|_| DalvikError::BadDex)?;
                        if descriptor != b"I" {
                            return Err(DalvikError::ExternalCall(method_idx));
                        }
                    }
                    let units = mutf8_utf16_units(&bytes);
                    let begin = args[0] as u32 as i32;
                    let end = args[1] as u32 as i32;
                    if begin < 0 || end < begin || end as usize > units.len() {
                        return Err(DalvikError::IndexOutOfBounds);
                    }
                    let count = code_point_count_units(&units, begin as usize, end as usize)
                        .ok_or(DalvikError::IndexOutOfBounds)?;
                    return Ok(count as u32 as u64);
                }
                (b"offsetByCodePoints", 2, 2) => {
                    for param in params {
                        let descriptor = dex::type_descriptor(self.data, *param)
                            .map_err(|_| DalvikError::BadDex)?;
                        if descriptor != b"I" {
                            return Err(DalvikError::ExternalCall(method_idx));
                        }
                    }
                    let units = mutf8_utf16_units(&bytes);
                    let index = args[0] as u32 as i32;
                    let offset = args[1] as u32 as i32;
                    if index < 0 || index as usize > units.len() {
                        return Err(DalvikError::IndexOutOfBounds);
                    }
                    let moved = offset_by_code_points_units(&units, index as usize, offset)
                        .ok_or(DalvikError::IndexOutOfBounds)?;
                    return Ok(moved as u32 as u64);
                }
                (b"stripIndent", 0, 0) => {
                    let units = mutf8_utf16_units(&bytes);
                    if units.is_empty() {
                        return Ok(self.allocate_owned_string(Vec::new()));
                    }
                    let last = units[units.len() - 1];
                    let opt_out = last == 0x0A || last == 0x0D;
                    let lines = split_line_units(&units);
                    let mut outdent = usize::MAX;
                    if !opt_out {
                        for line in &lines {
                            let mut first = 0usize;
                            while first < line.len() && is_java_whitespace(line[first]) {
                                first += 1;
                            }
                            if first != line.len() && first < outdent {
                                outdent = first;
                            }
                        }
                    }
                    if outdent == usize::MAX {
                        outdent = 0;
                    }
                    let mut out: Vec<u16> = Vec::new();
                    for (index, line) in lines.iter().enumerate() {
                        if index > 0 {
                            out.push(0x0A);
                        }
                        let mut first = 0usize;
                        while first < line.len() && is_java_whitespace(line[first]) {
                            first += 1;
                        }
                        if first < line.len() {
                            let mut end = line.len();
                            while end > first && is_java_whitespace(line[end - 1]) {
                                end -= 1;
                            }
                            let start = outdent.min(first);
                            out.extend_from_slice(&line[start..end]);
                        }
                    }
                    if opt_out {
                        out.push(0x0A);
                    }
                    return Ok(self.allocate_owned_string(mutf8_from_units(&out)));
                }
                (b"indent", 1, 1) => {
                    let param = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    if param != b"I" {
                        return Err(DalvikError::ExternalCall(method_idx));
                    }
                    let units = mutf8_utf16_units(&bytes);
                    if units.is_empty() {
                        return Ok(self.allocate_owned_string(Vec::new()));
                    }
                    let amount = args[0] as u32 as i32;
                    let lines = split_line_units(&units);
                    let mut out: Vec<u16> = Vec::new();
                    for (index, line) in lines.iter().enumerate() {
                        if index > 0 {
                            out.push(0x0A);
                        }
                        if amount > 0 {
                            let spaces = amount as usize;
                            if spaces > MAX_STRING_BYTES {
                                return Err(DalvikError::OutOfMemory);
                            }
                            for _ in 0..spaces {
                                out.push(0x20);
                            }
                            out.extend_from_slice(line);
                        } else if amount < 0 {
                            let maximum = if amount == i32::MIN {
                                usize::MAX
                            } else {
                                (-amount) as usize
                            };
                            let mut start = 0usize;
                            while start < line.len()
                                && start < maximum
                                && is_java_whitespace(line[start])
                            {
                                start += 1;
                            }
                            out.extend_from_slice(&line[start..]);
                        } else {
                            out.extend_from_slice(line);
                        }
                        if out.len() > MAX_STRING_BYTES {
                            return Err(DalvikError::OutOfMemory);
                        }
                    }
                    out.push(0x0A);
                    return Ok(self.allocate_owned_string(mutf8_from_units(&out)));
                }
                (b"translateEscapes", 0, 0) => {
                    let units = mutf8_utf16_units(&bytes);
                    let mut out: Vec<u16> = Vec::new();
                    let mut index = 0usize;
                    while index < units.len() {
                        let unit = units[index];
                        if unit != b'\\' as u16 {
                            out.push(unit);
                            index += 1;
                            continue;
                        }
                        index += 1;
                        if index >= units.len() {
                            return Err(DalvikError::IllegalArgument);
                        }
                        let escape = units[index];
                        index += 1;
                        match escape {
                            0x62 => out.push(0x08),
                            0x74 => out.push(0x09),
                            0x6E => out.push(0x0A),
                            0x66 => out.push(0x0C),
                            0x72 => out.push(0x0D),
                            0x73 => out.push(0x20),
                            0x22 => out.push(0x22),
                            0x27 => out.push(0x27),
                            0x5C => out.push(0x5C),
                            0x0A => {}
                            0x0D => {
                                if index < units.len() && units[index] == 0x0A {
                                    index += 1;
                                }
                            }
                            0x30..=0x37 => {
                                let mut value = escape - 0x30;
                                let limit = if escape <= 0x33 { 2 } else { 1 };
                                let mut count = 0;
                                while count < limit && index < units.len() {
                                    let next = units[index];
                                    if (0x30..=0x37).contains(&next) {
                                        value = (value << 3) | (next - 0x30);
                                        index += 1;
                                        count += 1;
                                    } else {
                                        break;
                                    }
                                }
                                out.push(value & 0xFF);
                            }
                            _ => return Err(DalvikError::IllegalArgument),
                        }
                    }
                    return Ok(self.allocate_owned_string(mutf8_from_units(&out)));
                }
                (b"replace", 2, 2) => {
                    let param0 = dex::type_descriptor(self.data, params[0])
                        .map_err(|_| DalvikError::BadDex)?;
                    if param0 == b"C" {
                        let old = args[0] as u16;
                        let new = args[1] as u16;
                        if old == new {
                            return Ok(handle);
                        }
                        let units: Vec<u16> = mutf8_utf16_units(&bytes)
                            .into_iter()
                            .map(|unit| if unit == old { new } else { unit })
                            .collect();
                        let text = mutf8_from_units(&units);
                        return Ok(self.allocate_owned_string(text));
                    }
                    if param0 == b"Ljava/lang/CharSequence;"
                        || param0 == b"Ljava/lang/String;"
                    {
                        if args[0] == 0 || args[1] == 0 {
                            return Err(DalvikError::NullReference);
                        }
                        let old_bytes = self
                            .string_bytes(args[0])
                            .ok_or(DalvikError::BadArguments)?
                            .to_vec();
                        let new_bytes = self
                            .string_bytes(args[1])
                            .ok_or(DalvikError::BadArguments)?
                            .to_vec();
                        let old_units = mutf8_utf16_units(&old_bytes);
                        let new_units = mutf8_utf16_units(&new_bytes);
                        let units = mutf8_utf16_units(&bytes);
                        let replaced = replace_units(&units, &old_units, &new_units);
                        let text = mutf8_from_units(&replaced);
                        return Ok(self.allocate_owned_string(text));
                    }
                }
                (b"lines", 0, 0) => {
                    let units = mutf8_utf16_units(&bytes);
                    let mut handles = Vec::new();
                    for line in split_line_units(&units) {
                        handles.push(self.allocate_owned_string(mutf8_from_units(&line)));
                    }
                    let stream = self.allocate_synthetic_items(
                        b"Ljava/util/stream/Stream;",
                        handles,
                        0,
                    );
                    return Ok(stream);
                }
                (b"chars", 0, 0) => {
                    let units = mutf8_utf16_units(&bytes);
                    return Ok(self.allocate_int_stream_units(&units, false));
                }
                (b"codePoints", 0, 0) => {
                    let units = mutf8_utf16_units(&bytes);
                    return Ok(self.allocate_int_stream_units(&units, true));
                }
                (b"toString", 0, 0) => return Ok(handle),
                (b"isEmpty", 0, 0) => {
                    return Ok(if bytes.is_empty() { 1 } else { 0 });
                }
                _ => {}
            }
        }
        Err(DalvikError::ExternalCall(method_idx))
    }
}

/// Java `Float.toString` text from the shortest round-trip decimal that
/// core formatting produces, shaped with Java's plain and scientific rules.
fn java_float_text(value: f32) -> Vec<u8> {
    if value.is_nan() {
        return b"NaN".to_vec();
    }
    if value.is_infinite() {
        return if value.is_sign_negative() {
            b"-Infinity".to_vec()
        } else {
            b"Infinity".to_vec()
        };
    }
    let rendered = format!("{}", value);
    java_number_text(&rendered)
}

/// Java `Double.toString` text from the shortest round-trip decimal that
/// core formatting produces, shaped with Java's plain and scientific rules.
fn java_double_text(value: f64) -> Vec<u8> {
    if value.is_nan() {
        return b"NaN".to_vec();
    }
    if value.is_infinite() {
        return if value.is_sign_negative() {
            b"-Infinity".to_vec()
        } else {
            b"Infinity".to_vec()
        };
    }
    let rendered = format!("{}", value);
    java_number_text(&rendered)
}

/// Reshapes a Rust decimal rendering into Java's Float/Double text form:
/// `0.0` and `-0.0` for zero, plain decimal when the exponent is from -3 to
/// 6, and `d.dddEexp` otherwise.
fn java_number_text(rendered: &str) -> Vec<u8> {
    let (negative, unsigned) = match rendered.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, rendered),
    };
    if unsigned == "0" {
        return if negative {
            b"-0.0".to_vec()
        } else {
            b"0.0".to_vec()
        };
    }
    let mut digits = Vec::new();
    let mut integer_digits = 0usize;
    let mut in_fraction = false;
    for byte in unsigned.bytes() {
        if byte == b'.' {
            in_fraction = true;
        } else {
            if !in_fraction {
                integer_digits += 1;
            }
            digits.push(byte);
        }
    }
    let first_nonzero = digits.iter().position(|byte| *byte != b'0').unwrap_or(0);
    let exponent = integer_digits as i32 - first_nonzero as i32 - 1;
    let mut significant = digits[first_nonzero..].to_vec();
    while significant.len() > 1 && significant[significant.len() - 1] == b'0' {
        significant.pop();
    }
    let mut text = Vec::new();
    if negative {
        text.push(b'-');
    }
    if (-3..7).contains(&exponent) {
        if exponent >= 0 {
            let integer_len = exponent as usize + 1;
            for index in 0..integer_len {
                text.push(match significant.get(index) {
                    Some(byte) => *byte,
                    None => b'0',
                });
            }
            text.push(b'.');
            if significant.len() > integer_len {
                text.extend_from_slice(&significant[integer_len..]);
            } else {
                text.push(b'0');
            }
        } else {
            text.extend_from_slice(b"0.");
            for _ in 0..(-exponent - 1) {
                text.push(b'0');
            }
            text.extend_from_slice(&significant);
        }
    } else {
        text.push(significant[0]);
        text.push(b'.');
        if significant.len() > 1 {
            text.extend_from_slice(&significant[1..]);
        } else {
            text.push(b'0');
        }
        text.push(b'E');
        if exponent < 0 {
            text.push(b'-');
        }
        let mut magnitude = exponent.unsigned_abs();
        let mut power = Vec::new();
        if magnitude == 0 {
            power.push(b'0');
        }
        while magnitude > 0 {
            power.push(b'0' + (magnitude % 10) as u8);
            magnitude /= 10;
        }
        power.reverse();
        text.extend_from_slice(&power);
    }
    text
}

/// Java `Float.parseFloat` / `Double.parseDouble` over MUTF-8 text. Trims
/// spaces, accepts a numeric sign, `NaN`, `Infinity`, a decimal literal and
/// an optional `f`/`F`/`d`/`D` suffix; invalid text returns `None`.
fn parse_java_float_bits(bytes: &[u8], double: bool) -> Option<u64> {
    let mut start = 0usize;
    let mut end = bytes.len();
    while start < end && bytes[start] <= b' ' {
        start += 1;
    }
    while end > start && bytes[end - 1] <= b' ' {
        end -= 1;
    }
    let text = core::str::from_utf8(&bytes[start..end]).ok()?;
    if text.is_empty() {
        return None;
    }
    let (negative, unsigned) = match text.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => match text.strip_prefix('+') {
            Some(rest) => (false, rest),
            None => (false, text),
        },
    };
    if unsigned == "NaN" {
        return Some(if double {
            0x7ff8_0000_0000_0000
        } else {
            0x7fc0_0000
        });
    }
    if unsigned == "Infinity" {
        if double {
            return Some(if negative {
                0xfff0_0000_0000_0000
            } else {
                0x7ff0_0000_0000_0000
            });
        }
        return Some(if negative { 0xff80_0000 } else { 0x7f80_0000 });
    }
    let trimmed = unsigned
        .strip_suffix('f')
        .or_else(|| unsigned.strip_suffix('F'))
        .or_else(|| unsigned.strip_suffix('d'))
        .or_else(|| unsigned.strip_suffix('D'))
        .unwrap_or(unsigned);
    if trimmed.is_empty() || !valid_java_decimal(trimmed) {
        return None;
    }
    if double {
        let magnitude: f64 = trimmed.parse().ok()?;
        let value = if negative { -magnitude } else { magnitude };
        Some(value.to_bits())
    } else {
        let magnitude: f32 = trimmed.parse().ok()?;
        let value = if negative { -magnitude } else { magnitude };
        Some(value.to_bits() as u64)
    }
}

/// True for Java's plain decimal float grammar: digits, an optional point
/// with more digits, and an optional exponent with at least one digit.
fn valid_java_decimal(text: &str) -> bool {
    let bytes = text.as_bytes();
    let mut index = 0usize;
    let mut digits = 0usize;
    while index < bytes.len() && bytes[index].is_ascii_digit() {
        index += 1;
        digits += 1;
    }
    if index < bytes.len() && bytes[index] == b'.' {
        index += 1;
        while index < bytes.len() && bytes[index].is_ascii_digit() {
            index += 1;
            digits += 1;
        }
    }
    if digits == 0 {
        return false;
    }
    if index < bytes.len() && (bytes[index] == b'e' || bytes[index] == b'E') {
        index += 1;
        if index < bytes.len() && (bytes[index] == b'+' || bytes[index] == b'-') {
            index += 1;
        }
        let mut exponent_digits = 0usize;
        while index < bytes.len() && bytes[index].is_ascii_digit() {
            index += 1;
            exponent_digits += 1;
        }
        if exponent_digits == 0 {
            return false;
        }
    }
    index == bytes.len()
}

/// Java's `Character.isWhitespace(int)` for one UTF-16 code unit: the control
/// whitespace characters, the Unicode space separators except the three
/// non-breaking spaces (U+00A0, U+2007, U+202F), and the line and paragraph
/// separators. Used by `String.strip`, `stripLeading`, `stripTrailing` and
/// `isBlank`.
fn is_java_whitespace(unit: u16) -> bool {
    matches!(
        unit,
        0x0009..=0x000D
            | 0x001C..=0x001F
            | 0x0020
            | 0x1680
            | 0x2000..=0x2006
            | 0x2008..=0x200A
            | 0x2028
            | 0x2029
            | 0x205F
            | 0x3000
    )
}

/// Code point argument for a `Character` classification call. A `char`
/// overload uses the low 16 bits. An `int` overload rejects values outside
/// the Unicode range with `IllegalArgumentException`, as Java does.
fn character_code_point(args: &[u64], int_overload: bool) -> Result<u32, DalvikError> {
    if int_overload {
        let cp = args[0] as u32;
        if cp > 0x10ffff {
            Err(DalvikError::IllegalArgument)
        } else {
            Ok(cp)
        }
    } else {
        Ok(args[0] as u32 & 0xffff)
    }
}

/// Simple one-code-point case mapping for `Character.toUpperCase(int)` and
/// `Character.toLowerCase(int)`. Multi-point expansions stay unchanged.
fn code_point_case(cp: u32, upper: bool) -> u32 {
    let mapped = if upper {
        crate::experimental::case_map::upper(cp)
    } else {
        crate::experimental::case_map::lower(cp)
    };
    match mapped {
        Some(value) if value.len == 1 => value.units[0],
        _ => cp,
    }
}

/// True when parameter `index` of an external call has descriptor `expected`.
fn char_param_is(data: &[u8], params: &[u32], index: usize, expected: &[u8]) -> bool {
    match params.get(index) {
        Some(&type_idx) => dex::type_descriptor(data, type_idx)
            .map(|descriptor| descriptor == expected)
            .unwrap_or(false),
        None => false,
    }
}

/// One-code-unit Unicode case mapping for `Character.toUpperCase(char)` and
/// `Character.toLowerCase(char)`. Multi-unit expansions stay unchanged, as
/// in Java's `char` overloads.
fn simple_char_case(unit: u16, upper: bool) -> u16 {
    let cp = unit as u32;
    let mapped = if upper {
        crate::experimental::case_map::upper(cp)
    } else {
        crate::experimental::case_map::lower(cp)
    };
    match mapped {
        Some(value) if value.len == 1 && value.units[0] <= 0xFFFF => value.units[0] as u16,
        _ => unit,
    }
}

/// Java `Character.digit(int, int)` for a valid radix: Unicode decimal
/// digits first, then ASCII letters `a`-`z` and `A`-`Z`. Returns -1 when the
/// value is not below the radix.
fn character_digit(cp: u32, radix: u32) -> i32 {
    let value = if crate::experimental::char_map::is_digit(cp) {
        match crate::experimental::char_map::digit_value(cp) {
            Some(digit) => digit,
            None => return -1,
        }
    } else if (b'a' as u32..=b'z' as u32).contains(&cp) {
        cp - b'a' as u32 + 10
    } else if (b'A' as u32..=b'Z' as u32).contains(&cp) {
        cp - b'A' as u32 + 10
    } else {
        return -1;
    };
    if value < radix {
        value as i32
    } else {
        -1
    }
}

/// Case fold for String case-insensitive comparisons. Uses the Unicode
/// lowercase mapping when it stays inside one UTF-16 code unit.
fn fold_unit(unit: u16) -> u16 {
    match crate::experimental::case_map::lower(unit as u32) {
        Some(mapped) if mapped.len == 1 && mapped.units[0] <= 0xFFFF => mapped.units[0] as u16,
        _ => unit,
    }
}

/// Appends one Unicode code point as UTF-16 code units.
fn push_code_point(units: &mut Vec<u16>, cp: u32) {
    if cp <= 0xFFFF {
        units.push(cp as u16);
    } else {
        let adjusted = cp - 0x10000;
        units.push((0xD800 + (adjusted >> 10)) as u16);
        units.push((0xDC00 + (adjusted & 0x3FF)) as u16);
    }
}

/// Converts MUTF-8 text with full Unicode case mapping (no locale rules).
fn case_convert_text(bytes: &[u8], upper: bool) -> Vec<u8> {
    let units = mutf8_utf16_units(bytes);
    let mut out = Vec::new();
    let mut index = 0usize;
    while index < units.len() {
        let first = units[index] as u32;
        let (cp, advance) = if (0xD800..=0xDBFF).contains(&first) && index + 1 < units.len() {
            let second = units[index + 1] as u32;
            if (0xDC00..=0xDFFF).contains(&second) {
                (0x10000 + ((first - 0xD800) << 10) + (second - 0xDC00), 2)
            } else {
                (first, 1)
            }
        } else {
            (first, 1)
        };
        let mapped = if upper {
            crate::experimental::case_map::upper(cp)
        } else {
            crate::experimental::case_map::lower(cp)
        };
        match mapped {
            Some(mapped) => {
                for slot in 0..mapped.len as usize {
                    push_code_point(&mut out, mapped.units[slot]);
                }
            }
            None => out.extend_from_slice(&units[index..index + advance]),
        }
        index += advance;
    }
    mutf8_from_units(&out)
}

/// Returns the normalized language subtag of a Locale tag (`en-US` -> `en`).
fn locale_language(tag: &[u8]) -> Vec<u8> {
    let end = tag.iter().position(|byte| *byte == b'-').unwrap_or(tag.len());
    tag[..end].to_vec()
}

/// Builds a normalized Locale tag from a language and an optional country.
/// Language is lowercase, country is uppercase, and an empty country is
/// omitted (root is the empty tag).
fn normalize_locale_tag(language: &[u8], country: &[u8]) -> Vec<u8> {
    let mut tag = Vec::new();
    for byte in language {
        if byte.is_ascii_alphabetic() {
            tag.push(byte.to_ascii_lowercase());
        }
    }
    let mut region = Vec::new();
    for byte in country {
        if byte.is_ascii_alphanumeric() {
            region.push(byte.to_ascii_uppercase());
        }
    }
    if locale_language(&tag) == b"und" && tag.len() == 3 && region.is_empty() {
        return tag;
    }
    if !region.is_empty() {
        if !tag.is_empty() {
            tag.push(b'-');
        }
        tag.extend_from_slice(&region);
    }
    tag
}

/// Parses a BCP 47-style language tag for `Locale.forLanguageTag`.
fn parse_language_tag(input: &[u8]) -> Vec<u8> {
    if input.is_empty() {
        return Vec::new();
    }
    let mut parts = input.split(|byte| *byte == b'-');
    let language = parts.next().unwrap_or(b"");
    let valid_language = (language.len() == 2 || language.len() == 3)
        && language.iter().all(|byte| byte.is_ascii_alphabetic());
    if !valid_language {
        return b"und".to_vec();
    }
    let mut lower = Vec::new();
    for byte in language {
        lower.push(byte.to_ascii_lowercase());
    }
    let mut region = Vec::new();
    for part in parts {
        if part.len() == 2 && part.iter().all(|byte| byte.is_ascii_alphabetic()) {
            region.clear();
            for byte in part {
                region.push(byte.to_ascii_uppercase());
            }
            break;
        }
    }
    normalize_locale_tag(&lower, &region)
}

/// Static `java.util.Locale` constants served by the bridge.
fn locale_static_tag(name: &[u8]) -> Option<&'static [u8]> {
    Some(match name {
        b"ROOT" => b"".as_slice(),
        b"ENGLISH" => b"en".as_slice(),
        b"FRENCH" => b"fr".as_slice(),
        b"GERMAN" => b"de".as_slice(),
        b"ITALIAN" => b"it".as_slice(),
        b"JAPANESE" => b"ja".as_slice(),
        b"KOREAN" => b"ko".as_slice(),
        b"CHINESE" => b"zh".as_slice(),
        b"SIMPLIFIED_CHINESE" | b"CHINA" | b"PRC" => b"zh-CN".as_slice(),
        b"TRADITIONAL_CHINESE" | b"TAIWAN" => b"zh-TW".as_slice(),
        b"FRANCE" => b"fr-FR".as_slice(),
        b"GERMANY" => b"de-DE".as_slice(),
        b"ITALY" => b"it-IT".as_slice(),
        b"JAPAN" => b"ja-JP".as_slice(),
        b"KOREA" => b"ko-KR".as_slice(),
        b"UK" => b"en-GB".as_slice(),
        b"US" => b"en-US".as_slice(),
        b"CANADA" => b"en-CA".as_slice(),
        b"CANADA_FRENCH" => b"fr-CA".as_slice(),
        _ => return None,
    })
}

/// True when Unicode gives the code point a case mapping, which is the
/// practical approximation of the Cased property used by the Greek final
/// sigma rule.
fn is_cased_cp(cp: u32) -> bool {
    for mapped in [
        crate::experimental::case_map::lower(cp),
        crate::experimental::case_map::upper(cp),
    ] {
        if let Some(mapped) = mapped {
            for slot in 0..mapped.len as usize {
                if mapped.units[slot] != cp {
                    return true;
                }
            }
        }
    }
    false
}

/// Approximate Unicode Case_Ignorable for the contextual Greek final sigma
/// rule: combining marks, format characters, modifier letters and modifier
/// symbols.
fn is_case_ignorable_cp(cp: u32) -> bool {
    matches!(
        cp,
        0x0027
            | 0x00AD
            | 0x0300..=0x036F
            | 0x0483..=0x0489
            | 0x0591..=0x05BD
            | 0x05BF
            | 0x05C1..=0x05C2
            | 0x05C4..=0x05C5
            | 0x05C7
            | 0x0610..=0x061A
            | 0x064B..=0x065F
            | 0x0670
            | 0x06D6..=0x06DC
            | 0x06DF..=0x06E4
            | 0x06E7..=0x06E8
            | 0x06EA..=0x06ED
            | 0x0711
            | 0x0730..=0x074A
            | 0x07A6..=0x07B0
            | 0x0816..=0x0819
            | 0x081B..=0x0823
            | 0x0825..=0x0827
            | 0x0829..=0x082D
            | 0x0859..=0x085B
            | 0x08D3..=0x08E1
            | 0x08E3..=0x0903
            | 0x093A..=0x093C
            | 0x093E..=0x094F
            | 0x0951..=0x0957
            | 0x0962..=0x0963
            | 0x0981..=0x0983
            | 0x09BC
            | 0x09BE..=0x09C4
            | 0x09C7..=0x09C8
            | 0x09CB..=0x09CD
            | 0x09D7
            | 0x09E2..=0x09E3
            | 0x0A01..=0x0A03
            | 0x0A3C
            | 0x0A3E..=0x0A42
            | 0x0A47..=0x0A48
            | 0x0A4B..=0x0A4D
            | 0x0A51
            | 0x0A70..=0x0A71
            | 0x0A75
            | 0x0A81..=0x0A83
            | 0x0ABC
            | 0x0ABE..=0x0AC5
            | 0x0AC7..=0x0AC9
            | 0x0ACB..=0x0ACD
            | 0x0AE2..=0x0AE3
            | 0x0B01..=0x0B03
            | 0x0B3C
            | 0x0B3E..=0x0B44
            | 0x0B47..=0x0B48
            | 0x0B4B..=0x0B4D
            | 0x0B56..=0x0B57
            | 0x0B62..=0x0B63
            | 0x0B82
            | 0x0BBE..=0x0BC2
            | 0x0BC6..=0x0BC8
            | 0x0BCA..=0x0BCD
            | 0x0BD7
            | 0x0C00..=0x0C04
            | 0x0C3E..=0x0C44
            | 0x0C46..=0x0C48
            | 0x0C4A..=0x0C4D
            | 0x0C55..=0x0C56
            | 0x0C62..=0x0C63
            | 0x0C81..=0x0C83
            | 0x0CBC
            | 0x0CBE..=0x0CC4
            | 0x0CC6..=0x0CC8
            | 0x0CCA..=0x0CCD
            | 0x0CD5..=0x0CD6
            | 0x0CE2..=0x0CE3
            | 0x0D00..=0x0D03
            | 0x0D3B..=0x0D3C
            | 0x0D3E..=0x0D44
            | 0x0D46..=0x0D48
            | 0x0D4A..=0x0D4D
            | 0x0D57
            | 0x0D62..=0x0D63
            | 0x0D82..=0x0D83
            | 0x0DCA
            | 0x0DCF..=0x0DD4
            | 0x0DD6
            | 0x0DD8..=0x0DDF
            | 0x0DF2..=0x0DF3
            | 0x0E31
            | 0x0E34..=0x0E3A
            | 0x0E47..=0x0E4E
            | 0x0EB1
            | 0x0EB4..=0x0EBC
            | 0x0EC8..=0x0ECD
            | 0x0F18..=0x0F19
            | 0x0F35
            | 0x0F37
            | 0x0F39
            | 0x0F3E..=0x0F3F
            | 0x0F71..=0x0F84
            | 0x0F86..=0x0F87
            | 0x0F8D..=0x0F97
            | 0x0F99..=0x0FBC
            | 0x0FC6
            | 0x102B..=0x103E
            | 0x1056..=0x1059
            | 0x105E..=0x1060
            | 0x1062..=0x1064
            | 0x1067..=0x106D
            | 0x1071..=0x1074
            | 0x1082..=0x108D
            | 0x108F
            | 0x109A..=0x109D
            | 0x135D..=0x135F
            | 0x1712..=0x1714
            | 0x1732..=0x1734
            | 0x1752..=0x1753
            | 0x1772..=0x1773
            | 0x17B4..=0x17D3
            | 0x17DD
            | 0x180B..=0x180E
            | 0x1885..=0x1886
            | 0x18A9
            | 0x1920..=0x192B
            | 0x1930..=0x193B
            | 0x1A17..=0x1A1B
            | 0x1A55..=0x1A5E
            | 0x1A60..=0x1A7C
            | 0x1A7F
            | 0x1AB0..=0x1AFF
            | 0x1B00..=0x1B04
            | 0x1B34..=0x1B44
            | 0x1B6B..=0x1B73
            | 0x1B80..=0x1B82
            | 0x1BA1..=0x1BAD
            | 0x1BE6..=0x1BF3
            | 0x1C24..=0x1C37
            | 0x1CD0..=0x1CD2
            | 0x1CD4..=0x1CE8
            | 0x1CED
            | 0x1CF2..=0x1CF4
            | 0x1CF7..=0x1CF9
            | 0x1DC0..=0x1DFF
            | 0x200B..=0x200F
            | 0x2019
            | 0x2024
            | 0x202A..=0x202E
            | 0x2060..=0x206F
            | 0x20D0..=0x20F0
            | 0x2CEF..=0x2CF1
            | 0x2D7F
            | 0x2DE0..=0x2DFF
            | 0x302A..=0x302F
            | 0x3099..=0x309A
            | 0xA66F..=0xA672
            | 0xA674..=0xA67D
            | 0xA69E..=0xA69F
            | 0xA6F0..=0xA6F1
            | 0xA802
            | 0xA806
            | 0xA80B
            | 0xA823..=0xA827
            | 0xA880..=0xA881
            | 0xA8B4..=0xA8C5
            | 0xA8E0..=0xA8F1
            | 0xA926..=0xA92D
            | 0xA947..=0xA953
            | 0xA980..=0xA983
            | 0xA9B3..=0xA9C0
            | 0xA9E5
            | 0xAA29..=0xAA36
            | 0xAA43
            | 0xAA4C..=0xAA4D
            | 0xAA7B..=0xAA7D
            | 0xAAB0
            | 0xAAB2..=0xAAB4
            | 0xAAB7..=0xAAB8
            | 0xAABE..=0xAABF
            | 0xAAC1
            | 0xAAEB..=0xAAEF
            | 0xAAF5..=0xAAF6
            | 0xABE3..=0xABEA
            | 0xABEC..=0xABED
            | 0xFB1E
            | 0xFE00..=0xFE0F
            | 0xFE20..=0xFE2F
            | 0xFE63
            | 0xFEFF
            | 0xFF07
            | 0xFF9E..=0xFF9F
            | 0x101FD
            | 0x102E0
            | 0x10376..=0x1037A
            | 0x10A01..=0x10A0F
            | 0x10A38..=0x10A3F
            | 0x10AE5..=0x10AE6
            | 0x11000..=0x11002
            | 0x11038..=0x11046
            | 0x1107F..=0x11082
            | 0x110B0..=0x110BA
            | 0x11100..=0x11102
            | 0x11127..=0x11134
            | 0x11173
            | 0x11180..=0x11182
            | 0x111B3..=0x111C0
            | 0x1122C..=0x11235
            | 0x112DF..=0x112EA
            | 0x11300..=0x11303
            | 0x1133C
            | 0x1133E..=0x11344
            | 0x11347..=0x11348
            | 0x1134B..=0x1134D
            | 0x11357
            | 0x11362..=0x11363
            | 0x11366..=0x1136C
            | 0x11370..=0x11374
            | 0x114B0..=0x114C3
            | 0x115AF..=0x115B5
            | 0x115B8..=0x115C0
            | 0x115DC..=0x115DD
            | 0x11630..=0x11640
            | 0x116AB..=0x116B7
            | 0x1171D..=0x1172B
            | 0x11A01..=0x11A0A
            | 0x11A33..=0x11A39
            | 0x11A3B..=0x11A3E
            | 0x11A47
            | 0x11A51..=0x11A5B
            | 0x11A8A..=0x11A99
            | 0x11C2F..=0x11C36
            | 0x11C38..=0x11C3F
            | 0x11C92..=0x11CA7
            | 0x11CA9..=0x11CB6
            | 0x11D31..=0x11D36
            | 0x11D3A
            | 0x11D3C..=0x11D3D
            | 0x11D3F..=0x11D45
            | 0x11D47
            | 0x11D8A..=0x11D97
            | 0x16AF0..=0x16AF4
            | 0x16B30..=0x16B36
            | 0x16F51..=0x16F92
            | 0x1BC9D..=0x1BC9E
            | 0x1BCA0..=0x1BCA3
            | 0x1D165..=0x1D169
            | 0x1D16D..=0x1D182
            | 0x1D185..=0x1D18B
            | 0x1D1AA..=0x1D1AD
            | 0x1D242..=0x1D244
            | 0x1DA00..=0x1DA36
            | 0x1DA3B..=0x1DA6C
            | 0x1DA75
            | 0x1DA84
            | 0x1DA9B..=0x1DA9F
            | 0x1DAA1..=0x1DAAF
            | 0x1E8D0..=0x1E8D6
            | 0xE0001
            | 0xE0020..=0xE007F
            | 0xE0100..=0xE01EF
    )
}

/// Converts MUTF-8 text with Java's locale-sensitive case rules for
/// Turkish/Azeri, Greek and Lithuanian; other locales use the standard full
/// Unicode mapping.
fn case_convert_text_locale(bytes: &[u8], upper: bool, language: &[u8]) -> Vec<u8> {
    let units = mutf8_utf16_units(bytes);
    let mut cps: Vec<(u32, usize)> = Vec::new();
    let mut index = 0usize;
    while index < units.len() {
        let first = units[index] as u32;
        if (0xD800..=0xDBFF).contains(&first) && index + 1 < units.len() {
            let second = units[index + 1] as u32;
            if (0xDC00..=0xDFFF).contains(&second) {
                cps.push((0x10000 + ((first - 0xD800) << 10) + (second - 0xDC00), 2));
                index += 2;
                continue;
            }
        }
        cps.push((first, 1));
        index += 1;
    }
    let turkic = language == b"tr" || language == b"az";
    let greek = language == b"el";
    let lithuanian = language == b"lt";
    let mut out = Vec::new();
    let mut position = 0usize;
    while position < cps.len() {
        let cp = cps[position].0;
        let next = cps.get(position + 1).map(|item| item.0);
        let mut mapped: Option<Vec<u32>> = None;
        if !upper && turkic {
            if cp == 0x0049 && next == Some(0x0307) {
                mapped = Some(vec![0x0069]);
                position += 1;
            } else if cp == 0x0049 {
                mapped = Some(vec![0x0131]);
            } else if cp == 0x0130 {
                mapped = Some(vec![0x0069]);
            }
        } else if upper && turkic {
            if cp == 0x0069 {
                mapped = Some(vec![0x0130]);
            }
        } else if !upper && lithuanian {
            let more_above = matches!(next, Some(0x0300..=0x0345));
            match cp {
                0x0049 => {
                    let mut text = vec![0x0069];
                    if more_above {
                        text.push(0x0307);
                    }
                    mapped = Some(text);
                }
                0x004A => {
                    let mut text = vec![0x006A];
                    if more_above {
                        text.push(0x0307);
                    }
                    mapped = Some(text);
                }
                0x012E => {
                    let mut text = vec![0x012F];
                    if more_above {
                        text.push(0x0307);
                    }
                    mapped = Some(text);
                }
                0x00CC => mapped = Some(vec![0x0069, 0x0307, 0x0300]),
                0x00CD => mapped = Some(vec![0x0069, 0x0307, 0x0301]),
                0x0128 => mapped = Some(vec![0x0069, 0x0307, 0x0303]),
                _ => {}
            }
        } else if upper && lithuanian && cp == 0x0307 {
            let previous = if position > 0 {
                Some(cps[position - 1].0)
            } else {
                None
            };
            if previous == Some(0x0049) || previous == Some(0x004A) {
                mapped = Some(Vec::new());
            }
        } else if !upper && greek && cp == 0x03A3 {
            let mut before = None;
            let mut scan = position;
            while scan > 0 {
                scan -= 1;
                let candidate = cps[scan].0;
                if is_case_ignorable_cp(candidate) {
                    continue;
                }
                before = Some(candidate);
                break;
            }
            let mut after_cased = false;
            let mut scan_after = position + 1;
            while scan_after < cps.len() {
                let candidate = cps[scan_after].0;
                if is_case_ignorable_cp(candidate) {
                    scan_after += 1;
                    continue;
                }
                after_cased = is_cased_cp(candidate);
                break;
            }
            let final_sigma = before.map(is_cased_cp).unwrap_or(false) && !after_cased;
            mapped = Some(vec![if final_sigma { 0x03C2 } else { 0x03C3 }]);
        }
        match mapped {
            Some(text) => {
                for item in text {
                    push_code_point(&mut out, item);
                }
            }
            None => {
                let base = if upper {
                    crate::experimental::case_map::upper(cp)
                } else {
                    crate::experimental::case_map::lower(cp)
                };
                match base {
                    Some(mapping) => {
                        for slot in 0..mapping.len as usize {
                            push_code_point(&mut out, mapping.units[slot]);
                        }
                    }
                    None => {
                        for slot in 0..cps[position].1 {
                            let unit_index = cps[..position]
                                .iter()
                                .map(|item| item.1)
                                .sum::<usize>()
                                + slot;
                            out.push(units[unit_index]);
                        }
                    }
                }
            }
        }
        position += 1;
    }
    mutf8_from_units(&out)
}

/// One value read from the argument array of `String.format`.
enum FormatValue {
    Null,
    Text(Vec<u16>),
    Int32(i32),
    Int64(i64),
    Boolean(bool),
    Other,
}

/// One parsed `String.format` conversion, without its argument index.
#[derive(Default)]
struct FormatSpec {
    left: bool,
    zero: bool,
    plus: bool,
    space: bool,
    comma: bool,
    paren: bool,
    alternate: bool,
    width: Option<usize>,
    precision: Option<usize>,
}

impl FormatSpec {
    fn any_flag(&self) -> bool {
        self.left
            || self.zero
            || self.plus
            || self.space
            || self.comma
            || self.paren
            || self.alternate
    }
}

fn ascii_units(bytes: &[u8]) -> Vec<u16> {
    bytes.iter().map(|byte| *byte as u16).collect()
}

fn is_ascii_digit_unit(unit: u16) -> bool {
    (b'0' as u16..=b'9' as u16).contains(&unit)
}

fn parse_decimal_units(units: &[u16]) -> Option<usize> {
    let mut value: usize = 0;
    for unit in units {
        if !is_ascii_digit_unit(*unit) {
            return None;
        }
        value = value.checked_mul(10)?.checked_add((*unit - b'0' as u16) as usize)?;
    }
    Some(value)
}

/// Writes one formatted field with prefix, digits and suffix, applying width
/// padding by Java's rules: left justifier, zero fill after the prefix, or
/// spaces before the prefix. Refuses output above the runtime string limit.
fn format_append(
    out: &mut Vec<u16>,
    prefix: &[u16],
    digits: &[u16],
    suffix: &[u16],
    width: Option<usize>,
    left: bool,
    zero: bool,
) -> Result<(), DalvikError> {
    let total = prefix.len() + digits.len() + suffix.len();
    let padding = width.unwrap_or(0).saturating_sub(total);
    if out.len() + total + padding > MAX_STRING_BYTES {
        return Err(DalvikError::OutOfMemory);
    }
    if left {
        out.extend_from_slice(prefix);
        out.extend_from_slice(digits);
        out.extend_from_slice(suffix);
        for _ in 0..padding {
            out.push(b' ' as u16);
        }
    } else if zero {
        out.extend_from_slice(prefix);
        for _ in 0..padding {
            out.push(b'0' as u16);
        }
        out.extend_from_slice(digits);
        out.extend_from_slice(suffix);
    } else {
        for _ in 0..padding {
            out.push(b' ' as u16);
        }
        out.extend_from_slice(prefix);
        out.extend_from_slice(digits);
        out.extend_from_slice(suffix);
    }
    Ok(())
}

fn numeric_digits_units(mut value: u64, radix: u32, uppercase: bool) -> Vec<u16> {
    if value == 0 {
        return vec![b'0' as u16];
    }
    let mut digits: Vec<u16> = Vec::new();
    let base = radix as u64;
    while value > 0 {
        let remainder = (value % base) as u8;
        value /= base;
        let digit = if remainder < 10 {
            b'0' + remainder
        } else if uppercase {
            b'A' + remainder - 10
        } else {
            b'a' + remainder - 10
        };
        digits.push(digit as u16);
    }
    digits.reverse();
    digits
}

fn group_decimal_units(digits: Vec<u16>) -> Vec<u16> {
    if digits.len() <= 3 {
        return digits;
    }
    let mut grouped: Vec<u16> = Vec::with_capacity(digits.len() + digits.len() / 3);
    let length = digits.len();
    for (index, digit) in digits.iter().enumerate() {
        if index > 0 && (length - index) % 3 == 0 {
            grouped.push(b',' as u16);
        }
        grouped.push(*digit);
    }
    grouped
}

/// The descriptor a runtime fault would have as a Java exception, or `None`
/// when the fault is a VM limit and not a Java exception.
fn push_hex_upper(bytes: &mut Vec<u8>, mut value: u32) {
    if value == 0 {
        bytes.push(b'0');
        return;
    }
    let mut digits = [0u8; 8];
    let mut count = 0usize;
    while value > 0 {
        let digit = (value & 0xF) as u8;
        digits[count] = if digit < 10 {
            b'0' + digit
        } else {
            b'A' + digit - 10
        };
        count += 1;
        value >>= 4;
    }
    for index in (0..count).rev() {
        bytes.push(digits[index]);
    }
}

fn push_decimal_padded(bytes: &mut Vec<u8>, value: usize, width: usize) {
    let mut digits = [0u8; 8];
    let mut count = 0usize;
    let mut rest = value;
    loop {
        digits[count] = b'0' + (rest % 10) as u8;
        count += 1;
        rest /= 10;
        if rest == 0 {
            break;
        }
    }
    while count < width {
        digits[count] = b'0';
        count += 1;
    }
    for index in (0..count).rev() {
        bytes.push(digits[index]);
    }
}

const CJK_UNIFIED_RANGES: &[(u32, u32)] = &[
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0x20000, 0x2A6DF),
    (0x2A700, 0x2B739),
    (0x2B740, 0x2B81D),
    (0x2B820, 0x2CEA1),
    (0x2CEB0, 0x2EBE0),
    (0x30000, 0x3134A),
    (0x31350, 0x323AF),
];

const CJK_COMPATIBILITY_RANGES: &[(u32, u32)] = &[
    (0xF900, 0xFA6D),
    (0xFA70, 0xFAD9),
    (0x2F800, 0x2FA1D),
];

/// Algorithmic Unicode character names Java derives without a name table:
/// Hangul syllables, CJK unified and compatibility ideographs, Tangut
/// components, Khitan small script characters and Nushu characters. Other
/// code points return `None`, which the bridge refuses instead of guessing.
fn algorithmic_character_name(cp: u32) -> Option<Vec<u8>> {
    const HANGUL_L: [&[u8]; 19] = [
        b"G", b"GG", b"N", b"D", b"DD", b"R", b"M", b"B", b"BB", b"S", b"SS", b"", b"J",
        b"JJ", b"C", b"K", b"T", b"P", b"H",
    ];
    const HANGUL_V: [&[u8]; 21] = [
        b"A", b"AE", b"YA", b"YAE", b"EO", b"E", b"YEO", b"YE", b"O", b"WA", b"WAE",
        b"OE", b"YO", b"U", b"WEO", b"WE", b"WI", b"YU", b"EU", b"YI", b"I",
    ];
    const HANGUL_T: [&[u8]; 28] = [
        b"", b"G", b"GG", b"GS", b"N", b"NJ", b"NH", b"D", b"L", b"LG", b"LM", b"LB",
        b"LS", b"LT", b"LP", b"LH", b"M", b"B", b"BS", b"S", b"SS", b"NG", b"J", b"C",
        b"K", b"T", b"P", b"H",
    ];
    if (0xAC00..=0xD7A3).contains(&cp) {
        let index = (cp - 0xAC00) as usize;
        let mut out = b"HANGUL SYLLABLE ".to_vec();
        out.extend_from_slice(HANGUL_L[index / 588]);
        out.extend_from_slice(HANGUL_V[(index % 588) / 28]);
        out.extend_from_slice(HANGUL_T[index % 28]);
        return Some(out);
    }
    for (start, end) in CJK_UNIFIED_RANGES {
        if (*start..=*end).contains(&cp) {
            let mut out = b"CJK UNIFIED IDEOGRAPH-".to_vec();
            push_hex_upper(&mut out, cp);
            return Some(out);
        }
    }
    for (start, end) in CJK_COMPATIBILITY_RANGES {
        if (*start..=*end).contains(&cp) {
            let mut out = b"CJK COMPATIBILITY IDEOGRAPH-".to_vec();
            push_hex_upper(&mut out, cp);
            return Some(out);
        }
    }
    if (0x18800..=0x18AFF).contains(&cp) {
        let mut out = b"TANGUT COMPONENT-".to_vec();
        push_decimal_padded(&mut out, (cp - 0x18800) as usize + 1, 3);
        return Some(out);
    }
    if (0x18B00..=0x18CD5).contains(&cp) {
        let mut out = b"KHITAN SMALL SCRIPT CHARACTER-".to_vec();
        push_hex_upper(&mut out, cp);
        return Some(out);
    }
    if (0x1B170..=0x1B2FB).contains(&cp) {
        let mut out = b"NUSHU CHARACTER-".to_vec();
        push_hex_upper(&mut out, cp);
        return Some(out);
    }
    None
}

fn runtime_exception_descriptor(error: &DalvikError) -> Option<&'static [u8]> {
    match error {
                    DalvikError::DivideByZero | DalvikError::ArithmeticOverflow => {
                Some(b"Ljava/lang/ArithmeticException;")
            }
        DalvikError::ArrayIndexOutOfBounds => {
            Some(b"Ljava/lang/ArrayIndexOutOfBoundsException;")
        }
        DalvikError::NullReference => Some(b"Ljava/lang/NullPointerException;"),
                    DalvikError::NegativeArrayLength => Some(b"Ljava/lang/NegativeArraySizeException;"),
            DalvikError::ClassCast => Some(b"Ljava/lang/ClassCastException;"),
            DalvikError::ArrayStore => Some(b"Ljava/lang/ArrayStoreException;"),
            DalvikError::MonitorUnderflow => {
                Some(b"Ljava/lang/IllegalMonitorStateException;")
            }
            DalvikError::StringIndexOutOfBounds => {
                Some(b"Ljava/lang/StringIndexOutOfBoundsException;")
            }
            DalvikError::IndexOutOfBounds => {
                Some(b"Ljava/lang/IndexOutOfBoundsException;")
            }
            DalvikError::IllegalArgument => {
                Some(b"Ljava/lang/IllegalArgumentException;")
            }
            DalvikError::UnsupportedEncoding => {
                Some(b"Ljava/io/UnsupportedEncodingException;")
            }
            DalvikError::UnsupportedCharset => {
                Some(b"Ljava/nio/charset/UnsupportedCharsetException;")
            }
            DalvikError::IllegalCharsetName => {
                Some(b"Ljava/nio/charset/IllegalCharsetNameException;")
            }
            DalvikError::OutOfMemory => Some(b"Ljava/lang/OutOfMemoryError;"),
            DalvikError::NumberFormat => Some(b"Ljava/lang/NumberFormatException;"),
            DalvikError::UnsupportedOperation => {
                Some(b"Ljava/lang/UnsupportedOperationException;")
            }
            DalvikError::NoSuchElement => Some(b"Ljava/util/NoSuchElementException;"),
            _ => None,
    }
}

/// Decodes UTF-8 bytes into UTF-16 code units, replacing malformed input
/// with U+FFFD, as Java's UTF-8 decoder does.
fn utf8_bytes_to_utf16_units(bytes: &[u8]) -> Vec<u16> {
    let mut units = Vec::new();
    let mut index = 0usize;
    while index < bytes.len() {
        let first = bytes[index];
        if first < 0x80 {
            units.push(first as u16);
            index += 1;
        } else if first & 0xE0 == 0xC0 && index + 1 < bytes.len() {
            let second = bytes[index + 1];
            let value = ((first & 0x1F) as u16) << 6 | (second & 0x3F) as u16;
            if second & 0xC0 == 0x80 && value >= 0x80 {
                units.push(value);
                index += 2;
            } else {
                units.push(0xFFFD);
                index += 1;
            }
        } else if first & 0xF0 == 0xE0 && index + 2 < bytes.len() {
            let second = bytes[index + 1];
            let third = bytes[index + 2];
            let value = ((first & 0x0F) as u16) << 12
                | ((second & 0x3F) as u16) << 6
                | (third & 0x3F) as u16;
            if second & 0xC0 == 0x80
                && third & 0xC0 == 0x80
                && value >= 0x800
                && !(0xD800..=0xDFFF).contains(&value)
            {
                units.push(value);
                index += 3;
            } else {
                units.push(0xFFFD);
                index += 1;
            }
        } else if first & 0xF8 == 0xF0 && index + 3 < bytes.len() {
            let second = bytes[index + 1];
            let third = bytes[index + 2];
            let fourth = bytes[index + 3];
            let value = ((first & 0x07) as u32) << 18
                | ((second & 0x3F) as u32) << 12
                | ((third & 0x3F) as u32) << 6
                | (fourth & 0x3F) as u32;
            if second & 0xC0 == 0x80
                && third & 0xC0 == 0x80
                && fourth & 0xC0 == 0x80
                && (0x10000..=0x10FFFF).contains(&value)
            {
                let adjusted = value - 0x10000;
                units.push((0xD800 + (adjusted >> 10)) as u16);
                units.push((0xDC00 + (adjusted & 0x3FF)) as u16);
                index += 4;
            } else {
                units.push(0xFFFD);
                index += 1;
            }
        } else {
            units.push(0xFFFD);
            index += 1;
        }
    }
    units
}

/// Encodes UTF-16 code units as UTF-8 bytes, replacing an unpaired surrogate
/// with `?`, as Java's UTF-8 encoder does.
fn utf16_units_to_utf8(units: &[u16]) -> Vec<u8> {
    let mut out = Vec::new();
    let mut index = 0usize;
    while index < units.len() {
        let unit = units[index];
        if (0xD800..=0xDBFF).contains(&unit)
            && index + 1 < units.len()
            && (0xDC00..=0xDFFF).contains(&units[index + 1])
        {
            let adjusted =
                (((unit as u32) - 0xD800) << 10) | ((units[index + 1] as u32) - 0xDC00);
            let value = adjusted + 0x10000;
            out.push(0xF0 | (value >> 18) as u8);
            out.push(0x80 | ((value >> 12) & 0x3F) as u8);
            out.push(0x80 | ((value >> 6) & 0x3F) as u8);
            out.push(0x80 | (value & 0x3F) as u8);
            index += 2;
        } else if (0xD800..=0xDFFF).contains(&unit) {
            out.push(b'?');
            index += 1;
        } else if unit < 0x80 {
            out.push(unit as u8);
            index += 1;
        } else if unit < 0x800 {
            out.push(0xC0 | (unit >> 6) as u8);
            out.push(0x80 | (unit & 0x3F) as u8);
            index += 1;
        } else {
            out.push(0xE0 | (unit >> 12) as u8);
            out.push(0x80 | ((unit >> 6) & 0x3F) as u8);
            out.push(0x80 | (unit & 0x3F) as u8);
            index += 1;
        }
    }
    out
}

/// Charset supported by String byte constructors and `getBytes(String)`.
#[derive(Clone, Copy)]
enum CharsetKind {
    Utf8,
    Ascii,
    Latin1,
    Utf16Be,
    Utf16Le,
    Utf16,
}

fn charset_name_eq(name: &[u8], expected: &[u8]) -> bool {
    if name.len() != expected.len() {
        return false;
    }
    let mut index = 0usize;
    while index < name.len() {
        let mut a = name[index];
        let mut b = expected[index];
        if (b'A'..=b'Z').contains(&a) {
            a += 32;
        }
        if (b'A'..=b'Z').contains(&b) {
            b += 32;
        }
        if a != b {
            return false;
        }
        index += 1;
    }
    true
}

fn parse_charset_name(name: &[u8]) -> Option<CharsetKind> {
    if charset_name_eq(name, b"UTF-8") || charset_name_eq(name, b"UTF8") {
        return Some(CharsetKind::Utf8);
    }
    if charset_name_eq(name, b"US-ASCII") || charset_name_eq(name, b"ASCII") {
        return Some(CharsetKind::Ascii);
    }
    if charset_name_eq(name, b"ISO-8859-1")
        || charset_name_eq(name, b"ISO8859-1")
        || charset_name_eq(name, b"ISO_8859_1")
        || charset_name_eq(name, b"LATIN1")
    {
        return Some(CharsetKind::Latin1);
    }
    if charset_name_eq(name, b"UTF-16BE") || charset_name_eq(name, b"UTF16BE") {
        return Some(CharsetKind::Utf16Be);
    }
    if charset_name_eq(name, b"UTF-16LE") || charset_name_eq(name, b"UTF16LE") {
        return Some(CharsetKind::Utf16Le);
    }
    if charset_name_eq(name, b"UTF-16") || charset_name_eq(name, b"UTF16") {
        return Some(CharsetKind::Utf16);
    }
    None
}

fn charset_canonical_name(kind: CharsetKind) -> &'static [u8] {
    match kind {
        CharsetKind::Utf8 => b"UTF-8",
        CharsetKind::Ascii => b"US-ASCII",
        CharsetKind::Latin1 => b"ISO-8859-1",
        CharsetKind::Utf16Be => b"UTF-16BE",
        CharsetKind::Utf16Le => b"UTF-16LE",
        CharsetKind::Utf16 => b"UTF-16",
    }
}

/// Java Charset.checkName: non-empty, ASCII alphanumeric first character, then
/// ASCII alphanumeric or one of `- + : _ .`.
fn charset_name_valid(name: &[u8]) -> bool {
    if name.is_empty() {
        return false;
    }
    for (index, byte) in name.iter().enumerate() {
        let alnum = byte.is_ascii_alphanumeric();
        if index == 0 {
            if !alnum {
                return false;
            }
        } else if !alnum
            && !matches!(*byte, b'-' | b'+' | b':' | b'_' | b'.')
        {
            return false;
        }
    }
    true
}

/// Static `java.nio.charset.StandardCharsets` fields served by the bridge.
fn standard_charset_name(name: &[u8]) -> Option<&'static [u8]> {
    Some(match name {
        b"UTF_8" => b"UTF-8",
        b"ISO_8859_1" => b"ISO-8859-1",
        b"US_ASCII" => b"US-ASCII",
        b"UTF_16" => b"UTF-16",
        b"UTF_16BE" => b"UTF-16BE",
        b"UTF_16LE" => b"UTF-16LE",
        _ => return None,
    })
}

/// Decodes UTF-16 byte pairs, replacing unpaired surrogates and a trailing odd
/// byte with U+FFFD, as Java's UTF-16 decoders do.
fn utf16_units_from_bytes(bytes: &[u8], big_endian: bool) -> Vec<u16> {
    let mut pairs = Vec::new();
    let mut index = 0usize;
    while index + 1 < bytes.len() {
        let unit = if big_endian {
            ((bytes[index] as u16) << 8) | bytes[index + 1] as u16
        } else {
            ((bytes[index + 1] as u16) << 8) | bytes[index] as u16
        };
        pairs.push(unit);
        index += 2;
    }
    let mut units = Vec::new();
    let mut at = 0usize;
    while at < pairs.len() {
        let unit = pairs[at];
        if (0xD800..=0xDBFF).contains(&unit)
            && at + 1 < pairs.len()
            && (0xDC00..=0xDFFF).contains(&pairs[at + 1])
        {
            units.push(unit);
            units.push(pairs[at + 1]);
            at += 2;
        } else if (0xD800..=0xDFFF).contains(&unit) {
            units.push(0xFFFD);
            at += 1;
        } else {
            units.push(unit);
            at += 1;
        }
    }
    if index < bytes.len() {
        units.push(0xFFFD);
    }
    units
}

fn decode_charset(name: &[u8], bytes: &[u8]) -> Option<Vec<u16>> {
    let kind = parse_charset_name(name)?;
    let units = match kind {
        CharsetKind::Utf8 => utf8_bytes_to_utf16_units(bytes),
        CharsetKind::Ascii => bytes
            .iter()
            .map(|byte| if *byte < 0x80 { *byte as u16 } else { 0xFFFD })
            .collect(),
        CharsetKind::Latin1 => bytes.iter().map(|byte| *byte as u16).collect(),
        CharsetKind::Utf16Be => utf16_units_from_bytes(bytes, true),
        CharsetKind::Utf16Le => utf16_units_from_bytes(bytes, false),
        CharsetKind::Utf16 => {
            if bytes.len() >= 2 && bytes[0] == 0xFE && bytes[1] == 0xFF {
                utf16_units_from_bytes(&bytes[2..], true)
            } else if bytes.len() >= 2 && bytes[0] == 0xFF && bytes[1] == 0xFE {
                utf16_units_from_bytes(&bytes[2..], false)
            } else {
                utf16_units_from_bytes(bytes, true)
            }
        }
    };
    Some(units)
}

fn push_utf16_unit(out: &mut Vec<u8>, unit: u16, big_endian: bool) {
    if big_endian {
        out.push((unit >> 8) as u8);
        out.push(unit as u8);
    } else {
        out.push(unit as u8);
        out.push((unit >> 8) as u8);
    }
}

fn encode_charset(name: &[u8], units: &[u16]) -> Option<Vec<u8>> {
    let kind = parse_charset_name(name)?;
    if matches!(kind, CharsetKind::Utf8) {
        return Some(utf16_units_to_utf8(units));
    }
    let mut out = Vec::new();
    match kind {
        CharsetKind::Utf8 => {}
        CharsetKind::Ascii => {
            for unit in units {
                out.push(if *unit < 0x80 { *unit as u8 } else { b'?' });
            }
        }
        CharsetKind::Latin1 => {
            for unit in units {
                out.push(if *unit <= 0xFF { *unit as u8 } else { b'?' });
            }
        }
        CharsetKind::Utf16Be | CharsetKind::Utf16Le | CharsetKind::Utf16 => {
            if matches!(kind, CharsetKind::Utf16) {
                out.extend_from_slice(&[0xFE, 0xFF]);
            }
            let big_endian = !matches!(kind, CharsetKind::Utf16Le);
            let mut index = 0usize;
            while index < units.len() {
                let unit = units[index];
                if (0xD800..=0xDBFF).contains(&unit)
                    && index + 1 < units.len()
                    && (0xDC00..=0xDFFF).contains(&units[index + 1])
                {
                    push_utf16_unit(&mut out, unit, big_endian);
                    push_utf16_unit(&mut out, units[index + 1], big_endian);
                    index += 2;
                } else if (0xD800..=0xDFFF).contains(&unit) {
                    push_utf16_unit(&mut out, b'?' as u16, big_endian);
                    index += 1;
                } else {
                    push_utf16_unit(&mut out, unit, big_endian);
                    index += 1;
                }
            }
        }
    }
    Some(out)
}

/// Decodes MUTF-8 bytes into UTF-16 code units, one per encoded value.
fn mutf8_utf16_units(bytes: &[u8]) -> Vec<u16> {
    let mut units = Vec::new();
    let mut index = 0usize;
    while index < bytes.len() {
        let first = bytes[index];
        if first & 0x80 == 0 {
            units.push(first as u16);
            index += 1;
        } else if first & 0xE0 == 0xC0 && index + 1 < bytes.len() {
            let second = bytes[index + 1];
            units.push(((first & 0x1F) as u16) << 6 | (second & 0x3F) as u16);
            index += 2;
        } else if first & 0xF0 == 0xE0 && index + 2 < bytes.len() {
            let second = bytes[index + 1];
            let third = bytes[index + 2];
            units.push(
                ((first & 0x0F) as u16) << 12
                    | ((second & 0x3F) as u16) << 6
                    | (third & 0x3F) as u16,
            );
            index += 3;
        } else {
            units.push(0xFFFD);
            index += 1;
        }
    }
    units
}

/// Java `String.codePointAt` over UTF-16 code units. Returns `None` when the
/// index is out of range.
fn code_point_at_units(units: &[u16], index: usize) -> Option<i32> {
    if index >= units.len() {
        return None;
    }
    let first = units[index] as u32;
    if (0xD800..=0xDBFF).contains(&first) && index + 1 < units.len() {
        let second = units[index + 1] as u32;
        if (0xDC00..=0xDFFF).contains(&second) {
            return Some((0x10000 + ((first - 0xD800) << 10) + (second - 0xDC00)) as i32);
        }
    }
    Some(first as i32)
}

/// Java `String.codePointBefore` over UTF-16 code units.
fn code_point_before_units(units: &[u16], index: usize) -> Option<i32> {
    if index == 0 || index > units.len() {
        return None;
    }
    let second = units[index - 1] as u32;
    if (0xDC00..=0xDFFF).contains(&second) && index >= 2 {
        let first = units[index - 2] as u32;
        if (0xD800..=0xDBFF).contains(&first) {
            return Some((0x10000 + ((first - 0xD800) << 10) + (second - 0xDC00)) as i32);
        }
    }
    Some(second as i32)
}

/// Counts code points in the UTF-16 range `begin..end`.
fn code_point_count_units(units: &[u16], begin: usize, end: usize) -> Option<i32> {
    if begin > end || end > units.len() {
        return None;
    }
    let mut count = 0i32;
    let mut index = begin;
    while index < end {
        let unit = units[index] as u32;
        if (0xD800..=0xDBFF).contains(&unit) && index + 1 < end {
            let low = units[index + 1] as u32;
            if (0xDC00..=0xDFFF).contains(&low) {
                index += 2;
                count += 1;
                continue;
            }
        }
        index += 1;
        count += 1;
    }
    Some(count)
}

/// Moves a UTF-16 index by a signed number of code points.
fn offset_by_code_points_units(units: &[u16], index: usize, offset: i32) -> Option<i32> {
    if index > units.len() {
        return None;
    }
    let mut at = index;
    let mut remaining = offset;
    while remaining > 0 {
        if at >= units.len() {
            return None;
        }
        let unit = units[at] as u32;
        if (0xD800..=0xDBFF).contains(&unit) && at + 1 < units.len() {
            let low = units[at + 1] as u32;
            if (0xDC00..=0xDFFF).contains(&low) {
                at += 2;
                remaining -= 1;
                continue;
            }
        }
        at += 1;
        remaining -= 1;
    }
    while remaining < 0 {
        if at == 0 {
            return None;
        }
        at -= 1;
        let unit = units[at] as u32;
        if (0xDC00..=0xDFFF).contains(&unit) && at > 0 {
            let high = units[at - 1] as u32;
            if (0xD800..=0xDBFF).contains(&high) {
                at -= 1;
            }
        }
        remaining += 1;
    }
    Some(at as i32)
}

/// Stable bottom-up merge sort with a fallible comparator, used by
/// `Stream.sorted()` so a comparator exception stops the sort and surfaces
/// as the same catchable error.
fn stable_sort_stream_items(
    mut items: Vec<u64>,
    mut compare: impl FnMut(u64, u64) -> Result<core::cmp::Ordering, DalvikError>,
) -> Result<Vec<u64>, DalvikError> {
    let len = items.len();
    if len < 2 {
        return Ok(items);
    }
    let mut scratch: Vec<u64> = Vec::with_capacity(len);
    let mut width = 1usize;
    while width < len {
        scratch.clear();
        let mut start = 0usize;
        while start < len {
            let mid = core::cmp::min(start + width, len);
            let end = core::cmp::min(start + width.saturating_mul(2), len);
            let mut left = start;
            let mut right = mid;
            while left < mid && right < end {
                if compare(items[left], items[right])? == core::cmp::Ordering::Greater {
                    scratch.push(items[right]);
                    right += 1;
                } else {
                    scratch.push(items[left]);
                    left += 1;
                }
            }
            if left < mid {
                scratch.extend_from_slice(&items[left..mid]);
            }
            if right < end {
                scratch.extend_from_slice(&items[right..end]);
            }
            start = end;
        }
        core::mem::swap(&mut items, &mut scratch);
        width = width.saturating_mul(2);
    }
    Ok(items)
}

/// Turns UTF-16 code units into the integer items of a code-point stream.
fn code_point_items_from_units(units: &[u16]) -> Vec<u64> {
    let mut items = Vec::new();
    let mut index = 0usize;
    while index < units.len() {
        let first = units[index] as u32;
        if (0xD800..=0xDBFF).contains(&first) && index + 1 < units.len() {
            let second = units[index + 1] as u32;
            if (0xDC00..=0xDFFF).contains(&second) {
                items.push(u64::from(0x10000 + ((first - 0xD800) << 10) + (second - 0xDC00)));
                index += 2;
                continue;
            }
        }
        items.push(u64::from(first));
        index += 1;
    }
    items
}

/// Splits UTF-16 text into lines on Java line terminators (`\n`, `\r`, `\r\n`).
fn split_line_units(units: &[u16]) -> Vec<Vec<u16>> {
    let mut lines = Vec::new();
    let mut start = 0usize;
    let mut index = 0usize;
    while index < units.len() {
        if units[index] == 0x0A || units[index] == 0x0D {
            lines.push(units[start..index].to_vec());
            if units[index] == 0x0D
                && index + 1 < units.len()
                && units[index + 1] == 0x0A
            {
                index += 1;
            }
            index += 1;
            start = index;
        } else {
            index += 1;
        }
    }
    if start < units.len() {
        lines.push(units[start..].to_vec());
    }
    lines
}

/// Finds a Unicode code point in UTF-16 code units, returning -1 if absent.
fn find_code_point(units: &[u16], code_point: i32, from_end: bool) -> i32 {
    if code_point < 0 || code_point > 0x10FFFF {
        return -1;
    }
    if code_point <= 0xFFFF {
        let target = code_point as u16;
        if from_end {
            for index in (0..units.len()).rev() {
                if units[index] == target {
                    return index as i32;
                }
            }
        } else {
            for (index, unit) in units.iter().enumerate() {
                if *unit == target {
                    return index as i32;
                }
            }
        }
        return -1;
    }
    let value = (code_point - 0x10000) as u32;
    let high = (0xD800 + (value >> 10)) as u16;
    let low = (0xDC00 + (value & 0x3FF)) as u16;
    if units.len() < 2 {
        return -1;
    }
    if from_end {
        for index in (0..units.len() - 1).rev() {
            if units[index] == high && units[index + 1] == low {
                return index as i32;
            }
        }
    } else {
        for index in 0..units.len() - 1 {
            if units[index] == high && units[index + 1] == low {
                return index as i32;
            }
        }
    }
    -1
}

/// Parses the text accepted by `Integer.decode` or `Long.decode`: an
/// optional sign followed by a decimal, `0x`/`0X`/`#` hex, or leading-zero
/// octal magnitude. The magnitude must fit the signed positive range, then
/// the sign applies, as in Java. Returns the result bits, or `None` for bad
/// text or overflow.
fn decode_text(text: &str, long: bool) -> Option<u64> {
    let bytes = text.as_bytes();
    if bytes.is_empty() {
        return None;
    }
    let mut negative = false;
    let mut start = 0usize;
    match bytes[0] {
        b'-' => {
            negative = true;
            start = 1;
        }
        b'+' => start = 1,
        _ => {}
    }
    if start >= bytes.len() {
        return None;
    }
    let rest = &text[start..];
    let (radix, digits) = if let Some(digits) = rest.strip_prefix("0x") {
        (16u32, digits)
    } else if let Some(digits) = rest.strip_prefix("0X") {
        (16u32, digits)
    } else if let Some(digits) = rest.strip_prefix('#') {
        (16u32, digits)
    } else if rest.len() > 1 && rest.starts_with('0') {
        (8u32, &rest[1..])
    } else {
        (10u32, rest)
    };
    if digits.is_empty() || !digits.bytes().all(|byte| byte.is_ascii_alphanumeric()) {
        return None;
    }
    let magnitude = u64::from_str_radix(digits, radix).ok()?;
    if long {
        if magnitude > i64::MAX as u64 {
            return None;
        }
        let value = magnitude as i64;
        Some(if negative { (-value) as u64 } else { value as u64 })
    } else {
        if magnitude > i32::MAX as u64 {
            return None;
        }
        let value = magnitude as i32;
        Some(if negative {
            ((-value) as i32) as u32 as u64
        } else {
            (value as u32) as u64
        })
    }
}

/// Appends the decimal text of `value` to `buffer`.
fn append_i32_decimal(buffer: &mut Vec<u8>, value: i32) {
    append_i64_decimal(buffer, value as i64);
}

/// Appends the unsigned lowercase base-`radix` text of `value` to `buffer`.
fn append_u32_radix(buffer: &mut Vec<u8>, mut value: u32, radix: u32) {
    let mut digits = [0u8; 32];
    let mut count = 0usize;
    loop {
        let digit = (value % radix) as u8;
        digits[count] = if digit < 10 {
            b'0' + digit
        } else {
            b'a' + digit - 10
        };
        count += 1;
        value /= radix;
        if value == 0 {
            break;
        }
    }
    while count > 0 {
        count -= 1;
        buffer.push(digits[count]);
    }
}

/// Appends the signed magnitude base-`radix` text of `value` to `buffer`.
fn append_i32_radix(buffer: &mut Vec<u8>, value: i32, radix: u32) {
    if value < 0 {
        buffer.push(b'-');
        append_u32_radix(buffer, value.unsigned_abs(), radix);
    } else {
        append_u32_radix(buffer, value as u32, radix);
    }
}

/// Appends the unsigned lowercase base-`radix` text of an unsigned 64-bit
/// `value` to `buffer`.
fn append_u64_radix(buffer: &mut Vec<u8>, mut value: u64, radix: u32) {
    let mut digits = [0u8; 64];
    let mut count = 0usize;
    loop {
        let digit = (value % radix as u64) as u8;
        digits[count] = if digit < 10 {
            b'0' + digit
        } else {
            b'a' + digit - 10
        };
        count += 1;
        value /= radix as u64;
        if value == 0 {
            break;
        }
    }
    while count > 0 {
        count -= 1;
        buffer.push(digits[count]);
    }
}

/// Appends the signed magnitude base-`radix` text of a 64-bit `value` to
/// `buffer`.
fn append_i64_radix(buffer: &mut Vec<u8>, value: i64, radix: u32) {
    if value < 0 {
        buffer.push(b'-');
        append_u64_radix(buffer, value.unsigned_abs(), radix);
    } else {
        append_u64_radix(buffer, value as u64, radix);
    }
}

/// Appends the decimal text of a 64-bit `value` to `buffer`.
fn append_i64_decimal(buffer: &mut Vec<u8>, value: i64) {
    let mut number = value.unsigned_abs();
    if value < 0 {
        buffer.push(b'-');
    }
    let mut digits = [0u8; 20];
    let mut count = 0usize;
    loop {
        digits[count] = b'0' + (number % 10) as u8;
        count += 1;
        number /= 10;
        if number == 0 {
            break;
        }
    }
    while count > 0 {
        count -= 1;
        buffer.push(digits[count]);
    }
}

/// Finds the first literal occurrence of `needle` in UTF-16 `units` at or
/// after code-unit position `from`. An empty needle matches at `from` when
/// `from <= units.len()`.
fn find_units(units: &[u16], needle: &[u16], from: usize) -> Option<usize> {
    if from > units.len() {
        return None;
    }
    if needle.is_empty() {
        return Some(from);
    }
    if needle.len() > units.len() {
        return None;
    }
    let last = units.len() - needle.len();
    let mut index = from;
    while index <= last {
        if &units[index..index + needle.len()] == needle {
            return Some(index);
        }
        index += 1;
    }
    None
}

/// Finds the last literal occurrence of `needle` in UTF-16 `units` whose
/// start index is at or before `max_start`.
fn find_units_rev(units: &[u16], needle: &[u16], max_start: usize) -> Option<usize> {
    if max_start > units.len() {
        return None;
    }
    if needle.is_empty() {
        return Some(max_start);
    }
    if needle.len() > units.len() {
        return None;
    }
    let mut index = if max_start + needle.len() > units.len() {
        units.len() - needle.len()
    } else {
        max_start
    };
    loop {
        if &units[index..index + needle.len()] == needle {
            return Some(index);
        }
        if index == 0 {
            return None;
        }
        index -= 1;
    }
}

/// Replaces every literal occurrence of `old` in UTF-16 `units` with `new`.
/// An empty `old` inserts `new` at both ends and between every code unit.
fn replace_units(units: &[u16], old: &[u16], new: &[u16]) -> Vec<u16> {
    let mut out = Vec::new();
    if old.is_empty() {
        out.extend_from_slice(new);
        for &unit in units {
            out.push(unit);
            out.extend_from_slice(new);
        }
        return out;
    }
    let mut index = 0usize;
    while index < units.len() {
        if index + old.len() <= units.len()
            && &units[index..index + old.len()] == old
        {
            out.extend_from_slice(new);
            index += old.len();
        } else {
            out.push(units[index]);
            index += 1;
        }
    }
    out
}

/// Encodes UTF-16 code units as MUTF-8 bytes (NUL is the two-byte form).
fn mutf8_from_units(units: &[u16]) -> Vec<u8> {
    let mut bytes = Vec::new();
    for &unit in units {
        if unit == 0 {
            bytes.extend_from_slice(&[0xC0, 0x80]);
        } else if unit < 0x80 {
            bytes.push(unit as u8);
        } else if unit < 0x800 {
            bytes.push(0xC0 | (unit >> 6) as u8);
            bytes.push(0x80 | (unit & 0x3F) as u8);
        } else {
            bytes.push(0xE0 | (unit >> 12) as u8);
            bytes.push(0x80 | ((unit >> 6) & 0x3F) as u8);
            bytes.push(0x80 | (unit & 0x3F) as u8);
        }
    }
    bytes
}

fn float_cmp(a: f32, b: f32, nan_is_less: bool) -> i64 {
    if a.is_nan() || b.is_nan() {
        if nan_is_less { -1 } else { 1 }
    } else if a < b {
        -1
    } else if a > b {
        1
    } else {
        0
    }
}

fn double_cmp(a: f64, b: f64, nan_is_less: bool) -> i64 {
    if a.is_nan() || b.is_nan() {
        if nan_is_less { -1 } else { 1 }
    } else if a < b {
        -1
    } else if a > b {
        1
    } else {
        0
    }
}

/// Java `Math.signum(float)`: NaN and zeros pass through, other values map
/// to 1.0 or -1.0.
fn java_signum_f32(value: f32) -> f32 {
    if value.is_nan() || value == 0.0 {
        value
    } else if value > 0.0 {
        1.0
    } else {
        -1.0
    }
}

/// Java `Math.signum(double)`: NaN and zeros pass through, other values map
/// to 1.0 or -1.0.
fn java_signum_f64(value: f64) -> f64 {
    if value.is_nan() || value == 0.0 {
        value
    } else if value > 0.0 {
        1.0
    } else {
        -1.0
    }
}

/// Java `Float.compare`: NaN is greater than every other value and equal to
/// another NaN; -0.0 is less than +0.0.
fn java_compare_f32(left: f32, right: f32) -> i32 {
    java_compare_f64(left as f64, right as f64)
}

/// Java `Double.compare` with the same NaN and signed-zero order.
fn java_compare_f64(left: f64, right: f64) -> i32 {
    if left < right {
        return -1;
    }
    if left > right {
        return 1;
    }
    if left == right {
        if left == 0.0 && right == 0.0 {
            let left_neg = left.is_sign_negative();
            let right_neg = right.is_sign_negative();
            if left_neg == right_neg {
                return 0;
            }
            return if left_neg { -1 } else { 1 };
        }
        return 0;
    }
    let left_nan = left.is_nan();
    let right_nan = right.is_nan();
    if left_nan && right_nan {
        0
    } else if left_nan {
        1
    } else {
        -1
    }
}

/// Exact floor square root of a 128-bit unsigned integer.
fn isqrt_u128(mut n: u128) -> u128 {
    let mut result = 0u128;
    let mut bit = 1u128 << 126;
    while bit > n {
        bit >>= 2;
    }
    while bit != 0 {
        if n >= result + bit {
            n -= result + bit;
            result = (result >> 1) + bit;
        } else {
            result >>= 1;
        }
        bit >>= 2;
    }
    result
}

/// Java `Math.sqrt(double)` with exact integer rounding, so it does not
/// depend on SSE or the kernel's soft-float helpers.
fn java_sqrt_f64(value: f64) -> f64 {
    let bits = value.to_bits();
    let sign = bits >> 63;
    let exp_field = ((bits >> 52) & 0x7ff) as u32;
    let frac = bits & 0x000f_ffff_ffff_ffff;
    if exp_field == 0x7ff {
        if frac != 0 {
            return f64::NAN;
        }
        return f64::INFINITY;
    }
    if sign != 0 {
        if exp_field == 0 && frac == 0 {
            return -0.0;
        }
        return f64::NAN;
    }
    if exp_field == 0 && frac == 0 {
        return 0.0;
    }
    let mut m: u64;
    let mut e: i32;
    if exp_field == 0 {
        m = frac;
        e = -1074;
    } else {
        m = (1u64 << 52) | frac;
        e = exp_field as i32 - 1023 - 52;
    }
    if (e & 1) != 0 {
        m <<= 1;
        e -= 1;
    }
    let nbits = 64 - m.leading_zeros();
    let lm = (nbits + 1) / 2;
    let k = (56 - lm) as i32;
    let input = (m as u128) << ((2 * k) as u32);
    let root = isqrt_u128(input);
    let mut c = root >> 3;
    let midpoint = 2 * c + 1;
    let threshold = midpoint * midpoint << 4;
    if input > threshold || (input == threshold && (c & 1) != 0) {
        c += 1;
        if c == (1u128 << 53) {
            c >>= 1;
            e += 2;
        }
    }
    let unbiased = e / 2 - k + 55;
    let biased = (unbiased + 1023) as u64;
    let out = (biased << 52) | ((c as u64) & 0x000f_ffff_ffff_ffff);
    f64::from_bits(out)
}

/// Java `Math.sqrt(float)` with exact integer rounding.
fn java_sqrt_f32(value: f32) -> f32 {
    let bits = value.to_bits();
    let sign = bits >> 31;
    let exp_field = (bits >> 23) & 0xff;
    let frac = bits & 0x007f_ffff;
    if exp_field == 0xff {
        if frac != 0 {
            return f32::NAN;
        }
        return f32::INFINITY;
    }
    if sign != 0 {
        if exp_field == 0 && frac == 0 {
            return -0.0;
        }
        return f32::NAN;
    }
    if exp_field == 0 && frac == 0 {
        return 0.0;
    }
    let mut m: u64;
    let mut e: i32;
    if exp_field == 0 {
        m = frac as u64;
        e = -149;
    } else {
        m = ((1u32 << 23) | frac) as u64;
        e = exp_field as i32 - 127 - 23;
    }
    if (e & 1) != 0 {
        m <<= 1;
        e -= 1;
    }
    let nbits = 64 - m.leading_zeros();
    let lm = (nbits + 1) / 2;
    let k = (56 - lm) as i32;
    let input = (m as u128) << ((2 * k) as u32);
    let root = isqrt_u128(input);
    let mut c = root >> 32;
    let midpoint = 2 * c + 1;
    let threshold = midpoint * midpoint << 62;
    if input > threshold || (input == threshold && (c & 1) != 0) {
        c += 1;
        if c == (1u128 << 24) {
            c >>= 1;
            e += 2;
        }
    }
    let unbiased = e / 2 - k + 55;
    let biased = (unbiased + 127) as u32;
    let out = (biased << 23) | ((c as u32) & 0x007f_ffff);
    f32::from_bits(out)
}

/// Java `Math.floor(double)`: NaN, infinity and zeros pass through;
/// integer values pass through; other values round down.
fn java_floor_f64(value: f64) -> f64 {
    if value.is_nan()
        || value.is_infinite()
        || value == 0.0
        || value >= 4503599627370496.0
        || value <= -4503599627370496.0
    {
        return value;
    }
    let truncated = value as i64;
    let done = truncated as f64;
    if done > value {
        done - 1.0
    } else {
        done
    }
}

/// Java `Math.ceil(double)`: NaN and infinities pass through; other values
/// round up, and a negative value in `(-1, 0)` yields `-0.0`.
fn java_ceil_f64(value: f64) -> f64 {
    if value.is_nan()
        || value.is_infinite()
        || value == 0.0
        || value >= 4503599627370496.0
        || value <= -4503599627370496.0
    {
        return value;
    }
    let truncated = value as i64;
    let mut done = truncated as f64;
    if done < value {
        done += 1.0;
    }
    if done == 0.0 && value < 0.0 {
        -0.0
    } else {
        done
    }
}

/// Java `Math.round(float)`: floor(a + 0.5), with the largest float below
/// 0.5 kept at 0 (the sum rounds to 1.0 in float arithmetic) and NaN at 0.
fn java_round_f32(value: f32) -> i32 {
    if value.is_nan() {
        return 0;
    }
    let shifted = value + 0.5;
    if shifted == 1.0 && value < 0.5 {
        return 0;
    }
    let floored = java_floor_f64(shifted as f64);
    if floored >= 2147483648.0 {
        i32::MAX
    } else if floored <= -2147483648.0 {
        i32::MIN
    } else {
        floored as i32
    }
}

/// Java `Math.round(double)`: floor(a + 0.5), with the largest double below
/// 0.5 kept at 0 (the sum rounds to 1.0 in double arithmetic) and NaN at 0.
fn java_round_f64(value: f64) -> i64 {
    if value.is_nan() {
        return 0;
    }
    let shifted = value + 0.5;
    if shifted == 1.0 && value < 0.5 {
        return 0;
    }
    let floored = java_floor_f64(shifted);
    if floored >= 9223372036854775808.0 {
        i64::MAX
    } else if floored <= -9223372036854775808.0 {
        i64::MIN
    } else {
        floored as i64
    }
}

/// Java `Math.min(float, float)`: NaN wins, and -0.0 is less than +0.0.
fn java_min_f32(a: f32, b: f32) -> f32 {
    if a.is_nan() || b.is_nan() {
        return f32::NAN;
    }
    if a == 0.0 && b == 0.0 {
        if a.is_sign_negative() || b.is_sign_negative() {
            return -0.0;
        }
        return 0.0;
    }
    if a < b {
        a
    } else {
        b
    }
}

/// Java `Math.max(float, float)`: NaN wins, and +0.0 is greater than -0.0.
fn java_max_f32(a: f32, b: f32) -> f32 {
    if a.is_nan() || b.is_nan() {
        return f32::NAN;
    }
    if a == 0.0 && b == 0.0 {
        if a.is_sign_positive() || b.is_sign_positive() {
            return 0.0;
        }
        return -0.0;
    }
    if a > b {
        a
    } else {
        b
    }
}

/// Java `Math.min(double, double)`: NaN wins, and -0.0 is less than +0.0.
fn java_min_f64(a: f64, b: f64) -> f64 {
    if a.is_nan() || b.is_nan() {
        return f64::NAN;
    }
    if a == 0.0 && b == 0.0 {
        if a.is_sign_negative() || b.is_sign_negative() {
            return -0.0;
        }
        return 0.0;
    }
    if a < b {
        a
    } else {
        b
    }
}

/// Java `Math.max(double, double)`: NaN wins, and +0.0 is greater than -0.0.
fn java_max_f64(a: f64, b: f64) -> f64 {
    if a.is_nan() || b.is_nan() {
        return f64::NAN;
    }
    if a == 0.0 && b == 0.0 {
        if a.is_sign_positive() || b.is_sign_positive() {
            return 0.0;
        }
        return -0.0;
    }
    if a > b {
        a
    } else {
        b
    }
}

fn unary_op(opcode: u8, value: u64) -> Result<u64, DalvikError> {
    let int = value as u32 as i32;
    let long = value as i64;
    let float = f32::from_bits(value as u32);
    let double = f64::from_bits(value);
    let result = match opcode {
        0x7b => (-int).wrapping_add(0) as u32 as u64,
        0x7c => (!int) as u32 as u64,
        0x7d => (-long).wrapping_add(0) as u64,
        0x7e => (!long) as u64,
        0x7f => (-float).to_bits() as u64,
        0x80 => (-double).to_bits(),
        0x81 => (int as i64) as u64,
        0x82 => (int as f32).to_bits() as u64,
        0x83 => (int as f64).to_bits(),
        0x84 => (long as i32) as u32 as u64,
        0x85 => (long as f32).to_bits() as u64,
        0x86 => (long as f64).to_bits(),
        0x87 => saturating_float_to_i32(float) as u32 as u64,
        0x88 => saturating_float_to_i64(float) as u64,
        0x89 => (float as f64).to_bits(),
        0x8a => saturating_double_to_i32(double) as u32 as u64,
        0x8b => saturating_double_to_i64(double) as u64,
        0x8c => (double as f32).to_bits() as u64,
        0x8d => (int as i8) as i32 as u32 as u64,
        0x8e => (int as u16) as u32 as u64,
        0x8f => (int as i16) as i32 as u32 as u64,
        _ => return Err(DalvikError::UnsupportedOpcode(opcode)),
    };
    Ok(result)
}

fn saturating_float_to_i32(v: f32) -> i32 {
    if v.is_nan() {
        0
    } else if v >= i32::MAX as f32 {
        i32::MAX
    } else if v <= i32::MIN as f32 {
        i32::MIN
    } else {
        v as i32
    }
}

fn saturating_float_to_i64(v: f32) -> i64 {
    if v.is_nan() {
        0
    } else if v >= i64::MAX as f32 {
        i64::MAX
    } else if v <= i64::MIN as f32 {
        i64::MIN
    } else {
        v as i64
    }
}

fn saturating_double_to_i32(v: f64) -> i32 {
    if v.is_nan() {
        0
    } else if v >= i32::MAX as f64 {
        i32::MAX
    } else if v <= i32::MIN as f64 {
        i32::MIN
    } else {
        v as i32
    }
}

fn saturating_double_to_i64(v: f64) -> i64 {
    if v.is_nan() {
        0
    } else if v >= i64::MAX as f64 {
        i64::MAX
    } else if v <= i64::MIN as f64 {
        i64::MIN
    } else {
        v as i64
    }
}

/// Binary arithmetic for opcodes `0x90..=0xaf` and their `/2addr` forms,
/// which share the same operation order starting at `0xb0`.
fn binary_op(opcode: u8, a: u64, b: u64) -> Result<u64, DalvikError> {
    let ai = a as u32 as i32;
    let bi = b as u32 as i32;
    let al = a as i64;
    let bl = b as i64;
    let af = f32::from_bits(a as u32);
    let bf = f32::from_bits(b as u32);
    let ad = f64::from_bits(a);
    let bd = f64::from_bits(b);
    let result = match opcode {
        0x90 => ai.wrapping_add(bi) as u32 as u64,
        0x91 => ai.wrapping_sub(bi) as u32 as u64,
        0x92 => ai.wrapping_mul(bi) as u32 as u64,
        0x93 => {
            if bi == 0 {
                return Err(DalvikError::DivideByZero);
            }
            ai.wrapping_div(bi) as u32 as u64
        }
        0x94 => {
            if bi == 0 {
                return Err(DalvikError::DivideByZero);
            }
            ai.wrapping_rem(bi) as u32 as u64
        }
        0x95 => (ai & bi) as u32 as u64,
        0x96 => (ai | bi) as u32 as u64,
        0x97 => (ai ^ bi) as u32 as u64,
        0x98 => ai.wrapping_shl((bi as u32) & 0x1f) as u32 as u64,
        0x99 => ai.wrapping_shr((bi as u32) & 0x1f) as u32 as u64,
        0x9a => ((ai as u32).wrapping_shr((bi as u32) & 0x1f)) as u64,
        0x9b => al.wrapping_add(bl) as u64,
        0x9c => al.wrapping_sub(bl) as u64,
        0x9d => al.wrapping_mul(bl) as u64,
        0x9e => {
            if bl == 0 {
                return Err(DalvikError::DivideByZero);
            }
            al.wrapping_div(bl) as u64
        }
        0x9f => {
            if bl == 0 {
                return Err(DalvikError::DivideByZero);
            }
            al.wrapping_rem(bl) as u64
        }
        0xa0 => (al & bl) as u64,
        0xa1 => (al | bl) as u64,
        0xa2 => (al ^ bl) as u64,
        0xa3 => al.wrapping_shl((bl as u32) & 0x3f) as u64,
        0xa4 => al.wrapping_shr((bl as u32) & 0x3f) as u64,
        0xa5 => ((al as u64).wrapping_shr((bl as u32) & 0x3f)) as u64,
        0xa6 => (af + bf).to_bits() as u64,
        0xa7 => (af - bf).to_bits() as u64,
        0xa8 => (af * bf).to_bits() as u64,
        0xa9 => (af / bf).to_bits() as u64,
        0xaa => (af % bf).to_bits() as u64,
        0xab => (ad + bd).to_bits(),
        0xac => (ad - bd).to_bits(),
        0xad => (ad * bd).to_bits(),
        0xae => (ad / bd).to_bits(),
        0xaf => (ad % bd).to_bits(),
        _ => return Err(DalvikError::UnsupportedOpcode(opcode)),
    };
    Ok(result)
}

/// Integer literal arithmetic for `0xd0..=0xd7` and `0xd8..=0xe2`.
fn int_literal_op(opcode: u8, value: u64, literal: i64) -> Result<u64, DalvikError> {
    let a = value as u32 as i32;
    let b = literal as i32;
    let result = match opcode {
        0xd0 | 0xd8 => a.wrapping_add(b),
        0xd1 | 0xd9 => b.wrapping_sub(a),
        0xd2 | 0xda => a.wrapping_mul(b),
        0xd3 | 0xdb => {
            if b == 0 {
                return Err(DalvikError::DivideByZero);
            }
            a.wrapping_div(b)
        }
        0xd4 | 0xdc => {
            if b == 0 {
                return Err(DalvikError::DivideByZero);
            }
            a.wrapping_rem(b)
        }
        0xd5 | 0xdd => a & b,
        0xd6 | 0xde => a | b,
        0xd7 | 0xdf => a ^ b,
        0xe0 => a.wrapping_shl((b as u32) & 0x1f),
        0xe1 => a.wrapping_shr((b as u32) & 0x1f),
        0xe2 => (a as u32).wrapping_shr((b as u32) & 0x1f) as i32,
        _ => return Err(DalvikError::UnsupportedOpcode(opcode)),
    };
    Ok(result as u32 as u64)
}
