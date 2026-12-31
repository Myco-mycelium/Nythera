#!/usr/bin/env python3
"""Build `userprog/classes_strlines.dex`.

Proves the next real `java.lang.String` methods and the collection handles
they return:

    Lnyrqis/apk/ArrayIterator;   implements java.util.Iterator
        fields: items [Ljava/lang/String;, index I
        <init>(String[])V, hasNext()Z, next()Object
    Lnyrqis/apk/ArrayIterable;   implements java.lang.Iterable
        fields: items [Ljava/lang/String;
        <init>(String[])V, iterator()Iterator
    Lnyrqis/apk/Collector;       implements java.util.function.Consumer
        static field: count I
        <init>()V, accept(Object)V
    Lnyrqis/apk/StrLinesFlow;
        linesCount()I                 "a\\nb\\nc".lines().count() == 3
        linesEmptyCount()I            "".lines().count() == 0
        linesTrailingEmpty()I         "a\\n\\n".lines().count() == 2
        linesNoFinalNewline()I        "a\\nb".lines().count() == 2
        linesCrlf()I                  "a\\r\\nb\\r\\n".lines().count() == 2
        linesCr()I                    "a\\rb".lines().count() == 2
        linesToListSize()I            "a\\nb\\nc".lines().toList().size() == 3
        linesToListGet()I             ...toList().get(1).equals("b")
        linesListIsEmpty()I           "".lines().toList().isEmpty() == 1
        linesListContains()I          toList().contains("b") == 1
        linesListMissing()I           toList().contains("z") == 0
        linesListToString()I          toList().toString().equals("[a, b]")
        linesListGetOutOfBounds()I    get(5) catches IndexOutOfBoundsException
        linesIteratorHasNext()I       lines("x\\ny").iterator().hasNext() == 1
        linesIteratorNext()I          iterator().next().equals("x") == 1
        linesIteratorSecond()I        second next().equals("y") == 1
        linesIteratorEnd()I           after two nexts hasNext() == 0
        linesIteratorRemoveRefused()I remove() catches UnsupportedOperationException
        linesForEach()I               forEach(collector) counted 3 accepts
        linesForEachNull()I           forEach(null) catches NullPointerException
        listAddRefused()I             toList().add(null) catches UnsupportedOperationException
        joinIterableBasic()I          String.join("-", {"x","y","z"}) == "x-y-z"
        joinIterableEmpty()I          String.join("-", {}) == ""
        joinIterableNullElem()I       String.join("-", {"a",null,"b"}) == "a-null-b"
        joinIterableNullDelim()I      String.join(null, iterable) catches NPE
        joinIterableNullElements()I   String.join("-", null) catches NPE
        joinIterableRepeated()I       the same Iterable joins twice

All tables are sorted the way the format requires; checksum and signature
are written the same way as the other fixtures. Re-running must reproduce the
committed file byte for byte.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_strlines.dex"

EXPECTED_SHA256 = "3aac588f774e0208f3ef9232bdd9e222b7a800c8d3ae06afbe3114123d828712"
EXPECTED_SIZE = 4856

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
CHAR_SEQUENCE = b"Ljava/lang/CharSequence;"
STRING_ARRAY = b"[Ljava/lang/String;"
ITERABLE = b"Ljava/lang/Iterable;"
ITERATOR = b"Ljava/util/Iterator;"
CONSUMER = b"Ljava/util/function/Consumer;"
STREAM = b"Ljava/util/stream/Stream;"
LIST = b"Ljava/util/List;"
ARRAY_ITERABLE = b"Lnyrqis/apk/ArrayIterable;"
ARRAY_ITERATOR = b"Lnyrqis/apk/ArrayIterator;"
COLLECTOR = b"Lnyrqis/apk/Collector;"
FLOW = b"Lnyrqis/apk/StrLinesFlow;"
NPE = b"Ljava/lang/NullPointerException;"
UOE = b"Ljava/lang/UnsupportedOperationException;"
IOOBE = b"Ljava/lang/IndexOutOfBoundsException;"
SOURCE = b"StrLinesFlow.java"

I = b"I"
V = b"V"
Z = b"Z"
J = b"J"

NL3 = b"a\nb\nc"
EMPTY = b""
TRAIL = b"a\n\n"
CRLF_TWO = b"a\r\nb\r\n"
CR_TWO = b"a\rb"
NO_FINAL = b"a\nb"
X_Y = b"x\ny"
X = b"x"
Y = b"y"
B = b"b"
BRACKET = b"[a, b]"
DASH = b"-"
A = b"a"
C = b"c"
X_Y_Z = b"x-y-z"
P = b"p"
Z_LOWER = b"z"
A_NULL_B = b"a-null-b"

FLOW_METHODS = [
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


def cw16(reg, value):
    return [0x16 | (reg << 8), value & 0xFFFF]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx & 0xFFFF]


def filled_new_array(regs, type_idx):
    count = len(regs)
    assert 1 <= count <= 5
    g = regs[4] if count == 5 else 0
    unit0 = 0x24 | (count << 12) | (g << 8)
    unit1 = type_idx & 0xFFFF
    unit2 = 0
    for position, reg in enumerate(regs[:4]):
        unit2 |= (reg & 0xF) << (4 * position)
    return [unit0, unit1, unit2]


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


def iget_int(dst, obj, field_idx):
    return [0x52 | (dst << 8) | (obj << 12), field_idx & 0xFFFF]


def iput_object(value, obj, field_idx):
    return [0x5B | (value << 8) | (obj << 12), field_idx & 0xFFFF]


def iput_int(value, obj, field_idx):
    return [0x59 | (value << 8) | (obj << 12), field_idx & 0xFFFF]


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


def finish_checks(units, compare_pairs, result_reg):
    branches = []
    for a, b in compare_pairs:
        branches.append(len(units))
        units += [0x33 | (a << 8) | (b << 12), 0]
    units += c4(result_reg, 1) + ret(result_reg)
    fail = len(units)
    units += c4(result_reg, 0) + ret(result_reg)
    for at in branches:
        units[at + 1] = (fail - at) & 0xFFFF
    return units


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
    string_equals = (Z, (OBJECT,))
    string_join_iterable = (STRING, (CHAR_SEQUENCE, ITERABLE))
    string_lines = (STREAM, ())
    stream_count = (J, ())
    stream_to_list = (LIST, ())
    stream_iterator = (ITERATOR, ())
    stream_for_each = (V, (CONSUMER,))
    list_size = (I, ())
    list_is_empty = (Z, ())
    list_get = (OBJECT, (I,))
    list_contains = (Z, (OBJECT,))
    list_iterator = (ITERATOR, ())
    list_to_string = (STRING, ())
    list_add = (Z, (OBJECT,))
    iter_has_next = (Z, ())
    iter_next = (OBJECT, ())
    iter_remove = (V, ())
    collector_accept = (V, (OBJECT,))
    arrayiterable_init = (V, (STRING_ARRAY,))
    arrayiterable_iterator = (ITERATOR, ())
    arrayiterator_init = (V, (STRING_ARRAY,))
    arrayiterator_has_next = (Z, ())
    arrayiterator_next = (OBJECT, ())
    flow_int = (I, ())

    protos = [
        init_void,
        string_equals,
        string_join_iterable,
        string_lines,
        stream_count,
        stream_to_list,
        stream_iterator,
        stream_for_each,
        list_size,
        list_is_empty,
        list_get,
        list_contains,
        list_iterator,
        list_to_string,
        list_add,
        iter_has_next,
        iter_next,
        iter_remove,
        collector_accept,
        arrayiterable_init,
        arrayiterable_iterator,
        arrayiterator_init,
        arrayiterator_has_next,
        arrayiterator_next,
        flow_int,
    ]

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (STRING, b"equals", string_equals),
        (STRING, b"join", string_join_iterable),
        (STRING, b"lines", string_lines),
        (STREAM, b"count", stream_count),
        (STREAM, b"toList", stream_to_list),
        (STREAM, b"iterator", stream_iterator),
        (STREAM, b"forEach", stream_for_each),
        (LIST, b"size", list_size),
        (LIST, b"isEmpty", list_is_empty),
        (LIST, b"get", list_get),
        (LIST, b"contains", list_contains),
        (LIST, b"iterator", list_iterator),
        (LIST, b"toString", list_to_string),
        (LIST, b"add", list_add),
        (ITERATOR, b"hasNext", iter_has_next),
        (ITERATOR, b"next", iter_next),
        (ITERATOR, b"remove", iter_remove),
        (COLLECTOR, b"<init>", init_void),
        (COLLECTOR, b"accept", collector_accept),
        (ARRAY_ITERABLE, b"<init>", arrayiterable_init),
        (ARRAY_ITERABLE, b"iterator", arrayiterable_iterator),
        (ARRAY_ITERATOR, b"<init>", arrayiterator_init),
        (ARRAY_ITERATOR, b"hasNext", arrayiterator_has_next),
        (ARRAY_ITERATOR, b"next", arrayiterator_next),
    ]
    method_defs += [(FLOW, name, flow_int) for name in FLOW_METHODS]

    field_defs = [
        (ARRAY_ITERABLE, b"items", STRING_ARRAY),
        (ARRAY_ITERATOR, b"items", STRING_ARRAY),
        (ARRAY_ITERATOR, b"index", I),
        (COLLECTOR, b"count", I),
    ]

    classes = [ARRAY_ITERABLE, ARRAY_ITERATOR, COLLECTOR, FLOW]
    class_interfaces = {
        ARRAY_ITERABLE: [ITERABLE],
        ARRAY_ITERATOR: [ITERATOR],
        COLLECTOR: [CONSUMER],
        FLOW: [],
    }

    descriptors = [
        OBJECT,
        STRING,
        CHAR_SEQUENCE,
        STRING_ARRAY,
        ITERABLE,
        ITERATOR,
        CONSUMER,
        STREAM,
        LIST,
        ARRAY_ITERABLE,
        ARRAY_ITERATOR,
        COLLECTOR,
        FLOW,
        NPE,
        UOE,
        IOOBE,
        I,
        V,
        Z,
        J,
    ]

    base_strings = [
        OBJECT,
        STRING,
        CHAR_SEQUENCE,
        STRING_ARRAY,
        ITERABLE,
        ITERATOR,
        CONSUMER,
        STREAM,
        LIST,
        ARRAY_ITERABLE,
        ARRAY_ITERATOR,
        COLLECTOR,
        FLOW,
        NPE,
        UOE,
        IOOBE,
        SOURCE,
        b"<init>",
        b"equals",
        b"join",
        b"lines",
        b"count",
        b"toList",
        b"iterator",
        b"forEach",
        b"hasNext",
        b"next",
        b"size",
        b"isEmpty",
        b"get",
        b"contains",
        b"toString",
        b"add",
        b"remove",
        b"accept",
        b"items",
        b"index",
        NL3,
        EMPTY,
        TRAIL,
        CRLF_TWO,
        CR_TWO,
        NO_FINAL,
        X_Y,
        X,
        Y,
        B,
        BRACKET,
        DASH,
        A,
        C,
        X_Y_Z,
        P,
        Z_LOWER,
        A_NULL_B,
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
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}
    MI = {}
    for idx, (cls, name, proto) in enumerate(method_defs):
        if (cls, name) not in MI:
            MI[(cls, name)] = idx

    field_defs.sort(key=lambda f: (T[f[0]], S[f[1]], T[f[2]]))
    F = {(cls, name, ftype): i for i, (cls, name, ftype) in enumerate(field_defs)}
    field_count = len(field_defs)

    def init_object(regs=1):
        return invoke(0x70, [0], MI[(OBJECT, b"<init>")]) + return_void(), regs, 1, 1, ()

    def count_case(text, expected):
        units = const_string(0, S[text])
        units += invoke(0x6E, [0], MI[(STRING, b"lines")])
        units += move_result_object(0)
        units += invoke(0x72, [0], MI[(STREAM, b"count")])
        units += move_result_wide(1)
        units += cw16(3, expected)
        units += cmp_long(5, 1, 3)
        units = branch_if_eqz_false_then_true(units, 5, 0)
        return units, 6, 0, 1, ()

    def catch_uoe(build_body, exc_type, regs, outs):
        units, handler_regs = build_body()
        handler = len(units)
        units += move_exception(regs - 2)
        units += instance_of(regs - 1, regs - 2, T[exc_type])
        units += ret(regs - 1)
        tries = [(0, handler, [(T[exc_type], handler)], None)]
        return units, max(regs, handler_regs), 0, outs, tries

    def catch_npe(build_body, regs, outs):
        return catch_uoe(build_body, NPE, regs, outs)

    def catch_ioobe(build_body, regs, outs):
        return catch_uoe(build_body, IOOBE, regs, outs)

    def lines_to_list(reg_in, reg_out, start_pc):
        units = const_string(reg_in, S[NL3])
        units += invoke(0x6E, [reg_in], MI[(STRING, b"lines")])
        units += move_result_object(reg_in)
        units += invoke(0x72, [reg_in], MI[(STREAM, b"toList")])
        units += move_result_object(reg_out)
        return units

    builders = {}

    def reg(cls, name, fn):
        builders[(cls, name)] = fn

    reg(OBJECT, b"<init>", lambda: init_object(1))
    reg(COLLECTOR, b"<init>", lambda: init_object(1))

    # Collector.accept increments the static count field.
    def collector_accept():
        units = sget_int(0, F[(COLLECTOR, b"count", I)])
        units += add_int_lit8(0, 0, 1)
        units += sput_int(0, F[(COLLECTOR, b"count", I)])
        units += return_void()
        return units, 2, 2, 0, ()

    reg(COLLECTOR, b"accept", collector_accept)

    # ArrayIterator: fields items [String, index I.
    def arrayiterator_init():
        units = invoke(0x70, [0], MI[(OBJECT, b"<init>")])
        units += iput_object(1, 0, F[(ARRAY_ITERATOR, b"items", STRING_ARRAY)])
        units += c4(1, 0)
        units += iput_int(1, 0, F[(ARRAY_ITERATOR, b"index", I)])
        units += return_void()
        return units, 2, 2, 1, ()

    def arrayiterator_has_next():
        # registers=3, ins=1: v0/v1 locals, v2 this.
        units = iget_object(0, 2, F[(ARRAY_ITERATOR, b"items", STRING_ARRAY)])
        units += array_length(0, 0)
        units += iget_int(1, 2, F[(ARRAY_ITERATOR, b"index", I)])
        at = len(units)
        units += [0x34 | (1 << 8) | (0 << 12), 0]
        units += c4(0, 0) + ret(0)
        target = len(units)
        units += c4(0, 1) + ret(0)
        units[at + 1] = (target - at) & 0xFFFF
        return units, 3, 1, 0, ()

    def arrayiterator_next():
        # registers=4, ins=1: v0/v1/v2 locals, v3 this.
        units = iget_object(0, 3, F[(ARRAY_ITERATOR, b"items", STRING_ARRAY)])
        units += iget_int(1, 3, F[(ARRAY_ITERATOR, b"index", I)])
        units += aget_object(2, 0, 1)
        units += add_int_lit8(1, 1, 1)
        units += iput_int(1, 3, F[(ARRAY_ITERATOR, b"index", I)])
        units += ret_object(2)
        return units, 4, 1, 0, ()

    reg(ARRAY_ITERATOR, b"<init>", arrayiterator_init)
    reg(ARRAY_ITERATOR, b"hasNext", arrayiterator_has_next)
    reg(ARRAY_ITERATOR, b"next", arrayiterator_next)

    # ArrayIterable: field items [String.
    def arrayiterable_init():
        units = invoke(0x70, [0], MI[(OBJECT, b"<init>")])
        units += iput_object(1, 0, F[(ARRAY_ITERABLE, b"items", STRING_ARRAY)])
        units += return_void()
        return units, 2, 2, 1, ()

    def arrayiterable_iterator():
        # registers=2, ins=1: v0 local, v1 this.
        units = iget_object(0, 1, F[(ARRAY_ITERABLE, b"items", STRING_ARRAY)])
        units += new_instance(1, T[ARRAY_ITERATOR])
        units += invoke(0x70, [1, 0], MI[(ARRAY_ITERATOR, b"<init>")])
        units += ret_object(1)
        return units, 2, 1, 2, ()

    reg(ARRAY_ITERABLE, b"<init>", arrayiterable_init)
    reg(ARRAY_ITERABLE, b"iterator", arrayiterable_iterator)

    # Flow methods.
    def lines_count():
        return count_case(NL3, 3)

    def lines_empty_count():
        return count_case(EMPTY, 0)

    def lines_trailing_empty():
        return count_case(TRAIL, 2)

    def lines_no_final():
        return count_case(NO_FINAL, 2)

    def lines_crlf():
        return count_case(CRLF_TWO, 2)

    def lines_cr():
        return count_case(CR_TWO, 2)

    def lines_to_list_size():
        units = lines_to_list(0, 1, 0)
        units += invoke(0x72, [1], MI[(LIST, b"size")])
        units += move_result(2)
        units += c4(3, 3)
        units = finish_checks(units, [(2, 3)], 0)
        return units, 4, 0, 1, ()

    def lines_to_list_get():
        units = lines_to_list(0, 1, 0)
        units += c4(2, 1)
        units += invoke(0x72, [1, 2], MI[(LIST, b"get")])
        units += move_result_object(3)
        units += const_string(4, S[B])
        units += invoke(0x6E, [3, 4], MI[(STRING, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units, 5, 0, 2, ()

    def lines_list_is_empty():
        units = const_string(0, S[EMPTY])
        units += invoke(0x6E, [0], MI[(STRING, b"lines")])
        units += move_result_object(0)
        units += invoke(0x72, [0], MI[(STREAM, b"toList")])
        units += move_result_object(1)
        units += invoke(0x72, [1], MI[(LIST, b"isEmpty")])
        units += move_result(2)
        units += ret(2)
        return units, 3, 0, 1, ()

    def lines_list_contains_text(needle, expected):
        def fn():
            units = lines_to_list(0, 1, 0)
            units += const_string(2, S[needle])
            units += invoke(0x72, [1, 2], MI[(LIST, b"contains")])
            units += move_result(3)
            units += c4(4, expected)
            units = finish_checks(units, [(3, 4)], 0)
            return units, 5, 0, 2, ()

        return fn

    def lines_list_to_string():
        units = const_string(0, S[CRLF_TWO])
        units += invoke(0x6E, [0], MI[(STRING, b"lines")])
        units += move_result_object(0)
        units += invoke(0x72, [0], MI[(STREAM, b"toList")])
        units += move_result_object(0)
        units += invoke(0x72, [0], MI[(LIST, b"toString")])
        units += move_result_object(1)
        units += const_string(2, S[BRACKET])
        units += invoke(0x6E, [1, 2], MI[(STRING, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units, 3, 0, 2, ()

    def lines_list_oob():
        def body():
            units = const_string(0, S[NO_FINAL])
            units += invoke(0x6E, [0], MI[(STRING, b"lines")])
            units += move_result_object(0)
            units += invoke(0x72, [0], MI[(STREAM, b"toList")])
            units += move_result_object(1)
            units += c4(2, 5)
            units += invoke(0x72, [1, 2], MI[(LIST, b"get")])
            return units, 3

        return catch_ioobe(body, 5, 2)

    def lines_iterator_has_next():
        units = const_string(0, S[X_Y])
        units += invoke(0x6E, [0], MI[(STRING, b"lines")])
        units += move_result_object(0)
        units += invoke(0x72, [0], MI[(STREAM, b"iterator")])
        units += move_result_object(0)
        units += invoke(0x72, [0], MI[(ITERATOR, b"hasNext")])
        units += move_result(1)
        units += ret(1)
        return units, 2, 0, 1, ()

    def lines_iterator_next_text(expected, skip):
        def fn():
            units = const_string(0, S[X_Y])
            units += invoke(0x6E, [0], MI[(STRING, b"lines")])
            units += move_result_object(0)
            units += invoke(0x72, [0], MI[(STREAM, b"iterator")])
            units += move_result_object(0)
            for _ in range(skip):
                units += invoke(0x72, [0], MI[(ITERATOR, b"next")])
                units += move_result_object(1)
            units += invoke(0x72, [0], MI[(ITERATOR, b"next")])
            units += move_result_object(1)
            units += const_string(2, S[expected])
            units += invoke(0x6E, [1, 2], MI[(STRING, b"equals")])
            units += move_result(3)
            units += ret(3)
            return units, 4, 0, 2, ()

        return fn

    def lines_iterator_end():
        units = const_string(0, S[X_Y])
        units += invoke(0x6E, [0], MI[(STRING, b"lines")])
        units += move_result_object(0)
        units += invoke(0x72, [0], MI[(STREAM, b"iterator")])
        units += move_result_object(0)
        units += invoke(0x72, [0], MI[(ITERATOR, b"next")])
        units += move_result_object(1)
        units += invoke(0x72, [0], MI[(ITERATOR, b"next")])
        units += move_result_object(1)
        units += invoke(0x72, [0], MI[(ITERATOR, b"hasNext")])
        units += move_result(1)
        units += c4(0, 0)
        units = finish_checks(units, [(1, 0)], 0)
        return units, 2, 0, 1, ()

    def lines_iterator_remove_refused():
        def body():
            units = const_string(0, S[A])
            units += invoke(0x6E, [0], MI[(STRING, b"lines")])
            units += move_result_object(0)
            units += invoke(0x72, [0], MI[(STREAM, b"iterator")])
            units += move_result_object(0)
            units += invoke(0x72, [0], MI[(ITERATOR, b"remove")])
            return units, 1

        return catch_uoe(body, UOE, 4, 1)

    def lines_for_each():
        units = const_string(0, S[NL3])
        units += invoke(0x6E, [0], MI[(STRING, b"lines")])
        units += move_result_object(0)
        units += new_instance(1, T[COLLECTOR])
        units += invoke(0x70, [1], MI[(COLLECTOR, b"<init>")])
        units += invoke(0x72, [0, 1], MI[(STREAM, b"forEach")])
        units += sget_int(0, F[(COLLECTOR, b"count", I)])
        units += c4(1, 3)
        units = finish_checks(units, [(0, 1)], 2)
        return units, 3, 0, 2, ()

    def lines_for_each_null():
        def body():
            units = const_string(0, S[A])
            units += invoke(0x6E, [0], MI[(STRING, b"lines")])
            units += move_result_object(0)
            units += c4(1, 0)
            units += invoke(0x72, [0, 1], MI[(STREAM, b"forEach")])
            return units, 2

        return catch_npe(body, 4, 2)

    def list_add_refused():
        def body():
            units = const_string(0, S[A])
            units += invoke(0x6E, [0], MI[(STRING, b"lines")])
            units += move_result_object(0)
            units += invoke(0x72, [0], MI[(STREAM, b"toList")])
            units += move_result_object(0)
            units += c4(1, 0)
            units += invoke(0x72, [0, 1], MI[(LIST, b"add")])
            return units, 2

        return catch_uoe(body, UOE, 4, 2)

    def join_iterable_three():
        # "x", "y", "z" literals: X, Y, and a fresh z string is in strings.
        units = const_string(0, S[X])
        units += const_string(1, S[Y])
        units += const_string(2, S[Z_LOWER])
        units += filled_new_array([0, 1, 2], T[STRING_ARRAY])
        units += move_result_object(3)
        units += new_instance(4, T[ARRAY_ITERABLE])
        units += invoke(0x70, [4, 3], MI[(ARRAY_ITERABLE, b"<init>")])
        units += const_string(1, S[DASH])
        units += invoke(0x71, [1, 4], MI[(STRING, b"join")])
        units += move_result_object(5)
        units += const_string(0, S[X_Y_Z])
        units += invoke(0x6E, [5, 0], MI[(STRING, b"equals")])
        units += move_result(1)
        units += ret(1)
        return units, 6, 0, 2, ()

    def join_iterable_empty():
        units = const_string(0, S[DASH])
        units += c4(1, 0)
        units += new_array(2, 1, T[STRING_ARRAY])
        units += new_instance(3, T[ARRAY_ITERABLE])
        units += invoke(0x70, [3, 2], MI[(ARRAY_ITERABLE, b"<init>")])
        units += invoke(0x71, [0, 3], MI[(STRING, b"join")])
        units += move_result_object(4)
        units += const_string(1, S[EMPTY])
        units += invoke(0x6E, [4, 1], MI[(STRING, b"equals")])
        units += move_result(0)
        units += ret(0)
        return units, 5, 0, 2, ()

    def join_iterable_null_elem():
        units = const_string(0, S[A])
        units += c4(1, 0)
        units += const_string(2, S[B])
        units += filled_new_array([0, 1, 2], T[STRING_ARRAY])
        units += move_result_object(3)
        units += new_instance(4, T[ARRAY_ITERABLE])
        units += invoke(0x70, [4, 3], MI[(ARRAY_ITERABLE, b"<init>")])
        units += const_string(1, S[DASH])
        units += invoke(0x71, [1, 4], MI[(STRING, b"join")])
        units += move_result_object(5)
        units += const_string(0, S[A_NULL_B])
        units += invoke(0x6E, [5, 0], MI[(STRING, b"equals")])
        units += move_result(1)
        units += ret(1)
        return units, 6, 0, 2, ()

    def join_iterable_null_delim():
        def body():
            units = const_string(0, S[A])
            units += filled_new_array([0], T[STRING_ARRAY])
            units += move_result_object(1)
            units += new_instance(2, T[ARRAY_ITERABLE])
            units += invoke(0x70, [2, 1], MI[(ARRAY_ITERABLE, b"<init>")])
            units += c4(0, 0)
            units += invoke(0x71, [0, 2], MI[(STRING, b"join")])
            return units, 3

        return catch_npe(body, 5, 2)

    def join_iterable_null_elements():
        def body():
            units = const_string(0, S[DASH])
            units += c4(1, 0)
            units += invoke(0x71, [0, 1], MI[(STRING, b"join")])
            return units, 2

        return catch_npe(body, 4, 2)

    def join_iterable_repeated():
        units = const_string(0, S[P])
        units += filled_new_array([0], T[STRING_ARRAY])
        units += move_result_object(1)
        units += new_instance(2, T[ARRAY_ITERABLE])
        units += invoke(0x70, [2, 1], MI[(ARRAY_ITERABLE, b"<init>")])
        units += const_string(1, S[DASH])
        units += invoke(0x71, [1, 2], MI[(STRING, b"join")])
        units += move_result_object(3)
        units += const_string(4, S[P])
        units += invoke(0x6E, [3, 4], MI[(STRING, b"equals")])
        units += move_result(5)
        units += invoke(0x71, [1, 2], MI[(STRING, b"join")])
        units += move_result_object(3)
        units += invoke(0x6E, [3, 4], MI[(STRING, b"equals")])
        units += move_result(6)
        units += c4(0, 1)
        units = finish_checks(units, [(5, 0), (6, 0)], 1)
        return units, 7, 0, 2, ()

    reg(FLOW, b"linesCount", lines_count)
    reg(FLOW, b"linesEmptyCount", lines_empty_count)
    reg(FLOW, b"linesTrailingEmpty", lines_trailing_empty)
    reg(FLOW, b"linesNoFinalNewline", lines_no_final)
    reg(FLOW, b"linesCrlf", lines_crlf)
    reg(FLOW, b"linesCr", lines_cr)
    reg(FLOW, b"linesToListSize", lines_to_list_size)
    reg(FLOW, b"linesToListGet", lines_to_list_get)
    reg(FLOW, b"linesListIsEmpty", lines_list_is_empty)
    reg(FLOW, b"linesListContains", lines_list_contains_text(B, 1))
    reg(FLOW, b"linesListMissing", lines_list_contains_text(b"z", 0))
    reg(FLOW, b"linesListToString", lines_list_to_string)
    reg(FLOW, b"linesListGetOutOfBounds", lines_list_oob)
    reg(FLOW, b"linesIteratorHasNext", lines_iterator_has_next)
    reg(FLOW, b"linesIteratorNext", lines_iterator_next_text(X, 0))
    reg(FLOW, b"linesIteratorSecond", lines_iterator_next_text(Y, 1))
    reg(FLOW, b"linesIteratorEnd", lines_iterator_end)
    reg(FLOW, b"linesIteratorRemoveRefused", lines_iterator_remove_refused)
    reg(FLOW, b"linesForEach", lines_for_each)
    reg(FLOW, b"linesForEachNull", lines_for_each_null)
    reg(FLOW, b"listAddRefused", list_add_refused)
    reg(FLOW, b"joinIterableBasic", join_iterable_three)
    reg(FLOW, b"joinIterableEmpty", join_iterable_empty)
    reg(FLOW, b"joinIterableNullElem", join_iterable_null_elem)
    reg(FLOW, b"joinIterableNullDelim", join_iterable_null_delim)
    reg(FLOW, b"joinIterableNullElements", join_iterable_null_elements)
    reg(FLOW, b"joinIterableRepeated", join_iterable_repeated)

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
            if cls == COLLECTOR and fname == b"count":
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
        print(f"dex {len(data)} {digest}")
        return 0
    if len(data) != EXPECTED_SIZE or digest != EXPECTED_SHA256:
        print(
            f"FAIL: classes_strlines.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, 27 cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
