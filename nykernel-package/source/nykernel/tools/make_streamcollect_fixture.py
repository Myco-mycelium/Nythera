#!/usr/bin/env python3
"""Build `userprog/classes_streamcollect.dex`.

Proves the next real `java.util.stream.Stream` methods over 41 cases:
flatMap() with a real DEX Function, collect() with Collectors.toList(),
Collectors.toSet() and the three Collectors.joining() overloads, chained
pipelines, and catchable refusals for null and non-stream arguments.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_streamcollect.dex"

EXPECTED_SHA256 = "6d343079788d219af4eda6e36f6e9c0091d309433653390a3a701482098a5126"
EXPECTED_SIZE = 7572

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
OBJECT_ARRAY = b"[Ljava/lang/Object;"
CHAR_SEQUENCE = b"Ljava/lang/CharSequence;"
PREDICATE = b"Ljava/util/function/Predicate;"
FUNCTION = b"Ljava/util/function/Function;"
STREAM = b"Ljava/util/stream/Stream;"
LIST = b"Ljava/util/List;"
SET = b"Ljava/util/Set;"
COLLECTORS = b"Ljava/util/stream/Collectors;"
COLLECTOR = b"Ljava/util/stream/Collector;"
TEXT_PRED = b"Lnyrqis/apk/TextPred;"
APPEND_FN = b"Lnyrqis/apk/AppendFn;"
SPLIT_FN = b"Lnyrqis/apk/SplitFn;"
NULL_FN = b"Lnyrqis/apk/NullFn;"
FLOW = b"Lnyrqis/apk/StreamCollectFlow;"
NPE = b"Ljava/lang/NullPointerException;"
CCE = b"Ljava/lang/ClassCastException;"
UOE = b"Ljava/lang/UnsupportedOperationException;"
SOURCE = b"StreamCollectFlow.java"

I = b"I"
V = b"V"
Z = b"Z"
J = b"J"
C = b"C"

NL_ABC = b"a\nb\nc"
NL_BA = b"b\na"
NL_AB = b"a\nb"
NL_BAB = b"b\na\nb"
NL_ABA = b"a\nb\na"
NL_AA = b"a\na"
NL_CAB = b"c\na\nb"
NL_AABB_ROWS = b"a\na\nb\nb"
CSV_ABC = b"a,b\nc"
CSV_AAB = b"a,a\nb"
CSV_CBA = b"c,b\na"
CSV_AB_A = b"a,b\na"
ABC = b"abc"
EMPTY = b""
A = b"a"
BANG = b"!"
PRE = b"p,"
COMMA = b","
DASH = b"-"
LBRACKET = b"["
RBRACKET = b"]"
BR_ABC = b"[a, b, c]"
BR_EMPTY = b"[]"
BR_AB = b"[a, b]"
BR_A = b"[a]"
BR_BC = b"[b, c]"
BR_BAB = b"[b, a, b]"
BR_B_A = b"[b, a]"
BR_AA = b"[a, a]"
BR_A_BANG = b"[!a, !b]"
BR_ABC_LITERAL = b"[abc]"
BR_PAPB = b"[p, a, p, b]"
BR_ABC_BANG = b"[!a, !b, !c]"
JOIN_A_B_C = b"a-b-c"
JOIN_AFFIX = b"[a,b,c]"
JOIN_NULLS = b"null-null"
JOIN_AB = b"a,b"

FLOW_METHODS = [
    b"flatMapSplitString",
    b"flatMapEmptyString",
    b"flatMapCount",
    b"flatMapSingleString",
    b"flatMapThenFilterCount",
    b"flatMapThenMapString",
    b"mapThenFlatMapString",
    b"flatMapThenSortedString",
    b"flatMapThenDistinctString",
    b"flatMapThenLimitString",
    b"flatMapThenSkipString",
    b"flatMapChainedString",
    b"flatMapNullResultString",
    b"flatMapNullFnCatch",
    b"flatMapNonStreamCatch",
    b"collectToListString",
    b"collectToListEmptyString",
    b"collectToListSize",
    b"collectToListAfterFilterString",
    b"collectToListAfterSortedString",
    b"collectToListAfterMapString",
    b"collectToSetString",
    b"collectToSetEmptyString",
    b"collectToSetSize",
    b"collectToSetAfterFilterString",
    b"collectJoiningPlainString",
    b"collectJoiningEmptyString",
    b"collectJoiningDelimiterString",
    b"collectJoiningSingleString",
    b"collectJoiningDelimiterEmptyString",
    b"collectJoiningAffixString",
    b"collectJoiningAffixEmptyString",
    b"collectJoiningNullItemString",
    b"collectJoiningAfterSortedString",
    b"collectJoiningAfterFlatMapString",
    b"collectJoiningAfterDistinctString",
    b"collectNullCatch",
    b"collectNonCollectorCatch",
    b"joiningNullDelimiterCatch",
    b"joiningNullAffixCatch",
    b"collectorsCountingCatch",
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
    string_replace_char = (STRING, (C, C))
    predicate_test = (Z, (OBJECT,))
    function_apply = (OBJECT, (OBJECT,))
    stream_filter = (STREAM, (PREDICATE,))
    stream_map = (STREAM, (FUNCTION,))
    stream_flatmap = (STREAM, (FUNCTION,))
    stream_collect = (OBJECT, (COLLECTOR,))
    stream_to_list = (LIST, ())
    stream_limit = (STREAM, (J,))
    stream_skip = (STREAM, (J,))
    stream_count = (J, ())
    stream_identity = (STREAM, ())
    collectors_to_list = (COLLECTOR, ())
    collectors_to_set = (COLLECTOR, ())
    collectors_joining0 = (COLLECTOR, ())
    collectors_joining1 = (COLLECTOR, (CHAR_SEQUENCE,))
    collectors_joining3 = (
        COLLECTOR,
        (CHAR_SEQUENCE, CHAR_SEQUENCE, CHAR_SEQUENCE),
    )
    list_to_string = (STRING, ())
    set_is_empty = (Z, ())
    flow_int = (I, ())

    protos = [
        init_void,
        init_string,
        string_equals,
        string_concat,
        string_lines,
        string_replace_char,
        predicate_test,
        function_apply,
        stream_filter,
        stream_map,
        stream_flatmap,
        stream_collect,
        stream_to_list,
        stream_limit,
        stream_skip,
        stream_count,
        stream_identity,
        collectors_to_list,
        collectors_to_set,
        collectors_joining0,
        collectors_joining1,
        collectors_joining3,
        list_to_string,
        set_is_empty,
        flow_int,
    ]

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (STRING, b"equals", string_equals),
        (STRING, b"concat", string_concat),
        (STRING, b"lines", string_lines),
        (STRING, b"replace", string_replace_char),
        (TEXT_PRED, b"<init>", init_string),
        (TEXT_PRED, b"test", predicate_test),
        (APPEND_FN, b"<init>", init_string),
        (APPEND_FN, b"apply", function_apply),
        (SPLIT_FN, b"<init>", init_void),
        (SPLIT_FN, b"apply", function_apply),
        (NULL_FN, b"<init>", init_void),
        (NULL_FN, b"apply", function_apply),
        (STREAM, b"filter", stream_filter),
        (STREAM, b"map", stream_map),
        (STREAM, b"flatMap", stream_flatmap),
        (STREAM, b"collect", stream_collect),
        (STREAM, b"toList", stream_to_list),
        (STREAM, b"limit", stream_limit),
        (STREAM, b"skip", stream_skip),
        (STREAM, b"count", stream_count),
        (STREAM, b"sorted", stream_identity),
        (STREAM, b"distinct", stream_identity),
        (COLLECTORS, b"toList", collectors_to_list),
        (COLLECTORS, b"toSet", collectors_to_set),
        (COLLECTORS, b"joining", collectors_joining0),
        (COLLECTORS, b"joining", collectors_joining1),
        (COLLECTORS, b"joining", collectors_joining3),
        (COLLECTORS, b"counting", collectors_to_list),
        (LIST, b"toString", list_to_string),
        (LIST, b"size", flow_int),
        (SET, b"toString", list_to_string),
        (SET, b"size", flow_int),
        (SET, b"isEmpty", set_is_empty),
    ]
    method_defs += [(FLOW, name, flow_int) for name in FLOW_METHODS]

    field_defs = [
        (TEXT_PRED, b"target", STRING),
        (APPEND_FN, b"target", STRING),
    ]

    classes = [TEXT_PRED, APPEND_FN, SPLIT_FN, NULL_FN, FLOW]
    class_interfaces = {
        TEXT_PRED: [PREDICATE],
        APPEND_FN: [FUNCTION],
        SPLIT_FN: [FUNCTION],
        NULL_FN: [FUNCTION],
        FLOW: [],
    }

    descriptors = [
        OBJECT,
        STRING,
        OBJECT_ARRAY,
        CHAR_SEQUENCE,
        PREDICATE,
        FUNCTION,
        STREAM,
        LIST,
        SET,
        COLLECTORS,
        COLLECTOR,
        TEXT_PRED,
        APPEND_FN,
        SPLIT_FN,
        NULL_FN,
        FLOW,
        NPE,
        CCE,
        UOE,
        I,
        V,
        Z,
        J,
        C,
    ]

    base_strings = [
        OBJECT,
        STRING,
        OBJECT_ARRAY,
        CHAR_SEQUENCE,
        PREDICATE,
        FUNCTION,
        STREAM,
        LIST,
        SET,
        COLLECTORS,
        COLLECTOR,
        TEXT_PRED,
        APPEND_FN,
        SPLIT_FN,
        NULL_FN,
        FLOW,
        NPE,
        CCE,
        UOE,
        I,
        V,
        Z,
        J,
        C,
        SOURCE,
        b"<init>",
        b"equals",
        b"concat",
        b"lines",
        b"replace",
        b"test",
        b"apply",
        b"filter",
        b"map",
        b"flatMap",
        b"collect",
        b"toList",
        b"toSet",
        b"joining",
        b"counting",
        b"limit",
        b"skip",
        b"count",
        b"sorted",
        b"distinct",
        b"toString",
        b"size",
        b"isEmpty",
        b"target",
        NL_ABC,
        NL_BA,
        NL_AB,
        NL_BAB,
        NL_ABA,
        NL_AA,
        NL_CAB,
        NL_AABB_ROWS,
        CSV_ABC,
        CSV_AAB,
        CSV_CBA,
        CSV_AB_A,
        ABC,
        EMPTY,
        A,
        BANG,
        PRE,
        COMMA,
        DASH,
        LBRACKET,
        RBRACKET,
        BR_ABC,
        BR_EMPTY,
        BR_AB,
        BR_A,
        BR_BC,
        BR_BAB,
        BR_B_A,
        BR_AA,
        BR_A_BANG,
        BR_ABC_LITERAL,
        BR_PAPB,
        BR_ABC_BANG,
        JOIN_A_B_C,
        JOIN_AFFIX,
        JOIN_NULLS,
        JOIN_AB,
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

    def stream_limit(reg, value):
        units = cwide(5, value)
        units += invoke(0x72, [reg, 5, 6], MI[(STREAM, b"limit")])
        units += move_result_object(reg)
        return units

    def stream_skip(reg, value):
        units = cwide(5, value)
        units += invoke(0x72, [reg, 5, 6], MI[(STREAM, b"skip")])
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

    def stream_flatmap(reg, fn_reg):
        units = invoke(0x72, [reg, fn_reg], MI[(STREAM, b"flatMap")])
        units += move_result_object(reg)
        return units

    def stream_collect(reg, collector_reg):
        units = invoke(0x72, [reg, collector_reg], MI[(STREAM, b"collect")])
        units += move_result_object(reg)
        return units

    def collector_to_list(reg):
        units = invoke(0x71, [], MID[(COLLECTORS, b"toList", collectors_to_list)])
        units += move_result_object(reg)
        return units

    def collector_to_set(reg):
        units = invoke(0x71, [], MID[(COLLECTORS, b"toSet", collectors_to_set)])
        units += move_result_object(reg)
        return units

    def collector_joining0(reg):
        units = invoke(0x71, [], MID[(COLLECTORS, b"joining", collectors_joining0)])
        units += move_result_object(reg)
        return units

    def collector_joining1(reg, delim):
        units = const_string(4, S[delim])
        units += invoke(0x71, [4], MID[(COLLECTORS, b"joining", collectors_joining1)])
        units += move_result_object(reg)
        return units

    def collector_joining3(reg, delim, prefix, suffix):
        units = const_string(4, S[delim])
        units += const_string(5, S[prefix])
        units += const_string(6, S[suffix])
        units += invoke(
            0x71, [4, 5, 6], MID[(COLLECTORS, b"joining", collectors_joining3)]
        )
        units += move_result_object(reg)
        return units

    def return_string_eq(units, expected, reg=0):
        units += const_string(1, S[expected])
        units += invoke(0x6E, [reg, 1], MI[(STRING, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units

    def return_int_eq(units, expected, value_reg):
        units += c4(2, expected)
        units = branch_if_int_eq_true(units, value_reg, 2, 0)
        return units

    def return_long_eq(units, expected, stream_reg=0):
        units += invoke(0x72, [stream_reg], MI[(STREAM, b"count")])
        units += move_result_wide(1)
        units += cw16(3, expected)
        units += cmp_long(5, 1, 3)
        units = branch_if_eqz_false_then_true(units, 5, 0)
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

    def return_match_result(method, text, pred_text=None, pred_builder=None):
        units = lines_stream(text, 0)
        if pred_builder is None:
            units += new_target(TEXT_PRED, pred_text, 1)
        else:
            units += pred_builder(1)
        units += invoke(0x72, [0, 1], MI[(STREAM, method)])
        units += move_result(0)
        units += ret(0)
        return units, 8, 0, 4, ()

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

    def splitfn_apply():
        # regs=4, ins=2: v0, v1 locals; v2 this; v3 arg object.
        # Replaces ',' with '\n' and returns the text's lines as a Stream.
        units = [0x1F | (3 << 8), T[STRING] & 0xFFFF]
        units += c16(0, 0x2C)
        units += c16(1, 0x0A)
        units += invoke(0x72, [3, 0, 1], MID[(STRING, b"replace", string_replace_char)])
        units += move_result_object(0)
        units += invoke(0x72, [0], MI[(STRING, b"lines")])
        units += move_result_object(0)
        units += ret_object(0)
        return units, 4, 2, 3, ()

    reg(SPLIT_FN, b"<init>", init_object)
    reg(SPLIT_FN, b"apply", splitfn_apply)

    # Flow methods.
    def flatmap_string_case(text, expected):
        units = lines_stream(text, 0)
        units += new_empty(SPLIT_FN, 1)
        units += stream_flatmap(0, 1)
        units = return_to_list_string(units, expected)
        return units, 8, 0, 4, ()

    def flatmap_count_case(text, expected):
        units = lines_stream(text, 0)
        units += new_empty(SPLIT_FN, 1)
        units += stream_flatmap(0, 1)
        units = return_long_eq(units, expected)
        return units, 8, 0, 4, ()

    def flatmap_then_filter_count():
        units = lines_stream(CSV_AB_A, 0)
        units += new_empty(SPLIT_FN, 1)
        units += stream_flatmap(0, 1)
        units += new_target(TEXT_PRED, A, 1)
        units += stream_filter(0, 1)
        units = return_long_eq(units, 2)
        return units, 8, 0, 4, ()

    def flatmap_then_map_string():
        units = lines_stream(CSV_ABC, 0)
        units += new_empty(SPLIT_FN, 1)
        units += stream_flatmap(0, 1)
        units += new_target(APPEND_FN, BANG, 1)
        units += stream_map(0, 1)
        units = return_to_list_string(units, BR_ABC_BANG)
        return units, 8, 0, 4, ()

    def map_then_flatmap_string():
        units = lines_stream(NL_AB, 0)
        units += new_target(APPEND_FN, PRE, 1)
        units += stream_map(0, 1)
        units += new_empty(SPLIT_FN, 1)
        units += stream_flatmap(0, 1)
        units = return_to_list_string(units, BR_PAPB)
        return units, 8, 0, 4, ()

    def flatmap_then_sorted_string():
        units = lines_stream(CSV_CBA, 0)
        units += new_empty(SPLIT_FN, 1)
        units += stream_flatmap(0, 1)
        units += emit_sorted(0)
        units = return_to_list_string(units, BR_ABC)
        return units, 8, 0, 4, ()

    def flatmap_then_distinct_string():
        units = lines_stream(CSV_AAB, 0)
        units += new_empty(SPLIT_FN, 1)
        units += stream_flatmap(0, 1)
        units += emit_distinct(0)
        units = return_to_list_string(units, BR_AB)
        return units, 8, 0, 4, ()

    def flatmap_then_limit_string():
        units = lines_stream(CSV_ABC, 0)
        units += new_empty(SPLIT_FN, 1)
        units += stream_flatmap(0, 1)
        units += stream_limit(0, 2)
        units = return_to_list_string(units, BR_AB)
        return units, 8, 0, 4, ()

    def flatmap_then_skip_string():
        units = lines_stream(CSV_ABC, 0)
        units += new_empty(SPLIT_FN, 1)
        units += stream_flatmap(0, 1)
        units += stream_skip(0, 1)
        units = return_to_list_string(units, BR_BC)
        return units, 8, 0, 4, ()

    def flatmap_chained_string():
        units = lines_stream(CSV_ABC, 0)
        units += new_empty(SPLIT_FN, 1)
        units += stream_flatmap(0, 1)
        units += stream_flatmap(0, 1)
        units = return_to_list_string(units, BR_ABC)
        return units, 8, 0, 4, ()

    def flatmap_null_result_string():
        units = lines_stream(NL_AB, 0)
        units += new_empty(NULL_FN, 1)
        units += stream_flatmap(0, 1)
        units = return_to_list_string(units, BR_EMPTY)
        return units, 8, 0, 4, ()

    def flatmap_null_fn_catch():
        def body():
            units = lines_stream(NL_AB, 0)
            units += c4(1, 0)
            units += invoke(0x72, [0, 1], MI[(STREAM, b"flatMap")])
            return units

        return catch_exc(body, NPE)

    def flatmap_non_stream_catch():
        def body():
            units = lines_stream(NL_AB, 0)
            units += new_target(APPEND_FN, BANG, 1)
            units += stream_flatmap(0, 1)
            return units

        return catch_exc(body, CCE)

    def collect_to_list_string_case(text, expected):
        units = lines_stream(text, 0)
        units += collector_to_list(1)
        units += stream_collect(0, 1)
        units += invoke(0x72, [0], MI[(LIST, b"toString")])
        units += move_result_object(0)
        units = return_string_eq(units, expected)
        return units, 8, 0, 4, ()

    def collect_to_list_size_case(text, expected):
        units = lines_stream(text, 0)
        units += collector_to_list(1)
        units += stream_collect(0, 1)
        units += invoke(0x72, [0], MI[(LIST, b"size")])
        units += move_result(1)
        units = return_int_eq(units, expected, 1)
        return units, 8, 0, 4, ()

    def collect_to_set_string_case(text, expected):
        units = lines_stream(text, 0)
        units += collector_to_set(1)
        units += stream_collect(0, 1)
        units += invoke(0x72, [0], MI[(SET, b"toString")])
        units += move_result_object(0)
        units = return_string_eq(units, expected)
        return units, 8, 0, 4, ()

    def collect_to_set_size_case(text, expected):
        units = lines_stream(text, 0)
        units += collector_to_set(1)
        units += stream_collect(0, 1)
        units += invoke(0x72, [0], MI[(SET, b"size")])
        units += move_result(1)
        units = return_int_eq(units, expected, 1)
        return units, 8, 0, 4, ()

    def collect_to_list_after_filter_string():
        units = lines_stream(NL_ABA, 0)
        units += new_target(TEXT_PRED, A, 1)
        units += stream_filter(0, 1)
        units += collector_to_list(1)
        units += stream_collect(0, 1)
        units += invoke(0x72, [0], MI[(LIST, b"toString")])
        units += move_result_object(0)
        units = return_string_eq(units, BR_AA)
        return units, 8, 0, 4, ()

    def collect_to_list_after_sorted_string():
        units = lines_stream(NL_BA, 0)
        units += emit_sorted(0)
        units += collector_to_list(1)
        units += stream_collect(0, 1)
        units += invoke(0x72, [0], MI[(LIST, b"toString")])
        units += move_result_object(0)
        units = return_string_eq(units, BR_AB)
        return units, 8, 0, 4, ()

    def collect_to_list_after_map_string():
        units = lines_stream(NL_AB, 0)
        units += new_target(APPEND_FN, BANG, 1)
        units += stream_map(0, 1)
        units += collector_to_list(1)
        units += stream_collect(0, 1)
        units += invoke(0x72, [0], MI[(LIST, b"toString")])
        units += move_result_object(0)
        units = return_string_eq(units, BR_A_BANG)
        return units, 8, 0, 4, ()

    def collect_to_set_after_filter_string():
        units = lines_stream(NL_ABA, 0)
        units += new_target(TEXT_PRED, A, 1)
        units += stream_filter(0, 1)
        units += collector_to_set(1)
        units += stream_collect(0, 1)
        units += invoke(0x72, [0], MI[(SET, b"toString")])
        units += move_result_object(0)
        units = return_string_eq(units, BR_A)
        return units, 8, 0, 4, ()

    def collect_joining_plain_case(text, expected):
        units = lines_stream(text, 0)
        units += collector_joining0(1)
        units += stream_collect(0, 1)
        units = return_string_eq(units, expected)
        return units, 8, 0, 4, ()

    def collect_joining_delim_case(text, delim, expected):
        units = lines_stream(text, 0)
        units += collector_joining1(1, delim)
        units += stream_collect(0, 1)
        units = return_string_eq(units, expected)
        return units, 8, 0, 4, ()

    def collect_joining_affix_case(text, expected):
        units = lines_stream(text, 0)
        units += collector_joining3(1, COMMA, LBRACKET, RBRACKET)
        units += stream_collect(0, 1)
        units = return_string_eq(units, expected)
        return units, 8, 0, 4, ()

    def collect_joining_null_item_string():
        units = lines_stream(NL_AA, 0)
        units += new_empty(NULL_FN, 1)
        units += stream_map(0, 1)
        units += collector_joining1(1, DASH)
        units += stream_collect(0, 1)
        units = return_string_eq(units, JOIN_NULLS)
        return units, 8, 0, 4, ()

    def collect_joining_after_sorted_string():
        units = lines_stream(NL_CAB, 0)
        units += emit_sorted(0)
        units += collector_joining1(1, DASH)
        units += stream_collect(0, 1)
        units = return_string_eq(units, JOIN_A_B_C)
        return units, 8, 0, 4, ()

    def collect_joining_after_flatmap_string():
        units = lines_stream(CSV_ABC, 0)
        units += new_empty(SPLIT_FN, 1)
        units += stream_flatmap(0, 1)
        units += collector_joining1(1, DASH)
        units += stream_collect(0, 1)
        units = return_string_eq(units, JOIN_A_B_C)
        return units, 8, 0, 4, ()

    def collect_joining_after_distinct_string():
        units = lines_stream(NL_ABA, 0)
        units += emit_distinct(0)
        units += collector_joining1(1, COMMA)
        units += stream_collect(0, 1)
        units = return_string_eq(units, JOIN_AB)
        return units, 8, 0, 4, ()

    def collect_null_catch():
        def body():
            units = lines_stream(NL_AB, 0)
            units += c4(1, 0)
            units += invoke(0x72, [0, 1], MI[(STREAM, b"collect")])
            return units

        return catch_exc(body, NPE)

    def collect_non_collector_catch():
        def body():
            units = lines_stream(NL_AB, 0)
            units += const_string(1, S[A])
            units += invoke(0x72, [0, 1], MI[(STREAM, b"collect")])
            return units

        return catch_exc(body, CCE)

    def joining_null_delimiter_catch():
        def body():
            units = c4(1, 0)
            units += invoke(0x71, [1], MID[(COLLECTORS, b"joining", collectors_joining1)])
            return units

        return catch_exc(body, NPE)

    def joining_null_affix_catch():
        def body():
            units = const_string(1, S[COMMA])
            units += c4(2, 0)
            units += const_string(3, S[RBRACKET])
            units += invoke(
                0x71, [1, 2, 3], MID[(COLLECTORS, b"joining", collectors_joining3)]
            )
            return units

        return catch_exc(body, NPE)

    def collectors_counting_catch():
        def body():
            units = invoke(0x71, [], MID[(COLLECTORS, b"counting", collectors_to_list)])
            return units

        return catch_exc(body, UOE)

    reg(FLOW, b"flatMapSplitString", lambda: flatmap_string_case(CSV_ABC, BR_ABC))
    reg(FLOW, b"flatMapEmptyString", lambda: flatmap_string_case(EMPTY, BR_EMPTY))
    reg(FLOW, b"flatMapCount", lambda: flatmap_count_case(CSV_ABC, 3))
    reg(FLOW, b"flatMapSingleString", lambda: flatmap_string_case(ABC, BR_ABC_LITERAL))
    reg(FLOW, b"flatMapThenFilterCount", flatmap_then_filter_count)
    reg(FLOW, b"flatMapThenMapString", flatmap_then_map_string)
    reg(FLOW, b"mapThenFlatMapString", map_then_flatmap_string)
    reg(FLOW, b"flatMapThenSortedString", flatmap_then_sorted_string)
    reg(FLOW, b"flatMapThenDistinctString", flatmap_then_distinct_string)
    reg(FLOW, b"flatMapThenLimitString", flatmap_then_limit_string)
    reg(FLOW, b"flatMapThenSkipString", flatmap_then_skip_string)
    reg(FLOW, b"flatMapChainedString", flatmap_chained_string)
    reg(FLOW, b"flatMapNullResultString", flatmap_null_result_string)
    reg(FLOW, b"flatMapNullFnCatch", flatmap_null_fn_catch)
    reg(FLOW, b"flatMapNonStreamCatch", flatmap_non_stream_catch)
    reg(FLOW, b"collectToListString", lambda: collect_to_list_string_case(NL_BAB, BR_BAB))
    reg(FLOW, b"collectToListEmptyString", lambda: collect_to_list_string_case(EMPTY, BR_EMPTY))
    reg(FLOW, b"collectToListSize", lambda: collect_to_list_size_case(NL_ABC, 3))
    reg(FLOW, b"collectToListAfterFilterString", collect_to_list_after_filter_string)
    reg(FLOW, b"collectToListAfterSortedString", collect_to_list_after_sorted_string)
    reg(FLOW, b"collectToListAfterMapString", collect_to_list_after_map_string)
    reg(FLOW, b"collectToSetString", lambda: collect_to_set_string_case(NL_BAB, BR_B_A))
    reg(FLOW, b"collectToSetEmptyString", lambda: collect_to_set_string_case(EMPTY, BR_EMPTY))
    reg(FLOW, b"collectToSetSize", lambda: collect_to_set_size_case(NL_AABB_ROWS, 2))
    reg(FLOW, b"collectToSetAfterFilterString", collect_to_set_after_filter_string)
    reg(FLOW, b"collectJoiningPlainString", lambda: collect_joining_plain_case(NL_ABC, ABC))
    reg(FLOW, b"collectJoiningEmptyString", lambda: collect_joining_plain_case(EMPTY, EMPTY))
    reg(FLOW, b"collectJoiningDelimiterString", lambda: collect_joining_delim_case(NL_ABC, DASH, JOIN_A_B_C))
    reg(FLOW, b"collectJoiningSingleString", lambda: collect_joining_delim_case(A, DASH, A))
    reg(FLOW, b"collectJoiningDelimiterEmptyString", lambda: collect_joining_delim_case(EMPTY, DASH, EMPTY))
    reg(FLOW, b"collectJoiningAffixString", lambda: collect_joining_affix_case(NL_ABC, JOIN_AFFIX))
    reg(FLOW, b"collectJoiningAffixEmptyString", lambda: collect_joining_affix_case(EMPTY, BR_EMPTY))
    reg(FLOW, b"collectJoiningNullItemString", collect_joining_null_item_string)
    reg(FLOW, b"collectJoiningAfterSortedString", collect_joining_after_sorted_string)
    reg(FLOW, b"collectJoiningAfterFlatMapString", collect_joining_after_flatmap_string)
    reg(FLOW, b"collectJoiningAfterDistinctString", collect_joining_after_distinct_string)
    reg(FLOW, b"collectNullCatch", collect_null_catch)
    reg(FLOW, b"collectNonCollectorCatch", collect_non_collector_catch)
    reg(FLOW, b"joiningNullDelimiterCatch", joining_null_delimiter_catch)
    reg(FLOW, b"joiningNullAffixCatch", joining_null_affix_catch)
    reg(FLOW, b"collectorsCountingCatch", collectors_counting_catch)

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
