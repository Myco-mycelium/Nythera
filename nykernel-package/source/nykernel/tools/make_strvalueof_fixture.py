#!/usr/bin/env python3
"""Build `userprog/classes_strvalueof.dex`.

Proves `String.valueOf(float)` and `String.valueOf(double)` produce Java
`Float.toString` / `Double.toString` text:

    Lnyrqis/apk/StrValueOfFlow;
        floatBasic()I        String.valueOf(1.5f).equals("1.5") == 1
        floatWhole()I        String.valueOf(2.0f).equals("2.0") == 1
        floatNegZero()I      String.valueOf(-0.0f).equals("-0.0") == 1
        floatSci()I          String.valueOf(1.0E7f).equals("1.0E7") == 1
        floatNaN()I          String.valueOf(Float.NaN).equals("NaN") == 1
        floatPosInf()I       String.valueOf(+Inf).equals("Infinity") == 1
        floatNegInf()I       String.valueOf(-Inf).equals("-Infinity") == 1
        floatSmall()I        String.valueOf(0.0001f).equals("1.0E-4") == 1
        floatPrecision()I    String.valueOf(0.1f).equals("0.1") == 1
        doubleBasic()I       String.valueOf(123.5).equals("123.5") == 1
        doubleWhole()I       String.valueOf(2.0).equals("2.0") == 1
        doubleNegZero()I     String.valueOf(-0.0).equals("-0.0") == 1
        doubleSci()I         String.valueOf(1.0E7).equals("1.0E7") == 1
        doubleSmall()I       String.valueOf(0.0001).equals("1.0E-4") == 1
        doubleNaN()I         String.valueOf(Double.NaN).equals("NaN") == 1
        doublePosInf()I      String.valueOf(+Inf).equals("Infinity") == 1
        doubleNegInf()I      String.valueOf(-Inf).equals("-Infinity") == 1
        doublePi()I          String.valueOf(Math.PI).equals("3.141592653589793") == 1
        doubleRoundTrip()I   String.valueOf(1.2345678901234567).equals(...) == 1
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_strvalueof.dex"

EXPECTED_SHA256 = "07b79cce7f347a91de818028b4dfe09f483d0c559f6abcb9c525fba5d725fd37"
EXPECTED_SIZE = 2256

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
FLOW = b"Lnyrqis/apk/StrValueOfFlow;"
SOURCE = b"StrValueOfFlow.java"


def uleb(value):
    return dexfix.uleb128(value)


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
    float_cases = [
        (b"floatBasic", 0x3FC00000, b"1.5"),
        (b"floatWhole", 0x40000000, b"2.0"),
        (b"floatNegZero", 0x80000000, b"-0.0"),
        (b"floatSci", 0x4B189680, b"1.0E7"),
        (b"floatNaN", 0x7FC00000, b"NaN"),
        (b"floatPosInf", 0x7F800000, b"Infinity"),
        (b"floatNegInf", 0xFF800000, b"-Infinity"),
        (b"floatSmall", 0x38D1B717, b"1.0E-4"),
        (b"floatPrecision", 0x3DCCCCCD, b"0.1"),
    ]
    double_cases = [
        (b"doubleBasic", 0x405EE00000000000, b"123.5"),
        (b"doubleWhole", 0x4000000000000000, b"2.0"),
        (b"doubleNegZero", 0x8000000000000000, b"-0.0"),
        (b"doubleSci", 0x416312D000000000, b"1.0E7"),
        (b"doubleSmall", 0x3F1A36E2EB1C432D, b"1.0E-4"),
        (b"doubleNaN", 0x7FF8000000000000, b"NaN"),
        (b"doublePosInf", 0x7FF0000000000000, b"Infinity"),
        (b"doubleNegInf", 0xFFF0000000000000, b"-Infinity"),
        (b"doublePi", 0x400921FB54442D18, b"3.141592653589793"),
        (
            b"doubleRoundTrip",
            0x3FF3C0CA428C59FB,
            b"1.2345678901234567",
        ),
    ]
    flow_methods = [b"<init>"] + [name for name, _, _ in float_cases + double_cases]
    strings = [
        OBJECT,
        STRING,
        FLOW,
        SOURCE,
        b"valueOf",
        b"equals",
        b"F",
        b"D",
        b"Z",
        b"I",
        b"V",
        b"L",
        b"LF",
        b"LD",
        b"ZL",
    ]
    for _, _, expected in float_cases + double_cases:
        strings.append(expected)
    strings += flow_methods
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, STRING, FLOW, b"F", b"D", b"Z", b"I", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    init_proto = (b"V", ())
    int_proto = (b"I", ())
    value_float = (STRING, (b"F",))
    value_double = (STRING, (b"D",))
    equals_proto = (b"Z", (OBJECT,))

    protos = [init_proto, int_proto, value_float, value_double, equals_proto]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", init_proto),
        (STRING, b"valueOf", value_float),
        (STRING, b"valueOf", value_double),
        (STRING, b"equals", equals_proto),
    ]
    for name in flow_methods:
        method_defs.append((FLOW, name, int_proto))
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    def init_builder():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_proto)]) + return_void(),
            1,
            1,
            1,
        )

    def float_equals(bits, expected):
        units = c32(0, bits)
        units += invoke(0x71, [0], M[(STRING, b"valueOf", value_float)])
        units += move_result_object(1)
        units += const_string(2, S[expected])
        units += invoke(0x6E, [1, 2], M[(STRING, b"equals", equals_proto)])
        units += move_result(3) + ret(3)
        return units, 4, 0, 2

    def double_equals(bits, expected):
        units = cwide(0, bits)
        units += invoke(0x71, [0, 1], M[(STRING, b"valueOf", value_double)])
        units += move_result_object(2)
        units += const_string(3, S[expected])
        units += invoke(0x6E, [2, 3], M[(STRING, b"equals", equals_proto)])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2

    builders = {(FLOW, b"<init>"): init_builder}
    for name, bits, expected in float_cases:
        builders[(FLOW, name)] = lambda bits=bits, expected=expected: float_equals(
            bits, expected
        )
    for name, bits, expected in double_cases:
        builders[(FLOW, name)] = lambda bits=bits, expected=expected: double_equals(
            bits, expected
        )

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
            f"FAIL: classes_strvalueof.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
