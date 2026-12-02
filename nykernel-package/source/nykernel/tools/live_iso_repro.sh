#!/usr/bin/env bash
#
# live_iso_repro.sh -- prove tools/make_live_iso.sh's OUTPUT is reproducible on
# THIS host, then leave dist/ exactly as it found it.
#
#   ./tools/live_iso_repro.sh              # build the stripped kernel, then pack twice
#   ./tools/live_iso_repro.sh --no-build   # pack the kernel already in target/
#   ./tools/live_iso_repro.sh --inject-drift   # prove this check can fail (see below)
#
# Why it exists: packaging was made byte-reproducible by pinning every date that
# used to come from the clock (SOURCE_DATE_EPOCH for xorriso, mtools and
# rust-lld; mformat -N for the FAT volume serial; /debug:none for the stub's
# CodeView GUID). Two of those pins live in OTHER tools, not in this tree:
#
#   mtools >= 4.0.24 must honour SOURCE_DATE_EPOCH, or the ESP's directory
#   timestamps are stamped "now" and the UEFI disc changes on every run;
#   rust-lld must honour SOURCE_DATE_EPOCH, or the stub's PE timestamp does.
#
# A host with an older mtools would therefore reintroduce digest drift SILENTLY:
# the build still succeeds, the digests still get recorded, and the committed
# boot receipt goes stale on every rebuild -- the exact defect the pinning was
# meant to end. Reading the tool versions would be a guess about behaviour, so
# this check measures it: pack twice, two seconds apart, and compare.
#
# The two seconds are not decoration. mtools stores FAT timestamps in 2-second
# units, so two packs inside the same unit would agree even on a host that
# ignores SOURCE_DATE_EPOCH -- the check would pass the very host it exists to
# catch.
#
# Which layer drifted is named, because the fix is different for each:
#
#   stub .efi  rust-lld stamped the PE header from the clock (or wrote a
#              CodeView GUID): SOURCE_DATE_EPOCH not honoured, or /debug:none
#              not reaching the linker, or cargo relinking through an
#              incremental cache (the packaging build sets CARGO_INCREMENTAL=0
#              for exactly this reason). It also drifts after any kernel build:
#              make_carrier.sh re-issues the MOK leaf certificate (gitignored
#              PKI under uefi/tools/trust) with notBefore = now, so
#              mok-carrier.der inside the stub changes even when the kernel
#              bytes do not -- this check packs without rebuilding the kernel,
#              so it reports that as a difference from the discs in dist/
#              rather than as a failure of the two packs;
#   ESP img    mtools: the FAT volume serial is random without -N, and entry
#              timestamps need SOURCE_DATE_EPOCH (mtools 4.0.24 or newer);
#   ISO only   xorriso: the volume/file dates are back on the clock, i.e.
#              --modification-date / --set_all_file_dates are not applied.
#
# dist/ is backed up first and restored from an EXIT trap, then verified with
# cmp and sha256sum -c: this tool packs over the committed artifacts, so a run
# that could leave a mutant disc there would be worse than no check.
#
# Cost: two packaging runs (the stub is rebuilt each time, so roughly two to
# three minutes), plus one stripped kernel build unless --no-build is given.
#
# --inject-drift perturbs the second run's ESP by one byte before comparing, so
# the FAIL path is demonstrated rather than assumed: a check that has never
# been seen to fail is a check nobody knows still works. It exits non-zero by
# design -- the point is the reason it prints.
#
# Exit: 0 both packs produced identical stub, ESP and ISO digests and dist/ was
# restored byte-for-byte; 1 otherwise.

set -uo pipefail
cd "$(dirname "$0")/.."

# Same toolchain contract as the other disc tools: on Windows this supplies
# QEMU/xorriso/mtools and the binutils dispatchers; on Linux it is not reached.
if [[ "$(uname -s)" == MINGW* || "$(uname -s)" == MSYS* ]]; then
    # shellcheck disable=SC1091
    source tools/win_toolchain.sh || exit 1
fi

NO_BUILD=0
INJECT_DRIFT=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --no-build) NO_BUILD=1; shift ;;
        --inject-drift) INJECT_DRIFT=1; shift ;;
        -h|--help) sed -n '2,50p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

PACK=./tools/make_live_iso.sh
STUB=uefi/target/x86_64-unknown-uefi/debug/nyrqis_uefi_stub.efi
ESP=target/live-esp.img
BIOS=dist/nyrqis-live.iso
UEFI=dist/nyrqis-live-uefi.iso
WORK=target/live-repro

FAILS=0
ok()  { echo "  OK: $*"; }
bad() { echo "  FAIL: $*"; FAILS=$((FAILS + 1)); }
# A precondition that did not hold is not a check that failed: it means this run
# could not measure what it claims to, so it stops before touching dist/.
refuse() { echo "FAIL: $*"; exit 1; }

disc_sha() { sha256sum "$1" | cut -d' ' -f1; }

debug_sections() {
    readelf -S -W "$1" 2>/dev/null | awk '$3 ~ /^\.debug_/ {print $3}' | sort -u | tr '\n' ' '
}

# ---- preconditions -------------------------------------------------------
echo "==> preconditions"
for tool in xorriso mformat mmd mcopy cargo readelf; do
    command -v "$tool" >/dev/null 2>&1 \
        || refuse "$tool is not on PATH, and make_live_iso.sh needs it (see the toolchain notes there)"
done
[[ -x "$PACK" ]] || refuse "$PACK is not executable"
mkdir -p "$WORK"

if [[ "$NO_BUILD" -eq 0 ]]; then
    echo "==> building the kernel stripped, the way the discs are built"
    NYKERNEL_STRIP_DEBUG=1 ./build.sh > "$WORK/build.log" 2>&1 \
        || refuse "the stripped kernel build failed (log kept in $WORK/build.log)"
fi
[[ -s target/kernel.elf ]] || refuse "target/kernel.elf is missing -- drop --no-build to build it"
DEBUG_SECTIONS="$(debug_sections target/kernel.elf)"
[[ -z "$DEBUG_SECTIONS" ]] \
    || refuse "target/kernel.elf still carries debug sections (${DEBUG_SECTIONS% }), which make_live_iso.sh refuses to package:
        NYKERNEL_STRIP_DEBUG=1 ./build.sh"

# ---- back up dist/ BEFORE the first pack ---------------------------------
mkdir -p "$WORK"
for f in "$BIOS" "$BIOS.sha256" "$UEFI" "$UEFI.sha256" dist/nyrqis-live.kernel.sha256 dist/nyrqis-live.boot-receipt.json; do
    [[ -s "$f" ]] || refuse "$f is missing or empty -- run ./tools/make_live_iso.sh once so there is something to restore"
done
BK="$WORK/backup"
rm -rf "$BK"
mkdir -p "$BK"
for f in "$BIOS" "$BIOS.sha256" "$UEFI" "$UEFI.sha256" dist/nyrqis-live.kernel.sha256 dist/nyrqis-live.boot-receipt.json; do
    cp "$f" "$BK/$(basename "$f")" || refuse "could not back up $f into $BK"
done
BEFORE_BIOS="$(disc_sha "$BIOS")"
BEFORE_UEFI="$(disc_sha "$UEFI")"

# Put the committed artifacts back. Runs on the normal path and from the trap: a
# reproducibility check that can leave a repacked disc in dist/ is worse than no
# check at all.
RESTORED=0
restore_dist() {
    [[ "$RESTORED" -eq 1 ]] && return 0
    local rc=0
    for f in "$BIOS" "$BIOS.sha256" "$UEFI" "$UEFI.sha256" dist/nyrqis-live.kernel.sha256 dist/nyrqis-live.boot-receipt.json; do
        cp "$BK/$(basename "$f")" "$f" || rc=1
    done
    RESTORED=1
    return "$rc"
}
restore_all() {
    restore_dist >/dev/null 2>&1 || true
    rm -rf "$WORK/run1" "$WORK/run2" "$WORK/tmp"
}
trap restore_all EXIT
trap 'echo "  (interrupted -- dist/ restored from $BK)"; exit 130' INT TERM

# ---- pack twice, two seconds apart --------------------------------------
echo "==> run 1"
"$PACK" --no-build > "$WORK/run1.log" 2>&1 || {
    bad "$PACK failed on run 1 -- nothing was compared"
    tail -6 "$WORK/run1.log" | sed 's/^/        /'
}
R1_STUB="$(disc_sha "$STUB" 2>/dev/null)"; R1_ESP="$(disc_sha "$ESP" 2>/dev/null)"
R1_BIOS="$(disc_sha "$BIOS" 2>/dev/null)"; R1_UEFI="$(disc_sha "$UEFI" 2>/dev/null)"

echo "==> run 2 (two seconds later -- FAT timestamps have 2-second granularity)"
sleep 2
"$PACK" --no-build > "$WORK/run2.log" 2>&1 || {
    bad "$PACK failed on run 2 -- nothing was compared"
    tail -6 "$WORK/run2.log" | sed 's/^/        /'
}
# Deliberate, documented drift: proves the comparisons below can fail.
if [[ "$INJECT_DRIFT" -eq 1 ]]; then
    printf 'X' >> "$ESP"
    echo "  (--inject-drift: one byte appended to the second ESP before comparing)"
fi
R2_STUB="$(disc_sha "$STUB" 2>/dev/null)"; R2_ESP="$(disc_sha "$ESP" 2>/dev/null)"
R2_BIOS="$(disc_sha "$BIOS" 2>/dev/null)"; R2_UEFI="$(disc_sha "$UEFI" 2>/dev/null)"

# ---- compare, layer by layer --------------------------------------------
echo
echo "==> the same kernel, packed twice"
if [[ "$R1_STUB" == "$R2_STUB" && -n "$R1_STUB" ]]; then
    ok "the stub is byte-identical ($R1_STUB): rust-lld honoured SOURCE_DATE_EPOCH"
else
    bad "the stub differs between runs (${R1_STUB:-none} -> ${R2_STUB:-none}): rust-lld stamped the PE header from the clock, or wrote a random CodeView GUID -- SOURCE_DATE_EPOCH is not reaching the linker, or /debug:none is not"
fi
if [[ "$R1_ESP" == "$R2_ESP" && -n "$R1_ESP" ]]; then
    ok "the ESP is byte-identical ($R1_ESP): the FAT serial is pinned and mtools honoured SOURCE_DATE_EPOCH"
else
    bad "the ESP differs between runs (${R1_ESP:-none} -> ${R2_ESP:-none}): mtools is stamping entries from the clock or drawing the volume serial at random -- it needs to be 4.0.24 or newer for SOURCE_DATE_EPOCH, and mformat needs -N"
fi
if [[ "$R1_BIOS" == "$R2_BIOS" && -n "$R1_BIOS" ]]; then
    ok "the BIOS disc is byte-identical ($R1_BIOS)"
elif [[ "$R1_ESP" == "$R2_ESP" && "$R1_STUB" == "$R2_STUB" ]]; then
    bad "the BIOS disc differs between runs (${R1_BIOS:-none} -> ${R2_BIOS:-none}) while its inputs did not: xorriso is dating the volume from the clock -- --modification-date / --set_all_file_dates are not being applied"
else
    bad "the BIOS disc differs between runs (${R1_BIOS:-none} -> ${R2_BIOS:-none}), after its inputs already differed (see above)"
fi
if [[ "$R1_UEFI" == "$R2_UEFI" && -n "$R1_UEFI" ]]; then
    ok "the UEFI disc is byte-identical ($R1_UEFI)"
elif [[ "$R1_ESP" == "$R2_ESP" && "$R1_STUB" == "$R2_STUB" ]]; then
    bad "the UEFI disc differs between runs (${R1_UEFI:-none} -> ${R2_UEFI:-none}) while its inputs did not: xorriso is dating the volume from the clock -- --modification-date / --set_all_file_dates are not being applied"
else
    bad "the UEFI disc differs between runs (${R1_UEFI:-none} -> ${R2_UEFI:-none}), after its inputs already differed (see above)"
fi
if [[ "$R1_BIOS" == "$BEFORE_BIOS" && "$R1_UEFI" == "$BEFORE_UEFI" ]]; then
    ok "and both digests are the committed ones: this tree is at the packaging fixed point"
else
    echo "  note: the runs agree with each other but not with the discs that were in dist/"
    echo "        (this tree was not packed from the kernel in target/, or dist/ predates the pins) --"
    echo "        a rebuild here would replace them, so re-cut and re-earn the receipt before committing"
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
echo "PASS: two packs over one kernel produced identical stub, ESP and ISO digests, and dist/ was restored byte-for-byte"
