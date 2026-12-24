#!/usr/bin/env python3
"""Build `userprog/classes_mathops.dex`.

Proves the java.lang.Math long min/max and floorDiv/floorMod bridges:

    Lnyrqis/apk/MathOpsFlow;
        minLong()J              Math.min(5000000000L, -3L) -> -3
        maxLong()J              Math.max(5000000000L, 3000000000L)
                                -> 5000000000
        floorDivNeg()I          Math.floorDiv(-7, 3) -> -3
        floorDivPosOpp()I       Math.floorDiv(7, -3) -> -3
        floorDivOverflow()I     Math.floorDiv(Integer.MIN_VALUE, -1)
                                -> Integer.MIN_VALUE
        floorModNeg()I          Math.floorMod(-7, 3) -> 2
        floorModPosOpp()I       Math.floorMod(7, -3) -> -2
        floorDivLong()J         Math.floorDiv(-7000000000L, 3000000000L) -> -3
        floorModLong()J         Math.floorMod(-7000000000L, 3000000000L)
                                -> 2000000000
        floorDivZero()I         Math.floorDiv(1, 0); catch
                                ArithmeticException -> 1
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_mathops.dex"

EXPECTED_SHA256 = "602049777da2467f6767fc20dabdb0bdbaf47ac3f226496447035a3aef84b5a9"
EXPECTED_SIZE = 1432

OBJECT = b"Ljava/lang/Object;"
MATH = b"Ljava/lang/Math;"
AE = b"Ljava/lang/ArithmeticException;"
FLOW = b"Lnyrqis/apk/MathOpsFlow;"
SOURCE = b"MathOpsFlow.java"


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


def cwide(reg, value):
    units = [0x18 | (reg << 8)]
    bits = value & 0xFFFFFFFFFFFFFFFF
    for shift in (0, 16, 32, 48):
        units.append((bits >> shift) & 0xFFFF)
    return units


def instance_of(dst, src, type_idx):
    return [0x20 | (dst << 8) | (src << 12), type_idx & 0xFFFF]


def move_exception(reg):
    return [0x0D | (reg << 8)]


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
    strings = [
        OBJECT,
        MATH,
        AE,
        FLOW,
        SOURCE,
        b"<init>",
        b"min",
        b"max",
        b"floorDiv",
        b"floorMod",
        b"minLong",
        b"maxLong",
        b"floorDivNeg",
        b"floorDivPosOpp",
        b"floorDivOverflow",
        b"floorModNeg",
        b"floorModPosOpp",
        b"floorDivLong",
        b"floorModLong",
        b"floorDivZero",
        b"V",
        b"I",
        b"J",
        b"II",
        b"III",
        b"JJ",
        b"JJJ",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, MATH, AE, FLOW, b"I", b"J", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"I", (b"I", b"I")),
        (b"J", (b"J", b"J")),
        (b"I", ()),
        (b"J", ()),
        (b"V", ()),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (MATH, b"min", (b"J", (b"J", b"J"))),
        (MATH, b"max", (b"J", (b"J", b"J"))),
        (MATH, b"floorDiv", (b"I", (b"I", b"I"))),
        (MATH, b"floorMod", (b"I", (b"I", b"I"))),
        (MATH, b"floorDiv", (b"J", (b"J", b"J"))),
        (MATH, b"floorMod", (b"J", (b"J", b"J"))),
        (FLOW, b"<init>", (b"V", ())),
        (FLOW, b"minLong", (b"J", ())),
        (FLOW, b"maxLong", (b"J", ())),
        (FLOW, b"floorDivNeg", (b"I", ())),
        (FLOW, b"floorDivPosOpp", (b"I", ())),
        (FLOW, b"floorDivOverflow", (b"I", ())),
        (FLOW, b"floorModNeg", (b"I", ())),
        (FLOW, b"floorModPosOpp", (b"I", ())),
        (FLOW, b"floorDivLong", (b"J", ())),
        (FLOW, b"floorModLong", (b"J", ())),
        (FLOW, b"floorDivZero", (b"I", ())),
    ]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    def init_builder():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", (b"V", ()))]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def units_int_binary(method, first, second):
        units = c4(0, first) + c4(1, second)
        units += invoke(0x71, [0, 1], M[(MATH, method, (b"I", (b"I", b"I")))])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def units_floor_div_overflow():
        units = c32(0, 0x80000000) + c4(1, -1)
        units += invoke(0x71, [0, 1], M[(MATH, b"floorDiv", (b"I", (b"I", b"I")))])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def units_long_binary(method, first, second):
        units = cwide(0, first) + cwide(2, second)
        units += invoke(0x71, [0, 1, 2, 3], M[(MATH, method, (b"J", (b"J", b"J")))])
        units += move_result_wide(4) + ret_wide(4)
        return units, 6, 0, 4, ()

    def units_floor_div_zero():
        units = c4(0, 1) + c4(1, 0)
        units += invoke(0x71, [0, 1], M[(MATH, b"floorDiv", (b"I", (b"I", b"I")))])
        units += move_result(2) + ret(2)
        handler = len(units)
        units += move_exception(3)
        units += instance_of(2, 3, T[AE])
        units += ret(2)
        return units, 4, 0, 2, [(0, handler, [(T[AE], handler)], None)]

    builders = {
        (FLOW, b"<init>"): init_builder,
        (FLOW, b"minLong"): lambda: units_long_binary(b"min", 5000000000, -3),
        (FLOW, b"maxLong"): lambda: units_long_binary(b"max", 5000000000, 3000000000),
        (FLOW, b"floorDivNeg"): lambda: units_int_binary(b"floorDiv", -7, 3),
        (FLOW, b"floorDivPosOpp"): lambda: units_int_binary(b"floorDiv", 7, -3),
        (FLOW, b"floorDivOverflow"): units_floor_div_overflow,
        (FLOW, b"floorModNeg"): lambda: units_int_binary(b"floorMod", -7, 3),
        (FLOW, b"floorModPosOpp"): lambda: units_int_binary(b"floorMod", 7, -3),
        (FLOW, b"floorDivLong"): lambda: units_long_binary(b"floorDiv", -7000000000, 3000000000),
        (FLOW, b"floorModLong"): lambda: units_long_binary(b"floorMod", -7000000000, 3000000000),
        (FLOW, b"floorDivZero"): units_floor_div_zero,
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
            f"FAIL: classes_mathops.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
