#!/usr/bin/env python3
"""Build `userprog/classes_rotbits.dex`.

Proves the java.lang.Integer/Long rotate, bit-reverse and byte-swap bridges:

    Lnyrqis/apk/RotBitsFlow;
        rotLeftInt()I          Integer.rotateLeft(0x12345678, 8) -> 878082066
        rotLeftIntMask()I      Integer.rotateLeft(1, 63) -> Integer.MIN_VALUE
        rotRightInt()I         Integer.rotateRight(1, 1) -> Integer.MIN_VALUE
        rotLeftLong()J         Long.rotateLeft(Long.MIN_VALUE, 67) -> 4
        rotRightLong()J        Long.rotateRight(0x123456789ABCDEF0L, 4)
                               -> 0x0123456789ABCDEF
        reverseInt()I          Integer.reverse(0x12345678) -> 510274632
        reverseLong()J         Long.reverse(1L) -> Long.MIN_VALUE
        reverseBytesInt()I     Integer.reverseBytes(0x12345678) -> 2018915346
        reverseBytesLong()J    Long.reverseBytes(0x0102030405060708L)
                               -> 0x0807060504030201
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_rotbits.dex"

EXPECTED_SHA256 = "1021596446d8eee634297189837b088973731d8d20dbc6d6a9554e4ba4b86fa4"
EXPECTED_SIZE = 1408

OBJECT = b"Ljava/lang/Object;"
INTEGER = b"Ljava/lang/Integer;"
LONG = b"Ljava/lang/Long;"
FLOW = b"Lnyrqis/apk/RotBitsFlow;"
SOURCE = b"RotBitsFlow.java"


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


def code_item(units, regs, ins, outs):
    insns_size = len(units)
    item = bytearray(struct.pack("<HHHHII", regs, ins, outs, 0, 0, insns_size))
    for unit in units:
        item += struct.pack("<H", unit)
    return bytes(item)


def build_dex() -> bytes:
    strings = [
        OBJECT,
        INTEGER,
        LONG,
        FLOW,
        SOURCE,
        b"<init>",
        b"rotateLeft",
        b"rotateRight",
        b"reverse",
        b"reverseBytes",
        b"rotLeftInt",
        b"rotLeftIntMask",
        b"rotRightInt",
        b"rotLeftLong",
        b"rotRightLong",
        b"reverseInt",
        b"reverseLong",
        b"reverseBytesInt",
        b"reverseBytesLong",
        b"V",
        b"I",
        b"J",
        b"II",
        b"III",
        b"JJ",
        b"JJI",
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
        (b"J", (b"J", b"I")),
        (b"J", (b"J",)),
        (b"I", ()),
        (b"J", ()),
        (b"V", ()),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (INTEGER, b"rotateLeft", (b"I", (b"I", b"I"))),
        (INTEGER, b"rotateRight", (b"I", (b"I", b"I"))),
        (INTEGER, b"reverse", (b"I", (b"I",))),
        (INTEGER, b"reverseBytes", (b"I", (b"I",))),
        (LONG, b"rotateLeft", (b"J", (b"J", b"I"))),
        (LONG, b"rotateRight", (b"J", (b"J", b"I"))),
        (LONG, b"reverse", (b"J", (b"J",))),
        (LONG, b"reverseBytes", (b"J", (b"J",))),
        (FLOW, b"<init>", (b"V", ())),
        (FLOW, b"rotLeftInt", (b"I", ())),
        (FLOW, b"rotLeftIntMask", (b"I", ())),
        (FLOW, b"rotRightInt", (b"I", ())),
        (FLOW, b"rotLeftLong", (b"J", ())),
        (FLOW, b"rotRightLong", (b"J", ())),
        (FLOW, b"reverseInt", (b"I", ())),
        (FLOW, b"reverseLong", (b"J", ())),
        (FLOW, b"reverseBytesInt", (b"I", ())),
        (FLOW, b"reverseBytesLong", (b"J", ())),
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

    def units_int_binary(method, first, second):
        units = c32(0, first) + c32(1, second)
        units += invoke(0x71, [0, 1], M[(INTEGER, method, (b"I", (b"I", b"I")))])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2

    def units_int_unary(method, value):
        units = c32(0, value)
        units += invoke(0x71, [0], M[(INTEGER, method, (b"I", (b"I",)))])
        units += move_result(1) + ret(1)
        return units, 2, 0, 1

    def units_long_rotate(method, value, distance):
        units = cwide(0, value) + c32(2, distance)
        units += invoke(0x71, [0, 1, 2], M[(LONG, method, (b"J", (b"J", b"I")))])
        units += move_result_wide(3) + ret_wide(3)
        return units, 5, 0, 3

    def units_long_unary(method, value):
        units = cwide(0, value)
        units += invoke(0x71, [0, 1], M[(LONG, method, (b"J", (b"J",)))])
        units += move_result_wide(2) + ret_wide(2)
        return units, 4, 0, 2

    builders = {
        (FLOW, b"<init>"): init_builder,
        (FLOW, b"rotLeftInt"): lambda: units_int_binary(b"rotateLeft", 0x12345678, 8),
        (FLOW, b"rotLeftIntMask"): lambda: units_int_binary(b"rotateLeft", 1, 63),
        (FLOW, b"rotRightInt"): lambda: units_int_binary(b"rotateRight", 1, 1),
        (FLOW, b"rotLeftLong"): lambda: units_long_rotate(b"rotateLeft", 0x8000000000000000, 67),
        (FLOW, b"rotRightLong"): lambda: units_long_rotate(b"rotateRight", 0x123456789ABCDEF0, 4),
        (FLOW, b"reverseInt"): lambda: units_int_unary(b"reverse", 0x12345678),
        (FLOW, b"reverseLong"): lambda: units_long_unary(b"reverse", 1),
        (FLOW, b"reverseBytesInt"): lambda: units_int_unary(b"reverseBytes", 0x12345678),
        (FLOW, b"reverseBytesLong"): lambda: units_long_unary(b"reverseBytes", 0x0102030405060708),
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
            f"FAIL: classes_rotbits.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
