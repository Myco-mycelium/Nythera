#!/usr/bin/env python3
"""Build `userprog/classes_mathexact.dex`.

Proves the java.lang.Math exact integer helpers:

    Lnyrqis/apk/MathExactFlow;
        addInt()I            addExact(2000000000, 100000000) -> 2100000000
        subInt()I            subtractExact(100, 250) -> -150
        mulInt()I            multiplyExact(100000, 2000) -> 200000000
        negInt()I            negateExact(42) -> -42
        incInt()I            incrementExact(-5) -> -4
        decInt()I            decrementExact(0) -> -1
        absInt()I            absExact(-123) -> 123
        addLong()J           addExact(5000000000, 2500000000) -> 7500000000
        subLong()J           subtractExact(1, 3) -> -2
        mulLong()J           multiplyExact(1000000, 1000000) -> 1000000000000
        negLong()J           negateExact(5) -> -5
        incLong()J           incrementExact(9) -> 10
        decLong()J           decrementExact(-2) -> -3
        absLong()J           absExact(-99) -> 99
        toInt()I             toIntExact(123456789) -> 123456789
        addIntOverflow()I    addExact(2147483647, 1) -> ArithmeticException
        mulLongOverflow()J   multiplyExact(9223372036854775807, 2) -> ArithmeticException
        toIntOverflow()I     toIntExact(3000000000) -> ArithmeticException
        absIntOverflow()I    absExact(-2147483648) -> ArithmeticException
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_mathexact.dex"

EXPECTED_SHA256 = "239062b81216a64edb829e66821f286646419768cc7898c2877708392ba82a6a"
EXPECTED_SIZE = 2148

OBJECT = b"Ljava/lang/Object;"
MATH = b"Ljava/lang/Math;"
FLOW = b"Lnyrqis/apk/MathExactFlow;"
SOURCE = b"MathExactFlow.java"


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
        b"addExact",
        b"subtractExact",
        b"multiplyExact",
        b"negateExact",
        b"incrementExact",
        b"decrementExact",
        b"absExact",
        b"toIntExact",
        b"addInt",
        b"subInt",
        b"mulInt",
        b"negInt",
        b"incInt",
        b"decInt",
        b"absInt",
        b"addLong",
        b"subLong",
        b"mulLong",
        b"negLong",
        b"incLong",
        b"decLong",
        b"absLong",
        b"toInt",
        b"addIntOverflow",
        b"mulLongOverflow",
        b"toIntOverflow",
        b"absIntOverflow",
        b"I",
        b"J",
        b"V",
        b"III",
        b"II",
        b"JJJ",
        b"JJ",
        b"IJ",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, MATH, FLOW, b"I", b"J", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"V", ()),
        (b"I", ()),
        (b"J", ()),
        (b"I", (b"I", b"I")),
        (b"I", (b"I",)),
        (b"J", (b"J", b"J")),
        (b"J", (b"J",)),
        (b"I", (b"J",)),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (MATH, b"addExact", (b"I", (b"I", b"I"))),
        (MATH, b"subtractExact", (b"I", (b"I", b"I"))),
        (MATH, b"multiplyExact", (b"I", (b"I", b"I"))),
        (MATH, b"negateExact", (b"I", (b"I",))),
        (MATH, b"incrementExact", (b"I", (b"I",))),
        (MATH, b"decrementExact", (b"I", (b"I",))),
        (MATH, b"absExact", (b"I", (b"I",))),
        (MATH, b"addExact", (b"J", (b"J", b"J"))),
        (MATH, b"subtractExact", (b"J", (b"J", b"J"))),
        (MATH, b"multiplyExact", (b"J", (b"J", b"J"))),
        (MATH, b"negateExact", (b"J", (b"J",))),
        (MATH, b"incrementExact", (b"J", (b"J",))),
        (MATH, b"decrementExact", (b"J", (b"J",))),
        (MATH, b"absExact", (b"J", (b"J",))),
        (MATH, b"toIntExact", (b"I", (b"J",))),
        (FLOW, b"<init>", (b"V", ())),
        (FLOW, b"addInt", (b"I", ())),
        (FLOW, b"subInt", (b"I", ())),
        (FLOW, b"mulInt", (b"I", ())),
        (FLOW, b"negInt", (b"I", ())),
        (FLOW, b"incInt", (b"I", ())),
        (FLOW, b"decInt", (b"I", ())),
        (FLOW, b"absInt", (b"I", ())),
        (FLOW, b"addLong", (b"J", ())),
        (FLOW, b"subLong", (b"J", ())),
        (FLOW, b"mulLong", (b"J", ())),
        (FLOW, b"negLong", (b"J", ())),
        (FLOW, b"incLong", (b"J", ())),
        (FLOW, b"decLong", (b"J", ())),
        (FLOW, b"absLong", (b"J", ())),
        (FLOW, b"toInt", (b"I", ())),
        (FLOW, b"addIntOverflow", (b"I", ())),
        (FLOW, b"mulLongOverflow", (b"J", ())),
        (FLOW, b"toIntOverflow", (b"I", ())),
        (FLOW, b"absIntOverflow", (b"I", ())),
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

    def units_int_binary(method, left, right):
        units = c32(0, left)
        units += c32(1, right)
        units += invoke(0x71, [0, 1], M[(MATH, method, (b"I", (b"I", b"I")))])
        units += move_result(2)
        units += ret(2)
        return units, 3, 0, 2

    def units_int_unary(method, value):
        units = c32(0, value)
        units += invoke(0x71, [0], M[(MATH, method, (b"I", (b"I",)))])
        units += move_result(1)
        units += ret(1)
        return units, 2, 0, 1

    def units_long_binary(method, left, right):
        units = cwide(0, left)
        units += cwide(2, right)
        units += invoke(0x71, [0, 1, 2, 3], M[(MATH, method, (b"J", (b"J", b"J")))])
        units += move_result_wide(4)
        units += ret_wide(4)
        return units, 6, 0, 4

    def units_long_unary(method, value):
        units = cwide(0, value)
        units += invoke(0x71, [0, 1], M[(MATH, method, (b"J", (b"J",)))])
        units += move_result_wide(2)
        units += ret_wide(2)
        return units, 4, 0, 2

    def units_to_int(value):
        units = cwide(0, value)
        units += invoke(0x71, [0, 1], M[(MATH, b"toIntExact", (b"I", (b"J",)))])
        units += move_result(2)
        units += ret(2)
        return units, 3, 0, 2

    builders = {
        (FLOW, b"<init>"): init_builder,
        (FLOW, b"addInt"): lambda: units_int_binary(b"addExact", 2000000000, 100000000),
        (FLOW, b"subInt"): lambda: units_int_binary(b"subtractExact", 100, 250),
        (FLOW, b"mulInt"): lambda: units_int_binary(b"multiplyExact", 100000, 2000),
        (FLOW, b"negInt"): lambda: units_int_unary(b"negateExact", 42),
        (FLOW, b"incInt"): lambda: units_int_unary(b"incrementExact", -5),
        (FLOW, b"decInt"): lambda: units_int_unary(b"decrementExact", 0),
        (FLOW, b"absInt"): lambda: units_int_unary(b"absExact", -123),
        (FLOW, b"addLong"): lambda: units_long_binary(b"addExact", 5000000000, 2500000000),
        (FLOW, b"subLong"): lambda: units_long_binary(b"subtractExact", 1, 3),
        (FLOW, b"mulLong"): lambda: units_long_binary(b"multiplyExact", 1000000, 1000000),
        (FLOW, b"negLong"): lambda: units_long_unary(b"negateExact", 5),
        (FLOW, b"incLong"): lambda: units_long_unary(b"incrementExact", 9),
        (FLOW, b"decLong"): lambda: units_long_unary(b"decrementExact", -2),
        (FLOW, b"absLong"): lambda: units_long_unary(b"absExact", -99),
        (FLOW, b"toInt"): lambda: units_to_int(123456789),
        (FLOW, b"addIntOverflow"): lambda: units_int_binary(b"addExact", 2147483647, 1),
        (FLOW, b"mulLongOverflow"): lambda: units_long_binary(b"multiplyExact", 9223372036854775807, 2),
        (FLOW, b"toIntOverflow"): lambda: units_to_int(3000000000),
        (FLOW, b"absIntOverflow"): lambda: units_int_unary(b"absExact", -2147483648),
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
            f"FAIL: classes_mathexact.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
