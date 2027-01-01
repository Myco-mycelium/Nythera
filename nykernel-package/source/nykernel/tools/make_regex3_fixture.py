#!/usr/bin/env python3
"""Build `userprog/classes_regex3.dex`.

Proves the regex flags (?i) (?m) (?s) (?x), scoped and negated flag forms,
and the anchors \\A \\z \\Z through the bounded regex engine over 50 cases.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_regex3.dex"

EXPECTED_SHA256 = "b8fbb2988d2b8be2c3da1722eee7dce208629a6e474001feff4c3bf75a67a5a0"
EXPECTED_SIZE = 6108

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
STRING_ARRAY = b"[Ljava/lang/String;"
FLOW = b"Lnyrqis/apk/Regex3Flow;"
IAE = b"Ljava/lang/IllegalArgumentException;"
NPE = b"Ljava/lang/NullPointerException;"
SOURCE = b"Regex3Flow.java"

I = b"I"
V = b"V"
Z = b"Z"

MATCHES_PROTO = (Z, (STRING,))
REPLACE_PROTO = (STRING, (STRING, STRING))
SPLIT_PROTO = (STRING_ARRAY, (STRING,))
SPLIT_LIMIT_PROTO = (STRING_ARRAY, (STRING, I))
EQUALS_PROTO = (Z, (OBJECT,))
INIT_VOID = (V, ())
FLOW_Z = (Z, ())

MATCH_CASES = [
    (b"inlineInsensitive", b"ABC", b"(?i)abc", 1),
    (b"inlineInsensitiveUpper", b"abc", b"(?i)ABC", 1),
    (b"inlineInsensitiveMiss", b"abd", b"(?i)abc", 0),
    (b"insensitiveMixed", b"AbC", b"(?i)abc", 1),
    (b"negateInsensitive", b"abc", b"(?i)a(?-i)bc", 1),
    (b"negateInsensitiveMiss", b"aBC", b"(?i)a(?-i)bc", 0),
    (b"scopedInsensitive", b"ABcd", b"(?i:ab)cd", 1),
    (b"scopedMiddle", b"aBc", b"a(?i:b)c", 1),
    (b"scopedMiddleOutside", b"ABc", b"a(?i:b)c", 0),
    (b"multilineDot", b"a\nb", b"a.b", 0),
    (b"dotall", b"a\nb", b"(?s)a.b", 1),
    (b"dotallScoped", b"a\nb", b"a(?s:.)b", 1),
    (b"combinedFlags", b"AbC", b"(?is)abc", 1),
    (b"flagLookahead", b"ABC", b"(?i)(?=abc)abc", 1),
    (b"flagBackref", b"Aa", b"(?i)(?<x>a)\\k<x>", 1),
    (b"flagBackrefMiss", b"Ab", b"(?i)(?<x>a)\\k<x>", 0),
    (b"flagClass", b"ABC", b"(?i)[a-z]+", 1),
    (b"flagClassSensitive", b"ABC", b"[a-z]+", 0),
    (b"flagNamedGroup", b"AA", b"(?i)(?<x>a)\\k<x>", 1),
    (b"commentsMode", b"abc", b"(?x) a b c", 1),
    (b"commentsWithHash", b"abc", b"(?x)a # comment\n b c", 1),
    (b"commentsScoped", b"abc", b"a(?x: b)c", 1),
    (b"commentsEscapeSpace", b"a b", b"(?x)a\\ b", 1),
    (b"inputStartAnchor", b"ab", b"\\Aab\\z", 1),
    (b"inputEndAnchor", b"ab", b"ab\\z", 1),
    (b"inputEndTermAnchor", b"ab\n", b"ab\\Z", 0),
    (b"inputEndZNoFinal", b"ab", b"ab\\Z", 1),
    (b"inputEndZOnTerm", b"ab\n", b"ab\\z", 0),
    (b"nonCapturingFlagNoLeakTrue", b"i", b"(?:(?i)a)|i", 1),
    (b"nonCapturingFlagNoLeakFalse", b"I", b"(?:(?i)a)|i", 0),
    (b"flagApplyAlternation", b"B", b"(?i)a|b", 1),
]
REPLACE_CASES = [
    (b"multilineCaret", b"a\nb", b"(?m)^", b">", b">a\n>b", True),
    (b"multilineDollar", b"a\nb", b"(?m)$", b"<", b"a<\nb<", True),
    (b"multilineCrlf", b"a\r\nb", b"(?m)^", b">", b">a\r\n>b", True),
    (b"inputStart", b"ab", b"\\A", b"X", b"Xab", True),
    (b"inputEnd", b"ab", b"\\z", b"X", b"abX", True),
    (b"inputFinalTerm", b"ab\n", b"\\Z", b"X", b"abX\nX", True),
    (b"inputEndNoFinalTermNewline", b"ab", b"\\Z", b"X", b"abX", True),
    (b"inputEndNotBeforeMiddle", b"a\nb", b"\\z", b"X", b"a\nbX", True),
    (b"insensitiveReplace", b"abcABC", b"(?i)b", b"X", b"aXcAXC", True),
    (b"flagScopedGroups", b"ABc", b"(?i:(a)(b))c", b"$2$1", b"BA", True),
    (b"flagLookaheadReplace", b"aBc", b"(?i)(?=b)", b"X", b"aXBc", True),
    (b"commentsReplace", b"a b", b"(?x)a \\ b", b"X", b"X", True),
    (b"multilineAlternation", b"a\nb", b"(?m)^a$", b"X", b"X\nb", True),
]
SPLIT_CASES = []
CATCH_CASES = [
    (b"flagUnknownUpper", IAE, b"a", b"(?A)a", b"x", True),
    (b"flagScopedUnknown", IAE, b"a", b"(?iZ:a)", b"x", True),
    (b"flagUnknown", IAE, b"a", b"(?q)a", b"x", True),
    (b"flagMissingTerminator", IAE, b"a", b"(?i", b"x", True),
    (b"flagMissingGroupParen", IAE, b"a", b"(?i:a", b"x", True),
    (b"flagDoubleNegate", IAE, b"a", b"(?--i)a", b"x", True),
]
CASE_NAMES = (
    [c[0] for c in MATCH_CASES]
    + [c[0] for c in REPLACE_CASES]
    + [c[0] for c in SPLIT_CASES]
    + [c[0] for c in CATCH_CASES]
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


def move_exception(reg):
    return [0x0D | (reg << 8)]


def instance_of(dest, source, type_idx):
    return [0x20 | (dest << 8) | (source << 12), type_idx & 0xFFFF]


def array_length(dest, array):
    return [0x21 | (dest << 8) | (array << 12)]


def aget_object(dest, array, index):
    return [0x46 | (dest << 8), (array & 0xFF) | ((index & 0xFF) << 8)]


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


def finish(units, result_reg, scratch_reg, expected, branches):
    units = list(units)
    units += const4(scratch_reg, expected)
    # Patched after the failure label is known: if result != expected goto fail.
    branches.append(len(units))
    units += [0x33 | (result_reg << 8) | (scratch_reg << 12), 0]
    units += const4(result_reg, 1) + ret(result_reg)
    return units


def build_dex() -> bytes:
    protos = sorted(
        {INIT_VOID, FLOW_Z, EQUALS_PROTO, MATCHES_PROTO, REPLACE_PROTO, SPLIT_PROTO, SPLIT_LIMIT_PROTO},
        key=lambda p: (p[0], tuple(p[1])),
    )
    method_defs = [
        (OBJECT, b"<init>", INIT_VOID),
        (FLOW, b"<init>", INIT_VOID),
        (STRING, b"matches", MATCHES_PROTO),
        (STRING, b"replaceAll", REPLACE_PROTO),
        (STRING, b"replaceFirst", REPLACE_PROTO),
        (STRING, b"split", SPLIT_PROTO),
        (STRING, b"split", SPLIT_LIMIT_PROTO),
        (STRING, b"equals", EQUALS_PROTO),
    ]
    for name in CASE_NAMES:
        method_defs.append((FLOW, name, FLOW_Z))

    texts = [OBJECT, STRING, STRING_ARRAY, FLOW, IAE, NPE, SOURCE, b"<init>",
             b"matches", b"replaceAll", b"replaceFirst", b"split", b"equals"]
    for _n, value, pattern, _expected in MATCH_CASES:
        texts += [value, pattern]
    for _n, value, pattern, replacement, expected, _all in REPLACE_CASES:
        texts += [value, pattern, replacement, expected]
    for _n, value, pattern, _limit, pieces in SPLIT_CASES:
        texts += [value, pattern] + pieces
    for _n, _exc, value, pattern, replacement, _nor in CATCH_CASES:
        texts += [value]
        if pattern is not None:
            texts.append(pattern)
        if replacement is not None:
            texts.append(replacement)

    def shorty_char(desc):
        if desc in (Z, b"B", b"C", b"S", I, b"J", b"F", b"D", V):
            return desc
        if desc.startswith(b"L") or desc.startswith(b"["):
            return b"L"
        return desc[0:1]

    strings = list(dict.fromkeys(texts + CASE_NAMES))
    for proto in protos:
        strings.append(proto[0])
        strings += list(proto[1])
        strings.append(shorty_char(proto[0]) + b"".join(shorty_char(p) for p in proto[1]))
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)

    descriptors = sorted(
        {OBJECT, STRING, STRING_ARRAY, FLOW, IAE, NPE, I, V, Z},
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    S_MATCHES = (STRING, b"matches", MATCHES_PROTO)
    S_REPLACE_ALL = (STRING, b"replaceAll", REPLACE_PROTO)
    S_REPLACE_FIRST = (STRING, b"replaceFirst", REPLACE_PROTO)
    S_SPLIT = (STRING, b"split", SPLIT_PROTO)
    S_SPLIT_LIMIT = (STRING, b"split", SPLIT_LIMIT_PROTO)
    S_EQUALS = (STRING, b"equals", EQUALS_PROTO)

    def init_method():
        units = invoke(0x70, [0], M[(OBJECT, b"<init>", INIT_VOID)]) + return_void()
        return units, 1, 1, 1, ()

    def match_case(value, pattern, expected):
        units = const_string(0, S[value]) + const_string(1, S[pattern])
        units += invoke(0x6E, [0, 1], M[S_MATCHES]) + move_result(2)
        branches = []
        units = finish(units, 2, 3, expected, branches)
        fail = len(units)
        for branch in branches:
            units[branch + 1] = fail - (branch - 1)
        units += const4(2, 0) + ret(2)
        return units, 4, 0, 2, ()

    def replace_case(value, pattern, replacement, expected, all_matches):
        units = const_string(0, S[value]) + const_string(1, S[pattern])
        units += const_string(2, S[replacement])
        target = S_REPLACE_ALL if all_matches else S_REPLACE_FIRST
        units += invoke(0x6E, [0, 1, 2], M[target]) + move_result_object(3)
        units += const_string(4, S[expected])
        units += invoke(0x6E, [3, 4], M[S_EQUALS]) + move_result(5)
        branches = []
        units = finish(units, 5, 4, 1, branches)
        fail = len(units)
        for branch in branches:
            units[branch + 1] = fail - (branch - 1)
        units += const4(5, 0) + ret(5)
        return units, 6, 0, 3, ()

    def split_case(value, pattern, limit, pieces):
        units = const_string(0, S[value]) + const_string(1, S[pattern])
        if limit is None:
            units += invoke(0x6E, [0, 1], M[S_SPLIT])
        else:
            units += const32(2, limit)
            units += invoke(0x6E, [0, 1, 2], M[S_SPLIT_LIMIT])
        units += move_result_object(3)
        units += array_length(4, 3)
        units += const32(5, len(pieces))
        branches = []
        branches.append(len(units))
        units += [0x33 | (4 << 8) | (5 << 12), 0]
        for index, piece in enumerate(pieces):
            units += const4(4, index)
            units += aget_object(5, 3, 4)
            units += const_string(4, S[piece])
            units += invoke(0x6E, [5, 4], M[S_EQUALS])
            units += move_result(5)
            units += const4(4, 1)
            branches.append(len(units))
            units += [0x33 | (5 << 8) | (4 << 12), 0]
        units += const4(0, 1) + ret(0)
        fail = len(units)
        for branch in branches:
            units[branch + 1] = fail - (branch - 1)
        units += const4(0, 0) + ret(0)
        return units, 6, 0, 3, ()

    def make_catch(name, exc, value, pattern, replacement, all_matches):
        regs = 4
        units = const_string(0, S[value])
        outs = 2
        if pattern is None:
            units += const4(1, 0)
            if name == b"splitNullPattern":
                units += invoke(0x6E, [0, 1], M[S_SPLIT])
                units += move_result_object(2)
            else:
                units += invoke(0x6E, [0, 1], M[S_MATCHES])
                units += move_result(2)
        else:
            units += const_string(1, S[pattern])
            units += const_string(2, S[replacement])
            outs = 3
            target = S_REPLACE_ALL if all_matches else S_REPLACE_FIRST
            units += invoke(0x6E, [0, 1, 2], M[target])
            units += move_result_object(3)
        normal_reg = 3 if pattern is not None else 2
        units += const4(normal_reg, 0) + ret(normal_reg)
        handler = len(units)
        units += move_exception(regs - 2)
        units += instance_of(regs - 1, regs - 2, T[exc])
        units += ret(regs - 1)
        tries = [(0, handler, [(T[exc], handler)], None)]
        return units, regs, 0, outs, tries

    builders = {(FLOW, b"<init>"): init_method}
    for name, value, pattern, expected in MATCH_CASES:
        builders[(FLOW, name)] = lambda v=value, p=pattern, e=expected: match_case(v, p, e)
    for name, value, pattern, replacement, expected, all_matches in REPLACE_CASES:
        builders[(FLOW, name)] = (
            lambda v=value, p=pattern, r=replacement, e=expected, a=all_matches: replace_case(v, p, r, e, a)
        )
    for name, value, pattern, limit, pieces in SPLIT_CASES:
        builders[(FLOW, name)] = lambda v=value, p=pattern, l=limit, s=pieces: split_case(v, p, l, s)
    for name, exc, value, pattern, replacement, all_matches in CATCH_CASES:
        builders[(FLOW, name)] = (
            lambda n=name, x=exc, v=value, p=pattern, r=replacement, a=all_matches: make_catch(n, x, v, p, r, a)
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
            f"FAIL: classes_regex3.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, {len(CASE_NAMES)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
