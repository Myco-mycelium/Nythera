#!/usr/bin/env python3
"""Build `userprog/classes_strfind.dex`.

Proves String substring search with a String needle and fromIndex overloads:

    Lnyrqis/apk/StrFindFlow;
        indexString()I     "hello world".indexOf("o w") -> 4
        indexMissing()I    "hello".indexOf("xyz") -> -1
        indexFrom()I       "banana".indexOf("an", 2) -> 3
        indexFromNeg()I    "banana".indexOf("an", -5) -> 1
        indexEmptyEnd()I   "abc".indexOf("", 10) -> 3
        lastString()I      "banana".lastIndexOf("an") -> 3
        lastFrom()I        "banana".lastIndexOf("an", 2) -> 1
        lastMissing()I     "hello".lastIndexOf("xyz") -> -1
        lastEmpty()I       "abc".lastIndexOf("", 1) -> 1
        indexUnicode()I    "A\u00e9B".indexOf("\u00e9B") -> 1
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_strfind.dex"

EXPECTED_SHA256 = "0cf4b57e9ea8862be8945df1c0863cdad0f6e8f75d0776a95ea227bd779d42e9"
EXPECTED_SIZE = 1384

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
FLOW = b"Lnyrqis/apk/StrFindFlow;"
SOURCE = b"StrFindFlow.java"


def uleb(value):
    return dexfix.uleb128(value)


def c16(reg, value):
    return [0x13 | (reg << 8), value & 0xFFFF]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def move_result(reg):
    return [0x0A | (reg << 8)]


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


def code_item(units, regs, ins, outs):
    insns_size = len(units)
    item = bytearray(struct.pack("<HHHHII", regs, ins, outs, 0, 0, insns_size))
    for unit in units:
        item += struct.pack("<H", unit)
    return bytes(item)


def build_dex() -> bytes:
    text_ae_b = b"A\xc3\xa9B"
    needle_ae = b"\xc3\xa9B"
    strings = [
        OBJECT,
        STRING,
        FLOW,
        SOURCE,
        b"<init>",
        b"indexOf",
        b"lastIndexOf",
        b"indexString",
        b"indexMissing",
        b"indexFrom",
        b"indexFromNeg",
        b"indexEmptyEnd",
        b"lastString",
        b"lastFrom",
        b"lastMissing",
        b"lastEmpty",
        b"indexUnicode",
        b"IL",
        b"ILI",
        b"I",
        b"V",
        b"hello world",
        b"o w",
        b"hello",
        b"xyz",
        b"banana",
        b"an",
        b"abc",
        b"",
        text_ae_b,
        needle_ae,
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, STRING, FLOW, b"I", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"I", (STRING,)),
        (b"I", (STRING, b"I")),
        (b"I", ()),
        (b"V", ()),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    flow_methods = [
        b"indexString",
        b"indexMissing",
        b"indexFrom",
        b"indexFromNeg",
        b"indexEmptyEnd",
        b"lastString",
        b"lastFrom",
        b"lastMissing",
        b"lastEmpty",
        b"indexUnicode",
    ]
    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (FLOW, b"<init>", (b"V", ())),
        (STRING, b"indexOf", (b"I", (STRING,))),
        (STRING, b"indexOf", (b"I", (STRING, b"I"))),
        (STRING, b"lastIndexOf", (b"I", (STRING,))),
        (STRING, b"lastIndexOf", (b"I", (STRING, b"I"))),
    ]
    method_defs += [(FLOW, name, (b"I", ())) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    IDX_S = (STRING, b"indexOf", (b"I", (STRING,)))
    IDX_SI = (STRING, b"indexOf", (b"I", (STRING, b"I")))
    LAST_S = (STRING, b"lastIndexOf", (b"I", (STRING,)))
    LAST_SI = (STRING, b"lastIndexOf", (b"I", (STRING, b"I")))

    def init_builder():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", (b"V", ()))]) + return_void(),
            1,
            1,
            1,
        )

    def units_two_strings(method, text, needle):
        units = const_string(0, S[text])
        units += const_string(1, S[needle])
        units += invoke(0x6E, [0, 1], M[method])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2

    def units_with_from(method, text, needle, from_index):
        units = const_string(0, S[text])
        units += const_string(1, S[needle])
        units += c16(2, from_index)
        units += invoke(0x6E, [0, 1, 2], M[method])
        units += move_result(3) + ret(3)
        return units, 4, 0, 3

    builders = {
        (FLOW, b"<init>"): init_builder,
        (FLOW, b"indexString"): lambda: units_two_strings(
            IDX_S, b"hello world", b"o w"
        ),
        (FLOW, b"indexMissing"): lambda: units_two_strings(IDX_S, b"hello", b"xyz"),
        (FLOW, b"indexFrom"): lambda: units_with_from(IDX_SI, b"banana", b"an", 2),
        (FLOW, b"indexFromNeg"): lambda: units_with_from(IDX_SI, b"banana", b"an", -5),
        (FLOW, b"indexEmptyEnd"): lambda: units_with_from(IDX_SI, b"abc", b"", 10),
        (FLOW, b"lastString"): lambda: units_two_strings(LAST_S, b"banana", b"an"),
        (FLOW, b"lastFrom"): lambda: units_with_from(LAST_SI, b"banana", b"an", 2),
        (FLOW, b"lastMissing"): lambda: units_two_strings(LAST_S, b"hello", b"xyz"),
        (FLOW, b"lastEmpty"): lambda: units_with_from(LAST_SI, b"abc", b"", 1),
        (FLOW, b"indexUnicode"): lambda: units_two_strings(
            IDX_S, text_ae_b, needle_ae
        ),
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
        units, regs, ins, outs = builders[(cls, name)]()
        item = code_item(units, regs, ins, outs)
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
            if desc.startswith(b"L"):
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
            f"FAIL: classes_strfind.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
