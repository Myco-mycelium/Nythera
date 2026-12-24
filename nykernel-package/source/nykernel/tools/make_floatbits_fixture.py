#!/usr/bin/env python3
"""Build `userprog/classes_floatbits.dex`.

Proves the java.lang.Float/Double bit and predicate helpers:

    Lnyrqis/apk/FloatBitsFlow;
        floatNaN()I               Float.isNaN(NaN) -> 1
        floatInfinite()I          Float.isInfinite(+Inf) -> 1
        floatFinite()I            Float.isFinite(NaN) -> 0
        floatToBits()I            Float.floatToIntBits(-2.5f) -> 0xC0200000
        floatToBitsCanon()I       Float.floatToIntBits(NaN payload) -> 0x7FC00000
        floatRawBits()I           Float.floatToRawIntBits(NaN payload) -> 0x7FA00000
        intToFloat()I             Float.intBitsToFloat(0x40200000) == 2.5f
        doubleToBits()J           Double.doubleToLongBits(-2.5) -> 0xC004000000000000
        doubleToBitsCanon()J      Double.doubleToLongBits(NaN payload) -> 0x7FF8000000000000
        doubleRawBits()J          Double.doubleToRawLongBits(NaN payload) -> 0x7FF0000000000001
        longToDouble()J           Double.longBitsToDouble(2.5 bits) -> 2.5 bits
        doubleNaN()I              Double.isNaN(NaN) -> 1
        floatCompareZero()I       Float.compare(-0.0f, 0.0f) -> -1
        doubleCompareNan()I       Double.compare(NaN, 1.0) -> 1
        doubleCompareNanNan()I    Double.compare(NaN, NaN) -> 0
        doubleHash()I             Double.hashCode(2.5) -> 0x40040000
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_floatbits.dex"

EXPECTED_SHA256 = "cec211b2091826ca16133f5c9841e1d79d714a10c5654a6f8c4462ebdecd5156"
EXPECTED_SIZE = 2224

OBJECT = b"Ljava/lang/Object;"
FLOAT = b"Ljava/lang/Float;"
DOUBLE = b"Ljava/lang/Double;"
FLOW = b"Lnyrqis/apk/FloatBitsFlow;"
SOURCE = b"FloatBitsFlow.java"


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
        FLOAT,
        DOUBLE,
        FLOW,
        SOURCE,
        b"<init>",
        b"isNaN",
        b"isInfinite",
        b"isFinite",
        b"floatToIntBits",
        b"floatToRawIntBits",
        b"intBitsToFloat",
        b"doubleToLongBits",
        b"doubleToRawLongBits",
        b"longBitsToDouble",
        b"compare",
        b"hashCode",
        b"floatNaN",
        b"floatInfinite",
        b"floatFinite",
        b"floatToBits",
        b"floatToBitsCanon",
        b"floatRawBits",
        b"intToFloat",
        b"doubleToBits",
        b"doubleToBitsCanon",
        b"doubleRawBits",
        b"longToDouble",
        b"doubleNaN",
        b"floatCompareZero",
        b"doubleCompareNan",
        b"doubleCompareNanNan",
        b"doubleHash",
        b"F",
        b"D",
        b"I",
        b"J",
        b"Z",
        b"V",
        b"ZF",
        b"IF",
        b"FI",
        b"IFF",
        b"ZD",
        b"JD",
        b"DJ",
        b"IDD",
        b"ID",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, FLOAT, DOUBLE, FLOW, b"F", b"D", b"I", b"J", b"Z", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"V", ()),
        (b"I", ()),
        (b"J", ()),
        (b"Z", (b"F",)),
        (b"I", (b"F",)),
        (b"F", (b"I",)),
        (b"I", (b"F", b"F")),
        (b"Z", (b"D",)),
        (b"J", (b"D",)),
        (b"D", (b"J",)),
        (b"I", (b"D", b"D")),
        (b"I", (b"D",)),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (FLOAT, b"isNaN", (b"Z", (b"F",))),
        (FLOAT, b"isInfinite", (b"Z", (b"F",))),
        (FLOAT, b"isFinite", (b"Z", (b"F",))),
        (FLOAT, b"floatToIntBits", (b"I", (b"F",))),
        (FLOAT, b"floatToRawIntBits", (b"I", (b"F",))),
        (FLOAT, b"intBitsToFloat", (b"F", (b"I",))),
        (FLOAT, b"compare", (b"I", (b"F", b"F"))),
        (DOUBLE, b"isNaN", (b"Z", (b"D",))),
        (DOUBLE, b"doubleToLongBits", (b"J", (b"D",))),
        (DOUBLE, b"doubleToRawLongBits", (b"J", (b"D",))),
        (DOUBLE, b"longBitsToDouble", (b"D", (b"J",))),
        (DOUBLE, b"compare", (b"I", (b"D", b"D"))),
        (DOUBLE, b"hashCode", (b"I", (b"D",))),
        (FLOW, b"<init>", (b"V", ())),
        (FLOW, b"floatNaN", (b"I", ())),
        (FLOW, b"floatInfinite", (b"I", ())),
        (FLOW, b"floatFinite", (b"I", ())),
        (FLOW, b"floatToBits", (b"I", ())),
        (FLOW, b"floatToBitsCanon", (b"I", ())),
        (FLOW, b"floatRawBits", (b"I", ())),
        (FLOW, b"intToFloat", (b"I", ())),
        (FLOW, b"doubleToBits", (b"J", ())),
        (FLOW, b"doubleToBitsCanon", (b"J", ())),
        (FLOW, b"doubleRawBits", (b"J", ())),
        (FLOW, b"longToDouble", (b"J", ())),
        (FLOW, b"doubleNaN", (b"I", ())),
        (FLOW, b"floatCompareZero", (b"I", ())),
        (FLOW, b"doubleCompareNan", (b"I", ())),
        (FLOW, b"doubleCompareNanNan", (b"I", ())),
        (FLOW, b"doubleHash", (b"I", ())),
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

    def units_float_pred(method, arg_bits):
        units = c32(0, arg_bits)
        units += invoke(0x71, [0], M[(FLOAT, method, (b"Z", (b"F",)))])
        units += move_result(1)
        units += ret(1)
        return units, 2, 0, 1

    def units_float_bits(method, arg_bits):
        units = c32(0, arg_bits)
        units += invoke(0x71, [0], M[(FLOAT, method, (b"I", (b"F",)))])
        units += move_result(1)
        units += ret(1)
        return units, 2, 0, 1

    def units_int_to_float():
        units = c32(0, 0x40200000)
        units += invoke(0x71, [0], M[(FLOAT, b"intBitsToFloat", (b"F", (b"I",)))])
        units += move_result(1)
        units += c32(2, 0x40200000)
        units += cmpl(0x2D, 3, 1, 2)
        units += ret(3)
        return units, 4, 0, 1

    def units_double_bits(method, arg_bits):
        units = cwide(0, arg_bits)
        units += invoke(0x71, [0, 1], M[(DOUBLE, method, (b"J", (b"D",)))])
        units += move_result_wide(2)
        units += ret_wide(2)
        return units, 4, 0, 2

    def units_long_to_double():
        units = cwide(0, 0x4004000000000000)
        units += invoke(0x71, [0, 1], M[(DOUBLE, b"longBitsToDouble", (b"D", (b"J",)))])
        units += move_result_wide(2)
        units += ret_wide(2)
        return units, 4, 0, 2

    def units_double_nan():
        units = cwide(0, 0x7FF8000000000000)
        units += invoke(0x71, [0, 1], M[(DOUBLE, b"isNaN", (b"Z", (b"D",)))])
        units += move_result(2)
        units += ret(2)
        return units, 3, 0, 2

    def units_float_compare_zero():
        units = c32(0, 0x80000000)
        units += c32(1, 0x00000000)
        units += invoke(0x71, [0, 1], M[(FLOAT, b"compare", (b"I", (b"F", b"F")))])
        units += move_result(2)
        units += ret(2)
        return units, 3, 0, 2

    def units_double_compare(left_bits, right_bits):
        units = cwide(0, left_bits)
        units += cwide(2, right_bits)
        units += invoke(0x71, [0, 1, 2, 3], M[(DOUBLE, b"compare", (b"I", (b"D", b"D")))])
        units += move_result(4)
        units += ret(4)
        return units, 5, 0, 4

    def units_double_hash():
        units = cwide(0, 0x4004000000000000)
        units += invoke(0x71, [0, 1], M[(DOUBLE, b"hashCode", (b"I", (b"D",)))])
        units += move_result(2)
        units += ret(2)
        return units, 3, 0, 2

    builders = {
        (FLOW, b"<init>"): init_builder,
        (FLOW, b"floatNaN"): lambda: units_float_pred(b"isNaN", 0x7FC00000),
        (FLOW, b"floatInfinite"): lambda: units_float_pred(b"isInfinite", 0x7F800000),
        (FLOW, b"floatFinite"): lambda: units_float_pred(b"isFinite", 0x7FC00000),
        (FLOW, b"floatToBits"): lambda: units_float_bits(b"floatToIntBits", 0xC0200000),
        (FLOW, b"floatToBitsCanon"): lambda: units_float_bits(b"floatToIntBits", 0x7FA00000),
        (FLOW, b"floatRawBits"): lambda: units_float_bits(b"floatToRawIntBits", 0x7FA00000),
        (FLOW, b"intToFloat"): units_int_to_float,
        (FLOW, b"doubleToBits"): lambda: units_double_bits(b"doubleToLongBits", 0xC004000000000000),
        (FLOW, b"doubleToBitsCanon"): lambda: units_double_bits(b"doubleToLongBits", 0x7FF0000000000001),
        (FLOW, b"doubleRawBits"): lambda: units_double_bits(b"doubleToRawLongBits", 0x7FF0000000000001),
        (FLOW, b"longToDouble"): units_long_to_double,
        (FLOW, b"doubleNaN"): units_double_nan,
        (FLOW, b"floatCompareZero"): units_float_compare_zero,
        (FLOW, b"doubleCompareNan"): lambda: units_double_compare(0x7FF8000000000000, 0x3FF0000000000000),
        (FLOW, b"doubleCompareNanNan"): lambda: units_double_compare(0x7FF8000000000000, 0x7FF8000000000000),
        (FLOW, b"doubleHash"): units_double_hash,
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
            f"FAIL: classes_floatbits.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
