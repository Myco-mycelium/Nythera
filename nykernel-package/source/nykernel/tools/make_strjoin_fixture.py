#!/usr/bin/env python3
"""Build `userprog/classes_strjoin.dex`.

Proves the next real `java.lang.String` methods:

    Lnyrqis/apk/StrJoinFlow;
        compareEqual()I        "HeLLo".compareToIgnoreCase("hello") == 0
        compareDiff()I         "apple".compareToIgnoreCase("BANANA") == -1
        compareUnicode()I      "caf\\u00e9".compareToIgnoreCase("CAF\\u00c9") == 0
        compareLen()I          "abc".compareToIgnoreCase("ab") == 1
        contentEqual()I        "abc".contentEquals("abc") == 1
        contentDiff()I         "abc".contentEquals("abd") == 0
        contentBuilder()I      "abc".contentEquals(new StringBuilder("ab").append("c")) == 1
        contentNull()I         "abc".contentEquals(null) catches NullPointerException
        repeatZero()I          "ab".repeat(0).equals("") == 1
        repeatThree()I         "ab".repeat(3).equals("ababab") == 1
        repeatUnicode()I       "\\u00e9".repeat(2).equals("\\u00e9\\u00e9") == 1
        repeatNegative()I      "ab".repeat(-1) catches IllegalArgumentException
        joinBasic()I           String.join("-", {"a","b","c"}).equals("a-b-c") == 1
        joinEmpty()I           String.join("-", {}).equals("") == 1
        joinEmptyElem()I       String.join("-", {"a","","b"}).equals("a--b") == 1
        joinNullDelim()I       String.join(null, {}) catches NullPointerException
        joinNullElem()I        String.join("-", {"a",null,"b"}).equals("a-null-b") == 1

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
OUT = ROOT / "userprog" / "classes_strjoin.dex"

EXPECTED_SHA256 = "a27125298273d9f0074626c737fec6b7e0786bc16de77660697232d9ff45d3d6"
EXPECTED_SIZE = 2620

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
CHAR_SEQUENCE = b"Ljava/lang/CharSequence;"
CHAR_SEQUENCE_ARRAY = b"[Ljava/lang/CharSequence;"
STRING_BUILDER = b"Ljava/lang/StringBuilder;"
FLOW = b"Lnyrqis/apk/StrJoinFlow;"
NPE = b"Ljava/lang/NullPointerException;"
IAE = b"Ljava/lang/IllegalArgumentException;"
SOURCE = b"StrJoinFlow.java"

HELLO_1 = b"HeLLo"
HELLO_2 = b"hello"
APPLE = b"apple"
BANANA = b"BANANA"
CAFE_LOW = "café".encode("utf-8")
CAFE_UP = "CAFÉ".encode("utf-8")
ABC = b"abc"
AB = b"ab"
ABD = b"abd"
ABABAB = b"ababab"
E_ACUTE = "é".encode("utf-8")
E_ACUTE_2 = "éé".encode("utf-8")
DASH = b"-"
A = b"a"
B = b"b"
C = b"c"
JOIN_BASIC_RESULT = b"a-b-c"
JOIN_EMPTY_ELEM_RESULT = b"a--b"
JOIN_NULL_ELEM_RESULT = b"a-null-b"
EMPTY = b""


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


def filled_new_array(regs, type_idx):
    count = len(regs)
    assert 1 <= count <= 5
    g = regs[4] if count == 5 else 0
    unit0 = 0x24 | (count << 12) | (g << 8)
    unit1 = type_idx & 0xFFFF
    unit2 = 0
    for position, reg in enumerate(regs[:4]):
        unit2 |= (reg & 0xF) << (4 * position)
    return [unit0, unit1, unit2]


def move_result(reg):
    return [0x0A | (reg << 8)]


def move_result_object(reg):
    return [0x0C | (reg << 8)]


def move_exception(reg):
    return [0x0D | (reg << 8)]


def instance_of(dst, src, type_idx):
    return [0x20 | (dst << 8) | (src << 12), type_idx & 0xFFFF]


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
        b"compareEqual",
        b"compareDiff",
        b"compareUnicode",
        b"compareLen",
        b"contentEqual",
        b"contentDiff",
        b"contentBuilder",
        b"contentNull",
        b"repeatZero",
        b"repeatThree",
        b"repeatUnicode",
        b"repeatNegative",
        b"joinBasic",
        b"joinEmpty",
        b"joinEmptyElem",
        b"joinNullDelim",
        b"joinNullElem",
    ]
    strings = [
        OBJECT,
        STRING,
        CHAR_SEQUENCE,
        CHAR_SEQUENCE_ARRAY,
        STRING_BUILDER,
        FLOW,
        NPE,
        IAE,
        SOURCE,
        b"<init>",
        b"compareToIgnoreCase",
        b"contentEquals",
        b"repeat",
        b"join",
        b"append",
        b"equals",
        b"length",
        HELLO_1,
        HELLO_2,
        APPLE,
        BANANA,
        CAFE_LOW,
        CAFE_UP,
        ABC,
        AB,
        ABD,
        ABABAB,
        E_ACUTE,
        E_ACUTE_2,
        DASH,
        A,
        B,
        C,
        JOIN_BASIC_RESULT,
        JOIN_EMPTY_ELEM_RESULT,
        JOIN_NULL_ELEM_RESULT,
        EMPTY,
        b"V",
        b"I",
        b"Z",
        b"L",
        b"ZL",
        b"IL",
        b"LI",
        b"LLL",
        b"VL",
        b"LL",
    ]
    strings += flow_methods
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            STRING,
            CHAR_SEQUENCE,
            CHAR_SEQUENCE_ARRAY,
            STRING_BUILDER,
            FLOW,
            NPE,
            IAE,
            b"I",
            b"V",
            b"Z",
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    init_void = (b"V", ())
    init_builder = (b"V", (STRING,))
    append_string = (STRING_BUILDER, (STRING,))
    flow_int = (b"I", ())
    compare_proto = (b"I", (STRING,))
    content_proto = (b"Z", (CHAR_SEQUENCE,))
    repeat_proto = (STRING, (b"I",))
    join_proto = (STRING, (CHAR_SEQUENCE, CHAR_SEQUENCE_ARRAY))
    equals_proto = (b"Z", (OBJECT,))

    protos = [
        init_void,
        init_builder,
        append_string,
        flow_int,
        compare_proto,
        content_proto,
        repeat_proto,
        join_proto,
        equals_proto,
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (STRING_BUILDER, b"<init>", init_builder),
        (STRING_BUILDER, b"append", append_string),
        (STRING, b"compareToIgnoreCase", compare_proto),
        (STRING, b"contentEquals", content_proto),
        (STRING, b"repeat", repeat_proto),
        (STRING, b"join", join_proto),
        (STRING, b"equals", equals_proto),
        (STRING, b"length", flow_int),
    ]
    method_defs += [(FLOW, name, flow_int) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    S_COMPARE = (STRING, b"compareToIgnoreCase", compare_proto)
    S_CONTENT = (STRING, b"contentEquals", content_proto)
    S_REPEAT = (STRING, b"repeat", repeat_proto)
    S_JOIN = (STRING, b"join", join_proto)
    S_EQUALS = (STRING, b"equals", equals_proto)
    S_LENGTH = (STRING, b"length", flow_int)
    B_INIT = (STRING_BUILDER, b"<init>", init_builder)
    B_APPEND = (STRING_BUILDER, b"append", append_string)

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def finish_equals(units, str_reg, expected, extra_outs=0):
        units += const_string(str_reg + 1, S[expected])
        units += invoke(0x6E, [str_reg, str_reg + 1], M[S_EQUALS])
        units += move_result(str_reg + 2) + ret(str_reg + 2)
        return units, str_reg + 3, 0, max(2, extra_outs), ()

    def compare_case(left, right, expected):
        units = const_string(0, S[left]) + const_string(1, S[right])
        units += invoke(0x6E, [0, 1], M[S_COMPARE])
        units += move_result(2) + c16(3, expected)
        units = finish_checks(units, [(2, 3)], 4)
        return units, 5, 0, 2, ()

    def content_case(text, other, expected):
        units = const_string(0, S[text]) + const_string(1, S[other])
        units += invoke(0x6E, [0, 1], M[S_CONTENT])
        units += move_result(2) + c4(3, expected)
        units = finish_checks(units, [(2, 3)], 4)
        return units, 5, 0, 2, ()

    def content_builder():
        units = const_string(0, S[ABC])
        units += new_instance(1, T[STRING_BUILDER])
        units += const_string(2, S[AB])
        units += invoke(0x70, [1, 2], M[B_INIT])
        units += const_string(2, S[C])
        units += invoke(0x6E, [1, 2], M[B_APPEND])
        units += move_result_object(1)
        units += invoke(0x6E, [0, 1], M[S_CONTENT])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def units_catch(invoke_builder, exc_type, regs, outs):
        units = invoke_builder()
        handler = len(units)
        units += move_exception(regs)
        units += instance_of(regs + 1, regs, T[exc_type])
        units += ret(regs + 1)
        tries = [(0, handler, [(T[exc_type], handler)], None)]
        return units, regs + 2, 0, outs, tries

    def content_null():
        def build():
            units = const_string(0, S[ABC])
            units += c4(1, 0)
            units += invoke(0x6E, [0, 1], M[S_CONTENT])
            return units

        return units_catch(build, NPE, 2, 2)

    def repeat_case(text, count, expected):
        units = const_string(0, S[text]) + c4(1, count)
        units += invoke(0x6E, [0, 1], M[S_REPEAT])
        units += move_result_object(2)
        return finish_equals(units, 2, expected)

    def repeat_negative():
        def build():
            units = const_string(0, S[AB]) + c4(1, -1)
            units += invoke(0x6E, [0, 1], M[S_REPEAT])
            return units

        return units_catch(build, IAE, 2, 2)

    def join_basic():
        units = const_string(0, S[DASH])
        units += const_string(1, S[A]) + const_string(2, S[B]) + const_string(3, S[C])
        units += filled_new_array([1, 2, 3], T[CHAR_SEQUENCE_ARRAY])
        units += move_result_object(4)
        units += invoke(0x71, [0, 4], M[S_JOIN])
        units += move_result_object(5)
        return finish_equals(units, 5, JOIN_BASIC_RESULT)

    def join_empty():
        units = const_string(0, S[DASH])
        units += c4(1, 0)
        units += new_array(2, 1, T[CHAR_SEQUENCE_ARRAY])
        units += invoke(0x71, [0, 2], M[S_JOIN])
        units += move_result_object(3)
        return finish_equals(units, 3, EMPTY)

    def join_empty_elem():
        units = const_string(0, S[DASH])
        units += const_string(1, S[A]) + const_string(2, S[EMPTY]) + const_string(3, S[B])
        units += filled_new_array([1, 2, 3], T[CHAR_SEQUENCE_ARRAY])
        units += move_result_object(4)
        units += invoke(0x71, [0, 4], M[S_JOIN])
        units += move_result_object(5)
        return finish_equals(units, 5, JOIN_EMPTY_ELEM_RESULT)

    def join_null_delim():
        def build():
            units = c4(0, 0)
            units += c4(1, 0)
            units += new_array(2, 1, T[CHAR_SEQUENCE_ARRAY])
            units += invoke(0x71, [0, 2], M[S_JOIN])
            return units

        return units_catch(build, NPE, 2, 2)

    def join_null_elem():
        units = const_string(0, S[DASH])
        units += const_string(1, S[A])
        units += c4(2, 0)
        units += const_string(3, S[B])
        units += filled_new_array([1, 2, 3], T[CHAR_SEQUENCE_ARRAY])
        units += move_result_object(4)
        units += invoke(0x71, [0, 4], M[S_JOIN])
        units += move_result_object(5)
        return finish_equals(units, 5, JOIN_NULL_ELEM_RESULT)

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"compareEqual"): lambda: compare_case(HELLO_1, HELLO_2, 0),
        (FLOW, b"compareDiff"): lambda: compare_case(APPLE, BANANA, -1),
        (FLOW, b"compareUnicode"): lambda: compare_case(CAFE_LOW, CAFE_UP, 0),
        (FLOW, b"compareLen"): lambda: compare_case(ABC, AB, 1),
        (FLOW, b"contentEqual"): lambda: content_case(ABC, ABC, 1),
        (FLOW, b"contentDiff"): lambda: content_case(ABC, ABD, 0),
        (FLOW, b"contentBuilder"): content_builder,
        (FLOW, b"contentNull"): content_null,
        (FLOW, b"repeatZero"): lambda: repeat_case(AB, 0, EMPTY),
        (FLOW, b"repeatThree"): lambda: repeat_case(AB, 3, ABABAB),
        (FLOW, b"repeatUnicode"): lambda: repeat_case(E_ACUTE, 2, E_ACUTE_2),
        (FLOW, b"repeatNegative"): repeat_negative,
        (FLOW, b"joinBasic"): join_basic,
        (FLOW, b"joinEmpty"): join_empty,
        (FLOW, b"joinEmptyElem"): join_empty_elem,
        (FLOW, b"joinNullDelim"): join_null_delim,
        (FLOW, b"joinNullElem"): join_null_elem,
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
            f"FAIL: classes_strjoin.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
