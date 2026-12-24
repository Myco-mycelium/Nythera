#!/usr/bin/env python3
"""Build `userprog/classes_boxedtext.dex`.

Proves the java.lang.Integer/Long text helpers:

    Lnyrqis/apk/BoxedTextFlow;
        valueOfInt()I              Integer.valueOf("42").intValue() -> 42
        valueOfRadix()J            Long.valueOf("ff", 16).longValue() -> 255
        valueOfBad()I              Integer.valueOf("zz"); catch
                                   NumberFormatException -> 1
        decodeHex()I               Integer.decode("0x1F").intValue() -> 31
        decodeNegHex()J            Long.decode("-0x10").longValue() -> -16
        decodeOctal()I             Integer.decode("077").intValue() -> 63
        parseUnsignedInt()I        Integer.parseUnsignedInt("4294967295") -> -1
        parseUnsignedLong()J       Long.parseUnsignedLong("18446744073709551615")
                                   -> -1
        parseUnsignedNeg()I        Integer.parseUnsignedInt("-1"); catch
                                   NumberFormatException -> 1
        toUnsignedStringInt()I     Integer.toUnsignedString(-1)
                                   .equals("4294967295") -> 1
        toUnsignedStringLong()I    Long.toUnsignedString(-1L, 16)
                                   .equals("ffffffffffffffff") -> 1
        toUnsignedLong()J          Integer.toUnsignedLong(-1) -> 4294967295
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_boxedtext.dex"

EXPECTED_SHA256 = "315ae3c5440b5f193957eb46098ff535e1890f25811d4ed75441fecbaf45d020"
EXPECTED_SIZE = 2100

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
INTEGER = b"Ljava/lang/Integer;"
LONG = b"Ljava/lang/Long;"
NFE = b"Ljava/lang/NumberFormatException;"
FLOW = b"Lnyrqis/apk/BoxedTextFlow;"
SOURCE = b"BoxedTextFlow.java"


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


def cwide(reg, value):
    units = [0x18 | (reg << 8)]
    bits = value & 0xFFFFFFFFFFFFFFFF
    for shift in (0, 16, 32, 48):
        units.append((bits >> shift) & 0xFFFF)
    return units


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def instance_of(dst, src, type_idx):
    return [0x20 | (dst << 8) | (src << 12), type_idx & 0xFFFF]


def move_exception(reg):
    return [0x0D | (reg << 8)]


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


def encode_handler(catches, catch_all):
    size = len(catches) if catch_all is None else -len(catches)
    out = bytearray(sleb(size))
    for type_idx, addr in catches:
        out += uleb(type_idx) + uleb(addr)
    if catch_all is not None:
        out += uleb(catch_all)
    return bytes(out)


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
            handlers_blob += encode_handler(catches, catch_all)
        prefix = uleb(len(tries))
        for (start, count, _catches, _catch_all), offset in zip(tries, offsets):
            item += struct.pack("<IHH", start, count, len(prefix) + offset)
        item += prefix + handlers_blob
    return bytes(item)


def build_dex() -> bytes:
    strings = [
        OBJECT,
        STRING,
        INTEGER,
        LONG,
        NFE,
        FLOW,
        SOURCE,
        b"<init>",
        b"equals",
        b"valueOf",
        b"decode",
        b"intValue",
        b"longValue",
        b"parseUnsignedInt",
        b"parseUnsignedLong",
        b"toUnsignedString",
        b"toUnsignedLong",
        b"valueOfInt",
        b"valueOfRadix",
        b"valueOfBad",
        b"decodeHex",
        b"decodeNegHex",
        b"decodeOctal",
        b"parseUnsignedNeg",
        b"toUnsignedStringInt",
        b"toUnsignedStringLong",
        b"42",
        b"ff",
        b"zz",
        b"0x1F",
        b"-0x10",
        b"077",
        b"4294967295",
        b"18446744073709551615",
        b"ffffffffffffffff",
        b"-1",
        b"V",
        b"I",
        b"J",
        b"Z",
        b"LL",
        b"LLI",
        b"IL",
        b"JL",
        b"ZL",
        b"LI",
        b"LJI",
        b"JI",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, STRING, INTEGER, LONG, NFE, FLOW, b"I", b"J", b"Z", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"V", ()),
        (b"Z", (OBJECT,)),
        (INTEGER, (STRING,)),
        (INTEGER, (STRING, b"I")),
        (LONG, (STRING,)),
        (LONG, (STRING, b"I")),
        (b"I", ()),
        (b"I", (STRING,)),
        (b"J", ()),
        (b"J", (STRING,)),
        (b"J", (b"I",)),
        (STRING, (b"I",)),
        (STRING, (b"J", b"I")),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (STRING, b"equals", (b"Z", (OBJECT,))),
        (INTEGER, b"valueOf", (INTEGER, (STRING,))),
        (INTEGER, b"valueOf", (INTEGER, (STRING, b"I"))),
        (INTEGER, b"decode", (INTEGER, (STRING,))),
        (INTEGER, b"intValue", (b"I", ())),
        (INTEGER, b"parseUnsignedInt", (b"I", (STRING,))),
        (INTEGER, b"toUnsignedString", (STRING, (b"I",))),
        (INTEGER, b"toUnsignedLong", (b"J", (b"I",))),
        (LONG, b"valueOf", (LONG, (STRING,))),
        (LONG, b"valueOf", (LONG, (STRING, b"I"))),
        (LONG, b"decode", (LONG, (STRING,))),
        (LONG, b"longValue", (b"J", ())),
        (LONG, b"parseUnsignedLong", (b"J", (STRING,))),
        (LONG, b"toUnsignedString", (STRING, (b"J", b"I"))),
        (FLOW, b"<init>", (b"V", ())),
        (FLOW, b"valueOfInt", (b"I", ())),
        (FLOW, b"valueOfRadix", (b"J", ())),
        (FLOW, b"valueOfBad", (b"I", ())),
        (FLOW, b"decodeHex", (b"I", ())),
        (FLOW, b"decodeNegHex", (b"J", ())),
        (FLOW, b"decodeOctal", (b"I", ())),
        (FLOW, b"parseUnsignedInt", (b"I", ())),
        (FLOW, b"parseUnsignedLong", (b"J", ())),
        (FLOW, b"parseUnsignedNeg", (b"I", ())),
        (FLOW, b"toUnsignedStringInt", (b"I", ())),
        (FLOW, b"toUnsignedStringLong", (b"I", ())),
        (FLOW, b"toUnsignedLong", (b"J", ())),
    ]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    def init_builder():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", (b"V", ()))]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def units_value_of_int():
        units = const_string(0, S[b"42"])
        units += invoke(0x71, [0], M[(INTEGER, b"valueOf", (INTEGER, (STRING,)))])
        units += move_result_object(1)
        units += invoke(0x6E, [1], M[(INTEGER, b"intValue", (b"I", ()))])
        units += move_result(2) + ret(2)
        return units, 3, 0, 1, ()

    def units_value_of_radix():
        units = const_string(0, S[b"ff"]) + c16(1, 16)
        units += invoke(0x71, [0, 1], M[(LONG, b"valueOf", (LONG, (STRING, b"I")))])
        units += move_result_object(2)
        units += invoke(0x6E, [2], M[(LONG, b"longValue", (b"J", ()))])
        units += move_result_wide(3) + ret_wide(3)
        return units, 5, 0, 2, ()

    def units_bad_call(text, cls, method, proto):
        units = const_string(0, S[text])
        units += invoke(0x71, [0], M[(cls, method, proto)])
        units += move_result_object(1) + ret(1)
        handler = len(units)
        units += move_exception(2)
        units += instance_of(1, 2, T[NFE])
        units += ret(1)
        return units, 3, 0, 1, [(0, handler, [(T[NFE], handler)], None)]

    def units_decode(text, long):
        cls = LONG if long else INTEGER
        ret_cls = LONG if long else INTEGER
        units = const_string(0, S[text])
        units += invoke(0x71, [0], M[(cls, b"decode", (ret_cls, (STRING,)))])
        units += move_result_object(1)
        if long:
            units += invoke(0x6E, [1], M[(LONG, b"longValue", (b"J", ()))])
            units += move_result_wide(2) + ret_wide(2)
            return units, 4, 0, 1, ()
        units += invoke(0x6E, [1], M[(INTEGER, b"intValue", (b"I", ()))])
        units += move_result(2) + ret(2)
        return units, 3, 0, 1, ()

    def units_parse_unsigned_int():
        units = const_string(0, S[b"4294967295"])
        units += invoke(0x71, [0], M[(INTEGER, b"parseUnsignedInt", (b"I", (STRING,)))])
        units += move_result(1) + ret(1)
        return units, 2, 0, 1, ()

    def units_parse_unsigned_long():
        units = const_string(0, S[b"18446744073709551615"])
        units += invoke(0x71, [0], M[(LONG, b"parseUnsignedLong", (b"J", (STRING,)))])
        units += move_result_wide(1) + ret_wide(1)
        return units, 3, 0, 1, ()

    def units_to_unsigned_string_int():
        units = c4(0, -1)
        units += invoke(0x71, [0], M[(INTEGER, b"toUnsignedString", (STRING, (b"I",)))])
        units += move_result_object(1)
        units += const_string(2, S[b"4294967295"])
        units += invoke(0x6E, [1, 2], M[(STRING, b"equals", (b"Z", (OBJECT,)))])
        units += move_result(3) + ret(3)
        return units, 4, 0, 2, ()

    def units_to_unsigned_string_long():
        units = cwide(0, -1) + c16(2, 16)
        units += invoke(
            0x71, [0, 1, 2], M[(LONG, b"toUnsignedString", (STRING, (b"J", b"I")))]
        )
        units += move_result_object(3)
        units += const_string(4, S[b"ffffffffffffffff"])
        units += invoke(0x6E, [3, 4], M[(STRING, b"equals", (b"Z", (OBJECT,)))])
        units += move_result(5) + ret(5)
        return units, 6, 0, 3, ()

    def units_to_unsigned_long():
        units = c4(0, -1)
        units += invoke(0x71, [0], M[(INTEGER, b"toUnsignedLong", (b"J", (b"I",)))])
        units += move_result_wide(1) + ret_wide(1)
        return units, 3, 0, 1, ()

    builders = {
        (FLOW, b"<init>"): init_builder,
        (FLOW, b"valueOfInt"): units_value_of_int,
        (FLOW, b"valueOfRadix"): units_value_of_radix,
        (FLOW, b"valueOfBad"): lambda: units_bad_call(
            b"zz", INTEGER, b"valueOf", (INTEGER, (STRING,))
        ),
        (FLOW, b"decodeHex"): lambda: units_decode(b"0x1F", False),
        (FLOW, b"decodeNegHex"): lambda: units_decode(b"-0x10", True),
        (FLOW, b"decodeOctal"): lambda: units_decode(b"077", False),
        (FLOW, b"parseUnsignedInt"): units_parse_unsigned_int,
        (FLOW, b"parseUnsignedLong"): units_parse_unsigned_long,
        (FLOW, b"parseUnsignedNeg"): lambda: units_bad_call(
            b"-1", INTEGER, b"parseUnsignedInt", (b"I", (STRING,))
        ),
        (FLOW, b"toUnsignedStringInt"): units_to_unsigned_string_int,
        (FLOW, b"toUnsignedStringLong"): units_to_unsigned_string_long,
        (FLOW, b"toUnsignedLong"): units_to_unsigned_long,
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
            f"FAIL: classes_boxedtext.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
