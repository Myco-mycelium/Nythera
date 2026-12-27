#!/usr/bin/env python3
"""Build `userprog/classes_builder9.dex`.

Proves StringBuilder `append(CharSequence,int,int)` range appends and `isEmpty`:

    Lnyrqis/apk/Builder9Flow;
        appendStringRange()I       append("hello",1,4) -> "abc" + "ell" == "abcell"
        appendBuilderRange()I      builder CharSequence range append -> "abcell"
        appendNullRange()I         null CharSequence treated as "null" -> "xul"
        appendUnicodeRange()I      BMP CharSequence range append -> "a\u03b2"
        appendEmptyRange()I        start == end appends nothing -> "ab"
        appendBoundsStartNeg()I    negative start throws IndexOutOfBoundsException
        appendBoundsEndBig()I      end past length throws IndexOutOfBoundsException
        appendBoundsStartAfterEnd()I start > end throws IndexOutOfBoundsException
        isEmptyEmpty()I            new StringBuilder().isEmpty() -> 1
        isEmptyNonEmpty()I         builder("x").isEmpty() -> 0
        isEmptyAfterDelete()I      delete(0,1) then isEmpty() -> 1
        appendChain()I             range append returns the same builder for chaining
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_builder9.dex"

EXPECTED_SHA256 = "cad6a844a06bfbc279fbc5703d3ccff274b1c3d91b4b99e69c6e3791390d68d3"
EXPECTED_SIZE = 2192

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
BUILDER = b"Ljava/lang/StringBuilder;"
CHAR_SEQUENCE = b"Ljava/lang/CharSequence;"
IOOBE = b"Ljava/lang/IndexOutOfBoundsException;"
FLOW = b"Lnyrqis/apk/Builder9Flow;"
SOURCE = b"Builder9Flow.java"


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


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def instance_of(dst, src, type_idx):
    return [0x20 | (dst << 8) | (src << 12), type_idx & 0xFFFF]


def move_exception(reg):
    return [0x0D | (reg << 8)]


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
    flow_methods = [
        b"appendStringRange",
        b"appendBuilderRange",
        b"appendNullRange",
        b"appendUnicodeRange",
        b"appendEmptyRange",
        b"appendBoundsStartNeg",
        b"appendBoundsEndBig",
        b"appendBoundsStartAfterEnd",
        b"isEmptyEmpty",
        b"isEmptyNonEmpty",
        b"isEmptyAfterDelete",
        b"appendChain",
    ]
    strings = [
        OBJECT,
        STRING,
        BUILDER,
        CHAR_SEQUENCE,
        IOOBE,
        FLOW,
        SOURCE,
        b"<init>",
        b"append",
        b"toString",
        b"equals",
        b"isEmpty",
        b"delete",
        b"I",
        b"V",
        b"Z",
        b"L",
        b"VL",
        b"ZL",
        b"LLII",
        b"LL",
        b"LII",
        b"abc",
        b"hello",
        b"abcell",
        b"x",
        b"xul",
        "a\u03b2c".encode("utf-8"),
        "a\u03b2".encode("utf-8"),
        b"ab",
        b"xyz",
        b"ay!",
        b"a",
        b"!",
    ]
    strings += flow_methods
    strings = list(dict.fromkeys(strings))
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            STRING,
            BUILDER,
            CHAR_SEQUENCE,
            IOOBE,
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
    init_string = (b"V", (STRING,))
    int_void = (b"I", ())
    equals_proto = (b"Z", (OBJECT,))
    append_string = (BUILDER, (STRING,))
    append_range = (BUILDER, (CHAR_SEQUENCE, b"I", b"I"))
    delete_proto = (BUILDER, (b"I", b"I"))
    tostring_proto = (STRING, ())
    isempty_proto = int_void
    protos = [
        init_void,
        init_string,
        int_void,
        equals_proto,
        append_string,
        append_range,
        delete_proto,
        tostring_proto,
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (BUILDER, b"<init>", init_void),
        (BUILDER, b"<init>", init_string),
        (BUILDER, b"append", append_string),
        (BUILDER, b"append", append_range),
        (BUILDER, b"delete", delete_proto),
        (BUILDER, b"toString", tostring_proto),
        (BUILDER, b"isEmpty", isempty_proto),
        (STRING, b"equals", equals_proto),
    ]
    method_defs += [(FLOW, name, int_void) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    B_INIT_VOID = (BUILDER, b"<init>", init_void)
    B_INIT_STRING = (BUILDER, b"<init>", init_string)
    B_APPEND_STRING = (BUILDER, b"append", append_string)
    B_APPEND_RANGE = (BUILDER, b"append", append_range)
    B_DELETE = (BUILDER, b"delete", delete_proto)
    B_TOSTR = (BUILDER, b"toString", tostring_proto)
    B_ISEMPTY = (BUILDER, b"isEmpty", isempty_proto)
    S_EQUALS = (STRING, b"equals", equals_proto)

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def new_builder_string(builder_reg, string_reg, text):
        return (
            const_string(string_reg, S[text])
            + new_instance(builder_reg, T[BUILDER])
            + invoke(0x70, [builder_reg, string_reg], M[B_INIT_STRING])
        )

    def new_builder_empty(builder_reg):
        return new_instance(builder_reg, T[BUILDER]) + invoke(
            0x70, [builder_reg], M[B_INIT_VOID]
        )

    def range_equals(initial, sequence, start, end, expected, second_builder=False):
        units = new_builder_string(1, 0, initial)
        if second_builder:
            units += new_builder_string(3, 2, sequence)
            seq_reg = 3
            start_reg = 4
            end_reg = 5
            result_reg = 6
            expected_reg = 7
            check_reg = 8
            regs = 9
        else:
            units += c4(2, 0) if sequence is None else const_string(2, S[sequence])
            seq_reg = 2
            start_reg = 3
            end_reg = 4
            result_reg = 5
            expected_reg = 6
            check_reg = 7
            regs = 8
        units += c4(start_reg, start) + c4(end_reg, end)
        units += invoke(0x6E, [1, seq_reg, start_reg, end_reg], M[B_APPEND_RANGE])
        units += invoke(0x6E, [1], M[B_TOSTR]) + move_result_object(result_reg)
        units += const_string(expected_reg, S[expected])
        units += invoke(0x6E, [result_reg, expected_reg], M[S_EQUALS])
        units += move_result(check_reg) + ret(check_reg)
        return units, regs, 0, 4, ()

    def bounds_case(initial, sequence, start, end):
        units = new_builder_string(1, 0, initial)
        units += const_string(2, S[sequence])
        units += c4(3, start) + c4(4, end)
        units += invoke(0x6E, [1, 2, 3, 4], M[B_APPEND_RANGE])
        handler = len(units)
        units += move_exception(5) + instance_of(6, 5, T[IOOBE]) + ret(6)
        return units, 7, 0, 4, [(0, handler, [(T[IOOBE], handler)], None)]

    def units_is_empty_empty():
        units = new_builder_empty(1)
        units += invoke(0x6E, [1], M[B_ISEMPTY]) + move_result(2) + ret(2)
        return units, 3, 0, 1, ()

    def units_is_empty_non_empty():
        units = new_builder_string(1, 0, b"x")
        units += invoke(0x6E, [1], M[B_ISEMPTY]) + move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def units_is_empty_after_delete():
        units = new_builder_string(1, 0, b"a")
        units += c4(2, 0) + c4(3, 1)
        units += invoke(0x6E, [1, 2, 3], M[B_DELETE])
        units += invoke(0x6E, [1], M[B_ISEMPTY]) + move_result(4) + ret(4)
        return units, 5, 0, 3, ()

    def units_append_chain():
        units = new_builder_string(1, 0, b"a")
        units += const_string(2, S[b"xyz"])
        units += c4(3, 1) + c4(4, 2)
        units += invoke(0x6E, [1, 2, 3, 4], M[B_APPEND_RANGE])
        units += move_result_object(1)
        units += const_string(2, S[b"!"])
        units += invoke(0x6E, [1, 2], M[B_APPEND_STRING])
        units += invoke(0x6E, [1], M[B_TOSTR]) + move_result_object(5)
        units += const_string(6, S[b"ay!"])
        units += invoke(0x6E, [5, 6], M[S_EQUALS]) + move_result(7) + ret(7)
        return units, 8, 0, 4, ()

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"appendStringRange"): lambda: range_equals(
            b"abc", b"hello", 1, 4, b"abcell"
        ),
        (FLOW, b"appendBuilderRange"): lambda: range_equals(
            b"abc", b"hello", 1, 4, b"abcell", second_builder=True
        ),
        (FLOW, b"appendNullRange"): lambda: range_equals(
            b"x", None, 1, 3, b"xul"
        ),
        (FLOW, b"appendUnicodeRange"): lambda: range_equals(
            b"a", "a\u03b2c".encode("utf-8"), 1, 2, "a\u03b2".encode("utf-8")
        ),
        (FLOW, b"appendEmptyRange"): lambda: range_equals(
            b"ab", b"hello", 2, 2, b"ab"
        ),
        (FLOW, b"appendBoundsStartNeg"): lambda: bounds_case(b"abc", b"abc", -1, 2),
        (FLOW, b"appendBoundsEndBig"): lambda: bounds_case(b"abc", b"hello", 0, 6),
        (FLOW, b"appendBoundsStartAfterEnd"): lambda: bounds_case(
            b"abc", b"hello", 4, 2
        ),
        (FLOW, b"isEmptyEmpty"): units_is_empty_empty,
        (FLOW, b"isEmptyNonEmpty"): units_is_empty_non_empty,
        (FLOW, b"isEmptyAfterDelete"): units_is_empty_after_delete,
        (FLOW, b"appendChain"): units_append_chain,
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
            f"FAIL: classes_builder9.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
