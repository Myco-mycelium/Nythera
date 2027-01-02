#!/usr/bin/env python3
"""Build `userprog/classes_streamfactory.dex`.

Proves the java.util.stream.Stream static factories and Optional.stream()
over 35 cases: empty/of/ofNullable/concat, factory pipelines through
filter/map/flatMap/sorted/distinct/findFirst, Optional.stream() pipelines,
and catchable refusals for null streams, arrays and non-Stream inputs.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_streamfactory.dex"

EXPECTED_SHA256 = "41477972d4167a3e27a635e257b50dd02acc065270a358d9ed36c49771ea64ce"
EXPECTED_SIZE = 6416

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
OBJECT_ARRAY = b"[Ljava/lang/Object;"
PREDICATE = b"Ljava/util/function/Predicate;"
FUNCTION = b"Ljava/util/function/Function;"
OPTIONAL = b"Ljava/util/Optional;"
STREAM = b"Ljava/util/stream/Stream;"
LIST = b"Ljava/util/List;"
TEXT_PRED = b"Lnyrqis/apk/TextPred;"
APPEND_FN = b"Lnyrqis/apk/AppendFn;"
STREAM_FN = b"Lnyrqis/apk/StreamFn;"
FLOW = b"Lnyrqis/apk/StreamFactoryFlow;"
NPE = b"Ljava/lang/NullPointerException;"
CCE = b"Ljava/lang/ClassCastException;"
SOURCE = b"StreamFactoryFlow.java"

I = b"I"
V = b"V"
Z = b"Z"
J = b"J"

A = b"a"
B = b"b"
C = b"c"
BANG = b"!"
OPT_A = b"Optional[a]"
OPT_EMPTY = b"Optional.empty"
BR_EMPTY = b"[]"
BR_A = b"[a]"
BR_AB = b"[a, b]"
BR_ABC = b"[a, b, c]"
BR_BANG_B = b"[!b]"
BR_BANG_AB = b"[!a, !b]"
BR_BANG_A = b"[!a]"
BR_ACB = b"[a, c, b]"
BR_NULL = b"[null]"

FLOW_METHODS = [
    b"streamEmptyCount",
    b"streamEmptyString",
    b"streamOfOneString",
    b"streamOfOneCount",
    b"streamOfVarargsString",
    b"streamOfVarargsCount",
    b"streamOfVarargsEmptyString",
    b"streamOfNullArrayCatch",
    b"streamOfSingleNullString",
    b"streamOfNullableNullString",
    b"streamOfNullablePresentString",
    b"streamFactoryFilterMapString",
    b"streamFactorySortedString",
    b"streamFactoryDistinctString",
    b"streamFactoryFlatMapString",
    b"streamFactoryFindFirstString",
    b"streamFactoryEmptyFindFirstString",
    b"streamConcatString",
    b"streamConcatCount",
    b"streamConcatEmptyLeft",
    b"streamConcatEmptyRight",
    b"streamConcatBothEmpty",
    b"streamConcatNullLeftCatch",
    b"streamConcatNullRightCatch",
    b"streamConcatNonStreamCatch",
    b"optionalStreamEmptyString",
    b"optionalStreamEmptyCount",
    b"optionalStreamPresentString",
    b"optionalStreamPresentCount",
    b"optionalStreamFindFirstString",
    b"optionalStreamEmptyFindFirstString",
    b"optionalStreamMapString",
    b"optionalStreamFilterFalseString",
    b"optionalStreamConcatCount",
    b"optionalStreamConcatString",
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


def c32(reg, value):
    value &= 0xFFFFFFFF
    return [0x14 | (reg << 8), value & 0xFFFF, (value >> 16) & 0xFFFF]


def cw16(reg, value):
    return [0x16 | (reg << 8), value & 0xFFFF]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx & 0xFFFF]


def aput_object(value_reg, array_reg, index_reg):
    return [0x4D | (value_reg << 8), array_reg | (index_reg << 8)]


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


def build_dex() -> bytes:
    init_void = (V, ())
    init_string = (V, (STRING,))
    string_equals = (Z, (OBJECT,))
    string_concat = (STRING, (STRING,))
    optional_empty = (OPTIONAL, ())
    optional_of = (OPTIONAL, (OBJECT,))
    optional_to_string = (STRING, ())
    optional_stream = (STREAM, ())
    stream_empty = (STREAM, ())
    stream_of_one = (STREAM, (OBJECT,))
    stream_of_array = (STREAM, (OBJECT_ARRAY,))
    stream_of_nullable = (STREAM, (OBJECT,))
    stream_concat = (STREAM, (STREAM, STREAM))
    stream_count = (J, ())
    stream_to_list = (LIST, ())
    stream_filter = (STREAM, (PREDICATE,))
    stream_map = (STREAM, (FUNCTION,))
    stream_flat_map = (STREAM, (FUNCTION,))
    stream_sorted = (STREAM, ())
    stream_distinct = (STREAM, ())
    stream_find_first = (OPTIONAL, ())
    list_to_string = (STRING, ())
    predicate_test = (Z, (OBJECT,))
    function_apply = (OBJECT, (OBJECT,))
    flow_int = (I, ())

    protos = [
        init_void,
        init_string,
        string_equals,
        string_concat,
        optional_empty,
        optional_of,
        optional_to_string,
        optional_stream,
        stream_empty,
        stream_of_one,
        stream_of_array,
        stream_of_nullable,
        stream_concat,
        stream_count,
        stream_to_list,
        stream_filter,
        stream_map,
        stream_flat_map,
        stream_sorted,
        stream_distinct,
        stream_find_first,
        list_to_string,
        predicate_test,
        function_apply,
        flow_int,
    ]

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (STRING, b"equals", string_equals),
        (STRING, b"concat", string_concat),
        (OPTIONAL, b"empty", optional_empty),
        (OPTIONAL, b"of", optional_of),
        (OPTIONAL, b"toString", optional_to_string),
        (OPTIONAL, b"stream", optional_stream),
        (STREAM, b"empty", stream_empty),
        (STREAM, b"of", stream_of_one),
        (STREAM, b"of", stream_of_array),
        (STREAM, b"ofNullable", stream_of_nullable),
        (STREAM, b"concat", stream_concat),
        (STREAM, b"count", stream_count),
        (STREAM, b"toList", stream_to_list),
        (STREAM, b"filter", stream_filter),
        (STREAM, b"map", stream_map),
        (STREAM, b"flatMap", stream_flat_map),
        (STREAM, b"sorted", stream_sorted),
        (STREAM, b"distinct", stream_distinct),
        (STREAM, b"findFirst", stream_find_first),
        (LIST, b"toString", list_to_string),
        (TEXT_PRED, b"<init>", init_string),
        (TEXT_PRED, b"test", predicate_test),
        (APPEND_FN, b"<init>", init_string),
        (APPEND_FN, b"apply", function_apply),
        (STREAM_FN, b"<init>", init_string),
        (STREAM_FN, b"apply", function_apply),
    ]
    method_defs += [(FLOW, name, flow_int) for name in FLOW_METHODS]

    field_defs = [
        (TEXT_PRED, b"target", STRING),
        (APPEND_FN, b"target", STRING),
        (STREAM_FN, b"target", STRING),
    ]

    classes = [TEXT_PRED, APPEND_FN, STREAM_FN, FLOW]
    class_interfaces = {
        TEXT_PRED: [PREDICATE],
        APPEND_FN: [FUNCTION],
        STREAM_FN: [FUNCTION],
        FLOW: [],
    }

    descriptors = [
        OBJECT,
        STRING,
        OBJECT_ARRAY,
        PREDICATE,
        FUNCTION,
        OPTIONAL,
        STREAM,
        LIST,
        TEXT_PRED,
        APPEND_FN,
        STREAM_FN,
        FLOW,
        NPE,
        CCE,
        I,
        V,
        Z,
        J,
    ]

    base_strings = [
        OBJECT,
        STRING,
        OBJECT_ARRAY,
        PREDICATE,
        FUNCTION,
        OPTIONAL,
        STREAM,
        LIST,
        TEXT_PRED,
        APPEND_FN,
        STREAM_FN,
        FLOW,
        NPE,
        CCE,
        I,
        V,
        Z,
        J,
        SOURCE,
        b"<init>",
        b"equals",
        b"concat",
        b"empty",
        b"of",
        b"ofNullable",
        b"count",
        b"toList",
        b"filter",
        b"map",
        b"flatMap",
        b"sorted",
        b"distinct",
        b"findFirst",
        b"toString",
        b"stream",
        b"test",
        b"apply",
        b"target",
        A,
        B,
        C,
        BANG,
        OPT_A,
        OPT_EMPTY,
        BR_EMPTY,
        BR_A,
        BR_AB,
        BR_ABC,
        BR_BANG_B,
        BR_BANG_AB,
        BR_BANG_A,
        BR_ACB,
        BR_NULL,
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

    field_defs.sort(key=lambda f: (T[f[0]], S[f[1]], T[f[2]]))
    F = {(cls, name, ftype): i for i, (cls, name, ftype) in enumerate(field_defs)}
    field_count = len(field_defs)

    def stream_empty_call(reg):
        units = invoke(0x71, [], MID[(STREAM, b"empty", stream_empty)])
        units += move_result_object(reg)
        return units

    def stream_of_call(reg, value_reg):
        units = invoke(0x71, [value_reg], MID[(STREAM, b"of", stream_of_one)])
        units += move_result_object(reg)
        return units

    def stream_of_array_call(reg, array_reg):
        units = invoke(0x71, [array_reg], MID[(STREAM, b"of", stream_of_array)])
        units += move_result_object(reg)
        return units

    def stream_of_nullable_call(reg, value_reg):
        units = invoke(0x71, [value_reg], MID[(STREAM, b"ofNullable", stream_of_nullable)])
        units += move_result_object(reg)
        return units

    def stream_concat_call(reg, left_reg, right_reg):
        units = invoke(
            0x71,
            [left_reg, right_reg],
            MID[(STREAM, b"concat", stream_concat)],
        )
        units += move_result_object(reg)
        return units

    def stream_call(reg, method, arg_regs=None):
        arg_regs = arg_regs or []
        units = invoke(0x72, [reg] + arg_regs, MID[(STREAM, method, {
            b"count": stream_count,
            b"toList": stream_to_list,
            b"filter": stream_filter,
            b"map": stream_map,
            b"flatMap": stream_flat_map,
            b"sorted": stream_sorted,
            b"distinct": stream_distinct,
            b"findFirst": stream_find_first,
        }[method])])
        units += move_result_object(reg)
        return units

    def stream_void(reg, method, arg_regs=None):
        arg_regs = arg_regs or []
        return invoke(0x72, [reg] + arg_regs, MID[(STREAM, method, {
            b"filter": stream_filter,
            b"map": stream_map,
            b"flatMap": stream_flat_map,
            b"sorted": stream_sorted,
            b"distinct": stream_distinct,
        }[method])])

    def optional_of_call(reg, value_reg):
        units = invoke(0x71, [value_reg], MID[(OPTIONAL, b"of", optional_of)])
        units += move_result_object(reg)
        return units

    def optional_empty_call(reg):
        units = invoke(0x71, [], MID[(OPTIONAL, b"empty", optional_empty)])
        units += move_result_object(reg)
        return units

    def optional_stream_call(reg):
        units = invoke(0x6E, [reg], MID[(OPTIONAL, b"stream", optional_stream)])
        units += move_result_object(reg)
        return units

    def optional_to_string_call(reg):
        units = invoke(0x6E, [reg], MID[(OPTIONAL, b"toString", optional_to_string)])
        units += move_result_object(reg)
        return units

    def new_target(cls, target, reg, str_reg=6):
        units = const_string(str_reg, S[target])
        units += new_instance(reg, T[cls])
        units += invoke(0x70, [reg, str_reg], MID[(cls, b"<init>", init_string)])
        return units

    def new_object_array(values, arr_reg, tmp_reg=4, idx_reg=5):
        units = c32(tmp_reg, len(values))
        units += new_array(arr_reg, tmp_reg, T[OBJECT_ARRAY])
        for index, value in enumerate(values):
            units += const_string(tmp_reg, S[value])
            units += c32(idx_reg, index)
            units += aput_object(tmp_reg, arr_reg, idx_reg)
        return units

    def return_string_eq(units, expected, reg=0):
        units += const_string(1, S[expected])
        units += invoke(0x6E, [reg, 1], MID[(STRING, b"equals", string_equals)])
        units += move_result(0)
        units += ret(0)
        return units

    def return_to_list_string(units, expected, stream_reg=0):
        units += invoke(0x72, [stream_reg], MID[(STREAM, b"toList", stream_to_list)])
        units += move_result_object(0)
        units += invoke(0x72, [0], MID[(LIST, b"toString", list_to_string)])
        units += move_result_object(0)
        return return_string_eq(units, expected, 0)

    def return_count_eq(units, expected, stream_reg=0):
        units += invoke(0x72, [stream_reg], MID[(STREAM, b"count", stream_count)])
        units += move_result_wide(1)
        units += cw16(3, expected)
        units += cmp_long(5, 1, 3)
        units = branch_if_eqz_false_then_true(units, 5, 0)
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
        units = invoke(0x70, [0], MID[(OBJECT, b"<init>", init_void)])
        units += return_void()
        return units, 1, 1, 1, ()

    def init_target(cls):
        def fn():
            units = invoke(0x70, [0], MID[(OBJECT, b"<init>", init_void)])
            units += iput_object(1, 0, F[(cls, b"target", STRING)])
            units += return_void()
            return units, 2, 2, 1, ()

        return fn

    reg(OBJECT, b"<init>", init_object)
    reg(TEXT_PRED, b"<init>", init_target(TEXT_PRED))
    reg(APPEND_FN, b"<init>", init_target(APPEND_FN))
    reg(STREAM_FN, b"<init>", init_target(STREAM_FN))

    def text_pred_test():
        units = iget_object(0, 1, F[(TEXT_PRED, b"target", STRING)])
        units += invoke(0x6E, [0, 2], MID[(STRING, b"equals", string_equals)])
        units += move_result(0)
        units += ret(0)
        return units, 3, 2, 2, ()

    reg(TEXT_PRED, b"test", text_pred_test)

    def append_apply():
        units = iget_object(0, 1, F[(APPEND_FN, b"target", STRING)])
        units += invoke(0x6E, [0, 2], MID[(STRING, b"concat", string_concat)])
        units += move_result_object(0)
        units += ret_object(0)
        return units, 3, 2, 2, ()

    reg(APPEND_FN, b"apply", append_apply)

    def stream_apply():
        units = iget_object(0, 1, F[(STREAM_FN, b"target", STRING)])
        units += invoke(0x6E, [0, 2], MID[(STRING, b"concat", string_concat)])
        units += move_result_object(0)
        units += invoke(0x71, [0], MID[(STREAM, b"of", stream_of_one)])
        units += move_result_object(0)
        units += ret_object(0)
        return units, 3, 2, 2, ()

    reg(STREAM_FN, b"apply", stream_apply)

    # Flow methods.

    def stream_empty_count():
        units = stream_empty_call(0)
        return return_count_eq(units, 0, 0), 8, 0, 4, ()

    def stream_empty_string():
        units = stream_empty_call(0)
        return return_to_list_string(units, BR_EMPTY), 8, 0, 4, ()

    def stream_of_one_string():
        units = const_string(1, S[A])
        units += stream_of_call(0, 1)
        return return_to_list_string(units, BR_A), 8, 0, 4, ()

    def stream_of_one_count():
        units = const_string(1, S[A])
        units += stream_of_call(0, 1)
        return return_count_eq(units, 1, 0), 8, 0, 4, ()

    def stream_of_varargs_string():
        units = new_object_array([A, B, C], 1)
        units += stream_of_array_call(0, 1)
        return return_to_list_string(units, BR_ABC), 8, 0, 4, ()

    def stream_of_varargs_count():
        units = new_object_array([A, B, C], 1)
        units += stream_of_array_call(0, 1)
        return return_count_eq(units, 3, 0), 8, 0, 4, ()

    def stream_of_varargs_empty_string():
        units = new_object_array([], 1)
        units += stream_of_array_call(0, 1)
        return return_to_list_string(units, BR_EMPTY), 8, 0, 4, ()

    def stream_of_null_array_catch():
        def body():
            units = c4(1, 0)
            units += invoke(0x71, [1], MID[(STREAM, b"of", stream_of_array)])
            return units

        return catch_exc(body, NPE)

    def stream_of_single_null_string():
        units = c4(1, 0)
        units += stream_of_call(0, 1)
        return return_to_list_string(units, BR_NULL), 8, 0, 4, ()

    def stream_of_nullable_null_string():
        units = c4(1, 0)
        units += stream_of_nullable_call(0, 1)
        return return_to_list_string(units, BR_EMPTY), 8, 0, 4, ()

    def stream_of_nullable_present_string():
        units = const_string(1, S[A])
        units += stream_of_nullable_call(0, 1)
        return return_to_list_string(units, BR_A), 8, 0, 4, ()

    def stream_factory_filter_map_string():
        units = new_object_array([A, B, C], 1)
        units += stream_of_array_call(0, 1)
        units += new_target(TEXT_PRED, B, 2)
        units += stream_call(0, b"filter", [2])
        units += new_target(APPEND_FN, BANG, 2)
        units += stream_call(0, b"map", [2])
        return return_to_list_string(units, BR_BANG_B), 8, 0, 4, ()

    def stream_factory_sorted_string():
        units = new_object_array([C, A, B], 1)
        units += stream_of_array_call(0, 1)
        units += stream_call(0, b"sorted")
        return return_to_list_string(units, BR_ABC), 8, 0, 4, ()

    def stream_factory_distinct_string():
        units = new_object_array([A, B, A], 1)
        units += stream_of_array_call(0, 1)
        units += stream_call(0, b"distinct")
        return return_to_list_string(units, BR_AB), 8, 0, 4, ()

    def stream_factory_flat_map_string():
        units = new_object_array([A, B], 1)
        units += stream_of_array_call(0, 1)
        units += new_target(STREAM_FN, BANG, 2)
        units += stream_call(0, b"flatMap", [2])
        return return_to_list_string(units, BR_BANG_AB), 8, 0, 4, ()

    def stream_factory_find_first_string():
        units = const_string(1, S[A])
        units += stream_of_call(0, 1)
        units += stream_call(0, b"findFirst")
        units += optional_to_string_call(0)
        return return_string_eq(units, OPT_A), 8, 0, 4, ()

    def stream_factory_empty_find_first_string():
        units = stream_empty_call(0)
        units += stream_call(0, b"findFirst")
        units += optional_to_string_call(0)
        return return_string_eq(units, OPT_EMPTY), 8, 0, 4, ()

    def stream_concat_string():
        units = new_object_array([A, B], 1)
        units += stream_of_array_call(0, 1)
        units += const_string(2, S[C])
        units += stream_of_call(1, 2)
        units += stream_concat_call(0, 0, 1)
        return return_to_list_string(units, BR_ABC), 8, 0, 4, ()

    def stream_concat_count():
        units = new_object_array([A, B], 1)
        units += stream_of_array_call(0, 1)
        units += const_string(2, S[C])
        units += stream_of_call(1, 2)
        units += stream_concat_call(0, 0, 1)
        return return_count_eq(units, 3, 0), 8, 0, 4, ()

    def stream_concat_empty_left():
        units = stream_empty_call(0)
        units += const_string(2, S[A])
        units += stream_of_call(1, 2)
        units += stream_concat_call(0, 0, 1)
        return return_to_list_string(units, BR_A), 8, 0, 4, ()

    def stream_concat_empty_right():
        units = const_string(2, S[A])
        units += stream_of_call(0, 2)
        units += stream_empty_call(1)
        units += stream_concat_call(0, 0, 1)
        return return_to_list_string(units, BR_A), 8, 0, 4, ()

    def stream_concat_both_empty():
        units = stream_empty_call(0)
        units += stream_empty_call(1)
        units += stream_concat_call(0, 0, 1)
        return return_to_list_string(units, BR_EMPTY), 8, 0, 4, ()

    def stream_concat_null_left_catch():
        def body():
            units = c4(1, 0)
            units += const_string(2, S[A])
            units += stream_of_call(2, 2)
            units += invoke(0x71, [1, 2], MID[(STREAM, b"concat", stream_concat)])
            return units

        return catch_exc(body, NPE)

    def stream_concat_null_right_catch():
        def body():
            units = const_string(1, S[A])
            units += stream_of_call(1, 1)
            units += c4(2, 0)
            units += invoke(0x71, [1, 2], MID[(STREAM, b"concat", stream_concat)])
            return units

        return catch_exc(body, NPE)

    def stream_concat_non_stream_catch():
        def body():
            units = const_string(1, S[A])
            units += stream_of_call(1, 1)
            units += const_string(2, S[B])
            units += invoke(0x71, [1, 2], MID[(STREAM, b"concat", stream_concat)])
            return units

        return catch_exc(body, CCE)

    def optional_stream_empty_string():
        units = optional_empty_call(0)
        units += optional_stream_call(0)
        return return_to_list_string(units, BR_EMPTY), 8, 0, 4, ()

    def optional_stream_empty_count():
        units = optional_empty_call(0)
        units += optional_stream_call(0)
        return return_count_eq(units, 0, 0), 8, 0, 4, ()

    def optional_stream_present_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += optional_stream_call(0)
        return return_to_list_string(units, BR_A), 8, 0, 4, ()

    def optional_stream_present_count():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += optional_stream_call(0)
        return return_count_eq(units, 1, 0), 8, 0, 4, ()

    def optional_stream_find_first_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += optional_stream_call(0)
        units += stream_call(0, b"findFirst")
        units += optional_to_string_call(0)
        return return_string_eq(units, OPT_A), 8, 0, 4, ()

    def optional_stream_empty_find_first_string():
        units = optional_empty_call(0)
        units += optional_stream_call(0)
        units += stream_call(0, b"findFirst")
        units += optional_to_string_call(0)
        return return_string_eq(units, OPT_EMPTY), 8, 0, 4, ()

    def optional_stream_map_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += optional_stream_call(0)
        units += new_target(APPEND_FN, BANG, 2)
        units += stream_call(0, b"map", [2])
        return return_to_list_string(units, BR_BANG_A), 8, 0, 4, ()

    def optional_stream_filter_false_string():
        units = const_string(1, S[A])
        units += optional_of_call(0, 1)
        units += optional_stream_call(0)
        units += new_target(TEXT_PRED, B, 2)
        units += stream_call(0, b"filter", [2])
        return return_to_list_string(units, BR_EMPTY), 8, 0, 4, ()

    def optional_stream_concat_count():
        units = new_object_array([A, C], 1)
        units += stream_of_array_call(1, 1)
        units += const_string(2, S[B])
        units += optional_of_call(2, 2)
        units += optional_stream_call(2)
        units += stream_concat_call(0, 1, 2)
        return return_count_eq(units, 3, 0), 8, 0, 4, ()

    def optional_stream_concat_string():
        units = new_object_array([A, C], 1)
        units += stream_of_array_call(1, 1)
        units += const_string(2, S[B])
        units += optional_of_call(2, 2)
        units += optional_stream_call(2)
        units += stream_concat_call(0, 1, 2)
        return return_to_list_string(units, BR_ACB), 8, 0, 4, ()

    reg(FLOW, b"streamEmptyCount", stream_empty_count)
    reg(FLOW, b"streamEmptyString", stream_empty_string)
    reg(FLOW, b"streamOfOneString", stream_of_one_string)
    reg(FLOW, b"streamOfOneCount", stream_of_one_count)
    reg(FLOW, b"streamOfVarargsString", stream_of_varargs_string)
    reg(FLOW, b"streamOfVarargsCount", stream_of_varargs_count)
    reg(FLOW, b"streamOfVarargsEmptyString", stream_of_varargs_empty_string)
    reg(FLOW, b"streamOfNullArrayCatch", stream_of_null_array_catch)
    reg(FLOW, b"streamOfSingleNullString", stream_of_single_null_string)
    reg(FLOW, b"streamOfNullableNullString", stream_of_nullable_null_string)
    reg(FLOW, b"streamOfNullablePresentString", stream_of_nullable_present_string)
    reg(FLOW, b"streamFactoryFilterMapString", stream_factory_filter_map_string)
    reg(FLOW, b"streamFactorySortedString", stream_factory_sorted_string)
    reg(FLOW, b"streamFactoryDistinctString", stream_factory_distinct_string)
    reg(FLOW, b"streamFactoryFlatMapString", stream_factory_flat_map_string)
    reg(FLOW, b"streamFactoryFindFirstString", stream_factory_find_first_string)
    reg(FLOW, b"streamFactoryEmptyFindFirstString", stream_factory_empty_find_first_string)
    reg(FLOW, b"streamConcatString", stream_concat_string)
    reg(FLOW, b"streamConcatCount", stream_concat_count)
    reg(FLOW, b"streamConcatEmptyLeft", stream_concat_empty_left)
    reg(FLOW, b"streamConcatEmptyRight", stream_concat_empty_right)
    reg(FLOW, b"streamConcatBothEmpty", stream_concat_both_empty)
    reg(FLOW, b"streamConcatNullLeftCatch", stream_concat_null_left_catch)
    reg(FLOW, b"streamConcatNullRightCatch", stream_concat_null_right_catch)
    reg(FLOW, b"streamConcatNonStreamCatch", stream_concat_non_stream_catch)
    reg(FLOW, b"optionalStreamEmptyString", optional_stream_empty_string)
    reg(FLOW, b"optionalStreamEmptyCount", optional_stream_empty_count)
    reg(FLOW, b"optionalStreamPresentString", optional_stream_present_string)
    reg(FLOW, b"optionalStreamPresentCount", optional_stream_present_count)
    reg(FLOW, b"optionalStreamFindFirstString", optional_stream_find_first_string)
    reg(FLOW, b"optionalStreamEmptyFindFirstString", optional_stream_empty_find_first_string)
    reg(FLOW, b"optionalStreamMapString", optional_stream_map_string)
    reg(FLOW, b"optionalStreamFilterFalseString", optional_stream_filter_false_string)
    reg(FLOW, b"optionalStreamConcatCount", optional_stream_concat_count)
    reg(FLOW, b"optionalStreamConcatString", optional_stream_concat_string)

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
            f"FAIL: classes_streamfactory.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, {len(FLOW_METHODS)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
