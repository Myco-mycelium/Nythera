#!/usr/bin/env bash
#
# qemu_uefi_boot_test.sh -- the UEFI-side twin of qemu_boot_test.sh.
# Instead of GRUB/Multiboot2, the same --qemu-test kernel image is
# embedded into the Phase 10 UEFI stub (include_bytes!), the stub is
# installed on a FAT ESP image, and OVMF boots the whole handoff
# natively: UEFI stub -> uefi_entry -> kernel reaches BootPhase::Ready
# and exits via isa-debug-exit, exactly like the BIOS path's exit-code
# contract. 0 = the UEFI handoff boots through Ready in an emulated
# CPU; nonzero = it did not. This is what CI should run for the UEFI
# path -- not "does the stub exist", but "does OVMF actually boot it".
#
# Every step rebuilds from source in the same order as the interactive
# builds (kernel BEFORE stub, because the stub embeds the kernel image
# bytes at compile time), so a stale embed cannot pass by accident.

set -euo pipefail
cd "$(dirname "$0")/.."

# See tools/win_toolchain.sh: on Windows this supplies QEMU and the ELF/PE
# binutils the build needs; on Linux it is not reached.
if [[ "$(uname -s)" == MINGW* || "$(uname -s)" == MSYS* ]]; then
    # shellcheck disable=SC1091
    source tools/win_toolchain.sh || exit 1
fi

# --- build the --qemu-test kernel (also builds every userprog artifact) ---
./build.sh --qemu-test

# --- build the UEFI stub against the fresh kernel image ---
# The stub crate is deliberately not a workspace member (see
# uefi/Cargo.toml): it builds with the built-in x86_64-unknown-uefi
# target while the kernel one builds with x86_64-nyrqis-kernel.json.
# Its cargo config discovery walks up and finds this kernel's
# .cargo/config.toml, so the same RUSTC_BOOTSTRAP requirement applies.
if ! command -v rust-lld >/dev/null 2>&1; then
    _sysroot="$(rustc --print sysroot 2>/dev/null || true)"
    if [[ -n "$_sysroot" ]]; then
        _rust_lld="$(find "$_sysroot" -name rust-lld -type f 2>/dev/null | head -n1)"
        if [[ -n "$_rust_lld" ]]; then
            export PATH="$(dirname "$_rust_lld"):$PATH"
        fi
    fi
fi
(cd uefi && RUSTC_BOOTSTRAP=1 cargo build --target x86_64-unknown-uefi)
STUB_EFI=uefi/target/x86_64-unknown-uefi/debug/nyrqis_uefi_stub.efi
if [[ ! -f "$STUB_EFI" ]]; then
    echo "FAIL: stub built but not found at $STUB_EFI"
    exit 1
fi

# --- build a FRESH ESP image, install the stub at the UEFI fallback path ---
# uefi/dist/ is UNTRACKED by policy (see nykernel-package/.gitignore --
# it is bring-up-era generated state, not a source), so this script can
# never depend on it existing: a fresh CI checkout doesn't have it, and
# the first runner run failed exactly there (mcopy under set -e). The
# image is generated from scratch with mformat/mmd/mcopy instead: 64 MiB
# (131072 sectors), FAT, the one fallback-path directory the UEFI boot
# manager looks for. No loop mounts, no root. The staged dist/EFI tree
# is refreshed too so any inspected tree mirrors what actually boots.
rm -f uefi/dist/esp.img
mkdir -p uefi/dist uefi/dist/EFI/BOOT
mformat -i uefi/dist/esp.img -C -T 131072
mmd -i uefi/dist/esp.img ::EFI ::EFI/BOOT
mcopy -i uefi/dist/esp.img "$STUB_EFI" ::EFI/BOOT/BOOTX64.EFI
cp "$STUB_EFI" uefi/dist/EFI/BOOT/BOOTX64.EFI
test -s uefi/dist/esp.img || {
    echo "FAIL: ESP image generation produced nothing"
    exit 1
}

# --- fresh writable OVMF variable store from the shipped template ---
# pflash writes persist into VARS.fd run to run; starting from the
# template each time keeps the test deterministic (no accumulated
# stale firmware state from previous runs can change the outcome).
cp uefi/tools/OVMF_VARS_4M.fd uefi/dist/VARS.fd

set +e
# 1200 s settle-bound, catalogued: under TCG (no KVM on this box) the
# WHOLE boot is emulated at roughly 1/50 native speed, and the dominant
# cost is the kernel's selftest suite plus the five-surface platform
# identity cycle, not the stub's trust walk (the trust work was rewritten
# onto Montgomery multiplication: ~10^6 u32 operations per verification,
# sub-second even emulated -- the earlier bit-serial modpow that once cost
# tens of seconds per verification and made the cap wander is gone).
#
# 480 s was measured too tight on this host in December 2026: two parity
# runs expired at the SAME transcript line, mid "platform: cycle -- android
# applied", while the identical boot reached Ready inside 900 s. The cap is
# sized from that measured budget with headroom, NOT trimmed to the observed
# minimum; it still acts as a real deadlock detector, because nothing in the
# boot path proceeds to Ready, so a genuine hang still exits failing at
# 1200 s.
timeout 1200 qemu-system-x86_64 \
    -machine q35 \
    -m 256 \
    -drive if=pflash,format=raw,readonly=on,file=uefi/tools/OVMF_CODE_4M.fd \
    -drive if=pflash,format=raw,file=uefi/dist/VARS.fd \
    -drive format=raw,file=uefi/dist/esp.img \
    -device isa-debug-exit,iobase=0xf4,iosize=0x04 \
    -serial stdio \
    -debugcon file:target/qemu-uefi-test-ovmf.log \
    -global isa-debugcon.iobase=0x402 \
    -display none \
    -no-reboot \
    > target/qemu-uefi-test-stdout.log 2>&1
QEMU_STATUS=$?
set -e

echo "--- guest serial output ---"
cat target/qemu-uefi-test-stdout.log
echo "----------------------------"

# isa-debug-exit maps guest value V to host exit code (V << 1) | 1.
# success() writes 0x10 -> host exit code 33. Same contract as the
# BIOS path's qemu_boot_test.sh, asserted on the UEFI handoff now.
if [[ "$QEMU_STATUS" -eq 33 ]]; then
    # The GOP handoff is a required fact on this path now, not something
    # the gate merely tolerates. Before it existed the kernel booted to
    # console mode here while the BIOS path got graphics -- the same
    # kernel behaving differently by boot path, which the exit status
    # alone could not see. These three lines pin it: the stub found a
    # mode, the kernel's driver bound it, and the shell drew into it.
    MISSING=""
    grep -q "^nyrqis ubld: GOP " target/qemu-uefi-test-stdout.log \
        || MISSING="$MISSING stub-did-not-report-a-GOP-mode"
    grep -q "devices: display -- .* 32bpp .*read-back verified" target/qemu-uefi-test-stdout.log \
        || MISSING="$MISSING kernel-did-not-bind-and-verify-the-framebuffer"
    grep -q "device-mode: shell rendered .* read-back verified" target/qemu-uefi-test-stdout.log \
        || MISSING="$MISSING shell-did-not-render-into-the-pane"
    if [[ -n "$MISSING" ]]; then
        echo "FAIL: the UEFI path reached Ready but its display handoff is incomplete:$MISSING"
        echo "      A boot that reaches Ready in console mode is exactly the regression this asserts against."
        grep -E "GOP|device-mode|devices: display" target/qemu-uefi-test-stdout.log | head -6
        exit 1
    fi
    # Same pinning as the BIOS gate: the NPS-003 §3 park-and-wake demo's
    # OWN lines must appear on this boot path too (the exit code proves
    # Ready, not that every self-test ran with an OK verdict).
    for needle in \
        "blocking receive leg 1: parked empty, 1 empty wake, budget exhausted -> ReceiveTimedOut -- OK" \
        "wakes raced against C: consumed the race message" \
        "blocking receive leg 2: woken BY A SEND" \
        "experimental ipc blocking-receive proof: task C parked, got 1 empty wake" \
    ; do
        if ! grep -aqF -- "$needle" target/qemu-uefi-test-stdout.log; then
            echo "FAIL: blocking-receive demo line missing or out of contract (UEFI path): $needle"
            grep -a "task C\|task D\|task E\|blocking-receive" target/qemu-uefi-test-stdout.log | head -10
            exit 1
        fi
    done
    echo "PASS: OVMF booted the UEFI stub; kernel reached BootPhase::Ready and exited cleanly; the GOP framebuffer was handed over, bound, and the shell rendered into it; the C/D/E blocking-receive tape is pinned and matched"
    exit 0
elif [[ "$QEMU_STATUS" -eq 124 ]]; then
    echo "FAIL: UEFI boot test timed out (firmware, stub, or kernel hung before Ready)"
    exit 1
else
    echo "FAIL: unexpected QEMU exit status $QEMU_STATUS"
    exit 1
fi
