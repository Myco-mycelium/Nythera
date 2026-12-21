#!/usr/bin/env python3
"""Build `userprog/classes_interface.dex`.

Exercises the Dalvik core's interface default-method dispatch:

    Lnyrqis/apk/Greeter;        interface
        greet()I                default method (code) -> 7
        abstractValue()I        abstract declaration (no code)
    Lnyrqis/apk/SubGreeter;     interface implements Greeter
        extra()I                default method (code) -> 9
    Lnyrqis/apk/Impl;           implements Greeter; <init>()V only
    Lnyrqis/apk/ImplSub;        implements SubGreeter; <init>()V only
    Lnyrqis/apk/ImplOverride;   implements Greeter; greet()I -> 20
    Lnyrqis/apk/Parent;         implements Greeter; <init>()V only
    Lnyrqis/apk/Child;          extends Parent; <init>()V only
    Lnyrqis/apk/InterfaceFlow;
        defaultGreet()I                    Impl.greet via invoke-interface -> 7
        overrideGreet()I                   ImplOverride.greet -> 20
        subDefaultExtra()I                 ImplSub.extra -> 9
        inheritedInterfaceDefault()I       ImplSub.greet through SubGreeter
                                           -> Greeter -> 7
        inheritedFromSuperclassInterface()I
                                           Child.greet through Parent's
                                           Greeter interface -> 7
        abstractCall()I                    Impl.abstractValue (declared abstract,
                                           no implementation) -> MethodHasNoCode
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_interface.dex"

EXPECTED_SHA256 = "2359d476756aa248120f5655e99c4bfe03ceb3f98f603e9e10c92ff7e6c7372c"
EXPECTED_SIZE = 1692

OBJECT = b"Ljava/lang/Object;"
GREETER = b"Lnyrqis/apk/Greeter;"
SUBGREETER = b"Lnyrqis/apk/SubGreeter;"
IMPL = b"Lnyrqis/apk/Impl;"
IMPLSUB = b"Lnyrqis/apk/ImplSub;"
IMPLOVERRIDE = b"Lnyrqis/apk/ImplOverride;"
PARENT = b"Lnyrqis/apk/Parent;"
CHILD = b"Lnyrqis/apk/Child;"
FLOW = b"Lnyrqis/apk/InterfaceFlow;"
SOURCE = b"InterfaceFlow.java"


def c4(reg, value):
    return [0x12 | (reg << 8) | ((value & 0xF) << 12)]


def c16(reg, value):
    return [0x13 | (reg << 8), value & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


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
        GREETER,
        SUBGREETER,
        IMPL,
        IMPLSUB,
        IMPLOVERRIDE,
        PARENT,
        CHILD,
        FLOW,
        SOURCE,
        b"<init>",
        b"greet",
        b"abstractValue",
        b"extra",
        b"defaultGreet",
        b"overrideGreet",
        b"subDefaultExtra",
        b"inheritedInterfaceDefault",
        b"inheritedFromSuperclassInterface",
        b"abstractCall",
        b"I",
        b"V",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            GREETER,
            SUBGREETER,
            IMPL,
            IMPLSUB,
            IMPLOVERRIDE,
            PARENT,
            CHILD,
            FLOW,
            b"I",
            b"V",
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [(b"I", ()), (b"V", ())]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (GREETER, b"abstractValue", (b"I", ())),
        (GREETER, b"greet", (b"I", ())),
        (SUBGREETER, b"extra", (b"I", ())),
        (IMPL, b"<init>", (b"V", ())),
        (IMPLSUB, b"<init>", (b"V", ())),
        (IMPLOVERRIDE, b"<init>", (b"V", ())),
        (IMPLOVERRIDE, b"greet", (b"I", ())),
        (PARENT, b"<init>", (b"V", ())),
        (CHILD, b"<init>", (b"V", ())),
        (FLOW, b"defaultGreet", (b"I", ())),
        (FLOW, b"overrideGreet", (b"I", ())),
        (FLOW, b"subDefaultExtra", (b"I", ())),
        (FLOW, b"inheritedInterfaceDefault", (b"I", ())),
        (FLOW, b"inheritedFromSuperclassInterface", (b"I", ())),
        (FLOW, b"abstractCall", (b"I", ())),
    ]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name): i for i, (cls, name, _proto) in enumerate(method_defs)}

    def init_units(superclass):
        return invoke(0x70, [0], M[(superclass, b"<init>")]) + return_void()

    def const_units(value):
        # const/4 holds a signed 4-bit literal (-8..7); use const/16 for 8+.
        return c16(0, value) + ret(0)

    def call_on(instance_cls, method_cls, opcode, name):
        units = new_instance(0, T[instance_cls])
        units += invoke(0x70, [0], M[(instance_cls, b"<init>")])
        units += invoke(opcode, [0], M[(method_cls, name)])
        units += move_result(0) + ret(0)
        return units

    # method key -> (units, regs_size, ins_size, outs_size); None means the
    # method is abstract and has no code item.
    bodies = {
        (GREETER, b"abstractValue"): None,
        (GREETER, b"greet"): (const_units(7), 2, 1, 0),
        (SUBGREETER, b"extra"): (const_units(9), 2, 1, 0),
        (IMPL, b"<init>"): (init_units(OBJECT), 1, 1, 1),
        (IMPLSUB, b"<init>"): (init_units(OBJECT), 1, 1, 1),
        (IMPLOVERRIDE, b"<init>"): (init_units(OBJECT), 1, 1, 1),
        (IMPLOVERRIDE, b"greet"): (const_units(20), 2, 1, 0),
        (PARENT, b"<init>"): (init_units(OBJECT), 1, 1, 1),
        (CHILD, b"<init>"): (init_units(PARENT), 1, 1, 1),
        (FLOW, b"defaultGreet"): (
            call_on(IMPL, GREETER, 0x72, b"greet"),
            1,
            0,
            1,
        ),
        (FLOW, b"overrideGreet"): (
            call_on(IMPLOVERRIDE, GREETER, 0x72, b"greet"),
            1,
            0,
            1,
        ),
        (FLOW, b"subDefaultExtra"): (
            call_on(IMPLSUB, SUBGREETER, 0x72, b"extra"),
            1,
            0,
            1,
        ),
        (FLOW, b"inheritedInterfaceDefault"): (
            call_on(IMPLSUB, GREETER, 0x72, b"greet"),
            1,
            0,
            1,
        ),
        (FLOW, b"inheritedFromSuperclassInterface"): (
            call_on(CHILD, GREETER, 0x72, b"greet"),
            1,
            0,
            1,
        ),
        (FLOW, b"abstractCall"): (
            call_on(IMPL, GREETER, 0x72, b"abstractValue"),
            1,
            0,
            1,
        ),
    }

    class_names = [GREETER, SUBGREETER, IMPL, IMPLSUB, IMPLOVERRIDE, PARENT, CHILD, FLOW]
    class_defs_count = len(class_names)
    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    method_ids_off = proto_ids_off + 12 * len(protos)
    method_count = len(method_defs)
    class_defs_off = method_ids_off + 8 * method_count
    type_list_off = dexfix.align4(class_defs_off + 32 * class_defs_count)
    # Two one-element interface lists: [Greeter] and [SubGreeter], 8 bytes each.
    greeter_list_off = type_list_off
    subgreeter_list_off = type_list_off + 8
    string_data_off = type_list_off + 16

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
        body = bodies.get((cls, name))
        if body is None:
            continue
        units, regs, ins, outs = body
        item = struct.pack("<HHHHII", regs, ins, outs, 0, 0, len(units))
        item += b"".join(struct.pack("<H", unit) for unit in units)
        code_items[method_idx] = item
        code_offsets[method_idx] = cursor
        cursor += dexfix.align4(len(item))

    class_datas = {}
    class_data_offsets = {}
    class_indexes = sorted([(T[cls], cls) for cls in class_names])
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
                if cls == FLOW:
                    flags = 0x0009
                elif cls in (GREETER, SUBGREETER):
                    flags = 0x0401 if bodies.get((cls, method_defs[method_idx][1])) is None else 0x0001
                else:
                    flags = 0x0001
                data += dexfix.uleb128(method_idx - previous)
                data += dexfix.uleb128(flags)
                data += dexfix.uleb128(code_offsets.get(method_idx, 0))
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
        (0x1001, 2, type_list_off),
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

    type_lists_blob = (
        struct.pack("<IH", 1, T[GREETER])
        + b"\x00\x00"
        + struct.pack("<IH", 1, T[SUBGREETER])
        + b"\x00\x00"
    )
    assert len(type_lists_blob) == 16

    super_of = {
        GREETER: OBJECT,
        SUBGREETER: OBJECT,
        IMPL: OBJECT,
        IMPLSUB: OBJECT,
        IMPLOVERRIDE: OBJECT,
        PARENT: OBJECT,
        CHILD: PARENT,
        FLOW: OBJECT,
    }
    interfaces_off_of = {
        GREETER: 0,
        SUBGREETER: greeter_list_off,
        IMPL: greeter_list_off,
        IMPLSUB: subgreeter_list_off,
        IMPLOVERRIDE: greeter_list_off,
        PARENT: greeter_list_off,
        CHILD: 0,
        FLOW: 0,
    }
    class_defs_blob = b""
    for class_idx, cls in class_indexes:
        access = 0x0601 if cls in (GREETER, SUBGREETER) else 0x0001
        class_defs_blob += struct.pack(
            "<8I",
            class_idx,
            access,
            T[super_of[cls]],
            interfaces_off_of[cls],
            S[SOURCE],
            0,
            class_data_offsets[cls],
            0,
        )

    body = bytearray()
    body += header + string_ids + type_ids + protos_blob + methods_blob + class_defs_blob
    body += b"\x00" * (type_list_off - len(body))
    body += type_lists_blob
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
            f"FAIL: classes_interface.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
