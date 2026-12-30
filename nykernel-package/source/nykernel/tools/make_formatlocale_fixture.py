#!/usr/bin/env python3
"""Build `userprog/classes_formatlocale.dex`.

Proves the locale overload `String.format(Locale, String, Object[])` over
12 cases: root, English, German and Turkish locales, formatting with width,
argument order and grouping, the unchanged `formatted(Object[])` path, and
catchable refusals for unsupported locale grouping, null locale and null
format.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_formatlocale.dex"

EXPECTED_SHA256 = "7cc0183bc46d55010d87d8e28b2f1d607037e0afb68898a96025cdbade6a6ef4"
EXPECTED_SIZE = 2476

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
OBJECT_ARRAY = b"[Ljava/lang/Object;"
INTEGER = b"Ljava/lang/Integer;"
LOCALE = b"Ljava/util/Locale;"
FLOW = b"Lnyrqis/apk/FormatLocaleFlow;"
NPE = b"Ljava/lang/NullPointerException;"
IAE = b"Ljava/lang/IllegalArgumentException;"
SOURCE = b"FormatLocaleFlow.java"

I = b"I"
V = b"V"
Z = b"Z"

INIT_VOID = (V, ())
FLOW_Z = (Z, ())
EQUALS_PROTO = (Z, (OBJECT,))
FORMAT_PROTO = (STRING, (LOCALE, STRING, OBJECT_ARRAY))
FORMATTED_PROTO = (STRING, (OBJECT_ARRAY,))
LANGUAGE_TAG_PROTO = (LOCALE, (STRING,))
INTEGER_VALUE_OF = (INTEGER, (I,))

POSITIVE_CASES = [
    (b"formatUsInt", b"en-US", b"%d-%s", [("int", 7), ("str", b"x")], b"7-x"),
    (b"formatUsComma", b"en-US", b"%,d", [("int", 1234)], b"1,234"),
    (b"formatUsGroupLarge", b"en-US", b"%,d", [("int", 1234567)], b"1,234,567"),
    (b"formatTrUpper", b"tr", b"%S", [("str", b"istanbul")], b"\xc4\xb0STANBUL"),
    (b"formatRootUpper", b"", b"%S", [("str", b"istanbul")], b"ISTANBUL"),
    (b"formatUsZeroPad", b"en-US", b"%05d", [("int", 42)], b"00042"),
    (b"formatUsArgsOrder", b"en-US", b"%2$s-%1$d", [("int", 5), ("str", b"a")], b"a-5"),
    (b"formatDePlainInt", b"de", b"%d", [("int", 1234)], b"1234"),
]
CATCH_CASES = [
    (b"formatDeGroupRefused", b"de", b"%,d", IAE),
    (b"formatNullLocaleCatch", None, b"%d", NPE),
    (b"formatNullFormatCatch", b"en-US", None, NPE),
]
CASE_NAMES = (
    [case[0] for case in POSITIVE_CASES]
    + [b"formattedBasic"]
    + [case[0] for case in CATCH_CASES]
)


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


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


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
    item = bytearray(struct.pack("<HHHHII", regs, ins, outs, len(tries), 0, len(units)))
    for unit in units:
        item += struct.pack("<H", unit)
    if tries:
        item += b"\x00" * ((-len(item)) % 4)
        offsets = []
        handlers_blob = bytearray()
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
    protos = sorted(
        {INIT_VOID, FLOW_Z, EQUALS_PROTO, FORMAT_PROTO, FORMATTED_PROTO, LANGUAGE_TAG_PROTO, INTEGER_VALUE_OF},
        key=lambda p: (p[0], tuple(p[1])),
    )
    method_defs = [
        (OBJECT, b"<init>", INIT_VOID),
        (FLOW, b"<init>", INIT_VOID),
        (STRING, b"format", FORMAT_PROTO),
        (STRING, b"formatted", FORMATTED_PROTO),
        (STRING, b"equals", EQUALS_PROTO),
        (LOCALE, b"forLanguageTag", LANGUAGE_TAG_PROTO),
        (INTEGER, b"valueOf", INTEGER_VALUE_OF),
    ]
    method_defs += [(FLOW, name, FLOW_Z) for name in CASE_NAMES]

    texts = [SOURCE, b"<init>", b"format", b"formatted", b"equals", b"forLanguageTag", b"valueOf"]
    for _name, tag, fmt, specs, expected in POSITIVE_CASES:
        if tag is not None:
            texts.append(tag)
        texts.append(fmt)
        texts.append(expected)
        for kind, value in specs:
            if kind == "str":
                texts.append(value)
    texts.append(b"%d")
    texts.append(b"x%d")
    texts.append(b"x5")

    def shorty_char(desc):
        if desc in (Z, b"B", b"C", b"S", I, b"J", b"F", b"D", V):
            return desc
        if desc.startswith(b"L") or desc.startswith(b"["):
            return b"L"
        return desc[0:1]

    strings = list(
        dict.fromkeys(
            texts
            + CASE_NAMES
            + [OBJECT, STRING, OBJECT_ARRAY, INTEGER, LOCALE, FLOW, NPE, IAE, I, V, Z]
        )
    )
    for proto in protos:
        strings.append(proto[0])
        strings += list(proto[1])
        strings.append(shorty_char(proto[0]) + b"".join(shorty_char(p) for p in proto[1]))
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)

    descriptors = sorted(
        [OBJECT, STRING, OBJECT_ARRAY, INTEGER, LOCALE, FLOW, NPE, IAE, I, V, Z],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    S_FORMAT = (STRING, b"format", FORMAT_PROTO)
    S_FORMATTED = (STRING, b"formatted", FORMATTED_PROTO)
    S_EQUALS = (STRING, b"equals", EQUALS_PROTO)
    S_LANGUAGE_TAG = (LOCALE, b"forLanguageTag", LANGUAGE_TAG_PROTO)
    S_INT_VALUE = (INTEGER, b"valueOf", INTEGER_VALUE_OF)

    def init_method():
        units = invoke(0x70, [0], M[(OBJECT, b"<init>", INIT_VOID)]) + return_void()
        return units, 1, 1, 1, ()

    def box_int(units, temp_reg, value, obj_reg):
        value &= 0xFFFFFFFF
        if value > 0x7FFFFFFF:
            value -= 0x100000000
        if -32768 <= value <= 32767:
            units += c16(temp_reg, value)
        else:
            units += c32(temp_reg, value)
        units += invoke(0x71, [temp_reg], M[S_INT_VALUE])
        units += move_result_object(obj_reg)
        return units

    def format_case(tag, fmt, specs, expected):
        units = const_string(0, S[tag])
        units += invoke(0x71, [0], M[S_LANGUAGE_TAG])
        units += move_result_object(1)
        units += const_string(2, S[fmt])
        object_regs = []
        next_reg = 3
        for kind, value in specs:
            if kind == "str":
                units += const_string(next_reg, S[value])
                object_regs.append(next_reg)
                next_reg += 1
            else:
                obj = next_reg + 1
                units = box_int(units, next_reg, value, obj)
                object_regs.append(obj)
                next_reg = obj + 1
        array_reg = next_reg
        result_reg = next_reg + 1
        expected_reg = next_reg + 2
        compare_reg = next_reg + 3
        units += filled_new_array(object_regs, T[OBJECT_ARRAY])
        units += move_result_object(array_reg)
        units += invoke(0x71, [1, 2, array_reg], M[S_FORMAT])
        units += move_result_object(result_reg)
        units += const_string(expected_reg, S[expected])
        units += invoke(0x6E, [result_reg, expected_reg], M[S_EQUALS])
        units += move_result(compare_reg)
        units += ret(compare_reg)
        return units, next_reg + 4, 0, 3, ()

    def formatted_basic():
        units = const_string(0, S[b"x%d"])
        units = box_int(units, 1, 5, 2)
        units += filled_new_array([2], T[OBJECT_ARRAY])
        units += move_result_object(3)
        units += invoke(0x6E, [0, 3], M[S_FORMATTED])
        units += move_result_object(4)
        units += const_string(5, S[b"x5"])
        units += invoke(0x6E, [4, 5], M[S_EQUALS])
        units += move_result(6)
        units += ret(6)
        return units, 7, 0, 2, ()

    def caught(build, exc):
        regs = 8
        units = build()
        handler = len(units)
        units += move_exception(regs - 2)
        units += instance_of(regs - 1, regs - 2, T[exc])
        units += ret(regs - 1)
        tries = [(0, handler, [(T[exc], handler)], None)]
        return units, regs, 0, 3, tries

    def de_group_case():
        def build():
            units = const_string(0, S[b"de"])
            units += invoke(0x71, [0], M[S_LANGUAGE_TAG])
            units += move_result_object(1)
            units += const_string(2, S[b"%,d"])
            units = box_int(units, 3, 1234, 4)
            units += filled_new_array([4], T[OBJECT_ARRAY])
            units += move_result_object(5)
            units += invoke(0x71, [1, 2, 5], M[S_FORMAT])
            return units

        return caught(build, IAE)

    def null_locale_case():
        def build():
            units = c4(0, 0)
            units += const_string(1, S[b"%d"])
            units = box_int(units, 2, 1, 3)
            units += filled_new_array([3], T[OBJECT_ARRAY])
            units += move_result_object(4)
            units += invoke(0x71, [0, 1, 4], M[S_FORMAT])
            return units

        return caught(build, NPE)

    def null_format_case():
        def build():
            units = const_string(0, S[b"en-US"])
            units += invoke(0x71, [0], M[S_LANGUAGE_TAG])
            units += move_result_object(1)
            units += c4(2, 0)
            units = box_int(units, 3, 1, 4)
            units += filled_new_array([4], T[OBJECT_ARRAY])
            units += move_result_object(5)
            units += invoke(0x71, [1, 2, 5], M[S_FORMAT])
            return units

        return caught(build, NPE)

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"formattedBasic"): formatted_basic,
        (FLOW, b"formatDeGroupRefused"): de_group_case,
        (FLOW, b"formatNullLocaleCatch"): null_locale_case,
        (FLOW, b"formatNullFormatCatch"): null_format_case,
    }
    for name, tag, fmt, specs, expected in POSITIVE_CASES:
        builders[(FLOW, name)] = (
            lambda t=tag, f=fmt, s=specs, e=expected: format_case(t, f, s, e)
        )

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    method_ids_off = proto_ids_off + 12 * len(protos)
    method_count = len(method_defs)
    class_defs_off = method_ids_off + 8 * method_count
    data_off = class_defs_off + 32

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

    direct = []
    virtual = []
    for method_idx, (mcls, name, _proto) in enumerate(method_defs):
        if mcls != FLOW:
            continue
        if name == b"<init>":
            direct.append(method_idx)
        else:
            virtual.append(method_idx)
    data = bytearray([0, 0, len(direct), len(virtual)])
    for members in (direct, virtual):
        previous = 0
        for method_idx in members:
            flags = 0x0009 if method_defs[method_idx][1] != b"<init>" else 0x0001
            data += uleb(method_idx - previous)
            data += uleb(flags)
            data += uleb(code_offsets[method_idx])
            previous = method_idx
    class_data = bytes(data)
    class_data_offset = cursor
    cursor += dexfix.align4(len(data))

    map_off = dexfix.align4(cursor)
    map_items = [
        (0x0000, 1, 0),
        (0x0001, len(strings), string_ids_off),
        (0x0002, len(TYPES), type_ids_off),
        (0x0003, len(protos), proto_ids_off),
        (0x0005, method_count, method_ids_off),
        (0x0006, 1, class_defs_off),
        (0x1001, 1, data_off),
        (0x2002, len(strings), string_data_off),
        (0x2001, len(code_items), code_offsets[min(code_offsets)]),
        (0x2000, 1, class_data_offset),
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
    struct.pack_into("<I", header, 96, 1)
    struct.pack_into("<I", header, 100, class_defs_off)
    struct.pack_into("<I", header, 104, file_size - data_off)
    struct.pack_into("<I", header, 108, data_off)

    string_ids = b"".join(struct.pack("<I", string_offsets[i]) for i in order)

    protos_blob = b""
    for return_desc, params in protos:
        shorty = shorty_char(return_desc) + b"".join(shorty_char(p) for p in params)
        parameters_off = type_list_offsets.get((return_desc, params), 0)
        protos_blob += struct.pack("<III", S[shorty], T[return_desc], parameters_off)
    methods_blob = b""
    for cls, name, proto in method_defs:
        methods_blob += struct.pack("<HHI", T[cls], proto_index[proto], S[name])

    class_defs_blob = struct.pack(
        "<8I", T[FLOW], 0x1, T[OBJECT], 0, S[SOURCE], 0, class_data_offset, 0
    )

    body = bytearray()
    body += header + string_ids
    body += b"".join(struct.pack("<I", idx) for idx in TYPES)
    body += protos_blob + methods_blob + class_defs_blob
    assert len(body) == data_off
    body += type_list_blob
    assert len(body) == string_data_off
    body += strings_blob
    body += b"\x00" * (code_base - len(body))
    for method_idx in sorted(code_items):
        assert len(body) == code_offsets[method_idx]
        body += code_items[method_idx]
        body += b"\x00" * (dexfix.align4(len(body)) - len(body))
    assert len(body) == class_data_offset
    body += class_data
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
            f"FAIL: classes_formatlocale.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, {len(CASE_NAMES)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
