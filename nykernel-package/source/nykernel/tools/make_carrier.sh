#!/usr/bin/env bash
#
# make_carrier.sh -- the ADR-0014 chain's AUTHENTICATED half, signer
# side, with the one-hop RFC 5280 chain the stub's walk enforces:
#
#   ROOT  (self-signed anchor, CA:TRUE critical, keyCertSign critical)
#     -- issues once on first build, stable for the machine -->
#   LEAF  (key + cert SIGNED BY THE ROOT, CA:FALSE, digitalSignature
#          critical)
#     -- signs the kernel image into the carrier -->
#   CARRIER (detached, attrless PKCS#7 SignedData embedding the LEAF
#          cert; the ROOT cert rides in trusted-root.der inside the
#          stub)
#
# The stub's chain walk (uefi/src/trust.rs) verifies the carrier's
# embedded LEAF cert under the embedded ROOT's key, so a NEW leaf (or
# leaf key) validates after a stub rebuild with no anchor change --
# the anchor pins the issuer, not every signer.
#
# Outputs, all regenerated every run except the three key/cert files
# (root key+cert, leaf key; the leaf CERT is dependent state, repaired
# like the root's):
#
#     uefi/src/trusted-root.der  the ROOT anchor certificate as DER
#     uefi/src/carrier.der       openssl cms -sign -binary -noattr
#                                -outform DER over the kernel image,
#                                signed by the LEAF
#     uefi/src/carrier-neg-*.der FIVE negative carriers, one per
#                                refusal shape the stub must stay
#                                able to produce (below), each one
#                                main.rs must REFUSE at boot and
#                                tools/verify_carrier.sh must refuse
#                                on the host
#
# The negatives (names match main.rs's expected-refusal markers):
#   carrier-neg-digest.der    signed over a one-byte-different copy of
#                             the kernel image
#   carrier-neg-anchor.der    signed by a stray SELF-SIGNED key+cert
#                             pair generated here (unanchored: no
#                             chain from it to the root)
#   carrier-neg-sid.der       the GOOD carrier with ONE byte of the
#                             SignerInfo's issuerAndSerial serialNumber
#                             DER-precisely flipped
#                             (tools/patch_carrier_negatives.py)
#   carrier-neg-attrs.der     same leaf, but signed WITH signingTime
#                             attrs (no -noattr)
#   carrier-neg-detached.der  same leaf, but attached (-nodetach: the
#                             carrier embeds its own eContent)
#
# Usage: ./tools/make_carrier.sh <kernel-elf> <carrier.der-out> <trusted-root.der-out>
#
# The carrier itself stays deterministic for signer key + content
# (PKCS#1 v1.5 carries no randomness and -noattr removes signingTime),
# so include_bytes!-ed rebuilds track the kernel image exactly. A
# fresh checkout has no keys: the FIRST build generates root + leaf.

set -euo pipefail
# Anchor at the PACKAGED KERNEL ROOT from any caller (the same pattern
# tools/qemu_uefi_boot_test.sh uses): the artifact paths passed in are
# always kernel-root-relative (target/kernel.elf, uefi/src/carrier.der).
cd "$(dirname "$0")/.."

# Git Bash and MSYS2 rewrite any argument that LOOKS like a POSIX path into a
# Windows path before a native program sees it. openssl's distinguished name
# (`-subj /CN=.../OU=...`) is exactly that shape and is NOT a path, so under
# the default rewrite it arrives as `C:/Users/.../CN=Nyrqis dev trust anchor/...`
# and openssl refuses with "subject name is expected to be in the format
# /type0=value0/...". MSYS2_ARG_CONV_EXCL is the runtime's own opt-out (the
# MSYS_NO_PATHCONV spelling is Git-for-Windows-only), so this one switch covers
# both shells; it is unknown to a Linux shell, where it is simply inert, and
# every real path this script passes is already spelled the way the receiving
# program needs it.
export MSYS2_ARG_CONV_EXCL='*'

if [[ $# -ne 3 ]]; then
    echo "usage: $0 <kernel-elf> <carrier.der-out> <trusted-root.der-out>"
    exit 1
fi
KERNEL="$1"; CARRIER_OUT="$2"; ROOT_OUT="$3"

if ! command -v openssl >/dev/null 2>&1; then
    echo "make_carrier.sh: no openssl on PATH (the signer side is openssl, the stub side is hand-rolled; ADR-0014 needs the real algorithm on at least one side)"
    exit 1
fi
if [[ ! -s "$KERNEL" ]]; then
    echo "make_carrier.sh: kernel image missing or empty: $KERNEL"
    exit 1
fi

mkdir -p uefi/tools/trust
ROOT_KEY=uefi/tools/trust/carrier-dev-key.pem
ROOT_CRT=uefi/tools/trust/carrier-dev-cert.pem
LEAF_KEY=uefi/tools/trust/carrier-dev-leaf-key.pem
LEAF_CSR=uefi/tools/trust/carrier-dev-leaf.csr
LEAF_CRT=uefi/tools/trust/carrier-dev-leaf-cert.pem
STRAY_KEY=uefi/tools/trust/carrier-neg-stray-key.pem
STRAY_CRT=uefi/tools/trust/carrier-neg-stray-cert.pem

mod_of_key() { openssl rsa -in "$1" -noout -modulus 2>/dev/null; }
mod_of_cert() { openssl x509 -in "$1" -noout -modulus 2>/dev/null; }

# ---- the ROOT anchor: generated once, stable for the machine ----
if [[ ! -s "$ROOT_KEY" ]]; then
    echo "==> generating the dev RSA-2048 ROOT key (uefi/tools/trust/carrier-dev-key.pem)"
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -pkeyopt rsa_keygen_pubexp:65537 -out "$ROOT_KEY"
fi
# Dependent state, repaired whenever missing or key-mismatched
# (half-cleared tools dir).
if [[ ! -s "$ROOT_CRT" ]] || [[ "$(mod_of_cert "$ROOT_CRT")" != "$(mod_of_key "$ROOT_KEY")" ]]; then
    echo "==> generating the self-signed ROOT anchor certificate (uefi/tools/trust/carrier-dev-cert.pem)"
    openssl req -new -x509 -key "$ROOT_KEY" -sha256 -days 3650 \
        -subj "/CN=Nyrqis dev trust anchor/OU=Nyrqis bringup (not a real CA)" \
        -addext basicConstraints=critical,CA:TRUE \
        -addext keyUsage=critical,keyCertSign,cRLSign \
        -out "$ROOT_CRT"
fi

# ---- the LEAF signer: key + CSR once, cert repaired/issued by the ROOT ----
if [[ ! -s "$LEAF_KEY" ]]; then
    echo "==> generating the dev RSA-2048 LEAF key (uefi/tools/trust/carrier-dev-leaf-key.pem)"
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -pkeyopt rsa_keygen_pubexp:65537 -out "$LEAF_KEY"
fi
if [[ ! -s "$LEAF_CSR" ]]; then
    echo "==> generating the LEAF CSR"
    openssl req -new -key "$LEAF_KEY" -sha256 \
        -subj "/CN=Nyrqis dev carrier leaf/OU=Nyrqis bringup" -out "$LEAF_CSR"
fi
# The leaf CERT is dependent state: missing or belonging to a
# different key than the one on disk -> re-issue FROM the root. Its
# extensions are the exact shape the stub's leaf walk vets
# (basicConstraints present-with-CA:FALSE, keyUsage critical
# digitalSignature); no pathLen, no CA contradiction.
if [[ ! -s "$LEAF_CRT" ]] || [[ "$(mod_of_cert "$LEAF_CRT")" != "$(mod_of_key "$LEAF_KEY")" ]]; then
    echo "==> issuing the LEAF certificate signed by the ROOT"
    # The extensions go through a REAL file: `-extfile <(printf ...)` hands a
    # native openssl a /dev/fd/N path, which only the MSYS/Cygwin builds of
    # openssl can open -- on Windows the command dies with
    # "Error opening: /dev/fd/63" before any certificate exists.
    printf 'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nsubjectKeyIdentifier=hash\n' > "$LEAF_CRT.ext"
    openssl x509 -req -in "$LEAF_CSR" -CA "$ROOT_CRT" -CAkey "$ROOT_KEY" \
        -CAcreateserial -sha256 -days 3650 \
        -extfile "$LEAF_CRT.ext" \
        -out "$LEAF_CRT"
    rm -f "$LEAF_CRT.ext"
fi

openssl x509 -in "$ROOT_CRT" -outform DER -out "$ROOT_OUT"

# ---- the GOOD carrier: leaf-signed, detached, attrless ----
echo "==> signing the GOOD carrier with the LEAF (detached, noattr, sha256) over $KERNEL"
openssl cms -sign -binary -md sha256 -noattr \
    -in "$KERNEL" -signer "$LEAF_CRT" -inkey "$LEAF_KEY" \
    -outform DER -out "$CARRIER_OUT"
# The verified payload goes to a real file and is dropped: `-out /dev/null`
# makes a NATIVE openssl fail with "Can't open /dev/null for writing" (there is
# no such device outside an MSYS/Cygwin runtime), and the shell's own
# `>/dev/null` on the next line is bash's, which is fine.
CARRIER_VERIFY_OUT=uefi/tools/trust/.carrier-verify.bin
openssl cms -verify -noverify -binary \
    -in "$CARRIER_OUT" -inform DER -content "$KERNEL" \
    -out "$CARRIER_VERIFY_OUT" >/dev/null
rm -f "$CARRIER_VERIFY_OUT"

# ---- the negative carriers ----
# neg-anchor: a stray pair whose cert is a legal self-signed one --
# openssl signs it fine, the stub must refuse it for the CHAIN (no
# path from the stray to the embedded root).
if [[ ! -s "$STRAY_KEY" ]]; then
    echo "==> generating the NEGATIVE-ONLY stray key (uefi/tools/trust/carrier-neg-stray-key.pem)"
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -pkeyopt rsa_keygen_pubexp:65537 -out "$STRAY_KEY"
fi
if [[ ! -s "$STRAY_CRT" ]] || [[ "$(mod_of_cert "$STRAY_CRT")" != "$(mod_of_key "$STRAY_KEY")" ]]; then
    echo "==> generating the stray NEGATIVE-ONLY self-signed certificate"
    openssl req -new -x509 -key "$STRAY_KEY" -sha256 -days 3650 \
        -subj "/CN=Nyrqis dev NEGATIVE-ONLY stray anchor (never trust)/OU=Nyrqis bringup" \
        -addext basicConstraints=critical,CA:TRUE \
        -addext keyUsage=critical,keyCertSign,cRLSign \
        -out "$STRAY_CRT"
fi
# build.sh composes the stray's To-Be-Signed hash dbx blob from a DER form
# of this certificate, and only the PEM was generated here: on a fresh tree
# (no trust/ directory) build.sh died with FileNotFoundError on
# carrier-neg-stray-cert.der, so a checkout could not be built from nothing.
# Derived here, from the PEM that was just ensured, and re-derived whenever
# the PEM is newer than the DER.
STRAY_DER=uefi/tools/trust/carrier-neg-stray-cert.der
if [[ ! -s "$STRAY_DER" ]] || [[ "$STRAY_CRT" -nt "$STRAY_DER" ]]; then
    echo "==> exporting the stray certificate in DER (uefi/tools/trust/carrier-neg-stray-cert.der)"
    openssl x509 -in "$STRAY_CRT" -outform DER -out "$STRAY_DER"
fi
echo "==> signing the neg-anchor negative carrier with the STRAY pair"
openssl cms -sign -binary -md sha256 -noattr \
    -in "$KERNEL" -signer "$STRAY_CRT" -inkey "$STRAY_KEY" \
    -outform DER -out uefi/src/carrier-neg-anchor.der

# neg-digest: same leaf, but the content differs from the kernel by
# one bit -- the signature is honestly made over the WRONG bytes.
python3 tools/patch_carrier_negatives.py flip-content "$KERNEL" uefi/tools/trust/carrier-neg-flipcontent.bin
echo "==> signing the neg-digest negative carrier over the flipped content"
openssl cms -sign -binary -md sha256 -noattr \
    -in uefi/tools/trust/carrier-neg-flipcontent.bin \
    -signer "$LEAF_CRT" -inkey "$LEAF_KEY" \
    -outform DER -out uefi/src/carrier-neg-digest.der

# neg-sid: the GOOD carrier with one serialNumber byte flipped
# (byte surgery on the real carrier, DER-structurally located).
python3 tools/patch_carrier_negatives.py mutate-sid-serial "$CARRIER_OUT" uefi/src/carrier-neg-sid.der

# neg-attrs: signed WITH signingTime attrs -- a carrier shape the
# stub refuses before it ever reaches a key.
#
# openssl writes signingTime from the CLOCK here and offers no way to pin it
# (SOURCE_DATE_EPOCH is ignored -- measured: two signings a second apart gave
# fe5798a7 and 6daad1b8). This fixture is part of the stub's include_bytes!, so
# an unpinned signingTime changed the stub -- and the UEFI disc -- on every
# build, and the disc only reproduced until the next kernel edit.
#
# It is PINNED now, not cached: openssl signs it, then
# tools/pin_carrier_signing_time.py rewrites the one UTCTime to a fixed instant
# and RE-SIGNS the patched attrs with the same leaf key. Every other byte was
# already a function of the kernel and the key, so the fixture is too: no
# cache, no stamp-keyed state, and a rebuild of the same tree gives the same
# carrier and the same UEFI disc. The pinned carrier is a GENUINE signature
# (the tool proves it with openssl cms -verify) that the stub must refuse for
# having signedAttrs at all -- its own named refusal.
NEG_ATTRS_STAMP=uefi/tools/trust/carrier-neg-attrs.kernel
KERNEL_NOW_SHA="$(sha256sum "$KERNEL" | cut -d' ' -f1)"
echo "==> signing the neg-attrs negative carrier (WITH signingTime attrs, pinned)"
openssl cms -sign -binary -md sha256 -in "$KERNEL" -signer "$LEAF_CRT" -inkey "$LEAF_KEY" -outform DER -out uefi/src/carrier-neg-attrs.der
python3 tools/pin_carrier_signing_time.py uefi/src/carrier-neg-attrs.der "$LEAF_KEY" "$KERNEL" 260101000000Z
# The stamp now records WHICH KERNEL the fixture was pinned over. It is a
# receipt, not a cache key: the fixture is rewritten on every run.
echo "$KERNEL_NOW_SHA" > "$NEG_ATTRS_STAMP"

# neg-detached: attached carrier -- the payload rides INSIDE the
# carrier's eContent, exactly the shape the stub refuses (the stub
# verifies its OWN copy of the bytes).
echo "==> signing the neg-detached negative carrier (attached, -nodetach)"
openssl cms -sign -binary -md sha256 -noattr -nodetach \
    -in "$KERNEL" -signer "$LEAF_CRT" -inkey "$LEAF_KEY" \
    -outform DER -out uefi/src/carrier-neg-detached.der

# ---- the VALIDITY-WINDOW negatives (the ADR-0014 expiry gate's
#      every-boot controls): two certificates SIGNED BY THE REAL ROOT
#      over the REAL leaf key, whose windows lie entirely outside any
#      plausible firmware clock. Their chains verify genuinely, so the
#      WINDOW gate is the only thing between each and a load:
#      neg-window-expired must refuse at its notAfter (1990..2020,
#      UTCTime), neg-window-future at its notBefore (2400..2500,
#      GeneralizedTime -- RFC 5280's beyond-2049 encoding). Each
#      certificate is issued over a FRESH, WIPED throwaway CA
#      database with explicit -startdate/-enddate, so the bytes are
#      deterministic run to run (today's date rides along in NOTHING
#      the stub parses; openssl cms itself adds no randomness under
#      -noattr, and the signature is bare PKCS#1 v1.5).
NEGWIN_DB=uefi/tools/trust/negwin-db
NEGWIN_CNF=uefi/tools/trust/negwin-ca.cnf
NEGWIN_EXT=uefi/tools/trust/negwin-ext.cnf
mkdir -p "$NEGWIN_DB"
# The CA config names its files ABSOLUTELY, and MSYS translates only
# command-line arguments -- a path INSIDE a config file reaches openssl
# untouched. So the form written here has to be one openssl can open: plain
# `pwd` gives /c/Users/... (an MSYS spelling a native Windows openssl cannot
# resolve), while `pwd -W` gives C:/Users/... A Linux shell has no -W, so the
# fallback keeps the Linux behaviour byte-identical.
TREE_ABS="$(pwd)"
if TREE_ABS_W="$(pwd -W 2>/dev/null)" && [[ -n "$TREE_ABS_W" ]]; then
    TREE_ABS="$TREE_ABS_W"
fi
cat > "$NEGWIN_CNF" <<EOF
[ca]
default_ca = CA_default
[CA_default]
certificate = $TREE_ABS/$ROOT_CRT
private_key = $TREE_ABS/$ROOT_KEY
new_certs_dir = $TREE_ABS/$NEGWIN_DB
database = $TREE_ABS/$NEGWIN_DB/index
serial = $TREE_ABS/$NEGWIN_DB/serial
default_md = sha256
default_days = 3650
policy = policy_any
unique_subject = no
copy_extensions = none
[policy_any]
commonName = supplied
EOF
cat > "$NEGWIN_EXT" <<'EOF'
[ext_leaf]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature
subjectKeyIdentifier = hash
EOF
issue_window_leaf() { # <out.crt> <startdate> <enddate>
    rm -f "$NEGWIN_DB/index"* "$NEGWIN_DB/serial"* "$NEGWIN_DB"/*.pem
    : > "$NEGWIN_DB/index"
    echo 1000 > "$NEGWIN_DB/serial"
    openssl ca -batch -config "$NEGWIN_CNF" -in "$LEAF_CSR" \
        -extfile "$NEGWIN_EXT" -extensions ext_leaf \
        -startdate "$2" -enddate "$3" -notext -out "$1"
}
echo "==> issuing the EXPIRED window leaf (1990..2020, real root, real leaf key)"
issue_window_leaf uefi/tools/trust/carrier-neg-window-expired.crt \
    19900101000000Z 20200101000000Z
echo "==> issuing the NOT-YET-VALID window leaf (2400..2500)"
issue_window_leaf uefi/tools/trust/carrier-neg-window-future.crt \
    24000101000000Z 25000101000000Z
echo "==> signing the neg-window-expired negative carrier over the real kernel"
openssl cms -sign -binary -md sha256 -noattr \
    -in "$KERNEL" -signer uefi/tools/trust/carrier-neg-window-expired.crt -inkey "$LEAF_KEY" \
    -outform DER -out uefi/src/carrier-neg-window-expired.der
echo "==> signing the neg-window-future negative carrier over the real kernel"
openssl cms -sign -binary -md sha256 -noattr \
    -in "$KERNEL" -signer uefi/tools/trust/carrier-neg-window-future.crt -inkey "$LEAF_KEY" \
    -outform DER -out uefi/src/carrier-neg-window-future.der

# ---- the dbx revocation gate's every-boot controls: GENERATED EFI
#      signature-list blobs (the shape the firmware's own dbx
#      variable carries), each revoking the chain the walk itself
#      verifies -- the signer by BYTE, the signer by issuer+serial
#      (a re-key: a certificate RE-ISSUED by the same root with the
#      SAME serial over a DIFFERENT key, the exact attack the pair
#      rule exists for), and the anchor by BYTE.
# The re-key's serial must BYTE-EQUAL the real signer certificate's,
# so the real serial is read straight out of the good carrier's
# SignerIdentifier (tools/patch_carrier_negatives.py).
echo "==> building the dbx negative blobs (signer-byte / re-key pair / anchor-byte)"
LEAF_SERIAL_HEX=$(python3 tools/patch_carrier_negatives.py print-sid-serial-hex "$CARRIER_OUT")
rm -f "$NEGWIN_DB/index"* "$NEGWIN_DB/serial"* "$NEGWIN_DB"/*.pem
: > "$NEGWIN_DB/index"
# The serial file (hex, one line) is how a re-key certificate is
# forced onto the signer's serial: `openssl ca` reads its value for
# the issuance in progress.
echo "$LEAF_SERIAL_HEX" > "$NEGWIN_DB/serial"
# Same fixed window as the MOK leaf: this certificate is re-issued on every
# build, and a notBefore taken from the clock would change
# dbx-neg-signer-pair.der -- another include_bytes! input -- per build.
openssl ca -batch -config "$NEGWIN_CNF" -in "$LEAF_CSR" \
    -extfile "$NEGWIN_EXT" -extensions ext_leaf -notext \
    -startdate 200101000000Z -enddate 491231235959Z \
    -out uefi/tools/trust/carrier-neg-rekey.crt
openssl x509 -in uefi/tools/trust/carrier-neg-rekey.crt -outform DER \
    -out uefi/tools/trust/carrier-neg-rekey.der
python3 tools/patch_carrier_negatives.py make-dbx-siglist \
    uefi/tools/trust/carrier-neg-rekey.der uefi/src/dbx-neg-signer-pair.der
openssl x509 -in "$LEAF_CRT" -outform DER -out uefi/tools/trust/carrier-leafcert.der
python3 tools/patch_carrier_negatives.py make-dbx-siglist \
    uefi/tools/trust/carrier-leafcert.der uefi/src/dbx-neg-signer-byte.der
python3 tools/patch_carrier_negatives.py make-dbx-siglist \
    "$ROOT_OUT" uefi/src/dbx-neg-anchor-byte.der
# And the same two chains BY To-Be-Signed HASH: EFI_CERT_X509_SHA256
# entries (EFI_TIME + SHA-256(TBS)), the hash-typed revocation form
# real-world Microsoft dbx updates use for revoked CAs. Revoked as of
# 2020-01-01, so any boot clock after that date refuses.
echo "==> building the dbx hash-typed negative blobs (signer-tbs / anchor-tbs)"
python3 tools/patch_carrier_negatives.py make-dbx-hashlist \
    uefi/tools/trust/carrier-leafcert.der 2020 uefi/src/dbx-neg-signer-hash.der
python3 tools/patch_carrier_negatives.py make-dbx-hashlist \
    "$ROOT_OUT" 2020 uefi/src/dbx-neg-anchor-hash.der

# ---- the MOK path's control material (the ADR-0014 chain's OPTIONAL
#      user enrollment reading, mok.rs): a second, INDEPENDENT one-hop
#      chain (MOK CA -> MOK leaf) the built-in pin does NOT know, a
#      carrier the MOK leaf signs over the SAME kernel bytes, and the
#      MokList blobs the controls run against:
#     moklist-pos.der        the MOK CA wrapped in an X.509
#                            EFI_SIGNATURE_LIST -- the enrollment
#                            shape shim's MokManager writes; the walk
#                            hands this entry to the carrier as an
#                            ADDITIONAL anchor
#     moklist-neg-stranger.der  the REAL embedded root wrapped the same
#                            way -- a MokList whose entries are
#                            strangers to the MOK chain must anchor
#                            NOTHING the MOK carrier needs
#     dbx-neg-mok-hash.der   the MOK leaf's TBS hash as an X.509-SHA256
#                            dbx entry -- the revocation gate must
#                            cover MOK-anchored chains too
MOK_CA_KEY=uefi/tools/trust/mok-dev-key.pem
MOK_CA_CRT=uefi/tools/trust/mok-dev-cert.pem
MOK_LEAF_KEY=uefi/tools/trust/mok-dev-leaf-key.pem
MOK_LEAF_CSR=uefi/tools/trust/mok-dev-leaf.csr
if [[ ! -s "$MOK_CA_KEY" ]]; then
    echo "==> generating the MOK CA key (uefi/tools/trust/mok-dev-key.pem)"
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -pkeyopt rsa_keygen_pubexp:65537 -out "$MOK_CA_KEY"
fi
if [[ ! -s "$MOK_CA_CRT" ]] || [[ "$(mod_of_cert "$MOK_CA_CRT")" != "$(mod_of_key "$MOK_CA_KEY")" ]]; then
    echo "==> generating the MOK CA certificate (uefi/tools/trust/mok-dev-cert.pem)"
    openssl req -new -x509 -key "$MOK_CA_KEY" -sha256 -days 3650 \
        -subj "/CN=Nyrqis dev MOK enrollment anchor/OU=Nyrqis bringup" \
        -addext basicConstraints=critical,CA:TRUE \
        -addext keyUsage=critical,keyCertSign,cRLSign \
        -out "$MOK_CA_CRT"
fi
if [[ ! -s "$MOK_LEAF_KEY" ]]; then
    echo "==> generating the MOK LEAF key (uefi/tools/trust/mok-dev-leaf-key.pem)"
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -pkeyopt rsa_keygen_pubexp:65537 -out "$MOK_LEAF_KEY"
fi
if [[ ! -s "$MOK_LEAF_CSR" ]]; then
    echo "==> generating the MOK LEAF CSR"
    openssl req -new -key "$MOK_LEAF_KEY" -sha256 \
        -subj "/CN=Nyrqis dev MOK carrier leaf/OU=Nyrqis bringup" -out "$MOK_LEAF_CSR"
fi
# MOK leaf cert: issued by the MOK CA the same way the real leaf is
# (v3, critical digitalSignature, CA:FALSE). openssl ca's -cert/-keyfile
# options override the config's CA pair (which points at the real
# root), so the throwaway DB's header stays the real chain's and the
# issuer comes from the MOK CA; a fresh serial file (2000) keeps MOK
# issuances distinct.
: > "$NEGWIN_DB/index"
echo 2000 > "$NEGWIN_DB/serial"
echo "==> issuing the MOK LEAF certificate signed by the MOK CA"
# This leaf is re-issued on EVERY build, so its validity window must not be
# "now": openssl ca would stamp notBefore from the clock, which changes
# mok-dev-leaf-cert.der, then mok-carrier.der, then the stub that
# `include_bytes!`s it, and finally the UEFI disc -- on every kernel build,
# even when the kernel bytes are identical. Measured 2026-12-02: one build.sh
# moved notBefore 07:51:40 -> 07:53:22, mok-carrier.der 93bde137 -> 782ac6df,
# with the kernel unchanged at 17af2eed.
#
# So the window is a FIXED literal, not a variable clock: every build issues
# the same certificate and the carriers stay byte-identical. It is deliberately
# wide, because a boot clock outside it fails verification ("the leaf's validity
# window does not include the boot clock", which is exactly how this was caught):
# 2000-01-01 to 2049-12-31 covers any plausible firmware clock. It cannot be
# derived from SOURCE_DATE_EPOCH here -- build.sh exports that as 946684800
# (2000-01-01, chosen for PE timestamps), and a window starting there expired
# in 2009. UTCTIME caps the end at 2049; a boot clock past that would need a
# GeneralizedTime end date, so the limit is named rather than left to be found.
openssl ca -batch -config "$NEGWIN_CNF" -in "$MOK_LEAF_CSR" \
    -extfile "$NEGWIN_EXT" -extensions ext_leaf -notext \
    -startdate 200101000000Z -enddate 491231235959Z \
    -cert "$MOK_CA_CRT" -keyfile "$MOK_CA_KEY" \
    -out uefi/tools/trust/mok-dev-leaf-cert.crt
openssl x509 -in uefi/tools/trust/mok-dev-leaf-cert.crt -outform DER \
    -out uefi/tools/trust/mok-dev-leaf-cert.der

echo "==> signing the MOK carrier with the MOK LEAF (detached, noattr, sha256) over $KERNEL"
openssl cms -sign -binary -md sha256 -noattr \
    -in "$KERNEL" -signer uefi/tools/trust/mok-dev-leaf-cert.crt -inkey "$MOK_LEAF_KEY" \
    -outform DER -out uefi/src/mok-carrier.der
openssl cms -verify -noverify -binary \
    -in uefi/src/mok-carrier.der -inform DER -content "$KERNEL" \
    -out "$CARRIER_VERIFY_OUT" >/dev/null
rm -f "$CARRIER_VERIFY_OUT"
openssl x509 -in "$MOK_CA_CRT" -outform DER -out uefi/tools/trust/mok-dev-cert.der
python3 tools/patch_carrier_negatives.py make-dbx-siglist \
    uefi/tools/trust/mok-dev-cert.der uefi/src/moklist-pos.der
python3 tools/patch_carrier_negatives.py make-dbx-siglist \
    "$ROOT_OUT" uefi/src/moklist-neg-stranger.der
python3 tools/patch_carrier_negatives.py make-dbx-hashlist \
    uefi/tools/trust/mok-dev-leaf-cert.der 2020 uefi/src/dbx-neg-mok-hash.der

echo "==> make_carrier.sh: GOOD carrier self-check via openssl cms -verify PASS ($(stat -c%s "$CARRIER_OUT") carrier bytes, $(stat -c%s "$ROOT_OUT") root bytes); negatives written (anchor/digest/sid/attrs/detached/window-expired/window-future) + dbx blobs (signer-byte/re-key-pair/anchor-byte/signer-hash/anchor-hash) -- tools/verify_carrier.sh proves each refusing"
