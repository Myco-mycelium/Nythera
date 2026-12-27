#!/usr/bin/env python3
"""Build `userprog/classes_strcase.dex`.

Proves real Unicode case conversion on `java.lang.String`:

    Lnyrqis/apk/CaseFlow;
        upperAscii()I      "Hello World 123!".toUpperCase() == "HELLO WORLD 123!"
        lowerAscii()I      "Hello World 123!".toLowerCase() == "hello world 123!"
        upperLatin()I      "caf\\u00e9 na\\u00efve \\u00ff".toUpperCase() == upper form
        lowerLatin()I      "CAF\\u00c9 NA\\u00cfVE \\u0178".toLowerCase() == lower form
        upperSharp()I      "Stra\\u00dfe".toUpperCase() == "STRASSE" (multi-unit expansion)
        lowerSharp()I      "STRASSE".toLowerCase() == "strasse"
        upperGreek()I      "\\u03b1\\u03b2\\u03b3 \\u03c9".toUpperCase() == "\\u0391\\u0392\\u0393 \\u03a9"
        lowerGreek()I      "\\u0391\\u0392\\u0393 \\u03a9".toLowerCase() == "\\u03b1\\u03b2\\u03b3 \\u03c9"
        upperCyrillic()I   "\\u043f\\u0440\\u0438\\u0432\\u0435\\u0442".toUpperCase() == upper form
        lowerCyrillic()I   "\\u041f\\u0420\\u0418\\u0412\\u0415\\u0422".toLowerCase() == lower form
        upperMixed()I      "a\\u00e9\\u03a9\\u0436".toUpperCase() == "A\\u00c9\\u03a9\\u0416"
        upperDeseret()I    U+10428 (surrogate pair) uppercases to U+10400
        ignoreAscii()I     "Hello".equalsIgnoreCase("hELLo") == 1
        ignoreLatin()I     "CAF\\u00c9".equalsIgnoreCase("caf\\u00e9") == 1
        ignoreGreek()I     "\\u0391\\u0392\\u0393".equalsIgnoreCase("\\u03b1\\u03b2\\u03b3") == 1
        ignoreSharp()I     "Stra\\u00dfe".equalsIgnoreCase("STRASSE") == 0
        regionLatin()I     "xxCAF\\u00c9yy".regionMatches(true,2,"caf\\u00e9",0,4) == 1
        ignoreNull()I      "a".equalsIgnoreCase(null) == 0
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_strcase.dex"

EXPECTED_SHA256 = "3a8ef7e892144994e7efd44b7aa6589c7d3366757db4972ad042ab829a16a384"
EXPECTED_SIZE = 2536

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
CHAR_ARRAY = b"[C"
FLOW = b"Lnyrqis/apk/CaseFlow;"
SOURCE = b"CaseFlow.java"

HELLO = b"Hello World 123!"
HELLO_UP = b"HELLO WORLD 123!"
HELLO_LOW = b"hello world 123!"
CAFE_LOW = "café naïve ÿ".encode("utf-8")
CAFE_UP = "CAFÉ NAÏVE Ÿ".encode("utf-8")
STRASSE_LOW = "Straße".encode("utf-8")
STRASSE_UP = b"STRASSE"
STRASSE_ONLY_LOW = b"strasse"
GREEK_LOW = "αβγ ω".encode("utf-8")
GREEK_UP = "ΑΒΓ Ω".encode("utf-8")
CYR_LOW = "привет".encode("utf-8")
CYR_UP = "ПРИВЕТ".encode("utf-8")
MIXED_LOW = "aéΩж".encode("utf-8")
MIXED_UP = "AÉΩЖ".encode("utf-8")
CAFE_ONLY_UP = "CAFÉ".encode("utf-8")
CAFE_ONLY_LOW = "café".encode("utf-8")
GREEK_ONLY_UP = "ΑΒΓ".encode("utf-8")
GREEK_ONLY_LOW = "αβγ".encode("utf-8")
REGION_TEXT = "xxCAFÉyy".encode("utf-8")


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
    return [0x12 | (reg << 8) | ((value & 0xF) << 12)]


def c16(reg, value):
    return [0x13 | (reg << 8), value & 0xFFFF]


def c32(reg, value):
    value &= 0xFFFFFFFF
    return [0x14 | (reg << 8), value & 0xFFFF, (value >> 16) & 0xFFFF]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx & 0xFFFF]


def aput(value_reg, array_reg, index_reg, opcode):
    return [opcode | (value_reg << 8), array_reg | (index_reg << 8)]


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


def invoke_range(opcode, count, start, method_idx):
    assert count <= 255
    return [opcode | (count << 8), method_idx & 0xFFFF, start]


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


def finish_checks(units, compare_pairs, result_reg):
    branches = []
    for a, b in compare_pairs:
        branches.append(len(units))
        units += [0x33 | (a << 8) | (b << 12), 0]
    units += c4(result_reg, 1) + ret(result_reg)
    fail = len(units)
    units += c4(result_reg, 0) + ret(result_reg)
    for at in branches:
        units[at + 1] = (fail - at) & 0xFFFF
    return units


def build_dex() -> bytes:
    flow_methods = [
        b"upperAscii",
        b"lowerAscii",
        b"upperLatin",
        b"lowerLatin",
        b"upperSharp",
        b"lowerSharp",
        b"upperGreek",
        b"lowerGreek",
        b"upperCyrillic",
        b"lowerCyrillic",
        b"upperMixed",
        b"upperDeseret",
        b"ignoreAscii",
        b"ignoreLatin",
        b"ignoreGreek",
        b"ignoreSharp",
        b"regionLatin",
        b"ignoreNull",
    ]
    strings = [
        OBJECT,
        STRING,
        CHAR_ARRAY,
        FLOW,
        SOURCE,
        b"<init>",
        b"equals",
        b"length",
        b"charAt",
        b"toUpperCase",
        b"toLowerCase",
        b"equalsIgnoreCase",
        b"regionMatches",
        b"Hello",
        b"hELLo",
        b"a",
        HELLO,
        HELLO_UP,
        HELLO_LOW,
        CAFE_LOW,
        CAFE_UP,
        STRASSE_LOW,
        STRASSE_UP,
        STRASSE_ONLY_LOW,
        GREEK_LOW,
        GREEK_UP,
        CYR_LOW,
        CYR_UP,
        MIXED_LOW,
        MIXED_UP,
        CAFE_ONLY_UP,
        CAFE_ONLY_LOW,
        GREEK_ONLY_UP,
        GREEK_ONLY_LOW,
        REGION_TEXT,
        b"I",
        b"V",
        b"Z",
        b"L",
        b"II",
        b"ZL",
        b"VL",
        b"ZZILII",
    ]
    strings += flow_methods
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, STRING, CHAR_ARRAY, FLOW, b"I", b"V", b"Z"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"V", ()),
        (b"V", (CHAR_ARRAY,)),
        (b"Z", (OBJECT,)),
        (b"I", ()),
        (b"I", (b"I",)),
        (STRING, ()),
        (b"Z", (STRING,)),
        (b"Z", (b"Z", b"I", STRING, b"I", b"I")),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    init_void = (b"V", ())
    init_chars = (b"V", (CHAR_ARRAY,))
    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (STRING, b"<init>", init_chars),
        (STRING, b"equals", (b"Z", (OBJECT,))),
        (STRING, b"length", (b"I", ())),
        (STRING, b"charAt", (b"I", (b"I",))),
        (STRING, b"toUpperCase", (STRING, ())),
        (STRING, b"toLowerCase", (STRING, ())),
        (STRING, b"equalsIgnoreCase", (b"Z", (STRING,))),
        (STRING, b"regionMatches", (b"Z", (b"Z", b"I", STRING, b"I", b"I"))),
    ]
    method_defs += [(FLOW, name, (b"I", ())) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    S_INIT_CHARS = (STRING, b"<init>", init_chars)
    S_EQUALS = (STRING, b"equals", (b"Z", (OBJECT,)))
    S_LENGTH = (STRING, b"length", (b"I", ()))
    S_CHARAT = (STRING, b"charAt", (b"I", (b"I",)))
    S_UP = (STRING, b"toUpperCase", (STRING, ()))
    S_LOW = (STRING, b"toLowerCase", (STRING, ()))
    S_EQ_IGNORE = (STRING, b"equalsIgnoreCase", (b"Z", (STRING,)))
    S_REGION = (STRING, b"regionMatches", (b"Z", (b"Z", b"I", STRING, b"I", b"I")))

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def units_case(text, expected, upper):
        units = const_string(0, S[text])
        units += invoke(0x6E, [0], M[S_UP if upper else S_LOW])
        units += move_result_object(1)
        units += const_string(2, S[expected])
        units += invoke(0x6E, [1, 2], M[S_EQUALS])
        units += move_result(3)
        units += ret(3)
        return units, 4, 0, 2, ()

    def units_ignore(left, right, null_other=False):
        units = const_string(0, S[left])
        if null_other:
            units += c4(1, 0)
        else:
            units += const_string(1, S[right])
        units += invoke(0x6E, [0, 1], M[S_EQ_IGNORE])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def units_region():
        units = const_string(0, S[REGION_TEXT])
        units += c4(1, 1)
        units += c4(2, 2)
        units += const_string(3, S[CAFE_ONLY_LOW])
        units += c4(4, 0)
        units += c4(5, 4)
        units += invoke_range(0x74, 6, 0, M[S_REGION])
        units += move_result(6) + ret(6)
        return units, 7, 0, 6, ()

    def units_deseret():
        units = c4(0, 2) + new_array(1, 0, T[CHAR_ARRAY])
        units += c4(2, 0) + c32(3, 0xD801) + aput(3, 1, 2, 0x50)
        units += c4(2, 1) + c32(3, 0xDC28) + aput(3, 1, 2, 0x50)
        units += new_instance(4, T[STRING])
        units += invoke(0x70, [4, 1], M[S_INIT_CHARS])
        units += invoke(0x6E, [4], M[S_UP]) + move_result_object(5)
        units += invoke(0x6E, [5], M[S_LENGTH]) + move_result(6)
        units += c4(7, 0)
        units += invoke(0x6E, [5, 7], M[S_CHARAT]) + move_result(8)
        units += c4(7, 1)
        units += invoke(0x6E, [5, 7], M[S_CHARAT]) + move_result(9)
        units += c32(10, 2) + c32(11, 0xD801) + c32(12, 0xDC00)
        units = finish_checks(units, [(6, 10), (8, 11), (9, 12)], 13)
        return units, 14, 0, 2, ()

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"upperAscii"): lambda: units_case(HELLO, HELLO_UP, True),
        (FLOW, b"lowerAscii"): lambda: units_case(HELLO, HELLO_LOW, False),
        (FLOW, b"upperLatin"): lambda: units_case(CAFE_LOW, CAFE_UP, True),
        (FLOW, b"lowerLatin"): lambda: units_case(CAFE_UP, CAFE_LOW, False),
        (FLOW, b"upperSharp"): lambda: units_case(STRASSE_LOW, STRASSE_UP, True),
        (FLOW, b"lowerSharp"): lambda: units_case(STRASSE_UP, STRASSE_ONLY_LOW, False),
        (FLOW, b"upperGreek"): lambda: units_case(GREEK_LOW, GREEK_UP, True),
        (FLOW, b"lowerGreek"): lambda: units_case(GREEK_UP, GREEK_LOW, False),
        (FLOW, b"upperCyrillic"): lambda: units_case(CYR_LOW, CYR_UP, True),
        (FLOW, b"lowerCyrillic"): lambda: units_case(CYR_UP, CYR_LOW, False),
        (FLOW, b"upperMixed"): lambda: units_case(MIXED_LOW, MIXED_UP, True),
        (FLOW, b"upperDeseret"): units_deseret,
        (FLOW, b"ignoreAscii"): lambda: units_ignore(b"Hello", b"hELLo"),
        (FLOW, b"ignoreLatin"): lambda: units_ignore(CAFE_ONLY_UP, CAFE_ONLY_LOW),
        (FLOW, b"ignoreGreek"): lambda: units_ignore(GREEK_ONLY_UP, GREEK_ONLY_LOW),
        (FLOW, b"ignoreSharp"): lambda: units_ignore(STRASSE_LOW, STRASSE_UP),
        (FLOW, b"regionLatin"): units_region,
        (FLOW, b"ignoreNull"): lambda: units_ignore(b"a", b"a", null_other=True),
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
            f"FAIL: classes_strcase.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
