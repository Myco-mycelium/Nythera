#!/usr/bin/env python3
"""Build `userprog/classes_mathsoft.dex`.

Proves the java.lang.Math software transcendental helpers:

    Lnyrqis/apk/MathSoftFlow;
        expZero()I       exp(0.0) equals 1.0
        expOne()I        exp(1.0) equals 2.718281828459045
        expNegInf()I     exp(-Infinity) equals 0.0
        logOne()I        log(1.0) equals 0.0
        logTwo()I        log(2.0) equals 0.6931471805599453
        log10Thousand()I log10(1000.0) equals 3.0
        log10Ten()I      log10(10.0) equals 1.0
        sinZero()I       sin(0.0) equals 0.0
        sinOne()I        sin(1.0) equals 0.8414709848078965
        cosZero()I       cos(0.0) equals 1.0
        cosPi()I         cos(PI) equals -1.0
        tanOne()I        tan(1.0) equals 1.5574077246549023
        tanZero()I       tan(0.0) equals 0.0
        asinHalf()I      asin(0.5) equals 0.5235987755982989
        acosHalf()I      acos(0.5) equals 1.0471975511965979
        asinOne()I       asin(1.0) equals PI/2
        atanOne()I       atan(1.0) equals PI/4
        sinhOne()I       sinh(1.0) equals 1.1752011936438014
        coshOne()I       cosh(1.0) equals 1.5430806348152437
        tanhOne()I       tanh(1.0) equals 0.7615941559557649
        tanhInf()I       tanh(Infinity) equals 1.0
        expm1Zero()I     expm1(0.0) equals 0.0
        log1pOne()I      log1p(1.0) equals log(2.0)
        cbrt27()I        cbrt(27.0) equals 3.0
        cbrtNeg8()I      cbrt(-8.0) equals -2.0
        toRadians()I     toRadians(180.0) equals PI
        toDegrees()I     toDegrees(PI) equals 180.0
        pow2_10()I       pow(2.0, 10.0) equals 1024.0
        pow2_05()I       pow(2.0, 0.5) equals sqrt(2.0)
        powNegBase()I    pow(-2.0, 3.0) equals -8.0
        powEven()I       pow(-2.0, 2.0) equals 4.0
        atan2_3_4()I     atan2(3.0, 4.0) equals 0.6435011087932844
        atan2_1_0()I     atan2(1.0, 0.0) equals PI/2
        atan2_0_neg1()I  atan2(0.0, -1.0) equals PI
        hypot34()I       hypot(3.0, 4.0) equals 5.0
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_mathsoft.dex"

EXPECTED_SHA256 = "63669366f20a7e1e99411331fa8ff33a4f08a23bc73cf8b5b845107311bce608"
EXPECTED_SIZE = 3688

OBJECT = b"Ljava/lang/Object;"
MATH = b"Ljava/lang/Math;"
FLOW = b"Lnyrqis/apk/MathSoftFlow;"
SOURCE = b"MathSoftFlow.java"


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


def cmpl(opcode, dst, left, right):
    return [opcode | (dst << 8), left | (right << 8)]


def move_result_wide(reg):
    return [0x0B | (reg << 8)]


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
    PI = 0x400921FB54442D18
    PI_2 = 0x3FF921FB54442D18
    PI_4 = 0x3FE921FB54442D18
    unary_cases = [
        (b"expZero", b"exp", 0x0000000000000000, 0x3FF0000000000000),
        (b"expOne", b"exp", 0x3FF0000000000000, 0x4005BF0A8B145769),
        (b"expNegInf", b"exp", 0xFFF0000000000000, 0x0000000000000000),
        (b"logOne", b"log", 0x3FF0000000000000, 0x0000000000000000),
        (b"logTwo", b"log", 0x4000000000000000, 0x3FE62E42FEFA39EF),
        (b"log10Thousand", b"log10", 0x408F400000000000, 0x4008000000000000),
        (b"log10Ten", b"log10", 0x4024000000000000, 0x3FF0000000000000),
        (b"sinZero", b"sin", 0x0000000000000000, 0x0000000000000000),
        (b"sinOne", b"sin", 0x3FF0000000000000, 0x3FEAED548F090CEE),
        (b"cosZero", b"cos", 0x0000000000000000, 0x3FF0000000000000),
        (b"cosPi", b"cos", PI, 0xBFF0000000000000),
        (b"tanOne", b"tan", 0x3FF0000000000000, 0x3FF8EB245CBEE3A6),
        (b"tanZero", b"tan", 0x0000000000000000, 0x0000000000000000),
        (b"asinHalf", b"asin", 0x3FE0000000000000, 0x3FE0C152382D7366),
        (b"acosHalf", b"acos", 0x3FE0000000000000, 0x3FF0C152382D7366),
        (b"asinOne", b"asin", 0x3FF0000000000000, PI_2),
        (b"atanOne", b"atan", 0x3FF0000000000000, PI_4),
        (b"sinhOne", b"sinh", 0x3FF0000000000000, 0x3FF2CD9FC44EB982),
        (b"coshOne", b"cosh", 0x3FF0000000000000, 0x3FF8B07551D9F550),
        (b"tanhOne", b"tanh", 0x3FF0000000000000, 0x3FE85EFAB514F394),
        (b"tanhInf", b"tanh", 0x7FF0000000000000, 0x3FF0000000000000),
        (b"expm1Zero", b"expm1", 0x0000000000000000, 0x0000000000000000),
        (b"log1pOne", b"log1p", 0x3FF0000000000000, 0x3FE62E42FEFA39EF),
        (b"cbrt27", b"cbrt", 0x403B000000000000, 0x4008000000000000),
        (b"cbrtNeg8", b"cbrt", 0xC020000000000000, 0xC000000000000000),
        (b"toRadians", b"toRadians", 0x4066800000000000, PI),
        (b"toDegrees", b"toDegrees", PI, 0x4066800000000000),
    ]
    binary_cases = [
        (b"pow2_10", b"pow", 0x4000000000000000, 0x4024000000000000, 0x4090000000000000),
        (b"pow2_05", b"pow", 0x4000000000000000, 0x3FE0000000000000, 0x3FF6A09E667F3BCD),
        (b"powNegBase", b"pow", 0xC000000000000000, 0x4008000000000000, 0xC020000000000000),
        (b"powEven", b"pow", 0xC000000000000000, 0x4000000000000000, 0x4010000000000000),
        (b"atan2_3_4", b"atan2", 0x4008000000000000, 0x4010000000000000, 0x3FE4978FA3269EE1),
        (b"atan2_1_0", b"atan2", 0x3FF0000000000000, 0x0000000000000000, PI_2),
        (b"atan2_0_neg1", b"atan2", 0x0000000000000000, 0xBFF0000000000000, PI),
        (b"hypot34", b"hypot", 0x4008000000000000, 0x4010000000000000, 0x4014000000000000),
    ]
    math_unary = sorted({method for _, method, _, _ in unary_cases})
    math_binary = sorted({method for _, method, _, _, _ in binary_cases})
    flow_methods = (
        [b"<init>"]
        + [name for name, _, _, _ in unary_cases]
        + [name for name, _, _, _, _ in binary_cases]
    )
    strings = [
        OBJECT,
        MATH,
        FLOW,
        SOURCE,
        b"<init>",
        b"D",
        b"I",
        b"V",
        b"DD",
        b"DDD",
    ]
    for name in math_unary + math_binary:
        strings.append(name)
    strings += flow_methods
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted([OBJECT, MATH, FLOW, b"D", b"I", b"V"], key=lambda d: S[d])
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    init_proto = (b"V", ())
    int_proto = (b"I", ())
    unary_proto = (b"D", (b"D",))
    binary_proto = (b"D", (b"D", b"D"))
    protos = [init_proto, int_proto, unary_proto, binary_proto]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [(OBJECT, b"<init>", init_proto)]
    for name in math_unary:
        method_defs.append((MATH, name, unary_proto))
    for name in math_binary:
        method_defs.append((MATH, name, binary_proto))
    for name in flow_methods:
        method_defs.append((FLOW, name, init_proto if name == b"<init>" else int_proto))
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    def init_builder():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_proto)]) + return_void(),
            1,
            1,
            1,
        )

    def unary_compare(x_bits, method, expected_bits):
        units = cwide(0, x_bits)
        units += invoke(0x71, [0, 1], M[(MATH, method, unary_proto)])
        units += move_result_wide(2)
        units += cwide(4, expected_bits)
        units += cmpl(0x2F, 6, 2, 4)
        units += ret(6)
        return units, 7, 0, 2

    def binary_compare(x_bits, y_bits, method, expected_bits):
        units = cwide(0, x_bits)
        units += cwide(2, y_bits)
        units += invoke(0x71, [0, 1, 2, 3], M[(MATH, method, binary_proto)])
        units += move_result_wide(4)
        units += cwide(6, expected_bits)
        units += cmpl(0x2F, 8, 4, 6)
        units += ret(8)
        return units, 9, 0, 4

    builders = {(FLOW, b"<init>"): init_builder}
    for name, method, x_bits, expected_bits in unary_cases:
        builders[(FLOW, name)] = lambda m=method, xb=x_bits, eb=expected_bits: unary_compare(xb, m, eb)
    for name, method, x_bits, y_bits, expected_bits in binary_cases:
        builders[(FLOW, name)] = lambda m=method, xb=x_bits, yb=y_bits, eb=expected_bits: binary_compare(xb, yb, m, eb)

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
            f"FAIL: classes_mathsoft.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
