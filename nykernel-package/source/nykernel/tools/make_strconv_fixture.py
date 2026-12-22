#!/usr/bin/env python3
"""Build `userprog/classes_strconv.dex`.

Proves String value conversion, trim, and literal replace over real MUTF-8
text:

    Lnyrqis/apk/StrConvFlow;
        valueOfInt()I       String.valueOf(42).equals("42") -> 1
        valueOfLong()I      String.valueOf(1234567890123L).equals("1234567890123") -> 1
        valueOfChar()I      String.valueOf('Z').equals("Z") -> 1
        valueOfBoolTrue()I  String.valueOf(true).equals("true") -> 1
        valueOfBoolFalse()I String.valueOf(false).equals("false") -> 1
        valueOfString()I    String.valueOf((Object)"keep").equals("keep") -> 1
        valueOfNull()I      String.valueOf((Object)null).equals("null") -> 1
        trimTest()I         "  hi \t".trim().equals("hi") -> 1
        trimEmpty()I        "   ".trim().isEmpty() -> 1
        replaceChar()I      "banana".replace('a','o').equals("bonono") -> 1
        replaceString()I    "a-b-c".replace("-","::").equals("a::b::c") -> 1
        replaceEmpty()I     "ab".replace("","-").equals("-a-b-") -> 1
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_strconv.dex"

EXPECTED_SHA256 = "a5ea3bdd47af8668e4f8f4485407b8b664cff0bbf5b3cdb1ec9ca69938f4503a"
EXPECTED_SIZE = 2032

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
CHARSEQ = b"Ljava/lang/CharSequence;"
FLOW = b"Lnyrqis/apk/StrConvFlow;"
SOURCE = b"StrConvFlow.java"


def uleb(value):
    return dexfix.uleb128(value)


def c4(reg, value):
    return [0x12 | (reg << 8) | ((value & 0xF) << 12)]


def c16(reg, value):
    return [0x13 | (reg << 8), value & 0xFFFF]


def cwide(reg, value):
    units = [0x18 | (reg << 8)]
    bits = value & 0xFFFFFFFFFFFFFFFF
    for shift in (0, 16, 32, 48):
        units.append((bits >> shift) & 0xFFFF)
    return units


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


def code_item(units, regs, ins, outs):
    insns_size = len(units)
    item = bytearray(struct.pack("<HHHHII", regs, ins, outs, 0, 0, insns_size))
    for unit in units:
        item += struct.pack("<H", unit)
    return bytes(item)


def build_dex() -> bytes:
    strings = [
        OBJECT,
        STRING,
        CHARSEQ,
        FLOW,
        SOURCE,
        b"<init>",
        b"valueOf",
        b"trim",
        b"isEmpty",
        b"equals",
        b"replace",
        b"valueOfInt",
        b"valueOfLong",
        b"valueOfChar",
        b"valueOfBoolTrue",
        b"valueOfBoolFalse",
        b"valueOfString",
        b"valueOfNull",
        b"trimTest",
        b"trimEmpty",
        b"replaceChar",
        b"replaceString",
        b"replaceEmpty",
        b"LI",
        b"LJ",
        b"LC",
        b"LZ",
        b"L",
        b"LL",
        b"LLL",
        b"LCC",
        b"ZL",
        b"I",
        b"Z",
        b"J",
        b"C",
        b"V",
        b"42",
        b"1234567890123",
        b"true",
        b"false",
        b"keep",
        b"null",
        b"  hi \t",
        b"hi",
        b"   ",
        b"banana",
        b"bonono",
        b"a-b-c",
        b"-",
        b"::",
        b"a::b::c",
        b"ab",
        b"",
        b"-a-b-",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, STRING, CHARSEQ, FLOW, b"I", b"J", b"C", b"Z", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    CHARSEQ2 = (CHARSEQ, CHARSEQ)
    protos = [
        (STRING, (b"I",)),
        (STRING, (b"J",)),
        (STRING, (b"C",)),
        (STRING, (b"Z",)),
        (STRING, (OBJECT,)),
        (STRING, ()),
        (b"Z", (OBJECT,)),
        (b"I", ()),
        (b"V", ()),
        (STRING, (b"C", b"C")),
        (STRING, CHARSEQ2),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    flow_methods = [
        b"valueOfInt",
        b"valueOfLong",
        b"valueOfChar",
        b"valueOfBoolTrue",
        b"valueOfBoolFalse",
        b"valueOfString",
        b"valueOfNull",
        b"trimTest",
        b"trimEmpty",
        b"replaceChar",
        b"replaceString",
        b"replaceEmpty",
    ]
    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (FLOW, b"<init>", (b"V", ())),
    ]
    method_defs += [(FLOW, name, (b"I", ())) for name in flow_methods]
    method_defs += [
        (STRING, b"valueOf", (STRING, (b"I",))),
        (STRING, b"valueOf", (STRING, (b"J",))),
        (STRING, b"valueOf", (STRING, (b"C",))),
        (STRING, b"valueOf", (STRING, (b"Z",))),
        (STRING, b"valueOf", (STRING, (OBJECT,))),
        (STRING, b"trim", (STRING, ())),
        (STRING, b"isEmpty", (b"I", ())),
        (STRING, b"equals", (b"Z", (OBJECT,))),
        (STRING, b"replace", (STRING, (b"C", b"C"))),
        (STRING, b"replace", (STRING, CHARSEQ2)),
    ]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    def init_builder():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", (b"V", ()))]) + return_void(),
            1,
            1,
            1,
        )

    VOF_I = (STRING, b"valueOf", (STRING, (b"I",)))
    VOF_J = (STRING, b"valueOf", (STRING, (b"J",)))
    VOF_C = (STRING, b"valueOf", (STRING, (b"C",)))
    VOF_Z = (STRING, b"valueOf", (STRING, (b"Z",)))
    VOF_O = (STRING, b"valueOf", (STRING, (OBJECT,)))
    EQUALS = (STRING, b"equals", (b"Z", (OBJECT,)))
    TRIM = (STRING, b"trim", (STRING, ()))
    ISEMPTY = (STRING, b"isEmpty", (b"I", ()))
    REPL_C = (STRING, b"replace", (STRING, (b"C", b"C")))
    REPL_S = (STRING, b"replace", (STRING, CHARSEQ2))

    def units_value_of_int():
        units = c16(0, 42)
        units += invoke(0x71, [0], M[VOF_I])
        units += move_result_object(1)
        units += const_string(2, S[b"42"])
        units += invoke(0x6E, [1, 2], M[EQUALS])
        units += move_result(3) + ret(3)
        return units, 4, 0, 2

    def units_value_of_long():
        units = cwide(0, 1234567890123)
        units += invoke(0x71, [0, 1], M[VOF_J])
        units += move_result_object(2)
        units += const_string(3, S[b"1234567890123"])
        units += invoke(0x6E, [2, 3], M[EQUALS])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2

    def units_value_of_char():
        units = c16(0, 90)
        units += invoke(0x71, [0], M[VOF_C])
        units += move_result_object(1)
        units += const_string(2, S[b"Z"])
        units += invoke(0x6E, [1, 2], M[EQUALS])
        units += move_result(3) + ret(3)
        return units, 4, 0, 2

    def units_value_of_bool(value, expected):
        units = c4(0, value)
        units += invoke(0x71, [0], M[VOF_Z])
        units += move_result_object(1)
        units += const_string(2, S[expected])
        units += invoke(0x6E, [1, 2], M[EQUALS])
        units += move_result(3) + ret(3)
        return units, 4, 0, 2

    def units_value_of_object(text_idx):
        units = const_string(0, S[text_idx]) if text_idx is not None else c4(0, 0)
        units += invoke(0x71, [0], M[VOF_O])
        units += move_result_object(1)
        units += const_string(2, S[b"keep" if text_idx == b"keep" else b"null"])
        units += invoke(0x6E, [1, 2], M[EQUALS])
        units += move_result(3) + ret(3)
        return units, 4, 0, 2

    def units_trim(text, expected):
        units = const_string(0, S[text])
        units += invoke(0x6E, [0], M[TRIM])
        units += move_result_object(1)
        units += const_string(2, S[expected])
        units += invoke(0x6E, [1, 2], M[EQUALS])
        units += move_result(3) + ret(3)
        return units, 4, 0, 2

    def units_trim_empty():
        units = const_string(0, S[b"   "])
        units += invoke(0x6E, [0], M[TRIM])
        units += move_result_object(1)
        units += invoke(0x6E, [1], M[ISEMPTY])
        units += move_result(2) + ret(2)
        return units, 3, 0, 1

    def units_replace_char():
        units = const_string(0, S[b"banana"])
        units += c16(1, 97)
        units += c16(2, 111)
        units += invoke(0x6E, [0, 1, 2], M[REPL_C])
        units += move_result_object(3)
        units += const_string(4, S[b"bonono"])
        units += invoke(0x6E, [3, 4], M[EQUALS])
        units += move_result(5) + ret(5)
        return units, 6, 0, 3

    def units_replace_string(text, old, new, expected):
        units = const_string(0, S[text])
        units += const_string(1, S[old])
        units += const_string(2, S[new])
        units += invoke(0x6E, [0, 1, 2], M[REPL_S])
        units += move_result_object(3)
        units += const_string(4, S[expected])
        units += invoke(0x6E, [3, 4], M[EQUALS])
        units += move_result(5) + ret(5)
        return units, 6, 0, 3

    builders = {
        (FLOW, b"<init>"): init_builder,
        (FLOW, b"valueOfInt"): units_value_of_int,
        (FLOW, b"valueOfLong"): units_value_of_long,
        (FLOW, b"valueOfChar"): units_value_of_char,
        (FLOW, b"valueOfBoolTrue"): lambda: units_value_of_bool(1, b"true"),
        (FLOW, b"valueOfBoolFalse"): lambda: units_value_of_bool(0, b"false"),
        (FLOW, b"valueOfString"): lambda: units_value_of_object(b"keep"),
        (FLOW, b"valueOfNull"): lambda: units_value_of_object(None),
        (FLOW, b"trimTest"): lambda: units_trim(b"  hi \t", b"hi"),
        (FLOW, b"trimEmpty"): units_trim_empty,
        (FLOW, b"replaceChar"): units_replace_char,
        (FLOW, b"replaceString"): lambda: units_replace_string(
            b"a-b-c", b"-", b"::", b"a::b::c"
        ),
        (FLOW, b"replaceEmpty"): lambda: units_replace_string(
            b"ab", b"", b"-", b"-a-b-"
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
            f"FAIL: classes_strconv.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
