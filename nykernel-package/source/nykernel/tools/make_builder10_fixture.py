#!/usr/bin/env python3
"""Build `userprog/classes_builder10.dex`.

Proves StringBuilder capacity, ensureCapacity and trimToSize:

    Lnyrqis/apk/Builder10Flow;
        defaultCapacity()I       new StringBuilder().capacity() == 16
        capacityCtor()I          new StringBuilder(32).capacity() == 32
        capacityCtorZero()I      new StringBuilder(0).capacity() == 0
        stringCtorCapacity()I    new StringBuilder("abc").capacity() == 19
        appendWithin()I          append 3 chars keeps capacity 16
        appendGrow()I            append 20 chars grows capacity to 20
        ensureGrow()I            ensureCapacity(128) grows capacity to 128
        ensureNegative()I        ensureCapacity(-1) keeps capacity 16
        trimToSize()I            trimToSize on "abcdef" gives capacity 6
        trimThenAppend()I        append past trimmed capacity gives 26
        ctorNegativeCatch()I     new StringBuilder(-1) throws NASE -> 42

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
OUT = ROOT / "userprog" / "classes_builder10.dex"

EXPECTED_SHA256 = "5970c5d923aaf0e66fa306b5d7466c9d328acb5b7e09a8e723baf47d5f2dd91f"
EXPECTED_SIZE = 1756

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
BUILDER = b"Ljava/lang/StringBuilder;"
FLOW = b"Lnyrqis/apk/Builder10Flow;"
SOURCE = b"Builder10Flow.java"
NASE = b"Ljava/lang/NegativeArraySizeException;"

ABC = b"abc"
TWENTY = b"abcdefghijklmnopqrst"
SIX = b"abcdef"
TWENTY_SIX = b"ghijklmnopqrstuvwxyz"

FLOW_METHODS = [
    b"defaultCapacity",
    b"capacityCtor",
    b"capacityCtorZero",
    b"stringCtorCapacity",
    b"appendWithin",
    b"appendGrow",
    b"ensureGrow",
    b"ensureNegative",
    b"trimToSizeCase",
    b"trimThenAppend",
    b"ctorNegativeCatch",
]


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


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def c4(reg, value):
    return [0x12 | (reg << 8) | ((value & 0xF) << 12)]


def c32(reg, value):
    value &= 0xFFFFFFFF
    return [0x14 | (reg << 8), value & 0xFFFF, (value >> 16) & 0xFFFF]


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_result_object(reg):
    return [0x0C | (reg << 8)]


def move_exception(reg):
    return [0x0D | (reg << 8)]


def ret(reg):
    return [0x0F | (reg << 8)]


def return_void():
    return [0x0E]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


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
            handlers_blob += sleb(size)
            for type_idx, addr in catches:
                handlers_blob += uleb(type_idx) + uleb(addr)
            if catch_all is not None:
                handlers_blob += uleb(catch_all)
        prefix = uleb(len(tries))
        for (start, count, _catches, _catch_all), offset in zip(tries, offsets):
            item += struct.pack("<IHH", start, count, len(prefix) + offset)
        item += prefix + handlers_blob
    return bytes(item)


def build_dex() -> bytes:
    strings = [
        OBJECT,
        STRING,
        BUILDER,
        FLOW,
        SOURCE,
        NASE,
        b"<init>",
        b"append",
        b"capacity",
        b"ensureCapacity",
        b"trimToSize",
        b"I",
        b"V",
        b"VI",
        b"VL",
        b"LL",
        ABC,
        TWENTY,
        SIX,
        TWENTY_SIX,
    ]
    strings += FLOW_METHODS
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            STRING,
            BUILDER,
            FLOW,
            b"I",
            b"V",
            NASE,
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    init_void = (b"V", ())
    flow_int = (b"I", ())
    builder_init_int = (b"V", (b"I",))
    builder_init_string = (b"V", (STRING,))
    builder_append_string = (BUILDER, (STRING,))
    builder_capacity = flow_int
    builder_ensure = builder_init_int
    builder_trim = init_void

    protos = [
        init_void,
        flow_int,
        builder_init_int,
        builder_init_string,
        builder_append_string,
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (BUILDER, b"<init>", init_void),
        (BUILDER, b"<init>", builder_init_int),
        (BUILDER, b"<init>", builder_init_string),
        (BUILDER, b"append", builder_append_string),
        (BUILDER, b"capacity", builder_capacity),
        (BUILDER, b"ensureCapacity", builder_ensure),
        (BUILDER, b"trimToSize", builder_trim),
    ]
    method_defs += [(FLOW, name, flow_int) for name in FLOW_METHODS]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    B_INIT = (BUILDER, b"<init>", init_void)
    B_INIT_I = (BUILDER, b"<init>", builder_init_int)
    B_INIT_S = (BUILDER, b"<init>", builder_init_string)
    B_APPEND = (BUILDER, b"append", builder_append_string)
    B_CAP = (BUILDER, b"capacity", builder_capacity)
    B_ENSURE = (BUILDER, b"ensureCapacity", builder_ensure)
    B_TRIM = (BUILDER, b"trimToSize", builder_trim)

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def fresh_builder(reg):
        return new_instance(reg, T[BUILDER]) + invoke(0x70, [reg], M[B_INIT])

    def default_capacity():
        units = fresh_builder(0)
        units += invoke(0x6E, [0], M[B_CAP]) + move_result(1) + ret(1)
        return units, 2, 0, 1, ()

    def capacity_ctor(value):
        units = new_instance(0, T[BUILDER]) + c32(1, value)
        units += invoke(0x70, [0, 1], M[B_INIT_I])
        units += invoke(0x6E, [0], M[B_CAP]) + move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def string_ctor_capacity():
        units = const_string(0, S[ABC]) + new_instance(1, T[BUILDER])
        units += invoke(0x70, [1, 0], M[B_INIT_S])
        units += invoke(0x6E, [1], M[B_CAP]) + move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def append_capacity(text):
        units = fresh_builder(0) + const_string(1, S[text])
        units += invoke(0x6E, [0, 1], M[B_APPEND]) + move_result_object(2)
        units += invoke(0x6E, [0], M[B_CAP]) + move_result(3) + ret(3)
        return units, 4, 0, 2, ()

    def ensure_after(value):
        units = fresh_builder(0) + c32(1, value)
        units += invoke(0x6E, [0, 1], M[B_ENSURE])
        units += invoke(0x6E, [0], M[B_CAP]) + move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def trim_case():
        units = fresh_builder(0) + const_string(1, S[SIX])
        units += invoke(0x6E, [0, 1], M[B_APPEND]) + move_result_object(2)
        units += invoke(0x6E, [0], M[B_TRIM])
        units += invoke(0x6E, [0], M[B_CAP]) + move_result(3) + ret(3)
        return units, 4, 0, 2, ()

    def trim_append_case():
        units = fresh_builder(0) + const_string(1, S[SIX])
        units += invoke(0x6E, [0, 1], M[B_APPEND]) + move_result_object(2)
        units += invoke(0x6E, [0], M[B_TRIM])
        units += const_string(3, S[TWENTY_SIX])
        units += invoke(0x6E, [0, 3], M[B_APPEND]) + move_result_object(2)
        units += invoke(0x6E, [0], M[B_CAP]) + move_result(4) + ret(4)
        return units, 5, 0, 2, ()

    def negative_ctor_catch():
        units = new_instance(0, T[BUILDER]) + c32(1, -1)
        units += invoke(0x70, [0, 1], M[B_INIT_I])
        units += c32(2, 99) + ret(2)
        handler = len(units)
        units += move_exception(2) + c32(2, 42) + ret(2)
        tries = [(0, handler, [(T[NASE], handler)], None)]
        return units, 3, 0, 2, tries

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"defaultCapacity"): default_capacity,
        (FLOW, b"capacityCtor"): lambda: capacity_ctor(32),
        (FLOW, b"capacityCtorZero"): lambda: capacity_ctor(0),
        (FLOW, b"stringCtorCapacity"): string_ctor_capacity,
        (FLOW, b"appendWithin"): lambda: append_capacity(ABC),
        (FLOW, b"appendGrow"): lambda: append_capacity(TWENTY),
        (FLOW, b"ensureGrow"): lambda: ensure_after(128),
        (FLOW, b"ensureNegative"): lambda: ensure_after(-1),
        (FLOW, b"trimToSizeCase"): trim_case,
        (FLOW, b"trimThenAppend"): trim_append_case,
        (FLOW, b"ctorNegativeCatch"): negative_ctor_catch,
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
            if desc.startswith(b"L") or desc.startswith(b"["):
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
            f"FAIL: classes_builder10.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
