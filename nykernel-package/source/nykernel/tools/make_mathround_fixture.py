#!/usr/bin/env python3
"""Build `userprog/classes_mathround.dex`.

Proves the java.lang.Math float/double floor, ceil and round helpers:

    Lnyrqis/apk/MathRoundFlow;
        floorDouble()I         floor(-2.1) equals -3.0 (cmpl 0)
        floorFloat()I          floor(-2.5f) equals -3.0f (cmpl 0)
        ceilDouble()I          ceil(-2.1) equals -2.0 (cmpl 0)
        ceilFloat()I           ceil(2.1f) equals 3.0f (cmpl 0)
        ceilNegZero()J         ceil(-0.5) raw bits 0x8000000000000000
        roundDouble()J         round(2.5) -> 3
        roundDoubleNeg()J      round(-2.5) -> -2
        roundDoubleNaN()J      round(NaN) -> 0
        roundFloat()I          round(2.5f) -> 3
        roundFloatNeg()I       round(-0.5f) -> 0
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_mathround.dex"

EXPECTED_SHA256 = "713bbc3b4e6b99b1b85590e5d662c15d52901d8894192ec13930d0537a47f73d"
EXPECTED_SIZE = 1432

OBJECT = b"Ljava/lang/Object;"
MATH = b"Ljava/lang/Math;"
FLOW = b"Lnyrqis/apk/MathRoundFlow;"
SOURCE = b"MathRoundFlow.java"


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


def ret_wide(reg):
    return [0x11 | (reg << 8)]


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
        MATH,
        FLOW,
        SOURCE,
        b"<init>",
        b"floor",
        b"ceil",
        b"round",
        b"floorDouble",
        b"floorFloat",
        b"ceilDouble",
        b"ceilFloat",
        b"ceilNegZero",
        b"roundDouble",
        b"roundDoubleNeg",
        b"roundDoubleNaN",
        b"roundFloat",
        b"roundFloatNeg",
        b"F",
        b"D",
        b"I",
        b"J",
        b"V",
        b"FF",
        b"DD",
        b"IF",
        b"JD",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, MATH, FLOW, b"F", b"D", b"I", b"J", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"V", ()),
        (b"I", ()),
        (b"J", ()),
        (b"F", (b"F",)),
        (b"D", (b"D",)),
        (b"I", (b"F",)),
        (b"J", (b"D",)),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (MATH, b"floor", (b"F", (b"F",))),
        (MATH, b"floor", (b"D", (b"D",))),
        (MATH, b"ceil", (b"F", (b"F",))),
        (MATH, b"ceil", (b"D", (b"D",))),
        (MATH, b"round", (b"I", (b"F",))),
        (MATH, b"round", (b"J", (b"D",))),
        (FLOW, b"<init>", (b"V", ())),
        (FLOW, b"floorDouble", (b"I", ())),
        (FLOW, b"floorFloat", (b"I", ())),
        (FLOW, b"ceilDouble", (b"I", ())),
        (FLOW, b"ceilFloat", (b"I", ())),
        (FLOW, b"ceilNegZero", (b"J", ())),
        (FLOW, b"roundDouble", (b"J", ())),
        (FLOW, b"roundDoubleNeg", (b"J", ())),
        (FLOW, b"roundDoubleNaN", (b"J", ())),
        (FLOW, b"roundFloat", (b"I", ())),
        (FLOW, b"roundFloatNeg", (b"I", ())),
    ]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    def init_builder():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", (b"V", ()))]) + return_void(),
            1,
            1,
            1,
        )

    def units_float_unary(method, arg_bits, expect_bits):
        units = c32(0, arg_bits)
        units += invoke(0x71, [0], M[(MATH, method, (b"F", (b"F",)))])
        units += move_result(1)
        units += c32(2, expect_bits)
        units += cmpl(0x2D, 3, 1, 2)
        units += ret(3)
        return units, 4, 0, 1

    def units_double_unary(method, arg_bits, expect_bits):
        units = cwide(0, arg_bits)
        units += invoke(0x71, [0, 1], M[(MATH, method, (b"D", (b"D",)))])
        units += move_result_wide(2)
        units += cwide(4, expect_bits)
        units += cmpl(0x2F, 6, 2, 4)
        units += ret(6)
        return units, 7, 0, 2

    def units_ceil_neg_zero():
        units = cwide(0, 0xBFE0000000000000)
        units += invoke(0x71, [0, 1], M[(MATH, b"ceil", (b"D", (b"D",)))])
        units += move_result_wide(2)
        units += ret_wide(2)
        return units, 4, 0, 2

    def units_round_double(arg_bits):
        units = cwide(0, arg_bits)
        units += invoke(0x71, [0, 1], M[(MATH, b"round", (b"J", (b"D",)))])
        units += move_result_wide(2)
        units += ret_wide(2)
        return units, 4, 0, 2

    def units_round_float(arg_bits):
        units = c32(0, arg_bits)
        units += invoke(0x71, [0], M[(MATH, b"round", (b"I", (b"F",)))])
        units += move_result(1)
        units += ret(1)
        return units, 2, 0, 1

    builders = {
        (FLOW, b"<init>"): init_builder,
        (FLOW, b"floorDouble"): lambda: units_double_unary(b"floor", 0xC000CCCCCCCCCCCD, 0xC008000000000000),
        (FLOW, b"floorFloat"): lambda: units_float_unary(b"floor", 0xC0200000, 0xC0400000),
        (FLOW, b"ceilDouble"): lambda: units_double_unary(b"ceil", 0xC000CCCCCCCCCCCD, 0xC000000000000000),
        (FLOW, b"ceilFloat"): lambda: units_float_unary(b"ceil", 0x40066666, 0x40400000),
        (FLOW, b"ceilNegZero"): units_ceil_neg_zero,
        (FLOW, b"roundDouble"): lambda: units_round_double(0x4004000000000000),
        (FLOW, b"roundDoubleNeg"): lambda: units_round_double(0xC004000000000000),
        (FLOW, b"roundDoubleNaN"): lambda: units_round_double(0x7FF8000000000000),
        (FLOW, b"roundFloat"): lambda: units_round_float(0x40200000),
        (FLOW, b"roundFloatNeg"): lambda: units_round_float(0xBF000000),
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
            f"FAIL: classes_mathround.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
