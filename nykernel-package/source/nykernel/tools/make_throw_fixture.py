#!/usr/bin/env python3
"""Build `userprog/classes_throw.dex`.

Exercises the Dalvik core's `throw` and try/catch transfer with real code_item
try arrays and encoded catch handlers:

    Lnyrqis/apk/AppException;   extends Object; <init>()V
    Lnyrqis/apk/SubException;   extends AppException; <init>()V
    Lnyrqis/apk/ThrowFlow;
        thrower()V              new SubException, throw it
        catchSuper()I           throw SubException, catch AppException -> 11
        catchExact()I           throw AppException, catch AppException -> 12
        catchOrder()I           catch [AppException -> 21, SubException -> 22]
                                on a thrown SubException -> 21 (first match)
        catchRuntime()I         10 / 0, catch ArithmeticException -> 13
        catchBounds()I          int[2] aget [5], catch
                                ArrayIndexOutOfBoundsException -> 14
        catchNull()I            throw null, catch NullPointerException -> 15
        catchAll()I             throw SubException, catch-all -> 16
        propagate()I            invoke thrower() inside a try; the caller
                                catches the callee's thrown SubException as
                                AppException -> 17
        catchMismatch()I        throw AppException, catch only SubException
                                -> the throw leaves the frame uncaught
        uncaught()I             new AppException, throw; no try
        uncaughtNull()I         throw null; no try

Each code_item's try_item array is 4-aligned after the code units when the
unit count is odd, and the handler list is an encoded_catch_handler_list with
handler_off measured from its first byte (the ULEB128 count). The catch size
is a SLEB128: positive for typed catches without a catch-all, non-positive
when a catch-all follows.
"""

import hashlib
import pathlib
import struct
import sys

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "userprog" / "classes_throw.dex"

EXPECTED_SHA256 = "a3f23d66997989f371605fce540475e0ca228c0bfef25740cb553b4ed9531760"
EXPECTED_SIZE = 1620

OBJECT = b"Ljava/lang/Object;"
APP = b"Lnyrqis/apk/AppException;"
SUB = b"Lnyrqis/apk/SubException;"
FLOW = b"Lnyrqis/apk/ThrowFlow;"
ARITH = b"Ljava/lang/ArithmeticException;"
AIOOBE = b"Ljava/lang/ArrayIndexOutOfBoundsException;"
NPE = b"Ljava/lang/NullPointerException;"
SOURCE = b"ThrowFlow.java"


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


def new_instance(reg, type_idx):
    return [0x22 | (reg << 8), type_idx & 0xFFFF]


def new_array(dst, size_reg, type_idx):
    return [0x23 | (dst << 8) | (size_reg << 12), type_idx & 0xFFFF]


def aget(dst, array_reg, index_reg):
    return [0x44 | (dst << 8), array_reg | (index_reg << 8)]


def div_int(dst, a, b):
    return [0x93 | (dst << 8), a | (b << 8)]


def mov_result(reg):
    return [0x0A | (reg << 8)]


def throw_reg(reg):
    return [0x27 | (reg << 8)]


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
    """Code item with optional tries: (start, count, catches, catch_all)."""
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
        APP,
        SUB,
        FLOW,
        ARITH,
        AIOOBE,
        NPE,
        SOURCE,
        b"<init>",
        b"thrower",
        b"catchSuper",
        b"catchExact",
        b"catchOrder",
        b"catchRuntime",
        b"catchBounds",
        b"catchNull",
        b"catchAll",
        b"propagate",
        b"catchMismatch",
        b"uncaught",
        b"uncaughtNull",
        b"I",
        b"V",
        b"[I",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted(
        [OBJECT, APP, SUB, FLOW, ARITH, AIOOBE, NPE, b"I", b"V", b"[I"],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [(b"I", ()), (b"V", ())]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (APP, b"<init>", (b"V", ())),
        (SUB, b"<init>", (b"V", ())),
        (FLOW, b"thrower", (b"V", ())),
        (FLOW, b"catchSuper", (b"I", ())),
        (FLOW, b"catchExact", (b"I", ())),
        (FLOW, b"catchOrder", (b"I", ())),
        (FLOW, b"catchRuntime", (b"I", ())),
        (FLOW, b"catchBounds", (b"I", ())),
        (FLOW, b"catchNull", (b"I", ())),
        (FLOW, b"catchAll", (b"I", ())),
        (FLOW, b"propagate", (b"I", ())),
        (FLOW, b"catchMismatch", (b"I", ())),
        (FLOW, b"uncaught", (b"I", ())),
        (FLOW, b"uncaughtNull", (b"I", ())),
    ]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name): i for i, (cls, name, _proto) in enumerate(method_defs)}
    PROTO_OF = {(cls, name): proto for cls, name, proto in method_defs}

    def throw_sub(handler_addr, catches, catch_all=None, ret_value=0):
        """new SubException, throw; handler at handler_addr returns ret_value."""
        units = []
        units += new_instance(0, T[SUB])
        units += invoke(0x70, [0], M[(SUB, b"<init>")])
        units += throw_reg(0)
        assert len(units) == handler_addr
        units += c16(1, ret_value)
        units += ret(1)
        return (
            units,
            2,
            0,
            1,
            [(0, handler_addr, catches, catch_all)],
        )

    def units_app_init():
        return invoke(0x70, [0], M[(OBJECT, b"<init>")]) + return_void(), 1, 1, 1, ()

    def units_sub_init():
        return invoke(0x70, [0], M[(APP, b"<init>")]) + return_void(), 1, 1, 1, ()

    def units_thrower():
        units = new_instance(0, T[SUB])
        units += invoke(0x70, [0], M[(SUB, b"<init>")])
        units += throw_reg(0)
        return units, 1, 0, 1, ()

    def units_catch_super():
        return throw_sub(6, [(T[APP], 6)], ret_value=11)

    def units_catch_exact():
        units = new_instance(0, T[APP])
        units += invoke(0x70, [0], M[(APP, b"<init>")])
        units += throw_reg(0)
        assert len(units) == 6
        units += c16(1, 12) + ret(1)
        return units, 2, 0, 1, [(0, 6, [(T[APP], 6)], None)]

    def units_catch_order():
        units = new_instance(0, T[SUB])
        units += invoke(0x70, [0], M[(SUB, b"<init>")])
        units += throw_reg(0)
        assert len(units) == 6
        units += c16(1, 21) + ret(1)
        assert len(units) == 9
        units += c16(1, 22) + ret(1)
        catches = [(T[APP], 6), (T[SUB], 9)]
        return units, 2, 0, 1, [(0, 6, catches, None)]

    def units_catch_runtime():
        units = []
        units += c4(0, 10)
        units += c4(1, 0)
        units += div_int(2, 0, 1)
        units += ret(2)
        assert len(units) == 5
        units += c16(2, 13) + ret(2)
        return units, 3, 0, 0, [(0, 4, [(T[ARITH], 5)], None)]

    def units_catch_bounds():
        units = []
        units += c4(0, 2)
        units += new_array(1, 0, T[b"[I"])
        units += c4(2, 5)
        units += aget(3, 1, 2)
        units += ret(3)
        assert len(units) == 7
        units += c16(3, 14) + ret(3)
        return units, 4, 0, 0, [(0, 6, [(T[AIOOBE], 7)], None)]

    def units_catch_null():
        units = c4(0, 0) + throw_reg(0)
        assert len(units) == 2
        units += c16(1, 15) + ret(1)
        return units, 2, 0, 0, [(0, 2, [(T[NPE], 2)], None)]

    def units_catch_all():
        return throw_sub(6, [], catch_all=6, ret_value=16)

    def units_propagate():
        units = invoke(0x71, [], M[(FLOW, b"thrower")])
        units += c16(0, 0) + ret(0)
        assert len(units) == 6
        units += c16(0, 17) + ret(0)
        return units, 1, 0, 0, [(0, 3, [(T[APP], 6)], None)]

    def units_catch_mismatch():
        units = new_instance(0, T[APP])
        units += invoke(0x70, [0], M[(APP, b"<init>")])
        units += throw_reg(0)
        assert len(units) == 6
        units += c16(1, 0) + ret(1)
        return units, 2, 0, 1, [(0, 6, [(T[SUB], 6)], None)]

    def units_uncaught():
        units = new_instance(0, T[APP])
        units += invoke(0x70, [0], M[(APP, b"<init>")])
        units += throw_reg(0)
        return units, 1, 0, 1, ()

    def units_uncaught_null():
        units = c4(0, 0) + throw_reg(0)
        return units, 1, 0, 0, ()

    builders = {
        (APP, b"<init>"): units_app_init,
        (SUB, b"<init>"): units_sub_init,
        (FLOW, b"thrower"): units_thrower,
        (FLOW, b"catchSuper"): units_catch_super,
        (FLOW, b"catchExact"): units_catch_exact,
        (FLOW, b"catchOrder"): units_catch_order,
        (FLOW, b"catchRuntime"): units_catch_runtime,
        (FLOW, b"catchBounds"): units_catch_bounds,
        (FLOW, b"catchNull"): units_catch_null,
        (FLOW, b"catchAll"): units_catch_all,
        (FLOW, b"propagate"): units_propagate,
        (FLOW, b"catchMismatch"): units_catch_mismatch,
        (FLOW, b"uncaught"): units_uncaught,
        (FLOW, b"uncaughtNull"): units_uncaught_null,
    }

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    method_ids_off = proto_ids_off + 12 * len(protos)
    method_count = len(method_defs)
    class_defs_off = method_ids_off + 8 * method_count
    string_data_off = class_defs_off + 32 * 3

    strings_blob = bytearray()
    string_offsets = []
    for text in strings:
        string_offsets.append(string_data_off + len(strings_blob))
        strings_blob += uleb(len(text)) + text + b"\x00"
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
    class_indexes = sorted([(T[cls], cls) for cls in (APP, SUB, FLOW)])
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
                flags = 0x0009 if cls == FLOW else 0x0001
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
        (0x0006, 3, class_defs_off),
        (0x2002, len(strings), string_data_off),
        (0x2001, len(code_items), code_offsets[min(code_offsets)]),
        (0x2000, 3, class_data_offsets[class_indexes[0][1]]),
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
    struct.pack_into("<I", header, 96, 3)
    struct.pack_into("<I", header, 100, class_defs_off)
    struct.pack_into("<I", header, 104, file_size - string_data_off)
    struct.pack_into("<I", header, 108, string_data_off)

    string_ids = b"".join(struct.pack("<I", string_offsets[i]) for i in order)
    type_ids = b"".join(struct.pack("<I", idx) for idx in TYPES)
    protos_blob = b""
    for return_desc, params in protos:
        shorty = return_desc + b"".join(params)
        protos_blob += struct.pack("<III", S[shorty], T[return_desc], 0)
    methods_blob = b""
    for cls, name, proto in method_defs:
        methods_blob += struct.pack("<HHI", T[cls], proto_index[proto], S[name])

    super_of = {APP: OBJECT, SUB: APP, FLOW: OBJECT}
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
            f"FAIL: classes_throw.dex changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
