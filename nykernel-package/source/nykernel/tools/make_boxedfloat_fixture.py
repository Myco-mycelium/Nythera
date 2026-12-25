#!/usr/bin/env python3
"""Build `userprog/classes_boxedfloat.dex`.

Proves the boxed java.lang.Float and Double wrappers and their Java text
formatter:

    Lnyrqis/apk/BoxedFloatFlow;
        floatRoundTrip()I      Float.valueOf(1.5f).floatValue() raw bits -> 0x3FC00000
        floatText()I           Float.valueOf(1.5f).toString().equals("1.5") -> 1
        floatTextZero()I       Float.toString(0.0f).equals("0.0") -> 1
        floatTextNegZero()I    Float.toString(-0.0f).equals("-0.0") -> 1
        floatTextSci()I        Float.toString(1.0E7f).equals("1.0E7") -> 1
        doubleTextPlain()I     Double.toString(123.5).equals("123.5") -> 1
        doubleTextSmall()I     Double.toString(0.0001).equals("1.0E-4") -> 1
        doubleTextNaN()I       Double.toString(NaN).equals("NaN") -> 1
        doubleTextInf()I       Double.toString(+Inf).equals("Infinity") -> 1
        floatCtorNumber()I     new Float(2.5f) cast to Number, raw bits -> 0x40200000
        floatNanEquals()I      NaN payload box equals canonical NaN box -> 1
        floatZeroNotEquals()I  Float.valueOf(0.0f).equals(Float.valueOf(-0.0f)) -> 0
        floatHash()I           Float.valueOf(1.5f).hashCode() -> 0x3FC00000
        floatCompare()I        Float.valueOf(1.0f).compareTo(2.0f box) -> -1
        floatIntValue()I       Float.valueOf(-2.9f).intValue() -> -2
        doubleRoundTrip()J     Double.valueOf(2.5).doubleValue() raw bits -> 0x4004000000000000
        doubleHash()I          Double.valueOf(2.5).hashCode() -> 0x40040000
        doubleIntValue()I      Double.valueOf(123.9).intValue() -> 123
        doubleCtor()J          new Double(2.5).doubleValue() raw bits -> 0x4004000000000000
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_boxedfloat.dex"

EXPECTED_SHA256 = "2a93befd9858b46fd784729064cd69dc4f40a5bf1712d4639ef5dd487c020351"
EXPECTED_SIZE = 2888

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
NUMBER = b"Ljava/lang/Number;"
FLOAT = b"Ljava/lang/Float;"
DOUBLE = b"Ljava/lang/Double;"
FLOW = b"Lnyrqis/apk/BoxedFloatFlow;"
SOURCE = b"BoxedFloatFlow.java"

VOID_PROTO = (b"V", ())
INT_PROTO = (b"I", ())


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


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def check_cast(reg, type_idx):
    return [0x1F | (reg << 8), type_idx & 0xFFFF]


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
        NUMBER,
        FLOAT,
        DOUBLE,
        FLOW,
        SOURCE,
        b"<init>",
        b"valueOf",
        b"floatValue",
        b"doubleValue",
        b"intValue",
        b"hashCode",
        b"equals",
        b"compareTo",
        b"toString",
        b"floatToRawIntBits",
        b"doubleToRawLongBits",
        b"floatRoundTrip",
        b"floatText",
        b"floatTextZero",
        b"floatTextNegZero",
        b"floatTextSci",
        b"doubleTextPlain",
        b"doubleTextSmall",
        b"doubleTextNaN",
        b"doubleTextInf",
        b"floatCtorNumber",
        b"floatNanEquals",
        b"floatZeroNotEquals",
        b"floatHash",
        b"floatCompare",
        b"floatIntValue",
        b"doubleRoundTrip",
        b"doubleHash",
        b"doubleIntValue",
        b"doubleCtor",
        b"1.5",
        b"0.0",
        b"-0.0",
        b"1.0E7",
        b"123.5",
        b"1.0E-4",
        b"NaN",
        b"Infinity",
        b"F",
        b"D",
        b"I",
        b"J",
        b"Z",
        b"V",
        b"L",
        b"LF",
        b"LD",
        b"VF",
        b"VD",
        b"ZL",
        b"IF",
        b"JD",
        b"IL",
        b"ID",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, STRING, NUMBER, FLOAT, DOUBLE, FLOW, b"F", b"D", b"I", b"J", b"Z", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"V", ()),
        (b"I", ()),
        (b"J", ()),
        (b"F", ()),
        (b"D", ()),
        (STRING, ()),
        (b"V", (b"F",)),
        (b"V", (b"D",)),
        (FLOAT, (b"F",)),
        (DOUBLE, (b"D",)),
        (b"I", (b"F",)),
        (b"J", (b"D",)),
        (b"I", (b"D",)),
        (b"I", (FLOAT,)),
        (b"I", (DOUBLE,)),
        (STRING, (b"F",)),
        (STRING, (b"D",)),
        (b"Z", (OBJECT,)),
    ]
    protos = sorted(set(protos), key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (FLOAT, b"<init>", (b"V", (b"F",))),
        (FLOAT, b"valueOf", (FLOAT, (b"F",))),
        (FLOAT, b"floatValue", (b"F", ())),
        (FLOAT, b"intValue", (b"I", ())),
        (FLOAT, b"hashCode", (b"I", ())),
        (FLOAT, b"equals", (b"Z", (OBJECT,))),
        (FLOAT, b"compareTo", (b"I", (FLOAT,))),
        (FLOAT, b"toString", (STRING, ())),
        (FLOAT, b"toString", (STRING, (b"F",))),
        (FLOAT, b"floatToRawIntBits", (b"I", (b"F",))),
        (DOUBLE, b"<init>", (b"V", (b"D",))),
        (DOUBLE, b"valueOf", (DOUBLE, (b"D",))),
        (DOUBLE, b"doubleValue", (b"D", ())),
        (DOUBLE, b"intValue", (b"I", ())),
        (DOUBLE, b"hashCode", (b"I", ())),
        (DOUBLE, b"equals", (b"Z", (OBJECT,))),
        (DOUBLE, b"compareTo", (b"I", (DOUBLE,))),
        (DOUBLE, b"toString", (STRING, (b"D",))),
        (DOUBLE, b"doubleToRawLongBits", (b"J", (b"D",))),
        (STRING, b"equals", (b"Z", (OBJECT,))),
    ]
    flow_methods = [
        b"floatRoundTrip",
        b"floatText",
        b"floatTextZero",
        b"floatTextNegZero",
        b"floatTextSci",
        b"doubleTextPlain",
        b"doubleTextSmall",
        b"doubleTextNaN",
        b"doubleTextInf",
        b"floatCtorNumber",
        b"floatNanEquals",
        b"floatZeroNotEquals",
        b"floatHash",
        b"floatCompare",
        b"floatIntValue",
        b"doubleRoundTrip",
        b"doubleHash",
        b"doubleIntValue",
        b"doubleCtor",
    ]
    for name in flow_methods:
        proto = (b"J", ()) if name in (b"doubleRoundTrip", b"doubleCtor") else (b"I", ())
        method_defs.append((FLOW, name, proto))
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    def init_builder():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", (b"V", ()))]) + return_void(),
            1,
            1,
            1,
        )

    def box_float(bits, box_reg, temp_reg):
        units = c32(temp_reg, bits)
        units += invoke(0x71, [temp_reg], M[(FLOAT, b"valueOf", (FLOAT, (b"F",)))])
        units += move_result_object(box_reg)
        return units

    def box_double(bits, box_reg, temp_reg):
        units = cwide(temp_reg, bits)
        units += invoke(
            0x71,
            [temp_reg, temp_reg + 1],
            M[(DOUBLE, b"valueOf", (DOUBLE, (b"D",)))],
        )
        units += move_result_object(box_reg)
        return units

    def float_round_trip():
        units = box_float(0x3FC00000, 1, 0)
        units += invoke(0x6E, [1], M[(FLOAT, b"floatValue", (b"F", ()))])
        units += move_result(2)
        units += invoke(0x71, [2], M[(FLOAT, b"floatToRawIntBits", (b"I", (b"F",)))])
        units += move_result(3) + ret(3)
        return units, 4, 0, 3

    def float_to_string_equals(bits, expected):
        units = box_float(bits, 1, 0)
        units += invoke(0x6E, [1], M[(FLOAT, b"toString", (STRING, ()))])
        units += move_result_object(2)
        units += const_string(3, S[expected])
        units += invoke(0x6E, [2, 3], M[(STRING, b"equals", (b"Z", (OBJECT,)))])
        units += move_result(4) + ret(4)
        return units, 5, 0, 4

    def float_static_text_equals(bits, expected):
        units = c32(0, bits)
        units += invoke(0x71, [0], M[(FLOAT, b"toString", (STRING, (b"F",)))])
        units += move_result_object(1)
        units += const_string(2, S[expected])
        units += invoke(0x6E, [1, 2], M[(STRING, b"equals", (b"Z", (OBJECT,)))])
        units += move_result(3) + ret(3)
        return units, 4, 0, 3

    def double_static_text_equals(bits, expected):
        units = cwide(0, bits)
        units += invoke(0x71, [0, 1], M[(DOUBLE, b"toString", (STRING, (b"D",)))])
        units += move_result_object(2)
        units += const_string(3, S[expected])
        units += invoke(0x6E, [2, 3], M[(STRING, b"equals", (b"Z", (OBJECT,)))])
        units += move_result(4) + ret(4)
        return units, 5, 0, 4

    def float_ctor_number():
        units = new_instance(0, T[FLOAT])
        units += c32(1, 0x40200000)
        units += invoke(0x70, [0, 1], M[(FLOAT, b"<init>", (b"V", (b"F",)))])
        units += check_cast(0, T[NUMBER])
        units += invoke(0x6E, [0], M[(FLOAT, b"floatValue", (b"F", ()))])
        units += move_result(1)
        units += invoke(0x71, [1], M[(FLOAT, b"floatToRawIntBits", (b"I", (b"F",)))])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2

    def float_equals_bits(left_bits, right_bits):
        units = box_float(left_bits, 1, 0)
        units += box_float(right_bits, 3, 2)
        units += invoke(0x6E, [1, 3], M[(FLOAT, b"equals", (b"Z", (OBJECT,)))])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2

    def float_unary(method, bits, proto, wide_result=False):
        units = box_float(bits, 1, 0)
        units += invoke(0x6E, [1], M[(FLOAT, method, proto)])
        units += move_result(2) + ret(2)
        return units, 3, 0, 1

    def float_compare():
        units = box_float(0x3F800000, 1, 0)
        units += box_float(0x40000000, 3, 2)
        units += invoke(0x6E, [1, 3], M[(FLOAT, b"compareTo", (b"I", (FLOAT,)))])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2

    def double_round_trip():
        units = box_double(0x4004000000000000, 2, 0)
        units += invoke(0x6E, [2], M[(DOUBLE, b"doubleValue", (b"D", ()))])
        units += move_result_wide(4)
        units += invoke(0x71, [4, 5], M[(DOUBLE, b"doubleToRawLongBits", (b"J", (b"D",)))])
        units += move_result_wide(6) + ret_wide(6)
        return units, 8, 0, 2

    def double_unary(method, bits, proto):
        units = box_double(bits, 2, 0)
        units += invoke(0x6E, [2], M[(DOUBLE, method, proto)])
        units += move_result(3) + ret(3)
        return units, 4, 0, 2

    def double_ctor():
        units = new_instance(0, T[DOUBLE])
        units += cwide(1, 0x4004000000000000)
        units += invoke(0x70, [0, 1, 2], M[(DOUBLE, b"<init>", (b"V", (b"D",)))])
        units += invoke(0x6E, [0], M[(DOUBLE, b"doubleValue", (b"D", ()))])
        units += move_result_wide(1)
        units += invoke(0x71, [1, 2], M[(DOUBLE, b"doubleToRawLongBits", (b"J", (b"D",)))])
        units += move_result_wide(3) + ret_wide(3)
        return units, 5, 0, 3

    builders = {
        (FLOW, b"<init>"): init_builder,
        (FLOW, b"floatRoundTrip"): float_round_trip,
        (FLOW, b"floatText"): lambda: float_to_string_equals(0x3FC00000, b"1.5"),
        (FLOW, b"floatTextZero"): lambda: float_static_text_equals(0x00000000, b"0.0"),
        (FLOW, b"floatTextNegZero"): lambda: float_static_text_equals(0x80000000, b"-0.0"),
        (FLOW, b"floatTextSci"): lambda: float_static_text_equals(0x4B189680, b"1.0E7"),
        (FLOW, b"doubleTextPlain"): lambda: double_static_text_equals(
            0x405EE00000000000, b"123.5"
        ),
        (FLOW, b"doubleTextSmall"): lambda: double_static_text_equals(
            0x3F1A36E2EB1C432D, b"1.0E-4"
        ),
        (FLOW, b"doubleTextNaN"): lambda: double_static_text_equals(
            0x7FF8000000000000, b"NaN"
        ),
        (FLOW, b"doubleTextInf"): lambda: double_static_text_equals(
            0x7FF0000000000000, b"Infinity"
        ),
        (FLOW, b"floatCtorNumber"): float_ctor_number,
        (FLOW, b"floatNanEquals"): lambda: float_equals_bits(0x7FA00000, 0x7FC00000),
        (FLOW, b"floatZeroNotEquals"): lambda: float_equals_bits(0x00000000, 0x80000000),
        (FLOW, b"floatHash"): lambda: float_unary(
            b"hashCode", 0x3FC00000, (b"I", ())
        ),
        (FLOW, b"floatCompare"): float_compare,
        (FLOW, b"floatIntValue"): lambda: float_unary(
            b"intValue", 0xC039999A, (b"I", ())
        ),
        (FLOW, b"doubleRoundTrip"): double_round_trip,
        (FLOW, b"doubleHash"): lambda: double_unary(
            b"hashCode", 0x4004000000000000, (b"I", ())
        ),
        (FLOW, b"doubleIntValue"): lambda: double_unary(
            b"intValue", 0x405EF9999999999A, (b"I", ())
        ),
        (FLOW, b"doubleCtor"): double_ctor,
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
            if desc.startswith(b"["):
                return desc[0:1]
            return b"L"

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
            f"FAIL: classes_boxedfloat.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
