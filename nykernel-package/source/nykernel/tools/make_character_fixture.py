#!/usr/bin/env python3
"""Build `userprog/classes_character.dex`.

Proves `java.lang.Character` over 71 cases: Unicode classification, Java
whitespace and space characters, case conversion, surrogate helpers, digit
and numeric value conversion, reverseBytes, static string/hash/compare calls
and the boxed Character wrapper.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_character.dex"

EXPECTED_SHA256 = "53b7e7a1a56ba3ab1f2aba1fc96fe082f917e799fcb8699b3bee54a84c433f34"
EXPECTED_SIZE = 7732

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
CHARACTER = b"Ljava/lang/Character;"
FLOW = b"Lnyrqis/apk/CharFlow;"
SOURCE = b"CharFlow.java"

I = b"I"
V = b"V"
Z = b"Z"
C = b"C"

Z_CHAR = (Z, (C,))
Z_INT = (Z, (I,))
Z_C2 = (Z, (C, C))
C_CHAR = (C, (C,))
I_INT = (I, (I,))
I_C2 = (I, (C, C))
I_CHAR = (I, (C,))
I_C_I = (I, (C, I))
I_II = (I, (I, I))
STRING_CHAR = (STRING, (C,))
CHAR_CHAR = (CHARACTER, (C,))
C_EMPTY = (C, ())
STRING_EMPTY = (STRING, ())
I_EMPTY = (I, ())
Z_OBJ = (Z, (OBJECT,))
I_CHARACTER = (I, (CHARACTER,))
INIT_VOID = (V, ())
FLOW_Z = (Z, ())

# (case name, class method, proto, args, expected result)
STATIC_CASES = [
    (b"isDigitFive", b"isDigit", Z_CHAR, [0x35], 1),
    (b"isDigitLetter", b"isDigit", Z_CHAR, [0x61], 0),
    (b"isDigitArabicFive", b"isDigit", Z_CHAR, [0x0665], 1),
    (b"isLetterUpper", b"isLetter", Z_CHAR, [0x41], 1),
    (b"isLetterDigit", b"isLetter", Z_CHAR, [0x35], 0),
    (b"isLetterHan", b"isLetter", Z_CHAR, [0x4E2D], 1),
    (b"isLetterOrDigitLetter", b"isLetterOrDigit", Z_CHAR, [0x5A], 1),
    (b"isLetterOrDigitSymbol", b"isLetterOrDigit", Z_CHAR, [0x21], 0),
    (b"isWhitespaceTab", b"isWhitespace", Z_CHAR, [0x09], 1),
    (b"isWhitespaceNewline", b"isWhitespace", Z_CHAR, [0x0A], 1),
    (b"isWhitespaceNbsp", b"isWhitespace", Z_CHAR, [0x00A0], 0),
    (b"isSpaceCharNbsp", b"isSpaceChar", Z_CHAR, [0x00A0], 1),
    (b"isSpaceCharSpace", b"isSpaceChar", Z_CHAR, [0x20], 1),
    (b"isSpaceCharTab", b"isSpaceChar", Z_CHAR, [0x09], 0),
    (b"isUpperCaseAscii", b"isUpperCase", Z_CHAR, [0x41], 1),
    (b"isUpperCaseLower", b"isUpperCase", Z_CHAR, [0x61], 0),
    (b"isUpperCaseAccent", b"isUpperCase", Z_CHAR, [0x00C9], 1),
    (b"isLowerCaseLower", b"isLowerCase", Z_CHAR, [0x7A], 1),
    (b"isLowerCaseUpper", b"isLowerCase", Z_CHAR, [0x5A], 0),
    (b"isLowerCaseAccent", b"isLowerCase", Z_CHAR, [0x00E9], 1),
    (b"isIsoControlUnitSep", b"isISOControl", Z_CHAR, [0x1F], 1),
    (b"isIsoControlSpace", b"isISOControl", Z_CHAR, [0x20], 0),
    (b"isIsoControlNextLine", b"isISOControl", Z_CHAR, [0x85], 1),
    (b"isSurrogateHigh", b"isSurrogate", Z_CHAR, [0xD800], 1),
    (b"isSurrogateLetter", b"isSurrogate", Z_CHAR, [0x41], 0),
    (b"isHighSurrogateTrue", b"isHighSurrogate", Z_CHAR, [0xD83D], 1),
    (b"isLowSurrogateTrue", b"isLowSurrogate", Z_CHAR, [0xDE00], 1),
    (b"isHighSurrogateFalse", b"isHighSurrogate", Z_CHAR, [0xDE00], 0),
    (b"isSurrogatePairTrue", b"isSurrogatePair", Z_C2, [0xD83D, 0xDE00], 1),
    (b"isSurrogatePairFalse", b"isSurrogatePair", Z_C2, [0xDE00, 0xD83D], 0),
    (b"isSupplementaryEmoji", b"isSupplementaryCodePoint", Z_INT, [0x1F600], 1),
    (b"isSupplementaryBmp", b"isSupplementaryCodePoint", Z_INT, [0xFFFF], 0),
    (b"isValidMax", b"isValidCodePoint", Z_INT, [0x10FFFF], 1),
    (b"isValidTooHigh", b"isValidCodePoint", Z_INT, [0x110000], 0),
    (b"isValidNegative", b"isValidCodePoint", Z_INT, [-1], 0),
    (b"charCountEmoji", b"charCount", I_INT, [0x1F600], 2),
    (b"charCountBmp", b"charCount", I_INT, [0x41], 1),
    (b"toCodePointEmoji", b"toCodePoint", I_C2, [0xD83D, 0xDE00], 0x1F600),
    (b"toUpperCaseAscii", b"toUpperCase", C_CHAR, [0x61], 0x41),
    (b"toLowerCaseAscii", b"toLowerCase", C_CHAR, [0x41], 0x61),
    (b"toUpperCaseSharpS", b"toUpperCase", C_CHAR, [0x00DF], 0x00DF),
    (b"toUpperCaseAccent", b"toUpperCase", C_CHAR, [0x00E9], 0x00C9),
    (b"toLowerCaseAccent", b"toLowerCase", C_CHAR, [0x00C9], 0x00E9),
    (b"reverseBytes", b"reverseBytes", C_CHAR, [0x1234], 0x3412),
    (b"digitAsciiA", b"digit", I_C_I, [0x61, 16], 10),
    (b"digitAsciiF", b"digit", I_C_I, [0x46, 16], 15),
    (b"digitAsciiG", b"digit", I_C_I, [0x67, 16], -1),
    (b"digitDecimal", b"digit", I_C_I, [0x35, 10], 5),
    (b"digitArabic", b"digit", I_C_I, [0x0665, 10], 5),
    (b"digitBadRadix", b"digit", I_C_I, [0x61, 37], -1),
    (b"forDigitA", b"forDigit", I_II, [10, 16], 0x61),
    (b"forDigitF", b"forDigit", I_II, [15, 16], 0x66),
    (b"forDigitOverRadix", b"forDigit", I_II, [10, 10], 0),
    (b"forDigitNegative", b"forDigit", I_II, [-1, 16], 0),
    (b"getNumericValueDigit", b"getNumericValue", I_CHAR, [0x37], 7),
    (b"getNumericValueLetter", b"getNumericValue", I_CHAR, [0x63], 12),
    (b"getNumericValueSymbol", b"getNumericValue", I_CHAR, [0x21], -1),
    (b"getNumericValueArabic", b"getNumericValue", I_CHAR, [0x0665], 5),
    (b"compareLess", b"compare", I_C2, [0x61, 0x64], -3),
    (b"compareEqual", b"compare", I_C2, [0x61, 0x61], 0),
    (b"compareGreater", b"compare", I_C2, [0x64, 0x61], 3),
    (b"hashCodeStatic", b"hashCode", I_CHAR, [0x41], 65),
]
STRING_CASES = [
    (b"toStringAscii", b"toString", STRING_CHAR, [0x41], b"A"),
    (b"toStringHan", b"toString", STRING_CHAR, [0x4E2D], "\u4e2d".encode("utf-8")),
]
BOXED_CASES = [b"valueOfCharValue", b"boxedToString", b"boxedEqualsTrue", b"boxedEqualsFalse", b"boxedEqualsOther", b"boxedCompareTo", b"boxedHashCode"]
CASE_NAMES = [case[0] for case in STATIC_CASES] + [case[0] for case in STRING_CASES] + BOXED_CASES


def uleb(value):
    return dexfix.uleb128(value)


def const16(reg, value):
    return [0x13 | (reg << 8), value & 0xFFFF]


def const32(reg, value):
    value &= 0xFFFFFFFF
    return [0x14 | (reg << 8), value & 0xFFFF, (value >> 16) & 0xFFFF]


def const4(reg, value):
    assert -8 <= value <= 7
    return [0x12 | (reg << 8) | ((value & 0xF) << 12)]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_result_object(reg):
    return [0x0C | (reg << 8)]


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


def finish(units, result_reg, scratch_reg, expected):
    units = list(units)
    units += const32(scratch_reg, expected)
    units += [0x33 | (result_reg << 8) | (scratch_reg << 12), 4]
    units += const4(result_reg, 1) + ret(result_reg)
    units += const4(result_reg, 0) + ret(result_reg)
    return units


def build_dex() -> bytes:
    externals = [
        (CHARACTER, method_name, proto)
        for _n, method_name, proto, _a, _e in STATIC_CASES
    ] + [
        (CHARACTER, method_name, proto)
        for _n, method_name, proto, _a, _e in STRING_CASES
    ] + [
        (CHARACTER, b"valueOf", CHAR_CHAR),
        (CHARACTER, b"charValue", C_EMPTY),
        (CHARACTER, b"toString", STRING_EMPTY),
        (CHARACTER, b"equals", Z_OBJ),
        (CHARACTER, b"compareTo", I_CHARACTER),
        (CHARACTER, b"hashCode", I_EMPTY),
        (STRING, b"equals", Z_OBJ),
    ]
    protos = [INIT_VOID] + [case[2] for case in STATIC_CASES] + [
        case[2] for case in STRING_CASES
    ] + [
        CHAR_CHAR,
        C_EMPTY,
        STRING_EMPTY,
        Z_OBJ,
        I_CHARACTER,
        I_EMPTY,
        FLOW_Z,
    ]
    protos = sorted(set(protos), key=lambda p: (p[0], tuple(p[1])))

    method_defs = [
        (OBJECT, b"<init>", INIT_VOID),
        (FLOW, b"<init>", INIT_VOID),
    ]
    for external in externals:
        if external not in method_defs:
            method_defs.append(external)
    for name in CASE_NAMES:
        method_defs.append((FLOW, name, FLOW_Z))

    descriptors = sorted(
        {OBJECT, STRING, CHARACTER, FLOW, I, V, Z, C}
        | {p[0] for p in protos}
        | {x for p in protos for x in p[1]},
        key=lambda d: (d.decode("utf-8")),
    )
    # Sort types by string index once strings are known.
    strings = [OBJECT, STRING, CHARACTER, FLOW, SOURCE, b"<init>"]
    for _cls, name, _proto in method_defs:
        strings.append(name)
    for _n, _m, _proto, _args, expected in STATIC_CASES:
        pass
    for _n, _m, _proto, _args, expected in STRING_CASES:
        strings.append(expected)
    def shorty_char(desc):
        if desc in (Z, b"B", C, b"S", I, b"J", b"F", b"D", V):
            return desc
        if desc.startswith(b"L") or desc.startswith(b"["):
            return b"L"
        return desc[0:1]

    for proto in protos:
        strings.append(proto[0])
        strings += list(proto[1])
        strings.append(shorty_char(proto[0]) + b"".join(shorty_char(p) for p in proto[1]))
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(descriptors, key=lambda d: S[d])
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    def init_method():
        units = invoke(0x70, [0], M[(OBJECT, b"<init>", INIT_VOID)]) + return_void()
        return units, 1, 1, 1

    def static_case(method_name, proto, args, expected):
        units = []
        for index, value in enumerate(args):
            units += const32(index, value)
        units += invoke(0x71, list(range(len(args))), M[(CHARACTER, method_name, proto)])
        units += move_result(len(args))
        units = finish(units, len(args), len(args) + 1, expected)
        return units, len(args) + 2, 0, max(1, len(args))

    def string_case(method_name, proto, args, expected):
        units = []
        for index, value in enumerate(args):
            units += const32(index, value)
        units += invoke(0x71, list(range(len(args))), M[(CHARACTER, method_name, proto)])
        units += move_result_object(len(args))
        string_reg = len(args)
        units += const_string(string_reg + 1, S[expected])
        units += invoke(
            0x6E,
            [string_reg, string_reg + 1],
            M[(STRING, b"equals", Z_OBJ)],
        )
        units += move_result(string_reg + 2)
        units = finish(units, string_reg + 2, string_reg + 3, 1)
        return units, string_reg + 4, 0, 2

    def value_of(reg, char_value):
        units = const16(reg, char_value)
        units += invoke(0x71, [reg], M[(CHARACTER, b"valueOf", CHAR_CHAR)])
        units += move_result_object(reg)
        return units

    def boxed_case(name):
        if name == b"valueOfCharValue":
            units = value_of(0, 0x78)
            units += invoke(0x6E, [0], M[(CHARACTER, b"charValue", C_EMPTY)])
            units += move_result(1)
            return finish(units, 1, 2, 0x78), 3, 0, 2
        if name == b"boxedToString":
            units = value_of(0, 0x5A)
            units += invoke(0x6E, [0], M[(CHARACTER, b"toString", STRING_EMPTY)])
            units += move_result_object(1)
            units += const_string(2, S[b"Z"])
            units += invoke(0x6E, [1, 2], M[(STRING, b"equals", Z_OBJ)])
            units += move_result(3)
            return finish(units, 3, 4, 1), 5, 0, 2
        if name == b"boxedEqualsTrue":
            units = value_of(0, 0x71) + value_of(1, 0x71)
            units += invoke(0x6E, [0, 1], M[(CHARACTER, b"equals", Z_OBJ)])
            units += move_result(2)
            return finish(units, 2, 3, 1), 4, 0, 2
        if name == b"boxedEqualsFalse":
            units = value_of(0, 0x71) + value_of(1, 0x72)
            units += invoke(0x6E, [0, 1], M[(CHARACTER, b"equals", Z_OBJ)])
            units += move_result(2)
            return finish(units, 2, 3, 0), 4, 0, 2
        if name == b"boxedEqualsOther":
            units = value_of(0, 0x41)
            units += const_string(1, S[b"A"])
            units += invoke(0x6E, [0, 1], M[(CHARACTER, b"equals", Z_OBJ)])
            units += move_result(2)
            return finish(units, 2, 3, 0), 4, 0, 2
        if name == b"boxedCompareTo":
            units = value_of(0, 0x61) + value_of(1, 0x63)
            units += invoke(0x6E, [0, 1], M[(CHARACTER, b"compareTo", I_CHARACTER)])
            units += move_result(2)
            return finish(units, 2, 3, -2), 4, 0, 2
        if name == b"boxedHashCode":
            units = value_of(0, 0x41)
            units += invoke(0x6E, [0], M[(CHARACTER, b"hashCode", I_EMPTY)])
            units += move_result(1)
            return finish(units, 1, 2, 65), 3, 0, 2
        raise AssertionError(name)

    builders = {(FLOW, b"<init>"): init_method}
    for name, method_name, proto, args, expected in STATIC_CASES:
        builders[(FLOW, name)] = (
            lambda m=method_name, p=proto, a=args, e=expected: static_case(m, p, a, e)
        )
    for name, method_name, proto, args, expected in STRING_CASES:
        builders[(FLOW, name)] = (
            lambda m=method_name, p=proto, a=args, e=expected: string_case(m, p, a, e)
        )
    for name in BOXED_CASES:
        builders[(FLOW, name)] = lambda n=name: boxed_case(n)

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
        units, regs, ins, outs = builders[(cls, name)]()
        item = bytearray(struct.pack("<HHHHII", regs, ins, outs, 0, 0, len(units)))
        for unit in units:
            item += struct.pack("<H", unit)
        item = bytes(item)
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
    assert virtual == sorted(virtual)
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
            f"FAIL: classes_character.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, {len(CASE_NAMES)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
