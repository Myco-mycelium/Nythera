#!/usr/bin/env python3
"""Build `userprog/classes_character2.dex`.

Proves the remaining `java.lang.Character` surface over 36 cases: int
classification overloads, titlecase and defined checks, `getType`, the int
case-mapping overloads, invalid code point refusals, and the `Character`
public static constants read through `sget`.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_character2.dex"

EXPECTED_SHA256 = "1ac5348a65615f75c4a205fd33ffc99ce961ea21aa35c9832ef339db387163b6"
EXPECTED_SIZE = 4104

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
CHARACTER = b"Ljava/lang/Character;"
FLOW = b"Lnyrqis/apk/Char2Flow;"
IAE = b"Ljava/lang/IllegalArgumentException;"
SOURCE = b"Char2Flow.java"

I = b"I"
V = b"V"
Z = b"Z"
C = b"C"

Z_I = (Z, (I,))
Z_C = (Z, (C,))
I_I = (I, (I,))
I_C = (I, (C,))
Z_OBJ = (Z, (OBJECT,))
INIT_VOID = (V, ())
FLOW_Z = (Z, ())

# (name, method, proto, args, expected)
METHOD_CASES = [
    (b"isDigitIntMath", b"isDigit", Z_I, [0x1D7CE], 1),
    (b"isLetterIntDeseret", b"isLetter", Z_I, [0x10400], 1),
    (b"isTitleCaseTitle", b"isTitleCase", Z_C, [0x01C5], 1),
    (b"isTitleCaseLower", b"isTitleCase", Z_C, [0x61], 0),
    (b"isTitleCaseInt", b"isTitleCase", Z_I, [0x01C5], 1),
    (b"isDefinedLetter", b"isDefined", Z_C, [0x41], 1),
    (b"isDefinedUnassigned", b"isDefined", Z_C, [0x0378], 0),
    (b"isDefinedPrivateUse", b"isDefined", Z_C, [0xE000], 1),
    (b"isDefinedIntDeseret", b"isDefined", Z_I, [0x10400], 1),
    (b"getTypeUpper", b"getType", I_C, [0x41], 1),
    (b"getTypeLower", b"getType", I_C, [0x61], 2),
    (b"getTypeDigit", b"getType", I_C, [0x35], 9),
    (b"getTypeSpace", b"getType", I_C, [0x20], 12),
    (b"getTypeTitle", b"getType", I_C, [0x01C5], 3),
    (b"getTypeMark", b"getType", I_C, [0x0301], 6),
    (b"getTypeHan", b"getType", I_C, [0x4E2D], 5),
    (b"getTypeEmoji", b"getType", I_I, [0x1F600], 28),
    (b"getTypeSurrogate", b"getType", I_C, [0xD800], 19),
    (b"getTypeUnassigned", b"getType", I_C, [0x0378], 0),
    (b"toUpperCaseIntDeseret", b"toUpperCase", I_I, [0x10428], 0x10400),
    (b"toLowerCaseIntDeseret", b"toLowerCase", I_I, [0x10400], 0x10428),
    (b"toUpperCaseIntSharpS", b"toUpperCase", I_I, [0x00DF], 0x00DF),
]
CATCH_CASES = [
    (b"isDigitIntInvalidCatch", b"isDigit", Z_I, [-1]),
    (b"isLetterIntInvalidCatch", b"isLetter", Z_I, [0x110000]),
    (b"isDefinedIntInvalidCatch", b"isDefined", Z_I, [-1]),
    (b"getTypeInvalidCatch", b"getType", I_I, [0x110000]),
    (b"toUpperCaseIntInvalidCatch", b"toUpperCase", I_I, [0x110000]),
]
FIELD_CASES = [
    (b"fieldMinRadix", b"MIN_RADIX", I, 2),
    (b"fieldMaxRadix", b"MAX_RADIX", I, 36),
    (b"fieldMinSupplementary", b"MIN_SUPPLEMENTARY_CODE_POINT", I, 0x10000),
    (b"fieldMaxCodePoint", b"MAX_CODE_POINT", I, 0x10FFFF),
    (b"fieldMinHighSurrogate", b"MIN_HIGH_SURROGATE", C, 0xD800),
    (b"fieldSize", b"SIZE", I, 16),
    (b"fieldBytes", b"BYTES", I, 2),
    (b"fieldUpperLetter", b"UPPERCASE_LETTER", I, 1),
    (b"fieldOtherSymbol", b"OTHER_SYMBOL", I, 28),
]
CASE_NAMES = (
    [case[0] for case in METHOD_CASES]
    + [case[0] for case in CATCH_CASES]
    + [case[0] for case in FIELD_CASES]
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


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_exception(reg):
    return [0x0D | (reg << 8)]


def instance_of(dest, source, type_idx):
    return [0x20 | (dest << 8) | (source << 12), type_idx & 0xFFFF]


def ret(reg):
    return [0x0F | (reg << 8)]


def return_void():
    return [0x0E]


def sget(reg, field_idx):
    return [0x60 | (reg << 8), field_idx & 0xFFFF]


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


def finish(units, result_reg, scratch_reg, expected):
    units = list(units)
    units += const32(scratch_reg, expected)
    units += [0x33 | (result_reg << 8) | (scratch_reg << 12), 4]
    units += const4(result_reg, 1) + ret(result_reg)
    units += const4(result_reg, 0) + ret(result_reg)
    return units


def build_dex() -> bytes:
    protos = sorted(
        {INIT_VOID, FLOW_Z, Z_OBJ}
        | {case[2] for case in METHOD_CASES}
        | {case[2] for case in CATCH_CASES},
        key=lambda p: (p[0], tuple(p[1])),
    )

    method_defs = [
        (OBJECT, b"<init>", INIT_VOID),
        (FLOW, b"<init>", INIT_VOID),
    ]
    for _name, method_name, proto, _args, _expected in METHOD_CASES:
        entry = (CHARACTER, method_name, proto)
        if entry not in method_defs:
            method_defs.append(entry)
    for _name, method_name, proto, _args in CATCH_CASES:
        entry = (CHARACTER, method_name, proto)
        if entry not in method_defs:
            method_defs.append(entry)
    for name in CASE_NAMES:
        method_defs.append((FLOW, name, FLOW_Z))
    protos = sorted(
        set(protos) | {m[2] for m in method_defs},
        key=lambda p: (p[0], tuple(p[1])),
    )

    fields = sorted(
        {(CHARACTER, name, field_type) for _n, name, field_type, _v in FIELD_CASES},
        key=lambda f: (f[0], f[1], f[2]),
    )

    descriptors = sorted(
        {OBJECT, STRING, CHARACTER, FLOW, IAE, I, V, Z, C}
        | {p[0] for p in protos}
        | {x for p in protos for x in p[1]}
        | {f[2] for f in fields},
        key=lambda d: d.decode("utf-8"),
    )

    strings = [OBJECT, STRING, CHARACTER, FLOW, IAE, SOURCE, b"<init>"]
    for _cls, name, _proto in method_defs:
        strings.append(name)
    for _cls, name, _type in fields:
        strings.append(name)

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

    fields.sort(key=lambda f: (T[f[0]], S[f[1]], T[f[2]]))
    F = {(cls, name, field_type): i for i, (cls, name, field_type) in enumerate(fields)}

    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    def init_method():
        units = invoke(0x70, [0], M[(OBJECT, b"<init>", INIT_VOID)]) + return_void()
        return units, 1, 1, 1, ()

    def method_case(method_name, proto, args, expected):
        units = []
        for index, value in enumerate(args):
            units += const32(index, value)
        units += invoke(0x71, list(range(len(args))), M[(CHARACTER, method_name, proto)])
        units += move_result(len(args))
        units = finish(units, len(args), len(args) + 1, expected)
        return units, len(args) + 2, 0, max(1, len(args)), ()

    def catch_case(method_name, proto, args):
        regs = 4
        units = []
        for index, value in enumerate(args):
            units += const32(index, value)
        units += invoke(0x71, list(range(len(args))), M[(CHARACTER, method_name, proto)])
        units += move_result(len(args))
        units += const4(len(args), 0) + ret(len(args))
        handler = len(units)
        units += move_exception(regs - 2)
        units += instance_of(regs - 1, regs - 2, T[IAE])
        units += ret(regs - 1)
        tries = [(0, handler, [(T[IAE], handler)], None)]
        return units, regs, 0, max(1, len(args)), tries

    def field_case(field_name, field_type, expected):
        units = sget(0, F[(CHARACTER, field_name, field_type)])
        units = finish(units, 0, 1, expected)
        return units, 2, 0, 1, ()

    builders = {(FLOW, b"<init>"): init_method}
    for name, method_name, proto, args, expected in METHOD_CASES:
        builders[(FLOW, name)] = (
            lambda m=method_name, p=proto, a=args, e=expected: method_case(m, p, a, e)
        )
    for name, method_name, proto, args in CATCH_CASES:
        builders[(FLOW, name)] = (
            lambda m=method_name, p=proto, a=args: catch_case(m, p, a)
        )
    for name, field_name, field_type, expected in FIELD_CASES:
        builders[(FLOW, name)] = (
            lambda f=field_name, t=field_type, e=expected: field_case(f, t, e)
        )

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    field_ids_off = proto_ids_off + 12 * len(protos)
    method_ids_off = field_ids_off + 8 * len(fields)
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
        (0x0004, len(fields), field_ids_off),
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
    struct.pack_into("<I", header, 80, len(fields))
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
    for cls, name, field_type in fields:
        fields_blob += struct.pack("<HHI", T[cls], T[field_type], S[name])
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
            f"FAIL: classes_character2.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest}, {len(CASE_NAMES)} cases)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
