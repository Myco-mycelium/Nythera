#!/usr/bin/env python3
"""Build `userprog/classes_launch.dex` and `userprog/launch.apk`.

The APK holds a compiled binary manifest with a real element tree:

    <manifest package="dev.nyrqis.hello">
      <application>
        <activity android:name=".MainActivity">
          <intent-filter>
            <action android:name="android.intent.action.MAIN"/>
            <category android:name="android.intent.category.LAUNCHER"/>
          </intent-filter>
        </activity>
      </application>
    </manifest>

and a DEX with `Ldev/nyrqis/hello/MainActivity;`:

    <init>()V    calls Object.<init> and returns
    onCreate()I  returns 77

The boot proof parses the manifest tree, resolves the launchable activity
`.MainActivity` to `dev.nyrqis.hello.MainActivity`, turns that into a DEX class
descriptor, instantiates the class and calls `onCreate()`.
"""

import hashlib
import io
import pathlib
import struct
import sys
import zipfile

import make_dex_fixture as dexfix

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEX_OUT = ROOT / "userprog" / "classes_launch.dex"
APK_OUT = ROOT / "userprog" / "launch.apk"

EXPECTED_DEX_SHA256 = "df9dff6d4b7add845e9de59f68c85312220be73fe77b673a945b58a5f8ebc93c"
EXPECTED_DEX_SIZE = 512
EXPECTED_APK_SHA256 = "c03f95e53d7e078139749513c2c2c8b8b83605e71131aeb16a1ae416b09b2e54"
EXPECTED_APK_SIZE = 1020

OBJECT = b"Ljava/lang/Object;"
MAIN = b"Ldev/nyrqis/hello/MainActivity;"
SOURCE = b"Launch.java"


def uleb(value):
    return dexfix.uleb128(value)


def code_item(units, regs, ins, outs):
    item = bytearray(struct.pack("<HHHHII", regs, ins, outs, 0, 0, len(units)))
    for unit in units:
        item += struct.pack("<H", unit)
    return bytes(item)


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


def build_dex() -> bytes:
    strings = [
        OBJECT,
        MAIN,
        SOURCE,
        b"<init>",
        b"onCreate",
        b"I",
        b"V",
    ]
    order, S = dexfix.canonical_string_order(strings)
    descriptors = sorted([OBJECT, MAIN, b"I", b"V"], key=lambda d: S[d])
    TYPES = [S[d] for d in descriptors]
    T = {d: i for i, d in enumerate(descriptors)}

    protos = [(b"I", ()), (b"V", ())]
    protos.sort(key=lambda p: (T[p[0]], tuple(T[x] for x in p[1])))
    proto_index = {proto: i for i, proto in enumerate(protos)}

    method_defs = [
        (OBJECT, b"<init>", (b"V", ())),
        (MAIN, b"<init>", (b"V", ())),
        (MAIN, b"onCreate", (b"I", ())),
    ]
    method_defs.sort(key=lambda m: (T[m[0]], S[m[1]], proto_index[m[2]]))
    M = {(cls, name): i for i, (cls, name, _proto) in enumerate(method_defs)}

    init_units = invoke(0x70, [0], M[(OBJECT, b"<init>")]) + [0x0E]
    create_units = [0x13, 77, 0x0F]  # const/16 v0, 77; return v0
    bodies = {
        (MAIN, b"<init>"): (init_units, 1, 1, 1),
        (MAIN, b"onCreate"): (create_units, 2, 1, 0),
    }

    header_size = 0x70
    string_ids_off = header_size
    type_ids_off = string_ids_off + 4 * len(strings)
    proto_ids_off = type_ids_off + 4 * len(TYPES)
    method_ids_off = proto_ids_off + 12 * len(protos)
    class_defs_off = method_ids_off + 8 * len(method_defs)
    string_data_off = class_defs_off + 32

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
        if (cls, name) not in bodies:
            continue
        units, regs, ins, outs = bodies[(cls, name)]
        item = code_item(units, regs, ins, outs)
        code_items[method_idx] = item
        code_offsets[method_idx] = cursor
        cursor += dexfix.align4(len(item))

    direct = [i for i, (cls, name, _p) in enumerate(method_defs) if cls == MAIN and name == b"<init>"]
    virtual = [i for i, (cls, name, _p) in enumerate(method_defs) if cls == MAIN and name == b"onCreate"]
    data = bytearray([0, 0, len(direct), len(virtual)])
    for members in (direct, virtual):
        previous = 0
        for method_idx in members:
            data += uleb(method_idx - previous)
            data += uleb(0x0001)
            data += uleb(code_offsets[method_idx])
            previous = method_idx
    class_data = bytes(data)
    class_data_off = cursor
    cursor += dexfix.align4(len(class_data))

    map_off = dexfix.align4(cursor)
    map_items = [
        (0x0000, 1, 0),
        (0x0001, len(strings), string_ids_off),
        (0x0002, len(TYPES), type_ids_off),
        (0x0003, len(protos), proto_ids_off),
        (0x0005, len(method_defs), method_ids_off),
        (0x0006, 1, class_defs_off),
        (0x2002, len(strings), string_data_off),
        (0x2001, len(code_items), code_offsets[min(code_offsets)]),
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
    struct.pack_into("<I", header, 88, len(method_defs))
    struct.pack_into("<I", header, 92, method_ids_off)
    struct.pack_into("<I", header, 96, 1)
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
    class_def = struct.pack(
        "<8I",
        T[MAIN],
        0x0001,
        T[OBJECT],
        0,
        S[SOURCE],
        0,
        class_data_off,
        0,
    )

    body = bytearray()
    body += header + string_ids + type_ids + protos_blob + methods_blob + class_def
    assert len(body) == string_data_off
    body += strings_blob
    body += b"\x00" * (code_base - len(body))
    for method_idx in sorted(code_items):
        assert len(body) == code_offsets[method_idx]
        body += code_items[method_idx]
        body += b"\x00" * (dexfix.align4(len(body)) - len(body))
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
RES_XML_START_ELEMENT_TYPE = 0x0102
RES_XML_END_ELEMENT_TYPE = 0x0103
TYPE_STRING = 0x03
NO_INDEX = 0xFFFFFFFF
ANDROID_NS = b"http://schemas.android.com/apk/res/android"


def axml_chunk(chunk_type: int, body: bytes, header_size: int = 8) -> bytes:
    return struct.pack("<HHI", chunk_type, header_size, 8 + len(body)) + body


def build_manifest(package=b"dev.nyrqis.hello") -> bytes:
    strings = [
        b"manifest",
        b"package",
        package,
        b"application",
        b"activity",
        b"android",
        ANDROID_NS,
        b"name",
        b".MainActivity",
        b"intent-filter",
        b"action",
        b"category",
        b"android.intent.action.MAIN",
        b"android.intent.category.LAUNCHER",
    ]
    offsets = []
    data = bytearray()
    for s in strings:
        offsets.append(len(data))
        data += bytes([len(s), len(s)]) + s + b"\x00"
    while len(data) % 4:
        data += b"\x00"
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

    idx = {s: i for i, s in enumerate(strings)}

    def start_element(name, attrs=()):
        attr_blob = b""
        for ns, attr_name, value in attrs:
            attr_blob += struct.pack(
                "<IIIHBBI",
                ns,
                idx[attr_name],
                idx[value],
                8,
                0,
                TYPE_STRING,
                idx[value],
            )
        body = (
            struct.pack("<II", 1, NO_INDEX)
            + struct.pack(
                "<IIHHHHHH",
                NO_INDEX,
                idx[name],
                20,
                20,
                len(attrs),
                0,
                0,
                0,
            )
            + attr_blob
        )
        return axml_chunk(RES_XML_START_ELEMENT_TYPE, body, header_size=16)

    def end_element(name):
        body = struct.pack("<IIII", 1, NO_INDEX, NO_INDEX, idx[name])
        return axml_chunk(RES_XML_END_ELEMENT_TYPE, body, header_size=16)

    ns = idx[ANDROID_NS]
    xml = (
        start_element(b"manifest", [(NO_INDEX, b"package", package)])
        + start_element(b"application")
        + start_element(b"activity", [(ns, b"name", b".MainActivity")])
        + start_element(b"intent-filter")
        + start_element(b"action", [(ns, b"name", b"android.intent.action.MAIN")])
        + end_element(b"action")
        + start_element(b"category", [(ns, b"name", b"android.intent.category.LAUNCHER")])
        + end_element(b"category")
        + end_element(b"intent-filter")
        + end_element(b"activity")
        + end_element(b"application")
        + end_element(b"manifest")
    )
    return struct.pack("<HHI", RES_XML_TYPE, 8, 8 + len(pool) + len(xml)) + pool + xml


def build_apk(dex_bytes: bytes, manifest: bytes) -> bytes:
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
    manifest = build_manifest()
    apk_bytes = build_apk(dex_bytes, manifest)
    dex_sha = hashlib.sha256(dex_bytes).hexdigest()
    apk_sha = hashlib.sha256(apk_bytes).hexdigest()
    if "--print-hashes" in sys.argv:
        print(f"dex {len(dex_bytes)} {dex_sha}")
        print(f"apk {len(apk_bytes)} {apk_sha}")
        return 0
    if EXPECTED_DEX_SHA256 == "PLACEHOLDER":
        print(f"dex {len(dex_bytes)} {dex_sha}")
        print(f"apk {len(apk_bytes)} {apk_sha}")
        return 0
    if len(dex_bytes) != EXPECTED_DEX_SIZE or dex_sha != EXPECTED_DEX_SHA256:
        print(
            f"FAIL: classes_launch.dex changed: {len(dex_bytes)} bytes, sha256 {dex_sha}",
            file=sys.stderr,
        )
        return 1
    if len(apk_bytes) != EXPECTED_APK_SIZE or apk_sha != EXPECTED_APK_SHA256:
        print(
            f"FAIL: launch.apk changed: {len(apk_bytes)} bytes, sha256 {apk_sha}",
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
