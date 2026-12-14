#!/usr/bin/env python3
"""ppm_to_png.py -- turn a QEMU `screendump` PPM into a PNG a viewer can open.

No third-party modules: the PNG is written with zlib directly. An optional
crop (x0,y0,x1,y1) and integer upscale keep a close-up of the top bar legible
without shipping a screenshot toolchain.

  ppm_to_png.py shot.ppm shot.png [x0,y0,x1,y1] [scale]
"""

import sys
import zlib
import struct


def read_ppm(path):
    with open(path, "rb") as f:
        data = f.read()
    # Header: P6 <w> <h> <max>, whitespace-separated, possibly with comments.
    fields = []
    i = 0
    while len(fields) < 4:
        while i < len(data) and data[i : i + 1].isspace():
            i += 1
        if data[i : i + 1] == b"#":
            while i < len(data) and data[i] != 0x0A:
                i += 1
            continue
        start = i
        while i < len(data) and not data[i : i + 1].isspace():
            i += 1
        fields.append(data[start:i])
    i += 1  # the single whitespace byte before the raster
    magic, w, h, maxv = fields[0], int(fields[1]), int(fields[2]), int(fields[3])
    if magic != b"P6" or maxv != 255:
        raise SystemExit("not an 8-bit binary PPM (P6): %r max %d" % (magic, maxv))
    return w, h, data[i:]


def png(path, w, h, rgb):
    def chunk(tag, body):
        return (
            struct.pack(">I", len(body))
            + tag
            + body
            + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
        )

    raw = bytearray()
    stride = w * 3
    for y in range(h):
        raw.append(0)  # filter: none
        raw += rgb[y * stride : (y + 1) * stride]
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)))
        f.write(chunk(b"IDAT", zlib.compress(bytes(raw), 9)))
        f.write(chunk(b"IEND", b""))


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    src, dst = sys.argv[1], sys.argv[2]
    x0 = y0 = 0
    box = None
    if len(sys.argv) > 3 and sys.argv[3] != "-":
        box = [int(v) for v in sys.argv[3].split(",")]
    scale = int(sys.argv[4]) if len(sys.argv) > 4 else 1
    w, h, pix = read_ppm(src)
    if box:
        x0, y0, x1, y1 = box
        x1, y1 = min(x1, w), min(y1, h)
        cw, ch = x1 - x0, y1 - y0
    else:
        cw, ch = w, h
    out = bytearray()
    for y in range(y0, y0 + ch):
        row = pix[(y * w + x0) * 3 : (y * w + x0 + cw) * 3]
        if scale == 1:
            out += row
        else:
            wide = bytearray()
            for x in range(cw):
                wide += row[x * 3 : x * 3 + 3] * scale
            out += wide * scale
    png(dst, cw * scale, ch * scale, bytes(out))
    print("%s: %dx%d%s -> %s" % (src, cw * scale, ch * scale,
                                  "" if not box else " (from %d,%d)" % (x0, y0), dst))


if __name__ == "__main__":
    main()
