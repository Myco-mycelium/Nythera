#!/usr/bin/env bash
#
# live_iso_selfcheck.sh -- prove tools/check_live_iso.sh's FAILING-BOOT path on
# the real discs, and that a failed boot mints a FAIL receipt instead of
# inheriting the PASS that was already on disk.
#
#   ./tools/live_iso_selfcheck.sh
#
# Until this tool existed, the only evidence for the gate's boot legs was the
# inherited-PASS direction (a rebuild making the old claim stale, which is a
# DIFFERENT question), so nothing had ever seen the gate fail a disc that was
# internally consistent and simply could not boot its second leg. That is the
# shape of bug this repository keeps meeting: a receipt saying PASS about a
# boot nobody did, because the verdict was carried forward rather than measured.
#
# What it does, in order:
#
#   1. requires a PASS receipt that actually covers the discs and the kernel
#      build on disk AT BOTH RAM SIZES -- all four legs. The gate skips a big
#      leg when the host cannot give QEMU that much RAM, and a two-leg PASS is
#      not evidence about four, so a receipt that is missing a leg makes this
#      tool refuse instead of passing. That receipt is the thing the mutation
#      must NOT inherit; without one the run would prove nothing, so it refuses
#      and names the command that earns one.
#   2. backs up both discs, both recorded digests and the receipt, and restores
#      them from an EXIT trap as well as on the normal path, so an interrupt
#      cannot leave a mutant disc or a FAIL receipt in the tree.
#   3. mutates ONE leg: it repacks dist/nyrqis-live-uefi.iso with the same
#      El Torito EFI layout but an ESP whose ::EFI/BOOT/BOOTX64.EFI is random
#      bytes, then re-records that disc's own digest. The disc therefore
#      FORMATS, HAS the right layout and MATCHES its recorded sha256 -- the
#      only thing wrong with it is that it cannot boot, which is the point:
#      a mutation that broke the digest would be caught by the integrity check
#      and would prove nothing about the boot legs. The firmware finds no
#      loadable image, so OVMF lands in its interactive shell.
#   4. runs $GATE --boot --uefi-boot and requires ALL of: a non-zero exit,
#      the UEFI boot verdict named as the failure, the BIOS leg still green (the
#      gate blamed the right leg, not everything), the mutant disc still passing
#      its own integrity line, and a receipt on disk reading verdict FAIL with
#      the UEFI leg FAIL, NO booted kernel and the mutant's digest -- i.e. a
#      refusal, not the previous PASS wearing a new timestamp.
#   5. restores the discs byte-for-byte (cmp, then sha256sum -c) and proves the
#      restore against the recorded digests. The big legs are checked when the
#      host could run them.
#   6. then mutates the KERNEL instead of the disc: it rebuilds this tree with
#      the `mutant_ram_above_window` feature, which arms a fault that fires
#      only when the guest's memory map names RAM at or above the 4GiB identity
#      window -- reachable at the big-leg size, unreachable at -m 2048 -- packages BOTH
#      discs from that kernel, and requires the gate to go RED on the two big
#      legs while the SAME discs stay green at 2GiB, with a FAIL receipt whose
#      big legs name no booted kernel and no usable count. Mutation 1 reddens
#      both UEFI legs at once and so cannot show that a big leg fails for a
#      reason of its own; this one is the only evidence that the big-guest legs
#      measure something the small ones do not.
#   7. re-runs the gate over the restored discs, requires a PASS receipt naming
#      every leg it ran and this kernel, and leaves the tree as it found it: a
#      re-earned receipt that is the same claim as the recorded one (only
#      "generated" differs) is replaced by the recorded bytes, because a
#      timestamp is not evidence and a dirty tree is the worse artifact. If the
#      claim genuinely CHANGED, the new receipt is kept and this check FAILS,
#      saying it has to be committed: the one outcome it must never produce is
#      "PASS" over a modified dist/.
#   8. proves the gate's skip-and-keep path without a big guest: with a four-leg
#      PASS receipt on disk for a big-leg size no host here can back (1 TiB), a
#      gate run whose big leg QEMU refuses must KEEP that receipt byte-for-byte
#      rather than shrink it to the legs it measured. The size is forced so the
#      case exercises the keep path on a host that can run the default big legs.
#
# Cost: three real gate runs of four legs each (BIOS and UEFI at 2GiB and
# the big-leg size), plus one short UEFI-only gate run for the keep-receipt case
# (its 2GiB leg boots, its forced big leg is skipped for host memory, and the
# BIOS console checks do not run), plus one full kernel build for the size-gated mutant. The BIOS legs
# answer in under a minute; the mutant UEFI leg in run 1 is the expensive part,
# because the firmware sits in its shell and the runner waits out the
# transcript bound (1200 s) before calling it failed -- the price of not
# editing a transcript. The size-gated mutant dies by triple fault, which QEMU
# (-no-reboot) turns into an immediate exit, so its legs fail in seconds instead
# of sitting in a handler's hlt loop.
#
# Requires the toolchain the gate itself needs -- qemu-system-x86_64, xorriso,
# mformat/mcopy/mmd and the OVMF blobs -- on PATH; ./tools/install_boot_tools.sh
# installs the first five without root, and on Windows this script sources
# tools/win_toolchain.sh itself (built by tools/setup_win_toolchain.sh) so a
# plain shell works. Intermediates go to
# target/live-selfcheck/ (gitignored), never into dist/.
#
# Exit: 0 the mutant was caught for the right reason and the restored discs
# re-earned a PASS with the tree clean, OR (capacity-limited) the host could not
# back the big guest, every big-leg check is recorded as unknown for lack of RAM,
# the 2GiB legs passed, and the recorded four-leg receipt is kept unchanged with
# the tree clean; 1 otherwise.

set -uo pipefail
cd "$(dirname "$0")/.."

# QEMU/GRUB/binutils on a Windows host come from the one shared file (a
# no-op on Linux); tools/check_toolchain_sourcing.sh requires this line.
source tools/boot_env.sh || exit 1

BIOS=dist/nyrqis-live.iso
BIOS_SHA="$BIOS.sha256"
UEFI=dist/nyrqis-live-uefi.iso
UEFI_SHA="$UEFI.sha256"
KERNEL_SHA_FILE=dist/nyrqis-live.kernel.sha256
RECEIPT=dist/nyrqis-live.boot-receipt.json
GATE=./tools/check_live_iso.sh
WORK=target/live-selfcheck

# The big-leg guest size, in MiB: the same one knob the gate reads, so this
# checker and the gate cannot disagree about what "big" means. The gate runs
# as a child of this script, so an override here reaches it too. 6144 is the
# default because the legs only have to cross the kernel's 4GiB identity
# window (see tools/check_live_iso.sh); the leg names carry the size that ran.
BIG_RAM_MIB="${NYKERNEL_LIVE_ISO_BIG_RAM_MIB:-6144}"
[[ "$BIG_RAM_MIB" =~ ^[0-9]+$ ]] || {
    echo "NYKERNEL_LIVE_ISO_BIG_RAM_MIB must be guest MiB as an integer, got '$BIG_RAM_MIB'" >&2
    exit 2
}
BIG_LEG_BIOS="bios-$BIG_RAM_MIB"
BIG_LEG_UEFI="uefi-$BIG_RAM_MIB"

FAILS=0
# Not every big leg this host is asked for can exist: a big guest runs on
# overcommit and QEMU may refuse
# to back one at any moment. The gate then records that leg under "skipped"
# with QEMU's own stderr. An absent leg WITH that record is unknown for lack of
# RAM; an absent leg WITHOUT it is a gate that dropped evidence. The helpers
# below keep those apart, and a run that met the first kind says so at the end.
CAPACITY_SKIPPED=0
capacity_skip_big() {
    local receipt_file="$1" leg reason
    for leg in "$BIG_LEG_UEFI" "$BIG_LEG_BIOS"; do
        reason="$(receipt skipped "$receipt_file" "$leg" || true)"
        if [[ -n "$reason" ]]; then
            printf '%s' "$reason"
            return 0
        fi
    done
    return 1
}
ok()  { echo "  OK: $*"; }
bad() { echo "  FAIL: $*"; FAILS=$((FAILS + 1)); }
# A precondition that did not hold is not a check that failed: it means this
# run could not test what it claims to, so it stops instead of reporting a
# verdict it did not measure.
refuse() { echo "FAIL: $*"; exit 1; }

disc_sha() { sha256sum "$1" | cut -d' ' -f1; }

# Receipt queries over an EXPLICIT file (the gate's helper always reads the one
# on disk; this tool compares the receipt it found with the one a run minted):
#
#   receipt field <file> <dotted.path>   one field; exit 1 if file/path absent
#   receipt same  <file> <file>          the same CLAIM, i.e. equal without
#                                        "generated" -- when the sentence was
#                                        written is not evidence
#   receipt skipped <file> <leg>         why the gate did not measure that leg
#                                        (exit 1 when the receipt says nothing)
receipt() {
    python3 - "$@" <<'PY'
import json, sys

def load(path):
    return json.load(open(path, encoding="utf-8"))

try:
    if sys.argv[1] == "skipped":
        doc = load(sys.argv[2])
        for entry in doc.get("skipped") or []:
            if entry.get("leg") == sys.argv[3]:
                if not entry.get("reason"):
                    sys.exit(1)
                print(entry["reason"])
                sys.exit(0)
        sys.exit(1)
    if sys.argv[1] == "same":
        a, b = load(sys.argv[2]), load(sys.argv[3])
        a.pop("generated", None)
        b.pop("generated", None)
        sys.exit(0 if a == b else 1)
    doc = load(sys.argv[2])
    for key in sys.argv[3].split("."):
        if not isinstance(doc, dict) or key not in doc:
            sys.exit(1)
        doc = doc[key]
except Exception:
    sys.exit(1)
if doc is None:
    sys.exit(1)
print("true" if doc is True else "false" if doc is False else doc)
PY
}

# The mutant tree, its ESP and the packed disc are all under target/, so a
# failed mutation cannot touch dist/ before the backup exists.
TMP="$(mktemp -d)"
MUTATED=0
KEEP_RECEIPT=0

# ---- the build outputs a mutant kernel rewrites ---------------------------
# build.sh writes these on every run: the kernel image, the stub's pinned
# digest of it, the carrier signed over it and the dbx payloads. They are
# gitignored build state rather than artifacts, but a mutant copy left behind is
# a kernel nobody asked for the next time `make_live_iso.sh --no-build` packages
# one -- so they are backed up before the mutant build and put back afterwards,
# exactly like the discs. Two of them are TRACKED (the negative carrier and the
# kernel record it was signed over): leaving those rewritten would dirty the
# tree this tool promises to leave as it found it.
GEN_FILES="target/kernel.elf
uefi/src/kernel.sha256
uefi/src/carrier.der
uefi/src/trusted-root.der
uefi/src/dbx-update-payload.der
uefi/src/dbx-update-kek.der
uefi/src/dbx-update-stranger.der
uefi/src/carrier-neg-attrs.der
uefi/tools/trust/carrier-neg-attrs.kernel"
BACKED_GEN=0

backup_generated() {
    local f
    mkdir -p "$TMP/gen" || return 1
    while IFS= read -r f; do
        [[ -e "$f" ]] || continue
        mkdir -p "$TMP/gen/$(dirname "$f")" && cp "$f" "$TMP/gen/$f" || return 1
    done <<< "$GEN_FILES"
    BACKED_GEN=1
}

# Put each file back as it was; one that did not exist before the mutant build is
# removed rather than left as a mutant. Idempotent, so the EXIT trap can run it
# after the normal path already has.
restore_generated() {
    [[ "$BACKED_GEN" -eq 1 ]] || return 0
    local f
    while IFS= read -r f; do
        if [[ -e "$TMP/gen/$f" ]]; then
            mkdir -p "$(dirname "$f")" && cp "$TMP/gen/$f" "$f" \
                || { bad "could not restore $f"; return 1; }
        else
            rm -f "$f" || { bad "could not remove the mutant $f"; return 1; }
        fi
    done <<< "$GEN_FILES"
    BACKED_GEN=0
}

# Put the real discs and every digest back. Called on the normal path and from
# the trap below: a self-check that can leave a sabotaged disc in dist/ is worse
# than no self-check. Both mutations go through it, which is why it covers both
# discs and the kernel digest rather than just the UEFI pair.
restore_discs() {
    [[ "$MUTATED" -eq 1 ]] || return 0
    if cp "$TMP/uefi.iso" "$UEFI" && cp "$TMP/uefi.iso.sha256" "$UEFI_SHA" \
            && cp "$TMP/bios.iso" "$BIOS" && cp "$TMP/bios.iso.sha256" "$BIOS_SHA" \
            && cp "$TMP/kernel.sha256" "$KERNEL_SHA_FILE"; then
        MUTATED=0
        return 0
    fi
    bad "could not put the discs, their digests or the kernel digest back from $TMP"
    return 1
}

restore_tree() {
    restore_discs >/dev/null 2>&1 || true
    restore_generated >/dev/null 2>&1 || true
    [[ "$KEEP_RECEIPT" -eq 1 ]] || cp "$TMP/receipt.json" "$RECEIPT" 2>/dev/null
    rm -rf "$TMP"
}
trap restore_tree EXIT
trap 'echo "  (interrupted -- discs and receipt restored from backup)"; exit 130' INT TERM

# ---- preconditions: say which assumption is broken ------------------------
echo "==> preconditions"
for tool in qemu-system-x86_64 xorriso mformat mmd mcopy git; do
    command -v "$tool" >/dev/null 2>&1 \
        || refuse "$tool is not on PATH -- run ./tools/install_boot_tools.sh and put its bin
        directory on PATH (on Windows, ./tools/setup_win_toolchain.sh builds the
        toolchain this script sources at startup)"
done
[[ -x "$GATE" ]] || refuse "$GATE is not executable"
for f in "$BIOS" "$BIOS_SHA" "$UEFI" "$UEFI_SHA" "$KERNEL_SHA_FILE" "$RECEIPT"; do
    [[ -s "$f" ]] || refuse "$f is missing or empty -- run ./tools/make_live_iso.sh, then $GATE --boot --uefi-boot"
done
for f in uefi/tools/OVMF_CODE_4M.fd uefi/tools/OVMF_VARS_4M.fd; do
    [[ -s "$f" ]] || refuse "$f is missing: the UEFI leg cannot boot, so a red gate would prove nothing"
done
# The mutation is undone by copying the backup back; a dist/ that was already
# modified could never end up clean, and this tool promises a clean tree.
DIRTY="$(git status --porcelain -- dist)"
[[ -z "$DIRTY" ]] || refuse "dist/ has uncommitted changes, so a restored tree could not be called clean:
$(printf '%s\n' "$DIRTY" | sed 's/^/        /')
        commit or check out those paths first"

# ---- the claim the mutation must NOT inherit ------------------------------
# A red gate proves little if there was no PASS to inherit: the interesting
# failure is a run that could have carried the old verdict forward and did not.
# So the receipt must be a PASS covering exactly the discs and kernel build on
# disk, checked field by field BEFORE anything is mutated.
echo "==> the receipt this mutation must not inherit"
BUILD_SHA="$(tr -d '\n\r' < "$KERNEL_SHA_FILE")"
REAL_BIOS_SHA="$(disc_sha "$BIOS")"
REAL_UEFI_SHA="$(disc_sha "$UEFI")"
# What target/kernel.elf held when this run started. The mutant kernel must not
# survive the restore, and the reference is THIS, not the committed digest: the
# gate tolerates a build that is newer than the packaging, so a tree that is
# legitimately out of step with dist/ must not fail the restore check.
PRE_KERNEL_SHA=""
[[ -s target/kernel.elf ]] && PRE_KERNEL_SHA="$(disc_sha target/kernel.elf)"
# The identity window's size, read from its one definition (the gate reads the
# same file, so neither tool carries a second copy of the number).
identity_window_mib() {
    local expr
    expr="$(sed -n 's/.*pub const IDENTITY_WINDOW_BYTES: *u64 *= *\([^;]*\);.*/\1/p' src/identity_window.rs | head -1)"
    [[ -n "$expr" ]] || return 1
    python3 -c "print(int($expr) // (1024 * 1024))" 2>/dev/null
}

# A receipt records only the legs the gate actually ran, and the gate skips an
# big leg -- printing SKIP -- when this host cannot give QEMU big of guest
# RAM. This check exists to exercise both discs at both RAM sizes, so a receipt
# without those legs is a reason to stop, not something to mutate: running on
# would PASS a check that never saw the case the big legs were added for.
MISSING_LEGS=""
for leg in bios uefi "$BIG_LEG_BIOS" "$BIG_LEG_UEFI"; do
    [[ -n "$(receipt field "$RECEIPT" "legs.$leg.verdict" || true)" ]] || MISSING_LEGS="$MISSING_LEGS $leg"
done
if [[ -n "$MISSING_LEGS" ]]; then
    # WHICH reason matters: a leg the host could not run is a machine limit the
    # receipt now records under "skipped", while a leg missing with no such
    # record means the receipt predates the big legs entirely -- telling the
    # reader to find a bigger machine would be wrong for that one. Quote what
    # the receipt itself says instead of guessing here.
    SKIPPED_NOTES=""
    for leg in $MISSING_LEGS; do
        REASON="$(receipt skipped "$RECEIPT" "$leg" || true)"
        if [[ -n "$REASON" ]]; then
            SKIPPED_NOTES="$SKIPPED_NOTES
        $leg was SKIPPED when the receipt was minted: $REASON"
        else
            SKIPPED_NOTES="$SKIPPED_NOTES
        $leg is absent and the receipt records no skip: it predates the ${BIG_RAM_MIB}MiB legs, or was minted by another gate"
        fi
    done
    refuse "$RECEIPT does not record$MISSING_LEGS, so it cannot back a four-leg claim:$SKIPPED_NOTES
        This check must exercise both discs at both RAM sizes, so it cannot report PASS without them.
        On a machine with ${BIG_RAM_MIB}MiB, earn a four-leg PASS: $GATE --boot --uefi-boot"
fi
claim=1
[[ "$(receipt field "$RECEIPT" verdict || true)" == "PASS" ]] || claim=0
[[ "$(receipt field "$RECEIPT" kernel_sha256 || true)" == "$BUILD_SHA" ]] || claim=0
[[ "$(receipt field "$RECEIPT" legs.bios.iso_sha256 || true)" == "$REAL_BIOS_SHA" ]] || claim=0
[[ "$(receipt field "$RECEIPT" legs.uefi.iso_sha256 || true)" == "$REAL_UEFI_SHA" ]] || claim=0
[[ "$(receipt field "$RECEIPT" legs.uefi.booted_kernel_sha256 || true)" == "$BUILD_SHA" ]] || claim=0
[[ "$(receipt field "$RECEIPT" legs.$BIG_LEG_BIOS.iso_sha256 || true)" == "$REAL_BIOS_SHA" ]] || claim=0
[[ "$(receipt field "$RECEIPT" legs.$BIG_LEG_UEFI.iso_sha256 || true)" == "$REAL_UEFI_SHA" ]] || claim=0
[[ "$(receipt field "$RECEIPT" legs.$BIG_LEG_BIOS.booted_kernel_sha256 || true)" == "$BUILD_SHA" ]] || claim=0
[[ "$(receipt field "$RECEIPT" legs.$BIG_LEG_UEFI.booted_kernel_sha256 || true)" == "$BUILD_SHA" ]] || claim=0
# And the memory each leg's kernel counted, because a leg that booted without
# saying what it saw is not evidence about the frame count: every leg needs a
# usable figure inside the identity window, and the big BIOS leg must record
# more usable RAM than the 2GiB one -- otherwise the bigger guest bought the
# kernel nothing and the extra leg is decoration.
WINDOW_MIB="$(identity_window_mib || true)"
for leg in bios uefi "$BIG_LEG_BIOS" "$BIG_LEG_UEFI"; do
    LEG_USABLE="$(receipt field "$RECEIPT" "legs.$leg.usable_mib" || true)"
    if [[ -z "$LEG_USABLE" ]]; then
        claim=0
    elif [[ -n "$WINDOW_MIB" && "$LEG_USABLE" -gt "$WINDOW_MIB" ]]; then
        claim=0
    fi
done
CLAIM_BIOS_USE="$(receipt field "$RECEIPT" legs.bios.usable_mib || true)"
CLAIM_BIOS8_USE="$(receipt field "$RECEIPT" legs.$BIG_LEG_BIOS.usable_mib || true)"
[[ -n "$CLAIM_BIOS_USE" && -n "$CLAIM_BIOS8_USE" && "$CLAIM_BIOS8_USE" -gt "$CLAIM_BIOS_USE" ]] || claim=0
[[ "$claim" -eq 1 ]] || refuse "$RECEIPT is not a PASS covering the discs, the kernel and the memory each leg counted on disk -- there is no verdict for a failed boot to inherit, so this run would prove nothing.
        earn one first: $GATE --boot --uefi-boot"
ok "a PASS receipt covers both discs at 2GiB and ${BIG_RAM_MIB}MiB, kernel $BUILD_SHA, and the usable memory each leg counted ($CLAIM_BIOS_USE MiB at 2GiB, $CLAIM_BIOS8_USE MiB at ${BIG_RAM_MIB}MiB) -- that is the claim a failed boot must replace, not reuse"

# ---- backup, then mutate ONE leg -----------------------------------------
# Both discs, all three digests (each ISO's, and the kernel's) and the receipt,
# because the second mutation repacks BOTH discs and re-records the kernel
# digest: a backup that covered only the UEFI pair would leave a mutant BIOS
# disc in dist/.
cp "$BIOS" "$TMP/bios.iso" && cp "$BIOS_SHA" "$TMP/bios.iso.sha256" \
    && cp "$UEFI" "$TMP/uefi.iso" && cp "$UEFI_SHA" "$TMP/uefi.iso.sha256" \
    && cp "$KERNEL_SHA_FILE" "$TMP/kernel.sha256" && cp "$RECEIPT" "$TMP/receipt.json" \
    || refuse "could not back up the discs, their digests, the kernel digest and the receipt into $TMP"
backup_generated \
    || refuse "could not back up the build outputs the mutant kernel rewrites into $TMP/gen"

# The El Torito layout this mutation must reproduce: same EFI image path, same
# platform, bootable, non-emulated. Size and LBA are expected to differ (the
# mutant ESP is smaller than the real stub's), so they are left out -- the rest
# is compared against the real disc below, which is how a drifted repack gets
# caught instead of quietly proving nothing.
el_torito_shape() {
    local img="$1"
    # xorriso here is the native Windows build (see tools/win_toolchain.sh), and
    # it cannot open an MSYS path such as /tmp/tmp.xxxx/disc.iso: it answers by
    # treating that name as a blank stdio drive, so the image tree is never loaded
    # and the El Torito report is empty. An empty "real" shape reads exactly like
    # "the mutant does not reproduce the real layout", which is a false accusation
    # about the mutation rather than about the path. Hand it the native form.
    if command -v cygpath >/dev/null 2>&1; then
        img="$(cygpath -m "$img")"
    fi
    xorriso -indev "$img" -report_el_torito plain 2>/dev/null \
        | sed -n -e 's/^El Torito boot img :   1  \([A-Za-z]*\)  \([yn]\)  \([a-z]*\).*/img \1 \2 \3/p' \
                 -e 's/^El Torito img path :   1  \(.*\)$/path \1/p'
}

echo "==> mutation: the UEFI disc gets a BOOTX64.EFI the firmware cannot load"
rm -rf "$WORK"
ESP="$WORK/tree/boot/efi.img"
mkdir -p "${ESP%/*}" || refuse "could not create ${ESP%/*}"
# 4 MiB of FAT -- the floor make_live_iso.sh uses -- holds one file, and the
# stub is 1 MiB of random bytes rather than a real PE, so the firmware finds an
# image it refuses to execute and falls through to its shell.
# -T 6144 is the ESP's size in MiB, not the guest's RAM: unrelated to
# BIG_RAM_MIB above and deliberately left as a literal.
mformat -i "$ESP" -C -T 6144 >/dev/null 2>&1 || refuse "mformat could not create $ESP"
mmd -i "$ESP" ::EFI ::EFI/BOOT >/dev/null 2>&1 || refuse "mmd could not create ::EFI/BOOT"
head -c 1M /dev/urandom > "$WORK/BOOTX64.EFI" || refuse "could not write a random stub"
mcopy -i "$ESP" "$WORK/BOOTX64.EFI" ::EFI/BOOT/BOOTX64.EFI >/dev/null 2>&1 \
    || refuse "mcopy could not place BOOTX64.EFI on the ESP"
# Same flags as tools/make_live_iso.sh's UEFI packaging; the layout guard below
# is what keeps this copy honest if that invocation ever changes.
#
# MUTATED is armed BEFORE xorriso runs: whatever the repack leaves in $UEFI, a
# failure from here on must be undone by the trap, including a truncated disc.
MUTATED=1
xorriso -as mkisofs -o "$UEFI" \
    -isohybrid-gpt-basdat -eltorito-alt-boot \
    -e boot/efi.img -no-emul-boot -V NYRQIS_UEFI \
    "$WORK/tree" >/dev/null 2>&1
[[ -s "$UEFI" ]] || refuse "xorriso produced no mutant disc"
MUTANT_SHA="$(disc_sha "$UEFI")"
# Re-record the mutant's OWN digest, exactly as the build does. This is the line
# that keeps the mutation about the boot: the gate's integrity check has nothing
# to complain about, so a red verdict can only come from the boot leg.
echo "$MUTANT_SHA  nyrqis-live-uefi.iso" > "$UEFI_SHA"

if cmp -s "$UEFI" "$TMP/uefi.iso"; then
    bad "the mutation changed nothing: $UEFI is byte-identical to the real disc"
else
    ok "rebuilt $UEFI with an unbootable BOOTX64.EFI ($MUTANT_SHA)"
fi
if [[ "$(disc_sha "$BIOS")" != "$REAL_BIOS_SHA" ]]; then
    bad "the BIOS disc changed during the mutation -- one leg was supposed to be touched, not both"
else
    ok "the BIOS disc is untouched ($REAL_BIOS_SHA)"
fi
GOOD_SHAPE="$(el_torito_shape "$TMP/uefi.iso")"
MUTANT_SHAPE="$(el_torito_shape "$UEFI")"
if [[ -z "$GOOD_SHAPE" || -z "$MUTANT_SHAPE" ]]; then
    # An empty report is xorriso failing to read a disc, not the mutation
    # changing the layout; the difference decides who gets fixed.
    bad "xorriso reported no El Torito shape for a disc (real: '$(printf '%s' "$GOOD_SHAPE" | tr '\n' ' ')' mutant: '$(printf '%s' "$MUTANT_SHAPE" | tr '\n' ' ')'), so nothing was compared and this is not a verdict about the mutation"
elif [[ "$GOOD_SHAPE" == "$MUTANT_SHAPE" ]]; then
    ok "the mutant reproduces the real disc's El Torito layout ($(printf '%s' "$MUTANT_SHAPE" | tr '\n' ' '))"
else
    bad "the mutant disc's El Torito layout differs from the real one, so a failure would not be attributable to the stub:
        real:   $(printf '%s' "$GOOD_SHAPE" | tr '\n' ' ')
        mutant: $(printf '%s' "$MUTANT_SHAPE" | tr '\n' ' ')"
fi
if ( cd dist && sha256sum -c nyrqis-live-uefi.iso.sha256 >/dev/null 2>&1 ); then
    ok "and it matches the digest recorded for it -- the gate cannot blame integrity"
else
    bad "the mutant disc does not match its own recorded digest: the mutation is not self-consistent"
fi

# ---- the failing boot ----------------------------------------------------
echo
echo "==> run 1: the gate must go RED, and mint FAIL rather than inherit PASS"
LOG1="$WORK/check-live-mutant.log"
"$GATE" --boot --uefi-boot > "$LOG1" 2>&1
S1=$?
if [[ "$S1" -eq 0 ]]; then
    bad "the gate PASSED an unbootable UEFI disc -- its UEFI leg does not depend on the disc booting"
    tail -12 "$LOG1" | sed 's/^/        /'
else
    ok "the gate exited $S1 on a disc whose stub cannot be loaded"
fi
# Name the failure, not just its existence: a red gate for some other reason
# (a missing tool, a broken log path) would satisfy "non-zero" and prove
# nothing about the boot verdict.
if grep -qF "the UEFI disc did not reach the stub+display verdict" "$LOG1"; then
    ok "it named the UEFI boot verdict as the failure"
else
    bad "the gate failed without naming the UEFI boot verdict"
    grep -E "^  FAIL" "$LOG1" | head -4 | sed 's/^/        /'
fi
if grep -qE "the stub's transcript at -m (2048|$BIG_RAM_MIB) names no kernel digest" "$LOG1"; then
    ok "and said the boot cannot be tied to a kernel -- no booted digest to record"
else
    bad "the gate did not say the failed boot names no kernel digest"
fi
if grep -qF "sha256 matches the recorded digest ($MUTANT_SHA)" "$LOG1"; then
    ok "the mutant disc still passed its own integrity line -- the red verdict is about booting"
else
    bad "the mutant disc was not accepted by the integrity check, so this run did not test the boot leg"
fi
if grep -qF "the disc boots the default entry, selects desktop" "$LOG1"; then
    ok "the BIOS leg stayed green: the gate blamed one leg, not both"
else
    bad "the BIOS leg did not pass, so this run cannot show the failure was confined to the UEFI disc"
fi

# The receipt is the artifact this whole tool exists for: after a failed boot it
# must say FAIL and name no booted kernel. An inherited PASS is exactly the bug,
# so the old verdict, the old kernel and the old disc digest are all checked
# against -- any one of them surviving would be the defect.
echo "==> the receipt minted by the failed boot"
if [[ ! -s "$RECEIPT" ]]; then
    bad "the failed run minted no receipt at all -- a later run could still inherit the old PASS"
else
    NEW_VERDICT="$(receipt field "$RECEIPT" verdict || true)"
    NEW_UEFI_VERDICT="$(receipt field "$RECEIPT" legs.uefi.verdict || true)"
    NEW_UEFI_KERNEL="$(receipt field "$RECEIPT" legs.uefi.booted_kernel_sha256 || true)"
    NEW_UEFI_ISO="$(receipt field "$RECEIPT" legs.uefi.iso_sha256 || true)"
    NEW_BIOS_VERDICT="$(receipt field "$RECEIPT" legs.bios.verdict || true)"
    cp "$RECEIPT" "$WORK/receipt-fail.json"
    if [[ "$NEW_VERDICT" == "FAIL" ]]; then
        ok "the receipt reads verdict FAIL -- the old PASS was replaced, not inherited"
    else
        bad "the receipt still reads verdict '${NEW_VERDICT:-unreadable}' after a failed boot: the gate inherited the old claim"
    fi
    if [[ "$NEW_UEFI_VERDICT" == "FAIL" ]]; then
        ok "the UEFI leg is recorded FAIL"
    else
        bad "the UEFI leg is recorded '${NEW_UEFI_VERDICT:-absent}' after it failed to boot"
    fi
    if [[ -z "$NEW_UEFI_KERNEL" ]]; then
        ok "and it records no booted kernel for that leg -- there is nothing for a later run to inherit"
    else
        bad "the FAIL receipt still names kernel $NEW_UEFI_KERNEL as booted: the claim outlived the boot"
    fi
    if [[ "$NEW_UEFI_ISO" == "$MUTANT_SHA" ]]; then
        ok "the leg names the disc it actually measured ($MUTANT_SHA)"
    else
        bad "the UEFI leg records disc ${NEW_UEFI_ISO:-nothing} but the disc was $MUTANT_SHA: the receipt does not describe this run"
    fi
    if [[ "$NEW_BIOS_VERDICT" == "PASS" ]]; then
        ok "and the BIOS leg it booted is still PASS -- per-leg verdicts, not one blanket failure"
    else
        bad "the BIOS leg is recorded '${NEW_BIOS_VERDICT:-absent}' although it booted"
    fi
    # The gate now also boots at big; those legs are part of the same claim, so
    # the FAIL receipt has to describe them too. On a host that cannot give QEMU
    # big the gate skips them and says so, and this run cannot check them here.
    if receipt field "$RECEIPT" legs.$BIG_LEG_UEFI.verdict >/dev/null 2>&1; then
        if [[ "$(receipt field "$RECEIPT" legs.$BIG_LEG_UEFI.verdict)" == "FAIL" ]]; then
            ok "the ${BIG_RAM_MIB}MiB UEFI leg is recorded FAIL as well"
        else
            bad "the ${BIG_RAM_MIB}MiB UEFI leg is recorded '$(receipt field "$RECEIPT" legs.$BIG_LEG_UEFI.verdict)' after it failed to boot"
        fi
        if [[ -z "$(receipt field "$RECEIPT" legs.$BIG_LEG_UEFI.booted_kernel_sha256 || true)" ]]; then
            ok "and it names no booted kernel either"
        else
            bad "the ${BIG_RAM_MIB}MiB UEFI FAIL leg still names a booted kernel"
        fi
    elif CAPACITY_REASON="$(capacity_skip_big "$RECEIPT")"; then
        CAPACITY_SKIPPED=1
        ok "the gate skipped a ${BIG_RAM_MIB}MiB leg here and recorded QEMU's reason -- unknown for lack of RAM, not passed: $CAPACITY_REASON"
    else
        bad "the FAIL receipt has no ${BIG_RAM_MIB}MiB UEFI leg and records no skip reason: the leg vanished without a word"
    fi
    if [[ "$(receipt field "$RECEIPT" legs.$BIG_LEG_BIOS.verdict || true)" == "PASS" ]]; then
        ok "and the ${BIG_RAM_MIB}MiB BIOS leg is PASS -- the ${BIG_RAM_MIB}MiB failure is confined to the UEFI disc"
    elif receipt field "$RECEIPT" legs.$BIG_LEG_BIOS.verdict >/dev/null 2>&1; then
        bad "the ${BIG_RAM_MIB}MiB BIOS leg is recorded '$(receipt field "$RECEIPT" legs.$BIG_LEG_BIOS.verdict)' although it booted"
    fi
fi

# ---- restore, and PROVE the restore --------------------------------------
echo
echo "==> restore the real discs"
restore_discs || bad "the restore reported a failure above"
if cmp -s "$TMP/uefi.iso" "$UEFI" && cmp -s "$TMP/bios.iso" "$BIOS"; then
    ok "both discs are byte-for-byte what they were before the mutation"
else
    bad "a disc does not match its backup after the restore"
fi
if ( cd dist && sha256sum -c nyrqis-live.iso.sha256 >/dev/null 2>&1 \
        && sha256sum -c nyrqis-live-uefi.iso.sha256 >/dev/null 2>&1 ); then
    ok "and both match their recorded digests again ($REAL_UEFI_SHA for the UEFI disc)"
else
    bad "a restored disc does not match its recorded digest"
fi

# ---- mutation 2: a kernel that fails only the BIG guest -------------------
echo
echo "==> mutation 2: a kernel that fails a guest whose map has RAM above the window"
# Mutation 1 can only fail an instance of a disc, so it reddens both UEFI legs
# at once. What it cannot show is that a big leg can fail for a reason of its
# own -- the case those legs were added for, RAM the boot page tables never map.
# This mutation is gated on the GUEST'S SIZE instead: the tree is rebuilt with
# one feature that arms a fault when the memory map names RAM at or above the
# 4GiB identity window, so the same disc boots at -m 2048 and dies at the big-leg size.
MUTANT_BUILD_LOG="$WORK/build-mutant.log"
MUTANT_BUILD_OK=0
if NYKERNEL_STRIP_DEBUG=1 NYKERNEL_EXTRA_FEATURES=mutant_ram_above_window \
        ./build.sh > "$MUTANT_BUILD_LOG" 2>&1; then
    MUTANT_BUILD_OK=1
    ok "rebuilt this tree with mutant_ram_above_window armed (real sources, one feature)"
else
    bad "the mutant kernel build failed -- see $MUTANT_BUILD_LOG"
    tail -12 "$MUTANT_BUILD_LOG" | sed 's/^/        /'
fi
MUTANT_KERNEL_SHA=""
[[ -s target/kernel.elf ]] && MUTANT_KERNEL_SHA="$(disc_sha target/kernel.elf)"
MUTANT_ARMED=0
if [[ "$MUTANT_BUILD_OK" -eq 1 && -n "$MUTANT_KERNEL_SHA" && "$MUTANT_KERNEL_SHA" != "$BUILD_SHA" ]]; then
    ok "the mutant kernel is a different build from the recorded one ($MUTANT_KERNEL_SHA)"
    MUTANT_ARMED=1
elif [[ "$MUTANT_BUILD_OK" -eq 1 ]]; then
    bad "the mutant kernel is byte-identical to the recorded build -- the feature changed nothing, so this mutation would prove nothing"
fi
if [[ "$MUTANT_ARMED" -eq 1 ]]; then
    # make_live_iso.sh rewrites both discs, their digests and the kernel digest,
    # so the restore is armed BEFORE it runs: a failure halfway through the
    # repack must not leave a mutant BIOS disc beside a real UEFI one.
    MUTATED=1
    # make_live_iso.sh refuses a mutant kernel outright, because a disc packaged
    # from one kills a real big machine. This tool is the one caller allowed to
    # package it: MUTATED (set just above) arms the restore of both discs, their
    # recorded digests and the kernel digest from the EXIT trap, so the mutant
    # disc exists only inside this run and dist/ comes back byte-identical.
    if NYKERNEL_PACK_MUTANT=1 ./tools/make_live_iso.sh --no-build > "$WORK/make-mutant.log" 2>&1; then
        ok "packaged both discs from the mutant kernel"
    else
        bad "make_live_iso.sh --no-build failed on the mutant kernel -- see $WORK/make-mutant.log"
        tail -12 "$WORK/make-mutant.log" | sed 's/^/        /'
        MUTANT_ARMED=0
    fi
fi
if [[ "$MUTANT_ARMED" -eq 1 ]]; then
    if [[ "$(tr -d '\n\r' < "$KERNEL_SHA_FILE")" == "$MUTANT_KERNEL_SHA" ]]; then
        ok "and recorded it as the build both discs come from, so the discs and the claim agree"
    else
        bad "$KERNEL_SHA_FILE does not name the mutant kernel: the run below would fail as a stale claim, not as a size-gated one"
        MUTANT_ARMED=0
    fi
fi

if [[ "$MUTANT_ARMED" -eq 1 ]]; then
    echo "==> run 2: the discs must boot at 2GiB and go RED at ${BIG_RAM_MIB}MiB"
    LOG3="$WORK/check-live-mutant-ram.log"
    "$GATE" --boot --uefi-boot > "$LOG3" 2>&1
    S3=$?
    # A host that cannot back the big guest skipped both big legs and minted a
    # two-leg PASS; the gate then exits 1 because that narrow receipt cannot be
    # the four-leg claim. That exit is about host RAM, not the armed fault, so
    # the size-gated checks below are recorded as unknown for lack of RAM.
    RUN2_SKIP_BIOS="$(receipt skipped "$RECEIPT" "$BIG_LEG_BIOS" || true)"
    RUN2_SKIP_UEFI="$(receipt skipped "$RECEIPT" "$BIG_LEG_UEFI" || true)"
    RUN2_CAPACITY=0
    [[ -n "$RUN2_SKIP_BIOS" && -n "$RUN2_SKIP_UEFI" ]] && RUN2_CAPACITY=1
    if [[ "$S3" -eq 0 ]]; then
        bad "the gate PASSED a kernel that dies in every ${BIG_RAM_MIB}MiB guest -- its ${BIG_RAM_MIB}MiB legs do not depend on the boot verdict"
        tail -12 "$LOG3" | sed 's/^/        /'
    elif [[ "$RUN2_CAPACITY" -eq 1 ]]; then
        CAPACITY_SKIPPED=1
        ok "the gate exited $S3 on a kernel that dies in a ${BIG_RAM_MIB}MiB guest -- capacity-limited: both ${BIG_RAM_MIB}MiB legs were skipped for host RAM, so the exit comes from the gate's four-leg receipt rule: $RUN2_SKIP_BIOS"
    else
        ok "the gate exited $S3 on a kernel that dies in a ${BIG_RAM_MIB}MiB guest"
    fi
    # The failure has to be SIZED. The same discs and the same kernel boot at
    # 2GiB, so a red big leg is evidence about the guest and not about the disc
    # -- which is exactly what mutation 1 cannot show.
    if grep -qF "binds framebuffer + ps2-aux and verifies the display (-m 2048)" "$LOG3"; then
        ok "the 2GiB BIOS leg is green on the mutant disc"
    else
        bad "the mutant kernel did not boot the BIOS disc at 2GiB either, so nothing here is about the big guest"
    fi
    if grep -qF "shell rendered and verified (-m 2048)" "$LOG3"; then
        ok "and the 2GiB UEFI leg is green on it too"
    else
        bad "the mutant kernel did not boot the UEFI disc at 2GiB either"
    fi
    if [[ "$RUN2_CAPACITY" -eq 1 ]]; then
        CAPACITY_SKIPPED=1
        ok "the ${BIG_RAM_MIB}MiB BIOS leg was skipped for host RAM (QEMU refused the guest) -- unknown, not passed: $RUN2_SKIP_BIOS"
        ok "and the ${BIG_RAM_MIB}MiB UEFI leg was skipped too -- the size-gated fault could not be tested here: $RUN2_SKIP_UEFI"
    else
        if grep -qF "did not reach the kernel's device-mode/autoload verdict at -m $BIG_RAM_MIB" "$LOG3"; then
            ok "the ${BIG_RAM_MIB}MiB BIOS leg went RED"
        else
            bad "the ${BIG_RAM_MIB}MiB BIOS leg did not go red on a kernel that cannot survive that guest"
        fi
        if grep -qF "the UEFI disc did not reach the stub+display verdict at -m $BIG_RAM_MIB" "$LOG3"; then
            ok "and the ${BIG_RAM_MIB}MiB UEFI leg went RED"
        else
            bad "the ${BIG_RAM_MIB}MiB UEFI leg did not go red"
        fi
        # Name WHY they went red. A leg that failed for a toolchain reason would also
        # exit non-zero and would say nothing about the size gate.
        for leg_log in "target/live-iso-check-$BIG_RAM_MIB.log" "target/live-uefi-check-$BIG_RAM_MIB.log"; do
            if grep -qF "MUTANT: memory map names RAM at or above the identity window" "$leg_log"; then
                ok "$(basename "$leg_log") carries the kernel's own mutant line -- that fault is why the leg died"
            else
                bad "$leg_log does not carry the armed fault's line, so the ${BIG_RAM_MIB}MiB leg failed for some other reason"
            fi
        done
    fi
    if grep -qF "MUTANT:" target/live-iso-check-2048.log target/live-uefi-check-2048.log; then
        bad "a 2GiB transcript carries the mutant line, so the fault is not gated on the guest's size"
    else
        ok "and no 2GiB transcript carries it: the fault fires only when the map has RAM above the window"
    fi

    echo "==> the receipt minted by the size-gated failure"
    if [[ "$RUN2_CAPACITY" -eq 1 ]]; then
        if [[ "$(receipt field "$RECEIPT" verdict || true)" == "PASS" ]] \
                && grep -qF "covers only 2 of the four legs" "$LOG3"; then
            ok "the skipped run minted a two-leg PASS and the gate refused it as a narrow claim, not as a four-leg verdict"
        else
            bad "a run with both ${BIG_RAM_MIB}MiB legs skipped minted '$(receipt field "$RECEIPT" verdict || true)' and did not say the receipt covers only 2 of the four legs"
        fi
    elif [[ "$(receipt field "$RECEIPT" verdict || true)" == "FAIL" ]]; then
        ok "the receipt reads verdict FAIL"
    else
        bad "the receipt reads verdict '$(receipt field "$RECEIPT" verdict || true)' after the ${BIG_RAM_MIB}MiB legs failed"
    fi
    for leg in bios uefi; do
        if [[ "$(receipt field "$RECEIPT" "legs.$leg.verdict" || true)" == "PASS" ]]; then
            ok "leg $leg is PASS -- a red ${BIG_RAM_MIB}MiB leg did not take the 2GiB verdict with it"
        else
            bad "leg $leg is recorded '$(receipt field "$RECEIPT" "legs.$leg.verdict" || true)' although it booted"
        fi
    done
    for leg in "$BIG_LEG_BIOS" "$BIG_LEG_UEFI"; do
        if [[ "$RUN2_CAPACITY" -eq 1 ]]; then
            if [[ -z "$(receipt field "$RECEIPT" "legs.$leg.iso_sha256" || true)" ]]; then
                ok "leg $leg was not measured and is absent from the receipt's legs (unknown for lack of RAM, not passed)"
            else
                bad "the skipped ${BIG_RAM_MIB}MiB leg $leg was recorded as a measured leg"
            fi
            if [[ -n "$(receipt skipped "$RECEIPT" "$leg" || true)" ]]; then
                ok "and the receipt records QEMU's refusal for $leg under 'skipped'"
            else
                bad "the receipt has no skip reason for $leg, so a missing leg could not be told from a gate that dropped it"
            fi
            continue
        fi
        if [[ "$(receipt field "$RECEIPT" "legs.$leg.verdict" || true)" == "FAIL" ]]; then
            ok "leg $leg is recorded FAIL"
        else
            bad "leg $leg is recorded '$(receipt field "$RECEIPT" "legs.$leg.verdict" || true)' after failing"
        fi
        if [[ -z "$(receipt field "$RECEIPT" "legs.$leg.booted_kernel_sha256" || true)" ]]; then
            ok "and it names no booted kernel"
        else
            bad "the FAIL leg $leg still names a booted kernel -- the receipt credits a boot that never reached a verdict"
        fi
        if [[ -z "$(receipt field "$RECEIPT" "legs.$leg.usable_mib" || true)" ]]; then
            ok "and no usable-memory figure either"
        else
            bad "the FAIL leg $leg records a usable-memory figure"
        fi
        # The map fact is the same rule: the mutant prints its line before it
        # dies, so a figure here would credit a guest the leg never measured.
        if [[ -z "$(receipt field "$RECEIPT" "legs.$leg.ram_above_window_mib" || true)" ]]; then
            ok "and no RAM-above-the-window figure either -- the leg never measured that guest"
        else
            bad "the FAIL leg $leg records a RAM-above-the-window figure"
        fi
    done
    cp "$RECEIPT" "$WORK/receipt-mutant-ram.json"

    echo "==> restore the real discs and the build the tree started with"
    restore_discs || bad "the restore reported a failure above"
    restore_generated || bad "the build outputs could not be put back"
    if cmp -s "$TMP/bios.iso" "$BIOS" && cmp -s "$TMP/uefi.iso" "$UEFI"; then
        ok "both discs are byte-for-byte what they were before the mutant kernel"
    else
        bad "a disc does not match its backup after the restore"
    fi
    if ( cd dist && sha256sum -c nyrqis-live.iso.sha256 >/dev/null 2>&1 \
            && sha256sum -c nyrqis-live-uefi.iso.sha256 >/dev/null 2>&1 ); then
        ok "and both match their recorded digests again"
    else
        bad "a restored disc does not match its recorded digest"
    fi
    if [[ "$(tr -d '\n\r' < "$KERNEL_SHA_FILE")" == "$BUILD_SHA" ]]; then
        ok "the recorded kernel digest is the build it was ($BUILD_SHA)"
    else
        bad "$KERNEL_SHA_FILE does not name $BUILD_SHA after the restore"
    fi
    if [[ -e "$TMP/gen/target/kernel.elf" ]]; then
        if [[ "$(disc_sha target/kernel.elf)" == "$PRE_KERNEL_SHA" ]]; then
            ok "and target/kernel.elf is the build this run started with ($PRE_KERNEL_SHA) -- not the mutant a later --no-build packaging would ship"
        else
            bad "target/kernel.elf is not the build this run started with after the restore"
        fi
    fi
fi

# ---- re-earn the PASS ----------------------------------------------------
echo
echo "==> run 3: the restored discs must earn a fresh PASS"
LOG2="$WORK/check-live-reearned.log"
"$GATE" --boot --uefi-boot > "$LOG2" 2>&1
S2=$?
RE_VERDICT="$(receipt field "$RECEIPT" verdict || true)"
RE_BIOS="$(receipt field "$RECEIPT" legs.bios.booted_kernel_sha256 || true)"
RE_UEFI="$(receipt field "$RECEIPT" legs.uefi.booted_kernel_sha256 || true)"
RE_BIOS8="$(receipt field "$RECEIPT" legs.$BIG_LEG_BIOS.booted_kernel_sha256 || true)"
RE_UEFI8="$(receipt field "$RECEIPT" legs.$BIG_LEG_UEFI.booted_kernel_sha256 || true)"
RE_SKIP_BIOS="$(receipt skipped "$RECEIPT" "$BIG_LEG_BIOS" || true)"
RE_SKIP_UEFI="$(receipt skipped "$RECEIPT" "$BIG_LEG_UEFI" || true)"
RE_CAPACITY=0
[[ -n "$RE_SKIP_BIOS" && -n "$RE_SKIP_UEFI" ]] && RE_CAPACITY=1
if [[ "$S2" -eq 0 ]]; then
    ok "the gate passed the restored discs (exit 0)"
elif [[ "$RE_CAPACITY" -eq 1 ]] \
        && [[ "$RE_VERDICT" == "PASS" && "$RE_BIOS" == "$BUILD_SHA" && "$RE_UEFI" == "$BUILD_SHA" ]] \
        && grep -qF "covers only 2 of the four legs" "$LOG2"; then
    CAPACITY_SKIPPED=1
    ok "the gate exited $S2 only because this host skipped both ${BIG_RAM_MIB}MiB legs and the two-leg receipt cannot be the four-leg claim; the measured 2GiB legs passed"
else
    bad "the restored discs still fail (exit $S2) -- the tree is left as it was found, but with no PASS"
    tail -12 "$LOG2" | sed 's/^/        /'
fi
if [[ "$RE_VERDICT" == "PASS" && "$RE_BIOS" == "$BUILD_SHA" && "$RE_UEFI" == "$BUILD_SHA" ]]; then
    ok "the minted receipt is a PASS and both legs name kernel $BUILD_SHA"
else
    bad "the re-earned receipt is not a PASS over this kernel (verdict ${RE_VERDICT:-unreadable}, bios ${RE_BIOS:-none}, uefi ${RE_UEFI:-none})"
fi
# Absent big legs mean the host skipped them (the gate says SKIP and leaves the
# claim at 2GiB); present ones have to name the same kernel as the rest.
if [[ -n "$RE_BIOS8$RE_UEFI8" ]]; then
    if [[ "$RE_BIOS8" == "$BUILD_SHA" || -z "$RE_BIOS8" ]] && [[ "$RE_UEFI8" == "$BUILD_SHA" || -z "$RE_UEFI8" ]]; then
        ok "and every ${BIG_RAM_MIB}MiB leg it ran names the same kernel ($BUILD_SHA)"
    else
        bad "a ${BIG_RAM_MIB}MiB leg names a different kernel ($BIG_LEG_BIOS ${RE_BIOS8:-none}, $BIG_LEG_UEFI ${RE_UEFI8:-none})"
    fi
elif CAPACITY_REASON="$(capacity_skip_big "$RECEIPT")"; then
    CAPACITY_SKIPPED=1
    ok "the gate measured no ${BIG_RAM_MIB}MiB leg on this host and recorded QEMU's reason -- unknown for lack of RAM, not passed: $CAPACITY_REASON"
else
    bad "the re-earned receipt has no ${BIG_RAM_MIB}MiB leg and records no skip reason: the leg vanished without a word"
fi
RE_BIOS_USE="$(receipt field "$RECEIPT" legs.bios.usable_mib || true)"
RE_BIOS8_USE="$(receipt field "$RECEIPT" legs.$BIG_LEG_BIOS.usable_mib || true)"
if [[ -n "$RE_BIOS_USE" && -n "$RE_BIOS8_USE" && -n "$WINDOW_MIB" \
      && "$RE_BIOS8_USE" -gt "$RE_BIOS_USE" && "$RE_BIOS8_USE" -le "$WINDOW_MIB" ]]; then
    ok "and the ${BIG_RAM_MIB}MiB BIOS leg counted $RE_BIOS8_USE MiB usable against $RE_BIOS_USE MiB at 2GiB, inside the ${WINDOW_MIB} MiB identity window"
elif CAPACITY_REASON="$(capacity_skip_big "$RECEIPT")"; then
    CAPACITY_SKIPPED=1
    ok "the ${BIG_RAM_MIB}MiB usable comparison is unknown here for lack of RAM, not passed: $CAPACITY_REASON"
else
    bad "the re-earned receipt's usable figures are missing or out of order (2GiB ${RE_BIOS_USE:-none}, ${BIG_RAM_MIB}MiB ${RE_BIOS8_USE:-none}, window ${WINDOW_MIB:-unknown})"
fi
# The usable count alone cannot show a big guest: the UEFI big leg counts 2033
# MiB against 2025 at 2GiB. The map fact is what proves the extra RAM reached the
# kernel, so a PASS receipt has to carry it -- a region on both big legs, and a
# measured "none" (0) on both 2GiB legs.
RE_BIOS_ABOVE="$(receipt field "$RECEIPT" legs.bios.ram_above_window_mib || true)"
RE_BIOS8_ABOVE="$(receipt field "$RECEIPT" legs.$BIG_LEG_BIOS.ram_above_window_mib || true)"
RE_UEFI_ABOVE="$(receipt field "$RECEIPT" legs.uefi.ram_above_window_mib || true)"
RE_UEFI8_ABOVE="$(receipt field "$RECEIPT" legs.$BIG_LEG_UEFI.ram_above_window_mib || true)"
if [[ -n "$RE_BIOS8_ABOVE" && -n "$RE_UEFI8_ABOVE" && "$RE_BIOS8_ABOVE" -gt 0 && "$RE_UEFI8_ABOVE" -gt 0 ]]; then
    ok "and both ${BIG_RAM_MIB}MiB legs record RAM above the identity window ($RE_BIOS8_ABOVE MiB BIOS, $RE_UEFI8_ABOVE MiB UEFI) -- the big guests really were big"
elif CAPACITY_REASON="$(capacity_skip_big "$RECEIPT")"; then
    CAPACITY_SKIPPED=1
    ok "the above-the-window map fact is unknown here for lack of RAM, not passed: $CAPACITY_REASON"
else
    bad "a ${BIG_RAM_MIB}MiB leg records no RAM above the identity window ($BIG_LEG_BIOS ${RE_BIOS8_ABOVE:-none}, $BIG_LEG_UEFI ${RE_UEFI8_ABOVE:-none}): its PASS is not evidence about a bigger guest"
fi
if [[ "$RE_BIOS_ABOVE" == "0" && "$RE_UEFI_ABOVE" == "0" ]]; then
    ok "and both 2GiB legs record a measured none (0 MiB), so the pair brackets the window"
else
    bad "a 2GiB leg does not record a measured absence above the window (bios ${RE_BIOS_ABOVE:-none}, uefi ${RE_UEFI_ABOVE:-none})"
fi
if grep -qF "the receipt covers this build" "$LOG2"; then
    ok "and the gate says the claim covers this build rather than being stale"
elif [[ "$RE_CAPACITY" -eq 1 ]] && grep -qF "covers only 2 of the four legs" "$LOG2"; then
    ok "and the gate refused the narrow two-leg claim here for lack of ${BIG_RAM_MIB}MiB host RAM -- unknown, not passed"
else
    bad "the gate did not confirm the new claim covers this build"
fi

# ---- kept receipt: a skipped big leg must not shrink a four-leg PASS ------
# The gate keeps an existing four-leg PASS receipt when a run measured fewer
# legs only because this host could not give QEMU the big-leg guest RAM. That
# path needs a skip, which a machine with enough RAM for the default size would
# never produce -- so this case asks the gate for a big-leg size no host here can
# back (1 TiB). QEMU refuses the guest RAM, the gate records the skip, and the
# receipt on disk is a four-leg PASS for the real discs and kernel at that size
# (the verified receipt with its big legs renamed). The gate must keep that
# receipt byte-for-byte instead of replacing it with the legs it measured. Only
# --uefi-boot is run: the receipt block runs for that flag too, so the case stays
# short and does not repeat the ten-minute BIOS console checks.
echo
echo "==> kept receipt: a full four-leg PASS must survive a host-memory skip"
FORCED_BIG_RAM=1048576
FORCED_LEG_BIOS="bios-$FORCED_BIG_RAM"
FORCED_LEG_UEFI="uefi-$FORCED_BIG_RAM"
cp "$RECEIPT" "$WORK/receipt-before-kept.json" 2>/dev/null || true
if python3 - "$TMP/receipt.json" "$RECEIPT" "$FORCED_BIG_RAM" "$BIG_LEG_BIOS" "$BIG_LEG_UEFI" <<'PY'
import json, sys
src, dst, forced, old_b, old_u = sys.argv[1:6]
doc = json.load(open(src, encoding="utf-8"))
legs = doc.get("legs") or {}
b, u = legs.pop(old_b, None), legs.pop(old_u, None)
if b is None or u is None:
    sys.exit(1)
b["ram_mib"] = int(forced)
u["ram_mib"] = int(forced)
legs[f"bios-{forced}"] = b
legs[f"uefi-{forced}"] = u
doc["legs"] = legs
doc.pop("skipped", None)
with open(dst, "w", encoding="utf-8") as out:
    json.dump(doc, out, indent=2, sort_keys=True)
    out.write("\n")
PY
then
    KEPT_BEFORE_SHA="$(disc_sha "$RECEIPT")"
    if [[ "$(receipt field "$RECEIPT" verdict || true)" == "PASS" \
          && -n "$(receipt field "$RECEIPT" "legs.$FORCED_LEG_BIOS.iso_sha256" || true)" \
          && -n "$(receipt field "$RECEIPT" "legs.$FORCED_LEG_UEFI.iso_sha256" || true)" ]]; then
        ok "put a four-leg PASS receipt for the real discs and kernel at ${FORCED_BIG_RAM}MiB on disk ($KEPT_BEFORE_SHA)"
    else
        bad "could not write a four-leg PASS receipt at ${FORCED_BIG_RAM}MiB for the keep test"
    fi
    LOG4="$WORK/check-live-kept.log"
    NYKERNEL_LIVE_ISO_BIG_RAM_MIB="$FORCED_BIG_RAM" \
        "$GATE" --uefi-boot > "$LOG4" 2>&1
    S4=$?
    if [[ "$S4" -eq 0 ]]; then
        ok "the gate passed with only the 2GiB UEFI leg measured (exit 0)"
    else
        bad "the gate exited $S4 when a big leg was skipped and the receipt was a full four-leg PASS"
        tail -12 "$LOG4" | sed 's/^/        /'
    fi
    if grep -qF "SKIP: -m $FORCED_BIG_RAM needs ${FORCED_BIG_RAM}MiB of guest RAM this host cannot give QEMU" "$LOG4"; then
        ok "the ${FORCED_BIG_RAM}MiB leg was skipped by the host, not booted"
    else
        bad "the gate did not record the ${FORCED_BIG_RAM}MiB leg as skipped for host RAM (this host may have backed the guest, so the case proved nothing)"
    fi
    if grep -qF "kept the existing four-leg receipt ($RECEIPT), not rewritten." "$LOG4"; then
        ok "the gate said it kept the existing four-leg receipt"
    else
        bad "the gate did not say it kept the existing four-leg receipt"
    fi
    KEPT_AFTER_SHA="$(disc_sha "$RECEIPT")"
    if [[ "$KEPT_AFTER_SHA" == "$KEPT_BEFORE_SHA" ]]; then
        ok "the receipt is byte-for-byte unchanged ($KEPT_AFTER_SHA) -- kept, not rewritten"
    else
        bad "the receipt changed during the skipped run ($KEPT_BEFORE_SHA -> $KEPT_AFTER_SHA): the gate did not keep it"
    fi
else
    bad "could not derive a ${FORCED_BIG_RAM}MiB four-leg receipt from $TMP/receipt.json for the keep test"
fi
# Put back the receipt run 3 left, so the tree-clean check below judges that run
# and not this case's synthetic claim.
if [[ -e "$WORK/receipt-before-kept.json" ]]; then
    cp "$WORK/receipt-before-kept.json" "$RECEIPT"
fi

# ---- leave the tree clean ------------------------------------------------
echo
echo "==> the tree this run leaves behind"
if receipt same "$TMP/receipt.json" "$RECEIPT"; then
    cp "$TMP/receipt.json" "$RECEIPT"
    ok "the re-earned receipt is the same claim as the recorded one (only 'generated' differed) -- recorded bytes restored"
elif [[ "$RE_CAPACITY" -eq 1 ]] \
        && [[ "$RE_VERDICT" == "PASS" && "$RE_BIOS" == "$BUILD_SHA" && "$RE_UEFI" == "$BUILD_SHA" ]]; then
    # This host could only measure the two 2GiB legs, so the two-leg receipt
    # run 3 minted is a lack-of-RAM artifact, not a new claim about the discs.
    # The recorded four-leg PASS still describes the same discs and kernel, so
    # restore its bytes and leave the tree as it was found.
    CAPACITY_SKIPPED=1
    cp "$TMP/receipt.json" "$RECEIPT"
    ok "the ${BIG_RAM_MIB}MiB legs were skipped for host RAM, so the two-leg receipt is not a new claim -- the recorded four-leg receipt is restored unchanged"
else
    KEEP_RECEIPT=1
    bad "$RECEIPT is a DIFFERENT claim from the recorded one -- it is kept, but it has to be committed before this check can pass"
fi
DIRTY_AFTER="$(git status --porcelain -- dist)"
if [[ -z "$DIRTY_AFTER" ]]; then
    ok "dist/ is unmodified: no disc, digest or receipt differs from the commit"
else
    bad "dist/ is dirty after the run:
$(printf '%s\n' "$DIRTY_AFTER" | sed 's/^/        /')"
fi

echo
if [[ "$FAILS" -ne 0 ]]; then
    echo "FAIL: $FAILS live-ISO self-check(s) did not hold -- the gate can pass an unbootable disc or inherit a stale claim"
    exit 1
fi
if [[ "$CAPACITY_SKIPPED" -eq 1 ]]; then
    echo "PASS (capacity-limited): a disc whose stub cannot load drove the gate red and minted FAIL with no booted kernel; the restored discs passed their 2GiB legs, the recorded four-leg receipt is unchanged and dist/ is clean. At least one ${BIG_RAM_MIB}MiB leg was SKIPPED because this host could not back the guest (QEMU's own words are quoted above), so the size-gated big-leg checks are unknown here and this run does NOT claim four legs."
    exit 0
fi
echo "PASS: a disc whose stub cannot load drove the gate red and minted FAIL with no booted kernel; the restored discs re-earned PASS and dist/ is clean"
