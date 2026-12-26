#!/usr/bin/env python3
"""Build `userprog/classes_strcharset.dex`.

Proves charset-aware String byte constructors and getBytes(charset):

    Lnyrqis/apk/CharsetFlow;
        ctorLatin1()I             new String(0x63 61 66 E9, "ISO-8859-1") == "caf\u00e9"
        ctorLatinRange()I         range (1,2) on 58 61 62 59 with "ISO8859-1" == "ab"
        ctorAscii()I              new String(41 80 42, "US-ASCII") == "A\uFFFDB"
        ctorUtf16Be()I            new String(00 61 00 62, "UTF-16BE") == "ab"
        ctorUtf16Le()I            new String(61 00 62 00, "UTF-16LE") == "ab"
        ctorUtf16BomBe()I         new String(FE FF 00 61, "UTF-16") == "a"
        ctorUtf16BomLe()I         new String(FF FE 61 00, "UTF-16") == "a"
        ctorUtf16Pair()I          UTF-16BE surrogate pair == U+1F600
        ctorCaseInsensitive()I    new String(61, "utf-8") == "a"
        ctorUnknown()I            unknown charset catches UnsupportedEncodingException
        ctorNullName()I           null charset catches NullPointerException
        ctorNullBytes()I          null bytes catches NullPointerException
        ctorRangeBounds()I        range past end catches StringIndexOutOfBoundsException
        ctorRangeNull()I          null bytes range catches NullPointerException
        getBytesLatin1()I         "caf\u00e9".getBytes("ISO-8859-1") == 63 61 66 E9
        getBytesAsciiReplace()I   "\u00e9x".getBytes("US-ASCII") == 3F 78
        getBytesUtf16Be()I        "ab".getBytes("UTF-16BE") == 00 61 00 62
        getBytesUtf16Bom()I       "a".getBytes("UTF-16") == FE FF 00 61
        getBytesPairUtf8()I       U+1F600.getBytes("UTF-8") == F0 9F 98 80
        getBytesUnknown()I        unknown charset catches UnsupportedEncodingException
        getBytesNullName()I       null charset catches NullPointerException
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_strcharset.dex"

EXPECTED_SHA256 = "3bf5b7f0eacf3a0bed9240cf00ac0f01471fb558f85cbfc27f34912906dd4f6d"
EXPECTED_SIZE = 3588

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
BYTE_ARRAY = b"[B"
CHAR_ARRAY = b"[C"
NPE = b"Ljava/lang/NullPointerException;"
SIOOBE = b"Ljava/lang/StringIndexOutOfBoundsException;"
UEE = b"Ljava/io/UnsupportedEncodingException;"
FLOW = b"Lnyrqis/apk/CharsetFlow;"
SOURCE = b"CharsetFlow.java"
E_ACUTE = b"\xc3\xa9"
CAFE = b"caf\xc3\xa9"
FFFD_TEXT = b"A\xef\xbf\xbdB"
E_ACUTE_X = b"\xc3\xa9x"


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


def array_length(dst, array_reg):
    return [0x21 | (dst << 8) | (array_reg << 12)]


def aget(dst, array_reg, index_reg, opcode):
    return [opcode | (dst << 8), array_reg | (index_reg << 8)]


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
        BYTE_ARRAY,
        CHAR_ARRAY,
        NPE,
        SIOOBE,
        UEE,
        FLOW,
        SOURCE,
        b"<init>",
        b"equals",
        b"getBytes",
        b"length",
        b"charAt",
        b"ctorLatin1",
        b"ctorLatinRange",
        b"ctorAscii",
        b"ctorUtf16Be",
        b"ctorUtf16Le",
        b"ctorUtf16BomBe",
        b"ctorUtf16BomLe",
        b"ctorUtf16Pair",
        b"ctorCaseInsensitive",
        b"ctorUnknown",
        b"ctorNullName",
        b"ctorNullBytes",
        b"ctorRangeBounds",
        b"ctorRangeNull",
        b"getBytesLatin1",
        b"getBytesAsciiReplace",
        b"getBytesUtf16Be",
        b"getBytesUtf16Bom",
        b"getBytesPairUtf8",
        b"getBytesUnknown",
        b"getBytesNullName",
        b"ISO-8859-1",
        b"ISO8859-1",
        b"US-ASCII",
        b"UTF-16BE",
        b"UTF-16LE",
        b"UTF-16",
        b"UTF-8",
        b"utf-8",
        b"NOPE-9",
        CAFE,
        b"ab",
        FFFD_TEXT,
        b"a",
        E_ACUTE_X,
        b"I",
        b"V",
        b"Z",
        b"II",
        b"LL",
        b"VL",
        b"ZL",
        b"VLL",
        b"VLIIL",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            STRING,
            BYTE_ARRAY,
            CHAR_ARRAY,
            NPE,
            SIOOBE,
            UEE,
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
        (b"V", (BYTE_ARRAY, STRING)),
        (b"V", (BYTE_ARRAY, b"I", b"I", STRING)),
        (b"V", (CHAR_ARRAY,)),
        (b"Z", (OBJECT,)),
        (BYTE_ARRAY, (STRING,)),
        (b"I", ()),
        (b"I", (b"I",)),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    flow_methods = [
        b"ctorLatin1",
        b"ctorLatinRange",
        b"ctorAscii",
        b"ctorUtf16Be",
        b"ctorUtf16Le",
        b"ctorUtf16BomBe",
        b"ctorUtf16BomLe",
        b"ctorUtf16Pair",
        b"ctorCaseInsensitive",
        b"ctorUnknown",
        b"ctorNullName",
        b"ctorNullBytes",
        b"ctorRangeBounds",
        b"ctorRangeNull",
        b"getBytesLatin1",
        b"getBytesAsciiReplace",
        b"getBytesUtf16Be",
        b"getBytesUtf16Bom",
        b"getBytesPairUtf8",
        b"getBytesUnknown",
        b"getBytesNullName",
    ]
    init_void = (b"V", ())
    init_bs = (b"V", (BYTE_ARRAY, STRING))
    init_bsr = (b"V", (BYTE_ARRAY, b"I", b"I", STRING))
    init_chars = (b"V", (CHAR_ARRAY,))
    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (STRING, b"<init>", init_bs),
        (STRING, b"<init>", init_bsr),
        (STRING, b"<init>", init_chars),
        (STRING, b"equals", (b"Z", (OBJECT,))),
        (STRING, b"getBytes", (BYTE_ARRAY, (STRING,))),
        (STRING, b"length", (b"I", ())),
        (STRING, b"charAt", (b"I", (b"I",))),
    ]
    method_defs += [(FLOW, name, (b"I", ())) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    S_INIT_BS = (STRING, b"<init>", init_bs)
    S_INIT_BSR = (STRING, b"<init>", init_bsr)
    S_INIT_CHARS = (STRING, b"<init>", init_chars)
    S_EQUALS = (STRING, b"equals", (b"Z", (OBJECT,)))
    S_GETBYTES_S = (STRING, b"getBytes", (BYTE_ARRAY, (STRING,)))
    S_LENGTH = (STRING, b"length", (b"I", ()))
    S_CHARAT = (STRING, b"charAt", (b"I", (b"I",)))

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def byte_array(reg, data, start_reg=1):
        units = c4(start_reg, len(data))
        units += new_array(reg, start_reg, T[BYTE_ARRAY])
        scratch = start_reg + 1
        for index, value in enumerate(data):
            units += c16(scratch, value)
            units += c4(start_reg + 2, index)
            units += aput(scratch, reg, start_reg + 2, 0x4F)
        return units

    def finish_equals(units, str_reg, expected, outs=3, min_regs=0):
        units += const_string(str_reg + 1, S[expected])
        units += invoke(0x6E, [str_reg, str_reg + 1], M[S_EQUALS])
        units += move_result(str_reg + 2) + ret(str_reg + 2)
        return units, max(str_reg + 3, min_regs), 0, outs, ()

    def units_ctor(data, charset, expected, null_bytes=False, null_name=False):
        units = byte_array(0, data) if not null_bytes else c4(0, 0)
        units += new_instance(4, T[STRING])
        if null_name:
            units += c4(5, 0)
        else:
            units += const_string(5, S[charset])
        units += invoke(0x70, [4, 0, 5], M[S_INIT_BS])
        return finish_equals(units, 4, expected)

    def units_ctor_range():
        units = byte_array(0, bytes([0x58, 0x61, 0x62, 0x59]))
        units += new_instance(4, T[STRING])
        units += c4(5, 1) + c4(6, 2)
        units += const_string(7, S[b"ISO8859-1"])
        units += invoke(0x70, [4, 0, 5, 6, 7], M[S_INIT_BSR])
        return finish_equals(units, 4, b"ab", outs=5, min_regs=8)

    def units_catch(invoke_builder, exc_type, regs, outs):
        units = invoke_builder()
        handler = len(units)
        units += move_exception(regs)
        units += instance_of(regs + 1, regs, T[exc_type])
        units += ret(regs + 1)
        tries = [(0, handler, [(T[exc_type], handler)], None)]
        return units, regs + 2, 0, outs, tries

    def ctor_charset_throw(data, charset, exc_type, null_bytes=False, null_name=False):
        def build():
            units = byte_array(0, data) if not null_bytes else c4(0, 0)
            units += new_instance(4, T[STRING])
            if null_name:
                units += c4(5, 0)
            else:
                units += const_string(5, S[charset])
            units += invoke(0x70, [4, 0, 5], M[S_INIT_BS])
            return units

        return units_catch(build, exc_type, 6, 3)

    def units_ctor_range_bounds():
        def build():
            units = byte_array(0, b"abc")
            units += new_instance(4, T[STRING])
            units += c4(5, 2) + c4(6, 2)
            units += const_string(7, S[b"UTF-8"])
            units += invoke(0x70, [4, 0, 5, 6, 7], M[S_INIT_BSR])
            return units

        return units_catch(build, SIOOBE, 8, 5)

    def units_ctor_range_null():
        def build():
            units = c4(0, 0)
            units += new_instance(4, T[STRING])
            units += c4(5, 0) + c4(6, 1)
            units += const_string(7, S[b"UTF-8"])
            units += invoke(0x70, [4, 0, 5, 6, 7], M[S_INIT_BSR])
            return units

        return units_catch(build, NPE, 8, 5)

    def bytes_of(units, text, charset):
        units += const_string(0, S[text])
        units += const_string(1, S[charset])
        units += invoke(0x6E, [0, 1], M[S_GETBYTES_S])
        units += move_result_object(2)
        units += array_length(3, 2)
        return units

    def units_ctor_utf16_pair():
        units = byte_array(0, bytes([0xD8, 0x3D, 0xDE, 0x00]))
        units += new_instance(4, T[STRING])
        units += const_string(5, S[b"UTF-16BE"])
        units += invoke(0x70, [4, 0, 5], M[S_INIT_BS])
        units += invoke(0x6E, [4], M[S_LENGTH]) + move_result(6)
        units += c4(7, 0)
        units += invoke(0x6E, [4, 7], M[S_CHARAT]) + move_result(8)
        units += c4(7, 1)
        units += invoke(0x6E, [4, 7], M[S_CHARAT]) + move_result(9)
        units += c4(10, 2)
        units += c32(11, 0xD83D) + c32(12, 0xDE00)
        units = finish_checks(units, [(6, 10), (8, 11), (9, 12)], 13)
        return units, 14, 0, 3, ()

    def units_get_bytes_check(text, charset, expected):
        units = bytes_of([], text, charset)
        pairs = []
        units += c4(9, len(expected))
        pairs.append((3, 9))
        for offset, value in enumerate(expected):
            units += c4(4, offset) + aget(5 + offset, 2, 4, 0x48)
            signed = value if value < 128 else value - 256
            units += c16(10 + offset, signed & 0xFFFF)
            pairs.append((5 + offset, 10 + offset))
        units = finish_checks(units, pairs, 14)
        return units, 15, 0, 2, ()

    def get_bytes_throw(text, charset, exc_type, null_name=False):
        def build():
            units = const_string(0, S[text])
            if null_name:
                units += c4(1, 0)
            else:
                units += const_string(1, S[charset])
            units += invoke(0x6E, [0, 1], M[S_GETBYTES_S])
            return units

        return units_catch(build, exc_type, 2, 2)

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"ctorLatin1"): lambda: units_ctor(
            bytes([0x63, 0x61, 0x66, 0xE9]), b"ISO-8859-1", CAFE
        ),
        (FLOW, b"ctorLatinRange"): units_ctor_range,
        (FLOW, b"ctorAscii"): lambda: units_ctor(
            bytes([0x41, 0x80, 0x42]), b"US-ASCII", FFFD_TEXT
        ),
        (FLOW, b"ctorUtf16Be"): lambda: units_ctor(
            bytes([0x00, 0x61, 0x00, 0x62]), b"UTF-16BE", b"ab"
        ),
        (FLOW, b"ctorUtf16Le"): lambda: units_ctor(
            bytes([0x61, 0x00, 0x62, 0x00]), b"UTF-16LE", b"ab"
        ),
        (FLOW, b"ctorUtf16BomBe"): lambda: units_ctor(
            bytes([0xFE, 0xFF, 0x00, 0x61]), b"UTF-16", b"a"
        ),
        (FLOW, b"ctorUtf16BomLe"): lambda: units_ctor(
            bytes([0xFF, 0xFE, 0x61, 0x00]), b"UTF-16", b"a"
        ),
        (FLOW, b"ctorUtf16Pair"): lambda: units_ctor_utf16_pair(),
        (FLOW, b"ctorCaseInsensitive"): lambda: units_ctor(
            bytes([0x61]), b"utf-8", b"a"
        ),
        (FLOW, b"ctorUnknown"): lambda: ctor_charset_throw(
            bytes([0x61]), b"NOPE-9", UEE
        ),
        (FLOW, b"ctorNullName"): lambda: ctor_charset_throw(
            bytes([0x61]), b"UTF-8", NPE, null_name=True
        ),
        (FLOW, b"ctorNullBytes"): lambda: ctor_charset_throw(
            b"", b"UTF-8", NPE, null_bytes=True
        ),
        (FLOW, b"ctorRangeBounds"): units_ctor_range_bounds,
        (FLOW, b"ctorRangeNull"): units_ctor_range_null,
        (FLOW, b"getBytesLatin1"): lambda: units_get_bytes_check(
            CAFE, b"ISO-8859-1", [0x63, 0x61, 0x66, 0xE9]
        ),
        (FLOW, b"getBytesAsciiReplace"): lambda: units_get_bytes_check(
            E_ACUTE_X, b"US-ASCII", [0x3F, 0x78]
        ),
        (FLOW, b"getBytesUtf16Be"): lambda: units_get_bytes_check(
            b"ab", b"UTF-16BE", [0x00, 0x61, 0x00, 0x62]
        ),
        (FLOW, b"getBytesUtf16Bom"): lambda: units_get_bytes_check(
            b"a", b"UTF-16", [0xFE, 0xFF, 0x00, 0x61]
        ),
        (FLOW, b"getBytesPairUtf8"): lambda: units_get_check_utf8_pair(),
        (FLOW, b"getBytesUnknown"): lambda: get_bytes_throw(
            b"a", b"NOPE-9", UEE
        ),
        (FLOW, b"getBytesNullName"): lambda: get_bytes_throw(
            b"a", b"UTF-8", NPE, null_name=True
        ),
    }

    def units_get_check_utf8_pair():
        units = c4(0, 2) + new_array(1, 0, T[CHAR_ARRAY])
        units += c4(2, 0) + c32(3, 0xD83D) + aput(3, 1, 2, 0x50)
        units += c4(2, 1) + c32(3, 0xDE00) + aput(3, 1, 2, 0x50)
        units += new_instance(4, T[STRING])
        units += invoke(0x70, [4, 1], M[S_INIT_CHARS])
        units += const_string(5, S[b"UTF-8"])
        units += invoke(0x6E, [4, 5], M[S_GETBYTES_S])
        units += move_result_object(6)
        units += array_length(7, 6)
        units += c4(8, 0) + aget(9, 6, 8, 0x48)
        units += c4(8, 1) + aget(10, 6, 8, 0x48)
        units += c4(8, 2) + aget(11, 6, 8, 0x48)
        units += c4(8, 3) + aget(12, 6, 8, 0x48)
        units += c4(0, 4)
        units += c16(1, (-16) & 0xFFFF) + c16(2, (-97) & 0xFFFF)
        units += c16(3, (-104) & 0xFFFF) + c16(4, (-128) & 0xFFFF)
        units = finish_checks(
            units, [(7, 0), (9, 1), (10, 2), (11, 3), (12, 4)], 13
        )
        return units, 14, 0, 2, ()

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
            f"FAIL: classes_strcharset.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
