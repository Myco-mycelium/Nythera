#!/usr/bin/env python3
"""Build `userprog/classes_builder8.dex`.

Proves StringBuilder character-array copy, length control, capacity no-ops and
Unicode code point methods:

    Lnyrqis/apk/Builder8Flow;
        getCharsBasic()I            getChars copies "bcd" into dst[1..4] -> 1
        getCharsBounds()I           getChars(3,1,..) throws SIOOBE -> 1
        getCharsNull()I             getChars(0,1,null,0) throws NPE -> 1
        getCharsDstBounds()I        dst too short throws IOOBE -> 1
        setLengthShrink()I          setLength(3) on "abcdef" equals "abc" -> 1
        setLengthGrow()I            setLength(4) on "ab" pads NUL units -> 1
        setLengthNegative()I        setLength(-1) throws SIOOBE -> 1
        ensureCapacityNoop()I       ensureCapacity(128) and (-1) keep text -> 1
        trimToSizeNoop()I           trimToSize keeps text -> 1
        appendCodePointBmp()I       appendCodePoint('A') equals "XA" -> 1
        appendCodePointPair()I      appendCodePoint(U+1F600) adds surrogate pair -> 1
        appendCodePointBad()I       appendCodePoint(-1) throws IAE -> 1
        codePointAtPair()I          codePointAt(1) == U+1F600 -> 1
        codePointBeforePair()I      codePointBefore(3) pair, (2) high surrogate -> 1
        codePointCountRange()I      codePointCount counts surrogate pair as one -> 1
        offsetByCodePointsFwd()I    forward offsets step over surrogate pair -> 1
        offsetByCodePointsBack()I   backward offsets step over surrogate pair -> 1
        offsetByCodePointsBounds()I offset before index 0 throws IOOBE -> 1
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_builder8.dex"

EXPECTED_SHA256 = "75bba97931eaceb1bad14aab991faab2d1939960e69314372c041ec89288b953"
EXPECTED_SIZE = 3428

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
BUILDER = b"Ljava/lang/StringBuilder;"
CHAR_ARRAY = b"[C"
SIOOBE = b"Ljava/lang/StringIndexOutOfBoundsException;"
IOOBE = b"Ljava/lang/IndexOutOfBoundsException;"
NPE = b"Ljava/lang/NullPointerException;"
IAE = b"Ljava/lang/IllegalArgumentException;"
FLOW = b"Lnyrqis/apk/Builder8Flow;"
SOURCE = b"Builder8Flow.java"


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


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx & 0xFFFF]


def aget_char(dst, array_reg, index_reg):
    return [0x49 | (dst << 8), array_reg | (index_reg << 8)]


def instance_of(dst, src, type_idx):
    return [0x20 | (dst << 8) | (src << 12), type_idx & 0xFFFF]


def move_exception(reg):
    return [0x0D | (reg << 8)]


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_result_object(reg):
    return [0x0C | (reg << 8)]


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


def build_dex() -> bytes:
    strings = [
        OBJECT,
        STRING,
        BUILDER,
        CHAR_ARRAY,
        SIOOBE,
        IOOBE,
        NPE,
        IAE,
        FLOW,
        SOURCE,
        b"<init>",
        b"getChars",
        b"setLength",
        b"ensureCapacity",
        b"trimToSize",
        b"appendCodePoint",
        b"codePointAt",
        b"codePointBefore",
        b"codePointCount",
        b"offsetByCodePoints",
        b"toString",
        b"length",
        b"charAt",
        b"equals",
        b"getCharsBasic",
        b"getCharsBounds",
        b"getCharsNull",
        b"getCharsDstBounds",
        b"setLengthShrink",
        b"setLengthGrow",
        b"setLengthNegative",
        b"ensureCapacityNoop",
        b"trimToSizeNoop",
        b"appendCodePointBmp",
        b"appendCodePointPair",
        b"appendCodePointBad",
        b"codePointAtPair",
        b"codePointBeforePair",
        b"codePointCountRange",
        b"offsetByCodePointsFwd",
        b"offsetByCodePointsBack",
        b"offsetByCodePointsBounds",
        b"abcdef",
        b"ab",
        b"abc",
        b"X",
        b"XA",
        b"I",
        b"V",
        b"Z",
        b"L",
        b"VL",
        b"VI",
        b"LI",
        b"II",
        b"III",
        b"ZL",
        b"VIILI",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            STRING,
            BUILDER,
            CHAR_ARRAY,
            SIOOBE,
            IOOBE,
            NPE,
            IAE,
            FLOW,
            b"I",
            b"V",
            b"Z",
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"V", ()),
        (b"V", (STRING,)),
        (b"I", ()),
        (b"Z", (OBJECT,)),
        (b"V", (b"I",)),
        (b"V", (b"I", b"I", CHAR_ARRAY, b"I")),
        (BUILDER, (b"I",)),
        (b"I", (b"I",)),
        (b"I", (b"I", b"I")),
        (STRING, ()),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    flow_methods = [
        b"getCharsBasic",
        b"getCharsBounds",
        b"getCharsNull",
        b"getCharsDstBounds",
        b"setLengthShrink",
        b"setLengthGrow",
        b"setLengthNegative",
        b"ensureCapacityNoop",
        b"trimToSizeNoop",
        b"appendCodePointBmp",
        b"appendCodePointPair",
        b"appendCodePointBad",
        b"codePointAtPair",
        b"codePointBeforePair",
        b"codePointCountRange",
        b"offsetByCodePointsFwd",
        b"offsetByCodePointsBack",
        b"offsetByCodePointsBounds",
    ]
    init_void = (b"V", ())
    init_string = (b"V", (STRING,))
    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (BUILDER, b"<init>", init_string),
        (BUILDER, b"getChars", (b"V", (b"I", b"I", CHAR_ARRAY, b"I"))),
        (BUILDER, b"setLength", (b"V", (b"I",))),
        (BUILDER, b"ensureCapacity", (b"V", (b"I",))),
        (BUILDER, b"trimToSize", (b"V", ())),
        (BUILDER, b"appendCodePoint", (BUILDER, (b"I",))),
        (BUILDER, b"codePointAt", (b"I", (b"I",))),
        (BUILDER, b"codePointBefore", (b"I", (b"I",))),
        (BUILDER, b"codePointCount", (b"I", (b"I", b"I"))),
        (BUILDER, b"offsetByCodePoints", (b"I", (b"I", b"I"))),
        (BUILDER, b"toString", (STRING, ())),
        (BUILDER, b"length", (b"I", ())),
        (BUILDER, b"charAt", (b"I", (b"I",))),
        (STRING, b"equals", (b"Z", (OBJECT,))),
    ]
    method_defs += [(FLOW, name, (b"I", ())) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    B_INIT_S = (BUILDER, b"<init>", init_string)
    B_GETCHARS = (BUILDER, b"getChars", (b"V", (b"I", b"I", CHAR_ARRAY, b"I")))
    B_SETLEN = (BUILDER, b"setLength", (b"V", (b"I",)))
    B_ENSURE = (BUILDER, b"ensureCapacity", (b"V", (b"I",)))
    B_TRIM = (BUILDER, b"trimToSize", (b"V", ()))
    B_APPCP = (BUILDER, b"appendCodePoint", (BUILDER, (b"I",)))
    B_CPAT = (BUILDER, b"codePointAt", (b"I", (b"I",)))
    B_CPBEFORE = (BUILDER, b"codePointBefore", (b"I", (b"I",)))
    B_CPCOUNT = (BUILDER, b"codePointCount", (b"I", (b"I", b"I")))
    B_OFFSET = (BUILDER, b"offsetByCodePoints", (b"I", (b"I", b"I")))
    B_TOSTR = (BUILDER, b"toString", (STRING, ()))
    B_LENGTH = (BUILDER, b"length", (b"I", ()))
    B_CHARAT = (BUILDER, b"charAt", (b"I", (b"I",)))
    S_EQUALS = (STRING, b"equals", (b"Z", (OBJECT,)))

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def new_builder_string(builder_reg, string_reg, text):
        return (
            const_string(string_reg, S[text])
            + new_instance(builder_reg, T[BUILDER])
            + invoke(0x70, [builder_reg, string_reg], M[B_INIT_S])
        )

    def units_get_chars_basic():
        units = new_builder_string(1, 0, b"abcdef")
        units += c4(2, 5) + new_array(3, 2, T[CHAR_ARRAY])
        units += c4(4, 1) + c4(5, 4) + c4(6, 1)
        units += invoke(0x6E, [1, 4, 5, 3, 6], M[B_GETCHARS])
        units += c4(7, 1) + aget_char(8, 3, 7)
        units += c4(7, 2) + aget_char(9, 3, 7)
        units += c4(7, 3) + aget_char(10, 3, 7)
        units += c4(7, 0) + aget_char(11, 3, 7)
        units += c4(7, 4) + aget_char(12, 3, 7)
        units += c16(4, 98) + c16(5, 99) + c16(6, 100)
        units += c4(0, 0) + c4(2, 0)
        units = finish_checks(
            units, [(8, 4), (9, 5), (10, 6), (11, 0), (12, 2)], 13
        )
        return units, 14, 0, 5, ()

    def units_get_chars_bounds():
        units = new_builder_string(1, 0, b"abcdef")
        units += c4(2, 5) + new_array(3, 2, T[CHAR_ARRAY])
        units += c4(4, 3) + c4(5, 1) + c4(6, 0)
        units += invoke(0x6E, [1, 4, 5, 3, 6], M[B_GETCHARS])
        handler = len(units)
        units += move_exception(7) + instance_of(8, 7, T[SIOOBE]) + ret(8)
        return units, 9, 0, 5, [(0, handler, [(T[SIOOBE], handler)], None)]

    def units_get_chars_null():
        units = new_builder_string(1, 0, b"abcdef")
        units += c4(2, 0) + c4(3, 1) + c4(4, 0) + c4(5, 0)
        units += invoke(0x6E, [1, 2, 3, 4, 5], M[B_GETCHARS])
        handler = len(units)
        units += move_exception(6) + instance_of(7, 6, T[NPE]) + ret(7)
        return units, 8, 0, 5, [(0, handler, [(T[NPE], handler)], None)]

    def units_get_chars_dst_bounds():
        units = new_builder_string(1, 0, b"abcdef")
        units += c4(2, 2) + new_array(3, 2, T[CHAR_ARRAY])
        units += c4(4, 0) + c4(5, 3) + c4(6, 0)
        units += invoke(0x6E, [1, 4, 5, 3, 6], M[B_GETCHARS])
        handler = len(units)
        units += move_exception(7) + instance_of(8, 7, T[IOOBE]) + ret(8)
        return units, 9, 0, 5, [(0, handler, [(T[IOOBE], handler)], None)]

    def units_set_length_shrink():
        units = new_builder_string(1, 0, b"abcdef")
        units += c4(2, 3)
        units += invoke(0x6E, [1, 2], M[B_SETLEN])
        units += invoke(0x6E, [1], M[B_TOSTR])
        units += move_result_object(3)
        units += const_string(4, S[b"abc"])
        units += invoke(0x6E, [3, 4], M[S_EQUALS])
        units += move_result(5) + ret(5)
        return units, 6, 0, 2, ()

    def units_set_length_grow():
        units = new_builder_string(1, 0, b"ab")
        units += c4(2, 4)
        units += invoke(0x6E, [1, 2], M[B_SETLEN])
        units += invoke(0x6E, [1], M[B_LENGTH]) + move_result(3)
        units += c4(4, 2) + invoke(0x6E, [1, 4], M[B_CHARAT]) + move_result(5)
        units += c4(4, 3) + invoke(0x6E, [1, 4], M[B_CHARAT]) + move_result(6)
        units += c4(7, 4) + c4(8, 0)
        units = finish_checks(units, [(3, 7), (5, 8), (6, 8)], 9)
        return units, 10, 0, 2, ()

    def units_set_length_negative():
        units = new_builder_string(1, 0, b"ab")
        units += c4(2, -1)
        units += invoke(0x6E, [1, 2], M[B_SETLEN])
        handler = len(units)
        units += move_exception(3) + instance_of(4, 3, T[SIOOBE]) + ret(4)
        return units, 5, 0, 2, [(0, handler, [(T[SIOOBE], handler)], None)]

    def units_ensure_capacity_noop():
        units = new_builder_string(1, 0, b"abc")
        units += c16(2, 128)
        units += invoke(0x6E, [1, 2], M[B_ENSURE])
        units += c4(2, -1)
        units += invoke(0x6E, [1, 2], M[B_ENSURE])
        units += invoke(0x6E, [1], M[B_TOSTR]) + move_result_object(3)
        units += const_string(4, S[b"abc"])
        units += invoke(0x6E, [3, 4], M[S_EQUALS]) + move_result(5) + ret(5)
        return units, 6, 0, 2, ()

    def units_trim_to_size_noop():
        units = new_builder_string(1, 0, b"abc")
        units += invoke(0x6E, [1], M[B_TRIM])
        units += invoke(0x6E, [1], M[B_TOSTR]) + move_result_object(2)
        units += const_string(3, S[b"abc"])
        units += invoke(0x6E, [2, 3], M[S_EQUALS]) + move_result(4) + ret(4)
        return units, 5, 0, 2, ()

    def units_append_code_point_bmp():
        units = new_builder_string(1, 0, b"X")
        units += c16(2, 65)
        units += invoke(0x6E, [1, 2], M[B_APPCP]) + move_result_object(3)
        units += invoke(0x6E, [3], M[B_TOSTR]) + move_result_object(4)
        units += const_string(5, S[b"XA"])
        units += invoke(0x6E, [4, 5], M[S_EQUALS]) + move_result(6) + ret(6)
        return units, 7, 0, 2, ()

    def units_append_code_point_pair():
        units = new_builder_string(1, 0, b"X")
        units += c32(2, 0x1F600)
        units += invoke(0x6E, [1, 2], M[B_APPCP]) + move_result_object(3)
        units += invoke(0x6E, [3], M[B_LENGTH]) + move_result(4)
        units += c4(6, 1) + invoke(0x6E, [3, 6], M[B_CHARAT]) + move_result(7)
        units += c4(6, 2) + invoke(0x6E, [3, 6], M[B_CHARAT]) + move_result(8)
        units += c4(9, 3) + c32(10, 0xD83D) + c32(11, 0xDE00)
        units = finish_checks(units, [(4, 9), (7, 10), (8, 11)], 12)
        return units, 13, 0, 2, ()

    def units_append_code_point_bad():
        units = new_builder_string(1, 0, b"X")
        units += c4(2, -1)
        units += invoke(0x6E, [1, 2], M[B_APPCP])
        handler = len(units)
        units += move_exception(3) + instance_of(4, 3, T[IAE]) + ret(4)
        return units, 5, 0, 2, [(0, handler, [(T[IAE], handler)], None)]

    def units_code_point_at_pair():
        units = new_builder_string(1, 0, b"X")
        units += c32(2, 0x1F600)
        units += invoke(0x6E, [1, 2], M[B_APPCP]) + move_result_object(3)
        units += c4(4, 1)
        units += invoke(0x6E, [3, 4], M[B_CPAT]) + move_result(5)
        units += c32(6, 0x1F600)
        units = finish_checks(units, [(5, 6)], 7)
        return units, 8, 0, 2, ()

    def units_code_point_before_pair():
        units = new_builder_string(1, 0, b"X")
        units += c32(2, 0x1F600)
        units += invoke(0x6E, [1, 2], M[B_APPCP]) + move_result_object(3)
        units += c4(4, 3)
        units += invoke(0x6E, [3, 4], M[B_CPBEFORE]) + move_result(5)
        units += c4(4, 2)
        units += invoke(0x6E, [3, 4], M[B_CPBEFORE]) + move_result(6)
        units += c32(7, 0x1F600) + c32(8, 0xD83D)
        units = finish_checks(units, [(5, 7), (6, 8)], 9)
        return units, 10, 0, 2, ()

    def units_code_point_count_range():
        units = new_builder_string(1, 0, b"X")
        units += c32(2, 0x1F600)
        units += invoke(0x6E, [1, 2], M[B_APPCP]) + move_result_object(3)
        units += c4(4, 0) + c4(5, 3)
        units += invoke(0x6E, [3, 4, 5], M[B_CPCOUNT]) + move_result(6)
        units += c4(4, 1) + c4(5, 2)
        units += invoke(0x6E, [3, 4, 5], M[B_CPCOUNT]) + move_result(7)
        units += c4(4, 0) + c4(5, 1)
        units += invoke(0x6E, [3, 4, 5], M[B_CPCOUNT]) + move_result(8)
        units += c4(9, 2) + c4(10, 1)
        units = finish_checks(units, [(6, 9), (7, 10), (8, 10)], 11)
        return units, 12, 0, 3, ()

    def units_offset_by_code_points_fwd():
        units = new_builder_string(1, 0, b"X")
        units += c32(2, 0x1F600)
        units += invoke(0x6E, [1, 2], M[B_APPCP]) + move_result_object(3)
        units += c4(4, 0) + c4(5, 1)
        units += invoke(0x6E, [3, 4, 5], M[B_OFFSET]) + move_result(6)
        units += c4(4, 1) + c4(5, 1)
        units += invoke(0x6E, [3, 4, 5], M[B_OFFSET]) + move_result(7)
        units += c4(4, 0) + c4(5, 2)
        units += invoke(0x6E, [3, 4, 5], M[B_OFFSET]) + move_result(8)
        units += c4(9, 1) + c4(10, 3)
        units = finish_checks(units, [(6, 9), (7, 10), (8, 10)], 11)
        return units, 12, 0, 3, ()

    def units_offset_by_code_points_back():
        units = new_builder_string(1, 0, b"X")
        units += c32(2, 0x1F600)
        units += invoke(0x6E, [1, 2], M[B_APPCP]) + move_result_object(3)
        units += c4(4, 3) + c4(5, -1)
        units += invoke(0x6E, [3, 4, 5], M[B_OFFSET]) + move_result(6)
        units += c4(4, 2) + c4(5, -1)
        units += invoke(0x6E, [3, 4, 5], M[B_OFFSET]) + move_result(7)
        units += c4(4, 3) + c4(5, -2)
        units += invoke(0x6E, [3, 4, 5], M[B_OFFSET]) + move_result(8)
        units += c4(9, 1) + c4(10, 0)
        units = finish_checks(units, [(6, 9), (7, 9), (8, 10)], 11)
        return units, 12, 0, 3, ()

    def units_offset_by_code_points_bounds():
        units = new_builder_string(1, 0, b"X")
        units += c32(2, 0x1F600)
        units += invoke(0x6E, [1, 2], M[B_APPCP]) + move_result_object(3)
        units += c4(4, 0) + c4(5, -1)
        units += invoke(0x6E, [3, 4, 5], M[B_OFFSET])
        handler = len(units)
        units += move_exception(6) + instance_of(7, 6, T[IOOBE]) + ret(7)
        return units, 8, 0, 3, [(0, handler, [(T[IOOBE], handler)], None)]

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"getCharsBasic"): units_get_chars_basic,
        (FLOW, b"getCharsBounds"): units_get_chars_bounds,
        (FLOW, b"getCharsNull"): units_get_chars_null,
        (FLOW, b"getCharsDstBounds"): units_get_chars_dst_bounds,
        (FLOW, b"setLengthShrink"): units_set_length_shrink,
        (FLOW, b"setLengthGrow"): units_set_length_grow,
        (FLOW, b"setLengthNegative"): units_set_length_negative,
        (FLOW, b"ensureCapacityNoop"): units_ensure_capacity_noop,
        (FLOW, b"trimToSizeNoop"): units_trim_to_size_noop,
        (FLOW, b"appendCodePointBmp"): units_append_code_point_bmp,
        (FLOW, b"appendCodePointPair"): units_append_code_point_pair,
        (FLOW, b"appendCodePointBad"): units_append_code_point_bad,
        (FLOW, b"codePointAtPair"): units_code_point_at_pair,
        (FLOW, b"codePointBeforePair"): units_code_point_before_pair,
        (FLOW, b"codePointCountRange"): units_code_point_count_range,
        (FLOW, b"offsetByCodePointsFwd"): units_offset_by_code_points_fwd,
        (FLOW, b"offsetByCodePointsBack"): units_offset_by_code_points_back,
        (FLOW, b"offsetByCodePointsBounds"): units_offset_by_code_points_bounds,
    }

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    method_ids_off = proto_ids_off + 12 * len(protos)
    method_count = len(method_defs)
    classes = [FLOW]
    class_defs_off = method_ids_off + 8 * method_count
    data_off = class_defs_off + 32 * len(classes)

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

    class_datas = {}
    class_data_offsets = {}
    class_indexes = sorted([(T[cls], cls) for cls in classes])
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
        data = bytearray([0, 0, len(direct), len(virtual)])
        for members in (direct, virtual):
            previous = 0
            for method_idx in members:
                flags = 0x0009 if cls == FLOW and method_defs[method_idx][1] != b"<init>" else 0x0001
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
        def shorty_char(desc):
            if desc in (b"Z", b"B", b"C", b"S", b"I", b"J", b"F", b"D", b"V"):
                return desc
            if desc.startswith(b"L") or desc.startswith(b"["):
                return b"L"
            return desc[0:1]

        shorty = shorty_char(return_desc) + b"".join(shorty_char(p) for p in params)
        parameters_off = type_list_offsets.get((return_desc, params), 0)
        protos_blob += struct.pack("<III", S[shorty], T[return_desc], parameters_off)
    methods_blob = b""
    for cls, name, proto in method_defs:
        methods_blob += struct.pack("<HHI", T[cls], proto_index[proto], S[name])

    super_of = {FLOW: OBJECT}
    class_defs_blob = b""
    for class_idx, cls in class_indexes:
        class_defs_blob += struct.pack(
            "<8I",
            class_idx,
            0x1,
            T[super_of[cls]],
            0,
            S[SOURCE],
            0,
            class_data_offsets[cls],
            0,
        )

    body = bytearray()
    body += header + string_ids + type_ids + protos_blob + methods_blob + class_defs_blob
    assert len(body) == data_off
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
            f"FAIL: classes_builder8.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
