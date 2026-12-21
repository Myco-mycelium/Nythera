#!/usr/bin/env python3
"""Build `userprog/classes_arrays.dex`.

A real DEX file whose class `Lnyrqis/apk/Arrays;` exercises the Dalvik core's
array instructions:

    makeAndSum()I   new-array [I of 4, four aput, four aget, array-length,
                    sum + length (expect 104)
    filled()I       filled-new-array {3, 4, 5} as [I, sum (expect 12)
    wide()J         new-array [J, aput-wide/aget-wide 0x1122334455667788
    object()I       new-array [Ljava/lang/String;, aput-object "x",
                    aget-object, String.length()I (expect 1)
    badLength()I    new-array with -1 -> NegativeArrayLength
    outOfBounds()I  aget at index 2 of a length-2 array -> ArrayIndexOutOfBounds
    nullArray()I    array-length on null -> NullReference
    tooLarge()I     new-array of 70000 -> ArrayTooLarge
    badType()I      new-array naming `I` -> BadArrayType
    notAnArray()I   aget on a String handle -> NotAnArray

All tables are sorted the way the format requires; checksum and signature
are written the same way as the other fixtures. Re-running must reproduce the
committed file byte for byte.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_arrays.dex"

EXPECTED_SHA256 = "ed899b84cdb326d29035763d3582c6a9edfb64c263553540dee123338efcf45a"
EXPECTED_SIZE = 1184

CLASS = b"Lnyrqis/apk/Arrays;"
SUPER = b"Ljava/lang/Object;"
STRING_CLASS = b"Ljava/lang/String;"
SOURCE = b"Arrays.java"

METHOD_NAMES = [
    b"makeAndSum",
    b"filled",
    b"wide",
    b"object",
    b"badLength",
    b"outOfBounds",
    b"nullArray",
    b"tooLarge",
    b"badType",
    b"notAnArray",
]


def c4(reg, value):
    return [0x12 | (reg << 8) | ((value & 0xF) << 12)]


def c16(reg, value):
    return [0x13 | (reg << 8), value & 0xFFFF]


def c32(reg, value):
    return [0x14 | (reg << 8), value & 0xFFFF, (value >> 16) & 0xFFFF]


def cwide(reg, value):
    return [0x18 | (reg << 8)] + [(value >> (16 * i)) & 0xFFFF for i in range(4)]


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx]


def array_length(dst, array_reg):
    return [0x21 | (dst << 8) | (array_reg << 12)]


def aget(dst, array_reg, index_reg, opcode=0x44):
    return [opcode | (dst << 8), array_reg | (index_reg << 8)]


def aput(value_reg, array_reg, index_reg, opcode=0x4B):
    return [opcode | (value_reg << 8), array_reg | (index_reg << 8)]


def add_int(dst, a, b):
    return [0x90 | (dst << 8), a | (b << 8)]


def ret(reg):
    return [0x0F | (reg << 8)]


def ret_wide(reg):
    return [0x10 | (reg << 8)]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def move_result(reg):
    return [0x0A | (reg << 8)]


def filled_new_array(regs, type_idx):
    count = len(regs)
    assert 1 <= count <= 5
    g = regs[4] if count == 5 else 0
    unit0 = 0x24 | (count << 12) | (g << 8)
    unit1 = type_idx & 0xFFFF
    unit2 = 0
    for position, reg in enumerate(regs[:4]):
        unit2 |= (reg & 0xF) << (4 * position)
    return [unit0, unit1, unit2]


def invoke_virtual(regs, method_idx):
    count = len(regs)
    g = regs[4] if count == 5 else 0
    unit0 = 0x6E | (count << 12) | (g << 8)
    unit1 = method_idx & 0xFFFF
    unit2 = 0
    for position, reg in enumerate(regs[:4]):
        unit2 |= (reg & 0xF) << (4 * position)
    return [unit0, unit1, unit2]


def build_dex() -> bytes:
    strings = [
        CLASS,
        SUPER,
        STRING_CLASS,
        SOURCE,
        b"[I",
        b"[J",
        b"[Ljava/lang/String;",
        b"I",
        b"J",
        b"x",
        b"length",
        *METHOD_NAMES,
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            b"[I",
            b"[J",
            b"[Ljava/lang/String;",
            b"I",
            b"J",
            SUPER,
            STRING_CLASS,
            CLASS,
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [b"I", b"J"]
    protos.sort(key=lambda ret_desc: T[ret_desc])
    PROTO_TYPES = [(S[ret_desc], T[ret_desc]) for ret_desc in protos]
    proto_index = {ret_desc: i for i, ret_desc in enumerate(protos)}

    method_defs = [(STRING_CLASS, b"length", b"I")]
    for name in METHOD_NAMES:
        method_defs.append((CLASS, name, b"J" if name == b"wide" else b"I"))
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name): i for i, (cls, name, _) in enumerate(method_defs)}

    array_descriptors = {
        b"[I": T[b"[I"],
        b"[J": T[b"[J"],
        b"[Ljava/lang/String;": T[b"[Ljava/lang/String;"],
        b"I": T[b"I"],
    }

    def units_make_and_sum():
        units = []
        units += c4(1, 4)
        units += new_array(0, 1, array_descriptors[b"[I"])
        for index, value in enumerate([10, 20, 30, 40]):
            units += c4(2, index)
            units += c16(3, value)
            units += aput(3, 0, 2)
        units += c4(4, 0)
        for index in range(4):
            units += c4(2, index)
            units += aget(3, 0, 2)
            units += add_int(4, 4, 3)
        units += array_length(1, 0)
        units += add_int(4, 4, 1)
        units += ret(4)
        return units, 5, 0

    def units_filled():
        units = []
        units += c4(0, 3) + c4(1, 4) + c4(2, 5)
        units += filled_new_array([0, 1, 2], array_descriptors[b"[I"])
        units += move_result(3)
        units += c4(4, 0) + aget(0, 3, 4)
        units += c4(4, 1) + aget(1, 3, 4)
        units += c4(4, 2) + aget(2, 3, 4)
        units += add_int(0, 0, 1) + add_int(0, 0, 2) + ret(0)
        return units, 5, 3

    def units_wide():
        units = []
        units += c4(1, 2)
        units += new_array(0, 1, array_descriptors[b"[J"])
        units += c4(4, 0)
        units += cwide(2, 0x1122334455667788)
        units += aput(2, 0, 4, 0x4C)
        units += aget(2, 0, 4, 0x45)
        units += ret_wide(2)
        return units, 5, 0

    def units_object():
        units = []
        units += c4(1, 2)
        units += new_array(0, 1, array_descriptors[b"[Ljava/lang/String;"])
        units += c4(2, 0)
        units += const_string(3, S[b"x"])
        units += aput(3, 0, 2, 0x4D)
        units += aget(4, 0, 2, 0x46)
        units += invoke_virtual([4], M[(STRING_CLASS, b"length")])
        units += move_result(4)
        units += ret(4)
        return units, 5, 1

    def units_bad_length():
        units = c4(0, -1) + new_array(1, 0, array_descriptors[b"[I"]) + ret(1)
        return units, 2, 0

    def units_out_of_bounds():
        units = (
            c4(0, 2)
            + new_array(1, 0, array_descriptors[b"[I"])
            + c4(2, 2)
            + aget(3, 1, 2)
            + ret(3)
        )
        return units, 4, 0

    def units_null_array():
        units = c4(0, 0) + array_length(1, 0) + ret(1)
        return units, 2, 0

    def units_too_large():
        units = c32(0, 70000) + new_array(1, 0, array_descriptors[b"[I"]) + ret(1)
        return units, 2, 0

    def units_bad_type():
        units = c4(0, 1) + new_array(1, 0, array_descriptors[b"I"]) + ret(1)
        return units, 2, 0

    def units_not_an_array():
        units = const_string(0, S[b"x"]) + c4(1, 0) + aget(2, 0, 1) + ret(2)
        return units, 3, 0

    builders = {
        b"makeAndSum": units_make_and_sum,
        b"filled": units_filled,
        b"wide": units_wide,
        b"object": units_object,
        b"badLength": units_bad_length,
        b"outOfBounds": units_out_of_bounds,
        b"nullArray": units_null_array,
        b"tooLarge": units_too_large,
        b"badType": units_bad_type,
        b"notAnArray": units_not_an_array,
    }

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    method_ids_off = proto_ids_off + 12 * len(PROTO_TYPES)
    class_defs_off = method_ids_off + 8 * len(method_defs)
    string_data_off = class_defs_off + 32

    strings_blob = bytearray()
    string_offsets = []
    for text in strings:
        string_offsets.append(string_data_off + len(strings_blob))
        strings_blob += dexfix.uleb128(len(text)) + text + b"\x00"
    code_base = dexfix.align4(string_data_off + len(strings_blob))

    code_items = {}
    code_offsets = {}
    cursor = code_base
    arrays_method_indexes = []
    for method_idx, (cls, name, _ret_desc) in enumerate(method_defs):
        if cls != CLASS:
            continue
        units, regs, outs = builders[name]()
        item = struct.pack("<HHHHII", regs, 0, outs, 0, 0, len(units))
        item += b"".join(struct.pack("<H", unit) for unit in units)
        code_items[method_idx] = item
        code_offsets[method_idx] = cursor
        arrays_method_indexes.append(method_idx)
        cursor += dexfix.align4(len(item))
    class_data_off = cursor

    class_data = bytearray([0, 0, len(arrays_method_indexes), 0])
    previous = 0
    for method_idx in arrays_method_indexes:
        class_data += dexfix.uleb128(method_idx - previous)
        class_data += dexfix.uleb128(0x0009)  # ACC_PUBLIC | ACC_STATIC
        class_data += dexfix.uleb128(code_offsets[method_idx])
        previous = method_idx

    map_off = dexfix.align4(class_data_off + len(class_data))
    map_items = [
        (0x0000, 1, 0),
        (0x0001, len(strings), string_ids_off),
        (0x0002, len(TYPES), type_ids_off),
        (0x0003, len(PROTO_TYPES), proto_ids_off),
        (0x0005, len(method_defs), method_ids_off),
        (0x0006, 1, class_defs_off),
        (0x2002, len(strings), string_data_off),
        (0x2001, len(code_items), code_offsets[arrays_method_indexes[0]]),
        (0x2000, 1, class_data_off),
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
    struct.pack_into("<I", header, 72, len(PROTO_TYPES))
    struct.pack_into("<I", header, 76, proto_ids_off)
    struct.pack_into("<I", header, 88, len(method_defs))
    struct.pack_into("<I", header, 92, method_ids_off)
    struct.pack_into("<I", header, 96, 1)
    struct.pack_into("<I", header, 100, class_defs_off)
    struct.pack_into("<I", header, 104, file_size - string_data_off)
    struct.pack_into("<I", header, 108, string_data_off)

    string_ids = b"".join(struct.pack("<I", string_offsets[i]) for i in order)
    type_ids = b"".join(struct.pack("<I", idx) for idx in TYPES)
    protos_blob = b""
    for shorty_idx, return_type in PROTO_TYPES:
        protos_blob += struct.pack("<III", shorty_idx, return_type, 0)
    methods_blob = b""
    for cls, name, ret_desc in method_defs:
        # The shorty string is the return descriptor itself for ()I and ()J.
        proto_idx = proto_index[ret_desc]
        methods_blob += struct.pack("<HHI", T[cls], proto_idx, S[name])
    class_def = struct.pack(
        "<8I",
        T[CLASS],
        0x1,
        T[SUPER],
        0,
        S[SOURCE],
        0,
        class_data_off,
        0,
    )

    body = bytearray()
    body += header + string_ids + type_ids + protos_blob + methods_blob + class_def
    assert len(body) == string_data_off
    body += strings_blob
    body += b"\x00" * (code_base - len(body))
    for method_idx in arrays_method_indexes:
        assert len(body) == code_offsets[method_idx]
        body += code_items[method_idx]
        body += b"\x00" * (dexfix.align4(len(body)) - len(body))
    assert len(body) == class_data_off
    body += class_data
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
            f"FAIL: classes_arrays.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
