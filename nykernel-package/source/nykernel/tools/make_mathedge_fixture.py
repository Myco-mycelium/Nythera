#!/usr/bin/env python3
"""Build `userprog/classes_mathedge.dex`.

Proves java.lang.Math edge helpers in pure software:

    Lnyrqis/apk/MathEdgeFlow;
        ulpOne()I                ulp(1.0) == 2^-52
        ulpZero()I               ulp(0.0) == Double.MIN_VALUE
        ulpMax()I                ulp(Double.MAX_VALUE) == 2^971
        ulpNegInf()I             ulp(-Infinity) == -Infinity
        nextUpOne()I             nextUp(1.0) == 1.0 + 2^-52
        nextUpZero()I            nextUp(0.0) == Double.MIN_VALUE
        nextUpNegOne()I          nextUp(-1.0) == -1.0 + 2^-53
        nextUpNegInf()I          nextUp(-Infinity) == -Double.MAX_VALUE
        nextDownOne()I           nextDown(1.0) == 1.0 - 2^-53
        nextDownZero()I          nextDown(0.0) == -Double.MIN_VALUE
        nextDownNegOne()I        nextDown(-1.0) == -1.0 - 2^-52
        nextDownInf()I           nextDown(Infinity) == Double.MAX_VALUE
        nextAfterDoubleUp()I     nextAfter(1.0, 2.0) moves up
        nextAfterDoubleDown()I   nextAfter(1.0, 0.0) moves down
        nextAfterDoubleEqual()I  nextAfter(1.0, 1.0) == 1.0
        nextAfterZeroNeg()I      nextAfter(0.0, -1.0) == -Double.MIN_VALUE
        nextAfterNeg()I          nextAfter(-1.0, -2.0) moves away from zero
        ieeeRem5_3()I            IEEEremainder(5.0, 3.0) == -1.0
        ieeeRem7_3()I            IEEEremainder(7.0, 3.0) == 1.0
        ieeeRemNeg5_3()I         IEEEremainder(-5.0, 3.0) == 1.0
        ieeeRemTieEven()I        IEEEremainder(5.0, 2.0) == 1.0 (even quotient)
        ieeeRemTieOdd()I         IEEEremainder(7.0, 2.0) == -1.0 (even quotient)
        ieeeRemYInf()I           IEEEremainder(5.0, Infinity) == 5.0
        ulpFloatOne()I           ulp(1.0f) == 2^-23
        ulpFloatZero()I          ulp(0.0f) == Float.MIN_VALUE
        ulpFloatMax()I           ulp(Float.MAX_VALUE) == 2^104
        nextUpFloatOne()I        nextUp(1.0f) moves up one float
        nextUpFloatZero()I       nextUp(0.0f) == Float.MIN_VALUE
        nextUpFloatNegOne()I     nextUp(-1.0f) moves toward zero
        nextDownFloatOne()I      nextDown(1.0f) moves down one float
        nextDownFloatNegOne()I   nextDown(-1.0f) moves away from zero
        nextDownFloatInf()I      nextDown(Infinity) == Float.MAX_VALUE
        nextAfterFloatUp()I      nextAfter(1.0f, 2.0) moves up
        nextAfterFloatDown()I    nextAfter(1.0f, 0.0) moves down
        nextAfterFloatEqual()I   nextAfter(1.0f, 1.0) == 1.0f
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_mathedge.dex"

EXPECTED_SHA256 = "16b64d9e72cccd0a2c9783681bc305228908081e00cfdc69535114acf08c712f"
EXPECTED_SIZE = 3700

OBJECT = b"Ljava/lang/Object;"
MATH = b"Ljava/lang/Math;"
FLOW = b"Lnyrqis/apk/MathEdgeFlow;"
SOURCE = b"MathEdgeFlow.java"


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


def move_result(reg):
    return [0x0A | (reg << 8)]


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
    double_unary_cases = [
        (b"ulpOne", b"ulp", 0x3FF0000000000000, 0x3CB0000000000000),
        (b"ulpZero", b"ulp", 0x0000000000000000, 0x0000000000000001),
        (b"ulpMax", b"ulp", 0x7FEFFFFFFFFFFFFF, 0x7CA0000000000000),
        (b"ulpNegInf", b"ulp", 0xFFF0000000000000, 0xFFF0000000000000),
        (b"nextUpOne", b"nextUp", 0x3FF0000000000000, 0x3FF0000000000001),
        (b"nextUpZero", b"nextUp", 0x0000000000000000, 0x0000000000000001),
        (b"nextUpNegOne", b"nextUp", 0xBFF0000000000000, 0xBFEFFFFFFFFFFFFF),
        (b"nextUpNegInf", b"nextUp", 0xFFF0000000000000, 0xFFEFFFFFFFFFFFFF),
        (b"nextDownOne", b"nextDown", 0x3FF0000000000000, 0x3FEFFFFFFFFFFFFF),
        (b"nextDownZero", b"nextDown", 0x0000000000000000, 0x8000000000000001),
        (b"nextDownNegOne", b"nextDown", 0xBFF0000000000000, 0xBFF0000000000001),
        (b"nextDownInf", b"nextDown", 0x7FF0000000000000, 0x7FEFFFFFFFFFFFFF),
    ]
    double_binary_cases = [
        (b"nextAfterDoubleUp", b"nextAfter", 0x3FF0000000000000, 0x4000000000000000, 0x3FF0000000000001),
        (b"nextAfterDoubleDown", b"nextAfter", 0x3FF0000000000000, 0x0000000000000000, 0x3FEFFFFFFFFFFFFF),
        (b"nextAfterDoubleEqual", b"nextAfter", 0x3FF0000000000000, 0x3FF0000000000000, 0x3FF0000000000000),
        (b"nextAfterZeroNeg", b"nextAfter", 0x0000000000000000, 0xBFF0000000000000, 0x8000000000000001),
        (b"nextAfterNeg", b"nextAfter", 0xBFF0000000000000, 0xC000000000000000, 0xBFF0000000000001),
        (b"ieeeRem5_3", b"IEEEremainder", 0x4014000000000000, 0x4008000000000000, 0xBFF0000000000000),
        (b"ieeeRem7_3", b"IEEEremainder", 0x401C000000000000, 0x4008000000000000, 0x3FF0000000000000),
        (b"ieeeRemNeg5_3", b"IEEEremainder", 0xC014000000000000, 0x4008000000000000, 0x3FF0000000000000),
        (b"ieeeRemTieEven", b"IEEEremainder", 0x4014000000000000, 0x4000000000000000, 0x3FF0000000000000),
        (b"ieeeRemTieOdd", b"IEEEremainder", 0x401C000000000000, 0x4000000000000000, 0xBFF0000000000000),
        (b"ieeeRemYInf", b"IEEEremainder", 0x4014000000000000, 0x7FF0000000000000, 0x4014000000000000),
    ]
    float_unary_cases = [
        (b"ulpFloatOne", b"ulp", 0x3F800000, 0x34000000),
        (b"ulpFloatZero", b"ulp", 0x00000000, 0x00000001),
        (b"ulpFloatMax", b"ulp", 0x7F7FFFFF, 0x73800000),
        (b"nextUpFloatOne", b"nextUp", 0x3F800000, 0x3F800001),
        (b"nextUpFloatZero", b"nextUp", 0x00000000, 0x00000001),
        (b"nextUpFloatNegOne", b"nextUp", 0xBF800000, 0xBF7FFFFF),
        (b"nextDownFloatOne", b"nextDown", 0x3F800000, 0x3F7FFFFF),
        (b"nextDownFloatNegOne", b"nextDown", 0xBF800000, 0xBF800001),
        (b"nextDownFloatInf", b"nextDown", 0x7F800000, 0x7F7FFFFF),
    ]
    float_next_after_cases = [
        (b"nextAfterFloatUp", 0x3F800000, 0x4000000000000000, 0x3F800001),
        (b"nextAfterFloatDown", 0x3F800000, 0x0000000000000000, 0x3F7FFFFF),
        (b"nextAfterFloatEqual", 0x3F800000, 0x3FF0000000000000, 0x3F800000),
    ]
    math_double_unary = sorted({method for _, method, _, _ in double_unary_cases})
    math_double_binary = sorted({method for _, method, _, _, _ in double_binary_cases})
    math_float_unary = sorted({method for _, method, _, _ in float_unary_cases})
    flow_methods = (
        [b"<init>"]
        + [name for name, _, _, _ in double_unary_cases]
        + [name for name, _, _, _, _ in double_binary_cases]
        + [name for name, _, _, _ in float_unary_cases]
        + [name for name, _, _, _ in float_next_after_cases]
    )
    strings = [
        OBJECT,
        MATH,
        FLOW,
        SOURCE,
        b"<init>",
        b"D",
        b"F",
        b"I",
        b"V",
        b"DD",
        b"DDD",
        b"FF",
        b"FFD",
    ]
    for name in math_double_unary + math_double_binary + math_float_unary + [b"nextAfter"]:
        strings.append(name)
    strings += flow_methods
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted([OBJECT, MATH, FLOW, b"D", b"F", b"I", b"V"], key=lambda d: S[d])
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    init_proto = (b"V", ())
    int_proto = (b"I", ())
    d_unary = (b"D", (b"D",))
    d_binary = (b"D", (b"D", b"D"))
    f_unary = (b"F", (b"F",))
    f_next_after = (b"F", (b"F", b"D"))
    protos = [init_proto, int_proto, d_unary, d_binary, f_unary, f_next_after]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [(OBJECT, b"<init>", init_proto)]
    for name in sorted(set(math_double_unary) | set(math_float_unary)):
        if name in math_double_unary:
            method_defs.append((MATH, name, d_unary))
        if name in math_float_unary:
            method_defs.append((MATH, name, f_unary))
    for name in math_double_binary:
        method_defs.append((MATH, name, d_binary))
    method_defs.append((MATH, b"nextAfter", f_next_after))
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

    def double_unary_compare(x_bits, method, expected_bits):
        units = cwide(0, x_bits)
        units += invoke(0x71, [0, 1], M[(MATH, method, d_unary)])
        units += move_result_wide(2)
        units += cwide(4, expected_bits)
        units += cmpl(0x2F, 6, 2, 4)
        units += ret(6)
        return units, 7, 0, 2

    def double_binary_compare(x_bits, y_bits, method, expected_bits):
        units = cwide(0, x_bits)
        units += cwide(2, y_bits)
        units += invoke(0x71, [0, 1, 2, 3], M[(MATH, method, d_binary)])
        units += move_result_wide(4)
        units += cwide(6, expected_bits)
        units += cmpl(0x2F, 8, 4, 6)
        units += ret(8)
        return units, 9, 0, 4

    def float_unary_compare(x_bits, method, expected_bits):
        units = c32(0, x_bits)
        units += invoke(0x71, [0], M[(MATH, method, f_unary)])
        units += move_result(1)
        units += c32(2, expected_bits)
        units += cmpl(0x2D, 3, 1, 2)
        units += ret(3)
        return units, 4, 0, 1

    def float_next_after_compare(x_bits, y_bits, expected_bits):
        units = c32(0, x_bits)
        units += cwide(1, y_bits)
        units += invoke(0x71, [0, 1, 2], M[(MATH, b"nextAfter", f_next_after)])
        units += move_result(3)
        units += c32(4, expected_bits)
        units += cmpl(0x2D, 5, 3, 4)
        units += ret(5)
        return units, 6, 0, 3

    builders = {(FLOW, b"<init>"): init_builder}
    for name, method, x_bits, expected_bits in double_unary_cases:
        builders[(FLOW, name)] = lambda m=method, xb=x_bits, eb=expected_bits: double_unary_compare(xb, m, eb)
    for name, method, x_bits, y_bits, expected_bits in double_binary_cases:
        builders[(FLOW, name)] = lambda m=method, xb=x_bits, yb=y_bits, eb=expected_bits: double_binary_compare(xb, yb, m, eb)
    for name, method, x_bits, expected_bits in float_unary_cases:
        builders[(FLOW, name)] = lambda m=method, xb=x_bits, eb=expected_bits: float_unary_compare(xb, m, eb)
    for name, x_bits, y_bits, expected_bits in float_next_after_cases:
        builders[(FLOW, name)] = lambda xb=x_bits, yb=y_bits, eb=expected_bits: float_next_after_compare(xb, yb, eb)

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
            f"FAIL: classes_mathedge.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
