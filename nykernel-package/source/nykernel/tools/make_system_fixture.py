#!/usr/bin/env python3
"""Build `userprog/classes_system.dex`.

Proves java.lang.System.arraycopy with real array copies and Java rules:

    Lnyrqis/apk/SystemFlow;
        overlapTest()I      copy int[1..3] onto int[0..2] -> index 2 is 4
        nullTest()I         null source; catch NullPointerException -> 1
        boundsTest()I       length past destination; catch
                            ArrayIndexOutOfBoundsException -> 1
        typeMismatchTest()I int[] to String[]; catch ArrayStoreException -> 1
        elementMismatchTest()I Object[] holding a Flow to String[]; catch
                            ArrayStoreException -> 1
        refCopyTest()I      copy String[] {"x"} then String.length() -> 1
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_system.dex"

EXPECTED_SHA256 = "c0a558900f1f697de095dafaeb2d680b8806402fe18deef8f56ee00822e315ef"
EXPECTED_SIZE = 1376

OBJECT = b"Ljava/lang/Object;"
SYSTEM = b"Ljava/lang/System;"
STRING = b"Ljava/lang/String;"
NPE = b"Ljava/lang/NullPointerException;"
AIOOBE = b"Ljava/lang/ArrayIndexOutOfBoundsException;"
ASE = b"Ljava/lang/ArrayStoreException;"
FLOW = b"Lnyrqis/apk/SystemFlow;"
INT_ARRAY = b"[I"
OBJ_ARRAY = b"[Ljava/lang/Object;"
STR_ARRAY = b"[Ljava/lang/String;"
SOURCE = b"SystemFlow.java"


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


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx & 0xFFFF]


def instance_of(dst, src, type_idx):
    return [0x20 | (dst << 8) | (src << 12), type_idx & 0xFFFF]


def aget(dst, array_reg, index_reg, opcode=0x44):
    return [opcode | (dst << 8), array_reg | (index_reg << 8)]


def aput(value_reg, array_reg, index_reg, opcode=0x4B):
    return [opcode | (value_reg << 8), array_reg | (index_reg << 8)]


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
    strings = [
        OBJECT,
        SYSTEM,
        STRING,
        NPE,
        AIOOBE,
        ASE,
        FLOW,
        INT_ARRAY,
        OBJ_ARRAY,
        STR_ARRAY,
        SOURCE,
        b"<init>",
        b"arraycopy",
        b"length",
        b"overlapTest",
        b"nullTest",
        b"boundsTest",
        b"typeMismatchTest",
        b"elementMismatchTest",
        b"refCopyTest",
        b"VLILII",
        b"I",
        b"V",
        b"x",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [
            OBJECT,
            SYSTEM,
            STRING,
            NPE,
            AIOOBE,
            ASE,
            FLOW,
            INT_ARRAY,
            OBJ_ARRAY,
            STR_ARRAY,
            b"I",
            b"V",
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [
        (b"V", (OBJECT, b"I", OBJECT, b"I", b"I")),
        (b"I", ()),
        (b"V", ()),
    ]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (SYSTEM, b"arraycopy", (b"V", (OBJECT, b"I", OBJECT, b"I", b"I"))),
        (STRING, b"length", (b"I", ())),
        (FLOW, b"<init>", (b"V", ())),
        (FLOW, b"overlapTest", (b"I", ())),
        (FLOW, b"nullTest", (b"I", ())),
        (FLOW, b"boundsTest", (b"I", ())),
        (FLOW, b"typeMismatchTest", (b"I", ())),
        (FLOW, b"elementMismatchTest", (b"I", ())),
        (FLOW, b"refCopyTest", (b"I", ())),
    ]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name, proto): i for i, (cls, name, proto) in enumerate(method_defs)}
    ARRAYCOPY = M[(SYSTEM, b"arraycopy", (b"V", (OBJECT, b"I", OBJECT, b"I", b"I")))]

    def init_builder():
        return (
            invoke(0x70, [0], M[(OBJECT, b"<init>", (b"V", ()))]) + return_void(),
            1,
            1,
            1,
            (),
        )

    def units_overlap():
        units = c4(4, 4)
        units += new_array(0, 4, T[INT_ARRAY])
        units += c4(2, 0) + c4(3, 1)
        units += c4(1, 1) + aput(1, 0, 2)
        units += c4(1, 2) + aput(1, 0, 3)
        units += c4(4, 2) + c4(1, 3) + aput(1, 0, 4)
        units += c4(5, 3) + c4(1, 4) + aput(1, 0, 5)
        units += c4(4, 3)
        units += invoke(0x71, [0, 3, 0, 2, 4], ARRAYCOPY)
        units += c4(4, 2) + aget(1, 0, 4) + ret(1)
        return units, 6, 0, 5, ()

    def units_catch(units, regs, outs, exc_type):
        handler = len(units)
        units += move_exception(0)
        units += instance_of(2, 0, T[exc_type])
        units += ret(2)
        return units, regs, 0, outs, [(0, handler, [(T[exc_type], handler)], None)]

    def units_null():
        units = c4(0, 1)
        units += new_array(1, 0, T[INT_ARRAY])
        units += c4(2, 0)
        units += invoke(0x71, [2, 2, 1, 2, 2], ARRAYCOPY)
        units += c4(3, 0) + ret(3)
        return units_catch(units, 4, 5, NPE)

    def units_bounds():
        units = c4(0, 2)
        units += new_array(1, 0, T[INT_ARRAY])
        units += c4(2, 0) + c4(3, 3)
        units += invoke(0x71, [1, 2, 1, 2, 3], ARRAYCOPY)
        units += c4(3, 0) + ret(3)
        return units_catch(units, 4, 5, AIOOBE)

    def units_type_mismatch():
        units = c4(0, 1)
        units += new_array(1, 0, T[INT_ARRAY])
        units += new_array(2, 0, T[STR_ARRAY])
        units += c4(3, 0)
        units += invoke(0x71, [1, 3, 2, 3, 0], ARRAYCOPY)
        units += c4(3, 0) + ret(3)
        return units_catch(units, 4, 5, ASE)

    def units_element_mismatch():
        units = c4(0, 1)
        units += new_array(1, 0, T[OBJ_ARRAY])
        units += new_array(2, 0, T[STR_ARRAY])
        units += new_instance(3, T[FLOW])
        units += invoke(0x70, [3], M[(FLOW, b"<init>", (b"V", ()))])
        units += c4(4, 0)
        units += aput(3, 1, 4, 0x4D)
        units += invoke(0x71, [1, 4, 2, 4, 0], ARRAYCOPY)
        units += c4(3, 0) + ret(3)
        return units_catch(units, 5, 5, ASE)

    def units_ref_copy():
        units = c4(0, 1)
        units += new_array(1, 0, T[STR_ARRAY])
        units += new_array(2, 0, T[STR_ARRAY])
        units += const_string(3, S[b"x"])
        units += c4(4, 0)
        units += aput(3, 1, 4, 0x4D)
        units += invoke(0x71, [1, 4, 2, 4, 0], ARRAYCOPY)
        units += aget(3, 2, 4, 0x46)
        units += invoke(0x6E, [3], M[(STRING, b"length", (b"I", ()))])
        units += move_result(5) + ret(5)
        return units, 6, 0, 5, ()

    builders = {
        (FLOW, b"<init>"): init_builder,
        (FLOW, b"overlapTest"): units_overlap,
        (FLOW, b"nullTest"): units_null,
        (FLOW, b"boundsTest"): units_bounds,
        (FLOW, b"typeMismatchTest"): units_type_mismatch,
        (FLOW, b"elementMismatchTest"): units_element_mismatch,
        (FLOW, b"refCopyTest"): units_ref_copy,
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
            f"FAIL: classes_system.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
