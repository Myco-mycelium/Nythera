#!/usr/bin/env python3
"""Build `userprog/classes_character7.dex`.

Proves the algorithmic `Character.getName(int)` names over 25 cases:
Hangul syllables (L/V/T composition), CJK unified ideographs (BMP and
supplementary planes), CJK compatibility ideographs, Tangut components,
Khitan small script characters and Nushu characters. Code points outside the
algorithmic ranges throw catchable UnsupportedOperationException; invalid
code points throw catchable IllegalArgumentException.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_character7.dex"

EXPECTED_SHA256 = "86a8159ab3f0775123aecdcfa4e23a8f57fdc013be4bb9dbffce4c415e3fdcb3"
EXPECTED_SIZE = 3456

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
CHARACTER = b"Ljava/lang/Character;"
FLOW = b"Lnyrqis/apk/Char7Flow;"
IAE = b"Ljava/lang/IllegalArgumentException;"
UOE = b"Ljava/lang/UnsupportedOperationException;"
SOURCE = b"Char7Flow.java"

I = b"I"
V = b"V"
Z = b"Z"

INIT_VOID = (V, ())
EQUALS_PROTO = (Z, (OBJECT,))
GET_NAME_PROTO = (STRING, (I,))
FLOW_Z = (Z, ())

CASES = [
    (b"getNameHangulGa", 0xAC00, b"HANGUL SYLLABLE GA", None),
    (b"getNameHangulGag", 0xAC01, b"HANGUL SYLLABLE GAG", None),
    (b"getNameHangulA", 0xC544, b"HANGUL SYLLABLE A", None),
    (b"getNameHangulHih", 0xD7A3, b"HANGUL SYLLABLE HIH", None),
    (b"getNameCjkStart", 0x3400, b"CJK UNIFIED IDEOGRAPH-3400", None),
    (b"getNameCjkCommon", 0x4E00, b"CJK UNIFIED IDEOGRAPH-4E00", None),
    (b"getNameCjkBmpEnd", 0x9FFF, b"CJK UNIFIED IDEOGRAPH-9FFF", None),
    (b"getNameCjkSuppStart", 0x20000, b"CJK UNIFIED IDEOGRAPH-20000", None),
    (b"getNameCjkExtBEnd", 0x2A6DF, b"CJK UNIFIED IDEOGRAPH-2A6DF", None),
    (b"getNameCjkExtBStart", 0x2A700, b"CJK UNIFIED IDEOGRAPH-2A700", None),
    (b"getNameCjkExtH", 0x31350, b"CJK UNIFIED IDEOGRAPH-31350", None),
    (b"getNameCompatBmp", 0xF900, b"CJK COMPATIBILITY IDEOGRAPH-F900", None),
    (b"getNameCompatBmpEnd", 0xFA6D, b"CJK COMPATIBILITY IDEOGRAPH-FA6D", None),
    (b"getNameCompatSupp", 0x2F800, b"CJK COMPATIBILITY IDEOGRAPH-2F800", None),
    (b"getNameTangutComponentFirst", 0x18800, b"TANGUT COMPONENT-001", None),
    (b"getNameTangutComponentMid", 0x18809, b"TANGUT COMPONENT-010", None),
    (b"getNameTangutComponentLast", 0x18AFF, b"TANGUT COMPONENT-768", None),
    (b"getNameKhitanFirst", 0x18B00, b"KHITAN SMALL SCRIPT CHARACTER-18B00", None),
    (b"getNameKhitanLast", 0x18CD5, b"KHITAN SMALL SCRIPT CHARACTER-18CD5", None),
    (b"getNameNushuFirst", 0x1B170, b"NUSHU CHARACTER-1B170", None),
    (b"getNameNushuLast", 0x1B2FB, b"NUSHU CHARACTER-1B2FB", None),
    (b"getNameLatinUnsupported", 0x41, None, UOE),
    (b"getNameHangulGapUnsupported", 0xD7A4, None, UOE),
    (b"getNameNegativeCatch", -1, None, IAE),
    (b"getNameTooLargeCatch", 0x110000, None, IAE),
]
CASE_NAMES = [case[0] for case in CASES]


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


def c32(reg, value):
    value &= 0xFFFFFFFF
    return [0x14 | (reg << 8), value & 0xFFFF, (value >> 16) & 0xFFFF]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_result_object(reg):
    return [0x0C | (reg << 8)]


def move_exception(reg):
    return [0x0D | (reg << 8)]


def instance_of(dst, src, type_idx):
    return [0x20 | (dst << 8) | (src << 12), type_idx & 0xFFFF]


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
    protos = [INIT_VOID, EQUALS_PROTO, GET_NAME_PROTO, FLOW_Z]
    protos.sort(key=lambda p: (p[0], tuple(p[1])))

    method_defs = [
        (OBJECT, b"<init>", INIT_VOID),
        (FLOW, b"<init>", INIT_VOID),
        (STRING, b"equals", EQUALS_PROTO),
        (CHARACTER, b"getName", GET_NAME_PROTO),
    ]
    method_defs += [(FLOW, name, FLOW_Z) for name in CASE_NAMES]

    texts = [
        OBJECT,
        STRING,
        CHARACTER,
        FLOW,
        IAE,
        UOE,
        SOURCE,
        b"<init>",
        b"equals",
        b"getName",
    ]
    for _name, _cp, expected, _catch in CASES:
        if expected is not None:
            texts.append(expected)
    strings = list(dict.fromkeys(texts + CASE_NAMES))

    def shorty_char(desc):
        if desc in (b"Z", b"B", b"C", b"S", b"I", b"J", b"F", b"D", b"V"):
            return desc
        return b"L"

    for proto in protos:
        strings.append(shorty_char(proto[0]) + b"".join(shorty_char(p) for p in proto[1]))
    strings = list(dict.fromkeys(strings + [I, V, Z]))
    order, S = dexfix.canonical_string_order(strings)

    descriptors = sorted({OBJECT, STRING, CHARACTER, FLOW, IAE, UOE, I, V, Z}, key=lambda d: S[d])
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    def init_method():
        units = invoke(0x70, [0], M[(OBJECT, b"<init>", INIT_VOID)]) + return_void()
        return units, 1, 1, 1, ()

    def name_case(cp, expected):
        units = c32(0, cp)
        units += invoke(0x71, [0], M[(CHARACTER, b"getName", GET_NAME_PROTO)])
        units += move_result_object(1)
        units += const_string(2, S[expected])
        units += invoke(0x6E, [1, 2], M[(STRING, b"equals", EQUALS_PROTO)])
        units += move_result(3)
        units += ret(3)
        return units, 4, 0, 2, ()

    def catch_case(cp, exc_type):
        units = c32(0, cp)
        units += invoke(0x71, [0], M[(CHARACTER, b"getName", GET_NAME_PROTO)])
        units += move_result_object(1)
        handler = len(units)
        units += move_exception(1)
        units += instance_of(2, 1, T[exc_type])
        units += ret(2)
        tries = [(0, handler, [(T[exc_type], handler)], None)]
        return units, 3, 0, 1, tries

    builders = {(OBJECT, b"<init>"): init_method, (FLOW, b"<init>"): init_method}
    for name, cp, expected, catch in CASES:
        if catch is None:
            builders[(FLOW, name)] = lambda cp=cp, expected=expected: name_case(cp, expected)
        else:
            builders[(FLOW, name)] = lambda cp=cp, catch=catch: catch_case(cp, catch)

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
        key = (cls, name)
        if key not in builders:
            continue
        units, regs, ins, outs, tries = builders[key]()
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
        print(f"dex {len(data)} {digest} cases {len(CASE_NAMES)}")
        return 0
    if len(data) != EXPECTED_SIZE or digest != EXPECTED_SHA256:
        print(
            f"FAIL: classes_character7.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, {len(CASE_NAMES)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
