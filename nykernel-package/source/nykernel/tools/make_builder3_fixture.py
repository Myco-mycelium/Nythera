#!/usr/bin/env python3
"""Build `userprog/classes_builder3.dex`.

Proves StringBuilder mutators:

    Lnyrqis/apk/Builder3Flow;
        insertString()I        append("ac").insert(1, "b") equals "abc" -> 1
        insertStringAtEnd()I   append("ab").insert(2, "cd") equals "abcd" -> 1
        insertStringNull()I    append("x").insert(0, (String)null) equals "nullx" -> 1
        insertChar()I          append("ac").insert(1, 'b') equals "abc" -> 1
        insertBounds()I        insert(5, "x") on "ab" catches StringIndexOutOfBoundsException -> 1
        deleteRange()I         append("abcdef").delete(1, 4) equals "aef" -> 1
        deleteClamp()I         append("abc").delete(1, 99) equals "a" -> 1
        deleteBounds()I        append("abc").delete(3, 2) catches StringIndexOutOfBoundsException -> 1
        deleteNoop()I          append("abc").delete(3, 3) equals "abc" -> 1
        deleteCharAtTest()I    append("abc").deleteCharAt(1) equals "ac" -> 1
        deleteCharAtBounds()I  append("abc").deleteCharAt(3) catches StringIndexOutOfBoundsException -> 1
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_builder3.dex"

EXPECTED_SHA256 = "b3468b3a941c0cafb8e8c770e15f2b8e9886ab7343bbe1d4ba9bb41f584667c1"
EXPECTED_SIZE = 2192

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
BUILDER = b"Ljava/lang/StringBuilder;"
SIOOBE = b"Ljava/lang/StringIndexOutOfBoundsException;"
FLOW = b"Lnyrqis/apk/Builder3Flow;"
SOURCE = b"Builder3Flow.java"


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
    strings = [
        OBJECT,
        STRING,
        BUILDER,
        SIOOBE,
        FLOW,
        SOURCE,
        b"<init>",
        b"append",
        b"insert",
        b"delete",
        b"deleteCharAt",
        b"toString",
        b"equals",
        b"insertString",
        b"insertStringAtEnd",
        b"insertStringNull",
        b"insertChar",
        b"insertBounds",
        b"deleteRange",
        b"deleteClamp",
        b"deleteBounds",
        b"deleteNoop",
        b"deleteCharAtTest",
        b"deleteCharAtBounds",
        b"LL",
        b"LIL",
        b"LIC",
        b"LII",
        b"LI",
        b"L",
        b"ZL",
        b"I",
        b"C",
        b"Z",
        b"V",
        b"ac",
        b"b",
        b"abc",
        b"ab",
        b"cd",
        b"abcd",
        b"x",
        b"nullx",
        b"abcdef",
        b"aef",
        b"a",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, STRING, BUILDER, SIOOBE, FLOW, b"I", b"C", b"Z", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (BUILDER, (STRING,)),
        (BUILDER, (b"I", STRING)),
        (BUILDER, (b"I", b"C")),
        (BUILDER, (b"I", b"I")),
        (BUILDER, (b"I",)),
        (STRING, ()),
        (b"Z", (OBJECT,)),
        (b"I", ()),
        (b"V", ()),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    flow_methods = [
        b"insertString",
        b"insertStringAtEnd",
        b"insertStringNull",
        b"insertChar",
        b"insertBounds",
        b"deleteRange",
        b"deleteClamp",
        b"deleteBounds",
        b"deleteNoop",
        b"deleteCharAtTest",
        b"deleteCharAtBounds",
    ]
    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (FLOW, b"<init>", (b"V", ())),
        (BUILDER, b"<init>", (b"V", ())),
        (BUILDER, b"append", (BUILDER, (STRING,))),
        (BUILDER, b"insert", (BUILDER, (b"I", STRING))),
        (BUILDER, b"insert", (BUILDER, (b"I", b"C"))),
        (BUILDER, b"delete", (BUILDER, (b"I", b"I"))),
        (BUILDER, b"deleteCharAt", (BUILDER, (b"I",))),
        (BUILDER, b"toString", (STRING, ())),
        (STRING, b"equals", (b"Z", (OBJECT,))),
    ]
    method_defs += [(FLOW, name, (b"I", ())) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    B_INIT = (BUILDER, b"<init>", (b"V", ()))
    B_APP_S = (BUILDER, b"append", (BUILDER, (STRING,)))
    B_INS_S = (BUILDER, b"insert", (BUILDER, (b"I", STRING)))
    B_INS_C = (BUILDER, b"insert", (BUILDER, (b"I", b"C")))
    B_DELETE = (BUILDER, b"delete", (BUILDER, (b"I", b"I")))
    B_DELCHAR = (BUILDER, b"deleteCharAt", (BUILDER, (b"I",)))
    B_TOSTR = (BUILDER, b"toString", (STRING, ()))
    S_EQUALS = (STRING, b"equals", (b"Z", (OBJECT,)))

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", (b"V", ()))]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def new_builder_append(text):
        units = new_instance(0, T[BUILDER])
        units += invoke(0x70, [0], M[B_INIT])
        units += const_string(1, S[text])
        units += invoke(0x6E, [0, 1], M[B_APP_S])
        units += move_result_object(2)
        return units

    def finish_equals(units, expected):
        units += invoke(0x6E, [0], M[B_TOSTR])
        units += move_result_object(6)
        units += const_string(7, S[expected])
        units += invoke(0x6E, [6, 7], M[S_EQUALS])
        units += move_result(8) + ret(8)
        return units, 9, 0, 3, ()

    def units_insert_string(initial, offset, needle, expected):
        units = new_builder_append(initial)
        units += c4(3, offset)
        units += const_string(4, S[needle])
        units += invoke(0x6E, [0, 3, 4], M[B_INS_S])
        units += move_result_object(5)
        return finish_equals(units, expected)

    def units_insert_null(initial, offset, expected):
        units = new_builder_append(initial)
        units += c4(3, offset)
        units += c4(4, 0)
        units += invoke(0x6E, [0, 3, 4], M[B_INS_S])
        units += move_result_object(5)
        return finish_equals(units, expected)

    def units_insert_char(initial, offset, ch, expected):
        units = new_builder_append(initial)
        units += c4(3, offset)
        units += c16(4, ord(ch))
        units += invoke(0x6E, [0, 3, 4], M[B_INS_C])
        units += move_result_object(5)
        return finish_equals(units, expected)

    def units_delete(initial, start, end, expected):
        units = new_builder_append(initial)
        units += c4(3, start)
        units += c16(4, end)
        units += invoke(0x6E, [0, 3, 4], M[B_DELETE])
        units += move_result_object(5)
        return finish_equals(units, expected)

    def units_delete_char(initial, index, expected):
        units = new_builder_append(initial)
        units += c4(3, index)
        units += invoke(0x6E, [0, 3], M[B_DELCHAR])
        units += move_result_object(4)
        return finish_equals(units, expected)

    def units_insert_bounds():
        units = new_builder_append(b"ab")
        units += c4(3, 5)
        units += const_string(4, S[b"x"])
        units += invoke(0x6E, [0, 3, 4], M[B_INS_S])
        handler = len(units)
        units += move_exception(5)
        units += instance_of(6, 5, T[SIOOBE])
        units += ret(6)
        return units, 7, 0, 3, [(0, handler, [(T[SIOOBE], handler)], None)]

    def units_delete_bounds():
        units = new_builder_append(b"abc")
        units += c4(3, 3)
        units += c4(4, 2)
        units += invoke(0x6E, [0, 3, 4], M[B_DELETE])
        handler = len(units)
        units += move_exception(5)
        units += instance_of(6, 5, T[SIOOBE])
        units += ret(6)
        return units, 7, 0, 3, [(0, handler, [(T[SIOOBE], handler)], None)]

    def units_delete_char_bounds():
        units = new_builder_append(b"abc")
        units += c4(3, 3)
        units += invoke(0x6E, [0, 3], M[B_DELCHAR])
        handler = len(units)
        units += move_exception(4)
        units += instance_of(5, 4, T[SIOOBE])
        units += ret(5)
        return units, 6, 0, 2, [(0, handler, [(T[SIOOBE], handler)], None)]

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"insertString"): lambda: units_insert_string(b"ac", 1, b"b", b"abc"),
        (FLOW, b"insertStringAtEnd"): lambda: units_insert_string(
            b"ab", 2, b"cd", b"abcd"
        ),
        (FLOW, b"insertStringNull"): lambda: units_insert_null(b"x", 0, b"nullx"),
        (FLOW, b"insertChar"): lambda: units_insert_char(b"ac", 1, "b", b"abc"),
        (FLOW, b"insertBounds"): units_insert_bounds,
        (FLOW, b"deleteRange"): lambda: units_delete(b"abcdef", 1, 4, b"aef"),
        (FLOW, b"deleteClamp"): lambda: units_delete(b"abc", 1, 99, b"a"),
        (FLOW, b"deleteBounds"): units_delete_bounds,
        (FLOW, b"deleteNoop"): lambda: units_delete(b"abc", 3, 3, b"abc"),
        (FLOW, b"deleteCharAtTest"): lambda: units_delete_char(b"abc", 1, b"ac"),
        (FLOW, b"deleteCharAtBounds"): units_delete_char_bounds,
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
            f"FAIL: classes_builder3.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
