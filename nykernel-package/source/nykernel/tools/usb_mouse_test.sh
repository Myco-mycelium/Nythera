#!/usr/bin/env bash
#
# usb_mouse_test.sh -- boots the kernel in QEMU with an emulated USB mouse,
# drives that mouse over the QEMU monitor, presses a key, and requires the
# kernel's own transcript to show:
#
#   1. the driver configured the emulated mouse on the expected controller;
#   2. the pointer session was armed before the scheduler proofs ran;
#   3. those proofs still ran, and the boot printed its pointer tally
#      (the pointer is served on the timer tick, not by a boot-blocking loop);
#   4. the ring-3 chain and the guard-page proof ran in the same boot;
#   5. the live shell took the machine after them;
#   6. host-driven mouse motion reached the pointer IN the shell;
#   7. key 2 switched the session identity;
#   8. the shell's clock moved.
#
# Input goes through the HMP monitor. Two traps that cost hours here:
#   * the monitor echoes every character it receives, so a writer that never
#     reads eventually blocks the monitor at its socket buffer -- the guest
#     then sees no input at all. A background `cat` drains the echo.
#   * QMP `input-send-event` with an explicit `device` aborts QEMU 11.1.3 on
#     `-display none` ("Property 'qemu-fixed-text-console.device' not
#     found"), so the device-targeted route is not used.
#
# Modes:
#   (none)    qemu_test build, xHCI controller (the exit-code gate build).
#   --uhci    qemu_test build, the mouse on an added UHCI controller.
#   --normal  NORMAL build, xHCI -- the build the live ISO ships.

set -uo pipefail
cd "$(dirname "$0")/.."

source tools/boot_env.sh || exit 1

MODE="${1:-}"
case "$MODE" in
    --uhci)
        DEVICE_ARG="-device piix3-usb-uhci,id=uhci -device usb-mouse,bus=uhci.0"
        LABEL="UHCI"
        BUILD_FLAG="--qemu-test"
        ;;
    --normal)
        DEVICE_ARG="-device qemu-xhci,id=xhci -device usb-mouse,bus=xhci.0"
        LABEL="normal build, xHCI"
        BUILD_FLAG=""
        ;;
    *)
        DEVICE_ARG="-device qemu-xhci,id=xhci -device usb-mouse,bus=xhci.0"
        LABEL="xHCI"
        BUILD_FLAG="--qemu-test"
        ;;
esac

# shellcheck disable=SC2086
./build.sh $BUILD_FLAG >/dev/null 2>&1 || { echo "FAIL: build failed"; exit 1; }

ISO_DIR=target/isofiles-usb
rm -rf "$ISO_DIR"
mkdir -p "$ISO_DIR/boot/grub"
cp target/kernel.elf "$ISO_DIR/boot/kernel.elf"
cat > "$ISO_DIR/boot/grub/grub.cfg" <<'EOF'
set timeout=0
set default=0
menuentry "Nyrqis Kernel (usb test)" {
    multiboot2 /boot/kernel.elf
    boot
}
EOF
if command -v grub-mkrescue >/dev/null 2>&1; then
    grub-mkrescue -o target/nyrqis-usb-test.iso "$ISO_DIR" >/dev/null 2>&1
else
    GRUB_MODDIR="${NYKERNEL_GRUB_MODULES:-$(dirname "$(command -v grub-mkimage)")/i386-pc}"
    grub-mkimage -O i386-pc-eltorito -d "$GRUB_MODDIR" -p '(cd)/boot/grub' \
        -o "$ISO_DIR/boot/grub/eltorito.img" \
        biosdisk iso9660 normal search search_fs_file search_label \
        multiboot2 all_video font gfxterm gfxterm_background video video_fb png jpeg \
        terminal relocator boot echo test configfile ls cat sleep serial minicmd halt reboot \
        part_msdos part_gpt >/dev/null 2>&1
    xorriso -as mkisofs -o target/nyrqis-usb-test.iso -V NYRQIS \
        -b boot/grub/eltorito.img -no-emul-boot -boot-load-size 4 -boot-info-table \
        "$ISO_DIR" >/dev/null 2>&1
fi

LOG=target/usb-mouse-serial.log
PORT="${USB_MOUSE_MONITOR_PORT:-$((5500 + RANDOM % 400))}"
rm -f "$LOG"

# shellcheck disable=SC2086
timeout 2400 qemu-system-x86_64 \
    -cdrom target/nyrqis-usb-test.iso \
    -device isa-debug-exit,iobase=0xf4,iosize=0x04 \
    $DEVICE_ARG \
    -serial stdio \
    -monitor "tcp:127.0.0.1:$PORT,server,nowait" \
    -display none \
    -no-reboot \
    > "$LOG" 2>&1 &
QPID=$!
DRAIN_PID=0
MOTION_PID=0

cleanup() { kill "$MOTION_PID" "$DRAIN_PID" "$QPID" 2>/dev/null; wait "$QPID" 2>/dev/null; }
trap cleanup EXIT

wait_for() { # wait_for <grep pattern> <seconds>
    for _ in $(seq 1 "$2"); do
        grep -aqE "$1" "$LOG" 2>/dev/null && return 0
        kill -0 "$QPID" 2>/dev/null || return 1
        sleep 1
    done
    return 1
}

# 1. The driver must configure the emulated mouse.
if ! wait_for "usb: (xHCI|UHCI) port .* -> (boot mouse|absolute tablet)" 1500; then
    echo "FAIL ($LABEL): no USB HID pointer was configured"
    grep -a "usb:\|devices:   usb-hid" "$LOG" | tail -20
    exit 1
fi
grep -a "usb: " "$LOG" | tail -1

# 2. The session must be armed. The 0x84 self-test runs BEFORE the pointer
#    test by design; the scheduler proofs come after it, and their order
#    against the arm line is judged by line number in step 4.
if ! wait_for "pointer: session armed" 1500; then
    echo "FAIL ($LABEL): the pointer session was never armed"
    tail -20 "$LOG"
    exit 1
fi
grep -a "pointer: session armed" "$LOG"

# 3. Keep the mouse moving from here on, through the proofs and the shell.
if ! exec 3<>"/dev/tcp/127.0.0.1/$PORT"; then
    echo "FAIL ($LABEL): could not open the QEMU monitor on 127.0.0.1:$PORT"
    exit 1
fi
# Drain the monitor's echo so it never blocks on an unread socket.
cat <&3 >/dev/null &
DRAIN_PID=$!
(
    for _ in $(seq 1 900); do
        printf 'mouse_move 9 6\n' >&3 || break
        sleep 0.4
    done
) &
MOTION_PID=$!

# 4. The boot prints its pointer tally before the ring-3 chain.
if ! wait_for "motion packet\(s\) applied over" 1500; then
    echo "FAIL ($LABEL): the boot never printed the pointer tally"
    tail -20 "$LOG"
    exit 1
fi
LINE=$(grep -a "motion packet(s) applied over" "$LOG" | tail -1)
echo "$LINE"
SERVICE_TICKS=$(sed -n 's/.*applied over \([0-9][0-9]*\) timer tick(s).*/\1/p' <<<"$LINE")
if [[ -z "${SERVICE_TICKS:-}" || "${SERVICE_TICKS:-0}" -eq 0 ]]; then
    echo "FAIL ($LABEL): the pointer service never ran on a timer tick"
    exit 1
fi

# The UHCI leg is the CONTROLLER check: on this host a qemu_test build
# spends ~25 minutes in the platform cycle before the ring-3 chain even
# starts, so its end-of-boot shell is asserted by the normal-build run
# below instead. What this leg proves is that UHCI binds, that the timer
# tick reaps its reports, and that motion reaches the pointer.
if [[ "$MODE" == "--uhci" ]]; then
    for needle in "experimental scheduler: 7 tasks registered" "service-0x84 gate park self-test"; do
        if ! grep -aq "$needle" "$LOG"; then
            echo "FAIL ($LABEL): the pointer path skipped a proof: '$needle' is missing"
            exit 1
        fi
    done
    UHCI_MOVES=$(sed -n 's/.*pointer: \([0-9][0-9]*\) motion packet(s) applied over.*//p' <<<"$LINE")
    if [[ -z "${UHCI_MOVES:-}" || "${UHCI_MOVES:-0}" -eq 0 ]]; then
        echo "FAIL ($LABEL): the mouse was configured but no motion reached the pointer"
        exit 1
    fi
    echo "PASS ($LABEL): $UHCI_MOVES motion packet(s) reached the pointer; the pointer is served on the timer tick and the proofs still ran."
    echo "The live shell's keys and clock are asserted by the normal-build run."
    exit 0
fi

# 5. The live shell must take the machine after the last proof.
if ! wait_for "shell: live session" 900; then
    echo "FAIL ($LABEL): the boot never reached the live shell"
    tail -20 "$LOG"
    exit 1
fi
grep -a "shell: live session" "$LOG"

# 6. Every later proof, and the arm line before them.
ARM_LINE=$(grep -an "pointer: session armed" "$LOG" | head -1 | cut -d: -f1)
SCH_LINE=$(grep -an "experimental scheduler: 7 tasks registered" "$LOG" | head -1 | cut -d: -f1)
if [[ -n "${ARM_LINE:-}" && -n "${SCH_LINE:-}" && "$SCH_LINE" -lt "$ARM_LINE" ]]; then
    echo "FAIL ($LABEL): the scheduler proofs ran before the pointer was armed (proof line $SCH_LINE, arm line $ARM_LINE)"
    exit 1
fi
for needle in "experimental scheduler: 7 tasks registered" "experimental scheduler self-test" "service-0x84 gate park self-test" "memory guard-demo self-test: overflow write" "phase 1+2+3+4+ring3-elf-isolation-poc+guard-pages complete"; do
    if ! grep -aq "$needle" "$LOG"; then
        echo "FAIL ($LABEL): a boot proof is missing: '$needle'"
        exit 1
    fi
done

# 7. Mouse motion must reach the pointer while the shell owns the screen.
sleep 12
if ! wait_for "shell: alive at .* [1-9][0-9]* motion packet" 90; then
    echo "FAIL ($LABEL): no mouse motion reached the pointer in the live shell"
    grep -a "shell: alive" "$LOG" | tail -3
    exit 1
fi
ALIVE=$(grep -a "shell: alive at" "$LOG" | tail -1)
echo "$ALIVE"

# 8. Key 2 must switch the session identity.
kill "$MOTION_PID" 2>/dev/null; MOTION_PID=0
printf 'sendkey 2\n' >&3
if ! wait_for "shell: key 2 switched the session to" 90; then
    echo "FAIL ($LABEL): key 2 did not switch the identity in the live shell"
    tail -10 "$LOG"
    exit 1
fi
grep -a "shell: key 2 switched" "$LOG"

# 9. The shell's clock must move.
if ! wait_for "shell: clock " 100; then
    echo "FAIL ($LABEL): the shell clock never moved"
    tail -10 "$LOG"
    exit 1
fi
grep -a "shell: clock " "$LOG" | tail -1

MOVES=$(sed -n 's/.*-- \([0-9][0-9]*\) motion packet(s).*/\1/p' <<<"$ALIVE")
echo "PASS ($LABEL): $MOVES motion packet(s) reached the pointer inside the live shell."
echo "Also OK: every proof ran, key 2 switched the identity, and the clock ticked."
