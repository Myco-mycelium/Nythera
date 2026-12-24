#!/usr/bin/env python3
"""Build `userprog/classes_boxedbits.dex`.

Proves the java.lang.Integer/Long static bit and arithmetic bridges:

    Lnyrqis/apk/BoxedBitsFlow;
        compareInt()I             Integer.compare(5, 9) -> -1
        compareLong()I            Long.compare(7000000000L, 3000000000L) -> 1
        sumLong()J                Long.sum(3000000000L, 4000000000L)
                                  -> 7000000000
        sumIntWrap()I             Integer.sum(Integer.MAX_VALUE, 1)
                                  -> Integer.MIN_VALUE
        signumNeg()I              Long.signum(-7000000000L) -> -1
        signumZero()I             Integer.signum(0) -> 0
        bitCountInt()I            Integer.bitCount(0x55555555) -> 16
        leadingZerosLong()I       Long.numberOfLeadingZeros(1L) -> 63
        trailingZerosInt()I       Integer.numberOfTrailingZeros(Integer.MIN_VALUE)
                                  -> 31
        highestOneBitLong()J      Long.highestOneBit(5000000000L) -> 4294967296
        lowestOneBitLong()J       Long.lowestOneBit(12L) -> 4
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_boxedbits.dex"

EXPECTED_SHA256 = "56df03d4908583cae5f587efed20ca2858de3e9210bff376d12a977cd8492116"
EXPECTED_SIZE = 1684

OBJECT = b"Ljava/lang/Object;"
INTEGER = b"Ljava/lang/Integer;"
LONG = b"Ljava/lang/Long;"
FLOW = b"Lnyrqis/apk/BoxedBitsFlow;"
SOURCE = b"BoxedBitsFlow.java"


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
            size = len(catches) if catch_all is None else -len(catches)
            entry = bytearray(sleb(size))
            for type_idx, addr in catches:
                entry += uleb(type_idx) + uleb(addr)
            if catch_all is not None:
                entry += uleb(catch_all)
            handlers_blob += entry
        prefix = uleb(len(tries))
        for (start, count, _catches, _catch_all), offset in zip(tries, offsets):
            item += struct.pack("<IHH", start, count, len(prefix) + offset)
        item += prefix + handlers_blob
    return bytes(item)


def build_dex() -> bytes:
    strings = [
        OBJECT,
        INTEGER,
        LONG,
        FLOW,
        SOURCE,
        b"<init>",
        b"compare",
        b"sum",
        b"signum",
        b"bitCount",
        b"numberOfLeadingZeros",
        b"numberOfTrailingZeros",
        b"highestOneBit",
        b"lowestOneBit",
        b"compareInt",
        b"compareLong",
        b"sumLong",
        b"sumIntWrap",
        b"signumNeg",
        b"signumZero",
        b"bitCountInt",
        b"leadingZerosLong",
        b"trailingZerosInt",
        b"highestOneBitLong",
        b"lowestOneBitLong",
        b"V",
        b"I",
        b"J",
        b"II",
        b"IJ",
        b"III",
        b"IJJ",
        b"JJ",
        b"JJJ",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, INTEGER, LONG, FLOW, b"I", b"J", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"I", (b"I", b"I")),
        (b"I", (b"I",)),
        (b"I", (b"J",)),
        (b"I", (b"J", b"J")),
        (b"J", (b"J", b"J")),
        (b"J", (b"J",)),
        (b"I", ()),
        (b"J", ()),
        (b"V", ()),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (INTEGER, b"compare", (b"I", (b"I", b"I"))),
        (INTEGER, b"sum", (b"I", (b"I", b"I"))),
        (INTEGER, b"signum", (b"I", (b"I",))),
        (INTEGER, b"bitCount", (b"I", (b"I",))),
        (INTEGER, b"numberOfTrailingZeros", (b"I", (b"I",))),
        (LONG, b"compare", (b"I", (b"J", b"J"))),
        (LONG, b"sum", (b"J", (b"J", b"J"))),
        (LONG, b"signum", (b"I", (b"J",))),
        (LONG, b"numberOfLeadingZeros", (b"I", (b"J",))),
        (LONG, b"highestOneBit", (b"J", (b"J",))),
        (LONG, b"lowestOneBit", (b"J", (b"J",))),
        (FLOW, b"<init>", (b"V", ())),
        (FLOW, b"compareInt", (b"I", ())),
        (FLOW, b"compareLong", (b"I", ())),
        (FLOW, b"sumLong", (b"J", ())),
        (FLOW, b"sumIntWrap", (b"I", ())),
        (FLOW, b"signumNeg", (b"I", ())),
        (FLOW, b"signumZero", (b"I", ())),
        (FLOW, b"bitCountInt", (b"I", ())),
        (FLOW, b"leadingZerosLong", (b"I", ())),
        (FLOW, b"trailingZerosInt", (b"I", ())),
        (FLOW, b"highestOneBitLong", (b"J", ())),
        (FLOW, b"lowestOneBitLong", (b"J", ())),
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

    def units_int_binary(cls, method, first, second):
        units = c16(0, first) + c16(1, second)
        units += invoke(0x71, [0, 1], M[(cls, method, (b"I", (b"I", b"I")))] if cls == INTEGER else M[(cls, method, (b"I", (b"J", b"J")))])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def units_long_binary(cls, method, first, second, return_long):
        proto = (b"J", (b"J", b"J")) if return_long else (b"I", (b"J", b"J"))
        units = cwide(0, first) + cwide(2, second)
        units += invoke(0x71, [0, 1, 2, 3], M[(cls, method, proto)])
        if return_long:
            units += move_result_wide(4) + ret_wide(4)
            return units, 6, 0, 4, ()
        units += move_result(4) + ret(4)
        return units, 5, 0, 4, ()

    def units_int_unary(cls, method, value):
        proto = (b"I", (b"I",)) if cls == INTEGER else (b"I", (b"J",))
        units = c32(0, value) if cls == INTEGER else cwide(0, value)
        reg = 1 if cls == INTEGER else 2
        units += invoke(0x71, [0] if cls == INTEGER else [0, 1], M[(cls, method, proto)])
        units += move_result(reg) + ret(reg)
        return units, reg + 1, 0, reg + 1, ()

    def units_long_unary_return_long(method, value):
        units = cwide(0, value)
        units += invoke(0x71, [0, 1], M[(LONG, method, (b"J", (b"J",)))])
        units += move_result_wide(2) + ret_wide(2)
        return units, 4, 0, 2, ()

    def units_sum_int_wrap():
        units = c32(0, 0x7FFFFFFF) + c4(1, 1)
        units += invoke(0x71, [0, 1], M[(INTEGER, b"sum", (b"I", (b"I", b"I")))])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def units_signum_zero():
        units = c4(0, 0)
        units += invoke(0x71, [0], M[(INTEGER, b"signum", (b"I", (b"I",)))])
        units += move_result(1) + ret(1)
        return units, 2, 0, 1, ()

    builders = {
        (FLOW, b"<init>"): init_builder,
        (FLOW, b"compareInt"): lambda: units_int_binary(INTEGER, b"compare", 5, 9),
        (FLOW, b"compareLong"): lambda: units_long_binary(LONG, b"compare", 7000000000, 3000000000, False),
        (FLOW, b"sumLong"): lambda: units_long_binary(LONG, b"sum", 3000000000, 4000000000, True),
        (FLOW, b"sumIntWrap"): units_sum_int_wrap,
        (FLOW, b"signumNeg"): lambda: units_int_unary(LONG, b"signum", -7000000000),
        (FLOW, b"signumZero"): units_signum_zero,
        (FLOW, b"bitCountInt"): lambda: units_int_unary(INTEGER, b"bitCount", 0x55555555),
        (FLOW, b"leadingZerosLong"): lambda: units_int_unary(LONG, b"numberOfLeadingZeros", 1),
        (FLOW, b"trailingZerosInt"): lambda: units_int_unary(INTEGER, b"numberOfTrailingZeros", 0x80000000),
        (FLOW, b"highestOneBitLong"): lambda: units_long_unary_return_long(b"highestOneBit", 5000000000),
        (FLOW, b"lowestOneBitLong"): lambda: units_long_unary_return_long(b"lowestOneBit", 12),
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
            f"FAIL: classes_boxedbits.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
