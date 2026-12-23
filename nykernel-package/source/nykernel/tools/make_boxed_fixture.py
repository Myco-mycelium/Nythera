#!/usr/bin/env python3
"""Build `userprog/classes_boxed.dex`.

Proves the boxed java.lang.Integer, Long and Boolean wrapper bridges:

    Lnyrqis/apk/BoxedFlow;
        intRoundTrip()I       Integer.valueOf(42).intValue() -> 42
        intToStringLen()I     Integer.valueOf(-123).toString().length() -> 4
        intEquals()I          Integer.valueOf(42).equals(Integer.valueOf(42)) -> 1
        intNotEquals()I       Integer.valueOf(42).equals(Integer.valueOf(43)) -> 0
        intHash()I            Integer.valueOf(-5).hashCode() -> -5
        intCtor()I            new Integer(55).intValue() -> 55
        intCompare()I         Integer.valueOf(7).compareTo(Integer.valueOf(9)) -> -1
        longRoundTrip()I      Long.valueOf(5000000000L).longValue() text equals "5000000000"
        longToStringLen()I    Long.valueOf(-1234567890123L).toString().length() -> 14
        longEquals()I         Long.valueOf(9L).equals(Long.valueOf(9L)) -> 1
        boolValue()I          Boolean.valueOf(true).booleanValue() -> 1
        boolFalse()I          Boolean.valueOf(false).booleanValue() -> 0
        boolEquals()I         Boolean.valueOf(true).equals(Boolean.valueOf(true)) -> 1
        boolCross()I          Boolean.valueOf(true).equals(Integer.valueOf(1)) -> 0
        boolCtor()I           new Boolean(true).booleanValue() -> 1
        stringValueOfBoxed()I String.valueOf(Integer.valueOf(42)).equals("42") -> 1
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_boxed.dex"

EXPECTED_SHA256 = "168e7b7bb6c816041176dc7949db699b69eed29a4b4c1870457e9ce055d43b12"
EXPECTED_SIZE = 2508

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
INTEGER = b"Ljava/lang/Integer;"
LONG = b"Ljava/lang/Long;"
BOOLEAN = b"Ljava/lang/Boolean;"
FLOW = b"Lnyrqis/apk/BoxedFlow;"
SOURCE = b"BoxedFlow.java"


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


def const4(reg, imm):
    return [0x12 | (reg << 8) | ((imm & 0xF) << 12)]


def const16(reg, imm):
    return [0x13 | (reg << 8), imm & 0xFFFF]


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


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_result_wide(reg):
    return [0x0B | (reg << 8)]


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


def code_item(units, regs, ins, outs, tries=()):
    insns_size = len(units)
    item = bytearray(struct.pack("<HHHHII", regs, ins, outs, len(tries), 0, insns_size))
    for unit in units:
        item += struct.pack("<H", unit)
    return bytes(item)


def build_dex() -> bytes:
    strings = [
        OBJECT,
        STRING,
        INTEGER,
        LONG,
        BOOLEAN,
        FLOW,
        SOURCE,
        b"<init>",
        b"valueOf",
        b"intValue",
        b"longValue",
        b"booleanValue",
        b"toString",
        b"equals",
        b"hashCode",
        b"compareTo",
        b"length",
        b"intRoundTrip",
        b"intToStringLen",
        b"intEquals",
        b"intNotEquals",
        b"intHash",
        b"intCtor",
        b"intCompare",
        b"longRoundTrip",
        b"longToStringLen",
        b"longEquals",
        b"boolValue",
        b"boolFalse",
        b"boolEquals",
        b"boolCross",
        b"boolCtor",
        b"stringValueOfBoxed",
        b"LI",
        b"VI",
        b"I",
        b"L",
        b"LJ",
        b"VJ",
        b"J",
        b"LZ",
        b"VZ",
        b"Z",
        b"ZL",
        b"IL",
        b"LL",
        b"V",
        b"5000000000",
        b"42",
        b"-1234567890123",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, STRING, INTEGER, LONG, BOOLEAN, FLOW, b"I", b"J", b"Z", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (INTEGER, (b"I",)),
        (LONG, (b"J",)),
        (BOOLEAN, (b"Z",)),
        (b"V", (b"I",)),
        (b"V", (b"J",)),
        (b"V", (b"Z",)),
        (b"I", ()),
        (b"J", ()),
        (b"Z", ()),
        (STRING, ()),
        (b"Z", (OBJECT,)),
        (b"I", (INTEGER,)),
        (STRING, (b"J",)),
        (b"I", (STRING,)),
        (STRING, (OBJECT,)),
        (b"V", ()),
    ]
    protos = list(dict.fromkeys(protos))
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    value_of_i = (INTEGER, (b"I",))
    value_of_j = (LONG, (b"J",))
    value_of_z = (BOOLEAN, (b"Z",))
    int_init = (b"V", (b"I",))
    long_init = (b"V", (b"J",))
    bool_init = (b"V", (b"Z",))
    int_value = (b"I", ())
    long_value = (b"J", ())
    bool_value = (b"Z", ())
    to_string = (STRING, ())
    equals = (b"Z", (OBJECT,))
    hash_code = (b"I", ())
    int_compare = (b"I", (INTEGER,))
    long_to_string = (STRING, (b"J",))
    string_length = (b"I", ())
    string_equals = (b"Z", (OBJECT,))
    string_value_of = (STRING, (OBJECT,))

    flow_methods = [
        b"intRoundTrip",
        b"intToStringLen",
        b"intEquals",
        b"intNotEquals",
        b"intHash",
        b"intCtor",
        b"intCompare",
        b"longRoundTrip",
        b"longToStringLen",
        b"longEquals",
        b"boolValue",
        b"boolFalse",
        b"boolEquals",
        b"boolCross",
        b"boolCtor",
        b"stringValueOfBoxed",
    ]
    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (FLOW, b"<init>", (b"V", ())),
        (INTEGER, b"valueOf", value_of_i),
        (INTEGER, b"<init>", int_init),
        (INTEGER, b"intValue", int_value),
        (INTEGER, b"toString", to_string),
        (INTEGER, b"equals", equals),
        (INTEGER, b"hashCode", hash_code),
        (INTEGER, b"compareTo", int_compare),
        (LONG, b"valueOf", value_of_j),
        (LONG, b"<init>", long_init),
        (LONG, b"longValue", long_value),
        (LONG, b"toString", to_string),
        (LONG, b"toString", long_to_string),
        (LONG, b"equals", equals),
        (LONG, b"hashCode", hash_code),
        (BOOLEAN, b"valueOf", value_of_z),
        (BOOLEAN, b"<init>", bool_init),
        (BOOLEAN, b"booleanValue", bool_value),
        (BOOLEAN, b"toString", to_string),
        (BOOLEAN, b"equals", equals),
        (STRING, b"length", string_length),
        (STRING, b"equals", string_equals),
        (STRING, b"valueOf", string_value_of),
    ]
    method_defs += [(FLOW, name, (b"I", ())) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", (b"V", ()))]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def units_int_roundtrip():
        units = const16(0, 42)
        units += invoke(0x71, [0], M[(INTEGER, b"valueOf", value_of_i)])
        units += move_result_object(1)
        units += invoke(0x6E, [1], M[(INTEGER, b"intValue", int_value)])
        units += move_result(2) + ret(2)
        return units, 3, 0, 1, ()

    def units_int_to_string_len():
        units = const16(0, -123)
        units += invoke(0x71, [0], M[(INTEGER, b"valueOf", value_of_i)])
        units += move_result_object(1)
        units += invoke(0x6E, [1], M[(INTEGER, b"toString", to_string)])
        units += move_result_object(2)
        units += invoke(0x6E, [2], M[(STRING, b"length", string_length)])
        units += move_result(3) + ret(3)
        return units, 4, 0, 1, ()

    def units_int_equals(a, b):
        units = const16(0, a)
        units += invoke(0x71, [0], M[(INTEGER, b"valueOf", value_of_i)])
        units += move_result_object(1)
        units += const16(2, b)
        units += invoke(0x71, [2], M[(INTEGER, b"valueOf", value_of_i)])
        units += move_result_object(3)
        units += invoke(0x6E, [1, 3], M[(INTEGER, b"equals", equals)])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2, ()

    def units_int_hash():
        units = const16(0, -5)
        units += invoke(0x71, [0], M[(INTEGER, b"valueOf", value_of_i)])
        units += move_result_object(1)
        units += invoke(0x6E, [1], M[(INTEGER, b"hashCode", hash_code)])
        units += move_result(2) + ret(2)
        return units, 3, 0, 1, ()

    def units_int_ctor():
        units = new_instance(0, T[INTEGER])
        units += const16(1, 55)
        units += invoke(0x70, [0, 1], M[(INTEGER, b"<init>", int_init)])
        units += invoke(0x6E, [0], M[(INTEGER, b"intValue", int_value)])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def units_int_compare(a, b):
        units = const16(0, a)
        units += invoke(0x71, [0], M[(INTEGER, b"valueOf", value_of_i)])
        units += move_result_object(1)
        units += const16(2, b)
        units += invoke(0x71, [2], M[(INTEGER, b"valueOf", value_of_i)])
        units += move_result_object(3)
        units += invoke(0x6E, [1, 3], M[(INTEGER, b"compareTo", int_compare)])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2, ()

    def units_long_roundtrip():
        units = cwide(0, 5000000000)
        units += invoke(0x71, [0, 1], M[(LONG, b"valueOf", value_of_j)])
        units += move_result_object(2)
        units += invoke(0x6E, [2], M[(LONG, b"longValue", long_value)])
        units += move_result_wide(3)
        units += invoke(0x71, [3, 4], M[(LONG, b"toString", long_to_string)])
        units += move_result_object(5)
        units += const_string(6, S[b"5000000000"])
        units += invoke(0x6E, [5, 6], M[(STRING, b"equals", string_equals)])
        units += move_result(7) + ret(7)
        return units, 8, 0, 2, ()

    def units_long_to_string_len():
        units = cwide(0, -1234567890123)
        units += invoke(0x71, [0, 1], M[(LONG, b"valueOf", value_of_j)])
        units += move_result_object(2)
        units += invoke(0x6E, [2], M[(LONG, b"toString", to_string)])
        units += move_result_object(3)
        units += invoke(0x6E, [3], M[(STRING, b"length", string_length)])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2, ()

    def units_long_equals():
        units = cwide(0, 9)
        units += invoke(0x71, [0, 1], M[(LONG, b"valueOf", value_of_j)])
        units += move_result_object(2)
        units += cwide(3, 9)
        units += invoke(0x71, [3, 4], M[(LONG, b"valueOf", value_of_j)])
        units += move_result_object(5)
        units += invoke(0x6E, [2, 5], M[(LONG, b"equals", equals)])
        units += move_result(6) + ret(6)
        return units, 7, 0, 2, ()

    def units_bool_value(imm):
        units = const4(0, imm)
        units += invoke(0x71, [0], M[(BOOLEAN, b"valueOf", value_of_z)])
        units += move_result_object(1)
        units += invoke(0x6E, [1], M[(BOOLEAN, b"booleanValue", bool_value)])
        units += move_result(2) + ret(2)
        return units, 3, 0, 1, ()

    def units_bool_equals():
        units = const4(0, 1)
        units += invoke(0x71, [0], M[(BOOLEAN, b"valueOf", value_of_z)])
        units += move_result_object(1)
        units += const4(2, 1)
        units += invoke(0x71, [2], M[(BOOLEAN, b"valueOf", value_of_z)])
        units += move_result_object(3)
        units += invoke(0x6E, [1, 3], M[(BOOLEAN, b"equals", equals)])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2, ()

    def units_bool_cross():
        units = const4(0, 1)
        units += invoke(0x71, [0], M[(BOOLEAN, b"valueOf", value_of_z)])
        units += move_result_object(1)
        units += const4(2, 1)
        units += invoke(0x71, [2], M[(INTEGER, b"valueOf", value_of_i)])
        units += move_result_object(3)
        units += invoke(0x6E, [1, 3], M[(BOOLEAN, b"equals", equals)])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2, ()

    def units_bool_ctor():
        units = new_instance(0, T[BOOLEAN])
        units += const4(1, 1)
        units += invoke(0x70, [0, 1], M[(BOOLEAN, b"<init>", bool_init)])
        units += invoke(0x6E, [0], M[(BOOLEAN, b"booleanValue", bool_value)])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def units_string_value_of_boxed():
        units = const16(0, 42)
        units += invoke(0x71, [0], M[(INTEGER, b"valueOf", value_of_i)])
        units += move_result_object(1)
        units += invoke(0x71, [1], M[(STRING, b"valueOf", string_value_of)])
        units += move_result_object(2)
        units += const_string(3, S[b"42"])
        units += invoke(0x6E, [2, 3], M[(STRING, b"equals", string_equals)])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2, ()

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"intRoundTrip"): units_int_roundtrip,
        (FLOW, b"intToStringLen"): units_int_to_string_len,
        (FLOW, b"intEquals"): lambda: units_int_equals(42, 42),
        (FLOW, b"intNotEquals"): lambda: units_int_equals(42, 43),
        (FLOW, b"intHash"): units_int_hash,
        (FLOW, b"intCtor"): units_int_ctor,
        (FLOW, b"intCompare"): lambda: units_int_compare(7, 9),
        (FLOW, b"longRoundTrip"): units_long_roundtrip,
        (FLOW, b"longToStringLen"): units_long_to_string_len,
        (FLOW, b"longEquals"): units_long_equals,
        (FLOW, b"boolValue"): lambda: units_bool_value(1),
        (FLOW, b"boolFalse"): lambda: units_bool_value(0),
        (FLOW, b"boolEquals"): units_bool_equals,
        (FLOW, b"boolCross"): units_bool_cross,
        (FLOW, b"boolCtor"): units_bool_ctor,
        (FLOW, b"stringValueOfBoxed"): units_string_value_of_boxed,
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
            if desc.startswith(b"L"):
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
            f"FAIL: classes_boxed.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
