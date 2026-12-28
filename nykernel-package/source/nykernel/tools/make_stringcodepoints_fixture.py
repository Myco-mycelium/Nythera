#!/usr/bin/env python3
"""Build `userprog/classes_stringcodepoints.dex`.

Proves java.lang.String code point methods over real UTF-16 code units:

    Lnyrqis/apk/CodePointFlow;
        atAscii()I             "abc".codePointAt(1) == 98
        atSurrogate()I         "A\\uD83D\\uDE00B".codePointAt(1) == 0x1F600
        atLowSurrogate()I      ...codePointAt(2) == 0xDE00
        atLast()I              ...codePointAt(3) == 66
        beforeAscii()I         "abc".codePointBefore(2) == 98
        beforeSurrogate()I     surrogate pair before index 3 == 0x1F600
        beforeStartCatch()I    index 0 throws StringIndexOutOfBoundsException
        countAscii()I          "abc".codePointCount(0, 3) == 3
        countSurrogate()I      surrogate string codePointCount(0, 4) == 3
        countEmpty()I          "" codePointCount(0, 0) == 0
        countBadRangeCatch()I  end < begin throws IndexOutOfBoundsException
        offsetAscii()I         "abc".offsetByCodePoints(0, 2) == 2
        offsetSurrogate()I     offsetByCodePoints(1, 1) == 3
        offsetNegative()I      offsetByCodePoints(3, -1) == 1
        offsetBadCatch()I      past-end offset throws IndexOutOfBoundsException
        atBadCatch()I          out-of-range index throws StringIndexOutOfBoundsException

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
OUT = ROOT / "userprog" / "classes_stringcodepoints.dex"

EXPECTED_SHA256 = "20410314f2e20eea8de42e4e2c4207efd6e967ea0b95f2f79526476a2d05653c"
EXPECTED_SIZE = 2608

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
FLOW = b"Lnyrqis/apk/CodePointFlow;"
SOURCE = b"CodePointFlow.java"
SIOOBE = b"Ljava/lang/StringIndexOutOfBoundsException;"
IOOBE = b"Ljava/lang/IndexOutOfBoundsException;"

ASCII = b"abc"
EMPTY = b""

FLOW_METHODS = [
    b"atAscii",
    b"atSurrogate",
    b"atLowSurrogate",
    b"atLast",
    b"beforeAscii",
    b"beforeSurrogate",
    b"beforeStartCatch",
    b"countAscii",
    b"countSurrogate",
    b"countEmpty",
    b"countBadRangeCatch",
    b"offsetAscii",
    b"offsetSurrogate",
    b"offsetNegative",
    b"offsetBadCatch",
    b"atBadCatch",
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


def c32(reg, value):
    value &= 0xFFFFFFFF
    return [0x14 | (reg << 8), value & 0xFFFF, (value >> 16) & 0xFFFF]


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_exception(reg):
    return [0x0D | (reg << 8)]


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
        FLOW,
        SOURCE,
        b"<init>",
        b"codePointAt",
        b"codePointBefore",
        b"codePointCount",
        b"offsetByCodePoints",
        b"I",
        b"V",
        b"II",
        b"III",
        b"VL",
        b"[C",
        SIOOBE,
        IOOBE,
        ASCII,
        EMPTY,
    ]
    strings += FLOW_METHODS
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            STRING,
            FLOW,
            b"I",
            b"V",
            SIOOBE,
            IOOBE,
            b"[C",
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    init_void = (b"V", ())
    flow_int = (b"I", ())
    string_i_i = (b"I", (b"I",))
    string_i_ii = (b"I", (b"I", b"I"))
    string_init_chars = (b"V", (b"[C",))

    protos = [init_void, flow_int, string_i_i, string_i_ii, string_init_chars]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (STRING, b"<init>", string_init_chars),
        (STRING, b"codePointAt", string_i_i),
        (STRING, b"codePointBefore", string_i_i),
        (STRING, b"codePointCount", string_i_ii),
        (STRING, b"offsetByCodePoints", string_i_ii),
    ]
    method_defs += [(FLOW, name, flow_int) for name in FLOW_METHODS]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    S_INIT_CHARS = (STRING, b"<init>", string_init_chars)
    S_AT = (STRING, b"codePointAt", string_i_i)
    S_BEFORE = (STRING, b"codePointBefore", string_i_i)
    S_COUNT = (STRING, b"codePointCount", string_i_ii)
    S_OFFSET = (STRING, b"offsetByCodePoints", string_i_ii)

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def build_surrogate(units, str_reg, array_reg, index_reg, value_reg):
        units += c32(index_reg, 4)
        units += [0x23 | (array_reg << 8) | (index_reg << 12), T[b"[C"]]
        for position, value in enumerate([65, 0xD83D, 0xDE00, 66]):
            units += c32(index_reg, position)
            units += c32(value_reg, value)
            units += [0x50 | (value_reg << 8), array_reg | (index_reg << 8)]
        units += [0x22 | (str_reg << 8), T[STRING]]
        units += invoke(0x70, [str_reg, array_reg], M[S_INIT_CHARS])
        return units

    def call_case(text, method, args, surrogate=False):
        if surrogate:
            units = build_surrogate([], 0, 1, 2, 3)
            arg_start = 4
        else:
            units = const_string(0, S[text])
            arg_start = 1
        next_reg = arg_start
        for value in args:
            units += c32(next_reg, value)
            next_reg += 1
        units += invoke(0x6E, [0] + list(range(arg_start, next_reg)), M[method])
        units += move_result(next_reg) + ret(next_reg)
        return units, next_reg + 1, 0, next_reg, ()

    def catch_case(text, method, args, exc_type):
        units = const_string(0, S[text])
        next_reg = 1
        for value in args:
            units += c32(next_reg, value)
            next_reg += 1
        units += invoke(0x6E, list(range(next_reg)), M[method])
        units += move_result(next_reg) + ret(next_reg)
        handler = len(units)
        units += move_exception(next_reg)
        units += c32(next_reg, 42)
        units += ret(next_reg)
        tries = [(0, handler, [(T[exc_type], handler)], None)]
        return units, next_reg + 1, 0, next_reg, tries

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"atAscii"): lambda: call_case(ASCII, S_AT, [1]),
        (FLOW, b"atSurrogate"): lambda: call_case(None, S_AT, [1], surrogate=True),
        (FLOW, b"atLowSurrogate"): lambda: call_case(None, S_AT, [2], surrogate=True),
        (FLOW, b"atLast"): lambda: call_case(None, S_AT, [3], surrogate=True),
        (FLOW, b"beforeAscii"): lambda: call_case(ASCII, S_BEFORE, [2]),
        (FLOW, b"beforeSurrogate"): lambda: call_case(None, S_BEFORE, [3], surrogate=True),
        (FLOW, b"beforeStartCatch"): lambda: catch_case(ASCII, S_BEFORE, [0], SIOOBE),
        (FLOW, b"countAscii"): lambda: call_case(ASCII, S_COUNT, [0, 3]),
        (FLOW, b"countSurrogate"): lambda: call_case(None, S_COUNT, [0, 4], surrogate=True),
        (FLOW, b"countEmpty"): lambda: call_case(EMPTY, S_COUNT, [0, 0]),
        (FLOW, b"countBadRangeCatch"): lambda: catch_case(ASCII, S_COUNT, [2, 1], IOOBE),
        (FLOW, b"offsetAscii"): lambda: call_case(ASCII, S_OFFSET, [0, 2]),
        (FLOW, b"offsetSurrogate"): lambda: call_case(None, S_OFFSET, [1, 1], surrogate=True),
        (FLOW, b"offsetNegative"): lambda: call_case(None, S_OFFSET, [3, -1], surrogate=True),
        (FLOW, b"offsetBadCatch"): lambda: catch_case(ASCII, S_OFFSET, [0, 5], IOOBE),
        (FLOW, b"atBadCatch"): lambda: catch_case(ASCII, S_AT, [9], SIOOBE),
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
            f"FAIL: classes_stringcodepoints.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
