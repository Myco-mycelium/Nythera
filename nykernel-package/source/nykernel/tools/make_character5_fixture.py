#!/usr/bin/env python3
"""Build `userprog/classes_character5.dex`.

Proves Character.isJavaIdentifierStart/Part, isUnicodeIdentifierStart/Part,
isIdentifierIgnorable and the deprecated isJavaLetter/isJavaLetterOrDigit
aliases over 60 cases with both char and int overloads.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_character5.dex"

EXPECTED_SHA256 = "d219b98eab4c4625367569805493ce8a2162646af51f030af68937c86ae18752"
EXPECTED_SIZE = 5412

OBJECT = b"Ljava/lang/Object;"
CHARACTER = b"Ljava/lang/Character;"
FLOW = b"Lnyrqis/apk/Char5Flow;"
SOURCE = b"Char5Flow.java"

I = b"I"
C = b"C"
V = b"V"
Z = b"Z"

Z_C = (Z, (C,))
Z_I = (Z, (I,))
INIT_VOID = (V, ())
FLOW_Z = (Z, ())

# (case name, Character method, overload "C"/"I", code point, expected)
CASES = [
    # isJavaIdentifierStart / isJavaLetter
    (b"jisLetter", "isJavaIdentifierStart", "C", 0x61, 1),
    (b"jisDollar", "isJavaIdentifierStart", "C", 0x24, 1),
    (b"jisUnderscore", "isJavaIdentifierStart", "C", 0x5F, 1),
    (b"jisDigitStart", "isJavaIdentifierStart", "C", 0x30, 0),
    (b"jisSpace", "isJavaIdentifierStart", "C", 0x20, 0),
    (b"jisRomanOne", "isJavaIdentifierStart", "I", 0x2160, 1),
    (b"jisEuro", "isJavaIdentifierStart", "I", 0x20AC, 1),
    (b"jisDeseret", "isJavaIdentifierStart", "I", 0x10400, 1),
    (b"jisInvalid", "isJavaIdentifierStart", "I", 0x110000, 0),
    (b"jisCombining", "isJavaIdentifierStart", "I", 0x301, 0),
    (b"isJavaLetterAlias", "isJavaLetter", "C", 0x61, 1),
    # isJavaIdentifierPart / isJavaLetterOrDigit
    (b"jipLetter", "isJavaIdentifierPart", "C", 0x61, 1),
    (b"jipUnderscore", "isJavaIdentifierPart", "C", 0x5F, 1),
    (b"jipDollar", "isJavaIdentifierPart", "C", 0x24, 1),
    (b"jipDigit", "isJavaIdentifierPart", "C", 0x30, 1),
    (b"jipSpace", "isJavaIdentifierPart", "C", 0x20, 0),
    (b"jipAcute", "isJavaIdentifierPart", "I", 0x301, 1),
    (b"jipVisarga", "isJavaIdentifierPart", "I", 0x903, 1),
    (b"jipEnclosing", "isJavaIdentifierPart", "I", 0x20DD, 0),
    (b"jipZeroWidth", "isJavaIdentifierPart", "I", 0x200B, 1),
    (b"jipBell", "isJavaIdentifierPart", "I", 0x7, 1),
    (b"jipInvalid", "isJavaIdentifierPart", "I", 0x110000, 0),
    (b"isJavaLetterOrDigitAlias", "isJavaLetterOrDigit", "C", 0x30, 1),
    # isUnicodeIdentifierStart
    (b"uisLetter", "isUnicodeIdentifierStart", "C", 0x61, 1),
    (b"uisUnderscore", "isUnicodeIdentifierStart", "C", 0x5F, 0),
    (b"uisDollar", "isUnicodeIdentifierStart", "C", 0x24, 0),
    (b"uisDigit", "isUnicodeIdentifierStart", "C", 0x30, 0),
    (b"uisRomanOne", "isUnicodeIdentifierStart", "I", 0x2160, 1),
    (b"uisAcute", "isUnicodeIdentifierStart", "I", 0x301, 0),
    (b"uisVerticalTilde", "isUnicodeIdentifierStart", "I", 0x2E2F, 1),
    (b"uisOtherIdStart", "isUnicodeIdentifierStart", "I", 0x2118, 1),
    (b"uisDeseret", "isUnicodeIdentifierStart", "I", 0x10400, 1),
    (b"uisInvalid", "isUnicodeIdentifierStart", "I", 0x110000, 0),
    # isUnicodeIdentifierPart
    (b"uipLetter", "isUnicodeIdentifierPart", "C", 0x61, 1),
    (b"uipUnderscore", "isUnicodeIdentifierPart", "C", 0x5F, 1),
    (b"uipDollar", "isUnicodeIdentifierPart", "C", 0x24, 0),
    (b"uipDigit", "isUnicodeIdentifierPart", "C", 0x30, 1),
    (b"uipSpace", "isUnicodeIdentifierPart", "C", 0x20, 0),
    (b"uipAcute", "isUnicodeIdentifierPart", "I", 0x301, 1),
    (b"uipEnclosing", "isUnicodeIdentifierPart", "I", 0x20DD, 0),
    (b"uipZeroWidth", "isUnicodeIdentifierPart", "I", 0x200B, 1),
    (b"uipBell", "isUnicodeIdentifierPart", "I", 0x7, 1),
    (b"uipVerticalTilde", "isUnicodeIdentifierPart", "I", 0x2E2F, 1),
    (b"uipOtherIdContinue", "isUnicodeIdentifierPart", "I", 0xB7, 1),
    (b"uipOtherIdStart", "isUnicodeIdentifierPart", "I", 0x2118, 1),
    (b"uipInvalid", "isUnicodeIdentifierPart", "I", 0x110000, 0),
    # isIdentifierIgnorable
    (b"iiNul", "isIdentifierIgnorable", "I", 0x0, 1),
    (b"iiBackspace", "isIdentifierIgnorable", "I", 0x8, 1),
    (b"iiTab", "isIdentifierIgnorable", "I", 0x9, 0),
    (b"iiSo", "isIdentifierIgnorable", "I", 0xE, 1),
    (b"iiEsc", "isIdentifierIgnorable", "I", 0x1B, 1),
    (b"iiFs", "isIdentifierIgnorable", "I", 0x1C, 0),
    (b"iiDel", "isIdentifierIgnorable", "I", 0x7F, 1),
    (b"iiNel", "isIdentifierIgnorable", "I", 0x9F, 1),
    (b"iiNbsp", "isIdentifierIgnorable", "I", 0xA0, 0),
    (b"iiSoftHyphen", "isIdentifierIgnorable", "C", 0xAD, 1),
    (b"iiZeroWidth", "isIdentifierIgnorable", "I", 0x200B, 1),
    (b"iiBom", "isIdentifierIgnorable", "I", 0xFEFF, 1),
    (b"iiLetter", "isIdentifierIgnorable", "I", 0x61, 0),
    (b"iiInvalid", "isIdentifierIgnorable", "I", 0x110000, 0),
]
CASE_NAMES = [case[0] for case in CASES]
METHOD_NAMES = sorted({case[1].encode() for case in CASES})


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


def move_result(reg):
    return [0x0A | (reg << 8)]


def ret(reg):
    return [0x0F | (reg << 8)]


def return_void():
    return [0x0E]


def invoke(opcode, regs, method_idx):
    count = len(regs)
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


def finish(units, result_reg, scratch_reg, expected):
    units = list(units)
    units += c32(scratch_reg, expected)
    units += [0x33 | (result_reg << 8) | (scratch_reg << 12), 0]
    # branch offset patched later
    branch = len(units) - 2
    units += c4(result_reg, 1) + ret(result_reg)
    fail = len(units)
    units[branch + 1] = fail - branch
    units += c4(result_reg, 0) + ret(result_reg)
    return units


def shorty_char(desc):
    if desc in (Z, C, I, b"S", b"J", b"F", b"D", V):
        return desc
    if desc.startswith(b"L") or desc.startswith(b"["):
        return b"L"
    return desc[0:1]


def build_dex() -> bytes:
    protos = sorted(
        {INIT_VOID, FLOW_Z, Z_C, Z_I}, key=lambda p: (p[0], tuple(p[1]))
    )
    method_defs = [
        (OBJECT, b"<init>", INIT_VOID),
        (FLOW, b"<init>", INIT_VOID),
    ]
    method_defs += [(CHARACTER, name, Z_C) for name in METHOD_NAMES if name != b"isJavaLetterOrDigit"]
    method_defs += [(CHARACTER, b"isJavaLetterOrDigit", Z_C)]
    method_defs += [(CHARACTER, b"isJavaIdentifierStart", Z_I)]
    method_defs += [(CHARACTER, b"isJavaIdentifierPart", Z_I)]
    method_defs += [(CHARACTER, b"isUnicodeIdentifierStart", Z_I)]
    method_defs += [(CHARACTER, b"isUnicodeIdentifierPart", Z_I)]
    method_defs += [(CHARACTER, b"isIdentifierIgnorable", Z_I)]
    method_defs += [(FLOW, name, FLOW_Z) for name in CASE_NAMES]

    texts = [OBJECT, CHARACTER, FLOW, SOURCE, b"<init>"] + METHOD_NAMES
    strings = list(dict.fromkeys(texts + CASE_NAMES + [I, C, V, Z]))
    for proto in protos:
        strings.append(proto[0])
        strings += list(proto[1])
        strings.append(shorty_char(proto[0]) + b"".join(shorty_char(p) for p in proto[1]))
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)

    descriptors = sorted([OBJECT, CHARACTER, FLOW, I, C, V, Z], key=lambda d: S[d])
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    def init_method():
        units = invoke(0x70, [0], M[(OBJECT, b"<init>", INIT_VOID)]) + return_void()
        return units, 1, 1, 1, ()

    def call_case(method, kind, value, expected):
        proto = Z_C if kind == "C" else Z_I
        target = (CHARACTER, method.encode(), proto)
        if kind == "C":
            units = c16(0, value)
        else:
            units = c32(0, value & 0xFFFFFFFF)
        units += invoke(0x71, [0], M[target])
        units += move_result(1)
        units = finish(units, 1, 2, expected)
        return units, 4, 0, 1, ()

    builders = {(FLOW, b"<init>"): init_method}
    for name, method, kind, value, expected in CASES:
        builders[(FLOW, name)] = lambda m=method, k=kind, v=value, e=expected: call_case(
            m, k, v, e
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
            data += uleb(method_idx - previous) + uleb(flags) + uleb(code_offsets[method_idx])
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
            f"FAIL: classes_character5.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, {len(CASE_NAMES)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
