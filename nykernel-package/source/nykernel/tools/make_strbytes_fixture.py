#!/usr/bin/env python3
"""Build `userprog/classes_strbytes.dex`.

Proves the java.lang.String constructor and byte/char conversion bridges:

    Lnyrqis/apk/StrBytesFlow;
        emptyCtor()I          new String().length() -> 0
        charArrayCtor()I      new String(char[]{'a','b','c'}).length() -> 3
        stringCtor()I         new String("abc").equals("abc") -> 1
        bytesRoundTrip()I     new String("hi".getBytes()).equals("hi") -> 1
        bytesCtor()I          new String(byte[]{'o','k'}).equals("ok") -> 1
        getBytesLen()I        "abc".getBytes().length -> 3
        charArrayText()I      new String("xyz".toCharArray()).equals("xyz") -> 1
        valueOfChars()I       String.valueOf(char[]{'a','b'}).equals("ab") -> 1
        comparePrefix()I      "apple".compareTo("apples") -> -1
        compareDiff()I        "banana".compareTo("apple") -> 1
        utf8Len()I            "é".getBytes().length -> 2
        utf8RoundTrip()I      new String("é".getBytes()).equals("é") -> 1
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_strbytes.dex"

EXPECTED_SHA256 = "e665c28123121b7ddf702eb3723d4a62c253b973d8f60d5ce1b2ee5c2d001261"
EXPECTED_SIZE = 1896

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
BYTE_ARRAY = b"[B"
CHAR_ARRAY = b"[C"
FLOW = b"Lnyrqis/apk/StrBytesFlow;"
SOURCE = b"StrBytesFlow.java"
E_ACUTE = b"\xc3\xa9"


def uleb(value):
    return dexfix.uleb128(value)


def const4(reg, imm):
    return [0x12 | (reg << 8) | ((imm & 0xF) << 12)]


def const16(reg, imm):
    return [0x13 | (reg << 8), imm & 0xFFFF]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx & 0xFFFF]


def array_length(dst, array_reg):
    return [0x21 | (dst << 8) | (array_reg << 12)]


def aput(value_reg, array_reg, index_reg, opcode):
    return [opcode | (value_reg << 8), array_reg | (index_reg << 8)]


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


def code_item(units, regs, ins, outs):
    insns_size = len(units)
    item = bytearray(struct.pack("<HHHHII", regs, ins, outs, 0, 0, insns_size))
    for unit in units:
        item += struct.pack("<H", unit)
    return bytes(item)


def build_dex() -> bytes:
    strings = [
        OBJECT,
        STRING,
        BYTE_ARRAY,
        CHAR_ARRAY,
        FLOW,
        SOURCE,
        b"<init>",
        b"getBytes",
        b"toCharArray",
        b"compareTo",
        b"valueOf",
        b"length",
        b"equals",
        b"emptyCtor",
        b"charArrayCtor",
        b"stringCtor",
        b"bytesRoundTrip",
        b"bytesCtor",
        b"getBytesLen",
        b"charArrayText",
        b"valueOfChars",
        b"comparePrefix",
        b"compareDiff",
        b"utf8Len",
        b"utf8RoundTrip",
        b"V",
        b"VL",
        b"L",
        b"IL",
        b"LL",
        b"I",
        b"ZL",
        b"Z",
        b"abc",
        b"hi",
        b"ok",
        b"xyz",
        b"apple",
        b"apples",
        b"banana",
        b"ab",
        E_ACUTE,
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, STRING, BYTE_ARRAY, CHAR_ARRAY, FLOW, b"I", b"Z", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"V", ()),
        (b"V", (STRING,)),
        (b"V", (CHAR_ARRAY,)),
        (b"V", (BYTE_ARRAY,)),
        (BYTE_ARRAY, ()),
        (CHAR_ARRAY, ()),
        (b"I", (STRING,)),
        (STRING, (CHAR_ARRAY,)),
        (b"I", ()),
        (b"Z", (OBJECT,)),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    init_void = (b"V", ())
    init_string = (b"V", (STRING,))
    init_chars = (b"V", (CHAR_ARRAY,))
    init_bytes = (b"V", (BYTE_ARRAY,))
    get_bytes = (BYTE_ARRAY, ())
    to_chars = (CHAR_ARRAY, ())
    compare_to = (b"I", (STRING,))
    value_of_chars = (STRING, (CHAR_ARRAY,))
    string_length = (b"I", ())
    string_equals = (b"Z", (OBJECT,))

    flow_methods = [
        b"emptyCtor",
        b"charArrayCtor",
        b"stringCtor",
        b"bytesRoundTrip",
        b"bytesCtor",
        b"getBytesLen",
        b"charArrayText",
        b"valueOfChars",
        b"comparePrefix",
        b"compareDiff",
        b"utf8Len",
        b"utf8RoundTrip",
    ]
    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (STRING, b"<init>", init_void),
        (STRING, b"<init>", init_string),
        (STRING, b"<init>", init_chars),
        (STRING, b"<init>", init_bytes),
        (STRING, b"getBytes", get_bytes),
        (STRING, b"toCharArray", to_chars),
        (STRING, b"compareTo", compare_to),
        (STRING, b"valueOf", value_of_chars),
        (STRING, b"length", string_length),
        (STRING, b"equals", string_equals),
    ]
    method_defs += [(FLOW, name, (b"I", ())) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
        )

    def units_empty_ctor():
        units = new_instance(0, T[STRING])
        units += invoke(0x70, [0], M[(STRING, b"<init>", init_void)])
        units += invoke(0x6E, [0], M[(STRING, b"length", string_length)])
        units += move_result(1) + ret(1)
        return units, 2, 0, 1

    def units_char_array_ctor():
        units = const4(1, 3)
        units += new_array(0, 1, T[CHAR_ARRAY])
        units += const16(2, 97) + const4(3, 0) + aput(2, 0, 3, 0x50)
        units += const16(4, 98) + const4(3, 1) + aput(4, 0, 3, 0x50)
        units += const16(5, 99) + const4(3, 2) + aput(5, 0, 3, 0x50)
        units += new_instance(6, T[STRING])
        units += invoke(0x70, [6, 0], M[(STRING, b"<init>", init_chars)])
        units += invoke(0x6E, [6], M[(STRING, b"length", string_length)])
        units += move_result(7) + ret(7)
        return units, 8, 0, 2

    def units_string_ctor():
        units = const_string(0, S[b"abc"])
        units += new_instance(1, T[STRING])
        units += invoke(0x70, [1, 0], M[(STRING, b"<init>", init_string)])
        units += const_string(2, S[b"abc"])
        units += invoke(0x6E, [1, 2], M[(STRING, b"equals", string_equals)])
        units += move_result(3) + ret(3)
        return units, 4, 0, 2

    def units_bytes_round_trip():
        units = const_string(0, S[b"hi"])
        units += invoke(0x6E, [0], M[(STRING, b"getBytes", get_bytes)])
        units += move_result_object(1)
        units += new_instance(2, T[STRING])
        units += invoke(0x70, [2, 1], M[(STRING, b"<init>", init_bytes)])
        units += const_string(3, S[b"hi"])
        units += invoke(0x6E, [2, 3], M[(STRING, b"equals", string_equals)])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2

    def units_bytes_ctor():
        units = const4(1, 2)
        units += new_array(0, 1, T[BYTE_ARRAY])
        units += const16(2, 111) + const4(3, 0) + aput(2, 0, 3, 0x4F)
        units += const16(4, 107) + const4(3, 1) + aput(4, 0, 3, 0x4F)
        units += new_instance(5, T[STRING])
        units += invoke(0x70, [5, 0], M[(STRING, b"<init>", init_bytes)])
        units += const_string(6, S[b"ok"])
        units += invoke(0x6E, [5, 6], M[(STRING, b"equals", string_equals)])
        units += move_result(7) + ret(7)
        return units, 8, 0, 2

    def units_get_bytes_len():
        units = const_string(0, S[b"abc"])
        units += invoke(0x6E, [0], M[(STRING, b"getBytes", get_bytes)])
        units += move_result_object(1)
        units += array_length(2, 1) + ret(2)
        return units, 3, 0, 1

    def units_char_array_text():
        units = const_string(0, S[b"xyz"])
        units += invoke(0x6E, [0], M[(STRING, b"toCharArray", to_chars)])
        units += move_result_object(1)
        units += new_instance(2, T[STRING])
        units += invoke(0x70, [2, 1], M[(STRING, b"<init>", init_chars)])
        units += const_string(3, S[b"xyz"])
        units += invoke(0x6E, [2, 3], M[(STRING, b"equals", string_equals)])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2

    def units_value_of_chars():
        units = const4(1, 2)
        units += new_array(0, 1, T[CHAR_ARRAY])
        units += const16(2, 97) + const4(3, 0) + aput(2, 0, 3, 0x50)
        units += const16(4, 98) + const4(3, 1) + aput(4, 0, 3, 0x50)
        units += invoke(0x71, [0], M[(STRING, b"valueOf", value_of_chars)])
        units += move_result_object(5)
        units += const_string(6, S[b"ab"])
        units += invoke(0x6E, [5, 6], M[(STRING, b"equals", string_equals)])
        units += move_result(7) + ret(7)
        return units, 8, 0, 2

    def units_compare(left, right):
        units = const_string(0, S[left])
        units += const_string(1, S[right])
        units += invoke(0x6E, [0, 1], M[(STRING, b"compareTo", compare_to)])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2

    def units_utf8_len():
        units = const_string(0, S[E_ACUTE])
        units += invoke(0x6E, [0], M[(STRING, b"getBytes", get_bytes)])
        units += move_result_object(1)
        units += array_length(2, 1) + ret(2)
        return units, 3, 0, 1

    def units_utf8_round_trip():
        units = const_string(0, S[E_ACUTE])
        units += invoke(0x6E, [0], M[(STRING, b"getBytes", get_bytes)])
        units += move_result_object(1)
        units += new_instance(2, T[STRING])
        units += invoke(0x70, [2, 1], M[(STRING, b"<init>", init_bytes)])
        units += const_string(3, S[E_ACUTE])
        units += invoke(0x6E, [2, 3], M[(STRING, b"equals", string_equals)])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"emptyCtor"): units_empty_ctor,
        (FLOW, b"charArrayCtor"): units_char_array_ctor,
        (FLOW, b"stringCtor"): units_string_ctor,
        (FLOW, b"bytesRoundTrip"): units_bytes_round_trip,
        (FLOW, b"bytesCtor"): units_bytes_ctor,
        (FLOW, b"getBytesLen"): units_get_bytes_len,
        (FLOW, b"charArrayText"): units_char_array_text,
        (FLOW, b"valueOfChars"): units_value_of_chars,
        (FLOW, b"comparePrefix"): lambda: units_compare(b"apple", b"apples"),
        (FLOW, b"compareDiff"): lambda: units_compare(b"banana", b"apple"),
        (FLOW, b"utf8Len"): units_utf8_len,
        (FLOW, b"utf8RoundTrip"): units_utf8_round_trip,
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
        units, regs, ins, outs = builders[(cls, name)]()
        item = code_item(units, regs, ins, outs)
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
            f"FAIL: classes_strbytes.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
