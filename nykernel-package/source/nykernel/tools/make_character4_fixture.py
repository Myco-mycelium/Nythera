#!/usr/bin/env python3
"""Build `userprog/classes_character4.dex`.

Proves Character.isMirrored, Character.isIdeographic, Character.getDirectionality,
the DIRECTIONALITY_* byte constants and the int/char overloads over 41 cases.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_character4.dex"

EXPECTED_SHA256 = "38024fb159421c37074acfae9b89de022c129ab5fe9aa3fd6349767f1e2a3af6"
EXPECTED_SIZE = 4220

OBJECT = b"Ljava/lang/Object;"
CHARACTER = b"Ljava/lang/Character;"
FLOW = b"Lnyrqis/apk/Char4Flow;"
SOURCE = b"Char4Flow.java"

I = b"I"
C = b"C"
V = b"V"
Z = b"Z"
B = b"B"

Z_C = (Z, (C,))
Z_I = (Z, (I,))
I_C = (I, (C,))
I_I = (I, (I,))
INIT_VOID = (V, ())
FLOW_Z = (Z, ())

CONSTANTS = [
    (b"constDirectionalityUndefined", b"DIRECTIONALITY_UNDEFINED", -1),
    (b"constDirectionalityLtr", b"DIRECTIONALITY_LEFT_TO_RIGHT", 0),
    (b"constDirectionalityRtl", b"DIRECTIONALITY_RIGHT_TO_LEFT", 1),
    (b"constDirectionalityArabic", b"DIRECTIONALITY_RIGHT_TO_LEFT_ARABIC", 2),
    (b"constDirectionalityWhitespace", b"DIRECTIONALITY_WHITESPACE", 12),
    (b"constDirectionalityIsolate", b"DIRECTIONALITY_POP_DIRECTIONAL_ISOLATE", 22),
]
MIRRORED_CASES = [
    (b"mirroredOpenParen", "C", 0x28, 1),
    (b"mirroredCloseParen", "C", 0x29, 1),
    (b"mirroredLetter", "C", 0x61, 0),
    (b"mirroredSupplementary", "I", 0x27C5, 1),
    (b"mirroredInvalid", "I", 0x110000, 0),
]
IDEOGRAPHIC_CASES = [
    (b"ideographicHan", "I", 0x6F22, 1),
    (b"ideographicLetter", "I", 0x41, 0),
    (b"ideographicMark", "I", 0x3006, 1),
    (b"ideographicInvalid", "I", 0x110000, 0),
]
DIRECTIONALITY_CHAR_CASES = [
    (b"dirLetterLtr", 0x41, 0),
    (b"dirHebrewRtl", 0x5D0, 1),
    (b"dirArabicAlef", 0x627, 2),
    (b"dirDigitEn", 0x37, 3),
    (b"dirPlusEs", 0x2B, 4),
    (b"dirDollarEt", 0x24, 5),
    (b"dirArabicDigitAn", 0x660, 6),
    (b"dirCommaCs", 0x2C, 7),
    (b"dirAcuteNsm", 0x301, 8),
    (b"dirZwspBn", 0x200B, 9),
    (b"dirParagraphSep", 0x2029, 10),
    (b"dirTabSeg", 0x09, 11),
    (b"dirSpaceWs", 0x20, 12),
    (b"dirBangOn", 0x21, 13),
    (b"dirLre", 0x202A, 14),
    (b"dirLro", 0x202D, 15),
    (b"dirRle", 0x202B, 16),
    (b"dirRlo", 0x202E, 17),
    (b"dirPdf", 0x202C, 18),
    (b"dirLri", 0x2066, 19),
    (b"dirRli", 0x2067, 20),
    (b"dirFsi", 0x2068, 21),
    (b"dirPdi", 0x2069, 22),
]
DIRECTIONALITY_INT_CASES = [
    (b"dirIntLetter", 0x41, 0),
    (b"dirIntLri", 0x2066, 19),
    (b"dirIntInvalid", 0x110000, -1),
]
CASE_NAMES = (
    [c[0] for c in CONSTANTS]
    + [c[0] for c in MIRRORED_CASES]
    + [c[0] for c in IDEOGRAPHIC_CASES]
    + [c[0] for c in DIRECTIONALITY_CHAR_CASES]
    + [c[0] for c in DIRECTIONALITY_INT_CASES]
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


def sget_byte(reg, field_idx):
    return [0x64 | (reg << 8), field_idx & 0xFFFF]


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


def build_dex() -> bytes:
    protos = sorted(
        {INIT_VOID, FLOW_Z, Z_C, Z_I, I_C, I_I}, key=lambda p: (p[0], tuple(p[1]))
    )
    method_defs = [
        (OBJECT, b"<init>", INIT_VOID),
        (FLOW, b"<init>", INIT_VOID),
        (CHARACTER, b"isMirrored", Z_C),
        (CHARACTER, b"isMirrored", Z_I),
        (CHARACTER, b"isIdeographic", Z_I),
        (CHARACTER, b"getDirectionality", I_C),
        (CHARACTER, b"getDirectionality", I_I),
    ]
    method_defs += [(FLOW, name, FLOW_Z) for name in CASE_NAMES]
    field_defs = [(CHARACTER, name, B) for _case, name, _value in CONSTANTS]
    field_defs.sort(key=lambda f: (f[0], f[1], f[2]))

    texts = [OBJECT, CHARACTER, FLOW, SOURCE, b"<init>", b"isMirrored", b"isIdeographic",
             b"getDirectionality"]
    texts += [name for _case, name, _value in CONSTANTS]

    def shorty_char(desc):
        if desc in (Z, B, C, I, b"S", b"J", b"F", b"D", V):
            return desc
        if desc.startswith(b"L") or desc.startswith(b"["):
            return b"L"
        return desc[0:1]

    strings = list(dict.fromkeys(texts + CASE_NAMES + [I, C, V, Z, B]))
    for proto in protos:
        strings.append(proto[0])
        strings += list(proto[1])
        strings.append(shorty_char(proto[0]) + b"".join(shorty_char(p) for p in proto[1]))
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)

    descriptors = sorted([OBJECT, CHARACTER, FLOW, I, C, V, Z, B], key=lambda d: S[d])
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}
    field_defs.sort(key=lambda f: (T[f[0]], S[f[1]], T[f[2]]))
    F = {(cls, name, typ): i for i, (cls, name, typ) in enumerate(field_defs)}

    S_MIR_C = (CHARACTER, b"isMirrored", Z_C)
    S_MIR_I = (CHARACTER, b"isMirrored", Z_I)
    S_IDEO = (CHARACTER, b"isIdeographic", Z_I)
    S_DIR_C = (CHARACTER, b"getDirectionality", I_C)
    S_DIR_I = (CHARACTER, b"getDirectionality", I_I)

    def init_method():
        units = invoke(0x70, [0], M[(OBJECT, b"<init>", INIT_VOID)]) + return_void()
        return units, 1, 1, 1, ()

    def const_case(name, expected):
        units = sget_byte(0, F[(CHARACTER, name, B)])
        units = finish(units, 0, 1, expected)
        return units, 2, 0, 0, ()

    def call_case(target, kind, value, expected):
        regs = 4
        if kind == "C":
            units = c16(0, value)
        else:
            units = c32(0, value)
        units += invoke(0x71, [0], M[target])
        units += move_result(1)
        units = finish(units, 1, 2, expected)
        return units, regs, 0, 1, ()

    builders = {(FLOW, b"<init>"): init_method}
    for name, const_name, expected in CONSTANTS:
        builders[(FLOW, name)] = lambda n=const_name, e=expected: const_case(n, e)
    for name, kind, value, expected in MIRRORED_CASES:
        target = S_MIR_C if kind == "C" else S_MIR_I
        builders[(FLOW, name)] = lambda t=target, k=kind, v=value, e=expected: call_case(t, k, v, e)
    for name, kind, value, expected in IDEOGRAPHIC_CASES:
        builders[(FLOW, name)] = lambda k=kind, v=value, e=expected: call_case(S_IDEO, k, v, e)
    for name, value, expected in DIRECTIONALITY_CHAR_CASES:
        builders[(FLOW, name)] = lambda v=value, e=expected: call_case(S_DIR_C, "C", v, e)
    for name, value, expected in DIRECTIONALITY_INT_CASES:
        builders[(FLOW, name)] = lambda v=value, e=expected: call_case(S_DIR_I, "I", v, e)

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    field_ids_off = proto_ids_off + 12 * len(protos)
    method_ids_off = field_ids_off + 8 * len(field_defs)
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
        (0x0004, len(field_defs), field_ids_off),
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
    struct.pack_into("<I", header, 80, len(field_defs))
    struct.pack_into("<I", header, 84, field_ids_off)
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
    fields_blob = b""
    for cls, name, typ in field_defs:
        fields_blob += struct.pack("<HHI", T[cls], T[typ], S[name])
    methods_blob = b""
    for cls, name, proto in method_defs:
        methods_blob += struct.pack("<HHI", T[cls], proto_index[proto], S[name])

    class_defs_blob = struct.pack(
        "<8I", T[FLOW], 0x1, T[OBJECT], 0, S[SOURCE], 0, class_data_offset, 0
    )

    body = bytearray()
    body += header + string_ids
    body += b"".join(struct.pack("<I", idx) for idx in TYPES)
    body += protos_blob + fields_blob + methods_blob + class_defs_blob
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
            f"FAIL: classes_character4.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, {len(CASE_NAMES)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
