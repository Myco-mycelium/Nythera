#!/usr/bin/env python3
"""Build `userprog/classes_intstream.dex`.

Proves the synthetic `java.util.stream.IntStream` handles produced by
`String.chars()`, `String.codePoints()`, `StringBuilder.chars()` and
`StringBuilder.codePoints()` over 38 cases: count, sum, toArray, forEach,
iterator hasNext/nextInt/end/remove, surrogate pairs, empty text and typed
refusals (NullPointerException, NoSuchElementException,
UnsupportedOperationException).
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_intstream.dex"

EXPECTED_SHA256 = "560f69300d70f686dd25ee49308d2412cc856b3c99a8760471332c4521508b24"
EXPECTED_SIZE = 5688

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
CHAR_ARRAY = b"[C"
INT_ARRAY = b"[I"
STRINGBUILDER = b"Ljava/lang/StringBuilder;"
INTSTREAM = b"Ljava/util/stream/IntStream;"
OFINT = b"Ljava/util/PrimitiveIterator$OfInt;"
INTCONSUMER = b"Ljava/util/function/IntConsumer;"
COLLECTOR = b"Lnyrqis/apk/IntCollector;"
FLOW = b"Lnyrqis/apk/IntStreamFlow;"
NPE = b"Ljava/lang/NullPointerException;"
UOE = b"Ljava/lang/UnsupportedOperationException;"
NOELEM = b"Ljava/util/NoSuchElementException;"
SOURCE = b"IntStreamFlow.java"

I = b"I"
V = b"V"
Z = b"Z"
J = b"J"

ABC = b"ABC"
EMPTY = b""

FLOW_METHODS = [
    b"charsPlainCount",
    b"charsPlainSum",
    b"charsEmptyCount",
    b"charsEmptySum",
    b"charsToArrayLen",
    b"charsToArrayElem0",
    b"charsToArrayElem2",
    b"charsSurrogateCount",
    b"charsSurrogateSum",
    b"charsSurrogateArrayElem0",
    b"charsForEachCount",
    b"charsForEachNullCatch",
    b"charsIteratorHasNext",
    b"charsIteratorNext",
    b"charsIteratorSecond",
    b"charsIteratorEnd",
    b"charsIteratorEndCatch",
    b"charsIteratorRemoveCatch",
    b"codepointsPlainCount",
    b"codepointsPlainSum",
    b"codepointsSurrogateCount",
    b"codepointsSurrogateSum",
    b"codepointsSurrogateArrayLen",
    b"codepointsSurrogateArrayElem0",
    b"codepointsSurrogateArrayElem1",
    b"codepointsEmptyCount",
    b"codepointsForEachCount",
    b"codepointsForEachNullCatch",
    b"codepointsIteratorNext",
    b"codepointsIteratorSecond",
    b"codepointsIteratorEnd",
    b"codepointsIteratorEndCatch",
    b"charsDistinctRefused",
    b"builderCharsCount",
    b"builderCharsSum",
    b"builderCodePointsCount",
    b"builderCodePointsSum",
    b"builderEmptyCharsCount",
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
    assert -8 <= value <= 7
    return [0x12 | (reg << 8) | ((value & 0xF) << 12)]


def c16(reg, value):
    assert -32768 <= value <= 32767
    return [0x13 | (reg << 8), value & 0xFFFF]


def c32(reg, value):
    value &= 0xFFFFFFFF
    return [0x14 | (reg << 8), value & 0xFFFF, (value >> 16) & 0xFFFF]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx & 0xFFFF]


def array_length(dst, array_reg):
    return [0x21 | (dst << 8) | (array_reg << 12)]


def aget_int(dst, array_reg, index_reg):
    return [0x44 | (dst << 8), array_reg | (index_reg << 8)]


def aput_char(value_reg, array_reg, index_reg):
    return [0x50 | (value_reg << 8), array_reg | (index_reg << 8)]


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_result_wide(reg):
    return [0x0B | (reg << 8)]


def move_result_object(reg):
    return [0x0C | (reg << 8)]


def move_exception(reg):
    return [0x0D | (reg << 8)]


def long_to_int(dst, src):
    return [0x84 | (dst << 8) | (src << 12)]


def instance_of(dst, src, type_idx):
    return [0x20 | (dst << 8) | (src << 12), type_idx & 0xFFFF]


def ret(reg):
    return [0x0F | (reg << 8)]


def return_void():
    return [0x0E]


def sget_int(dst, field_idx):
    return [0x60 | (dst << 8), field_idx & 0xFFFF]


def sput_int(src, field_idx):
    return [0x67 | (src << 8), field_idx & 0xFFFF]


def add_int_lit8(dst, src, lit):
    return [0xD8 | (dst << 8), src | ((lit & 0xFF) << 8)]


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


def build_dex() -> bytes:
    init_void = (V, ())
    accept_int = (V, (I,))
    init_chars = (V, (CHAR_ARRAY,))
    append_string = (STRINGBUILDER, (STRING,))
    string_chars = (INTSTREAM, ())
    stream_count = (J, ())
    stream_sum = (I, ())
    stream_to_array = (INT_ARRAY, ())
    stream_for_each = (V, (INTCONSUMER,))
    stream_iterator = (OFINT, ())
    of_has_next = (Z, ())
    of_next_int = (I, ())
    flow_int = (I, ())

    protos = list(dict.fromkeys([
        init_void,
        accept_int,
        init_chars,
        append_string,
        string_chars,
        stream_count,
        stream_sum,
        stream_to_array,
        stream_for_each,
        stream_iterator,
        of_has_next,
        of_next_int,
        flow_int,
    ]))

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (COLLECTOR, b"<init>", init_void),
        (COLLECTOR, b"accept", accept_int),
        (STRING, b"chars", string_chars),
        (STRING, b"codePoints", string_chars),
        (STRING, b"<init>", init_chars),
        (STRINGBUILDER, b"<init>", init_void),
        (STRINGBUILDER, b"append", append_string),
        (STRINGBUILDER, b"chars", string_chars),
        (STRINGBUILDER, b"codePoints", string_chars),
        (INTSTREAM, b"count", stream_count),
        (INTSTREAM, b"sum", stream_sum),
        (INTSTREAM, b"toArray", stream_to_array),
        (INTSTREAM, b"forEach", stream_for_each),
        (INTSTREAM, b"iterator", stream_iterator),
        (INTSTREAM, b"distinct", string_chars),
        (OFINT, b"hasNext", of_has_next),
        (OFINT, b"nextInt", of_next_int),
        (OFINT, b"remove", init_void),
    ]
    method_defs += [(FLOW, name, flow_int) for name in FLOW_METHODS]
    field_defs = [(COLLECTOR, b"count", I)]

    descriptors = [
        OBJECT,
        STRING,
        CHAR_ARRAY,
        INT_ARRAY,
        STRINGBUILDER,
        INTSTREAM,
        OFINT,
        INTCONSUMER,
        COLLECTOR,
        FLOW,
        NPE,
        UOE,
        NOELEM,
        I,
        V,
        Z,
        J,
    ]
    base_strings = [
        OBJECT,
        STRING,
        CHAR_ARRAY,
        INT_ARRAY,
        STRINGBUILDER,
        INTSTREAM,
        OFINT,
        INTCONSUMER,
        COLLECTOR,
        FLOW,
        NPE,
        UOE,
        NOELEM,
        SOURCE,
        b"<init>",
        b"chars",
        b"codePoints",
        b"append",
        b"count",
        b"sum",
        b"toArray",
        b"forEach",
        b"iterator",
        b"hasNext",
        b"nextInt",
        b"remove",
        b"distinct",
        b"accept",
        ABC,
        EMPTY,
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

    descriptors.sort(key=lambda d: S[d])
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}
    MI = {}
    for idx, (cls, name, _proto) in enumerate(method_defs):
        if (cls, name) not in MI:
            MI[(cls, name)] = idx

    field_defs.sort(key=lambda f: (T[f[0]], S[f[1]], T[f[2]]))
    F = {(cls, name, ftype): i for i, (cls, name, ftype) in enumerate(field_defs)}
    field_count = len(field_defs)

    classes = [COLLECTOR, FLOW]
    class_interfaces = {COLLECTOR: [INTCONSUMER], FLOW: []}

    def init_object(regs=1):
        return invoke(0x70, [0], MI[(OBJECT, b"<init>")]) + return_void(), regs, 1, 1, ()

    def catch_uoe(build_body, exc_type, regs, outs):
        units, handler_regs = build_body()
        units += c4(regs - 2, 0) + ret(regs - 2)
        handler = len(units)
        units += move_exception(regs - 2)
        units += instance_of(regs - 1, regs - 2, T[exc_type])
        units += ret(regs - 1)
        tries = [(0, handler, [(T[exc_type], handler)], None)]
        return units, max(regs, handler_regs), 0, outs, tries

    def string_stream(text, method, out_reg, scratch_reg):
        units = const_string(out_reg, S[text])
        units += invoke(0x6E, [out_reg], MI[(STRING, method)])
        units += move_result_object(out_reg)
        return units

    def codepoints_stream(text, out_reg):
        return const_string(out_reg, S[text]) + invoke(
            0x6E, [out_reg], MI[(STRING, b"codePoints")]
        ) + move_result_object(out_reg)

    def make_surrogate_string(str_reg, array_reg, scratch, index_reg):
        units = c16(scratch, 3)
        units += new_array(array_reg, scratch, T[CHAR_ARRAY])
        for position, unit in enumerate([0xD83D, 0xDE00, 0x41]):
            units += c16(index_reg, position)
            units += c32(scratch, unit)
            units += aput_char(scratch, array_reg, index_reg)
        units += new_instance(str_reg, T[STRING])
        units += invoke(0x70, [str_reg, array_reg], MI[(STRING, b"<init>")])
        return units

    def builder_stream(text, method, sb_reg, scratch_reg):
        units = new_instance(sb_reg, T[STRINGBUILDER])
        units += invoke(0x70, [sb_reg], MI[(STRINGBUILDER, b"<init>")])
        units += const_string(scratch_reg, S[text])
        units += invoke(0x6E, [sb_reg, scratch_reg], MI[(STRINGBUILDER, b"append")])
        units += move_result_object(scratch_reg)
        units += invoke(0x6E, [sb_reg], MI[(STRINGBUILDER, method)])
        units += move_result_object(sb_reg)
        return units

    def count_of(stream_builder, regs, outs):
        def fn():
            units, stream_reg = stream_builder()
            units += invoke(0x72, [stream_reg], MI[(INTSTREAM, b"count")])
            units += move_result_wide(stream_reg)
            units += long_to_int(stream_reg, stream_reg)
            units += ret(stream_reg)
            return units, regs, 0, outs, ()

        return fn

    def sum_of(stream_builder, regs, outs):
        def fn():
            units, stream_reg = stream_builder()
            units += invoke(0x72, [stream_reg], MI[(INTSTREAM, b"sum")])
            units += move_result(stream_reg)
            units += ret(stream_reg)
            return units, regs, 0, outs, ()

        return fn

    def to_array_len_of(stream_builder, regs, outs):
        def fn():
            units, stream_reg = stream_builder()
            units += invoke(0x72, [stream_reg], MI[(INTSTREAM, b"toArray")])
            units += move_result_object(stream_reg)
            units += array_length(stream_reg, stream_reg)
            units += ret(stream_reg)
            return units, regs, 0, outs, ()

        return fn

    def to_array_elem_of(stream_builder, index, regs, outs):
        def fn():
            units, stream_reg = stream_builder()
            units += invoke(0x72, [stream_reg], MI[(INTSTREAM, b"toArray")])
            units += move_result_object(stream_reg)
            units += c4(stream_reg + 1, index)
            units += aget_int(stream_reg, stream_reg, stream_reg + 1)
            units += ret(stream_reg)
            return units, regs, 0, outs, ()

        return fn

    def iterator_call_of(stream_builder, calls, regs, outs):
        def fn():
            units, stream_reg = stream_builder()
            units += invoke(0x72, [stream_reg], MI[(INTSTREAM, b"iterator")])
            units += move_result_object(stream_reg)
            result_reg = stream_reg + 1
            for call in calls:
                if call == b"hasNext":
                    units += invoke(0x72, [stream_reg], MI[(OFINT, b"hasNext")])
                    units += move_result(result_reg)
                else:
                    units += invoke(0x72, [stream_reg], MI[(OFINT, b"nextInt")])
                    units += move_result(result_reg)
            units += ret(result_reg)
            return units, regs, 0, outs, ()

        return fn

    def iterator_catch_of(stream_builder, method, skip, exc_type, regs, outs):
        def body():
            units, stream_reg = stream_builder()
            units += invoke(0x72, [stream_reg], MI[(INTSTREAM, b"iterator")])
            units += move_result_object(stream_reg)
            for _ in range(skip):
                units += invoke(0x72, [stream_reg], MI[(OFINT, b"nextInt")])
                units += move_result(stream_reg + 1)
            units += invoke(0x72, [stream_reg], MI[(OFINT, method)])
            return units, stream_reg + 1

        return lambda: catch_uoe(body, exc_type, regs, outs)

    def code_points_surrogate_stream():
        units = make_surrogate_string(0, 1, 2, 3)
        units += invoke(0x6E, [0], MI[(STRING, b"codePoints")])
        units += move_result_object(0)
        return units

    def chars_surrogate_stream():
        units = make_surrogate_string(0, 1, 2, 3)
        units += invoke(0x6E, [0], MI[(STRING, b"chars")])
        units += move_result_object(0)
        return units

    def for_each_count(stream_builder, regs, outs):
        def fn():
            units, stream_reg = stream_builder()
            units += c4(stream_reg + 1, 0)
            units += sput_int(stream_reg + 1, F[(COLLECTOR, b"count", I)])
            units += new_instance(stream_reg + 1, T[COLLECTOR])
            units += invoke(0x70, [stream_reg + 1], MI[(COLLECTOR, b"<init>")])
            units += invoke(0x72, [stream_reg, stream_reg + 1], MI[(INTSTREAM, b"forEach")])
            units += sget_int(stream_reg, F[(COLLECTOR, b"count", I)])
            units += ret(stream_reg)
            return units, regs, 0, outs, ()

        return fn

    def for_each_null(stream_builder, regs, outs):
        def body():
            units, stream_reg = stream_builder()
            units += c4(stream_reg + 1, 0)
            units += invoke(0x72, [stream_reg, stream_reg + 1], MI[(INTSTREAM, b"forEach")])
            return units, stream_reg + 2

        return lambda: catch_uoe(body, NPE, regs, outs)

    builders = {}
    builders[(OBJECT, b"<init>")] = lambda: init_object(1)
    builders[(COLLECTOR, b"<init>")] = lambda: init_object(1)

    def collector_accept():
        units = sget_int(0, F[(COLLECTOR, b"count", I)])
        units += add_int_lit8(0, 0, 1)
        units += sput_int(0, F[(COLLECTOR, b"count", I)])
        units += return_void()
        return units, 2, 2, 0, ()

    builders[(COLLECTOR, b"accept")] = collector_accept

    def plain_chars():
        return string_stream(ABC, b"chars", 0, 1), 0

    def empty_chars():
        return string_stream(EMPTY, b"chars", 0, 1), 0

    def plain_codepoints():
        return string_stream(ABC, b"codePoints", 0, 1), 0

    def empty_codepoints():
        return string_stream(EMPTY, b"codePoints", 0, 1), 0

    def surr_chars():
        return chars_surrogate_stream(), 0

    def surr_codepoints():
        return code_points_surrogate_stream(), 0

    def builder_text(text, method):
        def fn():
            return builder_stream(text, method, 0, 1), 0

        return fn

    def builder_surrogate(method):
        def fn():
            units = new_instance(0, T[STRINGBUILDER])
            units += invoke(0x70, [0], MI[(STRINGBUILDER, b"<init>")])
            units += make_surrogate_string(2, 1, 3, 4)
            units += invoke(0x6E, [0, 2], MI[(STRINGBUILDER, b"append")])
            units += move_result_object(3)
            units += invoke(0x6E, [0], MI[(STRINGBUILDER, method)])
            units += move_result_object(0)
            return units, 0

        return fn

    cases = {
        b"charsPlainCount": count_of(plain_chars, 4, 1),
        b"charsPlainSum": sum_of(plain_chars, 4, 1),
        b"charsEmptyCount": count_of(empty_chars, 4, 1),
        b"charsEmptySum": sum_of(empty_chars, 4, 1),
        b"charsToArrayLen": to_array_len_of(plain_chars, 4, 1),
        b"charsToArrayElem0": to_array_elem_of(plain_chars, 0, 4, 1),
        b"charsToArrayElem2": to_array_elem_of(plain_chars, 2, 4, 1),
        b"charsSurrogateCount": count_of(surr_chars, 5, 2),
        b"charsSurrogateSum": sum_of(surr_chars, 5, 2),
        b"charsSurrogateArrayElem0": to_array_elem_of(surr_chars, 0, 5, 2),
        b"charsForEachCount": for_each_count(plain_chars, 4, 2),
        b"charsForEachNullCatch": for_each_null(plain_chars, 5, 2),
        b"charsIteratorHasNext": iterator_call_of(plain_chars, [b"hasNext"], 4, 1),
        b"charsIteratorNext": iterator_call_of(plain_chars, [b"nextInt"], 4, 1),
        b"charsIteratorSecond": iterator_call_of(plain_chars, [b"nextInt", b"nextInt"], 4, 1),
        b"charsIteratorEnd": iterator_call_of(
            plain_chars, [b"nextInt", b"nextInt", b"nextInt", b"hasNext"], 4, 1
        ),
        b"charsIteratorEndCatch": iterator_catch_of(
            plain_chars, b"nextInt", 3, NOELEM, 5, 1
        ),
        b"charsIteratorRemoveCatch": iterator_catch_of(plain_chars, b"remove", 0, UOE, 5, 1),
        b"codepointsPlainCount": count_of(plain_codepoints, 4, 1),
        b"codepointsPlainSum": sum_of(plain_codepoints, 4, 1),
        b"codepointsSurrogateCount": count_of(surr_codepoints, 5, 2),
        b"codepointsSurrogateSum": sum_of(surr_codepoints, 5, 2),
        b"codepointsSurrogateArrayLen": to_array_len_of(surr_codepoints, 5, 2),
        b"codepointsSurrogateArrayElem0": to_array_elem_of(surr_codepoints, 0, 5, 2),
        b"codepointsSurrogateArrayElem1": to_array_elem_of(surr_codepoints, 1, 5, 2),
        b"codepointsEmptyCount": count_of(empty_codepoints, 4, 1),
        b"codepointsForEachCount": for_each_count(plain_codepoints, 4, 2),
        b"codepointsForEachNullCatch": for_each_null(plain_codepoints, 5, 2),
        b"codepointsIteratorNext": iterator_call_of(surr_codepoints, [b"nextInt"], 5, 2),
        b"codepointsIteratorSecond": iterator_call_of(
            surr_codepoints, [b"nextInt", b"nextInt"], 5, 2
        ),
        b"codepointsIteratorEnd": iterator_call_of(
            surr_codepoints, [b"nextInt", b"nextInt", b"hasNext"], 5, 2
        ),
        b"codepointsIteratorEndCatch": iterator_catch_of(
            surr_codepoints, b"nextInt", 2, NOELEM, 6, 2
        ),
        b"charsDistinctRefused": lambda: catch_uoe(
            lambda: (string_stream(ABC, b"chars", 0, 1) + invoke(0x72, [0], MI[(INTSTREAM, b"distinct")]), 2),
            UOE,
            4,
            1,
        ),
        b"builderCharsCount": count_of(builder_text(ABC, b"chars"), 4, 2),
        b"builderCharsSum": sum_of(builder_text(ABC, b"chars"), 4, 2),
        b"builderCodePointsCount": count_of(builder_surrogate(b"codePoints"), 5, 2),
        b"builderCodePointsSum": sum_of(builder_surrogate(b"codePoints"), 5, 2),
        b"builderEmptyCharsCount": count_of(builder_text(EMPTY, b"chars"), 4, 2),
    }
    for name in FLOW_METHODS:
        builders[(FLOW, name)] = cases[name]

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
    for cls in classes:
        ifaces = class_interfaces[cls]
        interfaces_off_of[cls] = add_type_list(("ifaces", cls), tuple(ifaces)) if ifaces else 0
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
    for _class_idx, cls in class_indexes:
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
        for idx, (fcls, _fname, _ftype) in enumerate(field_defs):
            if fcls != cls:
                continue
            if _fname == b"count":
                static_fields.append(idx)
            else:
                instance_fields.append(idx)
        data = bytearray([len(static_fields), len(instance_fields), len(direct), len(virtual)])
        for members in (static_fields, instance_fields):
            previous = 0
            for field_idx in members:
                data += uleb(field_idx - previous)
                data += uleb(0x0009 if members is static_fields else 0x0001)
                previous = field_idx
        for methods, is_direct in ((direct, True), (virtual, False)):
            previous = 0
            for method_idx in methods:
                flags = 0x0009 if cls == FLOW and method_defs[method_idx][1] != b"<init>" else 0x0001
                if not is_direct:
                    flags = 0x0001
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

    class_defs_blob = b""
    for class_idx, cls in class_indexes:
        class_defs_blob += struct.pack(
            "<8I",
            class_idx,
            0x1,
            T[OBJECT],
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
            f"FAIL: classes_intstream.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, {len(FLOW_METHODS)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
