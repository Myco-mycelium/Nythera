#!/usr/bin/env python3
"""Build `userprog/classes_flow.dex`.

Exercises the Dalvik core's `fill-array-data`, real virtual dispatch through a
class hierarchy, and packed/sparse switch payloads:

    Lnyrqis/apk/Base;       <init>()V, value()I = 10
    Lnyrqis/apk/Derived;    extends Base; <init>()V, value()I = 20
    Lnyrqis/apk/Flow;
        fillSum()I       new int[3], fill-array-data [7,8,9], sum -> 24
        fillShort()I     new int[2], fill-array-data [7,8,9] -> ArrayIndexOutOfBounds
        dispatch()I      new Derived(), call Base.value on it -> 20 (override)
        baseValue()I     new Base(), call Base.value -> 10
        packed(I)I       packed-switch keys 10,11,12 -> 100,101,102, else 999
        sparse(I)I       sparse-switch keys 100,200,300 -> 100,101,102, else 999

Both switches sit at pc 1 (after a nop), so their payload target offsets
(6, 9, 12) differ from their resolved absolute addresses (7, 10, 13).

The class hierarchy follows the format: class_defs sorted by class index,
each class_data's direct and virtual lists sorted by method index with delta
encoding, and every payload placed after a return/goto.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_flow.dex"

EXPECTED_SHA256 = "3043fb920ad41ae424d887195e2d11947b5e3efded7727783383f9a164aea914"
EXPECTED_SIZE = 1252

BASE = b"Lnyrqis/apk/Base;"
DERIVED = b"Lnyrqis/apk/Derived;"
FLOW = b"Lnyrqis/apk/Flow;"
OBJECT = b"Ljava/lang/Object;"
SOURCE = b"Flow.java"


def c4(reg, value):
    return [0x12 | (reg << 8) | ((value & 0xF) << 12)]


def c16(reg, value):
    return [0x13 | (reg << 8), value & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx & 0xFFFF]


def aget(dst, array_reg, index_reg):
    return [0x44 | (dst << 8), array_reg | (index_reg << 8)]


def add_int(dst, a, b):
    return [0x90 | (dst << 8), a | (b << 8)]


def move_result(reg):
    return [0x0A | (reg << 8)]


def ret(reg):
    return [0x0F | (reg << 8)]


def return_void():
    return [0x0E]


def invoke(opcode, regs, method_idx):
    count = len(regs)
    assert 1 <= count <= 5
    g = regs[4] if count == 5 else 0
    unit0 = opcode | (count << 12) | (g << 8)
    unit1 = method_idx & 0xFFFF
    unit2 = 0
    for position, reg in enumerate(regs[:4]):
        unit2 |= (reg & 0xF) << (4 * position)
    return [unit0, unit1, unit2]


def fill_array_data(reg, offset):
    return [0x26 | (reg << 8), offset & 0xFFFF, (offset >> 16) & 0xFFFF]


def goto(offset):
    return [0x28 | ((offset & 0xFF) << 8)]


def fill_payload(values):
    units = [0x0300, 4, len(values), 0]  # ident, width, count lo/hi
    for value in values:
        units += [value & 0xFFFF, (value >> 16) & 0xFFFF]
    return units


def build_dex() -> bytes:
    strings = [
        BASE,
        DERIVED,
        FLOW,
        OBJECT,
        SOURCE,
        b"<init>",
        b"value",
        b"fillSum",
        b"fillShort",
        b"dispatch",
        b"baseValue",
        b"packed",
        b"sparse",
        b"I",
        b"II",
        b"V",
        b"[I",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [b"[I", b"I", b"V", OBJECT, BASE, DERIVED, FLOW],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [(b"I", ()), (b"I", (b"I",)), (b"V", ())]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (BASE, b"<init>", (b"V", ())),
        (BASE, b"value", (b"I", ())),
        (DERIVED, b"<init>", (b"V", ())),
        (DERIVED, b"value", (b"I", ())),
        (FLOW, b"fillSum", (b"I", ())),
        (FLOW, b"fillShort", (b"I", ())),
        (FLOW, b"dispatch", (b"I", ())),
        (FLOW, b"baseValue", (b"I", ())),
        (FLOW, b"packed", (b"I", (b"I",))),
        (FLOW, b"sparse", (b"I", (b"I",))),
    ]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name): i for i, (cls, name, _proto) in enumerate(method_defs)}
    PROTO_OF = {(cls, name): proto for cls, name, proto in method_defs}

    def units_fill_sum():
        body = []
        body += c4(1, 3)
        body += new_array(0, 1, T[b"[I"])
        fill_at = len(body)
        body += [0, 0, 0]
        body += c4(2, 0) + c4(4, 0)
        for index in range(3):
            if index > 0:
                body += c4(2, index)
            body += aget(3, 0, 2) + add_int(4, 4, 3)
        body += ret(4)
        if len(body) % 2 == 1:
            body += goto(-1)
        payload_pc = len(body)
        assert payload_pc % 2 == 0
        offset = payload_pc - fill_at
        body[fill_at : fill_at + 3] = fill_array_data(0, offset)
        body += fill_payload([7, 8, 9])
        return body, 5, 0

    def units_fill_short():
        body = []
        body += c4(1, 2)
        body += new_array(0, 1, T[b"[I"])
        fill_at = len(body)
        body += [0, 0, 0]
        body += c4(2, 0) + ret(2)
        if len(body) % 2 == 1:
            body += goto(-1)
        payload_pc = len(body)
        assert payload_pc % 2 == 0
        offset = payload_pc - fill_at
        body[fill_at : fill_at + 3] = fill_array_data(0, offset)
        body += fill_payload([7, 8, 9])
        return body, 3, 0

    def units_base_init():
        return invoke(0x70, [0], M[(OBJECT, b"<init>")]) + return_void(), 1, 1

    def units_base_value():
        return c16(0, 10) + ret(0), 2, 0

    def units_derived_init():
        return invoke(0x70, [0], M[(BASE, b"<init>")]) + return_void(), 1, 1

    def units_derived_value():
        return c16(0, 20) + ret(0), 2, 0

    def instance_call(cls):
        return (
            new_instance(0, T[cls])
            + invoke(0x70, [0], M[(cls, b"<init>")])
            + invoke(0x6E, [0], M[(BASE, b"value")])
            + move_result(0)
            + ret(0)
        )

    def units_dispatch():
        return instance_call(DERIVED), 1, 1

    def units_base_value_call():
        return instance_call(BASE), 1, 1

    def switch_body(kind):
        # nop at pc 0, switch at pc 1, default result 999, cases at pc 7/10/13,
        # payload at pc 16.
        body = [0x0000]
        switch_at = len(body)
        body += [0, 0, 0]
        body += c16(0, 999)
        body += ret(0)
        for value in (100, 101, 102):
            body += c16(0, value)
            body += ret(0)
        assert len(body) == 16 and switch_at == 1
        payload_pc = len(body)
        offset = payload_pc - switch_at
        opcode = 0x2B if kind == "packed" else 0x2C
        reg = 1  # p0: regs_size 2, ins_size 1
        body[switch_at : switch_at + 3] = [
            opcode | (reg << 8),
            offset & 0xFFFF,
            (offset >> 16) & 0xFFFF,
        ]
        absolute_targets = (7, 10, 13)
        relative_targets = [target - switch_at for target in absolute_targets]
        if kind == "packed":
            payload = [0x0100, 3, 10 & 0xFFFF, 0]
            for target in relative_targets:
                payload += [target & 0xFFFF, (target >> 16) & 0xFFFF]
        else:
            payload = [0x0200, 3]
            for key in (100, 200, 300):
                payload += [key & 0xFFFF, 0]
            for target in relative_targets:
                payload += [target & 0xFFFF, (target >> 16) & 0xFFFF]
        body += payload
        return body, 2, 0

    def units_packed():
        return switch_body("packed")

    def units_sparse():
        return switch_body("sparse")

    builders = {
        (BASE, b"<init>"): units_base_init,
        (BASE, b"value"): units_base_value,
        (DERIVED, b"<init>"): units_derived_init,
        (DERIVED, b"value"): units_derived_value,
        (FLOW, b"fillSum"): units_fill_sum,
        (FLOW, b"fillShort"): units_fill_short,
        (FLOW, b"dispatch"): units_dispatch,
        (FLOW, b"baseValue"): units_base_value_call,
        (FLOW, b"packed"): units_packed,
        (FLOW, b"sparse"): units_sparse,
    }

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    method_ids_off = proto_ids_off + 12 * len(protos)
    method_count = len(method_defs)
    class_defs_count = 3
    class_defs_off = method_ids_off + 8 * method_count
    type_list_off = dexfix.align4(class_defs_off + 32 * class_defs_count)
    string_data_off = type_list_off + 8

    strings_blob = bytearray()
    string_offsets = []
    for text in strings:
        string_offsets.append(string_data_off + len(strings_blob))
        strings_blob += dexfix.uleb128(len(text)) + text + b"\x00"
    code_base = dexfix.align4(string_data_off + len(strings_blob))

    code_items = {}
    code_offsets = {}
    cursor = code_base
    for method_idx, (cls, name, _proto) in enumerate(method_defs):
        if (cls, name) not in builders:
            continue
        units, regs, outs = builders[(cls, name)]()
        ret_desc, params = PROTO_OF[(cls, name)]
        static = cls == FLOW
        ins_size = sum(2 if p in (b"J", b"D") else 1 for p in params)
        if not static:
            ins_size += 1  # receiver
        item = struct.pack("<HHHHII", regs, ins_size, outs, 0, 0, len(units))
        item += b"".join(struct.pack("<H", unit) for unit in units)
        code_items[method_idx] = item
        code_offsets[method_idx] = cursor
        cursor += dexfix.align4(len(item))

    class_datas = {}
    class_data_offsets = {}
    class_indexes = sorted([(T[cls], cls) for cls in (BASE, DERIVED, FLOW)])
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
                flags = 0x0009 if cls == FLOW else 0x0001
                data += dexfix.uleb128(method_idx - previous)
                data += dexfix.uleb128(flags)
                data += dexfix.uleb128(code_offsets[method_idx])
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
        (0x0006, class_defs_count, class_defs_off),
        (0x1001, 1, type_list_off),
        (0x2002, len(strings), string_data_off),
        (0x2001, len(code_items), code_offsets[min(code_offsets)]),
        (
            0x2000,
            class_defs_count,
            class_data_offsets[class_indexes[0][1]],
        ),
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
    struct.pack_into("<I", header, 96, class_defs_count)
    struct.pack_into("<I", header, 100, class_defs_off)
    struct.pack_into("<I", header, 104, file_size - string_data_off)
    struct.pack_into("<I", header, 108, string_data_off)

    string_ids = b"".join(struct.pack("<I", string_offsets[i]) for i in order)
    type_ids = b"".join(struct.pack("<I", idx) for idx in TYPES)
    protos_blob = b""
    for return_desc, params in protos:
        shorty = return_desc + b"".join(params)
        params_off = type_list_off if params else 0
        protos_blob += struct.pack("<III", S[shorty], T[return_desc], params_off)
    methods_blob = b""
    for cls, name, proto in method_defs:
        methods_blob += struct.pack("<HHI", T[cls], proto_index[proto], S[name])

    type_list_blob = struct.pack("<I", 1) + struct.pack("<H", T[b"I"]) + b"\x00\x00"

    super_of = {BASE: OBJECT, DERIVED: BASE, FLOW: OBJECT}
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
    body += b"\x00" * (type_list_off - len(body))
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
            f"FAIL: classes_flow.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
