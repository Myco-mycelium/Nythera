#!/usr/bin/env python3
"""Build `userprog/classes_strchars.dex`.

Proves String char-array constructors and factories:

    Lnyrqis/apk/StrCharsFlow;
        valueOfRange()I          String.valueOf(char[]{"abcd"}, 1, 2) equals "bc" -> 1
        copyValueOfAll()I        String.copyValueOf(char[]{"abc"}) equals "abc" -> 1
        copyValueOfRange()I      String.copyValueOf(char[]{"abcd"}, 2, 2) equals "cd" -> 1
        ctorRange()I             new String(char[]{"abcd"}, 1, 3) equals "bcd" -> 1
        valueOfNull()I           String.valueOf((char[])null, 0, 1) catches NullPointerException -> 1
        valueOfBounds()I         String.valueOf(char[]{"abc"}, 3, 2) catches StringIndexOutOfBoundsException -> 1
        valueOfNegative()I       String.valueOf(char[]{"abc"}, -1, 1) catches StringIndexOutOfBoundsException -> 1
        ctorBounds()I            new String(char[]{"abc"}, 2, 9) catches StringIndexOutOfBoundsException -> 1
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_strchars.dex"

EXPECTED_SHA256 = "2ccc83ed783b10cb6e12481549594408abc66a911a633aa11fd0ad7a18859afb"
EXPECTED_SIZE = 1768

OBJECT = b"Ljava/lang/Object;"
STRING = b"Ljava/lang/String;"
CHAR_ARRAY = b"[C"
NPE = b"Ljava/lang/NullPointerException;"
SIOOBE = b"Ljava/lang/StringIndexOutOfBoundsException;"
FLOW = b"Lnyrqis/apk/StrCharsFlow;"
SOURCE = b"StrCharsFlow.java"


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


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx & 0xFFFF]


def aput(value_reg, array_reg, index_reg, opcode):
    return [opcode | (value_reg << 8), array_reg | (index_reg << 8)]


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
        CHAR_ARRAY,
        NPE,
        SIOOBE,
        FLOW,
        SOURCE,
        b"<init>",
        b"valueOf",
        b"copyValueOf",
        b"equals",
        b"valueOfRange",
        b"copyValueOfAll",
        b"copyValueOfRange",
        b"ctorRange",
        b"valueOfNull",
        b"valueOfBounds",
        b"valueOfNegative",
        b"ctorBounds",
        b"abc",
        b"abcd",
        b"bc",
        b"cd",
        b"bcd",
        b"LL",
        b"LLII",
        b"VLII",
        b"ZL",
        b"I",
        b"V",
        b"Z",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, STRING, CHAR_ARRAY, NPE, SIOOBE, FLOW, b"I", b"V", b"Z"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (STRING, (CHAR_ARRAY,)),
        (STRING, (CHAR_ARRAY, b"I", b"I")),
        (b"V", (CHAR_ARRAY, b"I", b"I")),
        (b"Z", (OBJECT,)),
        (b"I", ()),
        (b"V", ()),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    flow_methods = [
        b"valueOfRange",
        b"copyValueOfAll",
        b"copyValueOfRange",
        b"ctorRange",
        b"valueOfNull",
        b"valueOfBounds",
        b"valueOfNegative",
        b"ctorBounds",
    ]
    init_void = (b"V", ())
    init_chars_range = (b"V", (CHAR_ARRAY, b"I", b"I"))
    method_defs = [
        (OBJECT, b"<init>", init_void),
        (FLOW, b"<init>", init_void),
        (STRING, b"<init>", init_chars_range),
        (STRING, b"valueOf", (STRING, (CHAR_ARRAY,))),
        (STRING, b"valueOf", (STRING, (CHAR_ARRAY, b"I", b"I"))),
        (STRING, b"copyValueOf", (STRING, (CHAR_ARRAY,))),
        (STRING, b"copyValueOf", (STRING, (CHAR_ARRAY, b"I", b"I"))),
        (STRING, b"equals", (b"Z", (OBJECT,))),
    ]
    method_defs += [(FLOW, name, (b"I", ())) for name in flow_methods]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}

    S_INIT_CAII = (STRING, b"<init>", init_chars_range)
    S_VAL_CA = (STRING, b"valueOf", (STRING, (CHAR_ARRAY,)))
    S_VAL_CAII = (STRING, b"valueOf", (STRING, (CHAR_ARRAY, b"I", b"I")))
    S_COPY_CA = (STRING, b"copyValueOf", (STRING, (CHAR_ARRAY,)))
    S_COPY_CAII = (STRING, b"copyValueOf", (STRING, (CHAR_ARRAY, b"I", b"I")))
    S_EQUALS = (STRING, b"equals", (b"Z", (OBJECT,)))

    def init_method():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", init_void)]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def char_array(reg, text, start_reg=1):
        units = c4(start_reg, len(text))
        units += new_array(reg, start_reg, T[CHAR_ARRAY])
        scratch = start_reg + 1
        for index, ch in enumerate(text):
            units += c16(scratch, ch)
            units += c4(start_reg + 2, index)
            units += aput(scratch, reg, start_reg + 2, 0x50)
        return units

    def finish_equals(units, str_reg, expected):
        units += const_string(str_reg + 1, S[expected])
        units += invoke(0x6E, [str_reg, str_reg + 1], M[S_EQUALS])
        units += move_result(str_reg + 2) + ret(str_reg + 2)
        return units, str_reg + 3, 0, 4, ()

    def units_value_of_range():
        units = char_array(0, b"abcd")
        units += c4(4, 1)
        units += c4(5, 2)
        units += invoke(0x71, [0, 4, 5], M[S_VAL_CAII])
        units += move_result_object(6)
        return finish_equals(units, 6, b"bc")

    def units_copy_all():
        units = char_array(0, b"abc")
        units += invoke(0x71, [0], M[S_COPY_CA])
        units += move_result_object(4)
        return finish_equals(units, 4, b"abc")

    def units_copy_range():
        units = char_array(0, b"abcd")
        units += c4(4, 2)
        units += c4(5, 2)
        units += invoke(0x71, [0, 4, 5], M[S_COPY_CAII])
        units += move_result_object(6)
        return finish_equals(units, 6, b"cd")

    def units_ctor_range():
        units = char_array(0, b"abcd")
        units += new_instance(4, T[STRING])
        units += c4(5, 1)
        units += c4(6, 3)
        units += invoke(0x70, [4, 0, 5, 6], M[S_INIT_CAII])
        return finish_equals(units, 4, b"bcd")

    def units_catch(invoke_builder, exc_type, regs, outs):
        units = invoke_builder()
        handler = len(units)
        units += move_exception(regs)
        units += instance_of(regs + 1, regs, T[exc_type])
        units += ret(regs + 1)
        tries = [(0, handler, [(T[exc_type], handler)], None)]
        return units, regs + 2, 0, outs, tries

    def units_value_of_null():
        def build():
            units = c4(0, 0)
            units += c4(1, 0)
            units += c4(2, 1)
            units += invoke(0x71, [0, 1, 2], M[S_VAL_CAII])
            return units

        return units_catch(build, NPE, 3, 3)

    def units_value_of_bounds(offset, count):
        def build():
            units = char_array(0, b"abc")
            units += c4(4, offset)
            units += c4(5, count)
            units += invoke(0x71, [0, 4, 5], M[S_VAL_CAII])
            return units

        return units_catch(build, SIOOBE, 6, 3)

    def units_ctor_bounds():
        def build():
            units = char_array(0, b"abc")
            units += new_instance(4, T[STRING])
            units += c4(5, 2)
            units += c4(6, 9)
            units += invoke(0x70, [4, 0, 5, 6], M[S_INIT_CAII])
            return units

        return units_catch(build, SIOOBE, 7, 4)

    builders = {
        (FLOW, b"<init>"): init_method,
        (FLOW, b"valueOfRange"): units_value_of_range,
        (FLOW, b"copyValueOfAll"): units_copy_all,
        (FLOW, b"copyValueOfRange"): units_copy_range,
        (FLOW, b"ctorRange"): units_ctor_range,
        (FLOW, b"valueOfNull"): units_value_of_null,
        (FLOW, b"valueOfBounds"): lambda: units_value_of_bounds(3, 2),
        (FLOW, b"valueOfNegative"): lambda: units_value_of_bounds(-1, 1),
        (FLOW, b"ctorBounds"): units_ctor_bounds,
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
            f"FAIL: classes_strchars.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
