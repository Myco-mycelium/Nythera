#!/usr/bin/env python3
"""Build `userprog/classes_type.dex`.

Exercises the Dalvik core's type instructions (`const-class`, `check-cast`,
`instance-of`):

    Lnyrqis/apk/Animal;         extends Object; <init>()V
    Lnyrqis/apk/Dog;            extends Animal implements Talker; <init>()V
    Lnyrqis/apk/Cat;            extends Animal; <init>()V
    Lnyrqis/apk/Speaker;        interface (no methods)
    Lnyrqis/apk/Talker;         interface extends Speaker (no methods)
    Lnyrqis/apk/TypeFlow;
        castOk()I              Dog check-cast Animal -> 1
        castNull()I            null check-cast Dog -> 2
        castBad()I             Dog check-cast Cat -> ClassCast
        castCatch()I           Dog check-cast Cat, catch ClassCastException -> 7
        isAnimal()I            Dog instance-of Animal -> 1
        isInterface()I         Dog instance-of Speaker through Talker -> 1
        isNotCat()I            Dog instance-of Cat -> 0
        nullInstance()I        null instance-of Dog -> 0
        classLiteralIsClass()I const-class Dog instance-of java.lang.Class -> 1
        classLiteralIsObject()I
                               const-class Dog instance-of Object -> 1
        classIdentity()I       two const-class Dog handles compare equal -> 1
        stringIsString()I      "hi" instance-of String -> 1
        stringIsAnimal()I      "hi" instance-of Animal -> 0
        arrayIsIntArray()I     int[2] instance-of [I -> 1
        arrayIsNotLongArray()I int[2] instance-of [J -> 0
        arrayIsObject()I       int[2] instance-of Object -> 1
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_type.dex"

EXPECTED_SHA256 = "6d9bb56f728bd219be86cf1cf12db91eeb3f7a6d6f820166ac31e4ff030dd374"
EXPECTED_SIZE = 1996

OBJECT = b"Ljava/lang/Object;"
ANIMAL = b"Lnyrqis/apk/Animal;"
DOG = b"Lnyrqis/apk/Dog;"
CAT = b"Lnyrqis/apk/Cat;"
SPEAKER = b"Lnyrqis/apk/Speaker;"
TALKER = b"Lnyrqis/apk/Talker;"
FLOW = b"Lnyrqis/apk/TypeFlow;"
STRING = b"Ljava/lang/String;"
CLASS = b"Ljava/lang/Class;"
CCE = b"Ljava/lang/ClassCastException;"
INT_ARRAY = b"[I"
LONG_ARRAY = b"[J"
SOURCE = b"TypeFlow.java"
TEXT = b"hi"


def c4(reg, value):
    return [0x12 | (reg << 8) | ((value & 0xF) << 12)]


def c16(reg, value):
    return [0x13 | (reg << 8), value & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx & 0xFFFF]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def const_class(reg, type_idx):
    return [0x1C | (reg << 8), type_idx & 0xFFFF]


def check_cast(reg, type_idx):
    return [0x1F | (reg << 8), type_idx & 0xFFFF]


def instance_of(dst, src, type_idx):
    return [0x20 | (dst << 8) | (src << 12), type_idx & 0xFFFF]


def if_eq(a, b, offset):
    return [0x32 | (a << 8) | (b << 12), offset & 0xFFFF]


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
        ANIMAL,
        DOG,
        CAT,
        SPEAKER,
        TALKER,
        FLOW,
        STRING,
        CLASS,
        CCE,
        INT_ARRAY,
        LONG_ARRAY,
        SOURCE,
        TEXT,
        b"<init>",
        b"castOk",
        b"castNull",
        b"castBad",
        b"castCatch",
        b"isAnimal",
        b"isInterface",
        b"isNotCat",
        b"nullInstance",
        b"classLiteralIsClass",
        b"classLiteralIsObject",
        b"classIdentity",
        b"stringIsString",
        b"stringIsAnimal",
        b"arrayIsIntArray",
        b"arrayIsNotLongArray",
        b"arrayIsObject",
        b"I",
        b"V",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            ANIMAL,
            DOG,
            CAT,
            SPEAKER,
            TALKER,
            FLOW,
            STRING,
            CLASS,
            CCE,
            INT_ARRAY,
            LONG_ARRAY,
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

    flow_methods = [
        b"castOk",
        b"castNull",
        b"castBad",
        b"castCatch",
        b"isAnimal",
        b"isInterface",
        b"isNotCat",
        b"nullInstance",
        b"classLiteralIsClass",
        b"classLiteralIsObject",
        b"classIdentity",
        b"stringIsString",
        b"stringIsAnimal",
        b"arrayIsIntArray",
        b"arrayIsNotLongArray",
        b"arrayIsObject",
    ]
    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (ANIMAL, b"<init>", (b"V", ())),
        (DOG, b"<init>", (b"V", ())),
        (CAT, b"<init>", (b"V", ())),
    ]
    method_defs += [(FLOW, name, (b"I", ())) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name): i for i, (cls, name, _proto) in enumerate(method_defs)}

    def init_units(superclass):
        units = invoke(0x70, [0], M[(superclass, b"<init>")]) + return_void()
        return units, 1, 1, 1, ()

    def make_dog():
        return new_instance(0, T[DOG]) + invoke(0x70, [0], M[(DOG, b"<init>")])

    def const_units(value):
        return c16(0, value) + ret(0), 2, 0, 0, ()

    def cast_ok():
        units = make_dog() + check_cast(0, T[ANIMAL]) + c16(1, 1) + ret(1)
        return units, 2, 0, 1, ()

    def cast_null():
        units = c4(0, 0) + check_cast(0, T[DOG]) + c16(1, 2) + ret(1)
        return units, 2, 0, 0, ()

    def cast_bad():
        units = make_dog() + check_cast(0, T[CAT]) + c16(1, 3) + ret(1)
        return units, 2, 0, 1, ()

    def cast_catch():
        units = make_dog() + check_cast(0, T[CAT])
        assert len(units) == 7
        units += c16(1, 3) + ret(1)
        assert len(units) == 10
        units += c16(1, 7) + ret(1)
        return units, 2, 0, 1, [(0, 7, [(T[CCE], 10)], None)]

    def instance_check(target_type, expected):
        units = make_dog() + instance_of(1, 0, target_type) + ret(1)
        return units, 2, 0, 1, ()

    def null_instance():
        units = c4(0, 0) + instance_of(1, 0, T[DOG]) + ret(1)
        return units, 2, 0, 0, ()

    def class_check(target_type):
        units = const_class(0, T[DOG]) + instance_of(1, 0, target_type) + ret(1)
        return units, 2, 0, 0, ()

    def class_identity():
        units = const_class(0, T[DOG]) + const_class(1, T[DOG])
        assert len(units) == 4
        units += if_eq(0, 1, 5)  # at pc 4, target 9
        units += c16(2, 0) + ret(2)
        assert len(units) == 9
        units += c4(2, 1) + ret(2)
        return units, 3, 0, 0, ()

    def string_check(target_type):
        units = const_string(0, S[TEXT]) + instance_of(1, 0, target_type) + ret(1)
        return units, 2, 0, 0, ()

    def array_check(target_type):
        units = c4(0, 2) + new_array(1, 0, T[INT_ARRAY])
        units += instance_of(2, 1, target_type) + ret(2)
        return units, 3, 0, 0, ()

    builders = {
        (ANIMAL, b"<init>"): lambda: init_units(OBJECT),
        (DOG, b"<init>"): lambda: init_units(ANIMAL),
        (CAT, b"<init>"): lambda: init_units(ANIMAL),
        (FLOW, b"castOk"): cast_ok,
        (FLOW, b"castNull"): cast_null,
        (FLOW, b"castBad"): cast_bad,
        (FLOW, b"castCatch"): cast_catch,
        (FLOW, b"isAnimal"): lambda: instance_check(T[ANIMAL], 1),
        (FLOW, b"isInterface"): lambda: instance_check(T[SPEAKER], 1),
        (FLOW, b"isNotCat"): lambda: instance_check(T[CAT], 0),
        (FLOW, b"nullInstance"): null_instance,
        (FLOW, b"classLiteralIsClass"): lambda: class_check(T[CLASS]),
        (FLOW, b"classLiteralIsObject"): lambda: class_check(T[OBJECT]),
        (FLOW, b"classIdentity"): class_identity,
        (FLOW, b"stringIsString"): lambda: string_check(T[STRING]),
        (FLOW, b"stringIsAnimal"): lambda: string_check(T[ANIMAL]),
        (FLOW, b"arrayIsIntArray"): lambda: array_check(T[INT_ARRAY]),
        (FLOW, b"arrayIsNotLongArray"): lambda: array_check(T[LONG_ARRAY]),
        (FLOW, b"arrayIsObject"): lambda: array_check(T[OBJECT]),
    }

    class_names = [ANIMAL, DOG, CAT, SPEAKER, TALKER, FLOW]
    class_defs_count = len(class_names)
    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    method_ids_off = proto_ids_off + 12 * len(protos)
    method_count = len(method_defs)
    class_defs_off = method_ids_off + 8 * method_count
    type_list_off = dexfix.align4(class_defs_off + 32 * class_defs_count)
    # Two one-element interface lists: [Speaker] for Talker, [Talker] for Dog.
    speaker_list_off = type_list_off
    talker_list_off = type_list_off + 8
    string_data_off = type_list_off + 16

    strings_blob = bytearray()
    string_offsets = []
    for text in strings:
        string_offsets.append(string_data_off + len(strings_blob))
        strings_blob += uleb(len(text)) + text + b"\x00"
    code_base = dexfix.align4(string_data_off + len(strings_blob))

    code_items = {}
    code_offsets = {}
    cursor = code_base
    for method_idx, (cls, name, _proto) in enumerate(method_defs):
        body = builders.get((cls, name))
        if body is None:
            continue
        units, regs, ins, outs, tries = body()
        item = code_item(units, regs, ins, outs, tries)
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
                flags = 0x0009 if cls == FLOW else 0x0001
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
        (0x0006, class_defs_count, class_defs_off),
        (0x1001, 2, type_list_off),
        (0x2002, len(strings), string_data_off),
        (0x2001, len(code_items), code_offsets[min(code_offsets)]),
        (0x2000, 4, class_data_offsets[class_indexes[0][1]]),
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
        struct.pack("<IH", 1, T[SPEAKER])
        + b"\x00\x00"
        + struct.pack("<IH", 1, T[TALKER])
        + b"\x00\x00"
    )
    assert len(type_lists_blob) == 16

    super_of = {
        ANIMAL: OBJECT,
        DOG: ANIMAL,
        CAT: ANIMAL,
        SPEAKER: OBJECT,
        TALKER: OBJECT,
        FLOW: OBJECT,
    }
    interfaces_off_of = {
        ANIMAL: 0,
        DOG: talker_list_off,
        CAT: 0,
        SPEAKER: 0,
        TALKER: speaker_list_off,
        FLOW: 0,
    }
    class_defs_blob = b""
    for class_idx, cls in class_indexes:
        if cls in (SPEAKER, TALKER):
            access = 0x0601
            class_data_off = 0
        elif cls == FLOW:
            access = 0x0001
            class_data_off = class_data_offsets[cls]
        else:
            access = 0x0001
            class_data_off = class_data_offsets[cls]
        class_defs_blob += struct.pack(
            "<8I",
            class_idx,
            access,
            T[super_of[cls]],
            interfaces_off_of[cls],
            S[SOURCE],
            0,
            class_data_off,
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
        if cls not in class_datas:
            continue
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
            f"FAIL: classes_type.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
