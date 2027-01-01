#!/usr/bin/env bash
#
# check_live_iso.sh -- verifies the LIVE ISO artifact, from outside.
#
# A binary in a repository is unattributable unless something checks it, so
# this gate answers three separate questions instead of one:
#
#   integrity     the ISO's sha256 matches dist/nyrqis-live.iso.sha256, so
#                 the file was not truncated or swapped after recording;
#   attribution   the /boot/kernel.elf INSIDE the ISO hashes to
#                 dist/nyrqis-live.kernel.sha256, so the image really holds
#                 the kernel build it claims (a stale artifact then fails
#                 instead of passing);
#   behaviour     (--boot) the disc actually boots and reaches the kernel's
#                 device-mode verdict plus the driver autoload transcript,
#                 measured through the serial console with -display none.
#                 It also boots the tablet entry with a USB mouse, moves the
#                 pointer across clock repaints, and checks the final
#                 screenshot has no leftover arrow pixels. It sends
#                 Ctrl+Alt+Del and Ctrl+Alt+P through the QEMU monitor and
#                 requires each shell request line plus QEMU exit. It also
#                 opens the live shell's file console (F2), types the
#                 status commands, punctuation, history, cursor-edit and
#                 no-pause key bursts (one over the 96-character input cap,
#                 two lines back to back), the error and limit paths (unknown
#                 command, save with no text, overwrite, long file name, full 16-file
#                 table with a save and a fill refused as file table is full,
#                 fill to 4096 bytes and 4097 refused, fill with no name, count 0
#                 and count 65537 refused, a non-number count and a count that
#                 overflows usize refused, the 65536 count cap refused by memfs
#                 as too large, 32 KiB total full, the mem counters at
#                 the full 16-file table and the full 32 KiB total, replacing a
#                 file at the full total and shrinking it, a filled file read
#                 back with the mem counters showing its file count and bytes,
#                 two names that differ only in case kept apart, a deleted
#                 middle file moved to the end of the list when saved again,
#                 remaining refusals and their order), and
#                 a save/read/list/delete sequence for notes.txt
#                 in the in-memory filesystem, requiring each memfs serial
#                 line. It closes the console while notes.txt exists and
#                 compares the Notes panel pixels against a baseline to prove
#                 the refresh, reopens the console with F2 and reads notes.txt
#                 back, then deletes notes.txt and proves the panel is
#                 restored. A second tablet boot proves the home Recent Files
#                 panel changes when a file is saved and returns after delete.
#                 The default desktop boot also screenshots the settled home
#                 before the welcome popup, the welcome card during its hold
#                 (taken after the kernel's hold-frame serial line), and the
#                 home after the popup closes: the popup rect must change
#                 during the popup and match the home again after it. The same
#                 popup check runs on the tablet entry too.
#
# --uefi-boot adds the UEFI disc (dist/nyrqis-live-uefi.iso): its digest is
# checked, and OVMF boots it so OUR signed stub is what loads the kernel.
# That disc has no extracted-kernel attribution because the kernel lives
# inside the stub binary inside the ESP: there is nothing on the disc whose
# digest is the kernel's. Its attribution is the build -- both discs come
# from one run of make_live_iso.sh against one target/kernel.elf -- and that
# limit is stated here rather than papered over with a weaker check.
#
# receipt       a boot verdict is evidence about ONE kernel build, and prose
#               in a log does not survive a rebuild: tomorrow's disc inherits
#               yesterday's "it booted". So a run that asks for a boot leg
#               also mints dist/nyrqis-live.boot-receipt.json, naming -- per
#               leg -- the sha256 of the kernel that leg actually booted
#               beside that leg's verdict: for the BIOS disc the digest of the
#               /boot/kernel.elf extracted from the disc (the file GRUB loads),
#               and for the UEFI disc the stub's own "kernel image sha256
#               computed" line, i.e. the digest it took over the bytes it
#               loaded (it dies rather than load a kernel that disagrees with it).
#               Beside the digest, a leg records the usable memory its kernel
#               counted (the "usable 4KiB frames" line): a count above the
#               identity window is frames the boot page tables never mapped, so
#               the gate bounds it rather than trusting the boot verdict alone.
#
#               That count cannot show that a BIG guest really was one: on this
#               host the UEFI leg counts 2033 MiB at the big-leg size and 2025 at
#               -m 2048,
#               so a guest that never received the extra RAM would still pass on
#               the number alone. Every build therefore prints the map fact
#               itself -- "memory map names RAM at or above the <n> MiB identity
#               window: <base> + <length>", or "names no RAM ..." -- and each
#               leg records it as ram_above_window_mib (0 when the kernel named
#               none) plus ram_above_window_base. A big leg whose kernel named
#               no such region FAILS: the guest it measured was not bigger than
#               the 2GiB one in the only way that matters. A 2GiB leg is expected
#               to name none and records that it did, which is what makes the
#               pair evidence instead of two similar counts.
#               A leg that never reached its verdict records neither: no booted
#               kernel and no usable count, because a digest or a frame count
#               left behind by a boot that died is evidence the leg does not
#               have. A red leg's transcript still holds both for the reader.
#               Every run of this script then
#               compares the receipt with the artefacts on disk, and a receipt
#               that names a different kernel or a different ISO fails the
#               check: no rebuild can silently inherit an old boot claim, it
#               has to earn a new one by booting again. A receipt records the
#               legs THAT run measured, so the full claim is the both-flag run.
#
#               A PASS is held to ALL FOUR legs, though: a receipt that reads
#               PASS but covers only two (a --boot-only run, or a host that
#               could not give QEMU the big-leg size) FAILS this check rather than
#               reading
#               as the boot claim for these discs. The big legs are the only
#               ones that can see a kernel whose frame count or fault sits above
#               the identity window, so a PASS that never ran them is evidence
#               about a smaller machine, not about what is in dist/. The legs it
#               did record are quoted and every missing one is accounted for, so
#               the refusal says what to run and where: --boot --uefi-boot on a
#               host with the big-leg size. A host without that RAM can still mint
#               the
#               two-leg receipt (it is not a kernel verdict), but it cannot mint
#               a green gate.
#
# Both boot legs run at TWO RAM sizes: -m 2048 (the long-standing coverage)
# and the big-leg size, BIG_RAM_MIB (6144 by default; override it with
# NYKERNEL_LIVE_ISO_BIG_RAM_MIB). The big runs are not redundant: below 4GiB
# firmware can only place memory inside the kernel's 4GiB identity window, so
# a stub loaded at its 5GiB preferred ImageBase -- the bug that killed the
# first 8GiB UEFI boot while every 2GiB boot passed -- is unreachable on the
# smaller machine. The big legs need that much host RAM QEMU can actually
# allocate. 6144 is chosen, not inherited: the legs only have to cross the
# 4GiB identity window, and the big-leg size leaves 2GiB above it while still
# fitting a
# host with 8GiB of RAM. The earlier 8GiB guest did not fit such a machine --
# QEMU refused it here ("cannot set up guest memory 'pc.ram'") -- which
# quietly turned a portable check into a machine-specific one. The size is
# one variable, so a bigger host can raise it without touching a leg.
# When this
# host cannot give QEMU that much, QEMU exits before the guest runs and says so
# on stderr ("cannot set up guest memory"); that leg is reported as SKIP and
# left out of the receipt, which records only the legs actually measured. A
# machine limit must not read as a kernel that failed to boot. Such a leg is
# NAMED in the receipt the gate mints, under "skipped", with QEMU's own stderr
# line. When every check of the run passes and the receipt on disk already is
# a four-leg PASS for the same discs and kernel, the gate keeps that receipt
# as it is instead: a host memory limit must not replace a good four-leg claim
# with a narrower two-leg one. tools/live_iso_selfcheck.sh refuses to run
# against a receipt that does not carry all four legs, and quotes this reason
# when there is one.
#
# The OTHER half of that contract -- that a disc which cannot boot drives this
# gate red and mints FAIL instead of inheriting the PASS already on disk -- is
# proved on the real artefacts by tools/live_iso_selfcheck.sh, which gives the
# UEFI disc an unloadable BOOTX64.EFI, requires the red verdict and the FAIL
# receipt, then restores the discs and re-earns the PASS.
#
# Usage: ./tools/check_live_iso.sh [--boot] [--uefi-boot] [--iso path]
#
# Exit status is 0 only when every requested check holds; each part names
# itself on failure. The extracted kernel goes to target/, never back into
# dist/.

set -uo pipefail
cd "$(dirname "$0")/.."

# QEMU/GRUB/binutils on a Windows host come from the one shared file (a
# no-op on Linux); tools/check_toolchain_sourcing.sh requires this line.
source tools/boot_env.sh || exit 1

# The big-leg guest size, in MiB -- the ONE place this number lives. Both
# discs boot at -m $BIG_RAM_MIB as well as -m 2048, and each leg is named
# after the size it actually ran (bios-<MiB> / uefi-<MiB>), so an override
# cannot be mistaken for the default in a receipt. 6144 is the default
# because the legs only have to cross the kernel's 4GiB identity window: it
# leaves 2GiB above it and still fits a host with 8GiB of RAM, where an 8GiB
# guest was refused outright ("cannot set up guest memory"). Raise it on a
# bigger host with NYKERNEL_LIVE_ISO_BIG_RAM_MIB=8192; tools/live_iso_selfcheck.sh
# reads the same variable and hands it to this gate.
BIG_RAM_MIB="${NYKERNEL_LIVE_ISO_BIG_RAM_MIB:-6144}"
[[ "$BIG_RAM_MIB" =~ ^[0-9]+$ ]] || {
    echo "NYKERNEL_LIVE_ISO_BIG_RAM_MIB must be guest MiB as an integer, got '$BIG_RAM_MIB'" >&2
    exit 2
}
BIG_LEG_BIOS="bios-$BIG_RAM_MIB"
BIG_LEG_UEFI="uefi-$BIG_RAM_MIB"

ISO="dist/nyrqis-live.iso"
BOOT=0
UEFI_BOOT=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --boot) BOOT=1; shift ;;
        --uefi-boot) UEFI_BOOT=1; shift ;;
        --iso) ISO="$2"; shift 2 ;;
        -h|--help) sed -n '2,/^$/p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

FAILS=0
ok()  { echo "  OK: $*"; }
bad() { echo "  FAIL: $*"; FAILS=$((FAILS + 1)); }

# The receipt and the build digest it has to agree with. A leg is recorded as
# "<verdict>:<iso sha256>:<kernel the boot actually loaded>" and only once that
# leg has been measured in THIS run -- a leg nobody booted is left out rather
# than copied forward from an older receipt, which is the whole point.
RECEIPT="dist/nyrqis-live.boot-receipt.json"
KERNEL_SHA_FILE="dist/nyrqis-live.kernel.sha256"
KERNEL_BUILD_SHA=""
[[ -s "$KERNEL_SHA_FILE" ]] && KERNEL_BUILD_SHA="$(tr -d '\n\r' < "$KERNEL_SHA_FILE")"
LEG_BIOS=""
LEG_UEFI=""
LEG_BIOS_BIG=""
LEG_UEFI_BIG=""
HOST_SKIPS=0
# Why a big leg was not measured, in QEMU's words -- minted into the receipt.
SKIP_BIOS_BIG=""
SKIP_UEFI_BIG=""
# What each leg's kernel counted as usable, taken from its own transcript.
REC_BIOS_USABLE_MIB=""
REC_BIOS_BIG_USABLE_MIB=""
REC_UEFI_USABLE_MIB=""
REC_UEFI_BIG_USABLE_MIB=""
# And the map fact the usable count cannot carry: the first Available region at
# or above the identity window, from the kernel's own report. Base is empty when
# the kernel named none; the MiB figure is 0 then (a measured absence) and empty
# only when the leg produced no such line at all.
REC_BIOS_ABOVE_BASE=""
REC_BIOS_ABOVE_MIB=""
REC_BIOS_BIG_ABOVE_BASE=""
REC_BIOS_BIG_ABOVE_MIB=""
REC_UEFI_ABOVE_BASE=""
REC_UEFI_ABOVE_MIB=""
REC_UEFI_BIG_ABOVE_BASE=""
REC_UEFI_BIG_ABOVE_MIB=""

# The reason the receipt records for a leg it did not measure. Exit 1 when
# there is no such entry, which is how an older, two-leg receipt reads.
receipt_skipped_reason() {
    python3 - "$RECEIPT" "$1" <<'PY'
import json, sys
try:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    sys.exit(1)
for entry in doc.get("skipped") or []:
    if entry.get("leg") == sys.argv[2] and entry.get("reason"):
        print(entry["reason"])
        sys.exit(0)
sys.exit(1)
PY
}

# One field out of the receipt, addressed as a dotted path. Exit 1 when the
# receipt, the path or the value is absent -- callers treat that as "no claim".
receipt_field() {
    python3 - "$RECEIPT" "$1" <<'PY'
import json, sys
try:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    sys.exit(1)
cur = doc
for key in sys.argv[2].split("."):
    if not isinstance(cur, dict) or key not in cur:
        sys.exit(1)
    cur = cur[key]
if cur is None:
    sys.exit(1)
print("true" if cur is True else "false" if cur is False else cur)
PY
}

# True when the receipt on disk is a PASS for this kernel and these discs that
# already covers all four legs. A run whose big legs were skipped for lack of
# host memory keeps such a receipt instead of shrinking it to two legs.
receipt_is_full_pass_for_discs() {
    [[ -s "$RECEIPT" ]] || return 1
    [[ "$(receipt_field verdict || true)" == "PASS" ]] || return 1
    [[ -n "$KERNEL_BUILD_SHA" && "$(receipt_field kernel_sha256 || true)" == "$KERNEL_BUILD_SHA" ]] || return 1
    local leg iso recorded now
    for leg in bios uefi "$BIG_LEG_BIOS" "$BIG_LEG_UEFI"; do
        recorded="$(receipt_field "legs.$leg.iso_sha256" || true)"
        [[ -n "$recorded" ]] || return 1
        case "$leg" in
            uefi*) iso="dist/nyrqis-live-uefi.iso" ;;
            *)     iso="dist/nyrqis-live.iso" ;;
        esac
        [[ -s "$iso" ]] || return 1
        now="$(sha256sum "$iso" | cut -d' ' -f1)"
        [[ "$now" == "$recorded" ]] || return 1
    done
    return 0
}

# Write the receipt from this run's measurements. Kept in python because the
# file is read by machines and a half-written JSON document must never be the
# thing a later run diffs: the write goes to a temporary beside it and is
# renamed into place.
mint_receipt() {
    RECEIPT_PATH="$RECEIPT" REC_VERDICT="$1" \
    REC_KERNEL="$KERNEL_BUILD_SHA" REC_BIOS="$LEG_BIOS" REC_UEFI="$LEG_UEFI" \
    REC_BIOS_BIG="$LEG_BIOS_BIG" REC_UEFI_BIG="$LEG_UEFI_BIG" \
    REC_BIOS_USABLE="$REC_BIOS_USABLE_MIB" REC_BIOS_BIG_USABLE="$REC_BIOS_BIG_USABLE_MIB" \
    REC_UEFI_USABLE="$REC_UEFI_USABLE_MIB" REC_UEFI_BIG_USABLE="$REC_UEFI_BIG_USABLE_MIB" \
    REC_BIOS_ABOVE_BASE="$REC_BIOS_ABOVE_BASE" REC_BIOS_ABOVE_MIB="$REC_BIOS_ABOVE_MIB" \
    REC_BIOS_BIG_ABOVE_BASE="$REC_BIOS_BIG_ABOVE_BASE" REC_BIOS_BIG_ABOVE_MIB="$REC_BIOS_BIG_ABOVE_MIB" \
    REC_UEFI_ABOVE_BASE="$REC_UEFI_ABOVE_BASE" REC_UEFI_ABOVE_MIB="$REC_UEFI_ABOVE_MIB" \
    REC_UEFI_BIG_ABOVE_BASE="$REC_UEFI_BIG_ABOVE_BASE" REC_UEFI_BIG_ABOVE_MIB="$REC_UEFI_BIG_ABOVE_MIB" \
    REC_SKIP_BIOS_BIG="$SKIP_BIOS_BIG" REC_SKIP_UEFI_BIG="$SKIP_UEFI_BIG" \
    REC_BIG_RAM="$BIG_RAM_MIB" \
    python3 - <<'PY'
import json, os, time

big_ram = int(os.environ["REC_BIG_RAM"])

def leg(spec, iso, source, ram, usable, above_base, above_mib):
    if not spec:
        return None
    verdict, iso_sha, booted_kernel = spec.split(":", 2)
    build = os.environ.get("REC_KERNEL") or None
    return {
        "iso": iso,
        "iso_sha256": iso_sha or None,
        "ram_mib": ram,
        "verdict": verdict,
        "booted_kernel_sha256": booted_kernel or None,
        "booted_kernel_source": source,
        "matches_build_digest": bool(booted_kernel and build and booted_kernel == build),
        "usable_mib": int(usable) if usable else None,
        "usable_mib_source": (
            "the kernel's 'usable 4KiB frames' line in this leg's serial transcript"
            if usable else None
        ),
        # The map fact the usable count cannot carry: 0 MiB means the kernel
        # explicitly named no RAM at or above the identity window, None means
        # the leg produced no such line (and therefore no evidence either way).
        "ram_above_window_mib": int(above_mib) if above_mib != "" else None,
        "ram_above_window_base": above_base or None,
        "ram_above_window_source": (
            "the kernel's 'memory map names RAM at or above the <n> MiB identity window' "
            "line (or 'names no RAM ...') in this leg's serial transcript"
            if above_mib != "" else None
        ),
    }

doc = {
    "gate": "check_live_iso.sh",
    "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "verdict": os.environ["REC_VERDICT"],
    "kernel_sha256": os.environ.get("REC_KERNEL") or None,
    "kernel_sha256_source": "dist/nyrqis-live.kernel.sha256, the build both discs come from",
    "legs": {},
}
bios = leg(os.environ.get("REC_BIOS", ""), "dist/nyrqis-live.iso",
           "/boot/kernel.elf inside the disc -- the file GRUB loaded", 2048,
           os.environ.get("REC_BIOS_USABLE", ""),
           os.environ.get("REC_BIOS_ABOVE_BASE", ""), os.environ.get("REC_BIOS_ABOVE_MIB", ""))
uefi = leg(os.environ.get("REC_UEFI", ""), "dist/nyrqis-live-uefi.iso",
           "the stub's sha256 of the kernel bytes it loaded (its 'kernel image sha256 computed' line)", 2048,
           os.environ.get("REC_UEFI_USABLE", ""),
           os.environ.get("REC_UEFI_ABOVE_BASE", ""), os.environ.get("REC_UEFI_ABOVE_MIB", ""))
bios8 = leg(os.environ.get("REC_BIOS_BIG", ""), "dist/nyrqis-live.iso",
            "/boot/kernel.elf inside the disc -- the file GRUB loaded", big_ram,
            os.environ.get("REC_BIOS_BIG_USABLE", ""),
            os.environ.get("REC_BIOS_BIG_ABOVE_BASE", ""), os.environ.get("REC_BIOS_BIG_ABOVE_MIB", ""))
uefi8 = leg(os.environ.get("REC_UEFI_BIG", ""), "dist/nyrqis-live-uefi.iso",
            "the stub's sha256 of the kernel bytes it loaded (its 'kernel image sha256 computed' line)", big_ram,
            os.environ.get("REC_UEFI_BIG_USABLE", ""),
            os.environ.get("REC_UEFI_BIG_ABOVE_BASE", ""), os.environ.get("REC_UEFI_BIG_ABOVE_MIB", ""))
for name, entry in (("bios", bios), ("uefi", uefi), (f"bios-{big_ram}", bios8), (f"uefi-{big_ram}", uefi8)):
    if entry:
        doc["legs"][name] = entry

# A leg the host could not run is evidence too: it says what this machine is
# not, and without it a two-leg receipt cannot be told from an older gate's.
skipped = []
for name, reason in ((f"bios-{big_ram}", os.environ.get("REC_SKIP_BIOS_BIG", "")),
                     (f"uefi-{big_ram}", os.environ.get("REC_SKIP_UEFI_BIG", ""))):
    if reason:
        skipped.append({
            "leg": name,
            "ram_mib": big_ram,
            "reason": reason,
            "reason_source": "qemu's stderr, from the start-up that refused the guest RAM",
        })
if skipped:
    doc["skipped"] = skipped
path = os.environ["RECEIPT_PATH"]
# Same claim, same file: do not bump 'generated' or rewrite the receipt when
# every measured field matches, so a passing run leaves the tree clean.
old = None
try:
    with open(path, encoding="utf-8") as inp:
        old = json.load(inp)
except Exception:
    old = None
if isinstance(old, dict):
    old_body = {k: v for k, v in old.items() if k != "generated"}
    new_body = {k: v for k, v in doc.items() if k != "generated"}
    if old_body == new_body and isinstance(old.get("generated"), str):
        doc = old
        write = False
    else:
        write = True
else:
    write = True
if write:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as out:
        json.dump(doc, out, indent=2, sort_keys=True)
        out.write("\n")
    os.replace(tmp, path)
print(f"receipt: {path}")
for name in sorted(doc["legs"]):
    entry = doc["legs"][name]
    print(f"         {name}: {entry['verdict']}, booted kernel {entry['booted_kernel_sha256'] or 'unrecorded'}, "
          f"usable {entry['usable_mib'] if entry['usable_mib'] is not None else 'unrecorded'} MiB, "
          f"RAM above window {entry['ram_above_window_mib'] if entry['ram_above_window_mib'] is not None else 'unrecorded'} MiB")
for entry in doc.get("skipped", []):
    print(f"         skipped {entry['leg']}: {entry['reason']}")
print(f"         kernel this claim covers: {doc['kernel_sha256'] or 'unrecorded'}")
PY
}

[[ -s "$ISO" ]] || { echo "FAIL: $ISO missing -- run ./tools/make_live_iso.sh"; exit 1; }

echo "==> integrity"
if [[ -s "$ISO.sha256" ]]; then
    WANT="$(cut -d' ' -f1 "$ISO.sha256")"
    GOT="$(sha256sum "$ISO" | cut -d' ' -f1)"
    if [[ "$WANT" == "$GOT" ]]; then
        ok "sha256 matches the recorded digest ($GOT)"
    else
        bad "sha256 is $GOT but $ISO.sha256 records $WANT -- the artifact is not the one recorded"
    fi
else
    bad "$ISO.sha256 missing: the artifact has no recorded digest"
fi

echo "==> attribution (the kernel inside the image)"
KERNEL_SHA_FILE="${ISO%.iso}.kernel.sha256"
EXTRACT="target/live-iso-kernel.elf"
rm -f "$EXTRACT"
if command -v xorriso >/dev/null 2>&1; then
    xorriso -osirrox on -indev "$ISO" -extract /boot/kernel.elf "$EXTRACT" >/dev/null 2>&1
    if [[ -s "$EXTRACT" && -s "$KERNEL_SHA_FILE" ]]; then
        EMBEDDED="$(sha256sum "$EXTRACT" | cut -d' ' -f1)"
        WANT="$(tr -d '\n\r' < "$KERNEL_SHA_FILE")"
        if [[ "$EMBEDDED" == "$WANT" ]]; then
            ok "the image carries the recorded kernel build ($EMBEDDED)"
        else
            bad "the image carries kernel $EMBEDDED but $KERNEL_SHA_FILE records $WANT -- the ISO is stale relative to the digest"
        fi
        # The discs are built from a STRIPPED kernel, and make_live_iso.sh
        # refuses to package an unstripped one -- because that kernel is
        # embedded once by GRUB and twice by the UEFI stub, so its .debug_*
        # sections cost 8.4 MiB per copy and no loader ever reads them. That
        # guard covers the packaging; this one reads the section table back out
        # of the disc, so an artefact that reached dist/ some other way (an
        # older packaging, a hand-made image) fails here instead of passing on
        # its digest alone.
        if command -v readelf >/dev/null 2>&1; then
            DEBUG_SECTIONS="$(readelf -S -W "$EXTRACT" 2>/dev/null \
                | awk '$3 ~ /^\.debug_/ {print $3}' | sort -u | tr '\n' ' ')"
            if [[ -n "$DEBUG_SECTIONS" ]]; then
                bad "the disc's /boot/kernel.elf still carries debug sections (${DEBUG_SECTIONS% }): it was packaged unstripped, which make_live_iso.sh refuses"
            else
                ok "and it carries no debug sections (the packaging strip ran)"
            fi
        else
            echo "  note: readelf absent -- the packaged kernel's debug sections were not checked"
        fi
        if [[ -s target/kernel.elf ]]; then
            BUILT="$(sha256sum target/kernel.elf | cut -d' ' -f1)"
            if [[ "$BUILT" == "$EMBEDDED" ]]; then
                ok "and that is the kernel this tree just built"
            else
                echo "  note: target/kernel.elf is $BUILT, the image holds $EMBEDDED (a rebuild since packaging; not a failure of the artifact)"
            fi
        fi
    else
        bad "could not extract /boot/kernel.elf or read $KERNEL_SHA_FILE"
    fi
else
    echo "  note: xorriso absent -- attribution check skipped (install xorriso)"
fi

# Did this boot never happen because the HOST could not furnish the guest RAM?
# $1 is the RAM the leg asked for, $2 that boot's QEMU stderr. QEMU refuses to
# start in that case (it exits before the guest runs) and says so on stderr --
# "cannot set up guest memory 'pc.ram'" on this Windows build, other wordings
# elsewhere -- so this is evidence about the machine, not about the disc.
# Only the big legs may be skipped this way: a 2GiB refusal means the gate's
# own machine cannot run the long-standing leg, which is a harness fault and
# must stay red rather than quietly shrinking the claim.
host_ram_refusal() {
    local ram="$1" err="$2"
    [[ "$ram" == "$BIG_RAM_MIB" ]] || return 1
    [[ -s "$err" ]] || return 1
    grep -qiE "cannot set up guest memory|cannot allocate|failed to allocate|out of memory|not enough memory" "$err"
}

# Report a big leg the host could not run, in the gate's own output and in
# words that cannot be mistaken for a kernel verdict. The leg's LEG_* variable
# stays empty, so "legs" lists only what was measured -- but the leg is not
# silently gone: its name and QEMU's own refusal go into "skipped", so whoever
# reads the receipt can tell a machine limit from a gate that never had the leg.
# $3 is the leg name (bios-<MiB> / uefi-<MiB>).
skip_host_ram() {
    local ram="$1" err="$2" leg="$3" reason
    reason="$(sed -n '1p' "$err" | tr -d '\r')"
    case "$leg" in
        "$BIG_LEG_BIOS") SKIP_BIOS_BIG="$reason" ;;
        "$BIG_LEG_UEFI") SKIP_UEFI_BIG="$reason" ;;
    esac
    HOST_SKIPS=$((HOST_SKIPS + 1))
    echo "  SKIP: -m $ram needs ${BIG_RAM_MIB}MiB of guest RAM this host cannot give QEMU (it refused to start: $reason)"
    echo "        that is a limit of the machine running the gate, NOT a verdict about this disc; the receipt records it under 'skipped'"
}

# The kernel prints the memory it counted once, before the verdict:
#   multiboot: memory map parsed, 786303 usable 4KiB frames (3071 MiB)
# That number is the evidence that a boot saw the RAM below the identity window
# -- and nothing above it, which is what the big legs exist to expose.
usable_mib_from() {
    sed -n 's/.*usable 4KiB frames (\([0-9][0-9]*\) MiB).*/\1/p' "$1" | tail -1
}

# The window's size, read from its ONE definition rather than repeated here.
identity_window_mib() {
    local expr
    expr="$(sed -n 's/.*pub const IDENTITY_WINDOW_BYTES: *u64 *= *\([^;]*\);.*/\1/p' src/identity_window.rs | head -1)"
    [[ -n "$expr" ]] || return 1
    python3 -c "print(int($expr) // (1024 * 1024))" 2>/dev/null
}

# A count above the window means the frame allocator counted memory the boot
# page tables never mapped -- the first write there triple-faults. Below 4GiB
# every frame is inside the window, so only a big guest can show this at all.
check_identity_window() {
    local usable="$1" ram="$2" log="$3" window
    if [[ -z "$usable" ]]; then
        bad "the -m $ram boot printed no usable-memory line -- the kernel's frame count cannot be checked (see $log)"
        return
    fi
    window="$(identity_window_mib || true)"
    if [[ -z "$window" ]]; then
        echo "  note: could not read IDENTITY_WINDOW_BYTES from src/identity_window.rs -- $usable MiB usable left unbounded"
        return
    fi
    if [[ "$usable" -gt "$window" ]]; then
        bad "the kernel counted $usable MiB usable at -m $ram, above the ${window} MiB identity window -- it counted frames a 32-bit pointer cannot reach"
    else
        ok "and it counted $usable MiB usable, inside the ${window} MiB identity window (-m $ram)"
    fi
}

# ---- RAM above the identity window: the big-guest evidence ---------------
# A 2GiB guest cannot have any, so the big legs exist to see something the
# small ones cannot. The usable count is a weak witness (2033 MiB against 2025
# on this host), so each leg also records the map fact the kernel prints, and an
# big leg that names none FAILS rather than passing on a number two digits
# larger than the small leg's.
#
# Echoes "<base> <length>" when the map names a region at/above the window,
# "none" when it explicitly names none, and NOTHING when the transcript has no
# such line -- an older kernel is not evidence about this guest.
ram_above_window_from() {
    local log="$1"
    if grep -q "memory map names RAM at or above the .*identity window:" "$log" 2>/dev/null; then
        sed -n 's/.*identity window: \(0x[0-9a-f]*\) + \(0x[0-9a-f]*\).*/\1 \2/p' "$log" | tail -1
    elif grep -q "memory map names no RAM at or above the .*identity window" "$log" 2>/dev/null; then
        echo none
    fi
}

# Judge that fact and record it. RAM_ABOVE_BASE / RAM_ABOVE_MIB are what the
# receipt takes: 0 MiB means the kernel named none (a measured absence), empty
# means the leg produced no evidence. Only the big legs require a region.
RAM_ABOVE_BASE=""
RAM_ABOVE_MIB=""
check_ram_above_window() {
    local ram="$1" seen="$2" log="$3" base length mib
    RAM_ABOVE_BASE=""
    RAM_ABOVE_MIB=""
    if [[ -z "$seen" ]]; then
        bad "the -m $ram boot printed no memory-map line about RAM at or above the identity window -- the kernel predates that report, so a big guest cannot be told from a small one (see $log)"
        return
    fi
    if [[ "$seen" == "none" ]]; then
        if [[ "$ram" == "$BIG_RAM_MIB" ]]; then
            bad "the -m $ram boot's map named NO RAM at or above the identity window -- this guest never received the memory the ${BIG_RAM_MIB}MiB legs exist to test, so its PASS would be a claim about a 2GiB machine (see $log)"
        else
            RAM_ABOVE_MIB=0
            ok "and its map named no RAM at or above the identity window (-m $ram), as a 2GiB guest should"
        fi
        return
    fi
    base="${seen%% *}"
    length="${seen##* }"
    mib=$(( length / 1048576 ))
    if [[ "$mib" -le 0 ]]; then
        bad "the -m $ram boot's map named RAM at or above the identity window with no usable length ($base + $length) -- that is not evidence of a bigger guest"
        return
    fi
    RAM_ABOVE_BASE="$base"
    RAM_ABOVE_MIB="$mib"
    ok "and its map names RAM at or above the identity window at $base + $length ($mib MiB) (-m $ram)"
}

# Boot the BIOS disc at $1 MiB and require the transcript the verdict needs.
# Wait for the TRANSCRIPT, not for a wall clock: a live disc stays up (there
# is no exit of its own), but a fixed timeout is a claim about how fast the
# chain prints, and the platform identity cycle redraws five full surfaces
# before the device transcript -- a 120 s cut ended such a log mid-cycle on a
# disc that was booting fine. The poll stops when the evidence is in and
# still bounds a real hang.
bios_boot_transcript() {
    local ram="$1" log="$2"
    rm -f "$log" "$log.qemu"
    qemu-system-x86_64 \
        -cdrom "$ISO" -m "$ram" -serial "file:$log" -display none -no-reboot \
        >/dev/null 2>"$log.qemu" &
    local pid=$!
    for _ in $(seq 1 900); do
        if grep -q "device-mode: desktop (source: kernel cmdline)" "$log" 2>/dev/null \
           && grep -q "devices:   framebuffer    display  bound" "$log" 2>/dev/null \
           && grep -q "devices:   ps2-aux        input    bound" "$log" 2>/dev/null; then
            break
        fi
        kill -0 "$pid" 2>/dev/null || break
        sleep 1
    done
    kill "$pid" 2>/dev/null
    wait "$pid" 2>/dev/null
    grep -q "device-mode: desktop (source: kernel cmdline)" "$log" \
       && grep -q "devices:   framebuffer    display  bound" "$log" \
       && grep -q "devices:   ps2-aux        input    bound" "$log" \
       && grep -q "read-back verified" "$log"
}

# QEMU on Windows needs a native path for its screendump target; an MSYS
# /c/... path is not one. On Unix hosts cygpath is absent and the path passes
# through unchanged.
native_path() {
    if command -v cygpath >/dev/null 2>&1; then
        cygpath -m "$1"
    else
        printf '%s\n' "$1"
    fi
}

# Ask the QEMU monitor (fd 3) for a screendump into repo-relative $1 and wait
# until the PPM stops growing.
monitor_screendump() {
    local rel="$1" nat size prev=0 i=0
    nat="$(native_path "$rel")"
    rm -f "$rel"
    printf 'screendump %s\n' "$nat" >&3
    while [[ $i -lt 80 ]]; do
        if [[ -s "$rel" ]]; then
            size="$(wc -c < "$rel" 2>/dev/null | tr -d ' ')"
            if [[ -n "$size" && "$size" == "$prev" ]]; then
                return 0
            fi
            prev="$size"
        fi
        sleep 0.1
        i=$((i + 1))
    done
    return 1
}

# Pull one token (name=x,y,w,h or name=none) from the shell's live panels line.
panel_token() {
    local spec="$1" name="$2" tok
    for tok in $spec; do
        if [[ "$tok" == "$name="* ]]; then
            printf '%s\n' "$tok"
            return 0
        fi
    done
    return 1
}

# Compare kernel-reported panel rects between two PPM screenshots.
# $1 = changed (each named panel must differ) or same (must match exactly).
panel_compare_python() {
    python3 - "$@" <<'PY'
import sys

mode, base_path, shot_path = sys.argv[1:4]
rects = []
for spec in sys.argv[4:]:
    name, _, rest = spec.partition('=')
    if rest == 'none':
        continue
    x, y, w, h = (int(v) for v in rest.split(','))
    rects.append((name, x, y, w, h))


def read_ppm(path):
    with open(path, 'rb') as f:
        data = f.read()
    fields = []
    i = 0
    while len(fields) < 4:
        while i < len(data) and data[i:i + 1].isspace():
            i += 1
        if data[i:i + 1] == b'#':
            while i < len(data) and data[i] != 0x0A:
                i += 1
            continue
        start = i
        while i < len(data) and not data[i:i + 1].isspace():
            i += 1
        fields.append(data[start:i])
    i += 1
    if fields[0] != b'P6' or int(fields[3]) != 255:
        raise SystemExit('%s is not an 8-bit P6 PPM' % path)
    w, h = int(fields[1]), int(fields[2])
    return w, h, data[i:]


base = read_ppm(base_path)
shot = read_ppm(shot_path)
w, h, pa = base
if (w, h) != (shot[0], shot[1]):
    raise SystemExit('screenshot sizes differ: %dx%d vs %dx%d' % (w, h, shot[0], shot[1]))
pb = shot[2]
if not rects:
    raise SystemExit('no panel rect named')
counts = []
for name, x, y, rw, rh in rects:
    if x < 0 or y < 0 or x + rw > w or y + rh > h:
        raise SystemExit('%s rect %d,%d,%d,%d is outside %dx%d' % (name, x, y, rw, rh, w, h))
    diff = 0
    for yy in range(y, y + rh):
        row = yy * w * 3
        for xx in range(x, x + rw):
            off = row + xx * 3
            if pa[off:off + 3] != pb[off:off + 3]:
                diff += 1
    counts.append((name, diff))
if mode == 'changed':
    bad = ['%s unchanged' % name for name, diff in counts if diff <= 20]
    if bad:
        print('; '.join(bad))
        sys.exit(1)
    print(', '.join('%s %d px changed' % (name, diff) for name, diff in counts))
else:
    bad = ['%s changed by %d px' % (name, diff) for name, diff in counts if diff != 0]
    if bad:
        print('; '.join(bad))
        sys.exit(1)
    print(', '.join('%s 0 px changed' % name for name, diff in counts))
PY
}

# ---- live session helpers -------------------------------------------------
# One QEMU monitor session runs at a time: start it, drive the guest over
# the monitor, read its serial log, stop it. Callers pass extra QEMU args
# after the two log paths (for example -vga std or a USB mouse).
QEMU_PID=""
QEMU_DRAIN=""
QEMU_MON_OPEN=0
QEMU_LOG=""
QEMU_QLOG=""

qemu_monitor_stop() {
    if [[ "$QEMU_MON_OPEN" -eq 1 ]]; then
        printf 'quit\n' >&3 2>/dev/null || true
    fi
    if [[ -n "$QEMU_DRAIN" ]]; then
        kill "$QEMU_DRAIN" 2>/dev/null || true
    fi
    if [[ "$QEMU_MON_OPEN" -eq 1 ]]; then
        exec 3>&- 2>/dev/null || true
    fi
    QEMU_MON_OPEN=0
    QEMU_DRAIN=""
    if [[ -n "$QEMU_PID" ]]; then
        local i=0
        while kill -0 "$QEMU_PID" 2>/dev/null && [[ $i -lt 20 ]]; do
            sleep 0.25
            i=$((i + 1))
        done
        if kill -0 "$QEMU_PID" 2>/dev/null; then
            if [[ -r "/proc/$QEMU_PID/winpid" ]]; then
                taskkill //F //PID "$(cat "/proc/$QEMU_PID/winpid")" >/dev/null 2>&1 || true
            else
                kill "$QEMU_PID" 2>/dev/null || true
            fi
        fi
        wait "$QEMU_PID" 2>/dev/null || true
    fi
    QEMU_PID=""
}

qemu_monitor_start() {
    local log="$1" qlog="$2"
    shift 2
    local port=$((6000 + RANDOM % 900))
    QEMU_LOG="$log"
    QEMU_QLOG="$qlog"
    QEMU_PID=""
    QEMU_DRAIN=""
    QEMU_MON_OPEN=0
    rm -f "$log" "$qlog"
    qemu-system-x86_64 \
        -cdrom "$ISO" -m 1024 \
        -serial "file:$log" -display none \
        -monitor "tcp:127.0.0.1:$port,server,nowait" -no-reboot "$@" \
        >"$qlog" 2>&1 &
    QEMU_PID=$!
    local i
    for i in $(seq 1 80); do
        if { exec 3<>"/dev/tcp/127.0.0.1/$port"; } 2>/dev/null; then
            QEMU_MON_OPEN=1
            break
        fi
        kill -0 "$QEMU_PID" 2>/dev/null || break
        sleep 0.25
    done
    if [[ "$QEMU_MON_OPEN" -ne 1 ]]; then
        qemu_monitor_stop
        return 1
    fi
    cat <&3 >/dev/null 2>&1 &
    QEMU_DRAIN=$!
}

trap 'qemu_monitor_stop' EXIT

monitor_sendkey() {
    printf 'sendkey %s\n' "$1" >&3
}

# Wait until $1 appears in the serial log, for at most $2 seconds (default 300).
# Fails early if QEMU exits. A fixed timeout would be a claim about boot speed.
qemu_wait_log() {
    local want="$1" seconds="${2:-300}" spins i=0
    spins=$((seconds * 4))
    while [[ $i -lt $spins ]]; do
        grep -aqF "$want" "$QEMU_LOG" 2>/dev/null && return 0
        kill -0 "$QEMU_PID" 2>/dev/null || return 1
        sleep 0.25
        i=$((i + 1))
    done
    return 1
}

qemu_wait_shell() {
    qemu_wait_log "shell: live session" 1200
}

# GRUB's menu is on the display: pick the second entry, "Nyrqis (tablet)".
qemu_select_tablet() {
    sleep 2.5
    monitor_sendkey down
    sleep 0.4
    monitor_sendkey ret
    qemu_wait_log "device-mode: tablet (source: kernel cmdline)" 300
}

# Serial-wait mode. By default wait_serial looks at the whole serial log.
# After wait_serial_only_new it starts at SERIAL_OFFSET, the byte just past
# the newline of the last matched line, so old identical lines cannot pass a
# later check. wait_serial_all returns to the whole-log mode.
SERIAL_OFFSET=""
wait_serial_all() {
    SERIAL_OFFSET=""
}
wait_serial_only_new() {
    SERIAL_OFFSET=0
}

wait_serial() {
    if [[ -z "$SERIAL_OFFSET" ]]; then
        qemu_wait_log "$1" 60
        return
    fi
    local want="$1" spins=240 rel abs rest
    while [[ $spins -gt 0 ]]; do
        rel="$(tail -c "+$((SERIAL_OFFSET + 1))" "$QEMU_LOG" 2>/dev/null | grep -aboF -m1 -- "$want" 2>/dev/null | head -n 1 | cut -d: -f1)"
        if [[ -n "$rel" ]]; then
            abs=$((SERIAL_OFFSET + rel))
            rest="$(tail -c "+$((abs + 1))" "$QEMU_LOG" 2>/dev/null | head -n 1 | wc -c)"
            rest="${rest// /}"
            SERIAL_OFFSET=$((abs + rest))
            return 0
        fi
        kill -0 "$QEMU_PID" 2>/dev/null || return 1
        sleep 0.25
        spins=$((spins - 1))
    done
    return 1
}

# Read the last live panels line from the serial log and return one panel
# token (name=x,y,w,h or name=none).
panel_spec() {
    local specs
    specs="$(tr -d '\r' < "$QEMU_LOG" | sed -n 's/^  shell: live panels //p' | tail -1)"
    panel_token "$specs" "$1"
}

# Send one key or line through the QEMU monitor. A short pause between keys
# lets the IRQ deliver each make/break pair in order. Symbols with a Shift form
# go through Shift, testing the console's own Shift handling.
# Map one character to its QEMU sendkey name (space->spc, dot->dot, and so on).
console_key_name() {
    local ch="$1" key
    case "$ch" in
        " ") key="spc" ;;
        [A-Z]) key="shift-${ch,,}" ;;
        [a-z0-9]) key="$ch" ;;
        "!") key="shift-1" ;;
        "@") key="shift-2" ;;
        "#") key="shift-3" ;;
        "$") key="shift-4" ;;
        "%") key="shift-5" ;;
        "^") key="shift-6" ;;
        "&") key="shift-7" ;;
        "*") key="shift-8" ;;
        "(") key="shift-9" ;;
        ")") key="shift-0" ;;
        "-") key="minus" ;;
        "_") key="shift-minus" ;;
        "=") key="equal" ;;
        "+") key="shift-equal" ;;
        "[") key="bracket_left" ;;
        "{") key="shift-bracket_left" ;;
        "]") key="bracket_right" ;;
        "}") key="shift-bracket_right" ;;
        ";") key="semicolon" ;;
        ":") key="shift-semicolon" ;;
        "'") key="apostrophe" ;;
        '"') key="shift-apostrophe" ;;
        '`') key="grave_accent" ;;
        "~") key="shift-grave_accent" ;;
        "\\") key="backslash" ;;
        "|") key="shift-backslash" ;;
        ",") key="comma" ;;
        "<") key="shift-comma" ;;
        ".") key="dot" ;;
        ">") key="shift-dot" ;;
        "/") key="slash" ;;
        "?") key="shift-slash" ;;
        *) key="$ch" ;;
    esac
    printf '%s' "$key"
}

# A short pause between keys lets the IRQ deliver each make/break pair in
# order.
send_console_key() {
    monitor_sendkey "$(console_key_name "$1")"
    sleep 0.15
}

send_console_text() {
    local text="$1" pos
    for ((pos = 0; pos < ${#text}; pos++)); do
        send_console_key "${text:pos:1}"
    done
}

send_console_line() {
    send_console_text "$1"
    monitor_sendkey ret
}

# Sends a run of unshifted keys and Enter with no pause between them. The
# burst arrives faster than the panel can repaint one key at a time, so it
# covers the shell's drain-then-redraw loop: every character must survive.
send_console_burst() {
    local text="$1" pos
    for ((pos = 0; pos < ${#text}; pos++)); do
        monitor_sendkey "$(console_key_name "${text:pos:1}")"
    done
    monitor_sendkey ret
}

# Boots the disc's own tablet entry with a USB mouse, moves the pointer across
# several clock repaints, and requires the final screenshot (after the arrow
# hides) to have no leftover arrow pixels. The top bar clock and the home
# clock band change by design, so the comparison ignores those two areas.
pointer_ghost_check() {
    local log="target/live-iso-pointer.log"
    local qlog="target/live-iso-pointer.qemu.log"
    local base="target/live-iso-pointer-baseline.ppm"
    local mid="target/live-iso-pointer-mid.ppm"
    local after="target/live-iso-pointer-after.ppm"
    rm -f "$base" "$mid" "$after"

    if ! qemu_monitor_start "$log" "$qlog" \
        -device qemu-xhci,id=xhci -device usb-mouse,bus=xhci.0 -vga std; then
        bad "the pointer check could not open the QEMU monitor (see $qlog)"
        return 1
    fi
    if ! qemu_select_tablet; then
        qemu_monitor_stop
        bad "the pointer check did not boot the tablet entry from $ISO (see $log)"
        return 1
    fi
    if ! qemu_wait_shell; then
        qemu_monitor_stop
        bad "the pointer check did not reach the live shell (see $log)"
        return 1
    fi
    if ! grep -aq "pointer: session armed -- USB" "$log" 2>/dev/null; then
        qemu_monitor_stop
        bad "the pointer check reached the shell without a USB pointer armed (see $log)"
        return 1
    fi

    # The kernel names the two areas its clock repaints by design, using the
    # same layout functions that draw them. Read them from the boot log so
    # the check follows the shell layout and the actual panel width.
    local geom top cx cy cw ch
    geom="$(tr -d '\r' < "$log" | sed -n 's/^  shell: ignore-areas top=\([0-9][0-9]*\) clock=\([0-9][0-9]*\),\([0-9][0-9]*\),\([0-9][0-9]*\),\([0-9][0-9]*\)$/\1 \2 \3 \4 \5/p' | tail -1)"
    if [[ -z "$geom" ]]; then
        bad "the pointer check found no ignore-areas line in the shell log (see $log)"
        qemu_monitor_stop
        return 1
    fi
    read -r top cx cy cw ch <<< "$geom"

    sleep 3

    pointer_python() {
        python3 - "$@" <<'PY'
import sys

mode = sys.argv[1]
if mode == "mid":
    base_path, mid_path = sys.argv[2:4]
    top, cx, cy, cw, ch = (int(v) for v in sys.argv[4:9])
else:
    base_path, mid_path, after_path = sys.argv[2:5]
    top, cx, cy, cw, ch = (int(v) for v in sys.argv[5:10])


def read_ppm(path):
    with open(path, "rb") as f:
        data = f.read()
    fields = []
    i = 0
    while len(fields) < 4:
        while i < len(data) and data[i:i + 1].isspace():
            i += 1
        if data[i:i + 1] == b"#":
            while i < len(data) and data[i] != 0x0A:
                i += 1
            continue
        start = i
        while i < len(data) and not data[i:i + 1].isspace():
            i += 1
        fields.append(data[start:i])
    i += 1
    if fields[0] != b"P6" or int(fields[3]) != 255:
        raise SystemExit("%s is not an 8-bit P6 PPM" % path)
    w, h = int(fields[1]), int(fields[2])
    return w, h, data[i:]


def diff(a, b, ignore):
    w, h, pa = a
    w2, h2, pb = b
    if (w, h) != (w2, h2):
        raise SystemExit("screenshot sizes differ: %dx%d vs %dx%d" % (w, h, w2, h2))
    count = 0
    for y in range(h):
        row = y * w * 3
        for x in range(w):
            if any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in ignore):
                continue
            off = row + x * 3
            if pa[off:off + 3] != pb[off:off + 3]:
                count += 1
    return count


base = read_ppm(base_path)
w, h, _ = base
# The kernel's own ignore-areas line names the two areas the clock changes by
# design: the top bar and the home clock band, in this boot's real geometry.
ignore = ((0, 0, w, top), (cx, cy, cx + cw, cy + ch))
mid_shot = read_ppm(mid_path)

if mode == "mid":
    sys.exit(0 if diff(base, mid_shot, ignore) > 0 else 1)

errors = []
if diff(base, mid_shot, ignore) == 0:
    errors.append("mid shows no pointer arrow")
count = diff(base, read_ppm(after_path), ignore)
if count != 0:
    errors.append("after shows %d leftover pixel(s)" % count)
if errors:
    print("; ".join(errors))
    sys.exit(1)
print("mid has the arrow; after: 0 leftover pixels")
PY
    }

    pointer_mid_has_arrow() {
        pointer_python mid "$base" "$mid" "$top" "$cx" "$cy" "$cw" "$ch"
    }

    local shots_ok=1
    monitor_screendump "$base" || shots_ok=0
    # Sweep the pointer across several clock ticks, keeping the arrow drawn
    # while the top bar repaints once per second.
    for _ in $(seq 1 12); do
        printf 'mouse_move -35 25\n' >&3
        sleep 0.25
    done
    for _ in $(seq 1 12); do
        printf 'mouse_move 45 -30\n' >&3
        sleep 0.25
    done
    for _ in $(seq 1 20); do
        printf 'mouse_move 25 15\n' >&3
        sleep 0.3
    done
    # The arrow hides about a second after the last motion. Dump while a move
    # is fresh, and if the dump still catches a hidden window on a slow host,
    # wiggle again and retry before judging the screen.
    for _ in $(seq 1 8); do
        printf 'mouse_move 25 15\n' >&3
        sleep 0.2
        monitor_screendump "$mid" || { shots_ok=0; break; }
        pointer_mid_has_arrow && break
        sleep 0.2
    done
    # Stop moving so the arrow hides (~1 s), then take the final screenshot.
    sleep 3.5
    monitor_screendump "$after" || shots_ok=0

    qemu_monitor_stop

    if [[ "$shots_ok" -ne 1 ]]; then
        bad "the pointer check could not take a screenshot (see $qlog)"
        return 1
    fi

    local verdict
    if verdict="$(pointer_python verdict "$base" "$mid" "$after" "$top" "$cx" "$cy" "$cw" "$ch")"; then
        ok "the tablet entry boots with a USB mouse, the pointer moves across clock repaints, and the screen has no leftover arrow pixels ($verdict)"
    else
        bad "the pointer ghost-arrow check failed: $verdict (screenshots in target/live-iso-pointer-*.ppm, log $log)"
    fi
}

if [[ "$BOOT" == "1" ]]; then
    echo "==> behaviour (headless boot of the disc, 2GiB and ${BIG_RAM_MIB}MiB)"
    command -v qemu-system-x86_64 >/dev/null 2>&1 || { bad "qemu-system-x86_64 missing"; }
    if command -v qemu-system-x86_64 >/dev/null 2>&1; then
        for ram in 2048 "$BIG_RAM_MIB"; do
            LEG_FAILS=$FAILS
            case "$ram" in
                "$BIG_RAM_MIB") LEG_NAME="$BIG_LEG_BIOS" ;;
                *)    LEG_NAME=bios ;;
            esac
            LOG="target/live-iso-check-$ram.log"
            if bios_boot_transcript "$ram" "$LOG"; then
                ok "the disc boots the default entry, selects desktop, binds framebuffer + ps2-aux and verifies the display (-m $ram)"
            elif host_ram_refusal "$ram" "$LOG.qemu"; then
                skip_host_ram "$ram" "$LOG.qemu" "$LEG_NAME"
                continue
            else
                bad "the disc did not reach the kernel's device-mode/autoload verdict at -m $ram (see $LOG)"
                grep -E "device-mode|devices:" "$LOG" | sed 's/^/        /' | head -8
                [[ -s "$LOG.qemu" ]] && sed -n '1,2s/^/        qemu: /p' "$LOG.qemu"
            fi
            # The boot verdict is evidence about a kernel, so name it: the
            # digest of the /boot/kernel.elf taken out of the image that was
            # just booted. Whatever the tree built elsewhere is irrelevant.
            # A leg that never reached the verdict booted nothing, so it names
            # no kernel either: ${EMBEDDED} would come from the disc rather than
            # from a boot, and a booted_kernel_sha256 that a failed boot filled
            # in reads as evidence it does not have.
            BOOTED_KERNEL=""
            USABLE_MIB=""
            if [[ $FAILS -eq $LEG_FAILS ]]; then
                BOOTED_KERNEL="${EMBEDDED:-}"
                if [[ -z "$BOOTED_KERNEL" ]]; then
                    bad "the BIOS boot at -m $ram cannot be tied to a kernel digest (no extracted /boot/kernel.elf -- is xorriso installed?)"
                elif [[ -n "$KERNEL_BUILD_SHA" && "$EMBEDDED" != "$KERNEL_BUILD_SHA" ]]; then
                    bad "the disc booted kernel $EMBEDDED at -m $ram but $KERNEL_SHA_FILE records $KERNEL_BUILD_SHA -- the image is not this build"
                else
                    ok "and the kernel it booted is $EMBEDDED -- the build the tree records (-m $ram)"
                fi
                USABLE_MIB="$(usable_mib_from "$LOG")"
                check_identity_window "$USABLE_MIB" "$ram" "$LOG"
                check_ram_above_window "$ram" "$(ram_above_window_from "$LOG")" "$LOG"
                if [[ "$ram" == "$BIG_RAM_MIB" ]]; then
                    REC_BIOS_BIG_USABLE_MIB="$USABLE_MIB"
                    REC_BIOS_BIG_ABOVE_BASE="$RAM_ABOVE_BASE"
                    REC_BIOS_BIG_ABOVE_MIB="$RAM_ABOVE_MIB"
                else
                    REC_BIOS_USABLE_MIB="$USABLE_MIB"
                    REC_BIOS_ABOVE_BASE="$RAM_ABOVE_BASE"
                    REC_BIOS_ABOVE_MIB="$RAM_ABOVE_MIB"
                fi
            else
                echo "  note: -m $ram did not reach the verdict, so this leg names no booted kernel"
            fi
            LEG_SPEC="$( [[ $FAILS -eq $LEG_FAILS ]] && echo PASS || echo FAIL ):$(sha256sum "$ISO" | cut -d' ' -f1):$BOOTED_KERNEL"
            if [[ "$ram" == "$BIG_RAM_MIB" ]]; then
                LEG_BIOS_BIG="$LEG_SPEC"
            else
                LEG_BIOS="$LEG_SPEC"
            fi
        done
    fi
fi

# The pointer ghost-arrow check is part of the --boot gate: the tablet entry
# with a USB mouse, moved across clock repaints, must leave no arrow pixels.
# Boot the default disc entry, wait for the live shell, send one key
# combination over the QEMU monitor, and require the shell's serial request
# line and a QEMU exit. With -no-reboot a guest reset ends QEMU, and ACPI S5
# also makes QEMU exit, so both are observed from outside the guest.
# $1 is the check name, $2 the HMP sendkey argument, $3 the required serial
# line, and $4 the log-file suffix.
power_key_check() {
    local name="$1" keys="$2" want="$3" tag="$4"
    local log="target/live-iso-$tag.log"
    local qlog="target/live-iso-$tag.qemu.log"

    if ! qemu_monitor_start "$log" "$qlog"; then
        bad "the $name check could not open the QEMU monitor (see $qlog)"
        return 1
    fi
    if ! qemu_wait_shell; then
        qemu_monitor_stop
        bad "the $name check did not reach the live shell (see $log)"
        return 1
    fi
    if ! kill -0 "$QEMU_PID" 2>/dev/null; then
        qemu_monitor_stop
        bad "the $name check: QEMU exited before the key was sent (see $qlog)"
        return 1
    fi
    if [[ "$name" == "poweroff" ]] && ! grep -aq "ACPI poweroff available" "$log" 2>/dev/null; then
        qemu_monitor_stop
        bad "the poweroff check's hardware report does not say ACPI poweroff is available (see $log)"
        return 1
    fi

    monitor_sendkey "$keys"

    # Wait for the shell's serial line, or for QEMU to exit early, then wait
    # for QEMU to leave. A serial file is flushed on exit, so the line can be
    # read after the process is gone.
    qemu_wait_log "$want" 40 || true
    local exited=0
    for _ in $(seq 1 80); do
        if ! kill -0 "$QEMU_PID" 2>/dev/null; then
            exited=1
            break
        fi
        sleep 0.25
    done
    local failure=""
    if ! grep -aqF "$want" "$log" 2>/dev/null; then
        failure="the shell wrote no '$want' line after sendkey $keys"
    elif [[ "$exited" -ne 1 ]]; then
        failure="the shell acknowledged sendkey $keys but QEMU did not exit"
    fi
    qemu_monitor_stop
    if [[ -n "$failure" ]]; then
        bad "the $name check failed: $failure (log $log, qemu log $qlog)"
        return 1
    fi
    ok "the $name check: sendkey $keys reached the live shell, the shell named the request, and QEMU exited"
}

# Compare the welcome popup's rect across three screenshots: the settled
# home before the popup, the card during the popup, and the home after it.
welcome_popup_python() {
    python3 - "$@" <<'PY'
import sys

base_path, during_path, after_path = sys.argv[1:4]
x, y, rw, rh = (int(v) for v in sys.argv[4:8])


def read_ppm(path):
    with open(path, 'rb') as f:
        data = f.read()
    fields = []
    i = 0
    while len(fields) < 4:
        while i < len(data) and data[i:i + 1].isspace():
            i += 1
        if data[i:i + 1] == b'#':
            while i < len(data) and data[i] != 0x0A:
                i += 1
            continue
        start = i
        while i < len(data) and not data[i:i + 1].isspace():
            i += 1
        fields.append(data[start:i])
    i += 1
    if fields[0] != b'P6' or int(fields[3]) != 255:
        raise SystemExit('%s is not an 8-bit P6 PPM' % path)
    w, h = int(fields[1]), int(fields[2])
    return w, h, data[i:]


base = read_ppm(base_path)
during = read_ppm(during_path)
after = read_ppm(after_path)
w, h, pa = base
for name, shot in (('during', during), ('after', after)):
    if (shot[0], shot[1]) != (w, h):
        raise SystemExit('%s screenshot size differs: %dx%d vs %dx%d' % (name, shot[0], shot[1], w, h))
if x < 0 or y < 0 or x + rw > w or y + rh > h:
    raise SystemExit('popup rect %d,%d,%d,%d is outside %dx%d' % (x, y, rw, rh, w, h))

def rect_diff(pb):
    count = 0
    for yy in range(y, y + rh):
        row = yy * w * 3
        for xx in range(x, x + rw):
            off = row + xx * 3
            if pa[off:off + 3] != pb[off:off + 3]:
                count += 1
    return count

during_diff = rect_diff(during[2])
after_diff = rect_diff(after[2])
errors = []
if during_diff <= 20:
    errors.append('the card changed no pixels in the popup rect during the popup (%d px)' % during_diff)
if after_diff != 0:
    errors.append('%d pixel(s) differ from the home screen in the popup rect after the popup closed' % after_diff)
if errors:
    print('; '.join(errors))
    sys.exit(1)
print('card %d px changed during the popup; after close 0 px differ' % during_diff)
PY
}

# The welcome popup is part of the --boot gate: the home card must show on the
# settled home screen, then leave the pixels it covered exactly as the home
# screen drew them. The kernel names the popup's whole rect (card plus slide
# travel) on serial; the check screenshots the settled home before the popup,
# the card during its hold, and the home after the popup closes. It takes one
# argument, the GRUB entry to boot: "desktop" (the default, first entry) or
# "tablet" (the second entry).
welcome_popup_check() {
    local entry="${1:-desktop}"
    local log="target/live-iso-popup-$entry.log"
    local qlog="target/live-iso-popup-$entry.qemu.log"
    local base="target/live-iso-popup-$entry-baseline.ppm"
    local during="target/live-iso-popup-$entry-during.ppm"
    local after="target/live-iso-popup-$entry-after.ppm"
    rm -f "$base" "$during" "$after"

    if ! qemu_monitor_start "$log" "$qlog" -vga std; then
        bad "the $entry popup check could not open the QEMU monitor (see $qlog)"
        return 1
    fi
    if [[ "$entry" == "tablet" ]] && ! qemu_select_tablet; then
        qemu_monitor_stop
        bad "the tablet popup check did not boot the tablet entry from $ISO (see $log)"
        return 1
    fi
    if ! qemu_wait_log "screen: settled -- $entry with identity nyrqis" 600; then
        qemu_monitor_stop
        bad "the $entry popup check did not reach the settled home screen (see $log)"
        return 1
    fi
    if ! monitor_screendump "$base"; then
        qemu_monitor_stop
        bad "the popup check could not take the baseline screenshot (see $qlog)"
        return 1
    fi
    if ! qemu_wait_log "shell: welcome popup -- rect " 300; then
        qemu_monitor_stop
        bad "the popup check saw no welcome popup line (see $log)"
        return 1
    fi
    local geom x y w h
    geom="$(tr -d '\r' < "$log" | sed -n 's/^  shell: welcome popup -- rect \([0-9][0-9]*\),\([0-9][0-9]*\),\([0-9][0-9]*\),\([0-9][0-9]*\),.*$/\1 \2 \3 \4/p' | tail -1)"
    if [[ -z "$geom" ]]; then
        qemu_monitor_stop
        bad "the popup check found no popup rect in the welcome popup line (see $log)"
        return 1
    fi
    read -r x y w h <<< "$geom"
    # The kernel prints this line after it draws the fully opaque hold frame,
    # so the screenshot does not depend on host speed.
    if ! qemu_wait_log "shell: welcome popup -- card at rest" 60; then
        qemu_monitor_stop
        bad "the popup check saw no welcome popup hold line (see $log)"
        return 1
    fi
    if ! monitor_screendump "$during"; then
        qemu_monitor_stop
        bad "the popup check could not take the during-popup screenshot (see $qlog)"
        return 1
    fi
    if ! qemu_wait_log "shell: live session" 300; then
        qemu_monitor_stop
        bad "the popup check did not reach the live session line (see $log)"
        return 1
    fi
    sleep 0.3
    if ! monitor_screendump "$after"; then
        qemu_monitor_stop
        bad "the popup check could not take the after-popup screenshot (see $qlog)"
        return 1
    fi
    qemu_monitor_stop

    local verdict
    if verdict="$(welcome_popup_python "$base" "$during" "$after" "$x" "$y" "$w" "$h" 2>&1)"; then
        ok "the $entry welcome popup check: the card changed pixels during the popup and the home screen returned after it closed ($verdict)"
    else
        bad "the $entry welcome popup check failed: $verdict (screenshots in target/live-iso-popup-$entry-*.ppm, log $log)"
    fi
}

if [[ "$BOOT" == "1" ]]; then
    echo
    echo "==> welcome popup (default desktop entry, card shown then home restored)"
    command -v qemu-system-x86_64 >/dev/null 2>&1 && welcome_popup_check desktop
    echo
    echo "==> welcome popup (tablet entry, card shown then home restored)"
    command -v qemu-system-x86_64 >/dev/null 2>&1 && welcome_popup_check tablet
    echo
    echo "==> pointer (tablet entry with a USB mouse, no ghost arrow after clock repaints)"
    command -v qemu-system-x86_64 >/dev/null 2>&1 && pointer_ghost_check
fi

# The in-memory filesystem is part of the --boot gate: the live shell's file
# console (F2) accepts typed commands, and a save/read/list/delete sequence
# over the real disc must print the matching memfs serial lines. After a save
# the Notes panel is compared against a baseline screenshot, then after a
# delete it must return to that baseline. The files live in RAM for the boot,
# so no host filesystem is involved.
memfs_console_check() {
    local log="target/live-iso-memfs.log"
    local qlog="target/live-iso-memfs.qemu.log"
    local base="target/live-iso-memfs-baseline.ppm"
    local saved="target/live-iso-memfs-after-save.ppm"
    local cleared="target/live-iso-memfs-after-delete.ppm"
    rm -f "$base" "$saved" "$cleared"

    if ! qemu_monitor_start "$log" "$qlog" -vga std; then
        bad "the filesystem check could not open the QEMU monitor (see $qlog)"
        return 1
    fi
    if ! qemu_wait_shell; then
        qemu_monitor_stop
        bad "the filesystem check did not reach the live shell (see $log)"
        return 1
    fi
    if ! kill -0 "$QEMU_PID" 2>/dev/null; then
        qemu_monitor_stop
        bad "the filesystem check: QEMU exited before F2 was sent (see $qlog)"
        return 1
    fi
    wait_serial_only_new

    local failure="" notes_spec saved_diff="" cleared_diff=""
    notes_spec="$(panel_spec notes 2>/dev/null || true)"
    if [[ -z "$notes_spec" || "$notes_spec" == "notes=none" ]]; then
        failure="the shell reported no Notes panel rect in $log"
    fi
    if [[ -z "$failure" ]]; then
        monitor_screendump "$base" || failure="could not take the baseline screenshot"
    fi
    monitor_sendkey f2
    if [[ -z "$failure" ]] && ! wait_serial "shell: file console opened"; then
        failure="sendkey f2 did not open the file console"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "help"
        wait_serial "memfs: help -- listed commands" || failure="help did not list the console commands"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "time"
        wait_serial "memfs: time -- " || failure="time did not report the live clock"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "date"
        wait_serial "memfs: date -- " || failure="date did not report the live calendar date"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "uptime"
        wait_serial "memfs: uptime -- " || failure="uptime did not report the timer"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "mem"
        wait_serial "memfs: mem -- heap " || failure="mem did not report live system counters"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "identity"
        wait_serial "memfs: identity -- " || failure="identity did not report the live session identity"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "mode"
        wait_serial "memfs: mode -- " || failure="mode did not report the live device mode"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "clear"
        wait_serial "memfs: console output cleared" || failure="clear did not clear the console output"
    fi
    if [[ -z "$failure" ]]; then
        monitor_sendkey f1
        wait_serial "memfs: key has no character in this console" || failure="an unsupported key gave no console message"
    fi
    if [[ -z "$failure" ]]; then
        monitor_sendkey f3
        wait_serial "memfs: key has no character in this console" || failure="a second unsupported key gave no console message"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save sym?1.txt A/B*C'D\\E"
        wait_serial "memfs: saved sym?1.txt (9 bytes)" || failure="save did not store the punctuation file (9 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read sym?1.txt"
        wait_serial "memfs: read sym?1.txt (9 bytes): A/B*C'D\\E" || failure="read did not return the punctuation text"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete sym?1.txt"
        wait_serial "memfs: deleted sym?1.txt" || failure="delete did not remove the punctuation file"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line 'save shift.txt !@#$%^&*()_+{}:"~|<>'
        wait_serial "memfs: saved shift.txt (20 bytes)" || failure="save did not store all shifted punctuation (20 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read shift.txt"
        wait_serial 'memfs: read shift.txt (20 bytes): !@#$%^&*()_+{}:"~|<>' || failure="read did not return all shifted punctuation"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete shift.txt"
        wait_serial "memfs: deleted shift.txt" || failure="delete did not remove shift.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line 'save plain.txt `[];,./=-'
        wait_serial "memfs: saved plain.txt (9 bytes)" || failure="save did not store the unshifted punctuation (9 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read plain.txt"
        wait_serial 'memfs: read plain.txt (9 bytes): `[];,./=-' || failure="read did not return the unshifted punctuation"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete plain.txt"
        wait_serial "memfs: deleted plain.txt" || failure="delete did not remove plain.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save upper.txt ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        wait_serial "memfs: saved upper.txt (26 bytes)" || failure="save did not store every uppercase letter (26 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read upper.txt"
        wait_serial "memfs: read upper.txt (26 bytes): ABCDEFGHIJKLMNOPQRSTUVWXYZ" || failure="read did not return every uppercase letter"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete upper.txt"
        wait_serial "memfs: deleted upper.txt" || failure="delete did not remove upper.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save lower.txt abcdefghijklmnopqrstuvwxyz"
        wait_serial "memfs: saved lower.txt (26 bytes)" || failure="save did not store every lowercase letter (26 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read lower.txt"
        wait_serial "memfs: read lower.txt (26 bytes): abcdefghijklmnopqrstuvwxyz" || failure="read did not return every lowercase letter"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete lower.txt"
        wait_serial "memfs: deleted lower.txt" || failure="delete did not remove lower.txt"
    fi
    if [[ -z "$failure" ]]; then
        # Burst 41 line keys plus Enter with no pause: 84 scancode bytes in one
        # make wave and one break wave. A per-key repaint lets the 64-byte
        # scancode ring fill and drop keys; draining the whole ring first
        # saves every character.
        send_console_burst "save burst.txt abcdefghijklmnopqrstuvwxyz"
        wait_serial "memfs: saved burst.txt (26 bytes)" || failure="the key burst did not save every lowercase letter (26 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read burst.txt"
        wait_serial "memfs: read burst.txt (26 bytes): abcdefghijklmnopqrstuvwxyz" || failure="the key burst did not store all 26 characters"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete burst.txt"
        wait_serial "memfs: deleted burst.txt" || failure="the key burst cleanup did not delete burst.txt"
    fi
    if [[ -z "$failure" ]]; then
        # Past the 96-character input cap: a 143-key line followed by a second
        # line, with Enter after each and no pause between them (more than
        # two 64-byte scancode waves in all). The input must stop at 96
        # characters -- leaving 83 characters of text after "save cap.txt "
        # -- with no lost or reordered letters, and the second line must start
        # clean with no leftover from the first.
        send_console_burst "save cap.txt abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyz"
        send_console_burst "save cap2.txt second"
        wait_serial "memfs: saved cap.txt (83 bytes)" || failure="the capped burst did not stop the line at 96 characters (83 bytes of text)"
    fi
    if [[ -z "$failure" ]]; then
        wait_serial "memfs: saved cap2.txt (6 bytes)" || failure="the second back-to-back line did not save cap2.txt (6 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read cap.txt"
        wait_serial "memfs: read cap.txt (83 bytes): abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyzabcde" || failure="the capped burst text was corrupted or not cut at 96 characters"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read cap2.txt"
        wait_serial "memfs: read cap2.txt (6 bytes): second" || failure="the second back-to-back line did not store its text"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete cap.txt"
        wait_serial "memfs: deleted cap.txt" || failure="the capped burst cleanup did not delete cap.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete cap2.txt"
        wait_serial "memfs: deleted cap2.txt" || failure="the capped burst cleanup did not delete cap2.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "frobnicate"
        wait_serial "memfs: unknown command frobnicate" || failure="an unknown command gave no error"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save"
        wait_serial "memfs: save failed: file name is empty" || failure="save with no name or text gave no error"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read"
        wait_serial "memfs: read failed: file name is empty" || failure="read with no name gave no error"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete"
        wait_serial "memfs: delete failed: file name is empty" || failure="delete with no name gave no error"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save empty.txt"
        wait_serial "memfs: saved empty.txt (0 bytes)" || failure="save with no text did not store a 0-byte file"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read empty.txt"
        wait_serial "memfs: read empty.txt (0 bytes):" || failure="read did not return the empty file"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete empty.txt"
        wait_serial "memfs: deleted empty.txt" || failure="delete did not remove empty.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save over.txt one"
        wait_serial "memfs: saved over.txt (3 bytes)" || failure="save did not store over.txt (3 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save over.txt two-updated"
        wait_serial "memfs: saved over.txt (11 bytes)" || failure="saving over an existing file did not replace it (11 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 1 file(s), 11 bytes, names: over.txt" || failure="overwrite left a duplicate or old size in the list"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read over.txt"
        wait_serial "memfs: read over.txt (11 bytes): two-updated" || failure="overwrite did not replace the file text"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete over.txt"
        wait_serial "memfs: deleted over.txt" || failure="delete did not remove over.txt"
    fi
    if [[ -z "$failure" ]]; then
        # 32 bytes is the longest name memfs accepts; 33 is refused.
        send_console_line "save abcdefghijklmnopqrstuvwxyzabcdef x"
        wait_serial "memfs: saved abcdefghijklmnopqrstuvwxyzabcdef (1 bytes)" || failure="save did not accept a 32-byte file name"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete abcdefghijklmnopqrstuvwxyzabcdef"
        wait_serial "memfs: deleted abcdefghijklmnopqrstuvwxyzabcdef" || failure="delete did not remove the 32-byte named file"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save abcdefghijklmnopqrstuvwxyzabcdefg x"
        wait_serial "memfs: save abcdefghijklmnopqrstuvwxyzabcdefg failed: file name is too long" || failure="a 33-byte file name was not refused as too long"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read abcdefghijklmnopqrstuvwxyzabcdefg"
        wait_serial "memfs: read abcdefghijklmnopqrstuvwxyzabcdefg failed: file name is too long" || failure="read refused a 33-byte name with the wrong error"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete abcdefghijklmnopqrstuvwxyzabcdefg"
        wait_serial "memfs: delete abcdefghijklmnopqrstuvwxyzabcdefg failed: file name is too long" || failure="delete refused a 33-byte name with the wrong error"
    fi
    if [[ -z "$failure" ]]; then
        # Names match exactly: different case is a different, missing file.
        send_console_line "save Big.txt Case"
        wait_serial "memfs: saved Big.txt (4 bytes)" || failure="save did not store Big.txt (4 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read big.txt"
        wait_serial "memfs: read big.txt failed: not found" || failure="read of big.txt did not report not found"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete big.txt"
        wait_serial "memfs: delete big.txt failed: not found" || failure="delete of big.txt did not report not found"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 1 file(s), 4 bytes, names: Big.txt" || failure="list after the big.txt refusals did not show only Big.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read Big.txt"
        wait_serial "memfs: read Big.txt (4 bytes): Case" || failure="read did not return Big.txt by its exact name"
    fi
    if [[ -z "$failure" ]]; then
        # Names match exactly: Big.txt and big.txt are two separate files.
        send_console_line "save big.txt lower"
        wait_serial "memfs: saved big.txt (5 bytes)" || failure="save did not store big.txt next to Big.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 2 file(s), 9 bytes, names: Big.txt, big.txt" || failure="list did not show Big.txt and big.txt together"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read big.txt"
        wait_serial "memfs: read big.txt (5 bytes): lower" || failure="read did not return big.txt by its exact name"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read Big.txt"
        wait_serial "memfs: read Big.txt (4 bytes): Case" || failure="read did not keep Big.txt text while big.txt exists"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete big.txt"
        wait_serial "memfs: deleted big.txt" || failure="the case check did not delete big.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete Big.txt"
        wait_serial "memfs: deleted Big.txt" || failure="the case check did not delete Big.txt"
    fi
    if [[ -z "$failure" ]]; then
        # memfs holds at most 16 files: 16 saves succeed and the 17th is refused.
        local i
        for i in $(seq 1 16); do
            send_console_line "save f$i x"
            wait_serial "memfs: saved f$i (1 bytes)" || { failure="save did not store file f$i of the 16-file table"; break; }
        done
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save f17 x"
        wait_serial "memfs: save f17 failed: file table is full" || failure="a 17th file was not refused when the file table was full"
    fi
    if [[ -z "$failure" ]]; then
        # fill takes a valid count here, so the refusal comes from the full table.
        send_console_line "fill f17 1"
        wait_serial "memfs: fill f17 failed: file table is full" || failure="fill into the full file table was not refused as file table is full"
    fi
    if [[ -z "$failure" ]]; then
        # Size is checked before the table: a too-large fill into a full table
        # names the size, not the table.
        send_console_line "fill f17 4097"
        wait_serial "memfs: fill f17 failed: file is too large" || failure="size was not refused before the file table on a full table"
    fi
    if [[ -z "$failure" ]]; then
        # Replacing an existing file still works when the table is full.
        send_console_line "save f1 y"
        wait_serial "memfs: saved f1 (1 bytes)" || failure="replacing f1 was refused when the file table was full"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 16 file(s), 16 bytes, names: f1, f2, f3, f4, f5, f6, f7, f8, f9, f10, f11, f12, f13, f14, f15, f16" || failure="the full file table did not list 16 files"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "mem"
        wait_serial "files 16 (16 bytes), tasks " || failure="mem did not show 16 files and 16 bytes at the full file table"
    fi
    if [[ -z "$failure" ]]; then
        for i in $(seq 1 16); do
            send_console_line "delete f$i"
            wait_serial "memfs: deleted f$i" || { failure="the file table cleanup did not delete f$i"; break; }
        done
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 0 file(s), 0 bytes, names: none" || failure="the file table was not empty after cleanup"
    fi
    if [[ -z "$failure" ]]; then
        # A file holds at most 4096 bytes: 4096 is accepted and 4097 is refused.
        send_console_line "fill big 4096"
        wait_serial "memfs: filled big (4096 bytes)" || failure="a 4096-byte file was not accepted at the size limit"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "fill big 4097"
        wait_serial "memfs: fill big failed: file is too large" || failure="a 4097-byte file was not refused as too large"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 1 file(s), 4096 bytes, names: big" || failure="the refused 4097-byte fill did not keep the 4096-byte file"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete big"
        wait_serial "memfs: deleted big" || failure="the size limit check did not delete big"
    fi
    if [[ -z "$failure" ]]; then
        # fill needs a name and a count from 1 to 65536.
        send_console_line "fill"
        wait_serial "memfs: fill failed: file name is empty" || failure="fill with no name was not refused for a missing name"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "fill zero 0"
        wait_serial "memfs: fill zero failed: count must be 1 to 65536" || failure="fill with a count of 0 was not refused"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "fill huge 65537"
        wait_serial "memfs: fill huge failed: count must be 1 to 65536" || failure="fill with a count above 65536 was not refused"
    fi
    if [[ -z "$failure" ]]; then
        # A non-number and a number too large for usize both fail as bad counts.
        send_console_line "fill x abc"
        wait_serial "memfs: fill x failed: count must be 1 to 65536" || failure="fill with a non-number count was not refused"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "fill x 99999999999999999999999999999999999999999"
        wait_serial "memfs: fill x failed: count must be 1 to 65536" || failure="fill with a count that overflows usize was not refused"
    fi
    if [[ -z "$failure" ]]; then
        # The shell accepts its 65536 count cap, and memfs then refuses the
        # count as too large for one file.
        send_console_line "fill cap 65536"
        wait_serial "memfs: fill cap failed: file is too large" || failure="fill with the 65536 count cap was not refused by memfs as too large"
    fi
    if [[ -z "$failure" ]]; then
        # Total space is 32 KiB: eight 4096-byte files fill it and a ninth fails.
        for i in $(seq 1 8); do
            send_console_line "fill sp$i 4096"
            wait_serial "memfs: filled sp$i (4096 bytes)" || { failure="fill did not store 4096 bytes in file sp$i of the 32 KiB total"; break; }
        done
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "fill sp9 1"
        wait_serial "memfs: fill sp9 failed: filesystem has no space" || failure="a file was not refused when the 32 KiB filesystem was full"
    fi
    if [[ -z "$failure" ]]; then
        # Size is checked before total space: a too-large fill into a full
        # filesystem names the size, not the space.
        send_console_line "fill sp9 4097"
        wait_serial "memfs: fill sp9 failed: file is too large" || failure="size was not refused before total space on a full filesystem"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 8 file(s), 32768 bytes, names: sp1, sp2, sp3, sp4, sp5, sp6, sp7, sp8" || failure="the full filesystem did not list eight 4096-byte files"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "mem"
        wait_serial "files 8 (32768 bytes), tasks " || failure="mem did not show 8 files and 32768 bytes at the full 32 KiB total"
    fi
    if [[ -z "$failure" ]]; then
        # Replacing an existing file still works when the total is full: its own
        # bytes are not counted twice. The same name replaces the file in place.
        send_console_line "fill sp1 4096"
        wait_serial "memfs: filled sp1 (4096 bytes)" || failure="replacing sp1 with 4096 bytes was refused when the 32 KiB total was full"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save sp1 x"
        wait_serial "memfs: saved sp1 (1 bytes)" || failure="saving sp1 as x did not shrink it at the full total"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 8 file(s), 28673 bytes, names: sp1, sp2, sp3, sp4, sp5, sp6, sp7, sp8" || failure="list after shrinking sp1 at the full total did not show 28673 bytes"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "mem"
        wait_serial "files 8 (28673 bytes), tasks " || failure="mem did not show 8 files and 28673 bytes after shrinking sp1"
    fi
    if [[ -z "$failure" ]]; then
        for i in $(seq 1 8); do
            send_console_line "delete sp$i"
            wait_serial "memfs: deleted sp$i" || { failure="the total-space cleanup did not delete sp$i"; break; }
        done
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 0 file(s), 0 bytes, names: none" || failure="the filesystem was not empty after the total-space cleanup"
    fi
    if [[ -z "$failure" ]]; then
        # A filled file reads back as its 'x' text, and the mem counters show
        # its file count and bytes until it is deleted.
        send_console_line "fill probe 32"
        wait_serial "memfs: filled probe (32 bytes)" || failure="fill did not store probe (32 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read probe"
        wait_serial "memfs: read probe (32 bytes): xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx" || failure="read did not return the 32 filled bytes of probe"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "mem"
        wait_serial "files 1 (32 bytes), tasks " || failure="mem did not show the 1 file and 32 bytes of probe"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete probe"
        wait_serial "memfs: deleted probe" || failure="delete did not remove probe"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "mem"
        wait_serial "files 0 (0 bytes), tasks " || failure="mem did not show 0 files and 0 bytes after deleting probe"
    fi
    if [[ -z "$failure" ]]; then
        # Overwriting changes the byte total by the new size, not the old one,
        # and deleting one file must leave the other file intact.
        send_console_line "fill ov1 40"
        wait_serial "memfs: filled ov1 (40 bytes)" || failure="fill did not store ov1 (40 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "fill ov2 10"
        wait_serial "memfs: filled ov2 (10 bytes)" || failure="fill did not store ov2 (10 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 2 file(s), 50 bytes, names: ov1, ov2" || failure="list did not show ov1 (40) and ov2 (10) as 50 bytes"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "mem"
        wait_serial "files 2 (50 bytes), tasks " || failure="mem did not show 2 files and 50 bytes for ov1 and ov2"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "fill ov1 5"
        wait_serial "memfs: filled ov1 (5 bytes)" || failure="fill did not shrink ov1 to 5 bytes"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "mem"
        wait_serial "files 2 (15 bytes), tasks " || failure="mem did not show 15 bytes after ov1 shrank to 5 bytes"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "fill ov1 100"
        wait_serial "memfs: filled ov1 (100 bytes)" || failure="fill did not grow ov1 to 100 bytes"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "mem"
        wait_serial "files 2 (110 bytes), tasks " || failure="mem did not show 110 bytes after ov1 grew to 100 bytes"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save ov2 abc"
        wait_serial "memfs: saved ov2 (3 bytes)" || failure="save did not replace ov2 with 3 bytes"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "mem"
        wait_serial "files 2 (103 bytes), tasks " || failure="mem did not show 103 bytes after ov2 became 3 bytes"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete ov1"
        wait_serial "memfs: deleted ov1" || failure="delete did not remove ov1"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 1 file(s), 3 bytes, names: ov2" || failure="list did not show only ov2 (3 bytes) after deleting ov1"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read ov2"
        wait_serial "memfs: read ov2 (3 bytes): abc" || failure="ov2 did not keep its text after ov1 was deleted"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "mem"
        wait_serial "files 1 (3 bytes), tasks " || failure="mem did not show 1 file and 3 bytes after deleting ov1"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete ov2"
        wait_serial "memfs: deleted ov2" || failure="the overwrite cleanup did not delete ov2"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 0 file(s), 0 bytes, names: none" || failure="the filesystem was not empty after the overwrite cleanup"
    fi
    if [[ -z "$failure" ]]; then
        # Replacing the middle file keeps its place in list order.
        send_console_line "save ord1 a"
        wait_serial "memfs: saved ord1 (1 bytes)" || failure="save did not store ord1 (1 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save ord2 bb"
        wait_serial "memfs: saved ord2 (2 bytes)" || failure="save did not store ord2 (2 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save ord3 ccc"
        wait_serial "memfs: saved ord3 (3 bytes)" || failure="save did not store ord3 (3 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 3 file(s), 6 bytes, names: ord1, ord2, ord3" || failure="list did not show ord1, ord2, ord3 in insertion order"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "fill ord2 4"
        wait_serial "memfs: filled ord2 (4 bytes)" || failure="fill did not replace the middle file ord2 with 4 bytes"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 3 file(s), 8 bytes, names: ord1, ord2, ord3" || failure="overwriting ord2 changed the list order or size"
    fi
    if [[ -z "$failure" ]]; then
        # Deleting a middle file and saving its name again puts it at the end.
        send_console_line "delete ord2"
        wait_serial "memfs: deleted ord2" || failure="the order check did not delete the middle file ord2"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save ord2 dd"
        wait_serial "memfs: saved ord2 (2 bytes)" || failure="save did not store ord2 again after its delete"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 3 file(s), 6 bytes, names: ord1, ord3, ord2" || failure="ord2 did not move to the end of the list after delete and save"
    fi
    if [[ -z "$failure" ]]; then
        for name in ord1 ord2 ord3; do
            send_console_line "delete $name"
            wait_serial "memfs: deleted $name" || { failure="the order cleanup did not delete $name"; break; }
        done
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 0 file(s), 0 bytes, names: none" || failure="the filesystem was not empty after the order cleanup"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save digits.txt 0123456789"
        wait_serial "memfs: saved digits.txt (10 bytes)" || failure="save did not store every digit (10 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save words.txt two words"
        wait_serial "memfs: saved words.txt (9 bytes)" || failure="save did not store the space key (9 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read digits.txt"
        wait_serial "memfs: read digits.txt (10 bytes): 0123456789" || failure="read did not return every digit"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read words.txt"
        wait_serial "memfs: read words.txt (9 bytes): two words" || failure="read did not return the space-separated text"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete digits.txt"
        wait_serial "memfs: deleted digits.txt" || failure="delete did not remove digits.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete words.txt"
        wait_serial "memfs: deleted words.txt" || failure="delete did not remove words.txt"
    fi
    if [[ -z "$failure" ]]; then
        # Type without the leading "s", jump Home to put it back, walk Right
        # over the command prefix, insert and Delete a stray key, then End and
        # append D. The saved text must be ABCD.
        send_console_text "ave e ABC"
        monitor_sendkey home
        sleep 0.2
        send_console_key s
        monitor_sendkey end
        sleep 0.2
        monitor_sendkey home
        sleep 0.2
        for _ in $(seq 1 7); do
            monitor_sendkey right
            sleep 0.1
        done
        send_console_key X
        monitor_sendkey left
        sleep 0.2
        monitor_sendkey delete
        sleep 0.2
        monitor_sendkey end
        sleep 0.2
        send_console_key D
        monitor_sendkey ret
        wait_serial "memfs: saved e (4 bytes)" || failure="Home/Right/Delete/End editing did not save e (4 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read e"
        wait_serial "memfs: read e (4 bytes): ABCD" || failure="Home/Right/Delete/End editing did not produce ABCD"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete e"
        wait_serial "memfs: deleted e" || failure="delete did not remove e"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save h1.txt one"
        wait_serial "memfs: saved h1.txt (3 bytes)" || failure="save did not store h1.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save h2.txt two"
        wait_serial "memfs: saved h2.txt (3 bytes)" || failure="save did not store h2.txt"
    fi
    if [[ -z "$failure" ]]; then
        monitor_sendkey up
        sleep 0.2
        monitor_sendkey up
        sleep 0.2
        monitor_sendkey down
        sleep 0.2
        monitor_sendkey ret
        wait_serial "memfs: saved h2.txt (3 bytes)" || failure="Up/Up/Down history did not recall save h2.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete h1.txt"
        wait_serial "memfs: deleted h1.txt" || failure="delete did not remove h1.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete h2.txt"
        wait_serial "memfs: deleted h2.txt" || failure="delete did not remove h2.txt"
    fi
    if [[ -z "$failure" ]]; then
        # History holds 16 entries: after 18 distinct commands, Up recalls the
        # newest 16 and stops at the oldest kept entry.
        for i in $(seq -w 1 18); do
            send_console_line "z$i"
            wait_serial "memfs: unknown command z$i" || { failure="history setup did not run z$i"; break; }
        done
    fi
    if [[ -z "$failure" ]]; then
        for _ in $(seq 1 17); do
            monitor_sendkey up
            sleep 0.1
        done
        monitor_sendkey ret
        wait_serial "memfs: unknown command z03" || failure="Up past the 16-entry cap did not stop at the oldest kept entry z03"
    fi
    if [[ -z "$failure" ]]; then
        # Two equal commands in a row store one history entry: one, two and
        # repeatme twice must recall repeatme, two, one from the tail.
        send_console_line "one"
        wait_serial "memfs: unknown command one" || failure="history setup did not run one"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "two"
        wait_serial "memfs: unknown command two" || failure="history setup did not run two"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "repeatme"
        wait_serial "memfs: unknown command repeatme" || failure="history setup did not run repeatme the first time"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "repeatme"
        wait_serial "memfs: unknown command repeatme" || failure="history setup did not run repeatme the second time"
    fi
    if [[ -z "$failure" ]]; then
        for _ in 1 2 3; do
            monitor_sendkey up
            sleep 0.2
        done
        monitor_sendkey ret
        wait_serial "memfs: unknown command one" || failure="three Ups after a repeat did not reach one (a repeat added a second history copy)"
    fi
    if [[ -z "$failure" ]]; then
        # A line of only spaces runs nothing and stores no history entry: Up
        # after it still recalls blankcheck.
        send_console_line "blankcheck"
        wait_serial "memfs: unknown command blankcheck" || failure="history setup did not run blankcheck"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "   "
        sleep 0.5
        monitor_sendkey up
        sleep 0.2
        monitor_sendkey ret
        wait_serial "memfs: unknown command blankcheck" || failure="a spaces-only line added a history entry (Up did not recall blankcheck)"
    fi
    if [[ -z "$failure" ]]; then
        # Trailing spaces are trimmed before storing: trimtest with spaces and
        # trimtest without them store one entry, so two Ups reach blankcheck.
        send_console_line "trimtest   "
        wait_serial "memfs: unknown command trimtest" || failure="history setup did not run trimtest with trailing spaces"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "trimtest"
        wait_serial "memfs: unknown command trimtest" || failure="history setup did not run trimtest without trailing spaces"
    fi
    if [[ -z "$failure" ]]; then
        for _ in 1 2; do
            monitor_sendkey up
            sleep 0.2
        done
        monitor_sendkey ret
        wait_serial "memfs: unknown command blankcheck" || failure="two Ups after trimtest with and without spaces did not reach blankcheck (a trailing-space copy was stored)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save notes.txt Hello_world-1"
        wait_serial "memfs: saved notes.txt (13 bytes)" || failure="save did not store notes.txt (13 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "list"
        wait_serial "memfs: list -- 1 file(s), 13 bytes, names: notes.txt" || failure="list did not name notes.txt with its size"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read notes.txt"
        wait_serial "memfs: read notes.txt (13 bytes): Hello_world-1" || failure="read did not return the saved text"
    fi
    if [[ -z "$failure" ]]; then
        monitor_sendkey up
        sleep 0.2
        monitor_sendkey ret
        wait_serial "memfs: read notes.txt (13 bytes): Hello_world-1" || failure="Up did not recall the last command"
    fi
    if [[ -z "$failure" ]]; then
        send_console_text "save notes.txt Hello_world-X"
        monitor_sendkey left
        sleep 0.2
        monitor_sendkey delete
        sleep 0.2
        monitor_sendkey 1
        sleep 0.2
        monitor_sendkey ret
        wait_serial "memfs: saved notes.txt (13 bytes)" || failure="Left/Delete editing did not save notes.txt (13 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        monitor_sendkey esc
        wait_serial "shell: panels refreshed (targeted; notes:notes.txt/13; recents:notes.txt)" || failure="closing the console did not refresh the panels with notes.txt"
    fi
    if [[ -z "$failure" ]]; then
        wait_serial "shell: file console closed" || failure="the console did not report its close after refresh"
    fi
    if [[ -z "$failure" ]]; then
        monitor_screendump "$saved" || failure="could not take the after-save screenshot"
    fi
    if [[ -z "$failure" ]]; then
        if saved_diff="$(panel_compare_python changed "$base" "$saved" "$notes_spec" 2>&1)"; then
            :
        else
            failure="the Notes panel did not show the saved file: $saved_diff"
        fi
    fi
    if [[ -z "$failure" ]]; then
        monitor_sendkey f2
        wait_serial "shell: file console opened" || failure="sendkey f2 did not reopen the file console"
    fi
    if [[ -z "$failure" ]]; then
        # The saved file survives the Esc close and the F2 reopen.
        send_console_line "read notes.txt"
        wait_serial "memfs: read notes.txt (13 bytes): Hello_world-1" || failure="read after the Esc/F2 console reopen did not return the saved text"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete notes.txt"
        wait_serial "memfs: deleted notes.txt" || failure="delete did not remove notes.txt"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "read notes.txt"
        wait_serial "memfs: read notes.txt failed: not found" || failure="read after delete did not report not found"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete notes.txt"
        wait_serial "memfs: delete notes.txt failed: not found" || failure="delete of a missing file did not report not found"
    fi
    if [[ -z "$failure" ]]; then
        monitor_sendkey esc
        wait_serial "shell: panels refreshed (targeted; notes:none; recents:none)" || failure="closing the console after delete did not refresh the panels"
    fi
    if [[ -z "$failure" ]]; then
        monitor_screendump "$cleared" || failure="could not take the after-delete screenshot"
    fi
    if [[ -z "$failure" ]]; then
        if cleared_diff="$(panel_compare_python same "$base" "$cleared" "$notes_spec" 2>&1)"; then
            :
        else
            failure="the Notes panel did not return after delete: $cleared_diff"
        fi
    fi

    qemu_monitor_stop
    wait_serial_all
    if [[ -n "$failure" ]]; then
        bad "the filesystem check failed: $failure (log $log, qemu log $qlog)"
        return 1
    fi
    ok "the filesystem check: status commands, every printable key including shifted punctuation, unsupported-key feedback, a no-pause 42-key burst saving all 26 letters, a 143-key line cut at the 96-character cap with two back-to-back lines kept intact, an unknown command, empty save text, overwriting an existing file, a 32-byte name accepted and a 33-byte name refused, a full 16-file table using all 16 entries and refusing a 17th file by save and by fill, mem showing 16 files and 16 bytes at the full table, fill accepting 4096 bytes and refusing 4097, fill with no name, count 0 and count 65537 refused, a non-number count and an overflowing count refused, the 65536 count cap refused by memfs as too large, eight 4096-byte files filling the 32 KiB total and a ninth refused, mem showing 8 files and 32768 bytes at the full total, replacing a file at the full total and shrinking it, a filled file read back and counted by mem before and after delete, overwrite byte totals and one-file delete keeping the other, middle-file overwrite keeping list order, a deleted middle file moved to the end of the list when saved again, empty-name read and delete refused, a 33-byte name refused on read and delete, exact-name case match refused a wrong-case read and delete and listed only Big.txt, Big.txt and big.txt saved together and read apart by exact name, a too-large fill refused before the table and before total space, replacing a file in a full table, missing-file delete refused, Up/Down history recall, the 16-entry history cap stopping Up at the oldest kept entry and a repeated command adding no second copy, a spaces-only line and a trailing-space command adding no extra history entry, Left/Right/Home/End/Delete editing, save/list/read/delete of notes.txt with a read back after an Esc/F2 console reopen, and the targeted panel refresh (Notes: $saved_diff; restored: $cleared_diff) reached the live shell"
}

# The in-memory filesystem is part of the home-shell checks too: boot the
# tablet entry, save notes.txt, close the console while it exists, and compare
# the Recent Files pixels against a baseline; delete it and require the block
# to return to that baseline.
memfs_recents_check() {
    local log="target/live-iso-recents.log"
    local qlog="target/live-iso-recents.qemu.log"
    local base="target/live-iso-recents-baseline.ppm"
    local saved="target/live-iso-recents-after-save.ppm"
    local cleared="target/live-iso-recents-after-delete.ppm"
    rm -f "$base" "$saved" "$cleared"

    if ! qemu_monitor_start "$log" "$qlog" -vga std; then
        bad "the recents check could not open the QEMU monitor (see $qlog)"
        return 1
    fi
    if ! qemu_select_tablet; then
        qemu_monitor_stop
        bad "the recents check did not boot the tablet entry from $ISO (see $log)"
        return 1
    fi
    if ! qemu_wait_shell; then
        qemu_monitor_stop
        bad "the recents check did not reach the live shell (see $log)"
        return 1
    fi
    if ! kill -0 "$QEMU_PID" 2>/dev/null; then
        qemu_monitor_stop
        bad "the recents check: QEMU exited before F2 was sent (see $qlog)"
        return 1
    fi
    wait_serial_only_new

    local failure="" recents_spec saved_diff="" cleared_diff=""
    recents_spec="$(panel_spec recents 2>/dev/null || true)"
    if [[ -z "$recents_spec" || "$recents_spec" == "recents=none" ]]; then
        failure="the shell reported no Recent Files panel rect in $log"
    fi
    if [[ -z "$failure" ]]; then
        monitor_screendump "$base" || failure="could not take the baseline screenshot"
    fi
    if [[ -z "$failure" ]]; then
        monitor_sendkey f2
        wait_serial "shell: file console opened" || failure="sendkey f2 did not open the file console"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "save notes.txt Hello_world-1"
        wait_serial "memfs: saved notes.txt (13 bytes)" || failure="save did not store notes.txt (13 bytes)"
    fi
    if [[ -z "$failure" ]]; then
        monitor_sendkey esc
        wait_serial "shell: panels refreshed (targeted; notes:notes.txt/13; recents:notes.txt)" || failure="closing the console did not refresh Recent Files with notes.txt"
    fi
    if [[ -z "$failure" ]]; then
        wait_serial "shell: file console closed" || failure="the console did not report its close after refresh"
    fi
    if [[ -z "$failure" ]]; then
        monitor_screendump "$saved" || failure="could not take the after-save screenshot"
    fi
    if [[ -z "$failure" ]]; then
        if saved_diff="$(panel_compare_python changed "$base" "$saved" "$recents_spec" 2>&1)"; then
            :
        else
            failure="the Recent Files panel did not show the saved file: $saved_diff"
        fi
    fi
    if [[ -z "$failure" ]]; then
        monitor_sendkey f2
        wait_serial "shell: file console opened" || failure="sendkey f2 did not reopen the file console"
    fi
    if [[ -z "$failure" ]]; then
        send_console_line "delete notes.txt"
        wait_serial "memfs: deleted notes.txt" || failure="delete did not remove notes.txt"
    fi
    if [[ -z "$failure" ]]; then
        monitor_sendkey esc
        wait_serial "shell: panels refreshed (targeted; notes:none; recents:none)" || failure="closing the console after delete did not refresh Recent Files"
    fi
    if [[ -z "$failure" ]]; then
        monitor_screendump "$cleared" || failure="could not take the after-delete screenshot"
    fi
    if [[ -z "$failure" ]]; then
        if cleared_diff="$(panel_compare_python same "$base" "$cleared" "$recents_spec" 2>&1)"; then
            :
        else
            failure="the Recent Files panel did not return after delete: $cleared_diff"
        fi
    fi

    qemu_monitor_stop
    wait_serial_all
    if [[ -n "$failure" ]]; then
        bad "the recent files check failed: $failure (log $log, qemu log $qlog)"
        return 1
    fi
    ok "the home Recent Files check: saving notes.txt changed the panel ($saved_diff) and deleting it restored the panel ($cleared_diff) on the real tablet entry"
}

# The power keys are part of the --boot gate: Ctrl+Alt+Del must reset the VM
# and Ctrl+Alt+P must enter ACPI S5; both must print the shell's request line
# and make QEMU exit.
if [[ "$BOOT" == "1" ]]; then
    echo
    echo "==> power keys (Ctrl+Alt+Del reboot, Ctrl+Alt+P ACPI poweroff)"
    if command -v qemu-system-x86_64 >/dev/null 2>&1; then
        power_key_check reboot ctrl-alt-delete \
            "shell: Ctrl+Alt+Del -- rebooting" live-power-reboot
        power_key_check poweroff ctrl-alt-p \
            "shell: Ctrl+Alt+P -- power off requested" live-power-off
    fi
fi

# The writable in-memory filesystem is part of the --boot gate: the live
# shell's file console must save a typed file, read it back, list it, delete
# it and report the missing file after the delete, with the Notes and Recent
# Files panels checked against real screenshots.
if [[ "$BOOT" == "1" ]]; then
    echo
    echo "==> filesystem (writable in-memory filesystem in the live shell)"
    if command -v qemu-system-x86_64 >/dev/null 2>&1; then
        memfs_console_check
        echo
        echo "==> home recents (tablet entry, Recent Files panel refresh)"
        memfs_recents_check
    fi
fi

# Boot the UEFI disc under OVMF at $1 MiB into $2 and require the stub+display
# transcript; $3 is that boot's writable variable store.
uefi_boot_transcript() {
    local ram="$1" log="$2" vars="$3"
    cp "$VARSTEMPLATE" "$vars"
    rm -f "$log" "$log.qemu"
    qemu-system-x86_64 \
        -machine q35 -m "$ram" \
        -drive if=pflash,format=raw,readonly=on,file="$CODE" \
        -drive if=pflash,format=raw,file="$vars" \
        -cdrom "$UISO" -serial "file:$log" \
        -display none -no-reboot >/dev/null 2>"$log.qemu" &
    local pid=$!
    for _ in $(seq 1 1200); do
        if grep -q "nyrqis ubld: stub alive under UEFI" "$log" 2>/dev/null \
           && grep -q "^nyrqis ubld: GOP " "$log" 2>/dev/null \
           && grep -q "devices: display -- .* 32bpp .*read-back verified" "$log" 2>/dev/null \
           && grep -q "device-mode: shell rendered" "$log" 2>/dev/null; then
            break
        fi
        # And the failure has a transcript too: OVMF's BDS prints this only after
        # it has exhausted every boot option and is waiting for a keypress the
        # harness never sends, so no further line can arrive. Stopping here keeps
        # the wait about the transcript rather than the clock -- the bound is 20
        # minutes, and the gate now boots this leg twice per mutant run.
        if grep -q "BdsDxe: No bootable option or device was found" "$log" 2>/dev/null; then
            break
        fi
        kill -0 "$pid" 2>/dev/null || break
        sleep 1
    done
    kill "$pid" 2>/dev/null
    wait "$pid" 2>/dev/null
    grep -q "nyrqis ubld: stub alive under UEFI" "$log" \
       && grep -q "^nyrqis ubld: GOP " "$log" \
       && grep -q "devices: display -- .* 32bpp .*read-back verified" "$log" \
       && grep -q "device-mode: shell rendered" "$log"
}

if [[ "$UEFI_BOOT" == "1" ]]; then
    echo
    echo "==> UEFI disc (the signed stub, not GRUB; 2GiB and ${BIG_RAM_MIB}MiB)"
    UISO=dist/nyrqis-live-uefi.iso
    if [[ ! -s "$UISO" ]]; then
        bad "$UISO missing -- run ./tools/make_live_iso.sh"
    else
        if [[ -s "$UISO.sha256" ]]; then
            WANT="$(cut -d' ' -f1 "$UISO.sha256")"
            GOT="$(sha256sum "$UISO" | cut -d' ' -f1)"
            if [[ "$WANT" == "$GOT" ]]; then
                ok "sha256 matches the recorded digest ($GOT)"
            else
                bad "sha256 is $GOT but $UISO.sha256 records $WANT"
            fi
        else
            bad "$UISO.sha256 missing: the UEFI artifact has no recorded digest"
        fi

        command -v qemu-system-x86_64 >/dev/null 2>&1 || bad "qemu-system-x86_64 missing"
        if command -v qemu-system-x86_64 >/dev/null 2>&1; then
            VARSTEMPLATE=uefi/tools/OVMF_VARS_4M.fd
            CODE=uefi/tools/OVMF_CODE_4M.fd
            if [[ -s "$VARSTEMPLATE" && -s "$CODE" ]]; then
                for ram in 2048 "$BIG_RAM_MIB"; do
                    LEG_FAILS=$FAILS
                    case "$ram" in
                        "$BIG_RAM_MIB") LEG_NAME="$BIG_LEG_UEFI" ;;
                        *)    LEG_NAME=uefi ;;
                    esac
                    VARS="target/live-uefi-vars-$ram.fd"
                    LOG="target/live-uefi-check-$ram.log"
                    if uefi_boot_transcript "$ram" "$LOG" "$VARS"; then
                        ok "OVMF boots the disc through OUR stub: carrier walked, GOP handed over, shell rendered and verified (-m $ram)"
                    elif host_ram_refusal "$ram" "$LOG.qemu"; then
                        skip_host_ram "$ram" "$LOG.qemu" "$LEG_NAME"
                        continue
                    else
                        bad "the UEFI disc did not reach the stub+display verdict at -m $ram (see $LOG)"
                        grep -E "nyrqis ubld|device-mode|devices: display" "$LOG" | sed 's/^/        /' | head -8
                        [[ -s "$LOG.qemu" ]] && sed -n '1,2s/^/        qemu: /p' "$LOG.qemu"
                    fi
                    # There is no kernel file to extract here, so the tie comes
                    # from the stub itself: it hashes the kernel bytes it loads and
                    # refuses to load them when they disagree with the build-time
                    # digest, so its printed digest IS the kernel this boot ran.
                    UBLD_KERNEL="$(tr -d '\r' < "$LOG" | sed -n 's/^nyrqis ubld: kernel image sha256 computed = \([0-9a-f]\{64\}\)$/\1/p' | tail -1)"
                    if [[ -z "$UBLD_KERNEL" ]]; then
                        bad "the stub's transcript at -m $ram names no kernel digest -- the UEFI boot cannot be tied to a build"
                    elif [[ -n "$KERNEL_BUILD_SHA" && "$UBLD_KERNEL" != "$KERNEL_BUILD_SHA" ]]; then
                        bad "the stub booted kernel $UBLD_KERNEL at -m $ram but $KERNEL_SHA_FILE records $KERNEL_BUILD_SHA -- the disc is not this build"
                    else
                        ok "and the kernel it loaded is $UBLD_KERNEL -- the build the tree records (-m $ram)"
                    fi
                    USABLE_MIB="$(usable_mib_from "$LOG")"
                    # A leg that never reached the verdict records no usable
                    # count, the same rule the BIOS leg follows: the kernel may
                    # have printed the line before it died, but the leg got no
                    # verdict out of it, and a figure on a FAIL leg reads as
                    # evidence about a boot that did not finish.
                    if [[ $FAILS -eq $LEG_FAILS ]]; then
                        check_identity_window "$USABLE_MIB" "$ram" "$LOG"
                        check_ram_above_window "$ram" "$(ram_above_window_from "$LOG")" "$LOG"
                        if [[ "$ram" == "$BIG_RAM_MIB" ]]; then
                            REC_UEFI_BIG_USABLE_MIB="$USABLE_MIB"
                            REC_UEFI_BIG_ABOVE_BASE="$RAM_ABOVE_BASE"
                            REC_UEFI_BIG_ABOVE_MIB="$RAM_ABOVE_MIB"
                        else
                            REC_UEFI_USABLE_MIB="$USABLE_MIB"
                            REC_UEFI_ABOVE_BASE="$RAM_ABOVE_BASE"
                            REC_UEFI_ABOVE_MIB="$RAM_ABOVE_MIB"
                        fi
                    fi
                    # A leg that never reached the verdict names no booted
                    # kernel, exactly as the BIOS leg does: the stub's digest
                    # line says which bytes it LOADED, which is not the same
                    # claim as having booted them. Recording it would let a
                    # failed big leg read as evidence about a kernel it never
                    # ran to a verdict.
                    LEG_KERNEL=""
                    [[ $FAILS -eq $LEG_FAILS ]] && LEG_KERNEL="$UBLD_KERNEL"
                    LEG_SPEC="$( [[ $FAILS -eq $LEG_FAILS ]] && echo PASS || echo FAIL ):$(sha256sum "$UISO" | cut -d' ' -f1):$LEG_KERNEL"
                    if [[ "$ram" == "$BIG_RAM_MIB" ]]; then
                        LEG_UEFI_BIG="$LEG_SPEC"
                    else
                        LEG_UEFI="$LEG_SPEC"
                    fi
                done
            else
                bad "OVMF firmware blobs missing under uefi/tools/ -- cannot boot the UEFI disc"
            fi
        fi
    fi
fi

# ---- the receipt: name the kernel, or keep no claim ----------------------
# A boot run replaces the receipt outright. Deleting first is deliberate: if
# minting then fails, the tree is left with NO claim rather than yesterday's
# PASS standing in for a boot nobody did.
if [[ "$BOOT" == "1" || "$UEFI_BOOT" == "1" ]]; then
    echo
    echo "==> boot receipt (a boot verdict is evidence about one kernel)"
    # A leg skipped for lack of host memory can leave a good receipt as it is:
    # when every check of this run passed and the receipt on disk already is a
    # four-leg PASS for these discs and this kernel, a two-leg receipt must not
    # replace it. Any other case mints as usual, so a failed run still records
    # its FAIL receipt and a stale or narrow receipt is never kept by mistake.
    KEEP_RECEIPT=0
    if [[ "$HOST_SKIPS" -gt 0 ]]; then
        echo "  note: $HOST_SKIPS ${BIG_RAM_MIB}MiB leg(s) were NOT measured -- this host could not give QEMU ${BIG_RAM_MIB}MiB."
        echo "        That is a host limit, not a kernel failure. Run the gate on a machine with"
        echo "        ${BIG_RAM_MIB}MiB free to earn a new ${BIG_RAM_MIB}MiB claim."
        if [[ "$FAILS" -eq 0 ]] && receipt_is_full_pass_for_discs; then
            KEEP_RECEIPT=1
            echo "  note: kept the existing four-leg receipt ($RECEIPT), not rewritten."
        fi
    fi
    if [[ "$KEEP_RECEIPT" -eq 0 ]]; then
        # On a mint failure leave NO claim: remove the old receipt, rather than
        # letting yesterday's PASS stand in for a boot nobody wrote down.
        if [[ "$FAILS" -eq 0 ]]; then
            mint_receipt PASS || { rm -f "$RECEIPT"; bad "could not write $RECEIPT"; }
        else
            mint_receipt FAIL || { rm -f "$RECEIPT"; bad "could not write $RECEIPT"; }
        fi
    fi
fi

# ---- and does that claim cover the artefacts that are on disk now? -------
# This runs on EVERY invocation, boot leg or not: after a rebuild the receipt
# still describes the previous kernel, and saying so is the difference between
# "this tree booted" and "some earlier tree booted".
echo
echo "==> boot claim (does the recorded receipt cover this build?)"
if [[ ! -s "$RECEIPT" ]]; then
    echo "  note: no boot receipt at $RECEIPT -- this run claims no boot (run --boot --uefi-boot to earn one)"
else
    CLAIM_VERDICT="$(receipt_field verdict || true)"
    CLAIM_KERNEL="$(receipt_field kernel_sha256 || true)"
    STALE=0
    if [[ -n "$KERNEL_BUILD_SHA" && -n "$CLAIM_KERNEL" && "$KERNEL_BUILD_SHA" != "$CLAIM_KERNEL" ]]; then
        bad "the receipt covers kernel $CLAIM_KERNEL but this tree records $KERNEL_BUILD_SHA -- the old boot claim does not cover this build"
        STALE=1
    fi
    LEGS_CLAIMED=""
    for leg in bios uefi "$BIG_LEG_BIOS" "$BIG_LEG_UEFI"; do
        RECORDED_ISO_SHA="$(receipt_field "legs.$leg.iso_sha256" || true)"
        [[ -n "$RECORDED_ISO_SHA" ]] || continue
        LEGS_CLAIMED="${LEGS_CLAIMED:+$LEGS_CLAIMED+}$leg"
        case "$leg" in
            uefi*) LEG_ISO="dist/nyrqis-live-uefi.iso" ;;
            *)     LEG_ISO="dist/nyrqis-live.iso" ;;
        esac
        if [[ ! -s "$LEG_ISO" ]]; then
            bad "the receipt records a $leg boot but $LEG_ISO is gone -- the claim has no artefact behind it"
            STALE=1
            continue
        fi
        NOW_SHA="$(sha256sum "$LEG_ISO" | cut -d' ' -f1)"
        if [[ "$NOW_SHA" != "$RECORDED_ISO_SHA" ]]; then
            bad "the receipt's $leg boot covered ISO $RECORDED_ISO_SHA but $LEG_ISO is now $NOW_SHA -- a rebuild cannot inherit the old boot claim"
            STALE=1
        fi
        RECORDED_KERNEL="$(receipt_field "legs.$leg.booted_kernel_sha256" || true)"
        if [[ -z "$RECORDED_KERNEL" ]]; then
            bad "the receipt's $leg leg names no booted kernel -- its verdict cannot be tied to a build"
            STALE=1
        elif [[ -n "$KERNEL_BUILD_SHA" && "$RECORDED_KERNEL" != "$KERNEL_BUILD_SHA" ]]; then
            bad "the receipt's $leg boot loaded kernel $RECORDED_KERNEL but this tree records $KERNEL_BUILD_SHA -- stale claim"
            STALE=1
        fi
    done
    for skip_leg in "$BIG_LEG_BIOS" "$BIG_LEG_UEFI"; do
        SKIP_REASON="$(receipt_skipped_reason "$skip_leg" || true)"
        [[ -n "$SKIP_REASON" ]] && echo "  note: $skip_leg was not measured when this receipt was minted -- QEMU refused the guest RAM: $SKIP_REASON"
    done
    if [[ "$STALE" -eq 0 ]]; then
        if [[ "$CLAIM_VERDICT" == "PASS" ]]; then
            # A PASS that covers fewer than all four legs is refused: the two
            # 2GiB legs cannot see RAM above the identity window, which is the
            # whole reason the big-leg pair exists, so such a receipt is not the
            # boot claim this tree needs -- whatever the reason it is narrow
            # (flag not asked for, or this host could not give QEMU the big-leg size). The
            # skip reasons were already quoted above when there are any.
            MISSING=""
            MISSING_COUNT=0
            for leg in bios uefi "$BIG_LEG_BIOS" "$BIG_LEG_UEFI"; do
                [[ -n "$(receipt_field "legs.$leg.iso_sha256" || true)" ]] && continue
                MISSING="${MISSING:+$MISSING, }$leg"
                MISSING_COUNT=$((MISSING_COUNT + 1))
            done
            if [[ "$MISSING_COUNT" -ne 0 ]]; then
                bad "the receipt reads PASS but covers only $((4 - MISSING_COUNT)) of the four legs (missing $MISSING) -- a PASS that never ran the ${BIG_RAM_MIB}MiB legs cannot see a kernel that dies above the identity window, so it is not the boot claim for the discs on disk; earn the four-leg claim with --boot --uefi-boot on a host with ${BIG_RAM_MIB}MiB"
            else
                ok "the receipt covers this build across all four legs: kernel ${CLAIM_KERNEL:-unrecorded}, leg(s) ${LEGS_CLAIMED:-none} -- a rebuild must earn a new claim (rerun --boot --uefi-boot)"
            fi
        else
            echo "  note: the receipt covers this build but records verdict ${CLAIM_VERDICT:-UNKNOWN} -- this build has no PASS boot evidence"
        fi
    fi
fi

echo
if [[ "$FAILS" -ne 0 ]]; then
    echo "FAIL: $FAILS live-ISO check(s) failed"
    exit 1
fi
echo "PASS: the live ISO is the recorded artifact, holds the recorded kernel build$( [[ "$BOOT" == "1" ]] && echo ", boots to a verified device-mode session" )$( [[ "$UEFI_BOOT" == "1" ]] && echo ", and the UEFI disc boots through the signed stub" )$( [[ -s "$RECEIPT" ]] && echo ", with $RECEIPT naming the kernel it booted" )"
