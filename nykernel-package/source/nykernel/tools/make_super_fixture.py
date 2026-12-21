#!/usr/bin/env python3
"""Build `userprog/classes_super.dex`.

Exercises the Dalvik core's `invoke-super` resolution with a three-level
class hierarchy:

    Lnyrqis/apk/GrandBase;   <init>()V, value()I = 10, skip()I = 33
    Lnyrqis/apk/Base;        extends GrandBase; <init>()V, value()I = 20,
                             callGrand()I   invoke-super GrandBase.value -> 10
                             dispatch()I    invoke-virtual value -> override
    Lnyrqis/apk/Derived;     extends Base; <init>()V, value()I = super+2 -> 22,
                             skip()I = invoke-super GrandBase.skip + 1 -> 34
    Lnyrqis/apk/SuperFlow;
        derivedValue()I        new Derived, invoke-virtual Base.value -> 22
        baseValue()I           new Base, invoke-virtual Base.value -> 20
        grandValue()I          new GrandBase, invoke-virtual GrandBase.value -> 10
        callGrandOnDerived()I  new Derived, invoke-virtual Base.callGrand
                               -> Base's invoke-super must use Base's super
                                  (GrandBase), not the receiver's -> 10
        dispatchThroughBase()I new Derived, invoke-virtual Base.dispatch
                               -> virtual call inside Base must still pick the
                                  override -> 22
        skipChain()I           new Derived, invoke-virtual GrandBase.skip
                               -> 34 (Derived override wins for virtual dispatch)
        superNull()I           invoke-super Base.value on null -> NullReference
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_super.dex"

EXPECTED_SHA256 = "d08f3a5ba8801303424ca10e244d7fa5bc420ca0b13e782990b6e2156174bdc8"
EXPECTED_SIZE = 1508

OBJECT = b"Ljava/lang/Object;"
GRAND = b"Lnyrqis/apk/GrandBase;"
BASE = b"Lnyrqis/apk/Base;"
DERIVED = b"Lnyrqis/apk/Derived;"
FLOW = b"Lnyrqis/apk/SuperFlow;"
SOURCE = b"SuperFlow.java"


def c4(reg, value):
    return [0x12 | (reg << 8) | ((value & 0xF) << 12)]


def c16(reg, value):
    return [0x13 | (reg << 8), value & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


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
    assert 0 <= count <= 5
    g = regs[4] if count == 5 else 0
    unit0 = opcode | (count << 12) | (g << 8)
    unit1 = method_idx & 0xFFFF
    unit2 = 0
    for position, reg in enumerate(regs[:4]):
        unit2 |= (reg & 0xF) << (4 * position)
    return [unit0, unit1, unit2]


def build_dex() -> bytes:
    strings = [
        OBJECT,
        GRAND,
        BASE,
        DERIVED,
        FLOW,
        SOURCE,
        b"<init>",
        b"value",
        b"skip",
        b"callGrand",
        b"dispatch",
        b"derivedValue",
        b"baseValue",
        b"grandValue",
        b"callGrandOnDerived",
        b"dispatchThroughBase",
        b"skipChain",
        b"superNull",
        b"I",
        b"V",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, GRAND, BASE, DERIVED, FLOW, b"I", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [(b"I", ()), (b"V", ())]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (GRAND, b"<init>", (b"V", ())),
        (GRAND, b"value", (b"I", ())),
        (GRAND, b"skip", (b"I", ())),
        (BASE, b"<init>", (b"V", ())),
        (BASE, b"value", (b"I", ())),
        (BASE, b"callGrand", (b"I", ())),
        (BASE, b"dispatch", (b"I", ())),
        (DERIVED, b"<init>", (b"V", ())),
        (DERIVED, b"value", (b"I", ())),
        (DERIVED, b"skip", (b"I", ())),
        (FLOW, b"derivedValue", (b"I", ())),
        (FLOW, b"baseValue", (b"I", ())),
        (FLOW, b"grandValue", (b"I", ())),
        (FLOW, b"callGrandOnDerived", (b"I", ())),
        (FLOW, b"dispatchThroughBase", (b"I", ())),
        (FLOW, b"skipChain", (b"I", ())),
        (FLOW, b"superNull", (b"I", ())),
    ]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name): i for i, (cls, name, _proto) in enumerate(method_defs)}
    PROTO_OF = {(cls, name): proto for cls, name, proto in method_defs}

    def init_units(superclass):
        return invoke(0x70, [0], M[(superclass, b"<init>")]) + return_void()

    def const_units(value):
        return c16(0, value) + ret(0)

    def super_units(superclass, add):
        # this = p0 = reg 1; v0 = result, v1 = temp after the call.
        units = invoke(0x6F, [1], M[(superclass, b"value")])
        units += move_result(0) + c4(1, add) + add_int(0, 0, 1) + ret(0)
        return units

    def derived_skip_units():
        units = invoke(0x6F, [1], M[(GRAND, b"skip")])
        units += move_result(0) + c4(1, 1) + add_int(0, 0, 1) + ret(0)
        return units

    def call_on(instance_cls, method_cls, opcode, name):
        units = new_instance(0, T[instance_cls])
        units += invoke(0x70, [0], M[(instance_cls, b"<init>")])
        units += invoke(opcode, [0], M[(method_cls, name)])
        units += move_result(0) + ret(0)
        return units

    def super_null_units():
        return c4(0, 0) + invoke(0x6F, [0], M[(BASE, b"value")]) + move_result(0) + ret(0)

    # (units, regs_size, ins_size, outs_size)
    builders = {
        (GRAND, b"<init>"): lambda: (init_units(OBJECT), 1, 1, 1),
        (GRAND, b"value"): lambda: (const_units(10), 2, 1, 0),
        (GRAND, b"skip"): lambda: (const_units(33), 2, 1, 0),
        (BASE, b"<init>"): lambda: (init_units(GRAND), 1, 1, 1),
        (BASE, b"value"): lambda: (const_units(20), 2, 1, 0),
        (BASE, b"callGrand"): lambda: (
            invoke(0x6F, [1], M[(GRAND, b"value")]) + move_result(0) + ret(0),
            2,
            1,
            1,
        ),
        (BASE, b"dispatch"): lambda: (
            invoke(0x6E, [1], M[(BASE, b"value")]) + move_result(0) + ret(0),
            2,
            1,
            1,
        ),
        (DERIVED, b"<init>"): lambda: (init_units(BASE), 1, 1, 1),
        (DERIVED, b"value"): lambda: (super_units(BASE, 2), 2, 1, 1),
        (DERIVED, b"skip"): lambda: (derived_skip_units(), 2, 1, 1),
        (FLOW, b"derivedValue"): lambda: (
            call_on(DERIVED, BASE, 0x6E, b"value"),
            1,
            0,
            1,
        ),
        (FLOW, b"baseValue"): lambda: (
            call_on(BASE, BASE, 0x6E, b"value"),
            1,
            0,
            1,
        ),
        (FLOW, b"grandValue"): lambda: (
            call_on(GRAND, GRAND, 0x6E, b"value"),
            1,
            0,
            1,
        ),
        (FLOW, b"callGrandOnDerived"): lambda: (
            call_on(DERIVED, BASE, 0x6E, b"callGrand"),
            1,
            0,
            1,
        ),
        (FLOW, b"dispatchThroughBase"): lambda: (
            call_on(DERIVED, BASE, 0x6E, b"dispatch"),
            1,
            0,
            1,
        ),
        (FLOW, b"skipChain"): lambda: (
            call_on(DERIVED, GRAND, 0x6E, b"skip"),
            1,
            0,
            1,
        ),
        (FLOW, b"superNull"): lambda: (super_null_units(), 1, 0, 1),
    }

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    method_ids_off = proto_ids_off + 12 * len(protos)
    method_count = len(method_defs)
    class_defs_count = 4
    class_defs_off = method_ids_off + 8 * method_count
    string_data_off = class_defs_off + 32 * class_defs_count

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
        units, regs, ins, outs = builders[(cls, name)]()
        item = struct.pack("<HHHHII", regs, ins, outs, 0, 0, len(units))
        item += b"".join(struct.pack("<H", unit) for unit in units)
        code_items[method_idx] = item
        code_offsets[method_idx] = cursor
        cursor += dexfix.align4(len(item))

    class_datas = {}
    class_data_offsets = {}
    class_indexes = sorted([(T[cls], cls) for cls in (GRAND, BASE, DERIVED, FLOW)])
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
        protos_blob += struct.pack("<III", S[shorty], T[return_desc], 0)
    methods_blob = b""
    for cls, name, proto in method_defs:
        methods_blob += struct.pack("<HHI", T[cls], proto_index[proto], S[name])

    super_of = {GRAND: OBJECT, BASE: GRAND, DERIVED: BASE, FLOW: OBJECT}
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
            f"FAIL: classes_super.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
