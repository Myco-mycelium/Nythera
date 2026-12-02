#!/usr/bin/env bash
#
# live_iso_repro.sh -- prove tools/make_live_iso.sh reproduces its own output on
# THIS host, INCLUDING across a kernel and carrier rebuild, then leave dist/
# exactly as it found it.
#
#   ./tools/live_iso_repro.sh
#   ./tools/live_iso_repro.sh --inject-drift   # prove this check can fail
#
# Why it exists: packaging is byte-reproducible only if every input that changes
# between builds is pinned. Three of those pins live in other tools, not here:
#
#   mtools >= 4.0.24   must honour SOURCE_DATE_EPOCH, or the ESP's directory
#                      timestamps are "now" and the UEFI disc moves per run;
#   rust-lld           must honour SOURCE_DATE_EPOCH, or the stub's PE timestamp
#                      does;
#   make_carrier.sh    must not date the MOK leaf from the clock. It re-issues
#                      that leaf on every build, so a notBefore of "now" changes
#                      mok-carrier.der, then the stub that include_bytes!s it,
#                      then the UEFI disc -- with the kernel bytes untouched.
#
# Reading versions would be a guess about behaviour, so this measures instead:
#
#   1. build the kernel stripped, pack both discs;
#   2. rebuild the kernel AND the carriers, pack both discs again;
#   3. compare every layer between the two packs.
#
# Step 2 is what makes the certificate layer testable: without a rebuild between
# the packs, make_carrier.sh never runs and a re-issuance drift cannot show up.
# A rebuild is also asserted to have actually happened (the MOK leaf's mtime
# must move), so a silently skipped build cannot make the check vacuous.
#
# The two-second gap is not decoration either: mtools stores FAT timestamps in
# 2-second units, so two packs inside one unit would agree even on a host that
# ignores SOURCE_DATE_EPOCH -- passing the very host this exists to catch.
#
# Each difference is attributed, because the fix is different for each: kernel
# (same sources, different image), carrier (the good leaf is back on the clock),
# mok-carrier (the MOK leaf is re-issued from the clock), stub (rust-lld
# timestamp / CodeView GUID, or an incremental relink), ESP (mtools serial or
# entry stamps), ISO only (xorriso volume dates).
#
# dist/ is backed up first and restored from an EXIT trap, then verified with
# cmp and sha256sum -c: this tool packs over the committed artifacts, so a run
# that could leave a repacked disc there would be worse than no check.
#
# Cost: two kernel builds, two packaging runs, roughly four to five minutes.
#
# --inject-drift perturbs the second pack's ESP by one byte before comparing, so
# the FAIL path is demonstrated rather than assumed: a check that has never been
# seen to fail is a check nobody knows still works. It exits 0 when the drift is
# caught, non-zero when it is not.
#
# Exit: 0 every layer matched across the rebuild and dist/ was restored
# byte-for-byte; 1 otherwise.

set -uo pipefail
cd "$(dirname "$0")/.."

# Same toolchain contract as the other disc tools: on Windows this supplies
# xorriso/mtools and the binutils dispatchers; on Linux it is not reached.
if [[ "$(uname -s)" == MINGW* || "$(uname -s)" == MSYS* ]]; then
    # shellcheck disable=SC1091
    source tools/win_toolchain.sh || exit 1
fi

INJECT_DRIFT=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --inject-drift) INJECT_DRIFT=1; shift ;;
        -h|--help) sed -n '2,/^$/p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

PACK=./tools/make_live_iso.sh
KERNEL=target/kernel.elf
MOK_LEAF=uefi/tools/trust/mok-dev-leaf-cert.crt
STUB=uefi/target/x86_64-unknown-uefi/debug/nyrqis_uefi_stub.efi
ESP=target/live-esp.img
BIOS=dist/nyrqis-live.iso
UEFI=dist/nyrqis-live-uefi.iso
WORK=target/live-repro

# The layers compared, in pipeline order: each one feeds the next, so a
# difference is blamed on the first layer that moved.
LAYERS="kernel carrier mok-carrier stub esp bios uefi"
layer_path() {
    case "$1" in
        kernel) echo "$KERNEL" ;;
        carrier) echo uefi/src/carrier.der ;;
        mok-carrier) echo uefi/src/mok-carrier.der ;;
        stub) echo "$STUB" ;;
        esp) echo "$ESP" ;;
        bios) echo "$BIOS" ;;
        uefi) echo "$UEFI" ;;
    esac
}
layer_cause() {
    case "$1" in
        kernel) echo "the same sources built to a different kernel image -- the kernel build itself is not reproducible" ;;
        carrier) echo "the good carrier's bytes moved between builds: its leaf certificate is being dated from the clock again" ;;
        mok-carrier) echo "the MOK carrier moved between builds: make_carrier.sh is re-issuing the MOK leaf with notBefore = now (it pins a fixed 2020-2049 window)" ;;
        stub) echo "rust-lld stamped the PE header from the clock or wrote a random CodeView GUID (SOURCE_DATE_EPOCH, /debug:none), or cargo relinked through an incremental cache (CARGO_INCREMENTAL=0)" ;;
        esp) echo "mtools stamped entries from the clock or drew the FAT volume serial at random (needs SOURCE_DATE_EPOCH from mtools 4.0.24 and mformat -N)" ;;
        bios) echo "xorriso dated the volume from the clock: --modification-date / --set_all_file_dates are not being applied" ;;
        uefi) echo "xorriso dated the volume from the clock: --modification-date / --set_all_file_dates are not being applied" ;;
    esac
}

FAILS=0
ok()  { echo "  OK: $*"; }
bad() { echo "  FAIL: $*"; FAILS=$((FAILS + 1)); }
# A precondition that did not hold is not a check that failed: it means this run
# could not measure what it claims to, so it stops before touching dist/.
refuse() { echo "FAIL: $*"; exit 1; }

sha_of() { sha256sum "$1" 2>/dev/null | cut -d' ' -f1; }

# One "layer hash" line per artifact, so the two packs compare as whole files
# rather than as a dozen hand-written variables.
snapshot() {
    local out="$1" layer
    : > "$out"
    for layer in $LAYERS; do
        printf '%s %s\n' "$layer" "$(sha_of "$(layer_path "$layer")")" >> "$out"
    done
}
snap_field() { awk -v k="$1" '$1 == k {print $2}' "$2"; }

# ---- preconditions -------------------------------------------------------
echo "==> preconditions"
for tool in xorriso mformat mmd mcopy cargo readelf sha256sum stat; do
    command -v "$tool" >/dev/null 2>&1 \
        || refuse "$tool is not on PATH, and make_live_iso.sh needs it (see the toolchain notes there)"
done
[[ -x "$PACK" ]] || refuse "$PACK is not executable"
mkdir -p "$WORK"

# ---- back up dist/ BEFORE the first pack ---------------------------------
for f in "$BIOS" "$BIOS.sha256" "$UEFI" "$UEFI.sha256" dist/nyrqis-live.kernel.sha256 dist/nyrqis-live.boot-receipt.json; do
    [[ -s "$f" ]] || refuse "$f is missing or empty -- run ./tools/make_live_iso.sh once so there is something to restore"
done
BK="$WORK/backup"
rm -rf "$BK"
mkdir -p "$BK"
for f in "$BIOS" "$BIOS.sha256" "$UEFI" "$UEFI.sha256" dist/nyrqis-live.kernel.sha256 dist/nyrqis-live.boot-receipt.json; do
    cp "$f" "$BK/$(basename "$f")" || refuse "could not back up $f into $BK"
done
BEFORE_BIOS="$(sha_of "$BIOS")"
BEFORE_UEFI="$(sha_of "$UEFI")"

# Put the committed artifacts back. Runs on the normal path and from the trap: a
# reproducibility check that can leave a repacked disc in dist/ is worse than no
# check at all.
RESTORED=0
restore_dist() {
    [[ "$RESTORED" -eq 1 ]] && return 0
    local f rc=0
    for f in "$BIOS" "$BIOS.sha256" "$UEFI" "$UEFI.sha256" dist/nyrqis-live.kernel.sha256 dist/nyrqis-live.boot-receipt.json; do
        cp "$BK/$(basename "$f")" "$f" || rc=1
    done
    RESTORED=1
    return "$rc"
}
trap 'restore_dist >/dev/null 2>&1 || true' EXIT
trap 'echo "  (interrupted -- dist/ restored from $BK)"; exit 130' INT TERM

build_stripped() {   # <log>
    NYKERNEL_STRIP_DEBUG=1 ./build.sh > "$1" 2>&1
}

# ---- pack 1 --------------------------------------------------------------
echo "==> build, then pack 1"
build_stripped "$WORK/build1.log" || refuse "the stripped kernel build failed (log: $WORK/build1.log)"
"$PACK" --no-build > "$WORK/run1.log" 2>&1 || {
    bad "$PACK failed on pack 1 (log: $WORK/run1.log)"
    tail -6 "$WORK/run1.log" | sed 's/^/        /'
}
snapshot "$WORK/run1.hashes"

# ---- rebuild the kernel AND the carriers, then pack 2 ---------------------
echo "==> rebuild the kernel and carriers, then pack 2 (two seconds later)"
LEAF_MTIME_BEFORE="$(stat -c %Y "$MOK_LEAF" 2>/dev/null || echo 0)"
sleep 2
build_stripped "$WORK/build2.log" || refuse "the second stripped kernel build failed (log: $WORK/build2.log)"
LEAF_MTIME_AFTER="$(stat -c %Y "$MOK_LEAF" 2>/dev/null || echo 0)"
if [[ "$LEAF_MTIME_AFTER" -gt "$LEAF_MTIME_BEFORE" ]]; then
    ok "the rebuild re-issued the MOK leaf ($(basename "$MOK_LEAF")), so the certificate layer was exercised"
else
    bad "the rebuild did not rewrite $MOK_LEAF: the certificate layer was NOT exercised, so 'no drift' here would prove nothing"
fi
"$PACK" --no-build > "$WORK/run2.log" 2>&1 || {
    bad "$PACK failed on pack 2 (log: $WORK/run2.log)"
    tail -6 "$WORK/run2.log" | sed 's/^/        /'
}
# Deliberate, documented drift: proves the comparisons below can fail.
if [[ "$INJECT_DRIFT" -eq 1 ]]; then
    printf 'X' >> "$ESP"
    echo "  (--inject-drift: one byte appended to the second ESP before comparing)"
fi
snapshot "$WORK/run2.hashes"

# ---- compare every layer ------------------------------------------------
echo
echo "==> the same sources, built and packed twice"
LAYER_FAILS=0
for layer in $LAYERS; do
    a="$(snap_field "$layer" "$WORK/run1.hashes")"
    b="$(snap_field "$layer" "$WORK/run2.hashes")"
    if [[ -n "$a" && "$a" == "$b" ]]; then
        ok "$layer is byte-identical ($a)"
        continue
    fi
    LAYER_FAILS=$((LAYER_FAILS + 1))
    bad "$layer differs (${a:-none} -> ${b:-none}): $(layer_cause "$layer")"
done
if [[ "$LAYER_FAILS" -eq 0 ]]; then
    ok "every layer matched, so the disc bytes came from pinned inputs rather than from the clock"
fi
if [[ "$(snap_field bios "$WORK/run1.hashes")" == "$BEFORE_BIOS" \
   && "$(snap_field uefi "$WORK/run1.hashes")" == "$BEFORE_UEFI" ]]; then
    ok "and pack 1 reproduced the committed discs: this tree is at the packaging fixed point"
else
    echo "  note: the two packs agree with each other but not with the discs that were in dist/"
    echo "        (dist/ predates these pins, or was packed from a different kernel) --"
    echo "        re-cut and re-earn the receipt before committing"
fi

# ---- restore, and PROVE the restore -------------------------------------
echo
echo "==> restore dist/"
restore_dist || bad "the restore reported a failure"
for f in "$BIOS" "$UEFI"; do
    base="$(basename "$f")"
    if cmp -s "$BK/$base" "$f"; then
        ok "$base is byte-for-byte what it was before this run"
    else
        bad "$base does not match its backup after the restore"
    fi
done
if ( cd dist && sha256sum -c nyrqis-live.iso.sha256 >/dev/null 2>&1 \
        && sha256sum -c nyrqis-live-uefi.iso.sha256 >/dev/null 2>&1 ); then
    ok "and both discs match their recorded digests again ($BEFORE_BIOS / $BEFORE_UEFI)"
else
    bad "a restored disc does not match its recorded digest"
fi

echo
if [[ "$INJECT_DRIFT" -eq 1 ]]; then
    if [[ "$FAILS" -ne 0 ]]; then
        echo "PASS: --inject-drift was caught ($FAILS difference(s) named above) -- the check can fail"
        exit 0
    fi
    echo "FAIL: --inject-drift was NOT caught: the comparisons cannot see a changed input"
    exit 1
fi
if [[ "$FAILS" -ne 0 ]]; then
    echo "FAIL: $FAILS reproducibility check(s) did not hold -- a rebuild on this host would change the discs"
    exit 1
fi
echo "PASS: kernel, carriers, stub, ESP and both discs were identical across a rebuild, and dist/ was restored byte-for-byte"
