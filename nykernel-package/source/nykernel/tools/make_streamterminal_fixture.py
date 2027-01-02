#!/usr/bin/env python3
"""Build `userprog/classes_streamterminal.dex`.

Proves the next real `java.util.stream.Stream` methods over 44 cases:
peek(Consumer), findFirst(), findAny(), min(Comparator), max(Comparator),
both reduce() overloads with a real DEX BinaryOperator, the synthetic
java.util.Optional handle, chained pipelines, and catchable refusals.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_streamterminal.dex"

EXPECTED_SHA256 = "1b12d1cfd3016547585c43233fa01eb16c902a20d227dcaf2ce9eca933ae554b"
EXPECTED_SIZE = 7852

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
OBJECT_ARRAY = b"[Ljava/lang/Object;"
CONSUMER = b"Ljava/util/function/Consumer;"
PREDICATE = b"Ljava/util/function/Predicate;"
FUNCTION = b"Ljava/util/function/Function;"
BINARY_OPERATOR = b"Ljava/util/function/BinaryOperator;"
COMPARATOR = b"Ljava/util/Comparator;"
STREAM = b"Ljava/util/stream/Stream;"
LIST = b"Ljava/util/List;"
OPTIONAL = b"Ljava/util/Optional;"
TEXT_PRED = b"Lnyrqis/apk/TextPred;"
APPEND_FN = b"Lnyrqis/apk/AppendFn;"
COUNT_CONSUMER = b"Lnyrqis/apk/CountConsumer;"
CONCAT_OP = b"Lnyrqis/apk/ConcatOp;"
ASC_CMP = b"Lnyrqis/apk/AscCmp;"
NULL_FN = b"Lnyrqis/apk/NullFn;"
FLOW = b"Lnyrqis/apk/StreamTerminalFlow;"
NPE = b"Ljava/lang/NullPointerException;"
CCE = b"Ljava/lang/ClassCastException;"
NOSE = b"Ljava/util/NoSuchElementException;"
SOURCE = b"StreamTerminalFlow.java"

I = b"I"
V = b"V"
Z = b"Z"
J = b"J"

NL_ABC = b"a\nb\nc"
NL_BA = b"b\na"
NL_AB = b"a\nb"
NL_ABA = b"a\nb\na"
NL_CAB = b"c\na\nb"
NL_CA = b"c\na"
NL_BAB = b"b\na\nb"
NL_XY = b"x\ny"
EMPTY = b""
A = b"a"
B = b"b"
C = b"c"
ZED = b"z"
BANG = b"!"
ABC = b"abc"
CAB = b"cab"
ZA = b"za"
AA = b"aa"
BANG_AB = b"!a!b"
BR_AB = b"[a, b]"
OPT_A = b"Optional[a]"
OPT_B = b"Optional[b]"
OPT_C = b"Optional[c]"
OPT_EMPTY = b"Optional.empty"
OPT_ABC = b"Optional[abc]"
OPT_XY = b"Optional[xy]"
OPT_BANG_A = b"Optional[!a]"

FLOW_METHODS = [
    b"findFirstPresentString",
    b"findFirstEmptyString",
    b"findFirstPresentFlag",
    b"findFirstEmptyFlag",
    b"findFirstGetString",
    b"findFirstOrElseString",
    b"findFirstOrElsePresentString",
    b"findFirstEmptyGetCatch",
    b"findFirstAfterFilterString",
    b"findFirstAfterMapString",
    b"findFirstAfterSortedString",
    b"findAnyPresentString",
    b"findAnyEmptyString",
    b"findAnyGetString",
    b"findAnySingleString",
    b"minString",
    b"maxString",
    b"minSingleString",
    b"maxSingleString",
    b"minEmptyString",
    b"maxEmptyString",
    b"minDuplicatesString",
    b"minNullCmpCatch",
    b"maxNullCmpCatch",
    b"reduceIdentityString",
    b"reduceIdentityEmptyString",
    b"reduceIdentitySingleString",
    b"reduceIdentityOrderString",
    b"reduceNoIdentityString",
    b"reduceNoIdentitySingleString",
    b"reduceNoIdentityEmptyString",
    b"reduceNoIdentityTwoString",
    b"reduceNullOpCatch",
    b"reduceNoIdentityNullOpCatch",
    b"reduceAfterFilterString",
    b"reduceAfterMapString",
    b"reduceNullItemCatch",
    b"peekCount",
    b"peekCalls",
    b"peekMatches",
    b"peekEmptyCalls",
    b"peekThenToListString",
    b"peekThenFilterCount",
    b"peekNullCatch",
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


def cwide(reg, value):
    units = [0x18 | (reg << 8)]
    bits = value & 0xFFFFFFFFFFFFFFFF
    for shift in (0, 16, 32, 48):
        units.append((bits >> shift) & 0xFFFF)
    return units


def cw16(reg, value):
    return [0x16 | (reg << 8), value & 0xFFFF]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_result_wide(reg):
    return [0x0B | (reg << 8)]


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


def array_length(dst, array_reg):
    return [0x21 | (dst << 8) | (array_reg << 12)]


def aget_object(dst, array_reg, index_reg):
    return [0x46 | (dst << 8), array_reg | (index_reg << 8)]


def add_int_lit8(dst, src, lit):
    return [0xD8 | (dst << 8), src | ((lit & 0xFF) << 8)]


def cmp_long(dst, a, b):
    return [0x31 | (dst << 8), a | (b << 8)]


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


def branch_if_eqz_false_then_true(units, reg, result_reg):
    at = len(units)
    units += [0x38 | (reg << 8), 0]
    units += c4(result_reg, 0) + ret(result_reg)
    target = len(units)
    units += c4(result_reg, 1) + ret(result_reg)
    units[at + 1] = (target - at) & 0xFFFF
    return units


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
    string_lines = (STREAM, ())
    string_compare_to = (I, (STRING,))
    predicate_test = (Z, (OBJECT,))
    function_apply = (OBJECT, (OBJECT,))
    consumer_accept = (V, (OBJECT,))
    binary_apply = (OBJECT, (OBJECT, OBJECT))
    comparator_compare = (I, (OBJECT, OBJECT))
    stream_filter = (STREAM, (PREDICATE,))
    stream_map = (STREAM, (FUNCTION,))
    stream_to_list = (LIST, ())
    stream_count = (J, ())
    stream_identity = (STREAM, ())
    stream_peek = (STREAM, (CONSUMER,))
    stream_find_first = (OPTIONAL, ())
    stream_find_any = (OPTIONAL, ())
    stream_min = (OPTIONAL, (COMPARATOR,))
    stream_max = (OPTIONAL, (COMPARATOR,))
    stream_reduce_one = (OPTIONAL, (BINARY_OPERATOR,))
    stream_reduce_two = (OBJECT, (OBJECT, BINARY_OPERATOR))
    optional_is_present = (Z, ())
    optional_get = (OBJECT, ())
    optional_or_else = (OBJECT, (OBJECT,))
    list_to_string = (STRING, ())
    flow_int = (I, ())

    protos = [
        init_void,
        init_string,
        string_equals,
        string_concat,
        string_lines,
        string_compare_to,
        predicate_test,
        function_apply,
        consumer_accept,
        binary_apply,
        comparator_compare,
        stream_filter,
        stream_map,
        stream_to_list,
        stream_count,
        stream_identity,
        stream_peek,
        stream_find_first,
        stream_find_any,
        stream_min,
        stream_max,
        stream_reduce_one,
        stream_reduce_two,
        optional_is_present,
        optional_get,
        optional_or_else,
        list_to_string,
        flow_int,
    ]

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (STRING, b"equals", string_equals),
        (STRING, b"concat", string_concat),
        (STRING, b"lines", string_lines),
        (STRING, b"compareTo", string_compare_to),
        (TEXT_PRED, b"<init>", init_string),
        (TEXT_PRED, b"test", predicate_test),
        (APPEND_FN, b"<init>", init_string),
        (APPEND_FN, b"apply", function_apply),
        (COUNT_CONSUMER, b"<init>", init_string),
        (COUNT_CONSUMER, b"accept", consumer_accept),
        (CONCAT_OP, b"<init>", init_void),
        (CONCAT_OP, b"apply", binary_apply),
        (ASC_CMP, b"<init>", init_void),
        (ASC_CMP, b"compare", comparator_compare),
        (NULL_FN, b"<init>", init_void),
        (NULL_FN, b"apply", function_apply),
        (STREAM, b"filter", stream_filter),
        (STREAM, b"map", stream_map),
        (STREAM, b"toList", stream_to_list),
        (STREAM, b"count", stream_count),
        (STREAM, b"sorted", stream_identity),
        (STREAM, b"distinct", stream_identity),
        (STREAM, b"peek", stream_peek),
        (STREAM, b"findFirst", stream_find_first),
        (STREAM, b"findAny", stream_find_any),
        (STREAM, b"min", stream_min),
        (STREAM, b"max", stream_max),
        (STREAM, b"reduce", stream_reduce_one),
        (STREAM, b"reduce", stream_reduce_two),
        (OPTIONAL, b"isPresent", optional_is_present),
        (OPTIONAL, b"isEmpty", optional_is_present),
        (OPTIONAL, b"get", optional_get),
        (OPTIONAL, b"orElse", optional_or_else),
        (OPTIONAL, b"toString", list_to_string),
        (LIST, b"toString", list_to_string),
    ]
    method_defs += [(FLOW, name, flow_int) for name in FLOW_METHODS]

    field_defs = [
        (TEXT_PRED, b"target", STRING),
        (APPEND_FN, b"target", STRING),
        (COUNT_CONSUMER, b"target", STRING),
        (COUNT_CONSUMER, b"calls", I),
        (COUNT_CONSUMER, b"matches", I),
    ]

    classes = [TEXT_PRED, APPEND_FN, COUNT_CONSUMER, CONCAT_OP, ASC_CMP, NULL_FN, FLOW]
    class_interfaces = {
        TEXT_PRED: [PREDICATE],
        APPEND_FN: [FUNCTION],
        COUNT_CONSUMER: [CONSUMER],
        CONCAT_OP: [BINARY_OPERATOR],
        ASC_CMP: [COMPARATOR],
        NULL_FN: [FUNCTION],
        FLOW: [],
    }

    descriptors = [
        OBJECT,
        STRING,
        OBJECT_ARRAY,
        CONSUMER,
        PREDICATE,
        FUNCTION,
        BINARY_OPERATOR,
        COMPARATOR,
        STREAM,
        LIST,
        OPTIONAL,
        TEXT_PRED,
        APPEND_FN,
        COUNT_CONSUMER,
        CONCAT_OP,
        ASC_CMP,
        NULL_FN,
        FLOW,
        NPE,
        CCE,
        NOSE,
        I,
        V,
        Z,
        J,
    ]

    base_strings = [
        OBJECT,
        STRING,
        OBJECT_ARRAY,
        CONSUMER,
        PREDICATE,
        FUNCTION,
        BINARY_OPERATOR,
        COMPARATOR,
        STREAM,
        LIST,
        OPTIONAL,
        TEXT_PRED,
        APPEND_FN,
        COUNT_CONSUMER,
        CONCAT_OP,
        ASC_CMP,
        NULL_FN,
        FLOW,
        NPE,
        CCE,
        NOSE,
        I,
        V,
        Z,
        J,
        SOURCE,
        b"<init>",
        b"equals",
        b"concat",
        b"lines",
        b"compareTo",
        b"test",
        b"apply",
        b"accept",
        b"compare",
        b"filter",
        b"map",
        b"toList",
        b"count",
        b"sorted",
        b"distinct",
        b"peek",
        b"findFirst",
        b"findAny",
        b"min",
        b"max",
        b"reduce",
        b"isPresent",
        b"isEmpty",
        b"get",
        b"orElse",
        b"toString",
        b"target",
        b"calls",
        b"matches",
        NL_ABC,
        NL_BA,
        NL_AB,
        NL_ABA,
        NL_CAB,
        NL_CA,
        NL_BAB,
        NL_XY,
        EMPTY,
        A,
        B,
        C,
        ZED,
        BANG,
        ABC,
        CAB,
        ZA,
        AA,
        BANG_AB,
        BR_AB,
        OPT_A,
        OPT_B,
        OPT_C,
        OPT_EMPTY,
        OPT_ABC,
        OPT_XY,
        OPT_BANG_A,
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

    def lines_stream(text, reg=0):
        units = const_string(reg, S[text])
        units += invoke(0x6E, [reg], MI[(STRING, b"lines")])
        units += move_result_object(reg)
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

    def stream_filter(reg, pred_reg):
        units = invoke(0x72, [reg, pred_reg], MI[(STREAM, b"filter")])
        units += move_result_object(reg)
        return units

    def stream_map(reg, fn_reg):
        units = invoke(0x72, [reg, fn_reg], MI[(STREAM, b"map")])
        units += move_result_object(reg)
        return units

    def stream_peek(reg, consumer_reg):
        units = invoke(0x72, [reg, consumer_reg], MI[(STREAM, b"peek")])
        units += move_result_object(reg)
        return units

    def emit_sorted(reg):
        units = invoke(0x72, [reg], MID[(STREAM, b"sorted", stream_identity)])
        units += move_result_object(reg)
        return units

    def emit_distinct(reg):
        units = invoke(0x72, [reg], MID[(STREAM, b"distinct", stream_identity)])
        units += move_result_object(reg)
        return units

    def emit_find_first(reg):
        units = invoke(0x72, [reg], MI[(STREAM, b"findFirst")])
        units += move_result_object(reg)
        return units

    def emit_find_any(reg):
        units = invoke(0x72, [reg], MI[(STREAM, b"findAny")])
        units += move_result_object(reg)
        return units

    def emit_minmax(reg, method, cmp_reg):
        units = invoke(0x72, [reg, cmp_reg], MI[(STREAM, method)])
        units += move_result_object(reg)
        return units

    def emit_reduce_one(reg, op_reg):
        units = invoke(0x72, [reg, op_reg], MID[(STREAM, b"reduce", stream_reduce_one)])
        units += move_result_object(reg)
        return units

    def emit_reduce_two(reg, identity_reg, op_reg):
        units = invoke(
            0x72, [reg, identity_reg, op_reg], MID[(STREAM, b"reduce", stream_reduce_two)]
        )
        units += move_result_object(reg)
        return units

    def emit_optional(method, reg):
        units = invoke(0x72, [reg], MI[(OPTIONAL, method)])
        units += move_result_object(reg)
        return units

    def return_long_eq(units, expected, stream_reg=0):
        units += invoke(0x72, [stream_reg], MI[(STREAM, b"count")])
        units += move_result_wide(1)
        units += cw16(3, expected)
        units += cmp_long(5, 1, 3)
        units = branch_if_eqz_false_then_true(units, 5, 0)
        return units

    def return_string_eq(units, expected, reg=0):
        units += const_string(1, S[expected])
        units += invoke(0x6E, [reg, 1], MI[(STRING, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units

    def return_to_list_string(units, expected, stream_reg=0):
        units += invoke(0x72, [stream_reg], MI[(STREAM, b"toList")])
        units += move_result_object(0)
        units += invoke(0x72, [0], MI[(LIST, b"toString")])
        units += move_result_object(0)
        units += const_string(1, S[expected])
        units += invoke(0x6E, [0, 1], MI[(STRING, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units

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
    reg(TEXT_PRED, b"<init>", init_target(TEXT_PRED))
    reg(APPEND_FN, b"<init>", init_target(APPEND_FN))
    reg(COUNT_CONSUMER, b"<init>", init_target(COUNT_CONSUMER))

    def text_pred_test():
        # regs=3, ins=2: v0 local, v1 this, v2 arg.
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

    def nullfn_apply():
        # regs=3, ins=2: v0 local, v1 this, v2 arg. Always returns null.
        units = c4(0, 0) + ret_object(0)
        return units, 3, 2, 1, ()

    reg(NULL_FN, b"<init>", init_object)
    reg(NULL_FN, b"apply", nullfn_apply)

    def count_consumer_accept():
        # regs=3, ins=2: v0, v1 locals? layout: v0 local, v1 this, v2 arg.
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

    def concat_op_apply():
        # regs=4, ins=3: v0 local, v1 this, v2 arg a, v3 arg b.
        units = [0x1F | (2 << 8), T[STRING] & 0xFFFF]
        units += [0x1F | (3 << 8), T[STRING] & 0xFFFF]
        units += invoke(0x72, [2, 3], MI[(STRING, b"concat")])
        units += move_result_object(0)
        units += ret_object(0)
        return units, 4, 3, 2, ()

    reg(CONCAT_OP, b"<init>", init_object)
    reg(CONCAT_OP, b"apply", concat_op_apply)

    def asc_cmp_compare():
        # regs=4, ins=3: v0 local, v1 this, v2 arg a, v3 arg b.
        units = [0x1F | (2 << 8), T[STRING] & 0xFFFF]
        units += [0x1F | (3 << 8), T[STRING] & 0xFFFF]
        units += invoke(0x72, [2, 3], MI[(STRING, b"compareTo")])
        units += move_result(0)
        units += ret(0)
        return units, 4, 3, 2, ()

    reg(ASC_CMP, b"<init>", init_object)
    reg(ASC_CMP, b"compare", asc_cmp_compare)

    # Flow methods.
    def find_first_optional_string(text, expected):
        units = lines_stream(text, 0)
        units += emit_find_first(0)
        units += emit_optional(b"toString", 0)
        return return_string_eq(units, expected), 8, 0, 4, ()

    def find_first_flag(text):
        units = lines_stream(text, 0)
        units += emit_find_first(0)
        units += invoke(0x72, [0], MI[(OPTIONAL, b"isPresent")])
        units += move_result(0)
        units += ret(0)
        return units, 8, 0, 4, ()

    def find_first_get_string(text, expected):
        units = lines_stream(text, 0)
        units += emit_find_first(0)
        units += emit_optional(b"get", 0)
        return return_string_eq(units, expected), 8, 0, 4, ()

    def find_first_or_else_string(text, other, expected):
        units = lines_stream(text, 0)
        units += emit_find_first(0)
        units += const_string(1, S[other])
        units += invoke(0x72, [0, 1], MI[(OPTIONAL, b"orElse")])
        units += move_result_object(0)
        return return_string_eq(units, expected), 8, 0, 4, ()

    def find_first_empty_get_catch():
        def body():
            units = lines_stream(EMPTY, 0)
            units += emit_find_first(0)
            units += invoke(0x72, [0], MI[(OPTIONAL, b"get")])
            return units

        return catch_exc(body, NOSE)

    def find_first_after_filter_string():
        units = lines_stream(NL_ABA, 0)
        units += new_target(TEXT_PRED, B, 1)
        units += stream_filter(0, 1)
        units += emit_find_first(0)
        units += emit_optional(b"toString", 0)
        return return_string_eq(units, OPT_B), 8, 0, 4, ()

    def find_first_after_map_string():
        units = lines_stream(NL_AB, 0)
        units += new_target(APPEND_FN, BANG, 1)
        units += stream_map(0, 1)
        units += emit_find_first(0)
        units += emit_optional(b"toString", 0)
        return return_string_eq(units, OPT_BANG_A), 8, 0, 4, ()

    def find_first_after_sorted_string():
        units = lines_stream(NL_BA, 0)
        units += emit_sorted(0)
        units += emit_find_first(0)
        units += emit_optional(b"toString", 0)
        return return_string_eq(units, OPT_A), 8, 0, 4, ()

    def find_any_optional_string(text, expected):
        units = lines_stream(text, 0)
        units += emit_find_any(0)
        units += emit_optional(b"toString", 0)
        return return_string_eq(units, expected), 8, 0, 4, ()

    def find_any_get_string(text, expected):
        units = lines_stream(text, 0)
        units += emit_find_any(0)
        units += emit_optional(b"get", 0)
        return return_string_eq(units, expected), 8, 0, 4, ()

    def minmax_optional_string(text, method, expected):
        units = lines_stream(text, 0)
        units += new_empty(ASC_CMP, 1)
        units += emit_minmax(0, method, 1)
        units += emit_optional(b"toString", 0)
        return return_string_eq(units, expected), 8, 0, 4, ()

    def minmax_null_cmp_catch(method):
        def body():
            units = lines_stream(NL_ABC, 0)
            units += c4(1, 0)
            units += invoke(0x72, [0, 1], MI[(STREAM, method)])
            return units

        return catch_exc(body, NPE)

    def reduce_identity_string(text, identity, expected):
        units = lines_stream(text, 0)
        units += new_empty(CONCAT_OP, 1)
        units += const_string(2, S[identity])
        units += emit_reduce_two(0, 2, 1)
        return return_string_eq(units, expected), 8, 0, 4, ()

    def reduce_no_identity_string(text, expected):
        units = lines_stream(text, 0)
        units += new_empty(CONCAT_OP, 1)
        units += emit_reduce_one(0, 1)
        units += emit_optional(b"toString", 0)
        return return_string_eq(units, expected), 8, 0, 4, ()

    def reduce_null_op_catch():
        def body():
            units = lines_stream(NL_AB, 0)
            units += const_string(2, S[A])
            units += c4(1, 0)
            units += invoke(0x72, [0, 2, 1], MID[(STREAM, b"reduce", stream_reduce_two)])
            return units

        return catch_exc(body, NPE)

    def reduce_no_identity_null_op_catch():
        def body():
            units = lines_stream(NL_AB, 0)
            units += c4(1, 0)
            units += invoke(0x72, [0, 1], MID[(STREAM, b"reduce", stream_reduce_one)])
            return units

        return catch_exc(body, NPE)

    def reduce_after_filter_string():
        units = lines_stream(NL_ABA, 0)
        units += new_target(TEXT_PRED, A, 1)
        units += stream_filter(0, 1)
        units += new_empty(CONCAT_OP, 1)
        units += const_string(2, S[EMPTY])
        units += emit_reduce_two(0, 2, 1)
        return return_string_eq(units, AA), 8, 0, 4, ()

    def reduce_after_map_string():
        units = lines_stream(NL_AB, 0)
        units += new_target(APPEND_FN, BANG, 1)
        units += stream_map(0, 1)
        units += new_empty(CONCAT_OP, 1)
        units += const_string(2, S[EMPTY])
        units += emit_reduce_two(0, 2, 1)
        return return_string_eq(units, BANG_AB), 8, 0, 4, ()

    def reduce_null_item_catch():
        def body():
            units = lines_stream(NL_AB, 0)
            units += new_empty(NULL_FN, 1)
            units += stream_map(0, 1)
            units += new_empty(CONCAT_OP, 1)
            units += emit_reduce_one(0, 1)
            return units

        return catch_exc(body, NPE)

    def reset_consumer_counts():
        calls_idx = F[(COUNT_CONSUMER, b"calls", I)]
        matches_idx = F[(COUNT_CONSUMER, b"matches", I)]
        units = c4(0, 0)
        units += sput_int(0, calls_idx)
        units += sput_int(0, matches_idx)
        return units

    def peek_count_case():
        units = reset_consumer_counts()
        units += lines_stream(NL_ABC, 0)
        units += new_target(COUNT_CONSUMER, B, 1)
        units += stream_peek(0, 1)
        units = return_long_eq(units, 3)
        return units, 8, 0, 4, ()

    def peek_calls_case():
        calls_idx = F[(COUNT_CONSUMER, b"calls", I)]
        units = reset_consumer_counts()
        units += lines_stream(NL_ABC, 0)
        units += new_target(COUNT_CONSUMER, B, 1)
        units += stream_peek(0, 1)
        units += sget_int(0, calls_idx)
        units += ret(0)
        return units, 8, 0, 4, ()

    def peek_matches_case():
        matches_idx = F[(COUNT_CONSUMER, b"matches", I)]
        units = reset_consumer_counts()
        units += lines_stream(NL_ABC, 0)
        units += new_target(COUNT_CONSUMER, B, 1)
        units += stream_peek(0, 1)
        units += sget_int(0, matches_idx)
        units += ret(0)
        return units, 8, 0, 4, ()

    def peek_empty_calls_case():
        calls_idx = F[(COUNT_CONSUMER, b"calls", I)]
        units = reset_consumer_counts()
        units += lines_stream(EMPTY, 0)
        units += new_target(COUNT_CONSUMER, A, 1)
        units += stream_peek(0, 1)
        units += sget_int(0, calls_idx)
        units += ret(0)
        return units, 8, 0, 4, ()

    def peek_then_to_list_string():
        units = reset_consumer_counts()
        units += lines_stream(NL_AB, 0)
        units += new_target(COUNT_CONSUMER, A, 1)
        units += stream_peek(0, 1)
        units = return_to_list_string(units, BR_AB)
        return units, 8, 0, 4, ()

    def peek_then_filter_count():
        units = reset_consumer_counts()
        units += lines_stream(NL_ABA, 0)
        units += new_target(COUNT_CONSUMER, A, 1)
        units += stream_peek(0, 1)
        units += new_target(TEXT_PRED, A, 1)
        units += stream_filter(0, 1)
        units = return_long_eq(units, 2)
        return units, 8, 0, 4, ()

    def peek_null_catch():
        def body():
            units = lines_stream(NL_AB, 0)
            units += c4(1, 0)
            units += invoke(0x72, [0, 1], MI[(STREAM, b"peek")])
            return units

        return catch_exc(body, NPE)

    reg(FLOW, b"findFirstPresentString", lambda: find_first_optional_string(NL_AB, OPT_A))
    reg(FLOW, b"findFirstEmptyString", lambda: find_first_optional_string(EMPTY, OPT_EMPTY))
    reg(FLOW, b"findFirstPresentFlag", lambda: find_first_flag(NL_AB))
    reg(FLOW, b"findFirstEmptyFlag", lambda: find_first_flag(EMPTY))
    reg(FLOW, b"findFirstGetString", lambda: find_first_get_string(NL_AB, A))
    reg(FLOW, b"findFirstOrElseString", lambda: find_first_or_else_string(EMPTY, ZED, ZED))
    reg(FLOW, b"findFirstOrElsePresentString", lambda: find_first_or_else_string(NL_AB, ZED, A))
    reg(FLOW, b"findFirstEmptyGetCatch", find_first_empty_get_catch)
    reg(FLOW, b"findFirstAfterFilterString", find_first_after_filter_string)
    reg(FLOW, b"findFirstAfterMapString", find_first_after_map_string)
    reg(FLOW, b"findFirstAfterSortedString", find_first_after_sorted_string)
    reg(FLOW, b"findAnyPresentString", lambda: find_any_optional_string(NL_AB, OPT_A))
    reg(FLOW, b"findAnyEmptyString", lambda: find_any_optional_string(EMPTY, OPT_EMPTY))
    reg(FLOW, b"findAnyGetString", lambda: find_any_get_string(NL_CA, C))
    reg(FLOW, b"findAnySingleString", lambda: find_any_optional_string(A, OPT_A))
    reg(FLOW, b"minString", lambda: minmax_optional_string(NL_CAB, b"min", OPT_A))
    reg(FLOW, b"maxString", lambda: minmax_optional_string(NL_CAB, b"max", OPT_C))
    reg(FLOW, b"minSingleString", lambda: minmax_optional_string(A, b"min", OPT_A))
    reg(FLOW, b"maxSingleString", lambda: minmax_optional_string(A, b"max", OPT_A))
    reg(FLOW, b"minEmptyString", lambda: minmax_optional_string(EMPTY, b"min", OPT_EMPTY))
    reg(FLOW, b"maxEmptyString", lambda: minmax_optional_string(EMPTY, b"max", OPT_EMPTY))
    reg(FLOW, b"minDuplicatesString", lambda: minmax_optional_string(NL_BAB, b"min", OPT_A))
    reg(FLOW, b"minNullCmpCatch", lambda: minmax_null_cmp_catch(b"min"))
    reg(FLOW, b"maxNullCmpCatch", lambda: minmax_null_cmp_catch(b"max"))
    reg(FLOW, b"reduceIdentityString", lambda: reduce_identity_string(NL_ABC, EMPTY, ABC))
    reg(FLOW, b"reduceIdentityEmptyString", lambda: reduce_identity_string(EMPTY, ZED, ZED))
    reg(FLOW, b"reduceIdentitySingleString", lambda: reduce_identity_string(A, ZED, ZA))
    reg(FLOW, b"reduceIdentityOrderString", lambda: reduce_identity_string(NL_CAB, EMPTY, CAB))
    reg(FLOW, b"reduceNoIdentityString", lambda: reduce_no_identity_string(NL_ABC, OPT_ABC))
    reg(FLOW, b"reduceNoIdentitySingleString", lambda: reduce_no_identity_string(A, OPT_A))
    reg(FLOW, b"reduceNoIdentityEmptyString", lambda: reduce_no_identity_string(EMPTY, OPT_EMPTY))
    reg(FLOW, b"reduceNoIdentityTwoString", lambda: reduce_no_identity_string(NL_XY, OPT_XY))
    reg(FLOW, b"reduceNullOpCatch", reduce_null_op_catch)
    reg(FLOW, b"reduceNoIdentityNullOpCatch", reduce_no_identity_null_op_catch)
    reg(FLOW, b"reduceAfterFilterString", reduce_after_filter_string)
    reg(FLOW, b"reduceAfterMapString", reduce_after_map_string)
    reg(FLOW, b"reduceNullItemCatch", reduce_null_item_catch)
    reg(FLOW, b"peekCount", peek_count_case)
    reg(FLOW, b"peekCalls", peek_calls_case)
    reg(FLOW, b"peekMatches", peek_matches_case)
    reg(FLOW, b"peekEmptyCalls", peek_empty_calls_case)
    reg(FLOW, b"peekThenToListString", peek_then_to_list_string)
    reg(FLOW, b"peekThenFilterCount", peek_then_filter_count)
    reg(FLOW, b"peekNullCatch", peek_null_catch)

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
            if cls == COUNT_CONSUMER and fname in (b"calls", b"matches"):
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
            f"FAIL: classes_streamsort.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, {len(FLOW_METHODS)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
