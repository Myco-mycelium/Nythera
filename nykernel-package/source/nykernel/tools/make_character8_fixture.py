#!/usr/bin/env python3
"""Build `userprog/classes_character8.dex`.

Proves the `Character` char[] overloads over 39 cases:
codePointAt(char[],int) and (char[],int,int), codePointBefore(char[],int) and
(char[],int,int), codePointCount(char[],int,int) and
offsetByCodePoints(char[],int,int,int,int). Covers surrogate pairs, limits and
subarray starts, plus catchable NullPointerException and
IndexOutOfBoundsException refusals.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_character8.dex"

EXPECTED_SHA256 = "556262ca2e8d474d0d157f5090be9c9f243566f272e5ebd9fed7db91e87e0aca"
EXPECTED_SIZE = 5516

OBJECT = b"Ljava/lang/Object;"
CHARACTER = b"Ljava/lang/Character;"
FLOW = b"Lnyrqis/apk/Char8Flow;"
NPE = b"Ljava/lang/NullPointerException;"
IOOBE = b"Ljava/lang/IndexOutOfBoundsException;"
CHAR_ARRAY = b"[C"
SOURCE = b"Char8Flow.java"

I = b"I"
V = b"V"

INIT_VOID = (V, ())
FLOW_I = (I, ())

CASES = [
    (b"cpAtAscii", b"codePointAt", [0x41], [0], 0x41, None),
    (b"cpAtSurrogate", b"codePointAt", [0xD83D, 0xDE00], [0], 0x1F600, None),
    (b"cpAtLow", b"codePointAt", [0xD83D, 0xDE00], [1], 0xDE00, None),
    (b"cpAtNullCatch", b"codePointAt", None, [0], 1, NPE),
    (b"cpAtNegCatch", b"codePointAt", [0x41], [-1], 1, IOOBE),
    (b"cpAtLimitMid", b"codePointAt", [0xD83D, 0xDE00], [0, 1], 0xD83D, None),
    (b"cpAtLimitFull", b"codePointAt", [0xD83D, 0xDE00], [0, 2], 0x1F600, None),
    (b"cpAtLimitBadCatch", b"codePointAt", [0x41], [0, 2], 1, IOOBE),
    (b"cpAtLimitZeroCatch", b"codePointAt", [0x41], [0, 0], 1, IOOBE),
    (b"cpAtLimitNullCatch", b"codePointAt", None, [0, 1], 1, NPE),
    (b"cpBeforeAscii", b"codePointBefore", [0x41], [1], 0x41, None),
    (b"cpBeforeSurrogate", b"codePointBefore", [0xD83D, 0xDE00], [2], 0x1F600, None),
    (b"cpBeforeStartCatch", b"codePointBefore", [0x41], [0], 1, IOOBE),
    (b"cpBeforePastCatch", b"codePointBefore", [0x41], [2], 1, IOOBE),
    (b"cpBeforeNullCatch", b"codePointBefore", None, [1], 1, NPE),
    (b"cpBeforeStartArg", b"codePointBefore", [0xD83D, 0xDE00], [2, 1], 0xDE00, None),
    (b"cpBeforeStartArgMid", b"codePointBefore", [0xD83D, 0xDE00, 0x41], [3, 0], 0x41, None),
    (b"cpBeforeStartEqCatch", b"codePointBefore", [0x41], [1, 1], 1, IOOBE),
    (b"cpBeforeStartNegCatch", b"codePointBefore", [0x41], [1, -1], 1, IOOBE),
    (b"cpCountAscii", b"codePointCount", [0x41, 0x42], [0, 2], 2, None),
    (b"cpCountSurrogateRange", b"codePointCount", [0xD83D, 0xDE00, 0x41], [0, 2], 1, None),
    (b"cpCountSplitPair", b"codePointCount", [0xD83D, 0xDE00], [0, 1], 1, None),
    (b"cpCountEmpty", b"codePointCount", [0x41, 0x42], [2, 0], 0, None),
    (b"cpCountNullCatch", b"codePointCount", None, [0, 0], 1, NPE),
    (b"cpCountNegOffsetCatch", b"codePointCount", [0x41], [-1, 1], 1, IOOBE),
    (b"cpCountNegCountCatch", b"codePointCount", [0x41], [0, -1], 1, IOOBE),
    (b"cpCountPastCatch", b"codePointCount", [0x41], [1, 1], 1, IOOBE),
    (b"cpOffsetAscii", b"offsetByCodePoints", [0x41, 0x42, 0x43], [0, 3, 0, 2], 2, None),
    (b"cpOffsetSurrogate", b"offsetByCodePoints", [0xD83D, 0xDE00, 0x41], [0, 3, 0, 1], 2, None),
    (b"cpOffsetSurrogateBack", b"offsetByCodePoints", [0xD83D, 0xDE00, 0x41], [0, 3, 3, -1], 2, None),
    (b"cpOffsetPairBack", b"offsetByCodePoints", [0xD83D, 0xDE00, 0x41], [0, 3, 2, -1], 0, None),
    (b"cpOffsetZero", b"offsetByCodePoints", [0x41, 0x42], [0, 2, 1, 0], 1, None),
    (b"cpOffsetSubStart", b"offsetByCodePoints", [0x41, 0xD83D, 0xDE00, 0x41], [1, 2, 1, 1], 3, None),
    (b"cpOffsetOutCatch", b"offsetByCodePoints", [0x41], [0, 1, 1, 1], 1, IOOBE),
    (b"cpOffsetIndexBeforeStartCatch", b"offsetByCodePoints", [0x41, 0x42], [1, 1, 0, 0], 1, IOOBE),
    (b"cpOffsetIndexPastEndCatch", b"offsetByCodePoints", [0x41], [0, 1, 2, 0], 1, IOOBE),
    (b"cpOffsetNegStartCatch", b"offsetByCodePoints", [0x41], [-1, 1, 0, 0], 1, IOOBE),
    (b"cpOffsetNegCountCatch", b"offsetByCodePoints", [0x41], [0, -1, 0, 0], 1, IOOBE),
    (b"cpOffsetSubPastCatch", b"offsetByCodePoints", [0x41, 0x42], [1, 2, 1, 0], 1, IOOBE),
    (b"cpOffsetNullCatch", b"offsetByCodePoints", None, [0, 1, 0, 0], 1, NPE),
    (b"cpOffsetIndexEndZero", b"offsetByCodePoints", [0x41, 0x42], [0, 2, 2, 0], 2, None),
]
CASE_NAMES = [case[0] for case in CASES]

PROTO_FOR_METHOD = {
    b"codePointAt": (I, (CHAR_ARRAY, I)),
    b"codePointBefore": (I, (CHAR_ARRAY, I)),
    b"codePointCount": (I, (CHAR_ARRAY, I, I)),
    b"offsetByCodePoints": (I, (CHAR_ARRAY, I, I, I, I)),
}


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
    assert -8 <= value <= 7
    return [0x12 | (reg << 8) | ((value & 0xF) << 12)]


def c16(reg, value):
    assert -32768 <= value <= 32767
    return [0x13 | (reg << 8), value & 0xFFFF]


def c32(reg, value):
    value &= 0xFFFFFFFF
    return [0x14 | (reg << 8), value & 0xFFFF, (value >> 16) & 0xFFFF]


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx & 0xFFFF]


def aput_char(value_reg, array_reg, index_reg):
    return [0x50 | (value_reg << 8), array_reg | (index_reg << 8)]


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_exception(reg):
    return [0x0D | (reg << 8)]


def instance_of(dst, src, type_idx):
    return [0x20 | (dst << 8) | (src << 12), type_idx & 0xFFFF]


def if_nez(reg, offset):
    return [0x39 | (reg << 8), offset & 0xFFFF]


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
    protos = [INIT_VOID, FLOW_I, PROTO_FOR_METHOD[b"codePointAt"], PROTO_FOR_METHOD[b"codePointCount"]]
    protos += [PROTO_FOR_METHOD[b"offsetByCodePoints"]]
    protos.sort(key=lambda p: (p[0], tuple(p[1])))

    method_defs = [
        (OBJECT, b"<init>", INIT_VOID),
        (FLOW, b"<init>", INIT_VOID),
        (CHARACTER, b"codePointAt", PROTO_FOR_METHOD[b"codePointAt"]),
        (CHARACTER, b"codePointAt", PROTO_FOR_METHOD[b"codePointCount"]),
        (CHARACTER, b"codePointBefore", PROTO_FOR_METHOD[b"codePointAt"]),
        (CHARACTER, b"codePointBefore", PROTO_FOR_METHOD[b"codePointCount"]),
        (CHARACTER, b"codePointCount", PROTO_FOR_METHOD[b"codePointCount"]),
        (CHARACTER, b"offsetByCodePoints", PROTO_FOR_METHOD[b"offsetByCodePoints"]),
    ]
    method_defs += [(FLOW, name, FLOW_I) for name in CASE_NAMES]

    texts = [
        OBJECT,
        CHARACTER,
        FLOW,
        NPE,
        IOOBE,
        CHAR_ARRAY,
        SOURCE,
        b"<init>",
        b"codePointAt",
        b"codePointBefore",
        b"codePointCount",
        b"offsetByCodePoints",
    ]
    for _name, _method, _chars, _args, _expected, _catch in CASES:
        texts.append(_name)
    strings = list(dict.fromkeys(texts))

    def shorty_char(desc):
        if desc in (b"Z", b"B", b"C", b"S", b"I", b"J", b"F", b"D", b"V"):
            return desc
        return b"L"

    for proto in protos:
        strings.append(shorty_char(proto[0]) + b"".join(shorty_char(p) for p in proto[1]))
    strings = list(dict.fromkeys(strings + [I, V]))
    order, S = dexfix.canonical_string_order(strings)

    descriptors = sorted({OBJECT, CHARACTER, FLOW, NPE, IOOBE, CHAR_ARRAY, I, V}, key=lambda d: S[d])
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}
    # Offset 5-arg invokes use the 3-unit invoke; keep method indexes stable.
    def method_idx(cls, name, proto):
        return M[(cls, name, proto)]

    def init_method():
        units = invoke(0x70, [0], method_idx(OBJECT, b"<init>", INIT_VOID)) + return_void()
        return units, 1, 1, 1, ()

    def build_case(chars, method_name, args, catch):
        if len(args) == 1:
            proto = (I, (CHAR_ARRAY, I))
        elif len(args) == 2:
            proto = (I, (CHAR_ARRAY, I, I))
        else:
            proto = (I, (CHAR_ARRAY, I, I, I, I))
        units = []
        if chars is None:
            units += c4(0, 0)
        else:
            units += c16(1, len(chars))
            units += new_array(0, 1, T[CHAR_ARRAY])
            for position, unit in enumerate(chars):
                units += c16(1, position)
                units += c32(2, unit)
                units += aput_char(2, 0, 1)
        regs = [0] + [1 + index for index in range(len(args))]
        for index, value in enumerate(args):
            units += c32(1 + index, value)
        units += invoke(0x71, regs, method_idx(CHARACTER, method_name, proto))
        if catch is None:
            units += move_result(1)
            units += ret(1)
            return units, 8, 0, len(regs), ()
        handler = len(units)
        units += move_exception(1)
        units += instance_of(2, 1, T[catch])
        units += ret(2)
        tries = [(0, handler, [(T[catch], handler)], None)]
        return units, 8, 0, len(regs), tries

    builders = {(OBJECT, b"<init>"): init_method, (FLOW, b"<init>"): init_method}
    for name, method_name, chars, args, _expected, catch in CASES:
        builders[(FLOW, name)] = lambda chars=chars, method_name=method_name, args=args, catch=catch: build_case(
            chars, method_name, args, catch
        )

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
    for method_idx_value, (cls, name, _proto) in enumerate(method_defs):
        key = (cls, name)
        if key not in builders:
            continue
        units, regs, ins, outs, tries = builders[key]()
        item = code_item(units, regs, ins, outs, tries)
        code_items[method_idx_value] = item
        code_offsets[method_idx_value] = cursor
        cursor += dexfix.align4(len(item))

    class_datas = {}
    class_data_offsets = {}
    class_indexes = sorted([(T[cls], cls) for cls in classes])
    for _class_idx, cls in class_indexes:
        direct = []
        virtual = []
        for method_idx_value, (mcls, name, _proto) in enumerate(method_defs):
            if mcls != cls:
                continue
            if name == b"<init>" or cls == FLOW:
                direct.append(method_idx_value)
            else:
                virtual.append(method_idx_value)
        data = bytearray([0, 0, len(direct), len(virtual)])
        for members in (direct, virtual):
            previous = 0
            for method_idx_value in members:
                flags = 0x0009 if cls == FLOW and method_defs[method_idx_value][1] != b"<init>" else 0x0001
                data += uleb(method_idx_value - previous)
                data += uleb(flags)
                data += uleb(code_offsets[method_idx_value])
                previous = method_idx_value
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
        shorty = shorty_char(return_desc) + b"".join(shorty_char(p) for p in params)
        parameters_off = type_list_offsets.get((return_desc, params), 0)
        protos_blob += struct.pack("<III", S[shorty], T[return_desc], parameters_off)
    methods_blob = b""
    for cls, name, proto in method_defs:
        methods_blob += struct.pack("<HHI", T[cls], proto_index[proto], S[name])

    class_defs_blob = b""
    for class_idx, _cls in class_indexes:
        class_defs_blob += struct.pack(
            "<8I",
            class_idx,
            0x1,
            T[OBJECT],
            0,
            S[SOURCE],
            0,
            class_data_offsets[FLOW],
            0,
        )

    body = bytearray()
    body += header + string_ids + type_ids + protos_blob + methods_blob + class_defs_blob
    assert len(body) == data_off
    body += type_list_blob
    assert len(body) == string_data_off
    body += strings_blob
    body += b"\x00" * (code_base - len(body))
    for method_idx_value in sorted(code_items):
        assert len(body) == code_offsets[method_idx_value]
        body += code_items[method_idx_value]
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
        print(f"dex {len(data)} {digest} cases {len(CASE_NAMES)}")
        return 0
    if len(data) != EXPECTED_SIZE or digest != EXPECTED_SHA256:
        print(
            f"FAIL: classes_character8.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, {len(CASE_NAMES)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
