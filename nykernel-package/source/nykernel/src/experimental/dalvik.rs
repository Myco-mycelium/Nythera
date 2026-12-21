//! A small Dalvik bytecode interpreter core.
//!
//! This module executes a bounded subset of the instruction stream that
//! [`crate::experimental::dex`] decodes. It is a real interpreter: each
//! supported instruction changes the register frame, object heap, or static
//! field table, and unsupported input returns a typed error instead of a
//! pretend success.
//!
//! The supported opcode set is the one the boot proof's compiler-produced
//! `Beacon` class needs, with no unexercised arithmetic or conversion arms:
//!
//! - instantiate classes with the host `new_instance` API and run their
//!   constructors;
//! - run static initializers (`<clinit>`) once per class;
//! - execute `return-void`, `return`, `return-wide`, `const/4`, `const-string`,
//!   `goto`, `if-ge`, `iget`, `iget-wide`, `iput`, `iput-wide`, `sput-object`,
//!   `invoke-direct`, `add-int/2addr`, `add-int/lit8`, and `mul-int/lit8`;
//! - reject external methods, except `java.lang.Object.<init>()V`, whose
//!   Java-defined effect is empty.
//!
//! What it does NOT provide: an Android framework, JNI, APK loading, threads,
//! garbage collection, exceptions (`throw` and catch transfer), arrays, or
//! the ART compiler/runtime. Those missing pieces return errors or do not
//! exist here; no app is claimed to run on this core alone.

use alloc::vec;
use alloc::vec::Vec;

use crate::experimental::dex::{self, DecodedCode, Instruction, IndexSpace};

/// Maximum instructions one method activation may execute.
pub const MAX_STEPS: u32 = 1_000_000;
/// Maximum nested method calls.
pub const MAX_DEPTH: u32 = 64;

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
    /// A method exceeded [`MAX_STEPS`].
    StepLimit,
    /// Calls nested deeper than [`MAX_DEPTH`].
    DepthLimit,
    /// A decoded instruction or target did not fit the verified method shape.
    BadCode,
}

#[derive(Debug)]
struct Object {
    /// Index into `class_defs`, not a type index.
    class_def: u32,
    /// Values for every `field_ids` entry; zero means the default value.
    fields: Vec<u64>,
}

/// A Dalvik execution context for one DEX file.
///
/// The interpreter owns its heap, static fields, class-initialization state,
/// and string handles. The DEX bytes stay borrowed; any DEX value that names
/// another table is resolved against those same bytes before use.
pub struct Vm<'a> {
    data: &'a [u8],
    class_count: u32,
    field_count: u32,
    heap: Vec<Object>,
    statics: Vec<u64>,
    /// 0 = not initialized, 1 = initializing, 2 = initialized.
    class_state: Vec<u8>,
    string_handles: Vec<Option<u64>>,
}

impl<'a> Vm<'a> {
    /// Loads one DEX file after running the parser's structural checks.
    pub fn new(data: &'a [u8]) -> Result<Self, DalvikError> {
        let info = dex::parse(data).map_err(|_| DalvikError::BadDex)?;
        dex::resolve(data).map_err(|_| DalvikError::BadDex)?;
        Ok(Vm {
            data,
            class_count: info.class_defs_count,
            field_count: info.field_ids_count,
            heap: Vec::new(),
            statics: vec![0; info.field_ids_count as usize],
            class_state: vec![0; info.class_defs_count as usize],
            string_handles: vec![None; info.string_ids_count as usize],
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
        });
        self.heap.len() as u64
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
        let initializer = self.find_method_in_class(class_def, b"<clinit>");
        let result = match initializer {
            Some(index) => self.invoke_with_values(index, None, &[], 1).map(|_| ()),
            None => Ok(()),
        };
        self.class_state[class_def as usize] = if result.is_ok() { 2 } else { 0 };
        result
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
        if static_method != receiver.is_none() {
            return Err(DalvikError::BadArguments);
        }
        self.ensure_class_initialized(class_def)?;
        let params = self.param_types(method_idx)?;
        if params.len() != args.len() {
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
                incoming[word] = (*value as u32) as u64;
                word += 1;
            }
        }
        if word != incoming.len() {
            return Err(DalvikError::BadArguments);
        }
        self.execute(method_idx, code_off, incoming, depth)
    }

    /// Decodes and executes one method activation.
    fn execute(
        &mut self,
        method_idx: u32,
        code_off: u32,
        incoming: Vec<u64>,
        depth: u32,
    ) -> Result<u64, DalvikError> {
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

            match &decoded.instruction {
                Instruction::Plain { opcode } => match *opcode {
                    0x0e => return Ok(0),
                    other => return Err(DalvikError::UnsupportedOpcode(other)),
                },
                Instruction::Register { opcode, register } => {
                    let r = *register as usize;
                    let value = *regs.get(r).ok_or(DalvikError::BadCode)?;
                    match *opcode {
                        0x0f => return Ok((value as u32 as i32 as i64) as u64),
                        0x10 => return Ok(value),
                        other => return Err(DalvikError::UnsupportedOpcode(other)),
                    }
                }
                Instruction::Registers { opcode, registers } => {
                    if *opcode != 0xb0 {
                        return Err(DalvikError::UnsupportedOpcode(*opcode));
                    }
                    let a = *registers.get(0).ok_or(DalvikError::BadCode)? as usize;
                    let b = *registers.get(1).ok_or(DalvikError::BadCode)? as usize;
                    let av = *regs.get(a).ok_or(DalvikError::BadCode)? as u32 as i32;
                    let bv = *regs.get(b).ok_or(DalvikError::BadCode)? as u32 as i32;
                    let slot = regs.get_mut(a).ok_or(DalvikError::BadCode)?;
                    *slot = av.wrapping_add(bv) as u32 as u64;
                }
                Instruction::Literal {
                    opcode,
                    registers,
                    literal,
                } => match *opcode {
                    0x12 => {
                        let a = *registers.get(0).ok_or(DalvikError::BadCode)? as usize;
                        let slot = regs.get_mut(a).ok_or(DalvikError::BadCode)?;
                        *slot = (*literal as i32) as u32 as u64;
                    }
                    0xd8 | 0xda => {
                        let a = *registers.get(0).ok_or(DalvikError::BadCode)? as usize;
                        let b = *registers.get(1).ok_or(DalvikError::BadCode)? as usize;
                        let bv = *regs.get(b).ok_or(DalvikError::BadCode)? as u32 as i32;
                        let rhs = *literal as i32;
                        let result = if *opcode == 0xd8 {
                            bv.wrapping_add(rhs)
                        } else {
                            bv.wrapping_mul(rhs)
                        };
                        let slot = regs.get_mut(a).ok_or(DalvikError::BadCode)?;
                        *slot = result as u32 as u64;
                    }
                    other => return Err(DalvikError::UnsupportedOpcode(other)),
                },
                Instruction::Indexed {
                    opcode,
                    registers,
                    index,
                    space,
                } => match *opcode {
                    0x1a if *space == IndexSpace::String => {
                        let a = *registers.get(0).ok_or(DalvikError::BadCode)? as usize;
                        let string_index = *index as usize;
                        let handle = if let Some(handle) = self
                            .string_handles
                            .get(string_index)
                            .copied()
                            .flatten()
                        {
                            handle
                        } else {
                            let handle = self.allocate(NO_TYPE);
                            if let Some(slot) = self.string_handles.get_mut(string_index) {
                                *slot = Some(handle);
                            }
                            handle
                        };
                        let slot = regs.get_mut(a).ok_or(DalvikError::BadCode)?;
                        *slot = handle;
                    }
                    0x52 | 0x53 => {
                        let a = *registers.get(0).ok_or(DalvikError::BadCode)? as usize;
                        let b = *registers.get(1).ok_or(DalvikError::BadCode)? as usize;
                        let object_ref = *regs.get(b).ok_or(DalvikError::BadCode)?;
                        let field = *index as usize;
                        if field >= self.field_count as usize {
                            return Err(DalvikError::FieldIndexOutOfBounds(*index));
                        }
                        let obj = self.object(object_ref)?;
                        if *opcode == 0x52 {
                            let value = obj.fields[field] as u32 as u64;
                            let slot = regs.get_mut(a).ok_or(DalvikError::BadCode)?;
                            *slot = value;
                        } else {
                            if a + 1 >= regs.len() {
                                return Err(DalvikError::BadCode);
                            }
                            let value = obj.fields[field];
                            regs[a] = value;
                            regs[a + 1] = value >> 32;
                        }
                    }
                    0x59 | 0x5a => {
                        let a = *registers.get(0).ok_or(DalvikError::BadCode)? as usize;
                        let b = *registers.get(1).ok_or(DalvikError::BadCode)? as usize;
                        let object_ref = *regs.get(b).ok_or(DalvikError::BadCode)?;
                        let value = *regs.get(a).ok_or(DalvikError::BadCode)?;
                        let field = *index as usize;
                        if field >= self.field_count as usize {
                            return Err(DalvikError::FieldIndexOutOfBounds(*index));
                        }
                        let obj = self.object_mut(object_ref)?;
                        obj.fields[field] = if *opcode == 0x59 {
                            value as u32 as u64
                        } else {
                            value
                        };
                    }
                    0x69 => {
                        let a = *registers.get(0).ok_or(DalvikError::BadCode)? as usize;
                        let value = *regs.get(a).ok_or(DalvikError::BadCode)?;
                        let field = *index as usize;
                        if field >= self.field_count as usize {
                            return Err(DalvikError::FieldIndexOutOfBounds(*index));
                        }
                        self.statics[field] = value;
                    }
                    other => return Err(DalvikError::UnsupportedOpcode(other)),
                },
                Instruction::Branch {
                    opcode,
                    registers,
                    target,
                } => {
                    let taken = match *opcode {
                        0x28 => true,
                        0x35 => {
                            let a = *regs
                                .get(*registers.get(0).ok_or(DalvikError::BadCode)? as usize)
                                .ok_or(DalvikError::BadCode)? as u32 as i32;
                            let b = *regs
                                .get(*registers.get(1).ok_or(DalvikError::BadCode)? as usize)
                                .ok_or(DalvikError::BadCode)? as u32 as i32;
                            a >= b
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
                    if *opcode != 0x70 {
                        return Err(DalvikError::UnsupportedOpcode(*opcode));
                    }
                    self.invoke_from_registers(*method, registers, &regs, depth + 1)?;
                }
                Instruction::Switch { .. } => {
                    return Err(DalvikError::UnsupportedOpcode(0x2b));
                }
                Instruction::FillArrayData { .. } => {
                    return Err(DalvikError::UnsupportedOpcode(0x26));
                }
                Instruction::FilledNewArray { opcode, .. } => {
                    return Err(DalvikError::UnsupportedOpcode(*opcode));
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

    fn object_mut(&mut self, handle: u64) -> Result<&mut Object, DalvikError> {
        if handle == 0 {
            return Err(DalvikError::NullReference);
        }
        self.heap
            .get_mut(handle as usize - 1)
            .ok_or(DalvikError::NullReference)
    }

    /// Resolves an `invoke-direct` instruction's register list into typed
    /// arguments.
    fn invoke_from_registers(
        &mut self,
        method_idx: u32,
        arg_registers: &[u16],
        caller_regs: &[u64],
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
        let member = self.method_member(method_idx);
        if let Some((_, _, flags)) = member {
            if flags & ACC_STATIC != 0 {
                return Err(DalvikError::BadArguments);
            }
        } else {
            // The one external method whose Java semantics are defined as an
            // empty body. Anything else is a refusal, never a pretend call.
            if class_descriptor == b"Ljava/lang/Object;"
                && method_name == b"<init>"
                && params.is_empty()
            {
                if arg_registers.is_empty() {
                    return Err(DalvikError::BadArguments);
                }
                let receiver = *caller_regs
                    .get(arg_registers[0] as usize)
                    .ok_or(DalvikError::BadCode)?;
                if receiver == 0 {
                    return Err(DalvikError::NullReference);
                }
                return Ok(0);
            }
            return Err(DalvikError::ExternalCall(method_idx));
        }

        let mut cursor = 0usize;
        let receiver_register = *arg_registers.get(cursor).ok_or(DalvikError::BadArguments)?;
        cursor += 1;
        let receiver = *caller_regs
            .get(receiver_register as usize)
            .ok_or(DalvikError::BadCode)?;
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
        self.invoke_with_values(method_idx, Some(receiver), &args, depth)
    }
}
