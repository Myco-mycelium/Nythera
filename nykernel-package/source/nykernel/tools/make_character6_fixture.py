#!/usr/bin/env python3
"""Build `userprog/classes_character6.dex`.

Proves Character code-point construction and CharSequence helpers over 60
cases: isBmpCodePoint, highSurrogate, lowSurrogate, both toChars overloads,
and codePointAt/codePointBefore/codePointCount/offsetByCodePoints on
String and StringBuilder CharSequence objects, including typed refusals.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_character6.dex"

EXPECTED_SHA256 = "d8bbf74c57f6dc06ac8f994229fce57dda7adc8ebac39ad8fc955b92df0a9788"
EXPECTED_SIZE = 6492

OBJECT = b"Ljava/lang/Object;"
CHARACTER = b"Ljava/lang/Character;"
CHARSEQ = b"Ljava/lang/CharSequence;"
STRING = b"Ljava/lang/String;"
STRINGBUILDER = b"Ljava/lang/StringBuilder;"
CHAR_ARRAY = b"[C"
FLOW = b"Lnyrqis/apk/Char6Flow;"
NPE = b"Ljava/lang/NullPointerException;"
IAE = b"Ljava/lang/IllegalArgumentException;"
IOOBE = b"Ljava/lang/IndexOutOfBoundsException;"
AIOOBE = b"Ljava/lang/ArrayIndexOutOfBoundsException;"
SOURCE = b"Char6Flow.java"

I = b"I"
C = b"C"
V = b"V"
Z = b"Z"
ASCII = b"abc"
EMPTY = b""

BMP_I = (Z, (I,))
CHAR_I = (C, (I,))
INT_I = (I, (I,))
CHARS_I = (CHAR_ARRAY, (I,))
TOCHARS_DST = (I, (I, CHAR_ARRAY, I))
SEQ_I = (I, (CHARSEQ, I))
SEQ_II = (I, (CHARSEQ, I, I))
INIT_VOID = (V, ())
INIT_CHARS = (V, (CHAR_ARRAY,))
INIT_STRING = (V, (STRING,))
FLOW_I = (I, ())

CASES = [
    (b"bmpAscii", 1),
    (b"bmpMax", 1),
    (b"bmpSupplementary", 0),
    (b"bmpDeseret", 0),
    (b"bmpNegative", 0),
    (b"bmpAbove", 0),
    (b"highMin", 0xD800),
    (b"highDeseret", 0xD801),
    (b"highMax", 0xDBFF),
    (b"lowMin", 0xDC00),
    (b"lowStep", 0xDC01),
    (b"lowMax", 0xDFFF),
    (b"toCharsBmpLength", 1),
    (b"toCharsBmpValue", 0x41),
    (b"toCharsSuppLength", 2),
    (b"toCharsSuppHigh", 0xD83D),
    (b"toCharsSuppLow", 0xDE00),
    (b"toCharsInvalidCatch", 42),
    (b"toCharsNegativeCatch", 42),
    (b"toCharsDstBmpCount", 1),
    (b"toCharsDstBmpValue", 0x41),
    (b"toCharsDstSuppCount", 2),
    (b"toCharsDstSuppHigh", 0xD83D),
    (b"toCharsDstSuppLow", 0xDE00),
    (b"toCharsDstNullCatch", 42),
    (b"toCharsDstBoundsCatch", 42),
    (b"toCharsDstNegativeCatch", 42),
    (b"toCharsDstInvalidCatch", 42),
    (b"cpAtAscii", 98),
    (b"cpAtSurrogate", 0x1F600),
    (b"cpAtLowSurrogate", 0xDE00),
    (b"cpAtLast", 66),
    (b"cpAtNullCatch", 42),
    (b"cpAtBadCatch", 42),
    (b"cpAtNegCatch", 42),
    (b"cpAtBuilder", 98),
    (b"cpBeforeAscii", 98),
    (b"cpBeforeSurrogate", 0x1F600),
    (b"cpBeforeStartCatch", 42),
    (b"cpBeforeNullCatch", 42),
    (b"cpBeforePastCatch", 42),
    (b"cpCountAscii", 3),
    (b"cpCountSurrogate", 3),
    (b"cpCountEmpty", 0),
    (b"cpCountRangeSurrogate", 1),
    (b"cpCountBadRouteCatch", 42),
    (b"cpCountNegCatch", 42),
    (b"cpCountPastCatch", 42),
    (b"cpCountNullCatch", 42),
    (b"cpCountBuilder", 3),
    (b"cpOffsetAscii", 2),
    (b"cpOffsetSurrogate", 3),
    (b"cpOffsetNegative", 1),
    (b"cpOffsetZero", 2),
    (b"cpOffsetPastCatch", 42),
    (b"cpOffsetNegCatch", 42),
    (b"cpOffsetIndexCatch", 42),
    (b"cpOffsetNullCatch", 42),
    (b"cpOffsetIndexPastCatch", 42),
    (b"cpOffsetBuilder", 2),
]
CASE_NAMES = [case[0] for case in CASES]
METHOD_NAMES = sorted(
    {
        b"<init>",
        b"isBmpCodePoint",
        b"highSurrogate",
        b"lowSurrogate",
        b"toChars",
        b"codePointAt",
        b"codePointBefore",
        b"codePointCount",
        b"offsetByCodePoints",
    }
)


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


def aget_char(dst, array_reg, index_reg):
    return [0x49 | (dst << 8), array_reg | (index_reg << 8)]


def aput_char(value_reg, array_reg, index_reg):
    return [0x50 | (value_reg << 8), array_reg | (index_reg << 8)]


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_result_object(reg):
    return [0x0C | (reg << 8)]


def move_exception(reg):
    return [0x0D | (reg << 8)]


def ret(reg):
    return [0x0F | (reg << 8)]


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


def code_item(units, regs, ins, outs, tries=()):
    item = bytearray(struct.pack("<HHHHII", regs, ins, outs, len(tries), 0, len(units)))
    for unit in units:
        item += struct.pack("<H", unit)
    if tries:
        item += b"\x00" * ((-len(item)) % 4)
        offsets = []
        handlers_blob = bytearray()
        for _start, _count, catches, catch_all in tries:
            offsets.append(len(handlers_blob))
            size = len(catches) if catch_all is None else -len(catches)
            handlers_blob += sleb(size)
            for type_idx, addr in catches:
                handlers_blob += uleb(type_idx) + uleb(addr)
            if catch_all is not None:
                handlers_blob += uleb(catch_all)
        prefix = uleb(len(tries))
        for (start, count, _catches, _catch_all), offset in zip(tries, offsets):
            item += struct.pack("<IHH", start, count, len(prefix) + offset)
        item += prefix + handlers_blob
    return bytes(item)


def shorty_char(desc):
    if desc in (Z, C, I, b"B", b"S", b"J", b"F", b"D", V):
        return desc
    if desc.startswith(b"L") or desc.startswith(b"["):
        return b"L"
    return desc[0:1]


def build_dex() -> bytes:
    descriptors = [
        OBJECT,
        CHARACTER,
        CHARSEQ,
        STRING,
        STRINGBUILDER,
        CHAR_ARRAY,
        FLOW,
        NPE,
        IAE,
        IOOBE,
        AIOOBE,
        I,
        C,
        V,
        Z,
    ]
    protos = [
        BMP_I,
        CHAR_I,
        INT_I,
        CHARS_I,
        TOCHARS_DST,
        SEQ_I,
        SEQ_II,
        INIT_VOID,
        INIT_CHARS,
        INIT_STRING,
        FLOW_I,
    ]

    strings = list(descriptors) + [SOURCE] + METHOD_NAMES + CASE_NAMES + [ASCII, EMPTY]
    for proto in protos:
        strings.append(proto[0])
        strings += list(proto[1])
        strings.append(shorty_char(proto[0]) + b"".join(shorty_char(p) for p in proto[1]))
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)

    descriptors = sorted(descriptors, key=lambda d: S[d])
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = list(dict.fromkeys(protos))
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", INIT_VOID),
        (FLOW, b"<init>", INIT_VOID),
        (CHARACTER, b"isBmpCodePoint", BMP_I),
        (CHARACTER, b"highSurrogate", CHAR_I),
        (CHARACTER, b"lowSurrogate", CHAR_I),
        (CHARACTER, b"toChars", CHARS_I),
        (CHARACTER, b"toChars", TOCHARS_DST),
        (CHARACTER, b"codePointAt", SEQ_I),
        (CHARACTER, b"codePointBefore", SEQ_I),
        (CHARACTER, b"codePointCount", SEQ_II),
        (CHARACTER, b"offsetByCodePoints", SEQ_II),
        (STRING, b"<init>", INIT_CHARS),
        (STRINGBUILDER, b"<init>", INIT_STRING),
    ]
    method_defs += [(FLOW, name, FLOW_I) for name in CASE_NAMES]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    S_BMP = (CHARACTER, b"isBmpCodePoint", BMP_I)
    S_HIGH = (CHARACTER, b"highSurrogate", CHAR_I)
    S_LOW = (CHARACTER, b"lowSurrogate", CHAR_I)
    S_TOCHARS = (CHARACTER, b"toChars", CHARS_I)
    S_TOCHARS_DST = (CHARACTER, b"toChars", TOCHARS_DST)
    S_CP_AT = (CHARACTER, b"codePointAt", SEQ_I)
    S_CP_BEFORE = (CHARACTER, b"codePointBefore", SEQ_I)
    S_CP_COUNT = (CHARACTER, b"codePointCount", SEQ_II)
    S_CP_OFFSET = (CHARACTER, b"offsetByCodePoints", SEQ_II)
    S_INIT_STRING_CA = (STRING, b"<init>", INIT_CHARS)
    S_INIT_BUILDER_STR = (STRINGBUILDER, b"<init>", INIT_STRING)

    def init_method():
        units = invoke(0x70, [0], M[(OBJECT, b"<init>", INIT_VOID)]) + return_void()
        return units, 1, 1, 1, ()

    def ret_call(method, value):
        units = c32(0, value)
        units += invoke(0x71, [0], M[method])
        units += move_result(1) + ret(1)
        return units, 2, 0, 1, ()

    def surrogate_string(units):
        units += c4(2, 4)
        units += new_array(0, 2, T[CHAR_ARRAY])
        for position, unit in enumerate([65, 0xD83D, 0xDE00, 66]):
            units += c4(2, position)
            units += c32(3, unit)
            units += aput_char(3, 0, 2)
        units += new_instance(1, T[STRING])
        units += invoke(0x70, [1, 0], M[S_INIT_STRING_CA])
        return units

    def builder_string(units):
        units += const_string(0, S[ASCII])
        units += new_instance(1, T[STRINGBUILDER])
        units += invoke(0x70, [1, 0], M[S_INIT_BUILDER_STR])
        return units

    def seq_call(method, source, args, builder=False, surrogate=False, catch=None):
        units = []
        if builder:
            units = builder_string(units)
            seq_reg = 1
            arg_start = 2
        elif surrogate:
            units = surrogate_string(units)
            seq_reg = 1
            arg_start = 2
        elif source is not None:
            units += const_string(0, S[source])
            seq_reg = 0
            arg_start = 1
        else:
            units += c4(0, 0)
            seq_reg = 0
            arg_start = 1
        next_reg = arg_start
        for value in args:
            units += c32(next_reg, value)
            next_reg += 1
        units += invoke(0x71, [seq_reg] + list(range(arg_start, next_reg)), M[method])
        if catch is None:
            units += move_result(next_reg) + ret(next_reg)
            return units, next_reg + 1, 0, next_reg, ()
        handler = len(units)
        units += move_exception(next_reg)
        units += c32(next_reg, 42)
        units += ret(next_reg)
        tries = [(0, handler, [(T[catch], handler)], None)]
        return units, next_reg + 1, 0, next_reg, tries

    def to_chars_array(cp, index=None):
        units = c32(0, cp)
        units += invoke(0x71, [0], M[S_TOCHARS])
        units += move_result_object(1)
        if index is None:
            units += array_length(0, 1)
            units += ret(0)
            return units, 2, 0, 1, ()
        units += c4(0, index)
        units += aget_char(2, 1, 0)
        units += ret(2)
        return units, 3, 0, 1, ()

    def to_chars_dst(cp, length, dst_index, value_index=None):
        units = c4(0, length)
        units += new_array(1, 0, T[CHAR_ARRAY])
        units += c32(2, cp)
        units += c4(3, dst_index)
        units += invoke(0x71, [2, 1, 3], M[S_TOCHARS_DST])
        units += move_result(0)
        if value_index is None:
            units += ret(0)
            return units, 4, 0, 3, ()
        units += c4(2, value_index)
        units += aget_char(3, 1, 2)
        units += ret(3)
        return units, 4, 0, 3, ()

    def to_chars_dst_catch(cp, length, dst_index, catch):
        units = []
        if length is None:
            units += c4(1, 0)
        else:
            units += c4(0, length)
            units += new_array(1, 0, T[CHAR_ARRAY])
        units += c32(2, cp)
        units += c4(3, dst_index)
        units += invoke(0x71, [2, 1, 3], M[S_TOCHARS_DST])
        handler = len(units)
        units += move_exception(0)
        units += c32(0, 42)
        units += ret(0)
        tries = [(0, handler, [(T[catch], handler)], None)]
        return units, 4, 0, 3, tries

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"bmpAscii"): lambda: ret_call(S_BMP, 0x41),
        (FLOW, b"bmpMax"): lambda: ret_call(S_BMP, 0xFFFF),
        (FLOW, b"bmpSupplementary"): lambda: ret_call(S_BMP, 0x10000),
        (FLOW, b"bmpDeseret"): lambda: ret_call(S_BMP, 0x10400),
        (FLOW, b"bmpNegative"): lambda: ret_call(S_BMP, -1),
        (FLOW, b"bmpAbove"): lambda: ret_call(S_BMP, 0x110000),
        (FLOW, b"highMin"): lambda: ret_call(S_HIGH, 0x10000),
        (FLOW, b"highDeseret"): lambda: ret_call(S_HIGH, 0x10400),
        (FLOW, b"highMax"): lambda: ret_call(S_HIGH, 0x10FFFF),
        (FLOW, b"lowMin"): lambda: ret_call(S_LOW, 0x10000),
        (FLOW, b"lowStep"): lambda: ret_call(S_LOW, 0x10001),
        (FLOW, b"lowMax"): lambda: ret_call(S_LOW, 0x10FFFF),
        (FLOW, b"toCharsBmpLength"): lambda: to_chars_array(0x41),
        (FLOW, b"toCharsBmpValue"): lambda: to_chars_array(0x41, 0),
        (FLOW, b"toCharsSuppLength"): lambda: to_chars_array(0x1F600),
        (FLOW, b"toCharsSuppHigh"): lambda: to_chars_array(0x1F600, 0),
        (FLOW, b"toCharsSuppLow"): lambda: to_chars_array(0x1F600, 1),
    }

    # toChars(int) refusal cases call the one-argument overload.
    def to_chars_invalid(catch_cp):
        units = c32(0, catch_cp)
        units += invoke(0x71, [0], M[S_TOCHARS])
        handler = len(units)
        units += move_exception(1)
        units += c32(1, 42)
        units += ret(1)
        tries = [(0, handler, [(T[IAE], handler)], None)]
        return units, 2, 0, 1, tries

    builders[(FLOW, b"toCharsInvalidCatch")] = lambda: to_chars_invalid(0x110000)
    builders[(FLOW, b"toCharsNegativeCatch")] = lambda: to_chars_invalid(-1)
    builders.update(
        {
            (FLOW, b"toCharsDstBmpCount"): lambda: to_chars_dst(0x41, 2, 0),
            (FLOW, b"toCharsDstBmpValue"): lambda: to_chars_dst(0x41, 2, 0, 0),
            (FLOW, b"toCharsDstSuppCount"): lambda: to_chars_dst(0x1F600, 4, 1),
            (FLOW, b"toCharsDstSuppHigh"): lambda: to_chars_dst(0x1F600, 4, 1, 1),
            (FLOW, b"toCharsDstSuppLow"): lambda: to_chars_dst(0x1F600, 4, 1, 2),
            (FLOW, b"toCharsDstNullCatch"): lambda: to_chars_dst_catch(
                0x41, None, 0, NPE
            ),
            (FLOW, b"toCharsDstBoundsCatch"): lambda: to_chars_dst_catch(
                0x1F600, 1, 0, AIOOBE
            ),
            (FLOW, b"toCharsDstNegativeCatch"): lambda: to_chars_dst_catch(
                0x41, 2, -1, AIOOBE
            ),
            (FLOW, b"toCharsDstInvalidCatch"): lambda: to_chars_dst_catch(
                0x110000, 2, 0, IAE
            ),
        }
    )
    seq_cases = {
        b"cpAtAscii": (S_CP_AT, ASCII, [1], {}),
        b"cpAtSurrogate": (S_CP_AT, None, [1], {"surrogate": True}),
        b"cpAtLowSurrogate": (S_CP_AT, None, [2], {"surrogate": True}),
        b"cpAtLast": (S_CP_AT, None, [3], {"surrogate": True}),
        b"cpAtNullCatch": (S_CP_AT, None, [0], {"catch": NPE}),
        b"cpAtBadCatch": (S_CP_AT, ASCII, [3], {"catch": IOOBE}),
        b"cpAtNegCatch": (S_CP_AT, ASCII, [-1], {"catch": IOOBE}),
        b"cpAtBuilder": (S_CP_AT, None, [1], {"builder": True}),
        b"cpBeforeAscii": (S_CP_BEFORE, ASCII, [2], {}),
        b"cpBeforeSurrogate": (S_CP_BEFORE, None, [3], {"surrogate": True}),
        b"cpBeforeStartCatch": (S_CP_BEFORE, ASCII, [0], {"catch": IOOBE}),
        b"cpBeforeNullCatch": (S_CP_BEFORE, None, [0], {"catch": NPE}),
        b"cpBeforePastCatch": (S_CP_BEFORE, ASCII, [4], {"catch": IOOBE}),
        b"cpCountAscii": (S_CP_COUNT, ASCII, [0, 3], {}),
        b"cpCountSurrogate": (S_CP_COUNT, None, [0, 4], {"surrogate": True}),
        b"cpCountEmpty": (S_CP_COUNT, EMPTY, [0, 0], {}),
        b"cpCountRangeSurrogate": (S_CP_COUNT, None, [1, 3], {"surrogate": True}),
        b"cpCountBadRouteCatch": (S_CP_COUNT, ASCII, [2, 1], {"catch": IOOBE}),
        b"cpCountNegCatch": (S_CP_COUNT, ASCII, [-1, 2], {"catch": IOOBE}),
        b"cpCountPastCatch": (S_CP_COUNT, ASCII, [0, 4], {"catch": IOOBE}),
        b"cpCountNullCatch": (S_CP_COUNT, None, [0, 0], {"catch": NPE}),
        b"cpCountBuilder": (S_CP_COUNT, None, [0, 3], {"builder": True}),
        b"cpOffsetAscii": (S_CP_OFFSET, ASCII, [0, 2], {}),
        b"cpOffsetSurrogate": (S_CP_OFFSET, None, [1, 1], {"surrogate": True}),
        b"cpOffsetNegative": (S_CP_OFFSET, None, [3, -1], {"surrogate": True}),
        b"cpOffsetZero": (S_CP_OFFSET, ASCII, [2, 0], {}),
        b"cpOffsetPastCatch": (S_CP_OFFSET, ASCII, [0, 9], {"catch": IOOBE}),
        b"cpOffsetNegCatch": (S_CP_OFFSET, ASCII, [3, -9], {"catch": IOOBE}),
        b"cpOffsetIndexCatch": (S_CP_OFFSET, ASCII, [-1, 0], {"catch": IOOBE}),
        b"cpOffsetNullCatch": (S_CP_OFFSET, None, [0, 1], {"catch": NPE}),
        b"cpOffsetIndexPastCatch": (S_CP_OFFSET, ASCII, [4, 0], {"catch": IOOBE}),
        b"cpOffsetBuilder": (S_CP_OFFSET, None, [0, 2], {"builder": True}),
    }
    for name, (method, source, args, options) in seq_cases.items():
        builders[(FLOW, name)] = lambda m=method, s=source, a=args, o=options: seq_call(
            m, s, a, **o
        )

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    method_ids_off = proto_ids_off + 12 * len(protos)
    method_count = len(method_defs)
    class_defs_off = method_ids_off + 8 * method_count
    data_off = class_defs_off + 32

    type_list_offsets = {}
    type_list_blob = bytearray()
    for return_desc, params in protos:
        if not params:
            continue
        type_list_offsets[(return_desc, params)] = data_off + len(type_list_blob)
        type_list_blob += struct.pack("<I", len(params))
        for param in params:
            type_list_blob += struct.pack("<H", T[param])
        type_list_blob += b"\x00" * ((-len(type_list_blob)) % 4)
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
        if (cls, name) not in builders:
            continue
        units, regs, ins, outs, tries = builders[(cls, name)]()
        item = code_item(units, regs, ins, outs, tries)
        code_items[method_idx] = item
        code_offsets[method_idx] = cursor
        cursor += dexfix.align4(len(item))

    direct = []
    virtual = []
    for method_idx, (mcls, name, _proto) in enumerate(method_defs):
        if mcls != FLOW:
            continue
        if name == b"<init>":
            direct.append(method_idx)
        else:
            virtual.append(method_idx)
    data = bytearray([0, 0, len(direct), len(virtual)])
    for members in (direct, virtual):
        previous = 0
        for method_idx in members:
            flags = 0x0009 if method_defs[method_idx][1] != b"<init>" else 0x0001
            data += uleb(method_idx - previous) + uleb(flags) + uleb(code_offsets[method_idx])
            previous = method_idx
    class_data = bytes(data)
    class_data_offset = cursor
    cursor += dexfix.align4(len(data))

    map_off = dexfix.align4(cursor)
    map_items = [
        (0x0000, 1, 0),
        (0x0001, len(strings), string_ids_off),
        (0x0002, len(TYPES), type_ids_off),
        (0x0003, len(protos), proto_ids_off),
        (0x0005, method_count, method_ids_off),
        (0x0006, 1, class_defs_off),
        (0x1001, 1, data_off),
        (0x2002, len(strings), string_data_off),
        (0x2001, len(code_items), code_offsets[min(code_offsets)]),
        (0x2000, 1, class_data_offset),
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
    struct.pack_into("<I", header, 88, method_count)
    struct.pack_into("<I", header, 92, method_ids_off)
    struct.pack_into("<I", header, 96, 1)
    struct.pack_into("<I", header, 100, class_defs_off)
    struct.pack_into("<I", header, 104, file_size - data_off)
    struct.pack_into("<I", header, 108, data_off)

    string_ids = b"".join(struct.pack("<I", string_offsets[i]) for i in order)

    protos_blob = b""
    for return_desc, params in protos:
        shorty = shorty_char(return_desc) + b"".join(shorty_char(p) for p in params)
        parameters_off = type_list_offsets.get((return_desc, params), 0)
        protos_blob += struct.pack("<III", S[shorty], T[return_desc], parameters_off)
    methods_blob = b""
    for cls, name, proto in method_defs:
        methods_blob += struct.pack("<HHI", T[cls], proto_index[proto], S[name])

    class_defs_blob = struct.pack(
        "<8I", T[FLOW], 0x1, T[OBJECT], 0, S[SOURCE], 0, class_data_offset, 0
    )

    body = bytearray()
    body += header + string_ids
    body += b"".join(struct.pack("<I", idx) for idx in TYPES)
    body += protos_blob + methods_blob + class_defs_blob
    assert len(body) == data_off
    body += type_list_blob
    assert len(body) == string_data_off
    body += strings_blob
    body += b"\x00" * (code_base - len(body))
    for method_idx in sorted(code_items):
        assert len(body) == code_offsets[method_idx]
        body += code_items[method_idx]
        body += b"\x00" * (dexfix.align4(len(body)) - len(body))
    assert len(body) == class_data_offset
    body += class_data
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
        print(f"dex {len(data)} {digest} cases {len(CASE_NAMES)}")
        return 0
    if len(data) != EXPECTED_SIZE or digest != EXPECTED_SHA256:
        print(
            f"FAIL: classes_character6.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, {len(CASE_NAMES)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
