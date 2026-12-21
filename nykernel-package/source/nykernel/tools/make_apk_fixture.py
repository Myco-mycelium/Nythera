#!/usr/bin/env python3
"""Build `userprog/classes_apk.dex` and `userprog/hello.apk`.

`classes_apk.dex` is a hand-assembled but format-real DEX file. Its class
`Lnyrqis/apk/Hello;` has two static methods:

    run()I   calls android.util.Log.d("Nyrqis", "hello from APK")I and
             returns the logged byte count plus 28 (so the answer is 42);
    len()I   calls java.lang.String.length() on "apk" and returns the answer.

Those two framework calls are the ones `experimental::dalvik` serves through
its small native bridge. Everything else in the DEX (header, sorted ids,
protos, method ids, class_data with deltas, code_items, map_list) is checked
by `experimental::dex` at boot.

`hello.apk` is a real ZIP archive written by Python's `zipfile` with both
entries DEFLATE-compressed. It contains `AndroidManifest.xml` (a compiled
binary XML document with a UTF-8 string pool, resource map, start/end
element chunks and the `package` attribute `dev.nyrqis.hello`) and
`classes.dex` (the bytes of `classes_apk.dex`). The kernel's APK reader
extracts both, verifies CRC-32 and size, inflates them, parses the manifest,
and executes the DEX.

The ZIP/DEFLATE output depends on the local zlib version. Re-running this
script must reproduce the committed files byte for byte; a different zlib is
reported, not silently accepted.
"""

import hashlib
import io
import pathlib
import struct
import sys
import zipfile
import zlib

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEX_OUT = ROOT / "userprog" / "classes_apk.dex"
APK_OUT = ROOT / "userprog" / "hello.apk"

EXPECTED_DEX_SHA256 = "c102c77115294cd43917e635bebbd5a9399085219e3f418dd9d99efb80c7eb9a"
EXPECTED_APK_SHA256 = "43f082f0ae09b55a87f178d72e69c53469a497ce60029c4d8f300b016d8437a0"


def code_item(regs: int, ins: int, outs: int, units: list) -> bytes:
    header = struct.pack("<HHHHII", regs, ins, outs, 0, 0, len(units))
    body = b"".join(struct.pack("<H", unit) for unit in units)
    return header + body


def build_dex() -> bytes:
    strings = [
        b"Landroid/util/Log;",
        b"Ljava/lang/Object;",
        b"Ljava/lang/String;",
        b"Lnyrqis/apk/Hello;",
        b"Hello.java",
        b"I",
        b"V",
        b"d",
        b"length",
        b"run",
        b"len",
        b"Nyrqis",
        b"hello from APK",
        b"apk",
        b"ILL",
    ]
    order, S = dexfix.canonical_string_order(strings)
    # type_ids sorted by string index; includes primitive I and V for protos.
    all_descriptors = sorted(
        [
            b"I",
            b"V",
            b"Landroid/util/Log;",
            b"Ljava/lang/Object;",
            b"Ljava/lang/String;",
            b"Lnyrqis/apk/Hello;",
        ],
        key=lambda d: S[d],
    )
    TYPES = [S[d] for d in all_descriptors]
    T = {d: i for i, d in enumerate(all_descriptors)}

    # Protos sorted by (return type index, parameter type index list).
    protos = [
        (b"I", (), b"I"),
        (b"ILL", (b"Ljava/lang/String;", b"Ljava/lang/String;"), b"I"),
    ]
    protos.sort(key=lambda p: (T[p[2]], tuple(T[x] for x in p[1])))
    proto_index = {p: i for i, p in enumerate(protos)}

    method_specs = [
        (b"Landroid/util/Log;", b"d", protos[1]),
        (b"Ljava/lang/String;", b"length", protos[0]),
        (b"Lnyrqis/apk/Hello;", b"len", protos[0]),
        (b"Lnyrqis/apk/Hello;", b"run", protos[0]),
    ]
    methods = []
    for cls, name, proto in method_specs:
        methods.append((cls, name, proto))
    methods.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    method_index = {(cls, name): i for i, (cls, name, _) in enumerate(methods)}
    assert method_index[(b"Lnyrqis/apk/Hello;", b"len")] == 2
    assert method_index[(b"Lnyrqis/apk/Hello;", b"run")] == 3

    log_d = method_index[(b"Landroid/util/Log;", b"d")]
    str_len = method_index[(b"Ljava/lang/String;", b"length")]

    # run()I: v0 = Log.d("Nyrqis", "hello from APK"); return v0 + 28
    run_units = [
        0x1A | (0 << 8),
        S[b"Nyrqis"] & 0xFFFF,  # const-string v0, "Nyrqis"
        0x1A | (1 << 8),
        S[b"hello from APK"] & 0xFFFF,  # const-string v1, "hello from APK"
        0x71 | (2 << 12),
        log_d & 0xFFFF,
        0x0010,  # invoke-static {v0, v1}, Log.d  (C=0, D=1)
        0x000A,  # move-result v0
        0x13 | (1 << 8),
        28,  # const/16 v1, 28
        0xB0 | (0 << 8) | (1 << 12),  # add-int/2addr v0, v1
        0x000F,  # return v0
    ]
    # len()I: v0 = "apk".length(); return v0
    len_units = [
        0x1A | (0 << 8),
        S[b"apk"] & 0xFFFF,  # const-string v0, "apk"
        0x6E | (1 << 12),
        str_len & 0xFFFF,
        0x0000,  # invoke-virtual {v0}, String.length  (C=0)
        0x000A,  # move-result v0
        0x000F,  # return v0
    ]

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    method_ids_off = proto_ids_off + 12 * len(protos)
    class_defs_off = method_ids_off + 8 * len(methods)
    string_data_off = class_defs_off + 32

    strings_blob = bytearray()
    string_offsets = []
    for s in strings:
        string_offsets.append(string_data_off + len(strings_blob))
        strings_blob += dexfix.uleb128(len(s)) + s + b"\x00"
    after_strings = string_data_off + len(strings_blob)
    type_list_off = dexfix.align4(after_strings)
    # One type_list for proto 1: two String parameters.
    type_list = struct.pack("<I", 2)
    for param in protos[1][1]:
        type_list += struct.pack("<H", T[param])
    assert len(type_list) == 8
    code_len_off = type_list_off + len(type_list)
    len_code = code_item(1, 0, 1, len_units)
    run_code = code_item(2, 0, 2, run_units)
    code_run_off = code_len_off + dexfix.align4(len(len_code))
    assert len(run_code) % 4 == 0, len(run_code)
    class_data_off = code_run_off + len(run_code)
    # direct_methods: len (idx 2, delta 2), run (idx 3, delta 1), both
    # ACC_PUBLIC|ACC_STATIC (0x0009), code offsets above.
    class_data = bytes([0, 0, 2, 0])
    class_data += dexfix.uleb128(2) + dexfix.uleb128(0x0009) + dexfix.uleb128(code_len_off)
    class_data += dexfix.uleb128(1) + dexfix.uleb128(0x0009) + dexfix.uleb128(code_run_off)
    map_off = dexfix.align4(class_data_off + len(class_data))
    map_items = [
        (0x0000, 1, 0),
        (0x0001, len(strings), string_ids_off),
        (0x0002, len(TYPES), type_ids_off),
        (0x0003, len(protos), proto_ids_off),
        (0x0005, len(methods), method_ids_off),
        (0x0006, 1, class_defs_off),
        (0x2002, len(strings), string_data_off),
        (0x1001, 1, type_list_off),
        (0x2001, 2, code_len_off),
        (0x2000, 1, class_data_off),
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
    struct.pack_into("<I", header, 88, len(methods))
    struct.pack_into("<I", header, 92, method_ids_off)
    struct.pack_into("<I", header, 96, 1)
    struct.pack_into("<I", header, 100, class_defs_off)
    struct.pack_into("<I", header, 104, file_size - string_data_off)
    struct.pack_into("<I", header, 108, string_data_off)

    string_ids = b"".join(struct.pack("<I", string_offsets[i]) for i in order)
    type_ids = b"".join(struct.pack("<I", idx) for idx in TYPES)
    protos_blob = b""
    for shorty, params, ret in protos:
        params_off = type_list_off if params else 0
        protos_blob += struct.pack("<III", S[shorty], T[ret], params_off)
    methods_blob = b""
    for cls, name, proto in methods:
        methods_blob += struct.pack(
            "<HHI", T[cls], proto_index[proto], S[name]
        )
    class_def = struct.pack(
        "<8I",
        T[b"Lnyrqis/apk/Hello;"],
        0x1,
        T[b"Ljava/lang/Object;"],
        0,
        S[b"Hello.java"],
        0,
        class_data_off,
        0,
    )

    body = bytearray()
    body += header + string_ids + type_ids + protos_blob + methods_blob + class_def
    assert len(body) == string_data_off, (len(body), string_data_off)
    body += strings_blob
    body += b"\x00" * (type_list_off - len(body))
    body += type_list
    assert len(body) == code_len_off
    body += len_code
    body += b"\x00" * (code_run_off - len(body))
    body += run_code
    assert len(body) == class_data_off
    body += class_data
    body += b"\x00" * (map_off - len(body))
    body += struct.pack("<I", len(map_items))
    for item_type, size, off in map_items:
        assert off % 4 == 0, (item_type, off)
        body += struct.pack("<HHII", item_type, 0, size, off)
    assert len(body) == file_size, (len(body), file_size)

    dexfix.write_integrity(body)
    return bytes(body)


# ---- compiled AndroidManifest.xml (AXML) ---------------------------------

RES_XML_TYPE = 0x0003
RES_STRING_POOL_TYPE = 0x0001
RES_XML_RESOURCE_MAP_TYPE = 0x0180
RES_XML_START_ELEMENT_TYPE = 0x0102
RES_XML_END_ELEMENT_TYPE = 0x0103


def axml_chunk(chunk_type: int, body: bytes, header_size: int = 8) -> bytes:
    return struct.pack("<HHI", chunk_type, header_size, 8 + len(body)) + body


def build_manifest(package=b"dev.nyrqis.hello") -> bytes:
    strings = [
        b"manifest",
        b"package",
        package,
        b"android",
        b"http://schemas.android.com/apk/res/android",
        b"versionCode",
        b"versionName",
        b"1",
        b"1.0",
    ]
    # String pool in the order written (AXML does not require sorting).
    offsets = []
    data = bytearray()
    for s in strings:
        offsets.append(len(data))
        data += bytes([len(s), len(s)]) + s + b"\x00"
    while len(data) % 4:
        data += b"\x00"
    # UTF-8 string pool (flags bit 0x100), header size 28:
    # type(2)+headerSize(2)+size(4)+ the five u32 fields below.
    offsets_blob = b"".join(struct.pack("<I", o) for o in offsets)
    strings_start = 28 + len(offsets_blob)
    pool_payload = offsets_blob + bytes(data)
    pool_size = 28 + len(pool_payload)
    pool = (
        struct.pack("<HHI", RES_STRING_POOL_TYPE, 28, pool_size)
        + struct.pack("<IIIII", len(strings), 0, 0x0100, strings_start, 0)
        + pool_payload
    )
    assert len(pool) == pool_size

    # Resource map: name -> framework resource id. The package attribute has
    # no framework resource id; android:* attributes do.
    res_ids = [0x0101021B, 0x0101021C]
    res_map = axml_chunk(
        RES_XML_RESOURCE_MAP_TYPE,
        b"".join(struct.pack("<I", rid) for rid in res_ids),
        header_size=8,
    )

    # Start element <manifest package="..." android:versionCode="1"
    # android:versionName="1.0">.
    idx = {s: i for i, s in enumerate(strings)}
    attrs = [
        # ns, name, rawValue, type, data
        (0xFFFFFFFF, idx[b"package"], idx[package], 0x03, idx[package]),
        (
            idx[b"http://schemas.android.com/apk/res/android"],
            idx[b"versionCode"],
            0xFFFFFFFF,
            0x10,
            1,
        ),
        (
            idx[b"http://schemas.android.com/apk/res/android"],
            idx[b"versionName"],
            idx[b"1.0"],
            0x03,
            idx[b"1.0"],
        ),
    ]
    attr_blob = b""
    for ns, name, raw, dtype, data_value in attrs:
        attr_blob += struct.pack("<IIIHBBI", ns, name, raw, 8, 0, dtype, data_value)
    assert len(attr_blob) == 20 * len(attrs)
    start_body = (
        struct.pack("<II", 1, 0xFFFFFFFF)  # lineNumber, comment
        + struct.pack(
            "<IIHHHHHH",
            0xFFFFFFFF,  # ns (none)
            idx[b"manifest"],  # name
            20,  # attributeStart (from attrExt start)
            20,  # attributeSize
            len(attrs),  # attributeCount
            0,
            0,
            0,
        )
        + attr_blob
    )
    start = axml_chunk(RES_XML_START_ELEMENT_TYPE, start_body, header_size=16)

    end_body = struct.pack("<IIII", 1, 0xFFFFFFFF, 0xFFFFFFFF, idx[b"manifest"])
    end = axml_chunk(RES_XML_END_ELEMENT_TYPE, end_body, header_size=16)

    inner = pool + res_map + start + end
    return struct.pack("<HHI", RES_XML_TYPE, 8, 8 + len(inner)) + inner


def build_apk(dex_bytes: bytes) -> bytes:
    manifest = build_manifest()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        entries = [
            ("AndroidManifest.xml", manifest, zipfile.ZIP_DEFLATED),
            ("classes.dex", dex_bytes, zipfile.ZIP_DEFLATED),
            ("META-INF/MANIFEST.MF", b"Manifest-Version: 1.0\r\nCreated-By: nyrqis\r\n", zipfile.ZIP_STORED),
        ]
        for name, payload, method in entries:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = method
            info.external_attr = 0
            zf.writestr(info, payload, compress_type=method, compresslevel=9)
    return buffer.getvalue()


def main() -> int:
    dex_bytes = build_dex()
    apk_bytes = build_apk(dex_bytes)
    dex_sha = hashlib.sha256(dex_bytes).hexdigest()
    apk_sha = hashlib.sha256(apk_bytes).hexdigest()

    if "--print-hashes" in sys.argv:
        print(f"dex {len(dex_bytes)} {dex_sha}")
        print(f"apk {len(apk_bytes)} {apk_sha}")
        return 0

    if EXPECTED_DEX_SHA256 != "PLACEHOLDER_DEX" and dex_sha != EXPECTED_DEX_SHA256:
        print(
            f"FAIL: classes_apk.dex changed: {len(dex_bytes)} bytes, sha256 {dex_sha}, "
            f"expected {EXPECTED_DEX_SHA256}",
            file=sys.stderr,
        )
        return 1
    if EXPECTED_APK_SHA256 != "PLACEHOLDER_APK" and apk_sha != EXPECTED_APK_SHA256:
        print(
            f"FAIL: hello.apk changed: {len(apk_bytes)} bytes, sha256 {apk_sha}, "
            f"expected {EXPECTED_APK_SHA256}",
            file=sys.stderr,
        )
        return 1

    DEX_OUT.write_bytes(dex_bytes)
    APK_OUT.write_bytes(apk_bytes)
    print(f"wrote {DEX_OUT} ({len(dex_bytes)} bytes, sha256 {dex_sha})")
    print(f"wrote {APK_OUT} ({len(apk_bytes)} bytes, sha256 {apk_sha})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
