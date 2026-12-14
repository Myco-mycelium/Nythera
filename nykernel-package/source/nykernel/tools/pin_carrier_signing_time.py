#!/usr/bin/env python3
"""Pin a PKCS#7 carrier's signingTime, and re-sign it, so the bytes are fixed.

WHY. `openssl cms -sign` writes the `signingTime` attribute from the CLOCK and
has no option to stop it (measured: two signings a second apart gave different
fixtures), and SOURCE_DATE_EPOCH is ignored for that attribute. The stub
`include_bytes!`s `uefi/src/carrier-neg-attrs.der`, so an unpinned signingTime
changed the stub -- and therefore the UEFI disc -- on every build, and the
disc only reproduced while nobody touched the kernel.

HOW. The certificate, the signed attributes' structure and the RSA PKCS#1 v1.5
signature are all deterministic for fixed inputs. Only the 13 UTCTime bytes
are not. So this tool does exactly three things:

  1. walks the DER to the SignerInfo's `signedAttrs` ([0] IMPLICIT) and the
     `signature` OCTET STRING;
  2. overwrites the first UTCTime inside `signedAttrs` (the signingTime value,
     same 13-byte length, so no length field moves) with a FIXED instant;
  3. re-signs the patched `signedAttrs` with the leaf key -- the signature is
     over the DER SET OF encoding, which is the [0] content with its tag byte
     changed to 0x31 -- and writes it into the existing OCTET STRING.

The result is a GENUINELY signed carrier: `openssl cms -verify` accepts it.
The stub refuses it because the attrs are PRESENT (that is the refusal this
fixture exists to control), not because the signature is broken.

Usage:
    pin_carrier_signing_time.py <carrier.der> <leaf-key.pem> <content> <UTCTime>

<UTCTime> is the 13-byte DER form, e.g. 260101000000Z (2026-01-01T00:00:00Z).
"""

import hashlib
import os
import subprocess
import sys
import tempfile

SET_OF = 0x31
IMPLICIT_0 = 0xA0
OCTET_STRING = 0x04
UTCTIME = 0x17


class Der:
    """One DER TLV: tag, and the offsets its neighbours need."""

    def __init__(self, buf, start):
        self.start = start
        first = buf[start]
        second = buf[start + 1]
        self.tag = first
        if second & 0x80:
            count = second & 0x7F
            if count == 0 or count > 4:
                raise ValueError("unsupported DER length at %d" % start)
            self.len = int.from_bytes(buf[start + 2:start + 2 + count], "big")
            self.hdr = 2 + count
        else:
            self.len = second
            self.hdr = 2
        self.content = start + self.hdr
        self.end = self.content + self.len

    def children(self, buf):
        out = []
        off = self.content
        while off < self.end:
            child = Der(buf, off)
            if child.end > self.end:
                raise ValueError("child overruns parent at %d" % off)
            out.append(child)
            off = child.end
        return out


def first_tlv(buf, start, end, tag, length=None):
    """Offset of the first TLV with `tag` inside [start, end), recursing into
    constructed encodings -- signingTime sits two levels down, inside
    Attribute's SET OF values, not at the signedAttrs' own level."""
    off = start
    while off < end:
        node = Der(buf, off)
        if node.tag == tag and (length is None or node.len == length):
            return node.content
        if node.tag & 0x20:
            found = first_tlv(buf, node.content, min(node.end, end), tag, length)
            if found is not None:
                return found
        off = node.end
    return None


def deref(buf, path):
    node = Der(buf, 0)
    for index in path:
        node = node.children(buf)[index]
    return node


def main(argv):
    if len(argv) != 5:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    carrier, key, content, utctime = argv[1], argv[2], argv[3], argv[4]
    if len(utctime.encode()) != 13:
        print("pin_carrier_signing_time: UTCTime must be 13 bytes, got %r" % utctime,
              file=sys.stderr)
        return 2

    buf = bytearray(open(carrier, "rb").read())

    # ContentInfo (SEQUENCE: OID, [0] EXPLICIT) -> SignedData (SEQUENCE:
    # version, digestAlgorithms, encapContentInfo, certificates [0],
    # signerInfos SET) -> the SET's first SignerInfo (SEQUENCE).
    signer_info = deref(buf, [1, 0, 4, 0])
    if signer_info.tag != 0x30:
        raise ValueError("signerInfos' first element is not a SEQUENCE")
    fields = signer_info.children(buf)

    attrs = next((f for f in fields if f.tag == IMPLICIT_0), None)
    signature = next((f for f in fields if f.tag == OCTET_STRING), None)
    if attrs is None:
        print("pin_carrier_signing_time: no signedAttrs -- sign WITHOUT -noattr first",
              file=sys.stderr)
        return 1
    if signature is None:
        print("pin_carrier_signing_time: no signature OCTET STRING", file=sys.stderr)
        return 1

    # The signingTime value is the first UTCTime inside signedAttrs (the other
    # attrs are OIDs and an OCTET STRING; the certificate is not in here).
    time_off = first_tlv(buf, attrs.content, attrs.end, UTCTIME, 13)
    if time_off is None:
        print("pin_carrier_signing_time: no 13-byte UTCTime in signedAttrs",
              file=sys.stderr)
        return 1
    buf[time_off:time_off + 13] = utctime.encode()

    # What the signature covers: the same bytes with the IMPLICIT [0] tag
    # replaced by the universal SET OF tag (X.690's rule for signedAttrs).
    signed = bytes([SET_OF]) + bytes(buf[attrs.start + 1:attrs.content]) \
        + bytes(buf[attrs.content:attrs.end])
    digest = hashlib.sha256(signed).digest()
    print("pin_carrier_signing_time: signedAttrs %d bytes, sha256 %s, signature %d bytes"
          % (len(signed), digest.hex()[:16], signature.len))

    with tempfile.TemporaryDirectory() as tmp:
        data = os.path.join(tmp, "attrs.bin")
        sig = os.path.join(tmp, "attrs.sig")
        with open(data, "wb") as fh:
            fh.write(signed)
        env = dict(os.environ, MSYS2_ARG_CONV_EXCL="*")
        result = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", key, "-out", sig, data],
            env=env, capture_output=True, text=True)
        if result.returncode != 0:
            print("pin_carrier_signing_time: openssl dgst failed: %s"
                  % (result.stderr.strip() or result.returncode), file=sys.stderr)
            return 1
        new_sig = open(sig, "rb").read()
    if len(new_sig) != signature.len:
        print("pin_carrier_signing_time: signature size changed (%d -> %d); the key "
              "does not match the certificate" % (signature.len, len(new_sig)),
              file=sys.stderr)
        return 1
    buf[signature.content:signature.end] = new_sig
    with open(carrier, "wb") as fh:
        fh.write(buf)

    # The carrier must still be a REAL signature over the patched attrs: the
    # stub refuses it for having attrs at all, so a fixture with a broken
    # signature would pass that control for the wrong reason.
    env = dict(os.environ, MSYS2_ARG_CONV_EXCL="*")
    out = os.path.join(tempfile.gettempdir(), "pin-carrier-verify.bin")
    result = subprocess.run(
        ["openssl", "cms", "-verify", "-noverify", "-binary", "-inform", "DER",
         "-in", carrier, "-content", content, "-out", out],
        env=env, capture_output=True, text=True)
    if os.path.exists(out):
        os.unlink(out)
    if result.returncode != 0:
        print("pin_carrier_signing_time: re-signed carrier does not verify: %s"
              % (result.stderr.strip() or result.returncode), file=sys.stderr)
        return 1
    print("pin_carrier_signing_time: pinned signingTime %s, re-signed with the leaf key, "
          "openssl cms -verify PASS" % utctime)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
