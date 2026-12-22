#!/usr/bin/env python3
"""Build `userprog/classes_stringops.dex`.

Proves the java.lang.String bridge reads real MUTF-8 string bytes:

    Lnyrqis/apk/StringOps;
        charAtTest()I    "A\u00e9".charAt(1) -> 0x00E9 (233)
        hashTest()I      "ABC".hashCode() -> 64578
        equalsSame()I    "same".equals("same") -> 1
        equalsOther()I   "same".equals("diff") -> 0
        equalsNull()I    "same".equals(null) -> 0
        charAtBad()I     "A".charAt(5); catch StringIndexOutOfBoundsException
                         and test instanceof -> 1
        substringTest()I "hello".substring(1, 4).equals("ell") -> 1
        substringOpenTest()I "hello".substring(2).equals("llo") -> 1
        concatTest()I    "ab".concat("cd").equals("abcd") -> 1
        substringBad()I  "hello".substring(4, 1); catch
                         StringIndexOutOfBoundsException -> 1
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_stringops.dex"

EXPECTED_SHA256 = "ef076b1b585317bc619b22422b36cd81ef78aff9934d7d099012eb3737190171"
EXPECTED_SIZE = 1712

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
OPS = b"Lnyrqis/apk/StringOps;"
SIOOBE = b"Ljava/lang/StringIndexOutOfBoundsException;"
SOURCE = b"StringOps.java"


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


def const_string(reg, string_idx):
    return [0x1A | (reg << 8), string_idx & 0xFFFF]


def instance_of(dst, src, type_idx):
    return [0x20 | (dst << 8) | (src << 12), type_idx & 0xFFFF]


def move_exception(reg):
    return [0x0D | (reg << 8)]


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
    text_a = b"A\xc3\xa9"
    strings = [
        OBJECT,
        STRING,
        OPS,
        SIOOBE,
        SOURCE,
        b"<init>",
        b"charAt",
        b"equals",
        b"hashCode",
        b"substring",
        b"concat",
        b"toString",
        b"isEmpty",
        b"charAtTest",
        b"hashTest",
        b"equalsSame",
        b"equalsOther",
        b"equalsNull",
        b"charAtBad",
        b"substringTest",
        b"substringOpenTest",
        b"concatTest",
        b"substringBad",
        b"L",
        b"LI",
        b"LII",
        b"LL",
        b"hello",
        b"ell",
        b"llo",
        b"ab",
        b"cd",
        b"abcd", b"",
        b"CI",
        b"ZL",
        b"C",
        b"Z",
        b"I",
        b"V",
        text_a,
        b"ABC",
        b"same",
        b"diff",
        b"A",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, STRING, OPS, SIOOBE, b"I", b"C", b"Z", b"V"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"C", (b"I",)),
        (b"Z", (OBJECT,)),
        (b"Z", ()),
        (STRING, (b"I",)),
        (STRING, (b"I", b"I")),
        (STRING, (STRING,)),
        (STRING, ()),
        (b"I", ()),
        (b"V", ()),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (OPS, b"<init>", (b"V", ())),
        (OPS, b"charAtTest", (b"I", ())),
        (OPS, b"hashTest", (b"I", ())),
        (OPS, b"equalsSame", (b"I", ())),
        (OPS, b"equalsOther", (b"I", ())),
        (OPS, b"equalsNull", (b"I", ())),
        (OPS, b"charAtBad", (b"I", ())),
        (OPS, b"substringTest", (b"I", ())),
        (OPS, b"substringOpenTest", (b"I", ())),
        (OPS, b"concatTest", (b"I", ())),
        (OPS, b"substringBad", (b"I", ())),
        (STRING, b"charAt", (b"C", (b"I",))),
        (STRING, b"equals", (b"Z", (OBJECT,))),
        (STRING, b"hashCode", (b"I", ())),
        (STRING, b"substring", (STRING, (b"I",))),
        (STRING, b"substring", (STRING, (b"I", b"I"))),
        (STRING, b"concat", (STRING, (STRING,))),
        (STRING, b"toString", (STRING, ())),
        (STRING, b"isEmpty", (b"Z", ())),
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

    def units_char_at():
        units = const_string(0, S[text_a])
        units += c4(1, 1)
        units += invoke(0x6E, [0, 1], M[(STRING, b"charAt", (b"C", (b"I",)))])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def units_hash():
        units = const_string(0, S[b"ABC"])
        units += invoke(0x6E, [0], M[(STRING, b"hashCode", (b"I", ()))])
        units += move_result(1) + ret(1)
        return units, 2, 0, 1, ()

    def units_equals(second_kind):
        units = const_string(0, S[b"same"])
        if second_kind == "same":
            units += const_string(1, S[b"same"])
        elif second_kind == "other":
            units += const_string(1, S[b"diff"])
        else:
            units += c4(1, 0)
        units += invoke(0x6E, [0, 1], M[(STRING, b"equals", (b"Z", (OBJECT,)))])
        units += move_result(2) + ret(2)
        return units, 3, 0, 2, ()

    def units_char_bad():
        units = const_string(0, S[b"A"])
        units += c4(1, 5)
        units += invoke(0x6E, [0, 1], M[(STRING, b"charAt", (b"C", (b"I",)))])
        units += move_result(2) + ret(2)
        handler = len(units)
        units += move_exception(3)
        units += instance_of(2, 3, T[SIOOBE])
        units += ret(2)
        return units, 4, 0, 2, [(0, handler, [(T[SIOOBE], handler)], None)]

    def units_substring_range():
        units = const_string(0, S[b"hello"])
        units += c4(1, 1) + c4(2, 4)
        units += invoke(
            0x6E,
            [0, 1, 2],
            M[(STRING, b"substring", (STRING, (b"I", b"I")))],
        )
        units += move_result(3)
        units += const_string(4, S[b"ell"])
        units += invoke(0x6E, [3, 4], M[(STRING, b"equals", (b"Z", (OBJECT,)))])
        units += move_result(5) + ret(5)
        return units, 6, 0, 3, ()

    def units_substring_open():
        units = const_string(0, S[b"hello"])
        units += c4(1, 2)
        units += invoke(0x6E, [0, 1], M[(STRING, b"substring", (STRING, (b"I",)))])
        units += move_result(2)
        units += const_string(3, S[b"llo"])
        units += invoke(0x6E, [2, 3], M[(STRING, b"equals", (b"Z", (OBJECT,)))])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2, ()

    def units_concat():
        units = const_string(0, S[b"ab"])
        units += const_string(1, S[b"cd"])
        units += invoke(0x6E, [0, 1], M[(STRING, b"concat", (STRING, (STRING,)))])
        units += move_result(2)
        units += const_string(3, S[b"abcd"])
        units += invoke(0x6E, [2, 3], M[(STRING, b"equals", (b"Z", (OBJECT,)))])
        units += move_result(4) + ret(4)
        return units, 5, 0, 2, ()

    def units_substring_bad():
        units = const_string(0, S[b"hello"])
        units += c4(1, 4) + c4(2, 1)
        units += invoke(
            0x6E,
            [0, 1, 2],
            M[(STRING, b"substring", (STRING, (b"I", b"I")))],
        )
        units += move_result(3) + ret(3)
        handler = len(units)
        units += move_exception(4)
        units += instance_of(3, 4, T[SIOOBE])
        units += ret(3)
        return units, 5, 0, 3, [(0, handler, [(T[SIOOBE], handler)], None)]

    builders = {
        (OPS, b"<init>"): init_builder,
        (OPS, b"charAtTest"): units_char_at,
        (OPS, b"hashTest"): units_hash,
        (OPS, b"equalsSame"): lambda: units_equals("same"),
        (OPS, b"equalsOther"): lambda: units_equals("other"),
        (OPS, b"equalsNull"): lambda: units_equals("null"),
        (OPS, b"charAtBad"): units_char_bad,
        (OPS, b"substringTest"): units_substring_range,
        (OPS, b"substringOpenTest"): units_substring_open,
        (OPS, b"concatTest"): units_concat,
        (OPS, b"substringBad"): units_substring_bad,
    }

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    method_ids_off = proto_ids_off + 12 * len(protos)
    method_count = len(method_defs)
    classes = [OPS]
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
            if name == b"<init>" or cls == OPS:
                direct.append(method_idx)
            else:
                virtual.append(method_idx)
        data = bytearray([0, 0, len(direct), len(virtual)])
        for members in (direct, virtual):
            previous = 0
            for method_idx in members:
                flags = 0x0009 if cls == OPS and method_defs[method_idx][1] != b"<init>" else 0x0001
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
        (0x2002, len(strings), string_data_off),
    ]
    if type_list_blob:
        map_items.insert(6, (0x1001, 1, data_off))
    map_items += [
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

    super_of = {OPS: OBJECT}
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
            f"FAIL: classes_stringops.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
