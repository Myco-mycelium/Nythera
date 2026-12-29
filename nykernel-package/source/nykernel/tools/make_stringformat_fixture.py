#!/usr/bin/env python3
"""Build `userprog/classes_stringformat.dex`.

Proves real `String.format(String, Object[])` and `String.formatted(Object[])`
over 27 cases: %s %S %b %B %d %o %x %X %n %%, width and left justification,
zero padding, sign flags, grouping, parentheses for negatives, precision,
argument index and the previous-argument `<` flag, empty and null argument
arrays, and the typed refusals for unsupported conversions and bad text.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_stringformat.dex"

EXPECTED_SHA256 = "97731d01a206687a10966b422fbb0bfbb8b454c3aaaafe8ca32c932896e53865"
EXPECTED_SIZE = 4056

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
OBJECT_ARRAY = b"[Ljava/lang/Object;"
INTEGER = b"Ljava/lang/Integer;"
LONG = b"Ljava/lang/Long;"
BOOLEAN = b"Ljava/lang/Boolean;"
FLOW = b"Lnyrqis/apk/FormatFlow;"
NPE = b"Ljava/lang/NullPointerException;"
IAE = b"Ljava/lang/IllegalArgumentException;"
SOURCE = b"FormatFlow.java"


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


def const_wide(reg, value):
    value &= 0xFFFFFFFFFFFFFFFF
    return [
        0x18 | (reg << 8),
        value & 0xFFFF,
        (value >> 16) & 0xFFFF,
        (value >> 32) & 0xFFFF,
        (value >> 48) & 0xFFFF,
    ]


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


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


def build_dex() -> bytes:
    flow_methods = [
        b"formatString",
        b"formatMultiple",
        b"formatNullString",
        b"formatBoolean",
        b"formatUpper",
        b"formatNegativeInt",
        b"formatSigns",
        b"formatZeroWidth",
        b"formatLeftWidth",
        b"formatPrecision",
        b"formatGrouping",
        b"formatParen",
        b"formatLong",
        b"formatHex",
        b"formatHexNegative",
        b"formatOctal",
        b"formatPercent",
        b"formatNewline",
        b"formatIndex",
        b"formattedBasic",
        b"formatUnknownConv",
        b"formatFloatRefused",
        b"formatMissingArg",
        b"formatNullArray",
        b"formatWrongType",
        b"formatBadTrailing",
        b"formattedNullValues",
    ]
    text_strings = [
        b"Hello %s!",
        b"world",
        b"Hello world!",
        b"%s=%d",
        b"x",
        b"x=42",
        b"[%s]",
        b"[null]",
        b"%b %b",
        b"true false",
        b"%S %B",
        b"abc",
        b"ABC TRUE",
        b"%d",
        b"-12",
        b"%+d % d",
        b"+7  7",
        b"%05d",
        b"-0012",
        b"%-6s|",
        b"ab",
        b"ab    |",
        b"%.3s",
        b"abcdef",
        b"%,d",
        b"1,234,567",
        b"%(d",
        b"(5)",
        b"1234567890123",
        b"%x %X %#x",
        b"ff FF 0xff",
        b"%x",
        b"ffffffff",
        b"%o",
        b"10",
        b"100%%",
        b"100%",
        b"a%nb",
        b"a\nb",
        b"%2$s-%1$s-%<s",
        b"b-a-a",
        b"%s-%d",
        b"%s",
        b"v",
        b"v-9",
        b"a",
        b"b",
        b"%q",
        b"%f",
        b"abc%",
        b"",
    ]
    strings = [
        OBJECT,
        STRING,
        OBJECT_ARRAY,
        INTEGER,
        LONG,
        BOOLEAN,
        FLOW,
        NPE,
        IAE,
        SOURCE,
        b"<init>",
        b"format",
        b"formatted",
        b"equals",
        b"valueOf",
        b"I",
        b"J",
        b"V",
        b"Z",
        b"L",
        b"LI",
        b"LJ",
        b"LZ",
        b"LL",
        b"LLL",
        b"ZL",
    ]
    strings += text_strings + flow_methods
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            STRING,
            OBJECT_ARRAY,
            INTEGER,
            LONG,
            BOOLEAN,
            FLOW,
            NPE,
            IAE,
            b"I",
            b"J",
            b"V",
            b"Z",
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    init_void = (b"V", ())
    flow_int = (b"I", ())
    equals_proto = (b"Z", (OBJECT,))
    format_proto = (STRING, (STRING, OBJECT_ARRAY))
    formatted_proto = (STRING, (OBJECT_ARRAY,))
    integer_valueof = (INTEGER, (b"I",))
    long_valueof = (LONG, (b"J",))
    boolean_valueof = (BOOLEAN, (b"Z",))

    protos = [
        init_void,
        flow_int,
        equals_proto,
        format_proto,
        formatted_proto,
        integer_valueof,
        long_valueof,
        boolean_valueof,
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (STRING, b"format", format_proto),
        (STRING, b"formatted", formatted_proto),
        (STRING, b"equals", equals_proto),
        (INTEGER, b"valueOf", integer_valueof),
        (LONG, b"valueOf", long_valueof),
        (BOOLEAN, b"valueOf", boolean_valueof),
    ]
    method_defs += [(FLOW, name, flow_int) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    S_FORMAT = (STRING, b"format", format_proto)
    S_FORMATTED = (STRING, b"formatted", formatted_proto)
    S_EQUALS = (STRING, b"equals", equals_proto)
    S_INT_VALUE = (INTEGER, b"valueOf", integer_valueof)
    S_LONG_VALUE = (LONG, b"valueOf", long_valueof)
    S_BOOL_VALUE = (BOOLEAN, b"valueOf", boolean_valueof)

    def init_method():
        units = invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void()
        return units, 1, 1, 1, ()

    def finish_equals(units, result_reg, expected, next_reg):
        units += const_string(next_reg, S[expected])
        units += invoke(0x6E, [result_reg, next_reg], M[S_EQUALS])
        units += move_result(next_reg + 1) + ret(next_reg + 1)
        return units, next_reg + 2

    def box_int(units, temp_reg, value, obj_reg):
        value &= 0xFFFFFFFF
        if value > 0x7FFFFFFF:
            value -= 0x100000000
        if -32768 <= value <= 32767:
            units += c16(temp_reg, value)
        else:
            units += c32(temp_reg, value)
        units += invoke(0x71, [temp_reg], M[S_INT_VALUE])
        units += move_result_object(obj_reg)
        return units

    def box_bool(units, temp_reg, value, obj_reg):
        units += c4(temp_reg, value)
        units += invoke(0x71, [temp_reg], M[S_BOOL_VALUE])
        units += move_result_object(obj_reg)
        return units

    def empty_args_case(fmt, expected):
        units = const_string(0, S[fmt])
        units += c4(1, 0)
        units += new_array(2, 1, T[OBJECT_ARRAY])
        units += invoke(0x71, [0, 2], M[S_FORMAT])
        units += move_result_object(3)
        units, regs = finish_equals(units, 3, expected, 4)
        return units, regs, 0, 2, ()

    def caught(build, exc_type, regs, outs):
        units = build()
        handler = len(units)
        units += move_exception(regs - 2)
        units += instance_of(regs - 1, regs - 2, T[exc_type])
        units += ret(regs - 1)
        tries = [(0, handler, [(T[exc_type], handler)], None)]
        return units, regs, 0, outs, tries

    def format_unknown():
        def build():
            units = const_string(0, S[b"%q"])
            units += const_string(1, S[b"abc"])
            units += filled_new_array([1], T[OBJECT_ARRAY])
            units += move_result_object(2)
            units += invoke(0x71, [0, 2], M[S_FORMAT])
            return units

        return caught(build, IAE, 4, 2)

    def format_float_refused():
        def build():
            units = const_string(0, S[b"%f"])
            units = box_int(units, 1, 1, 2)
            units += filled_new_array([2], T[OBJECT_ARRAY])
            units += move_result_object(3)
            units += invoke(0x71, [0, 3], M[S_FORMAT])
            return units

        return caught(build, IAE, 5, 2)

    def format_missing_arg():
        def build():
            units = const_string(0, S[b"%s"])
            units += c4(1, 0)
            units += new_array(2, 1, T[OBJECT_ARRAY])
            units += invoke(0x71, [0, 2], M[S_FORMAT])
            return units

        return caught(build, IAE, 4, 2)

    def format_null_array():
        def build():
            units = const_string(0, S[b"%s"])
            units += c4(1, 0)
            units += invoke(0x71, [0, 1], M[S_FORMAT])
            return units

        return caught(build, NPE, 4, 2)

    def format_wrong_type():
        def build():
            units = const_string(0, S[b"%d"])
            units += const_string(1, S[b"abc"])
            units += filled_new_array([1], T[OBJECT_ARRAY])
            units += move_result_object(2)
            units += invoke(0x71, [0, 2], M[S_FORMAT])
            return units

        return caught(build, IAE, 4, 2)

    def format_bad_trailing():
        def build():
            units = const_string(0, S[b"abc%"])
            units += c4(1, 0)
            units += new_array(2, 1, T[OBJECT_ARRAY])
            units += invoke(0x71, [0, 2], M[S_FORMAT])
            return units

        return caught(build, IAE, 4, 2)

    def formatted_null_values():
        def build():
            units = const_string(0, S[b"x"])
            units += c4(1, 0)
            units += invoke(0x6E, [0, 1], M[S_FORMATTED])
            return units

        return caught(build, NPE, 4, 2)

    def format_long():
        units = const_string(0, S[b"%d"])
        units += const_wide(1, 1234567890123)
        units += invoke(0x71, [1, 2], M[S_LONG_VALUE])
        units += move_result_object(3)
        units += filled_new_array([3], T[OBJECT_ARRAY])
        units += move_result_object(4)
        units += invoke(0x71, [0, 4], M[S_FORMAT])
        units += move_result_object(5)
        units, regs = finish_equals(units, 5, b"1234567890123", 6)
        return units, regs, 0, 2, ()

    def formatted_basic():
        units = const_string(0, S[b"%s-%d"])
        units += const_string(1, S[b"v"])
        units = box_int(units, 2, 9, 3)
        units += filled_new_array([1, 3], T[OBJECT_ARRAY])
        units += move_result_object(4)
        units += invoke(0x6E, [0, 4], M[S_FORMATTED])
        units += move_result_object(5)
        units, regs = finish_equals(units, 5, b"v-9", 6)
        return units, regs, 0, 2, ()

    def elements_case(fmt, expected, specs):
        # specs: list of ("str", value) / ("int", value) / ("bool", value) /
        # ("null", None). Builds element regs 1.. in order with scratch regs.
        units = const_string(0, S[fmt])
        object_regs = []
        next_reg = 1
        for kind, value in specs:
            if kind == "str":
                units += const_string(next_reg, S[value])
                object_regs.append(next_reg)
                next_reg += 1
            elif kind == "null":
                units += c4(next_reg, 0)
                object_regs.append(next_reg)
                next_reg += 1
            elif kind == "int":
                temp = next_reg
                obj = next_reg + 1
                units = box_int(units, temp, value, obj)
                object_regs.append(obj)
                next_reg = obj + 1
            elif kind == "long":
                pair = next_reg
                obj = next_reg + 2
                units += const_wide(pair, value)
                units += invoke(0x71, [pair, pair + 1], M[S_LONG_VALUE])
                units += move_result_object(obj)
                object_regs.append(obj)
                next_reg = obj + 1
            elif kind == "bool":
                temp = next_reg
                obj = next_reg + 1
                units = box_bool(units, temp, value, obj)
                object_regs.append(obj)
                next_reg = obj + 1
            else:
                raise AssertionError(kind)
        array_reg = next_reg
        result_reg = next_reg + 1
        assert object_regs
        units += filled_new_array(object_regs, T[OBJECT_ARRAY])
        units += move_result_object(array_reg)
        units += invoke(0x71, [0, array_reg], M[S_FORMAT])
        units += move_result_object(result_reg)
        units, regs = finish_equals(units, result_reg, expected, result_reg + 1)
        return units, regs, 0, 2, ()

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"formatString"): lambda: elements_case(
            b"Hello %s!", b"Hello world!", [("str", b"world")]
        ),
        (FLOW, b"formatMultiple"): lambda: elements_case(
            b"%s=%d", b"x=42", [("str", b"x"), ("int", 42)]
        ),
        (FLOW, b"formatNullString"): lambda: elements_case(
            b"[%s]", b"[null]", [("null", None)]
        ),
        (FLOW, b"formatBoolean"): lambda: elements_case(
            b"%b %b", b"true false", [("bool", 1), ("null", None)]
        ),
        (FLOW, b"formatUpper"): lambda: elements_case(
            b"%S %B", b"ABC TRUE", [("str", b"abc"), ("bool", 1)]
        ),
        (FLOW, b"formatNegativeInt"): lambda: elements_case(b"%d", b"-12", [("int", -12)]),
        (FLOW, b"formatSigns"): lambda: elements_case(
            b"%+d % d", b"+7  7", [("int", 7), ("int", 7)]
        ),
        (FLOW, b"formatZeroWidth"): lambda: elements_case(
            b"%05d", b"-0012", [("int", -12)]
        ),
        (FLOW, b"formatLeftWidth"): lambda: elements_case(
            b"%-6s|", b"ab    |", [("str", b"ab")]
        ),
        (FLOW, b"formatPrecision"): lambda: elements_case(
            b"%.3s", b"abc", [("str", b"abcdef")]
        ),
        (FLOW, b"formatGrouping"): lambda: elements_case(
            b"%,d", b"1,234,567", [("int", 1234567)]
        ),
        (FLOW, b"formatParen"): lambda: elements_case(b"%(d", b"(5)", [("int", -5)]),
        (FLOW, b"formatLong"): format_long,
        (FLOW, b"formatHex"): lambda: elements_case(
            b"%x %X %#x",
            b"ff FF 0xff",
            [("int", 255), ("int", 255), ("int", 255)],
        ),
        (FLOW, b"formatHexNegative"): lambda: elements_case(
            b"%x", b"ffffffff", [("int", -1)]
        ),
        (FLOW, b"formatOctal"): lambda: elements_case(b"%o", b"10", [("int", 8)]),
        (FLOW, b"formatPercent"): lambda: empty_args_case(b"100%%", b"100%"),
        (FLOW, b"formatNewline"): lambda: empty_args_case(b"a%nb", b"a\nb"),
        (FLOW, b"formatIndex"): lambda: elements_case(
            b"%2$s-%1$s-%<s", b"b-a-a", [("str", b"a"), ("str", b"b")]
        ),
        (FLOW, b"formattedBasic"): formatted_basic,
        (FLOW, b"formatUnknownConv"): format_unknown,
        (FLOW, b"formatFloatRefused"): format_float_refused,
        (FLOW, b"formatMissingArg"): format_missing_arg,
        (FLOW, b"formatNullArray"): format_null_array,
        (FLOW, b"formatWrongType"): format_wrong_type,
        (FLOW, b"formatBadTrailing"): format_bad_trailing,
        (FLOW, b"formattedNullValues"): formatted_null_values,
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

    def shorty_char(desc):
        if desc in (b"Z", b"B", b"C", b"S", b"I", b"J", b"F", b"D", b"V"):
            return desc
        if desc.startswith(b"L") or desc.startswith(b"["):
            return b"L"
        return desc[0:1]

    protos_blob = b""
    for return_desc, params in protos:
        shorty = shorty_char(return_desc) + b"".join(shorty_char(p) for p in params)
        parameters_off = type_list_offsets.get((return_desc, params), 0)
        protos_blob += struct.pack("<III", S[shorty], T[return_desc], parameters_off)
    methods_blob = b""
    for cls, name, proto in method_defs:
        methods_blob += struct.pack("<HHI", T[cls], proto_index[proto], S[name])

    class_defs_blob = struct.pack(
        "<8I", T[FLOW], 0x1, T[OBJECT], 0, S[SOURCE], 0, class_data_offsets[FLOW], 0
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
    assert len(body) == class_data_offsets[FLOW]
    body += class_datas[FLOW]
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
            f"FAIL: classes_stringformat.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
