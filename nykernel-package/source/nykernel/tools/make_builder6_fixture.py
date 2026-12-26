#!/usr/bin/env python3
"""Build `userprog/classes_builder6.dex`.

Proves StringBuilder insert overloads:

    Lnyrqis/apk/Builder6Flow;
        insertInt()I               insert(1, 42) equals "a42b" -> 1
        insertLong()I              insert(0, 12345L) equals "12345ab" -> 1
        insertFloat()I             insert(0, 2.5f) equals "2.5ab" -> 1
        insertDouble()I            insert(0, 0.0001d) equals "1.0E-4ab" -> 1
        insertBoolean()I           insert(0, true) equals "trueab" -> 1
        insertChars()I             insert(1, char[]{'x','y'}) equals "axyb" -> 1
        insertCharsNull()I         insert(1, (char[])null) equals "anullb" -> 1
        insertCharsRange()I        insert(1, "abcdef", 2, 3) equals "acdeb" -> 1
        insertCharsRangeNull()I    insert(1, null, 5, 2) equals "anullb" -> 1
        insertCharsRangeBounds()I  insert(1, "abc", 2, 2) catches StringIndexOutOfBoundsException -> 1
        insertObjectBuilder()I     insert(1, (Object)new StringBuilder("X")) equals "aXb" -> 1
        insertCharSeq()I           insert(1, (CharSequence)"Y") equals "aYb" -> 1
        insertCharSeqRange()I      insert(1, "XYZ", 1, 2) equals "aYb" -> 1
        insertCharSeqNull()I       insert(1, (CharSequence)null) equals "anullb" -> 1
        insertCharSeqBounds()I     insert(0, "abc", 2, 1) catches IndexOutOfBoundsException -> 1
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_builder6.dex"

EXPECTED_SHA256 = "463acb909a607f4f0f8e31405a05decf7f9dec1c15769d3c3fbbd40eaca8e4ed"
EXPECTED_SIZE = 3160

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
BUILDER = b"Ljava/lang/StringBuilder;"
CHAR_SEQ = b"Ljava/lang/CharSequence;"
CHAR_ARRAY = b"[C"
SIOOBE = b"Ljava/lang/StringIndexOutOfBoundsException;"
IOOBE = b"Ljava/lang/IndexOutOfBoundsException;"
FLOW = b"Lnyrqis/apk/Builder6Flow;"
SOURCE = b"Builder6Flow.java"
NULL_UNITS = [ord(c) for c in "null"]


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


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx & 0xFFFF]


def aput(value_reg, array_reg, index_reg, opcode):
    return [opcode | (value_reg << 8), array_reg | (index_reg << 8)]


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


def build_dex() -> bytes:
    strings = [
        OBJECT,
        STRING,
        BUILDER,
        CHAR_SEQ,
        CHAR_ARRAY,
        SIOOBE,
        IOOBE,
        FLOW,
        SOURCE,
        b"<init>",
        b"append",
        b"insert",
        b"toString",
        b"equals",
        b"insertInt",
        b"insertLong",
        b"insertFloat",
        b"insertDouble",
        b"insertBoolean",
        b"insertChars",
        b"insertCharsNull",
        b"insertCharsRange",
        b"insertCharsRangeNull",
        b"insertCharsRangeBounds",
        b"insertObjectBuilder",
        b"insertCharSeq",
        b"insertCharSeqRange",
        b"insertCharSeqNull",
        b"insertCharSeqBounds",
        b"ab",
        b"a42b",
        b"12345ab",
        b"2.5ab",
        b"1.0E-4ab",
        b"trueab",
        b"xy",
        b"axyb",
        b"abcdef",
        b"acdeb",
        b"null",
        b"anullb",
        b"X",
        b"aXb",
        b"Y",
        b"aYb",
        b"XYZ",
        b"abc",
        b"C",
        b"I",
        b"J",
        b"F",
        b"D",
        b"Z",
        b"V",
        b"L",
        b"VL",
        b"LL",
        b"LIL",
        b"LIC",
        b"LIZ",
        b"LII",
        b"LIJ",
        b"LIF",
        b"LID",
        b"LILII",
        b"ZL",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            STRING,
            BUILDER,
            CHAR_SEQ,
            CHAR_ARRAY,
            SIOOBE,
            IOOBE,
            FLOW,
            b"C",
            b"I",
            b"J",
            b"F",
            b"D",
            b"Z",
            b"V",
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"V", ()),
        (b"V", (STRING,)),
        (BUILDER, (STRING,)),
        (BUILDER, (b"I", STRING)),
        (BUILDER, (b"I", b"C")),
        (BUILDER, (b"I", b"Z")),
        (BUILDER, (b"I", b"I")),
        (BUILDER, (b"I", b"J")),
        (BUILDER, (b"I", b"F")),
        (BUILDER, (b"I", b"D")),
        (BUILDER, (b"I", CHAR_ARRAY)),
        (BUILDER, (b"I", CHAR_ARRAY, b"I", b"I")),
        (BUILDER, (b"I", CHAR_SEQ)),
        (BUILDER, (b"I", CHAR_SEQ, b"I", b"I")),
        (BUILDER, (b"I", OBJECT)),
        (STRING, ()),
        (b"Z", (OBJECT,)),
        (b"I", ()),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    flow_methods = [
        b"insertInt",
        b"insertLong",
        b"insertFloat",
        b"insertDouble",
        b"insertBoolean",
        b"insertChars",
        b"insertCharsNull",
        b"insertCharsRange",
        b"insertCharsRangeNull",
        b"insertCharsRangeBounds",
        b"insertObjectBuilder",
        b"insertCharSeq",
        b"insertCharSeqRange",
        b"insertCharSeqNull",
        b"insertCharSeqBounds",
    ]
    init_void = (b"V", ())
    init_string = (b"V", (STRING,))
    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (BUILDER, b"<init>", init_void),
        (BUILDER, b"<init>", init_string),
        (BUILDER, b"append", (BUILDER, (STRING,))),
        (BUILDER, b"insert", (BUILDER, (b"I", STRING))),
        (BUILDER, b"insert", (BUILDER, (b"I", b"C"))),
        (BUILDER, b"insert", (BUILDER, (b"I", b"Z"))),
        (BUILDER, b"insert", (BUILDER, (b"I", b"I"))),
        (BUILDER, b"insert", (BUILDER, (b"I", b"J"))),
        (BUILDER, b"insert", (BUILDER, (b"I", b"F"))),
        (BUILDER, b"insert", (BUILDER, (b"I", b"D"))),
        (BUILDER, b"insert", (BUILDER, (b"I", CHAR_ARRAY))),
        (BUILDER, b"insert", (BUILDER, (b"I", CHAR_ARRAY, b"I", b"I"))),
        (BUILDER, b"insert", (BUILDER, (b"I", CHAR_SEQ))),
        (BUILDER, b"insert", (BUILDER, (b"I", CHAR_SEQ, b"I", b"I"))),
        (BUILDER, b"insert", (BUILDER, (b"I", OBJECT))),
        (BUILDER, b"toString", (STRING, ())),
        (STRING, b"equals", (b"Z", (OBJECT,))),
    ]
    method_defs += [(FLOW, name, (b"I", ())) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    B_INIT = (BUILDER, b"<init>", init_void)
    B_INIT_S = (BUILDER, b"<init>", init_string)
    B_APP_S = (BUILDER, b"append", (BUILDER, (STRING,)))
    B_INSERT_I = (BUILDER, b"insert", (BUILDER, (b"I", b"I")))
    B_INSERT_J = (BUILDER, b"insert", (BUILDER, (b"I", b"J")))
    B_INSERT_F = (BUILDER, b"insert", (BUILDER, (b"I", b"F")))
    B_INSERT_D = (BUILDER, b"insert", (BUILDER, (b"I", b"D")))
    B_INSERT_Z = (BUILDER, b"insert", (BUILDER, (b"I", b"Z")))
    B_INSERT_CA = (BUILDER, b"insert", (BUILDER, (b"I", CHAR_ARRAY)))
    B_INSERT_CAII = (BUILDER, b"insert", (BUILDER, (b"I", CHAR_ARRAY, b"I", b"I")))
    B_INSERT_CS = (BUILDER, b"insert", (BUILDER, (b"I", CHAR_SEQ)))
    B_INSERT_CSII = (BUILDER, b"insert", (BUILDER, (b"I", CHAR_SEQ, b"I", b"I")))
    B_INSERT_O = (BUILDER, b"insert", (BUILDER, (b"I", OBJECT)))
    B_TOSTR = (BUILDER, b"toString", (STRING, ()))
    S_EQUALS = (STRING, b"equals", (b"Z", (OBJECT,)))

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def finish_equals(units, builder_reg, expected):
        units += invoke(0x6E, [builder_reg], M[B_TOSTR])
        units += move_result_object(builder_reg + 1)
        units += const_string(builder_reg + 2, S[expected])
        units += invoke(0x6E, [builder_reg + 1, builder_reg + 2], M[S_EQUALS])
        units += move_result(builder_reg + 3) + ret(builder_reg + 3)
        return units, builder_reg + 4, 0, 5, ()

    def new_builder_string(builder_reg, string_reg, text):
        return (
            const_string(string_reg, S[text])
            + new_instance(builder_reg, T[BUILDER])
            + invoke(0x70, [builder_reg, string_reg], M[B_INIT_S])
        )

    def new_builder(reg):
        return new_instance(reg, T[BUILDER]) + invoke(0x70, [reg], M[B_INIT])

    def char_array(reg, text, start_reg=1):
        units = c4(start_reg, len(text))
        units += new_array(reg, start_reg, T[CHAR_ARRAY])
        scratch = start_reg + 1
        for index, ch in enumerate(text):
            units += c16(scratch, ch)
            units += c4(start_reg + 2, index)
            units += aput(scratch, reg, start_reg + 2, 0x50)
        return units

    def units_insert_int():
        units = new_builder_string(2, 0, b"ab")
        units += c4(3, 1) + c16(4, 42)
        units += invoke(0x6E, [2, 3, 4], M[B_INSERT_I])
        units += move_result_object(5)
        return finish_equals(units, 5, b"a42b")

    def units_insert_long():
        units = new_builder_string(2, 0, b"ab")
        units += c4(3, 0) + cwide(4, 12345)
        units += invoke(0x6E, [2, 3, 4, 5], M[B_INSERT_J])
        units += move_result_object(6)
        return finish_equals(units, 6, b"12345ab")

    def units_insert_float():
        units = new_builder_string(2, 0, b"ab")
        units += c4(3, 0) + c32(4, 0x40200000)
        units += invoke(0x6E, [2, 3, 4], M[B_INSERT_F])
        units += move_result_object(5)
        return finish_equals(units, 5, b"2.5ab")

    def units_insert_double():
        units = new_builder_string(2, 0, b"ab")
        units += c4(3, 0) + cwide(4, 0x3F1A36E2EB1C432D)
        units += invoke(0x6E, [2, 3, 4, 5], M[B_INSERT_D])
        units += move_result_object(6)
        return finish_equals(units, 6, b"1.0E-4ab")

    def units_insert_boolean():
        units = new_builder_string(2, 0, b"ab")
        units += c4(3, 0) + c4(4, 1)
        units += invoke(0x6E, [2, 3, 4], M[B_INSERT_Z])
        units += move_result_object(5)
        return finish_equals(units, 5, b"trueab")

    def units_insert_chars():
        units = char_array(0, b"xy")
        units += new_builder_string(4, 5, b"ab")
        units += c4(6, 1)
        units += invoke(0x6E, [4, 6, 0], M[B_INSERT_CA])
        units += move_result_object(7)
        return finish_equals(units, 7, b"axyb")

    def units_insert_chars_null():
        units = new_builder_string(0, 1, b"ab")
        units += c4(2, 1) + c4(3, 0)
        units += invoke(0x6E, [0, 2, 3], M[B_INSERT_CA])
        units += move_result_object(4)
        return finish_equals(units, 4, b"anullb")

    def units_insert_chars_range():
        units = char_array(0, b"abcdef")
        units += new_builder_string(4, 5, b"ab")
        units += c4(6, 1) + c4(7, 2) + c4(8, 3)
        units += invoke(0x6E, [4, 6, 0, 7, 8], M[B_INSERT_CAII])
        units += move_result_object(9)
        return finish_equals(units, 9, b"acdeb")

    def units_insert_chars_range_null():
        units = new_builder_string(0, 1, b"ab")
        units += c4(2, 1) + c4(3, 0) + c4(4, 5) + c4(5, 2)
        units += invoke(0x6E, [0, 2, 3, 4, 5], M[B_INSERT_CAII])
        units += move_result_object(6)
        return finish_equals(units, 6, b"anullb")

    def units_insert_catch(build, exc_type, invoke_regs, method, regs):
        units = build()
        handler = len(units)
        units += move_exception(regs)
        units += instance_of(regs + 1, regs, T[exc_type])
        units += ret(regs + 1)
        tries = [(0, handler, [(T[exc_type], handler)], None)]
        return units, regs + 2, 0, 5, tries

    def units_insert_chars_range_bounds():
        def build():
            units = char_array(0, b"abc")
            units += new_builder(4)
            units += c4(5, 1) + c4(6, 2) + c4(7, 2)
            return units + invoke(0x6E, [4, 5, 0, 6, 7], M[B_INSERT_CAII])

        return units_insert_catch(build, SIOOBE, [4, 5, 0, 6, 7], B_INSERT_CAII, 8)

    def units_insert_object_builder():
        units = new_builder_string(2, 0, b"ab")
        units += new_builder_string(3, 1, b"X")
        units += c4(4, 1)
        units += invoke(0x6E, [2, 4, 3], M[B_INSERT_O])
        units += move_result_object(5)
        return finish_equals(units, 5, b"aXb")

    def units_insert_charseq():
        units = new_builder_string(2, 0, b"ab")
        units += const_string(3, S[b"Y"]) + c4(4, 1)
        units += invoke(0x6E, [2, 4, 3], M[B_INSERT_CS])
        units += move_result_object(5)
        return finish_equals(units, 5, b"aYb")

    def units_insert_charseq_range():
        units = new_builder_string(2, 0, b"ab")
        units += const_string(3, S[b"XYZ"])
        units += c4(4, 1) + c4(5, 1) + c4(6, 2)
        units += invoke(0x6E, [2, 4, 3, 5, 6], M[B_INSERT_CSII])
        units += move_result_object(7)
        return finish_equals(units, 7, b"aYb")

    def units_insert_charseq_null():
        units = new_builder_string(0, 1, b"ab")
        units += c4(2, 1) + c4(3, 0)
        units += invoke(0x6E, [0, 2, 3], M[B_INSERT_CS])
        units += move_result_object(4)
        return finish_equals(units, 4, b"anullb")

    def units_insert_charseq_bounds():
        def build():
            units = new_builder(0)
            units += c4(1, 0) + const_string(2, S[b"abc"])
            units += c4(3, 2) + c4(4, 1)
            return units + invoke(0x6E, [0, 1, 2, 3, 4], M[B_INSERT_CSII])

        return units_insert_catch(build, IOOBE, [0, 1, 2, 3, 4], B_INSERT_CSII, 5)

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"insertInt"): units_insert_int,
        (FLOW, b"insertLong"): units_insert_long,
        (FLOW, b"insertFloat"): units_insert_float,
        (FLOW, b"insertDouble"): units_insert_double,
        (FLOW, b"insertBoolean"): units_insert_boolean,
        (FLOW, b"insertChars"): units_insert_chars,
        (FLOW, b"insertCharsNull"): units_insert_chars_null,
        (FLOW, b"insertCharsRange"): units_insert_chars_range,
        (FLOW, b"insertCharsRangeNull"): units_insert_chars_range_null,
        (FLOW, b"insertCharsRangeBounds"): units_insert_chars_range_bounds,
        (FLOW, b"insertObjectBuilder"): units_insert_object_builder,
        (FLOW, b"insertCharSeq"): units_insert_charseq,
        (FLOW, b"insertCharSeqRange"): units_insert_charseq_range,
        (FLOW, b"insertCharSeqNull"): units_insert_charseq_null,
        (FLOW, b"insertCharSeqBounds"): units_insert_charseq_bounds,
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
            f"FAIL: classes_builder6.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
