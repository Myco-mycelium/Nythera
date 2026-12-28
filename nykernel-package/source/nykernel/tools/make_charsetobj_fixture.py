#!/usr/bin/env python3
"""Build `userprog/classes_charsetobj.dex`.

Proves the synthetic `java.nio.charset.Charset` objects and String charset overloads:

    Lnyrqis/apk/CharsetFlow;
        stdUtf8Name()I              StandardCharsets.UTF_8.name() == "UTF-8"
        stdAsciiName()I             StandardCharsets.US_ASCII.name() == "US-ASCII"
        stdLatin1Name()I            StandardCharsets.ISO_8859_1.name() == "ISO-8859-1"
        stdUtf16Name()I             StandardCharsets.UTF_16.name() == "UTF-16"
        stdUtf16BeName()I           StandardCharsets.UTF_16BE.name() == "UTF-16BE"
        stdUtf16LeName()I           StandardCharsets.UTF_16LE.name() == "UTF-16LE"
        forNameUtf8Alias()I         Charset.forName("utf8").name() == "UTF-8"
        forNameLatin1Alias()I       Charset.forName("latin1").name() == "ISO-8859-1"
        isSupportedYes()I           Charset.isSupported("UTF-8") == 1
        isSupportedNo()I            Charset.isSupported("no-such") == 0
        defaultCharsetName()I       Charset.defaultCharset().name() == "UTF-8"
        charsetToString()I          StandardCharsets.ISO_8859_1.toString() == name
        charsetEqualsSame()I        UTF_8.equals(forName("utf8")) == 1
        charsetEqualsDiff()I        UTF_8.equals(US_ASCII) == 0
        charsetEqualsNotCharset()I  UTF_8.equals("UTF-8") == 0
        stringBytesLatin1()I        String(byte[], Charset) decodes ISO-8859-1
        stringBytesUtf8()I          String(byte[], Charset) decodes UTF-8
        stringBytesRange()I         String(byte[],int,int,Charset) decodes range
        getBytesLatin1Roundtrip()I  getBytes(Charset) round-trips ISO-8859-1
        getBytesUtf8Roundtrip()I    getBytes(Charset) round-trips UTF-8
        forNameUnknownThrows()I     unknown name throws UnsupportedCharsetException
        forNameIllegalThrows()I     illegal name throws IllegalCharsetNameException
        isSupportedIllegalThrows()I illegal name throws IllegalCharsetNameException
        forNameNullThrows()I        null name throws NullPointerException
        stringNullCharsetThrows()I  null Charset throws NullPointerException
        getBytesNullCharsetThrows()I null Charset throws NullPointerException
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_charsetobj.dex"

EXPECTED_SHA256 = "73cb41264423d5bb29604a26dae2136921cc5921e126258edc1e03789004ad70"
EXPECTED_SIZE = 3624

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
CHARSET = b"Ljava/nio/charset/Charset;"
STANDARD_CHARSETS = b"Ljava/nio/charset/StandardCharsets;"
BYTE_ARRAY = b"[B"
BUILDER = b"Ljava/lang/StringBuilder;"
CHAR_SEQUENCE = b"Ljava/lang/CharSequence;"
IOOBE = b"Ljava/lang/IndexOutOfBoundsException;"
FLOW = b"Lnyrqis/apk/CharsetFlow;"
SOURCE = b"CharsetFlow.java"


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


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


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
    flow_methods = [
        b"stdUtf8Name",
        b"stdAsciiName",
        b"stdLatin1Name",
        b"stdUtf16Name",
        b"stdUtf16BeName",
        b"stdUtf16LeName",
        b"forNameUtf8Alias",
        b"forNameLatin1Alias",
        b"isSupportedYes",
        b"isSupportedNo",
        b"defaultCharsetName",
        b"charsetToString",
        b"charsetEqualsSame",
        b"charsetEqualsDiff",
        b"charsetEqualsNotCharset",
        b"stringBytesLatin1",
        b"stringBytesUtf8",
        b"stringBytesRange",
        b"getBytesLatin1Roundtrip",
        b"getBytesUtf8Roundtrip",
        b"forNameUnknownThrows",
        b"forNameIllegalThrows",
        b"isSupportedIllegalThrows",
        b"forNameNullThrows",
        b"stringNullCharsetThrows",
        b"getBytesNullCharsetThrows",
    ]
    u_he = "H\u00e9".encode("utf-8")
    u_e_acute = "\u00e9".encode("utf-8")
    u_xhe_y = "XH\u00e9Y".encode("utf-8")
    illegal_exc = b"Ljava/nio/charset/IllegalCharsetNameException;"
    unsupported_exc = b"Ljava/nio/charset/UnsupportedCharsetException;"
    npe = b"Ljava/lang/NullPointerException;"
    strings = [
        OBJECT,
        STRING,
        CHARSET,
        STANDARD_CHARSETS,
        BYTE_ARRAY,
        FLOW,
        SOURCE,
        illegal_exc,
        unsupported_exc,
        npe,
        b"<init>",
        b"equals",
        b"getBytes",
        b"forName",
        b"isSupported",
        b"defaultCharset",
        b"name",
        b"toString",
        b"UTF_8",
        b"ISO_8859_1",
        b"US_ASCII",
        b"UTF_16",
        b"UTF_16BE",
        b"UTF_16LE",
        b"UTF-8",
        b"US-ASCII",
        b"ISO-8859-1",
        b"UTF-16",
        b"UTF-16BE",
        b"UTF-16LE",
        b"utf8",
        b"latin1",
        b"no-such",
        b"bad name",
        b"x",
        u_he,
        u_e_acute,
        u_xhe_y,
        b"I",
        b"V",
        b"Z",
        b"L",
        b"VL",
        b"VLL",
        b"VLIIL",
        b"LL",
        b"ZL",
    ]
    strings += flow_methods
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            STRING,
            CHARSET,
            STANDARD_CHARSETS,
            BYTE_ARRAY,
            FLOW,
            illegal_exc,
            unsupported_exc,
            npe,
            b"I",
            b"V",
            b"Z",
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    init_void = (b"V", ())
    init_b_cs = (b"V", (BYTE_ARRAY, CHARSET))
    init_bii_cs = (b"V", (BYTE_ARRAY, b"I", b"I", CHARSET))
    getbytes_cs = (BYTE_ARRAY, (CHARSET,))
    getbytes_str = (BYTE_ARRAY, (STRING,))
    equals_proto = (b"Z", (OBJECT,))
    forname = (CHARSET, (STRING,))
    issupported = (b"Z", (STRING,))
    defaultcharset = (CHARSET, ())
    name_tostring = (STRING, ())
    int_void = (b"I", ())
    protos = [
        init_void,
        init_b_cs,
        init_bii_cs,
        getbytes_cs,
        getbytes_str,
        equals_proto,
        forname,
        issupported,
        defaultcharset,
        name_tostring,
        int_void,
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (STRING, b"<init>", init_b_cs),
        (STRING, b"<init>", init_bii_cs),
        (STRING, b"getBytes", getbytes_cs),
        (STRING, b"getBytes", getbytes_str),
        (STRING, b"equals", equals_proto),
        (CHARSET, b"forName", forname),
        (CHARSET, b"isSupported", issupported),
        (CHARSET, b"defaultCharset", defaultcharset),
        (CHARSET, b"name", name_tostring),
        (CHARSET, b"toString", name_tostring),
        (CHARSET, b"equals", equals_proto),
    ]
    method_defs += [(FLOW, name, int_void) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    field_defs = [
        (STANDARD_CHARSETS, b"UTF_8", CHARSET),
        (STANDARD_CHARSETS, b"ISO_8859_1", CHARSET),
        (STANDARD_CHARSETS, b"US_ASCII", CHARSET),
        (STANDARD_CHARSETS, b"UTF_16", CHARSET),
        (STANDARD_CHARSETS, b"UTF_16BE", CHARSET),
        (STANDARD_CHARSETS, b"UTF_16LE", CHARSET),
    ]
    field_defs.sort(key=lambda f: (T[f[0]], S[f[1]], T[f[2]]))
    F = {(cls, name): i for i, (cls, name, _type) in enumerate(field_defs)}

    S_INIT_B_CS = (STRING, b"<init>", init_b_cs)
    S_INIT_BII_CS = (STRING, b"<init>", init_bii_cs)
    S_GETBYTES_CS = (STRING, b"getBytes", getbytes_cs)
    S_GETBYTES_STR = (STRING, b"getBytes", getbytes_str)
    S_EQUALS = (STRING, b"equals", equals_proto)
    C_FORNAME = (CHARSET, b"forName", forname)
    C_ISSUPPORTED = (CHARSET, b"isSupported", issupported)
    C_DEFAULT = (CHARSET, b"defaultCharset", defaultcharset)
    C_NAME = (CHARSET, b"name", name_tostring)
    C_TOSTRING = (CHARSET, b"toString", name_tostring)
    C_EQUALS = (CHARSET, b"equals", equals_proto)

    def sget_object(reg, field_idx):
        return [0x62 | (reg << 8), field_idx & 0xFFFF]

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def std_name_check(field_name, expected):
        units = sget_object(0, F[(STANDARD_CHARSETS, field_name)])
        units += invoke(0x6E, [0], M[C_NAME]) + move_result_object(1)
        units += const_string(2, S[expected])
        units += invoke(0x6E, [1, 2], M[S_EQUALS]) + move_result(3) + ret(3)
        return units, 4, 0, 2, ()

    def for_name_alias(alias, expected):
        units = const_string(0, S[alias])
        units += invoke(0x71, [0], M[C_FORNAME]) + move_result_object(0)
        units += invoke(0x6E, [0], M[C_NAME]) + move_result_object(1)
        units += const_string(2, S[expected])
        units += invoke(0x6E, [1, 2], M[S_EQUALS]) + move_result(3) + ret(3)
        return units, 4, 0, 2, ()

    def is_supported_case(text):
        units = const_string(0, S[text])
        units += invoke(0x71, [0], M[C_ISSUPPORTED]) + move_result(1) + ret(1)
        return units, 2, 0, 1, ()

    def default_charset_name():
        units = invoke(0x71, [], M[C_DEFAULT]) + move_result_object(0)
        units += invoke(0x6E, [0], M[C_NAME]) + move_result_object(1)
        units += const_string(2, S[b"UTF-8"])
        units += invoke(0x6E, [1, 2], M[S_EQUALS]) + move_result(3) + ret(3)
        return units, 4, 0, 2, ()

    def charset_to_string():
        units = sget_object(0, F[(STANDARD_CHARSETS, b"ISO_8859_1")])
        units += invoke(0x6E, [0], M[C_TOSTRING]) + move_result_object(1)
        units += const_string(2, S[b"ISO-8859-1"])
        units += invoke(0x6E, [1, 2], M[S_EQUALS]) + move_result(3) + ret(3)
        return units, 4, 0, 2, ()

    def charset_equals_same():
        units = sget_object(0, F[(STANDARD_CHARSETS, b"UTF_8")])
        units += const_string(1, S[b"utf8"])
        units += invoke(0x71, [1], M[C_FORNAME]) + move_result_object(1)
        units += invoke(0x6E, [0, 1], M[C_EQUALS]) + move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def charset_equals_field(field_name):
        units = sget_object(0, F[(STANDARD_CHARSETS, b"UTF_8")])
        units += sget_object(1, F[(STANDARD_CHARSETS, field_name)])
        units += invoke(0x6E, [0, 1], M[C_EQUALS]) + move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def charset_equals_string():
        units = sget_object(0, F[(STANDARD_CHARSETS, b"UTF_8")])
        units += const_string(1, S[b"UTF-8"])
        units += invoke(0x6E, [0, 1], M[C_EQUALS]) + move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def string_bytes_name(text, charset_name, field_name):
        units = const_string(0, S[text])
        units += const_string(1, S[charset_name])
        units += invoke(0x6E, [0, 1], M[S_GETBYTES_STR]) + move_result_object(2)
        units += sget_object(3, F[(STANDARD_CHARSETS, field_name)])
        units += new_instance(4, T[STRING])
        units += invoke(0x70, [4, 2, 3], M[S_INIT_B_CS])
        units += const_string(5, S[text])
        units += invoke(0x6E, [4, 5], M[S_EQUALS]) + move_result(6) + ret(6)
        return units, 7, 0, 3, ()

    def string_bytes_range():
        units = const_string(0, S[u_xhe_y])
        units += const_string(1, S[b"ISO-8859-1"])
        units += invoke(0x6E, [0, 1], M[S_GETBYTES_STR]) + move_result_object(2)
        units += sget_object(3, F[(STANDARD_CHARSETS, b"ISO_8859_1")])
        units += new_instance(4, T[STRING])
        units += c4(5, 1) + c4(6, 2)
        units += invoke(0x70, [4, 2, 5, 6, 3], M[S_INIT_BII_CS])
        units += const_string(7, S[u_he])
        units += invoke(0x6E, [4, 7], M[S_EQUALS]) + move_result(8) + ret(8)
        return units, 9, 0, 5, ()

    def get_bytes_roundtrip(text, field_name):
        units = const_string(0, S[text])
        units += sget_object(1, F[(STANDARD_CHARSETS, field_name)])
        units += invoke(0x6E, [0, 1], M[S_GETBYTES_CS]) + move_result_object(2)
        units += new_instance(3, T[STRING])
        units += invoke(0x70, [3, 2, 1], M[S_INIT_B_CS])
        units += const_string(4, S[text])
        units += invoke(0x6E, [3, 4], M[S_EQUALS]) + move_result(5) + ret(5)
        return units, 6, 0, 3, ()

    def throws_after_invoke(units, exc_desc, regs):
        handler = len(units)
        units += move_exception(regs - 2) + instance_of(regs - 1, regs - 2, T[exc_desc])
        units += ret(regs - 1)
        return units, regs, 0, 1, [(0, handler, [(T[exc_desc], handler)], None)]

    def for_name_throws(text, exc_desc):
        units = const_string(0, S[text])
        units += invoke(0x71, [0], M[C_FORNAME])
        return throws_after_invoke(units, exc_desc, 3)

    def is_supported_throws(text, exc_desc):
        units = const_string(0, S[text])
        units += invoke(0x71, [0], M[C_ISSUPPORTED])
        return throws_after_invoke(units, exc_desc, 3)

    def for_name_null_throws():
        units = c4(0, 0)
        units += invoke(0x71, [0], M[C_FORNAME])
        return throws_after_invoke(units, npe, 3)

    def string_null_charset_throws():
        units = const_string(0, S[b"x"])
        units += const_string(1, S[b"UTF-8"])
        units += invoke(0x6E, [0, 1], M[S_GETBYTES_STR]) + move_result_object(2)
        units += new_instance(3, T[STRING])
        units += c4(4, 0)
        units += invoke(0x70, [3, 2, 4], M[S_INIT_B_CS])
        handler = len(units)
        units += move_exception(5) + instance_of(6, 5, T[npe]) + ret(6)
        return units, 7, 0, 3, [(0, handler, [(T[npe], handler)], None)]

    def get_bytes_null_charset_throws():
        units = const_string(0, S[b"x"])
        units += c4(1, 0)
        units += invoke(0x6E, [0, 1], M[S_GETBYTES_CS])
        handler = len(units)
        units += move_exception(2) + instance_of(3, 2, T[npe]) + ret(3)
        return units, 4, 0, 2, [(0, handler, [(T[npe], handler)], None)]

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"stdUtf8Name"): lambda: std_name_check(b"UTF_8", b"UTF-8"),
        (FLOW, b"stdAsciiName"): lambda: std_name_check(b"US_ASCII", b"US-ASCII"),
        (FLOW, b"stdLatin1Name"): lambda: std_name_check(b"ISO_8859_1", b"ISO-8859-1"),
        (FLOW, b"stdUtf16Name"): lambda: std_name_check(b"UTF_16", b"UTF-16"),
        (FLOW, b"stdUtf16BeName"): lambda: std_name_check(b"UTF_16BE", b"UTF-16BE"),
        (FLOW, b"stdUtf16LeName"): lambda: std_name_check(b"UTF_16LE", b"UTF-16LE"),
        (FLOW, b"forNameUtf8Alias"): lambda: for_name_alias(b"utf8", b"UTF-8"),
        (FLOW, b"forNameLatin1Alias"): lambda: for_name_alias(b"latin1", b"ISO-8859-1"),
        (FLOW, b"isSupportedYes"): lambda: is_supported_case(b"UTF-8"),
        (FLOW, b"isSupportedNo"): lambda: is_supported_case(b"no-such"),
        (FLOW, b"defaultCharsetName"): default_charset_name,
        (FLOW, b"charsetToString"): charset_to_string,
        (FLOW, b"charsetEqualsSame"): charset_equals_same,
        (FLOW, b"charsetEqualsDiff"): lambda: charset_equals_field(b"US_ASCII"),
        (FLOW, b"charsetEqualsNotCharset"): charset_equals_string,
        (FLOW, b"stringBytesLatin1"): lambda: string_bytes_name(u_he, b"ISO-8859-1", b"ISO_8859_1"),
        (FLOW, b"stringBytesUtf8"): lambda: string_bytes_name(u_e_acute, b"UTF-8", b"UTF_8"),
        (FLOW, b"stringBytesRange"): string_bytes_range,
        (FLOW, b"getBytesLatin1Roundtrip"): lambda: get_bytes_roundtrip(u_he, b"ISO_8859_1"),
        (FLOW, b"getBytesUtf8Roundtrip"): lambda: get_bytes_roundtrip(u_e_acute, b"UTF_8"),
        (FLOW, b"forNameUnknownThrows"): lambda: for_name_throws(b"no-such", unsupported_exc),
        (FLOW, b"forNameIllegalThrows"): lambda: for_name_throws(b"bad name", illegal_exc),
        (FLOW, b"isSupportedIllegalThrows"): lambda: is_supported_throws(b"bad name", illegal_exc),
        (FLOW, b"forNameNullThrows"): for_name_null_throws,
        (FLOW, b"stringNullCharsetThrows"): string_null_charset_throws,
        (FLOW, b"getBytesNullCharsetThrows"): get_bytes_null_charset_throws,
    }

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    field_ids_off = proto_ids_off + 12 * len(protos)
    method_ids_off = field_ids_off + 8 * len(field_defs)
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
        (0x0004, len(field_defs), field_ids_off),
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
    struct.pack_into("<I", header, 80, len(field_defs))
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
        def shorty_char(desc):
            if desc in (b"Z", b"B", b"C", b"S", b"I", b"J", b"F", b"D", b"V"):
                return desc
            if desc.startswith(b"L") or desc.startswith(b"["):
                return b"L"
            return desc[0:1]

        shorty = shorty_char(return_desc) + b"".join(shorty_char(p) for p in params)
        parameters_off = type_list_offsets.get((return_desc, params), 0)
        protos_blob += struct.pack("<III", S[shorty], T[return_desc], parameters_off)
    field_ids = b"".join(
        struct.pack("<HHI", T[cls], T[type_desc], S[name])
        for cls, name, type_desc in field_defs
    )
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
    body += (
        header
        + string_ids
        + type_ids
        + protos_blob
        + field_ids
        + methods_blob
        + class_defs_blob
    )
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
            f"FAIL: classes_charsetobj.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
