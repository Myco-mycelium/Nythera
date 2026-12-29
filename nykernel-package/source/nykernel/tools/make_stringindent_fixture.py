#!/usr/bin/env python3
"""Build `userprog/classes_stringindent.dex`.

Proves Java String indentation and escape translation:

    Lnyrqis/apk/IndentFlow;
        indentPositive()I          "a\\nb".indent(2) == "  a\\n  b\\n" -> 1
        indentCrlf()I              "a\\r\\nb".indent(0) == "a\\nb\\n" -> 1
        indentCr()I                "a\\rb".indent(0) == "a\\nb\\n" -> 1
        indentTrailing()I          "a\\n".indent(0) == "a\\n" -> 1
        indentEmpty()I             "".indent(4) == "" -> 1
        indentBlank()I             "\\n".indent(2) == "  \\n" -> 1
        indentNegative()I          "    a\\n  b\\nc".indent(-2) -> 1
        indentNegativeAll()I       "  a".indent(-5) == "a\\n" -> 1
        indentNegativeTab()I       "\\ta".indent(-1) == "a\\n" -> 1
        indentBlankNegative()I     "  \\n x".indent(-1) == " \\nx\\n" -> 1
        indentMin()I               " \\t a".indent(MIN_VALUE) == "a\\n" -> 1
        escapesBasic()I            "\\n \\t \\r \\f \\b" translate to controls -> 1
        escapesQuotes()I           quote, apostrophe, backslash, space -> 1
        escapesOctal()I            "\\101\\102\\7\\377" -> "AB" + BEL + U+00FF -> 1
        escapesLineCont()I         backslash-newline continuation -> 1
        escapesMixed()I            "x\\sy\\n\\101" -> "x y\\nA" -> 1
        escapesEmpty()I            "".translateEscapes() == "" -> 1
        escapesInvalid()I          "\\q" throws IllegalArgumentException -> 1
        escapesTrailing()I         "abc\\" throws IllegalArgumentException -> 1
        escapesUnicodeInvalid()I   "\\u0041" throws IllegalArgumentException -> 1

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
OUT = ROOT / "userprog" / "classes_stringindent.dex"

EXPECTED_SHA256 = "3563e0033d5508359e81b013b2035f4a1b6a4b1eadfce31fe2a12bd6b5a479a5"
EXPECTED_SIZE = 2632

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
FLOW = b"Lnyrqis/apk/IndentFlow;"
SOURCE = b"IndentFlow.java"
IAE = b"Ljava/lang/IllegalArgumentException;"

TWO_LINES = b"a\nb"
TWO_LINES_INDENTED = b"  a\n  b\n"
CRLF_LINES = b"a\r\nb"
CR_LINES = b"a\rb"
NORMALIZED_LINES = b"a\nb\n"
ONE_LINE_NL = b"a\n"
EMPTY = b""
JUST_NL = b"\n"
JUST_NL_INDENTED = b"  \n"
INDENT_SRC = b"    a\n  b\nc"
INDENT_NEG_RESULT = b"  a\nb\nc\n"
TWO_SPACES_A = b"  a"
A_NL = b"a\n"
TAB_A = b"\ta"
BLANK_NEG_SRC = b"  \n x"
BLANK_NEG_RESULT = b" \nx\n"
MIXED_WS_A = b" \t a"
ESC_BASIC = b"a\\nb\\tc\\rd\\fe\\bf"
ESC_BASIC_RESULT = b"a\nb\tc\rd\x0ce\x08f"
ESC_QUOTES = b"\\\"" + b"\\'" + b"\\\\" + b"\\s"
ESC_QUOTES_RESULT = b"\"'\\ "
ESC_OCTAL = b"\\101\\102\\7\\377"
ESC_OCTAL_RESULT = b"AB\x07\xc3\xbf"
ESC_LINE_CONT = b"a\\\nb"
ESC_LINE_RESULT = b"ab"
ESC_MIXED = b"x\\sy\\n\\101"
ESC_MIXED_RESULT = b"x y\nA"
ESC_INVALID = b"\\q"
ESC_TRAILING = b"abc\\"
ESC_UNICODE = b"\\u0041"

FLOW_METHODS = [
    b"indentPositive",
    b"indentCrlf",
    b"indentCr",
    b"indentTrailing",
    b"indentEmpty",
    b"indentBlank",
    b"indentNegative",
    b"indentNegativeAll",
    b"indentNegativeTab",
    b"indentBlankNegative",
    b"indentMin",
    b"escapesBasic",
    b"escapesQuotes",
    b"escapesOctal",
    b"escapesLineCont",
    b"escapesMixed",
    b"escapesEmpty",
    b"escapesInvalid",
    b"escapesTrailing",
    b"escapesUnicodeInvalid",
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


def move_result_object(reg):
    return [0x0C | (reg << 8)]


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
        IAE,
        b"<init>",
        b"indent",
        b"translateEscapes",
        b"equals",
        b"I",
        b"V",
        b"Z",
        b"LI",
        b"L",
        b"ZL",
        TWO_LINES,
        TWO_LINES_INDENTED,
        CRLF_LINES,
        CR_LINES,
        NORMALIZED_LINES,
        ONE_LINE_NL,
        EMPTY,
        JUST_NL,
        JUST_NL_INDENTED,
        INDENT_SRC,
        INDENT_NEG_RESULT,
        TWO_SPACES_A,
        A_NL,
        TAB_A,
        BLANK_NEG_SRC,
        BLANK_NEG_RESULT,
        MIXED_WS_A,
        ESC_BASIC,
        ESC_BASIC_RESULT,
        ESC_QUOTES,
        ESC_QUOTES_RESULT,
        ESC_OCTAL,
        ESC_OCTAL_RESULT,
        ESC_LINE_CONT,
        ESC_LINE_RESULT,
        ESC_MIXED,
        ESC_MIXED_RESULT,
        ESC_INVALID,
        ESC_TRAILING,
        ESC_UNICODE,
    ]
    strings += FLOW_METHODS
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            STRING,
            FLOW,
            b"I",
            b"V",
            b"Z",
            IAE,
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    init_void = (b"V", ())
    flow_int = (b"I", ())
    string_indent = (STRING, (b"I",))
    string_noarg = (STRING, ())
    equals_proto = (b"Z", (OBJECT,))

    protos = [init_void, flow_int, string_indent, string_noarg, equals_proto]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (STRING, b"indent", string_indent),
        (STRING, b"translateEscapes", string_noarg),
        (STRING, b"equals", equals_proto),
    ]
    method_defs += [(FLOW, name, flow_int) for name in FLOW_METHODS]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    S_INDENT = (STRING, b"indent", string_indent)
    S_TRANS = (STRING, b"translateEscapes", string_noarg)
    S_EQUALS = (STRING, b"equals", equals_proto)

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def indent_case(text, amount, expected):
        units = const_string(0, S[text])
        units += c32(1, amount)
        units += invoke(0x6E, [0, 1], M[S_INDENT])
        units += move_result_object(2)
        units += const_string(3, S[expected])
        units += invoke(0x6E, [2, 3], M[S_EQUALS])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2, ()

    def escapes_case(text, expected):
        units = const_string(0, S[text])
        units += invoke(0x6E, [0], M[S_TRANS])
        units += move_result_object(1)
        units += const_string(2, S[expected])
        units += invoke(0x6E, [1, 2], M[S_EQUALS])
        units += move_result(3) + ret(3)
        return units, 4, 0, 2, ()

    def escapes_catch(text):
        units = const_string(0, S[text])
        units += invoke(0x6E, [0], M[S_TRANS])
        units += move_result_object(1)
        units += c32(2, 99) + ret(2)
        handler = len(units)
        units += move_exception(2) + c32(2, 42) + ret(2)
        tries = [(0, handler, [(T[IAE], handler)], None)]
        return units, 3, 0, 1, tries

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"indentPositive"): lambda: indent_case(TWO_LINES, 2, TWO_LINES_INDENTED),
        (FLOW, b"indentCrlf"): lambda: indent_case(CRLF_LINES, 0, NORMALIZED_LINES),
        (FLOW, b"indentCr"): lambda: indent_case(CR_LINES, 0, NORMALIZED_LINES),
        (FLOW, b"indentTrailing"): lambda: indent_case(ONE_LINE_NL, 0, ONE_LINE_NL),
        (FLOW, b"indentEmpty"): lambda: indent_case(EMPTY, 4, EMPTY),
        (FLOW, b"indentBlank"): lambda: indent_case(JUST_NL, 2, JUST_NL_INDENTED),
        (FLOW, b"indentNegative"): lambda: indent_case(INDENT_SRC, -2, INDENT_NEG_RESULT),
        (FLOW, b"indentNegativeAll"): lambda: indent_case(TWO_SPACES_A, -5, A_NL),
        (FLOW, b"indentNegativeTab"): lambda: indent_case(TAB_A, -1, A_NL),
        (FLOW, b"indentBlankNegative"): lambda: indent_case(BLANK_NEG_SRC, -1, BLANK_NEG_RESULT),
        (FLOW, b"indentMin"): lambda: indent_case(MIXED_WS_A, -2147483648, A_NL),
        (FLOW, b"escapesBasic"): lambda: escapes_case(ESC_BASIC, ESC_BASIC_RESULT),
        (FLOW, b"escapesQuotes"): lambda: escapes_case(ESC_QUOTES, ESC_QUOTES_RESULT),
        (FLOW, b"escapesOctal"): lambda: escapes_case(ESC_OCTAL, ESC_OCTAL_RESULT),
        (FLOW, b"escapesLineCont"): lambda: escapes_case(ESC_LINE_CONT, ESC_LINE_RESULT),
        (FLOW, b"escapesMixed"): lambda: escapes_case(ESC_MIXED, ESC_MIXED_RESULT),
        (FLOW, b"escapesEmpty"): lambda: escapes_case(EMPTY, EMPTY),
        (FLOW, b"escapesInvalid"): lambda: escapes_catch(ESC_INVALID),
        (FLOW, b"escapesTrailing"): lambda: escapes_catch(ESC_TRAILING),
        (FLOW, b"escapesUnicodeInvalid"): lambda: escapes_catch(ESC_UNICODE),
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
            f"FAIL: classes_stringindent.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
