#!/usr/bin/env python3
"""Produce `assets/boot-logo.rgba` from the official kernel logo image.

The image (`assets/nyrqis-logo.jpeg`) is the lychee mark on a dark backdrop.
This tool crops to the saturated mark, derives alpha from brightness so the
dark backdrop fades into the boot screen colour, and scales the mark to 256
pixels wide with bicubic filtering. The output is R,G,B,A rows, 8 bits each,
with no header. `src/boot_splash.rs` holds the width and height constants.

Run it only when the logo image changes: the asset is committed, and the boot
screen frame (and the ISO digests the boot receipt pins) change with it.
"""

import hashlib
import pathlib
import sys

from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "assets" / "nyrqis-logo.jpeg"
OUT = ROOT / "assets" / "boot-logo.rgba"
TARGET_W = 256
MARGIN = 16
EXPECTED_SHA256 = "585c5b51650255af8deb1f470edacd7edd2bf84d5fba7eabb3ecabb20810ec28"
EXPECTED_SIZE = 290816


def build_asset() -> tuple[bytes, int, int, tuple[int, int, int, int]]:
    image = Image.open(SRC).convert("RGB")
    width, height = image.size
    pixels = image.load()
    min_x, min_y, max_x, max_y = width, height, -1, -1
    for y in range(height):
        for x in range(width):
            r, g, b = pixels[x, y]
            if max(r, g, b) - min(r, g, b) > 40 and max(r, g, b) > 90:
                min_x = min(min_x, x)
                min_y = min(min_y, y)
                max_x = max(max_x, x)
                max_y = max(max_y, y)
    if max_x < 0:
        raise SystemExit("no saturated pixels found: cannot separate the mark")
    min_x = max(0, min_x - MARGIN)
    min_y = max(0, min_y - MARGIN)
    max_x = min(width - 1, max_x + MARGIN)
    max_y = min(height - 1, max_y + MARGIN)
    crop = image.crop((min_x, min_y, max_x + 1, max_y + 1))
    crop_w, crop_h = crop.size
    target_h = max(1, round(crop_h * TARGET_W / crop_w))
    rgba = Image.new("RGBA", (crop_w, crop_h))
    rgba_pixels = rgba.load()
    crop_pixels = crop.load()
    for y in range(crop_h):
        for x in range(crop_w):
            r, g, b = crop_pixels[x, y]
            alpha = min(255, max(r, g, b) * 12 // 10)
            rgba_pixels[x, y] = (r, g, b, alpha)
    scaled = rgba.resize((TARGET_W, target_h), Image.Resampling.BICUBIC)
    data = scaled.tobytes()
    corner = pixels[0, 0]
    return data, TARGET_W, target_h, corner


def main() -> int:
    data, out_w, out_h, corner = build_asset()
    digest = hashlib.sha256(data).hexdigest()
    if EXPECTED_SHA256 == "PLACEHOLDER":
        print(
            f"rgba {len(data)} {digest} {out_w}x{out_h} corner="
            f"#{corner[0]:02X}{corner[1]:02X}{corner[2]:02X}"
        )
        return 0
    if len(data) != EXPECTED_SIZE or digest != EXPECTED_SHA256:
        print(
            f"FAIL: boot-logo.rgba changed: {len(data)} bytes, sha256 {digest}, "
            f"expected {EXPECTED_SIZE} bytes {EXPECTED_SHA256}",
            file=sys.stderr,
        )
        return 1
    OUT.write_bytes(data)
    print(f"wrote {OUT} ({len(data)} bytes, {out_w}x{out_h}, sha256 {digest})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
