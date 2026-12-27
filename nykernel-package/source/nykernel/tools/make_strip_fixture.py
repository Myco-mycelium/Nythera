#!/usr/bin/env python3
"""Build `userprog/classes_strip.dex`.

Proves Java 11 whitespace-aware `java.lang.String` methods:

    Lnyrqis/apk/StripFlow;
        stripBasic()I          "  hi  ".strip().equals("hi") == 1
        stripUnicode()I        "\\u3000\\u2003hi\\u2028".strip().equals("hi") == 1
        stripControls()I       "\\t\\n\\r\\u001Chi\\u000B\\f".strip().equals("hi") == 1
        stripNbsp()I           "\\u00A0 hi \\u00A0".strip() keeps NBSP (not whitespace) == 1
        stripFigureNbsp()I     "\\u2007x\\u202F".strip() keeps figure/narrow NBSP == 1
        stripLeadingCase()I    "  hi  ".stripLeading().equals("hi  ") == 1
        stripTrailingCase()I   "  hi  ".stripTrailing().equals("  hi") == 1
        stripAll()I            " \\u3000\\t ".strip().equals("") == 1
        isBlankEmpty()I        "".isBlank() == 1
        isBlankSpaces()I       "  \\t\\n\\u3000\\u2028".isBlank() == 1
        isBlankText()I         " a ".isBlank() == 0
        isBlankNbsp()I         "\\u00A0".isBlank() == 0
        isBlankSpacesOnly()I   "   ".isBlank() == 1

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
OUT = ROOT / "userprog" / "classes_strip.dex"

EXPECTED_SHA256 = "46a6f95ad9913359e62b3bb61a9f99c5aa7f8858491a8c56ec5eae89450f59e0"
EXPECTED_SIZE = 1748

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
FLOW = b"Lnyrqis/apk/StripFlow;"
SOURCE = b"StripFlow.java"

HI = b"hi"
PADDED = b"  hi  "
UNI_PADDED = "\u3000\u2003hi\u2028".encode("utf-8")
CTRL_PADDED = b"\t\n\r\x1chi\x0b\x0c"
NBSP_PADDED = "\u00a0 hi \u00a0".encode("utf-8")
FIG_PADDED = "\u2007x\u202f".encode("utf-8")
LEAD_RESULT = b"hi  "
TRAIL_RESULT = b"  hi"
ALL_WS = " \u3000\t ".encode("utf-8")
EMPTY = b""
BLANK_WS = "  \t\n\u3000\u2028".encode("utf-8")
TEXT_SP = b" a "
NBSP = "\u00a0".encode("utf-8")
SPACES_3 = b"   "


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
    flow_methods = [
        b"stripBasic",
        b"stripUnicode",
        b"stripControls",
        b"stripNbsp",
        b"stripFigureNbsp",
        b"stripLeadingCase",
        b"stripTrailingCase",
        b"stripAll",
        b"isBlankEmpty",
        b"isBlankSpaces",
        b"isBlankText",
        b"isBlankNbsp",
        b"isBlankSpacesOnly",
    ]
    strings = [
        OBJECT,
        STRING,
        FLOW,
        SOURCE,
        b"<init>",
        b"strip",
        b"stripLeading",
        b"stripTrailing",
        b"isBlank",
        b"equals",
        b"I",
        b"V",
        b"Z",
        b"L",
        b"ZL",
        HI,
        PADDED,
        UNI_PADDED,
        CTRL_PADDED,
        NBSP_PADDED,
        FIG_PADDED,
        LEAD_RESULT,
        TRAIL_RESULT,
        ALL_WS,
        EMPTY,
        BLANK_WS,
        TEXT_SP,
        NBSP,
        SPACES_3,
    ]
    strings += flow_methods
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            STRING,
            FLOW,
            b"I",
            b"V",
            b"Z",
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    init_void = (b"V", ())
    flow_int = (b"I", ())
    flow_bool = (b"Z", ())
    string_str = (STRING, ())
    equals_proto = (b"Z", (OBJECT,))

    protos = [
        init_void,
        flow_int,
        flow_bool,
        string_str,
        equals_proto,
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (STRING, b"strip", string_str),
        (STRING, b"stripLeading", string_str),
        (STRING, b"stripTrailing", string_str),
        (STRING, b"isBlank", flow_bool),
        (STRING, b"equals", equals_proto),
    ]
    method_defs += [(FLOW, name, flow_int) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    S_STRIP = (STRING, b"strip", string_str)
    S_STRIP_LEAD = (STRING, b"stripLeading", string_str)
    S_STRIP_TRAIL = (STRING, b"stripTrailing", string_str)
    S_IS_BLANK = (STRING, b"isBlank", flow_bool)
    S_EQUALS = (STRING, b"equals", equals_proto)

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def finish_equals(units, str_reg, expected):
        units += const_string(str_reg + 1, S[expected])
        units += invoke(0x6E, [str_reg, str_reg + 1], M[S_EQUALS])
        units += move_result(str_reg + 2) + ret(str_reg + 2)
        return units, str_reg + 3, 0, 2, ()

    def strip_case(text, method, expected):
        units = const_string(0, S[text])
        units += invoke(0x6E, [0], M[method])
        units += move_result_object(1)
        return finish_equals(units, 1, expected)

    def blank_case(text, expected):
        units = const_string(0, S[text])
        units += invoke(0x6E, [0], M[S_IS_BLANK])
        units += move_result(1) + ret(1)
        return units, 2, 0, 1, ()

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"stripBasic"): lambda: strip_case(PADDED, S_STRIP, HI),
        (FLOW, b"stripUnicode"): lambda: strip_case(UNI_PADDED, S_STRIP, HI),
        (FLOW, b"stripControls"): lambda: strip_case(CTRL_PADDED, S_STRIP, HI),
        (FLOW, b"stripNbsp"): lambda: strip_case(NBSP_PADDED, S_STRIP, NBSP_PADDED),
        (FLOW, b"stripFigureNbsp"): lambda: strip_case(FIG_PADDED, S_STRIP, FIG_PADDED),
        (FLOW, b"stripLeadingCase"): lambda: strip_case(PADDED, S_STRIP_LEAD, LEAD_RESULT),
        (FLOW, b"stripTrailingCase"): lambda: strip_case(PADDED, S_STRIP_TRAIL, TRAIL_RESULT),
        (FLOW, b"stripAll"): lambda: strip_case(ALL_WS, S_STRIP, EMPTY),
        (FLOW, b"isBlankEmpty"): lambda: blank_case(EMPTY, 1),
        (FLOW, b"isBlankSpaces"): lambda: blank_case(BLANK_WS, 1),
        (FLOW, b"isBlankText"): lambda: blank_case(TEXT_SP, 0),
        (FLOW, b"isBlankNbsp"): lambda: blank_case(NBSP, 0),
        (FLOW, b"isBlankSpacesOnly"): lambda: blank_case(SPACES_3, 1),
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
            f"FAIL: classes_strip.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
