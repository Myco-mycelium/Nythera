#!/usr/bin/env python3
"""Build `userprog/classes_optional.dex`.

Proves the java.util.Optional factory methods and transforms over 57 cases:
of/ofNullable/empty, map, filter, flatMap, ifPresent, ifPresentOrElse,
orElseGet, both orElseThrow overloads, equals, hashCode and catchable
refusals, against the real DEX callbacks and the synthetic Optional handle.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_optional.dex"

EXPECTED_SHA256 = "189a32c01dd315ee6e855496255205dca646200f20647d7fa0ca0ec05e1972b2"
EXPECTED_SIZE = 8772

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
CONSUMER = b"Ljava/util/function/Consumer;"
PREDICATE = b"Ljava/util/function/Predicate;"
FUNCTION = b"Ljava/util/function/Function;"
SUPPLIER = b"Ljava/util/function/Supplier;"
RUNNABLE = b"Ljava/lang/Runnable;"
OPTIONAL = b"Ljava/util/Optional;"
TEXT_PRED = b"Lnyrqis/apk/TextPred;"
APPEND_FN = b"Lnyrqis/apk/AppendFn;"
OPT_FN = b"Lnyrqis/apk/OptFn;"
NULL_FN = b"Lnyrqis/apk/NullFn;"
COUNT_CONSUMER = b"Lnyrqis/apk/CountConsumer;"
ZED_SUPPLIER = b"Lnyrqis/apk/ZedSupplier;"
BOOM_SUPPLIER = b"Lnyrqis/apk/BoomSupplier;"
COUNT_RUNNABLE = b"Lnyrqis/apk/CountRunnable;"
BOOM = b"Lnyrqis/apk/Boom;"
FLOW = b"Lnyrqis/apk/OptionalFlow;"
NPE = b"Ljava/lang/NullPointerException;"
CCE = b"Ljava/lang/ClassCastException;"
NOSE = b"Ljava/util/NoSuchElementException;"
SOURCE = b"OptionalFlow.java"

I = b"I"
V = b"V"
Z = b"Z"

A = b"a"
B = b"b"
C = b"c"
ZED = b"z"
BANG = b"!"
ABC = b"abc"
OPT_A = b"Optional[a]"
OPT_EMPTY = b"Optional.empty"
OPT_BANG_A = b"Optional[!a]"
OPT_BANG_BANG_A = b"Optional[!!a]"
OPT_AB = b"Optional[ab]"
OPT_ABC = b"Optional[abc]"

FLOW_METHODS = [
    b"ofPresentString",
    b"ofPresentFlag",
    b"ofPresentGetString",
    b"ofNullCatch",
    b"ofNullableNullEmptyFlag",
    b"ofNullableNullString",
    b"ofNullablePresentString",
    b"emptyFlag",
    b"emptyString",
    b"emptyGetCatch",
    b"mapPresentString",
    b"mapEmptyString",
    b"mapNullResultEmptyFlag",
    b"mapNullFnCatch",
    b"mapEmptyNullFnCatch",
    b"mapChainString",
    b"filterTrueString",
    b"filterFalseString",
    b"filterEmptyString",
    b"filterNullCatch",
    b"filterEmptyNullCatch",
    b"flatMapPresentString",
    b"flatMapEmptyString",
    b"flatMapNullResultCatch",
    b"flatMapNullFnCatch",
    b"flatMapNonOptionalCatch",
    b"flatMapChainString",
    b"ifPresentCalls",
    b"ifPresentMatches",
    b"ifPresentEmptyCalls",
    b"ifPresentNullCatch",
    b"ifPresentOrElsePresentCalls",
    b"ifPresentOrElsePresentRuns",
    b"ifPresentOrElseEmptyCalls",
    b"ifPresentOrElseEmptyRuns",
    b"ifPresentOrElseNullConsumerCatch",
    b"ifPresentOrElseNullActionCatch",
    b"orElseGetPresentString",
    b"orElseGetEmptyString",
    b"orElseGetNullSupplierPresentString",
    b"orElseGetEmptyNullCatch",
    b"orElseThrowPresentString",
    b"orElseThrowEmptyCatch",
    b"orElseThrowSupplierPresentString",
    b"orElseThrowSupplierEmptyCatch",
    b"orElseThrowSupplierNullCatch",
    b"equalsSameString",
    b"equalsDifferentString",
    b"equalsEmptyBoth",
    b"equalsEmptyPresent",
    b"equalsPresentEmpty",
    b"equalsNonOptional",
    b"equalsNull",
    b"hashCodeEmpty",
    b"hashCodeString",
    b"orElsePresentString",
    b"orElseEmptyString",
]


def uleb(value):
    return dexfix.uleb128(value)


def sleb(value):
    out = bytearray()
    more = True
    while more:
        byte = value & 0x7F
        value >>= 7
        if (value == 0 and (byte & 0x40) == 0) or (value == -1 and (byte & 0x40) != 0):
            more = False
        else:
            byte |= 0x80
        out.append(byte)
    return bytes(out)


def c4(reg, value):
    return [0x12 | (reg << 8) | ((value & 0xF) << 12)]


def c16(reg, value):
    return [0x13 | (reg << 8), value & 0xFFFF]


def c32(reg, value):
    value &= 0xFFFFFFFF
    return [0x14 | (reg << 8), value & 0xFFFF, (value >> 16) & 0xFFFF]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_result_object(reg):
    return [0x0C | (reg << 8)]


def move_exception(reg):
    return [0x0D | (reg << 8)]


def instance_of(dst, src, type_idx):
    return [0x20 | (dst << 8) | (src << 12), type_idx & 0xFFFF]


def ret(reg):
    return [0x0F | (reg << 8)]


def ret_object(reg):
    return [0x11 | (reg << 8)]


def return_void():
    return [0x0E]


def invoke(opcode, regs, method_idx):
    count = len(regs)
    assert 0 <= count <= 5
    g = regs[4] if count == 5 else 0
    unit0 = opcode | (count << 12) | (g << 8)
    unit1 = method_idx & 0xFFFF
    unit2 = 0
    for position, reg in enumerate(regs[:4]):
        unit2 |= (reg & 0xF) << (4 * position)
    return [unit0, unit1, unit2]


def iget_object(dst, obj, field_idx):
    return [0x54 | (dst << 8) | (obj << 12), field_idx & 0xFFFF]


def iput_object(value, obj, field_idx):
    return [0x5B | (value << 8) | (obj << 12), field_idx & 0xFFFF]


def sget_int(dst, field_idx):
    return [0x60 | (dst << 8), field_idx & 0xFFFF]


def sput_int(src, field_idx):
    return [0x67 | (src << 8), field_idx & 0xFFFF]


def add_int_lit8(dst, src, lit):
    return [0xD8 | (dst << 8), src | ((lit & 0xFF) << 8)]


def encode_handler(catches, catch_all):
    size = len(catches) if catch_all is None else -len(catches)
    out = bytearray(sleb(size))
    for type_idx, addr in catches:
        out += uleb(type_idx) + uleb(addr)
    if catch_all is not None:
        out += uleb(catch_all)
    return bytes(out)


def code_item(units, regs, ins, outs, tries=()):
    insns_size = len(units)
    item = bytearray(struct.pack("<HHHHII", regs, ins, outs, len(tries), 0, insns_size))
    for unit in units:
        item += struct.pack("<H", unit)
    if tries:
        if insns_size % 2 == 1:
            item += b"\x00\x00"
        handlers_blob = bytearray()
        offsets = []
        for _start, _count, catches, catch_all in tries:
            offsets.append(len(handlers_blob))
            handlers_blob += encode_handler(catches, catch_all)
        prefix = uleb(len(tries))
        for (start, count, _catches, _catch_all), offset in zip(tries, offsets):
            item += struct.pack("<IHH", start, count, len(prefix) + offset)
        item += prefix + handlers_blob
    return bytes(item)


def branch_if_int_eq_true(units, left, right, result_reg):
    at = len(units)
    units += [0x33 | (left << 8) | (right << 12), 0]
    units += c4(result_reg, 1) + ret(result_reg)
    target = len(units)
    units += c4(result_reg, 0) + ret(result_reg)
    units[at + 1] = (target - at) & 0xFFFF
    return units


def build_dex() -> bytes:
    init_void = (V, ())
    init_string = (V, (STRING,))
    string_equals = (Z, (OBJECT,))
    string_concat = (STRING, (STRING,))
    optional_of = (OPTIONAL, (OBJECT,))
    optional_of_nullable = (OPTIONAL, (OBJECT,))
    optional_empty = (OPTIONAL, ())
    optional_is_present = (Z, ())
    optional_is_empty = (Z, ())
    optional_get = (OBJECT, ())
    optional_or_else = (OBJECT, (OBJECT,))
    optional_map = (OPTIONAL, (FUNCTION,))
    optional_filter = (OPTIONAL, (PREDICATE,))
    optional_flat_map = (OPTIONAL, (FUNCTION,))
    optional_if_present = (V, (CONSUMER,))
    optional_if_present_or_else = (V, (CONSUMER, RUNNABLE))
    optional_or_else_get = (OBJECT, (SUPPLIER,))
    optional_or_else_throw = (OBJECT, ())
    optional_or_else_throw_supplier = (OBJECT, (SUPPLIER,))
    optional_equals = (Z, (OBJECT,))
    optional_hash_code = (I, ())
    optional_to_string = (STRING, ())
    predicate_test = (Z, (OBJECT,))
    function_apply = (OBJECT, (OBJECT,))
    consumer_accept = (V, (OBJECT,))
    supplier_get = (OBJECT, ())
    runnable_run = (V, ())
    flow_int = (I, ())

    protos = [
        init_void,
        init_string,
        string_equals,
        string_concat,
        optional_of,
        optional_of_nullable,
        optional_empty,
        optional_is_present,
        optional_is_empty,
        optional_get,
        optional_or_else,
        optional_map,
        optional_filter,
        optional_flat_map,
        optional_if_present,
        optional_if_present_or_else,
        optional_or_else_get,
        optional_or_else_throw,
        optional_or_else_throw_supplier,
        optional_equals,
        optional_hash_code,
        optional_to_string,
        predicate_test,
        function_apply,
        consumer_accept,
        supplier_get,
        runnable_run,
        flow_int,
    ]

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (STRING, b"equals", string_equals),
        (STRING, b"concat", string_concat),
        (OPTIONAL, b"of", optional_of),
        (OPTIONAL, b"ofNullable", optional_of_nullable),
        (OPTIONAL, b"empty", optional_empty),
        (OPTIONAL, b"isPresent", optional_is_present),
        (OPTIONAL, b"isEmpty", optional_is_empty),
        (OPTIONAL, b"get", optional_get),
        (OPTIONAL, b"orElse", optional_or_else),
        (OPTIONAL, b"map", optional_map),
        (OPTIONAL, b"filter", optional_filter),
        (OPTIONAL, b"flatMap", optional_flat_map),
        (OPTIONAL, b"ifPresent", optional_if_present),
        (OPTIONAL, b"ifPresentOrElse", optional_if_present_or_else),
        (OPTIONAL, b"orElseGet", optional_or_else_get),
        (OPTIONAL, b"orElseThrow", optional_or_else_throw),
        (OPTIONAL, b"orElseThrow", optional_or_else_throw_supplier),
        (OPTIONAL, b"equals", optional_equals),
        (OPTIONAL, b"hashCode", optional_hash_code),
        (OPTIONAL, b"toString", optional_to_string),
        (TEXT_PRED, b"<init>", init_string),
        (TEXT_PRED, b"test", predicate_test),
        (APPEND_FN, b"<init>", init_string),
        (APPEND_FN, b"apply", function_apply),
        (OPT_FN, b"<init>", init_string),
        (OPT_FN, b"apply", function_apply),
        (NULL_FN, b"<init>", init_void),
        (NULL_FN, b"apply", function_apply),
        (COUNT_CONSUMER, b"<init>", init_string),
        (COUNT_CONSUMER, b"accept", consumer_accept),
        (ZED_SUPPLIER, b"<init>", init_void),
        (ZED_SUPPLIER, b"get", supplier_get),
        (BOOM_SUPPLIER, b"<init>", init_void),
        (BOOM_SUPPLIER, b"get", supplier_get),
        (COUNT_RUNNABLE, b"<init>", init_void),
        (COUNT_RUNNABLE, b"run", runnable_run),
        (BOOM, b"<init>", init_void),
    ]
    method_defs += [(FLOW, name, flow_int) for name in FLOW_METHODS]

    field_defs = [
        (TEXT_PRED, b"target", STRING),
        (APPEND_FN, b"target", STRING),
        (OPT_FN, b"target", STRING),
        (COUNT_CONSUMER, b"target", STRING),
        (COUNT_CONSUMER, b"calls", I),
        (COUNT_CONSUMER, b"matches", I),
        (COUNT_RUNNABLE, b"runs", I),
    ]

    classes = [
        TEXT_PRED,
        APPEND_FN,
        OPT_FN,
        NULL_FN,
        COUNT_CONSUMER,
        ZED_SUPPLIER,
        BOOM_SUPPLIER,
        COUNT_RUNNABLE,
        BOOM,
        FLOW,
    ]
    class_interfaces = {
        TEXT_PRED: [PREDICATE],
        APPEND_FN: [FUNCTION],
        OPT_FN: [FUNCTION],
        NULL_FN: [FUNCTION],
        COUNT_CONSUMER: [CONSUMER],
        ZED_SUPPLIER: [SUPPLIER],
        BOOM_SUPPLIER: [SUPPLIER],
        COUNT_RUNNABLE: [RUNNABLE],
        BOOM: [],
        FLOW: [],
    }
    static_field_names = {
        COUNT_CONSUMER: (b"calls", b"matches"),
        COUNT_RUNNABLE: (b"runs",),
    }

    descriptors = [
        OBJECT,
        STRING,
        CONSUMER,
        PREDICATE,
        FUNCTION,
        SUPPLIER,
        RUNNABLE,
        OPTIONAL,
        TEXT_PRED,
        APPEND_FN,
        OPT_FN,
        NULL_FN,
        COUNT_CONSUMER,
        ZED_SUPPLIER,
        BOOM_SUPPLIER,
        COUNT_RUNNABLE,
        BOOM,
        FLOW,
        NPE,
        CCE,
        NOSE,
        I,
        V,
        Z,
    ]

    base_strings = [
        OBJECT,
        STRING,
        CONSUMER,
        PREDICATE,
        FUNCTION,
        SUPPLIER,
        RUNNABLE,
        OPTIONAL,
        TEXT_PRED,
        APPEND_FN,
        OPT_FN,
        NULL_FN,
        COUNT_CONSUMER,
        ZED_SUPPLIER,
        BOOM_SUPPLIER,
        COUNT_RUNNABLE,
        BOOM,
        FLOW,
        NPE,
        CCE,
        NOSE,
        I,
        V,
        Z,
        SOURCE,
        b"<init>",
        b"equals",
        b"concat",
        b"of",
        b"ofNullable",
        b"empty",
        b"isPresent",
        b"isEmpty",
        b"get",
        b"orElse",
        b"map",
        b"filter",
        b"flatMap",
        b"ifPresent",
        b"ifPresentOrElse",
        b"orElseGet",
        b"orElseThrow",
        b"hashCode",
        b"toString",
        b"test",
        b"apply",
        b"accept",
        b"run",
        b"target",
        b"calls",
        b"matches",
        b"runs",
        A,
        B,
        C,
        ZED,
        BANG,
        ABC,
        OPT_A,
        OPT_EMPTY,
        OPT_BANG_A,
        OPT_BANG_BANG_A,
        OPT_AB,
        OPT_ABC,
    ]
    base_strings += FLOW_METHODS

    def shorty_char(desc):
        if desc in (b"Z", b"B", b"C", b"S", b"I", b"J", b"F", b"D", b"V"):
            return desc
        return b"L"

    def shorty_of(proto):
        return shorty_char(proto[0]) + b"".join(shorty_char(p) for p in proto[1])

    strings = list(base_strings)
    for proto in protos:
        shorty = shorty_of(proto)
        if shorty not in strings:
            strings.append(shorty)
    assert len(set(strings)) == len(strings), "duplicate fixture string"
    order, S = dexfix.canonical_string_order(strings)

    descriptors = sorted(descriptors, key=lambda d: S[d])
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = sorted(set(protos), key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    MID = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}
    MI = {}
    for idx, (cls, name, proto) in enumerate(method_defs):
        if (cls, name) not in MI:
            MI[(cls, name)] = idx

    field_defs.sort(key=lambda f: (T[f[0]], S[f[1]], T[f[2]]))
    F = {(cls, name, ftype): i for i, (cls, name, ftype) in enumerate(field_defs)}
    field_count = len(field_defs)

    def optional_of_call(reg, value_reg):
        units = invoke(0x71, [value_reg], MI[(OPTIONAL, b"of")])
        units += move_result_object(reg)
        return units

    def optional_of_nullable_call(reg, value_reg):
        units = invoke(0x71, [value_reg], MI[(OPTIONAL, b"ofNullable")])
        units += move_result_object(reg)
        return units

    def optional_empty_call(reg):
        units = invoke(0x71, [], MI[(OPTIONAL, b"empty")])
        units += move_result_object(reg)
        return units

    def optional_call(reg, method, arg_regs=None):
        arg_regs = arg_regs or []
        units = invoke(0x6E, [reg] + arg_regs, MI[(OPTIONAL, method)])
        units += move_result_object(reg)
        return units

    def optional_void(reg, method, arg_regs):
        return invoke(0x6E, [reg] + arg_regs, MI[(OPTIONAL, method)])

    def optional_call_throw_supplier(reg, supplier_reg):
        units = invoke(
            0x6E,
            [reg, supplier_reg],
            MID[(OPTIONAL, b"orElseThrow", optional_or_else_throw_supplier)],
        )
        units += move_result_object(reg)
        return units

    def optional_void_throw_supplier(reg, supplier_reg):
        return invoke(
            0x6E,
            [reg, supplier_reg],
            MID[(OPTIONAL, b"orElseThrow", optional_or_else_throw_supplier)],
        )

    def optional_flag(units, reg, method):
        units += invoke(0x6E, [reg], MI[(OPTIONAL, method)])
        units += move_result(0)
        units += ret(0)
        return units

    def new_target(cls, target, reg, str_reg=6):
        units = const_string(str_reg, S[target])
        units += new_instance(reg, T[cls])
        units += invoke(0x70, [reg, str_reg], MI[(cls, b"<init>")])
        return units

    def new_empty(cls, reg):
        units = new_instance(reg, T[cls])
        units += invoke(0x70, [reg], MID[(cls, b"<init>", init_void)])
        return units

    def return_string_eq(units, expected, reg=0):
        units += const_string(1, S[expected])
        units += invoke(0x6E, [reg, 1], MI[(STRING, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units

    def return_int_eq(units, reg, expected):
        units += c32(1, expected)
        return branch_if_int_eq_true(units, reg, 1, 0)

    def catch_exc(build_body, exc):
        units = build_body()
        handler = len(units)
        units += move_exception(6)
        units += instance_of(7, 6, T[exc])
        units += ret(7)
        tries = [(0, handler, [(T[exc], handler)], None)]
        return units, 8, 0, 4, tries

    builders = {}

    def reg(cls, name, fn):
        builders[(cls, name)] = fn

    def init_object():
        units = invoke(0x70, [0], MI[(OBJECT, b"<init>")])
        units += return_void()
        return units, 1, 1, 1, ()

    def init_target(cls):
        def fn():
            units = invoke(0x70, [0], MI[(OBJECT, b"<init>")])
            units += iput_object(1, 0, F[(cls, b"target", STRING)])
            units += return_void()
            return units, 2, 2, 1, ()

        return fn

    reg(OBJECT, b"<init>", init_object)
    reg(BOOM, b"<init>", init_object)
    reg(NULL_FN, b"<init>", init_object)
    reg(ZED_SUPPLIER, b"<init>", init_object)
    reg(BOOM_SUPPLIER, b"<init>", init_object)
    reg(COUNT_RUNNABLE, b"<init>", init_object)
    reg(TEXT_PRED, b"<init>", init_target(TEXT_PRED))
    reg(APPEND_FN, b"<init>", init_target(APPEND_FN))
    reg(OPT_FN, b"<init>", init_target(OPT_FN))
    reg(COUNT_CONSUMER, b"<init>", init_target(COUNT_CONSUMER))

    def text_pred_test():
        units = iget_object(0, 1, F[(TEXT_PRED, b"target", STRING)])
        units += invoke(0x6E, [0, 2], MI[(STRING, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units, 3, 2, 2, ()

    reg(TEXT_PRED, b"test", text_pred_test)

    def append_apply():
        units = iget_object(0, 1, F[(APPEND_FN, b"target", STRING)])
        units += invoke(0x6E, [0, 2], MI[(STRING, b"concat")])
        units += move_result_object(0)
        units += ret_object(0)
        return units, 3, 2, 2, ()

    reg(APPEND_FN, b"apply", append_apply)

    def opt_apply():
        units = iget_object(0, 1, F[(OPT_FN, b"target", STRING)])
        units += invoke(0x6E, [2, 0], MI[(STRING, b"concat")])
        units += move_result_object(0)
        units += invoke(0x71, [0], MI[(OPTIONAL, b"of")])
        units += move_result_object(0)
        units += ret_object(0)
        return units, 3, 2, 2, ()

    reg(OPT_FN, b"apply", opt_apply)

    def nullfn_apply():
        units = c4(0, 0) + ret_object(0)
        return units, 3, 2, 1, ()

    reg(NULL_FN, b"apply", nullfn_apply)

    def zed_get():
        units = const_string(0, S[ZED])
        units += ret_object(0)
        return units, 2, 1, 0, ()

    reg(ZED_SUPPLIER, b"get", zed_get)

    def boom_get():
        units = new_instance(0, T[BOOM])
        units += invoke(0x70, [0], MI[(BOOM, b"<init>")])
        units += ret_object(0)
        return units, 2, 1, 1, ()

    reg(BOOM_SUPPLIER, b"get", boom_get)

    def count_consumer_accept():
        calls_idx = F[(COUNT_CONSUMER, b"calls", I)]
        matches_idx = F[(COUNT_CONSUMER, b"matches", I)]
        units = sget_int(0, calls_idx)
        units += add_int_lit8(0, 0, 1)
        units += sput_int(0, calls_idx)
        units += iget_object(0, 1, F[(COUNT_CONSUMER, b"target", STRING)])
        units += invoke(0x6E, [0, 2], MI[(STRING, b"equals")])
        units += move_result(0)
        op_at = len(units)
        units += [0x38 | (0 << 8), 0]
        units += sget_int(1, matches_idx)
        units += add_int_lit8(1, 1, 1)
        units += sput_int(1, matches_idx)
        target = len(units)
        units[op_at + 1] = (target - op_at) & 0xFFFF
        units += return_void()
        return units, 3, 2, 2, ()

    reg(COUNT_CONSUMER, b"accept", count_consumer_accept)

    def count_runnable_run():
        runs_idx = F[(COUNT_RUNNABLE, b"runs", I)]
        units = sget_int(0, runs_idx)
        units += add_int_lit8(0, 0, 1)
        units += sput_int(0, runs_idx)
        units += return_void()
        return units, 2, 1, 0, ()

    reg(COUNT_RUNNABLE, b"run", count_runnable_run)

    def reset_counters():
        units = c4(0, 0)
        units += sput_int(0, F[(COUNT_CONSUMER, b"calls", I)])
        units += sput_int(0, F[(COUNT_CONSUMER, b"matches", I)])
        units += sput_int(0, F[(COUNT_RUNNABLE, b"runs", I)])
        return units

    # Flow methods.

    def of_present_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += optional_call(0, b"toString")
        return return_string_eq(units, OPT_A), 8, 0, 4, ()

    def of_present_flag():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units = optional_flag(units, 0, b"isPresent")
        return units, 8, 0, 4, ()

    def of_present_get_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += optional_call(0, b"get")
        return return_string_eq(units, A), 8, 0, 4, ()

    def of_null_catch():
        def body():
            units = c4(1, 0)
            units += invoke(0x71, [1], MI[(OPTIONAL, b"of")])
            return units

        return catch_exc(body, NPE)

    def of_nullable_null_empty_flag():
        units = c4(1, 0)
        units += optional_of_nullable_call(0, 1)
        units = optional_flag(units, 0, b"isEmpty")
        return units, 8, 0, 4, ()

    def of_nullable_null_string():
        units = c4(1, 0)
        units += optional_of_nullable_call(0, 1)
        units += optional_call(0, b"toString")
        return return_string_eq(units, OPT_EMPTY), 8, 0, 4, ()

    def of_nullable_present_string():
        units = const_string(1, S[A])
        units += optional_of_nullable_call(0, 1)
        units += optional_call(0, b"toString")
        return return_string_eq(units, OPT_A), 8, 0, 4, ()

    def empty_flag():
        units = optional_empty_call(0)
        units = optional_flag(units, 0, b"isEmpty")
        return units, 8, 0, 4, ()

    def empty_string():
        units = optional_empty_call(0)
        units += optional_call(0, b"toString")
        return return_string_eq(units, OPT_EMPTY), 8, 0, 4, ()

    def empty_get_catch():
        def body():
            units = optional_empty_call(0)
            units += optional_call(0, b"get")
            return units

        return catch_exc(body, NOSE)

    def map_present_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += new_target(APPEND_FN, BANG, 2)
        units += optional_call(0, b"map", [2])
        units += optional_call(0, b"toString")
        return return_string_eq(units, OPT_BANG_A), 8, 0, 4, ()

    def map_empty_string():
        units = optional_empty_call(0)
        units += new_target(APPEND_FN, BANG, 2)
        units += optional_call(0, b"map", [2])
        units += optional_call(0, b"toString")
        return return_string_eq(units, OPT_EMPTY), 8, 0, 4, ()

    def map_null_result_empty_flag():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += new_empty(NULL_FN, 2)
        units += optional_call(0, b"map", [2])
        units = optional_flag(units, 0, b"isEmpty")
        return units, 8, 0, 4, ()

    def map_null_fn_catch():
        def body():
            units = const_string(1, S[A])
            units += optional_of_call(0, 1)
            units += c4(2, 0)
            units += optional_call(0, b"map", [2])
            return units

        return catch_exc(body, NPE)

    def map_empty_null_fn_catch():
        def body():
            units = optional_empty_call(0)
            units += c4(2, 0)
            units += optional_call(0, b"map", [2])
            return units

        return catch_exc(body, NPE)

    def map_chain_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += new_target(APPEND_FN, BANG, 2)
        units += optional_call(0, b"map", [2])
        units += new_target(APPEND_FN, BANG, 2)
        units += optional_call(0, b"map", [2])
        units += optional_call(0, b"toString")
        return return_string_eq(units, OPT_BANG_BANG_A), 8, 0, 4, ()

    def filter_true_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += new_target(TEXT_PRED, A, 2)
        units += optional_call(0, b"filter", [2])
        units += optional_call(0, b"toString")
        return return_string_eq(units, OPT_A), 8, 0, 4, ()

    def filter_false_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += new_target(TEXT_PRED, B, 2)
        units += optional_call(0, b"filter", [2])
        units += optional_call(0, b"toString")
        return return_string_eq(units, OPT_EMPTY), 8, 0, 4, ()

    def filter_empty_string():
        units = optional_empty_call(0)
        units += new_target(TEXT_PRED, A, 2)
        units += optional_call(0, b"filter", [2])
        units += optional_call(0, b"toString")
        return return_string_eq(units, OPT_EMPTY), 8, 0, 4, ()

    def filter_null_catch():
        def body():
            units = const_string(1, S[A])
            units += optional_of_call(0, 1)
            units += c4(2, 0)
            units += optional_call(0, b"filter", [2])
            return units

        return catch_exc(body, NPE)

    def filter_empty_null_catch():
        def body():
            units = optional_empty_call(0)
            units += c4(2, 0)
            units += optional_call(0, b"filter", [2])
            return units

        return catch_exc(body, NPE)

    def flat_map_present_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += new_target(OPT_FN, B, 2)
        units += optional_call(0, b"flatMap", [2])
        units += optional_call(0, b"toString")
        return return_string_eq(units, OPT_AB), 8, 0, 4, ()

    def flat_map_empty_string():
        units = optional_empty_call(0)
        units += new_target(OPT_FN, B, 2)
        units += optional_call(0, b"flatMap", [2])
        units += optional_call(0, b"toString")
        return return_string_eq(units, OPT_EMPTY), 8, 0, 4, ()

    def flat_map_null_result_catch():
        def body():
            units = const_string(1, S[A])
            units += optional_of_call(0, 1)
            units += new_empty(NULL_FN, 2)
            units += optional_call(0, b"flatMap", [2])
            return units

        return catch_exc(body, NPE)

    def flat_map_null_fn_catch():
        def body():
            units = const_string(1, S[A])
            units += optional_of_call(0, 1)
            units += c4(2, 0)
            units += optional_call(0, b"flatMap", [2])
            return units

        return catch_exc(body, NPE)

    def flat_map_non_optional_catch():
        def body():
            units = const_string(1, S[A])
            units += optional_of_call(0, 1)
            units += new_target(APPEND_FN, BANG, 2)
            units += optional_call(0, b"flatMap", [2])
            return units

        return catch_exc(body, CCE)

    def flat_map_chain_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += new_target(OPT_FN, B, 2)
        units += optional_call(0, b"flatMap", [2])
        units += new_target(OPT_FN, C, 2)
        units += optional_call(0, b"flatMap", [2])
        units += optional_call(0, b"toString")
        return return_string_eq(units, OPT_ABC), 8, 0, 4, ()

    def if_present_calls():
        units = reset_counters()
        units += const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += new_target(COUNT_CONSUMER, A, 2)
        units += optional_void(0, b"ifPresent", [2])
        units += sget_int(0, F[(COUNT_CONSUMER, b"calls", I)])
        units += ret(0)
        return units, 8, 0, 4, ()

    def if_present_matches():
        units = reset_counters()
        units += const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += new_target(COUNT_CONSUMER, A, 2)
        units += optional_void(0, b"ifPresent", [2])
        units += sget_int(0, F[(COUNT_CONSUMER, b"matches", I)])
        units += ret(0)
        return units, 8, 0, 4, ()

    def if_present_empty_calls():
        units = reset_counters()
        units += optional_empty_call(0)
        units += new_target(COUNT_CONSUMER, A, 2)
        units += optional_void(0, b"ifPresent", [2])
        units += sget_int(0, F[(COUNT_CONSUMER, b"calls", I)])
        units += ret(0)
        return units, 8, 0, 4, ()

    def if_present_null_catch():
        def body():
            units = const_string(1, S[A])
            units += optional_of_call(0, 1)
            units += c4(2, 0)
            units += optional_void(0, b"ifPresent", [2])
            return units

        return catch_exc(body, NPE)

    def ipoe_present_calls():
        units = reset_counters()
        units += const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += new_target(COUNT_CONSUMER, A, 2)
        units += new_empty(COUNT_RUNNABLE, 3)
        units += optional_void(0, b"ifPresentOrElse", [2, 3])
        units += sget_int(0, F[(COUNT_CONSUMER, b"calls", I)])
        units += ret(0)
        return units, 8, 0, 4, ()

    def ipoe_present_runs():
        units = reset_counters()
        units += const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += new_target(COUNT_CONSUMER, A, 2)
        units += new_empty(COUNT_RUNNABLE, 3)
        units += optional_void(0, b"ifPresentOrElse", [2, 3])
        units += sget_int(0, F[(COUNT_RUNNABLE, b"runs", I)])
        units += ret(0)
        return units, 8, 0, 4, ()

    def ipoe_empty_calls():
        units = reset_counters()
        units += optional_empty_call(0)
        units += new_target(COUNT_CONSUMER, A, 2)
        units += new_empty(COUNT_RUNNABLE, 3)
        units += optional_void(0, b"ifPresentOrElse", [2, 3])
        units += sget_int(0, F[(COUNT_CONSUMER, b"calls", I)])
        units += ret(0)
        return units, 8, 0, 4, ()

    def ipoe_empty_runs():
        units = reset_counters()
        units += optional_empty_call(0)
        units += new_target(COUNT_CONSUMER, A, 2)
        units += new_empty(COUNT_RUNNABLE, 3)
        units += optional_void(0, b"ifPresentOrElse", [2, 3])
        units += sget_int(0, F[(COUNT_RUNNABLE, b"runs", I)])
        units += ret(0)
        return units, 8, 0, 4, ()

    def ipoe_null_consumer_catch():
        def body():
            units = const_string(1, S[A])
            units += optional_of_call(0, 1)
            units += c4(2, 0)
            units += new_empty(COUNT_RUNNABLE, 3)
            units += optional_void(0, b"ifPresentOrElse", [2, 3])
            return units

        return catch_exc(body, NPE)

    def ipoe_null_action_catch():
        def body():
            units = optional_empty_call(0)
            units += new_target(COUNT_CONSUMER, A, 2)
            units += c4(3, 0)
            units += optional_void(0, b"ifPresentOrElse", [2, 3])
            return units

        return catch_exc(body, NPE)

    def or_else_get_present_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += new_empty(ZED_SUPPLIER, 2)
        units += optional_call(0, b"orElseGet", [2])
        return return_string_eq(units, A), 8, 0, 4, ()

    def or_else_get_empty_string():
        units = optional_empty_call(0)
        units += new_empty(ZED_SUPPLIER, 2)
        units += optional_call(0, b"orElseGet", [2])
        return return_string_eq(units, ZED), 8, 0, 4, ()

    def or_else_get_null_supplier_present_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += c4(2, 0)
        units += optional_call(0, b"orElseGet", [2])
        return return_string_eq(units, A), 8, 0, 4, ()

    def or_else_get_empty_null_catch():
        def body():
            units = optional_empty_call(0)
            units += c4(2, 0)
            units += optional_call(0, b"orElseGet", [2])
            return units

        return catch_exc(body, NPE)

    def or_else_throw_present_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += invoke(0x6E, [0], MID[(OPTIONAL, b"orElseThrow", optional_or_else_throw)])
        units += move_result_object(0)
        return return_string_eq(units, A), 8, 0, 4, ()

    def or_else_throw_empty_catch():
        def body():
            units = optional_empty_call(0)
            units += invoke(0x6E, [0], MID[(OPTIONAL, b"orElseThrow", optional_or_else_throw)])
            return units

        return catch_exc(body, NOSE)

    def or_else_throw_supplier_present_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += new_empty(BOOM_SUPPLIER, 2)
        units += optional_call_throw_supplier(0, 2)
        return return_string_eq(units, A), 8, 0, 4, ()

    def or_else_throw_supplier_empty_catch():
        def body():
            units = optional_empty_call(0)
            units += new_empty(BOOM_SUPPLIER, 2)
            units += optional_void_throw_supplier(0, 2)
            return units

        return catch_exc(body, BOOM)

    def or_else_throw_supplier_null_catch():
        def body():
            units = optional_empty_call(0)
            units += c4(2, 0)
            units += optional_void_throw_supplier(0, 2)
            return units

        return catch_exc(body, NPE)

    def equals_same_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += const_string(3, S[A])
        units += optional_of_call(2, 3)
        units += invoke(0x6E, [0, 2], MI[(OPTIONAL, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units, 8, 0, 4, ()

    def equals_different_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += const_string(3, S[B])
        units += optional_of_call(2, 3)
        units += invoke(0x6E, [0, 2], MI[(OPTIONAL, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units, 8, 0, 4, ()

    def equals_empty_both():
        units = optional_empty_call(0)
        units += optional_empty_call(2)
        units += invoke(0x6E, [0, 2], MI[(OPTIONAL, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units, 8, 0, 4, ()

    def equals_empty_present():
        units = optional_empty_call(0)
        units += const_string(3, S[A])
        units += optional_of_call(2, 3)
        units += invoke(0x6E, [0, 2], MI[(OPTIONAL, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units, 8, 0, 4, ()

    def equals_present_empty():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += optional_empty_call(2)
        units += invoke(0x6E, [0, 2], MI[(OPTIONAL, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units, 8, 0, 4, ()

    def equals_non_optional():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += const_string(2, S[A])
        units += invoke(0x6E, [0, 2], MI[(OPTIONAL, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units, 8, 0, 4, ()

    def equals_null():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += c4(2, 0)
        units += invoke(0x6E, [0, 2], MI[(OPTIONAL, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units, 8, 0, 4, ()

    def hash_code_empty():
        units = optional_empty_call(0)
        units += invoke(0x6E, [0], MI[(OPTIONAL, b"hashCode")])
        units += move_result(0)
        units = return_int_eq(units, 0, 0)
        return units, 8, 0, 4, ()

    def hash_code_string():
        units = const_string(1, S[ABC])
        units += optional_of_call(0, 1)
        units += invoke(0x6E, [0], MI[(OPTIONAL, b"hashCode")])
        units += move_result(0)
        units = return_int_eq(units, 0, 96354)
        return units, 8, 0, 4, ()

    def or_else_present_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += const_string(2, S[ZED])
        units += optional_call(0, b"orElse", [2])
        return return_string_eq(units, A), 8, 0, 4, ()

    def or_else_empty_string():
        units = optional_empty_call(0)
        units += const_string(2, S[ZED])
        units += optional_call(0, b"orElse", [2])
        return return_string_eq(units, ZED), 8, 0, 4, ()

    reg(FLOW, b"ofPresentString", of_present_string)
    reg(FLOW, b"ofPresentFlag", of_present_flag)
    reg(FLOW, b"ofPresentGetString", of_present_get_string)
    reg(FLOW, b"ofNullCatch", of_null_catch)
    reg(FLOW, b"ofNullableNullEmptyFlag", of_nullable_null_empty_flag)
    reg(FLOW, b"ofNullableNullString", of_nullable_null_string)
    reg(FLOW, b"ofNullablePresentString", of_nullable_present_string)
    reg(FLOW, b"emptyFlag", empty_flag)
    reg(FLOW, b"emptyString", empty_string)
    reg(FLOW, b"emptyGetCatch", empty_get_catch)
    reg(FLOW, b"mapPresentString", map_present_string)
    reg(FLOW, b"mapEmptyString", map_empty_string)
    reg(FLOW, b"mapNullResultEmptyFlag", map_null_result_empty_flag)
    reg(FLOW, b"mapNullFnCatch", map_null_fn_catch)
    reg(FLOW, b"mapEmptyNullFnCatch", map_empty_null_fn_catch)
    reg(FLOW, b"mapChainString", map_chain_string)
    reg(FLOW, b"filterTrueString", filter_true_string)
    reg(FLOW, b"filterFalseString", filter_false_string)
    reg(FLOW, b"filterEmptyString", filter_empty_string)
    reg(FLOW, b"filterNullCatch", filter_null_catch)
    reg(FLOW, b"filterEmptyNullCatch", filter_empty_null_catch)
    reg(FLOW, b"flatMapPresentString", flat_map_present_string)
    reg(FLOW, b"flatMapEmptyString", flat_map_empty_string)
    reg(FLOW, b"flatMapNullResultCatch", flat_map_null_result_catch)
    reg(FLOW, b"flatMapNullFnCatch", flat_map_null_fn_catch)
    reg(FLOW, b"flatMapNonOptionalCatch", flat_map_non_optional_catch)
    reg(FLOW, b"flatMapChainString", flat_map_chain_string)
    reg(FLOW, b"ifPresentCalls", if_present_calls)
    reg(FLOW, b"ifPresentMatches", if_present_matches)
    reg(FLOW, b"ifPresentEmptyCalls", if_present_empty_calls)
    reg(FLOW, b"ifPresentNullCatch", if_present_null_catch)
    reg(FLOW, b"ifPresentOrElsePresentCalls", ipoe_present_calls)
    reg(FLOW, b"ifPresentOrElsePresentRuns", ipoe_present_runs)
    reg(FLOW, b"ifPresentOrElseEmptyCalls", ipoe_empty_calls)
    reg(FLOW, b"ifPresentOrElseEmptyRuns", ipoe_empty_runs)
    reg(FLOW, b"ifPresentOrElseNullConsumerCatch", ipoe_null_consumer_catch)
    reg(FLOW, b"ifPresentOrElseNullActionCatch", ipoe_null_action_catch)
    reg(FLOW, b"orElseGetPresentString", or_else_get_present_string)
    reg(FLOW, b"orElseGetEmptyString", or_else_get_empty_string)
    reg(FLOW, b"orElseGetNullSupplierPresentString", or_else_get_null_supplier_present_string)
    reg(FLOW, b"orElseGetEmptyNullCatch", or_else_get_empty_null_catch)
    reg(FLOW, b"orElseThrowPresentString", or_else_throw_present_string)
    reg(FLOW, b"orElseThrowEmptyCatch", or_else_throw_empty_catch)
    reg(FLOW, b"orElseThrowSupplierPresentString", or_else_throw_supplier_present_string)
    reg(FLOW, b"orElseThrowSupplierEmptyCatch", or_else_throw_supplier_empty_catch)
    reg(FLOW, b"orElseThrowSupplierNullCatch", or_else_throw_supplier_null_catch)
    reg(FLOW, b"equalsSameString", equals_same_string)
    reg(FLOW, b"equalsDifferentString", equals_different_string)
    reg(FLOW, b"equalsEmptyBoth", equals_empty_both)
    reg(FLOW, b"equalsEmptyPresent", equals_empty_present)
    reg(FLOW, b"equalsPresentEmpty", equals_present_empty)
    reg(FLOW, b"equalsNonOptional", equals_non_optional)
    reg(FLOW, b"equalsNull", equals_null)
    reg(FLOW, b"hashCodeEmpty", hash_code_empty)
    reg(FLOW, b"hashCodeString", hash_code_string)
    reg(FLOW, b"orElsePresentString", or_else_present_string)
    reg(FLOW, b"orElseEmptyString", or_else_empty_string)

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    method_ids_off = proto_ids_off + 12 * len(protos)
    method_count = len(method_defs)
    class_defs_off = method_ids_off + 8 * method_count
    field_ids_off = class_defs_off + 32 * len(classes)
    data_off = field_ids_off + 8 * field_count

    class_indexes = sorted([(T[cls], cls) for cls in classes])

    type_list_offsets = {}
    type_list_blob = bytearray()

    def add_type_list(key, types_tuple):
        if key in type_list_offsets:
            return type_list_offsets[key]
        off = data_off + len(type_list_blob)
        type_list_offsets[key] = off
        type_list_blob.extend(struct.pack("<I", len(types_tuple)))
        for desc in types_tuple:
            type_list_blob.extend(struct.pack("<H", T[desc]))
        type_list_blob.extend(b"\x00" * ((-len(type_list_blob)) % 4))
        return off

    for return_desc, params in protos:
        if params:
            add_type_list(("proto", return_desc, params), tuple(params))
    interfaces_off_of = {}
    for _class_idx, cls in class_indexes:
        ifaces = class_interfaces[cls]
        if ifaces:
            ordered = tuple(sorted(ifaces, key=lambda d: T[d]))
            interfaces_off_of[cls] = add_type_list(("ifaces", cls), ordered)
        else:
            interfaces_off_of[cls] = 0

    string_data_off = data_off + len(type_list_blob)

    strings_blob = bytearray()
    string_offsets = []
    for text in strings:
        string_offsets.append(string_data_off + len(strings_blob))
        utf16_len = sum(1 for byte in text if (byte & 0xC0) != 0x80)
        strings_blob += uleb(utf16_len) + text + b"\x00"
    code_base = dexfix.align4(string_data_off + len(strings_blob))

    code_items = {}
    code_offsets = {}
    cursor = code_base
    for method_idx, (cls, name, _proto) in enumerate(method_defs):
        key = (cls, name)
        if key not in builders:
            continue
        units, regs, ins, outs, tries = builders[key]()
        item = code_item(units, regs, ins, outs, tries)
        code_items[method_idx] = item
        code_offsets[method_idx] = cursor
        cursor += dexfix.align4(len(item))

    class_datas = {}
    class_data_offsets = {}
    for class_idx, cls in class_indexes:
        direct = []
        virtual = []
        for method_idx, (mcls, name, _proto) in enumerate(method_defs):
            if mcls != cls:
                continue
            if name == b"<init>" or cls == FLOW:
                direct.append(method_idx)
            else:
                virtual.append(method_idx)
        static_fields = []
        instance_fields = []
        for idx, (fcls, fname, _ftype) in enumerate(field_defs):
            if fcls != cls:
                continue
            if fname in static_field_names.get(cls, ()):
                static_fields.append(idx)
            else:
                instance_fields.append(idx)

        data = bytearray()
        data += uleb(len(static_fields)) + uleb(len(instance_fields))
        data += uleb(len(direct)) + uleb(len(virtual))
        for members in (static_fields, instance_fields):
            previous = 0
            for field_idx in members:
                data += uleb(field_idx - previous)
                data += uleb(0x0009 if members is static_fields else 0x0001)
                previous = field_idx
        for members in (direct, virtual):
            previous = 0
            for method_idx in members:
                flags = 0x0009 if cls == FLOW else 0x0001
                data += uleb(method_idx - previous)
                data += uleb(flags)
                data += uleb(code_offsets[method_idx])
                previous = method_idx
        class_datas[cls] = bytes(data)
        class_data_offsets[cls] = cursor
        cursor += dexfix.align4(len(data))

    map_off = dexfix.align4(cursor)
    map_items = [
        (0x0000, 1, 0),
        (0x0001, len(strings), string_ids_off),
        (0x0002, len(TYPES), type_ids_off),
        (0x0003, len(protos), proto_ids_off),
        (0x0005, method_count, method_ids_off),
        (0x0006, len(classes), class_defs_off),
        (0x0004, field_count, field_ids_off),
    ]
    if type_list_blob:
        map_items.append((0x1001, 1, data_off))
    map_items += [
        (0x2002, len(strings), string_data_off),
        (0x2001, len(code_items), code_offsets[min(code_offsets)]),
        (0x2000, len(classes), class_data_offsets[class_indexes[0][1]]),
        (0x1000, 1, map_off),
    ]
    assert map_items == sorted(map_items, key=lambda item: item[2])
    file_size = map_off + 4 + 12 * len(map_items)

    header = bytearray(header_size)
    header[0:8] = b"dex\n035\x00"
    struct.pack_into("<I", header, 32, file_size)
    struct.pack_into("<I", header, 36, header_size)
    struct.pack_into("<I", header, 40, 0x12345678)
    struct.pack_into("<I", header, 52, map_off)
    struct.pack_into("<I", header, 56, len(strings))
    struct.pack_into("<I", header, 60, string_ids_off)
    struct.pack_into("<I", header, 64, len(TYPES))
    struct.pack_into("<I", header, 68, type_ids_off)
    struct.pack_into("<I", header, 72, len(protos))
    struct.pack_into("<I", header, 76, proto_ids_off)
    struct.pack_into("<I", header, 80, field_count)
    struct.pack_into("<I", header, 84, field_ids_off)
    struct.pack_into("<I", header, 88, method_count)
    struct.pack_into("<I", header, 92, method_ids_off)
    struct.pack_into("<I", header, 96, len(classes))
    struct.pack_into("<I", header, 100, class_defs_off)
    struct.pack_into("<I", header, 104, file_size - data_off)
    struct.pack_into("<I", header, 108, data_off)

    string_ids = b"".join(struct.pack("<I", string_offsets[i]) for i in order)
    type_ids = b"".join(struct.pack("<I", idx) for idx in TYPES)
    protos_blob = b""
    for return_desc, params in protos:
        shorty = shorty_of((return_desc, params))
        parameters_off = type_list_offsets.get(("proto", return_desc, params), 0)
        protos_blob += struct.pack("<III", S[shorty], T[return_desc], parameters_off)
    fields_blob = b""
    for cls, name, ftype in field_defs:
        fields_blob += struct.pack("<HHI", T[cls], T[ftype], S[name])
    methods_blob = b""
    for cls, name, proto in method_defs:
        methods_blob += struct.pack("<HHI", T[cls], proto_index[proto], S[name])

    super_of = {cls: OBJECT for cls in classes}
    class_defs_blob = b""
    for class_idx, cls in class_indexes:
        class_defs_blob += struct.pack(
            "<8I",
            class_idx,
            0x1,
            T[super_of[cls]],
            interfaces_off_of[cls],
            S[SOURCE],
            0,
            class_data_offsets[cls],
            0,
        )

    body = bytearray()
    body += header + string_ids + type_ids + protos_blob + methods_blob + class_defs_blob + fields_blob
    assert len(body) == data_off, (len(body), data_off)
    body += type_list_blob
    assert len(body) == string_data_off
    body += strings_blob
    body += b"\x00" * (code_base - len(body))
    for method_idx in sorted(code_items):
        assert len(body) == code_offsets[method_idx]
        body += code_items[method_idx]
        body += b"\x00" * (dexfix.align4(len(body)) - len(body))
    for _class_idx, cls in class_indexes:
        assert len(body) == class_data_offsets[cls]
        body += class_datas[cls]
        body += b"\x00" * (dexfix.align4(len(body)) - len(body))
    body += b"\x00" * (map_off - len(body))
    body += struct.pack("<I", len(map_items))
    for item_type, size, off in map_items:
        assert off % 4 == 0, (item_type, off)
        body += struct.pack("<HHII", item_type, 0, size, off)
    assert len(body) == file_size, (len(body), file_size)

    dexfix.write_integrity(body)
    return bytes(body)


def main() -> int:
    data = build_dex()
    digest = hashlib.sha256(data).hexdigest()
    if EXPECTED_SHA256 == "PLACEHOLDER":
        print(f"dex {len(data)} {digest} cases {len(FLOW_METHODS)}")
        return 0
    if len(data) != EXPECTED_SIZE or digest != EXPECTED_SHA256:
        print(
            f"FAIL: classes_optional.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, {len(FLOW_METHODS)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
