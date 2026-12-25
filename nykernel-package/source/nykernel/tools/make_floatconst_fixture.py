#!/usr/bin/env python3
"""Build `userprog/classes_floatconst.dex`.

Proves the Float/Double/Integer/Long static constants and the Float/Double
decimal parsers:

    Lnyrqis/apk/FloatConstFlow;
        floatNaNField()I        Float.NaN bits -> 0x7FC00000
        floatPosInfField()I     Float.POSITIVE_INFINITY bits -> 0x7F800000
        floatMaxField()I        Float.MAX_VALUE bits -> 0x7F7FFFFF
        floatMinField()I        Float.MIN_VALUE bits -> 0x00000001
        floatMinNormalField()I  Float.MIN_NORMAL bits -> 0x00800000
        floatMaxExp()I          Float.MAX_EXPONENT -> 127
        floatMinExp()I          Float.MIN_EXPONENT -> -126
        doubleMaxField()J       Double.MAX_VALUE bits -> 0x7FEFFFFFFFFFFFFF
        doubleMinField()J       Double.MIN_VALUE bits -> 0x0000000000000001
        doubleMinNormalField()J Double.MIN_NORMAL bits -> 0x0010000000000000
        doubleNegInfField()J    Double.NEGATIVE_INFINITY bits -> 0xFFF0000000000000
        doubleNaNField()J       Double.NaN bits -> 0x7FF8000000000000
        intMaxField()I          Integer.MAX_VALUE -> 2147483647
        longMinField()J         Long.MIN_VALUE bits -> 0x8000000000000000
        parseFloatPlain()I      Float.parseFloat("2.5") -> 0x40200000
        parseFloatSuffix()I     Float.parseFloat("-1.5f") -> 0xBFC00000
        parseFloatTrim()I       Float.parseFloat(" 3.25 ") -> 0x40500000
        parseFloatNaN()I        Float.parseFloat("NaN") -> 0x7FC00000
        parseFloatNegInf()I     Float.parseFloat("-Infinity") -> 0xFF800000
        parseFloatBad()I        Float.parseFloat("abc") -> NumberFormatException
        parseDoublePlain()J     Double.parseDouble("123.5") -> 0x405EE00000000000
        parseDoubleExp()J       Double.parseDouble("1.0E-4") -> 0x3F1A36E2EB1C432D
        parseDoubleSuffix()J    Double.parseDouble("2.5d") -> 0x4004000000000000
        parseDoubleBad()I       Double.parseDouble("1.2.3") -> NumberFormatException
        boxedParseFloat()I      Float.valueOf("1.5").floatValue() bits -> 0x3FC00000
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_floatconst.dex"

EXPECTED_SHA256 = "a0b5fdc961dd2b70efd42f3ba116c5c2e6c0cf761082b17460b0295eb0eca41a"
EXPECTED_SIZE = 2972

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
FLOAT = b"Ljava/lang/Float;"
DOUBLE = b"Ljava/lang/Double;"
INTEGER = b"Ljava/lang/Integer;"
LONG = b"Ljava/lang/Long;"
FLOW = b"Lnyrqis/apk/FloatConstFlow;"
SOURCE = b"FloatConstFlow.java"


def uleb(value):
    return dexfix.uleb128(value)


def c32(reg, value):
    value &= 0xFFFFFFFF
    return [0x14 | (reg << 8), value & 0xFFFF, (value >> 16) & 0xFFFF]


def cwide(reg, value):
    units = [0x18 | (reg << 8)]
    bits = value & 0xFFFFFFFFFFFFFFFF
    for shift in (0, 16, 32, 48):
        units.append((bits >> shift) & 0xFFFF)
    return units


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def sget(reg, field_idx):
    return [0x60 | (reg << 8), field_idx & 0xFFFF]


def sget_wide(reg, field_idx):
    return [0x61 | (reg << 8), field_idx & 0xFFFF]


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_result_wide(reg):
    return [0x0B | (reg << 8)]


def move_result_object(reg):
    return [0x0C | (reg << 8)]


def ret(reg):
    return [0x0F | (reg << 8)]


def ret_wide(reg):
    return [0x11 | (reg << 8)]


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
        FLOAT,
        DOUBLE,
        INTEGER,
        LONG,
        FLOW,
        SOURCE,
        b"<init>",
        b"floatToRawIntBits",
        b"doubleToRawLongBits",
        b"parseFloat",
        b"parseDouble",
        b"valueOf",
        b"floatValue",
        b"floatNaNField",
        b"floatPosInfField",
        b"floatMaxField",
        b"floatMinField",
        b"floatMinNormalField",
        b"floatMaxExp",
        b"floatMinExp",
        b"doubleMaxField",
        b"doubleMinField",
        b"doubleMinNormalField",
        b"doubleNegInfField",
        b"doubleNaNField",
        b"intMaxField",
        b"longMinField",
        b"parseFloatPlain",
        b"parseFloatSuffix",
        b"parseFloatTrim",
        b"parseFloatNaN",
        b"parseFloatNegInf",
        b"parseFloatBad",
        b"parseDoublePlain",
        b"parseDoubleExp",
        b"parseDoubleSuffix",
        b"parseDoubleBad",
        b"boxedParseFloat",
        b"NaN",
        b"POSITIVE_INFINITY",
        b"NEGATIVE_INFINITY",
        b"MAX_VALUE",
        b"MIN_VALUE",
        b"MIN_NORMAL",
        b"MAX_EXPONENT",
        b"MIN_EXPONENT",
        b"2.5",
        b"-1.5f",
        b" 3.25 ",
        b"-Infinity",
        b"abc",
        b"123.5",
        b"1.0E-4",
        b"2.5d",
        b"1.2.3",
        b"1.5",
        b"F",
        b"D",
        b"I",
        b"J",
        b"V",
        b"L",
        b"IF",
        b"JD",
        b"FL",
        b"DL",
        b"LL",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            STRING,
            FLOAT,
            DOUBLE,
            INTEGER,
            LONG,
            FLOW,
            b"F",
            b"D",
            b"I",
            b"J",
            b"V",
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"V", ()),
        (b"I", ()),
        (b"J", ()),
        (b"F", ()),
        (b"I", (b"F",)),
        (b"J", (b"D",)),
        (b"F", (STRING,)),
        (b"D", (STRING,)),
        (FLOAT, (STRING,)),
    ]
    protos = sorted(set(protos), key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (FLOAT, b"floatToRawIntBits", (b"I", (b"F",))),
        (FLOAT, b"parseFloat", (b"F", (STRING,))),
        (FLOAT, b"valueOf", (FLOAT, (STRING,))),
        (FLOAT, b"floatValue", (b"F", ())),
        (DOUBLE, b"doubleToRawLongBits", (b"J", (b"D",))),
        (DOUBLE, b"parseDouble", (b"D", (STRING,))),
    ]
    flow_methods = [
        (b"floatNaNField", b"I"),
        (b"floatPosInfField", b"I"),
        (b"floatMaxField", b"I"),
        (b"floatMinField", b"I"),
        (b"floatMinNormalField", b"I"),
        (b"floatMaxExp", b"I"),
        (b"floatMinExp", b"I"),
        (b"doubleMaxField", b"J"),
        (b"doubleMinField", b"J"),
        (b"doubleMinNormalField", b"J"),
        (b"doubleNegInfField", b"J"),
        (b"doubleNaNField", b"J"),
        (b"intMaxField", b"I"),
        (b"longMinField", b"J"),
        (b"parseFloatPlain", b"I"),
        (b"parseFloatSuffix", b"I"),
        (b"parseFloatTrim", b"I"),
        (b"parseFloatNaN", b"I"),
        (b"parseFloatNegInf", b"I"),
        (b"parseFloatBad", b"I"),
        (b"parseDoublePlain", b"J"),
        (b"parseDoubleExp", b"J"),
        (b"parseDoubleSuffix", b"J"),
        (b"parseDoubleBad", b"I"),
        (b"boxedParseFloat", b"I"),
    ]
    for name, return_desc in flow_methods:
        method_defs.append((FLOW, name, (return_desc, ())))
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    field_defs = [
        (FLOAT, b"NaN", b"F"),
        (FLOAT, b"POSITIVE_INFINITY", b"F"),
        (FLOAT, b"MAX_VALUE", b"F"),
        (FLOAT, b"MIN_VALUE", b"F"),
        (FLOAT, b"MIN_NORMAL", b"F"),
        (FLOAT, b"MAX_EXPONENT", b"I"),
        (FLOAT, b"MIN_EXPONENT", b"I"),
        (DOUBLE, b"MAX_VALUE", b"D"),
        (DOUBLE, b"MIN_VALUE", b"D"),
        (DOUBLE, b"MIN_NORMAL", b"D"),
        (DOUBLE, b"NEGATIVE_INFINITY", b"D"),
        (DOUBLE, b"NaN", b"D"),
        (INTEGER, b"MAX_VALUE", b"I"),
        (LONG, b"MIN_VALUE", b"J"),
    ]
    field_defs.sort(key=lambda f: (T[f[0]], S[f[1]], T[f[2]]))
    F = {(cls, name): i for i, (cls, name, _type) in enumerate(field_defs)}

    def init_builder():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", (b"V", ()))]) + return_void(),
            1,
            1,
            1,
        )

    def float_field(name):
        units = sget(0, F[(FLOAT, name)])
        units += invoke(0x71, [0], M[(FLOAT, b"floatToRawIntBits", (b"I", (b"F",)))])
        units += move_result(1) + ret(1)
        return units, 2, 0, 1

    def int_field(cls, name):
        units = sget(0, F[(cls, name)])
        units += ret(0)
        return units, 1, 0, 0

    def double_field(name):
        units = sget_wide(0, F[(DOUBLE, name)])
        units += invoke(
            0x71,
            [0, 1],
            M[(DOUBLE, b"doubleToRawLongBits", (b"J", (b"D",)))],
        )
        units += move_result_wide(2) + ret_wide(2)
        return units, 4, 0, 2

    def long_field(cls, name):
        units = sget_wide(0, F[(cls, name)])
        units += ret_wide(0)
        return units, 2, 0, 0

    def parse_float(text):
        units = const_string(0, S[text])
        units += invoke(0x71, [0], M[(FLOAT, b"parseFloat", (b"F", (STRING,)))])
        units += move_result(1)
        units += invoke(0x71, [1], M[(FLOAT, b"floatToRawIntBits", (b"I", (b"F",)))])
        units += move_result(2) + ret(2)
        return units, 3, 0, 1

    def parse_float_bad(text):
        units = const_string(0, S[text])
        units += invoke(0x71, [0], M[(FLOAT, b"parseFloat", (b"F", (STRING,)))])
        units += move_result(1) + ret(1)
        return units, 2, 0, 1

    def parse_double(text):
        units = const_string(0, S[text])
        units += invoke(0x71, [0], M[(DOUBLE, b"parseDouble", (b"D", (STRING,)))])
        units += move_result_wide(1)
        units += invoke(
            0x71,
            [1, 2],
            M[(DOUBLE, b"doubleToRawLongBits", (b"J", (b"D",)))],
        )
        units += move_result_wide(3) + ret_wide(3)
        return units, 5, 0, 2

    def parse_double_bad(text):
        units = const_string(0, S[text])
        units += invoke(0x71, [0], M[(DOUBLE, b"parseDouble", (b"D", (STRING,)))])
        units += move_result(1) + ret(1)
        return units, 2, 0, 1

    def boxed_parse_float():
        units = const_string(0, S[b"1.5"])
        units += invoke(0x71, [0], M[(FLOAT, b"valueOf", (FLOAT, (STRING,)))])
        units += move_result_object(1)
        units += invoke(0x6E, [1], M[(FLOAT, b"floatValue", (b"F", ()))])
        units += move_result(2)
        units += invoke(0x71, [2], M[(FLOAT, b"floatToRawIntBits", (b"I", (b"F",)))])
        units += move_result(3) + ret(3)
        return units, 4, 0, 1

    builders = {
        (FLOW, b"<init>"): init_builder,
        (FLOW, b"floatNaNField"): lambda: float_field(b"NaN"),
        (FLOW, b"floatPosInfField"): lambda: float_field(b"POSITIVE_INFINITY"),
        (FLOW, b"floatMaxField"): lambda: float_field(b"MAX_VALUE"),
        (FLOW, b"floatMinField"): lambda: float_field(b"MIN_VALUE"),
        (FLOW, b"floatMinNormalField"): lambda: float_field(b"MIN_NORMAL"),
        (FLOW, b"floatMaxExp"): lambda: int_field(FLOAT, b"MAX_EXPONENT"),
        (FLOW, b"floatMinExp"): lambda: int_field(FLOAT, b"MIN_EXPONENT"),
        (FLOW, b"doubleMaxField"): lambda: double_field(b"MAX_VALUE"),
        (FLOW, b"doubleMinField"): lambda: double_field(b"MIN_VALUE"),
        (FLOW, b"doubleMinNormalField"): lambda: double_field(b"MIN_NORMAL"),
        (FLOW, b"doubleNegInfField"): lambda: double_field(b"NEGATIVE_INFINITY"),
        (FLOW, b"doubleNaNField"): lambda: double_field(b"NaN"),
        (FLOW, b"intMaxField"): lambda: int_field(INTEGER, b"MAX_VALUE"),
        (FLOW, b"longMinField"): lambda: long_field(LONG, b"MIN_VALUE"),
        (FLOW, b"parseFloatPlain"): lambda: parse_float(b"2.5"),
        (FLOW, b"parseFloatSuffix"): lambda: parse_float(b"-1.5f"),
        (FLOW, b"parseFloatTrim"): lambda: parse_float(b" 3.25 "),
        (FLOW, b"parseFloatNaN"): lambda: parse_float(b"NaN"),
        (FLOW, b"parseFloatNegInf"): lambda: parse_float(b"-Infinity"),
        (FLOW, b"parseFloatBad"): lambda: parse_float_bad(b"abc"),
        (FLOW, b"parseDoublePlain"): lambda: parse_double(b"123.5"),
        (FLOW, b"parseDoubleExp"): lambda: parse_double(b"1.0E-4"),
        (FLOW, b"parseDoubleSuffix"): lambda: parse_double(b"2.5d"),
        (FLOW, b"parseDoubleBad"): lambda: parse_double_bad(b"1.2.3"),
        (FLOW, b"boxedParseFloat"): boxed_parse_float,
    }

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    field_ids_off = proto_ids_off + 12 * len(protos)
    method_ids_off = field_ids_off + 8 * len(field_defs)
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
        (0x0004, len(field_defs), field_ids_off),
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
    struct.pack_into("<I", header, 80, len(field_defs))
    struct.pack_into("<I", header, 84, field_ids_off)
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
            if desc.startswith(b"["):
                return desc[0:1]
            return b"L"

        shorty = shorty_char(return_desc) + b"".join(shorty_char(p) for p in params)
        parameters_off = type_list_offsets.get((return_desc, params), 0)
        protos_blob += struct.pack("<III", S[shorty], T[return_desc], parameters_off)
    field_ids = b"".join(
        struct.pack("<HHI", T[cls], T[type_desc], S[name])
        for cls, name, type_desc in field_defs
    )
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
    body += (
        header
        + string_ids
        + type_ids
        + protos_blob
        + field_ids
        + methods_blob
        + class_defs_blob
    )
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
            f"FAIL: classes_floatconst.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
