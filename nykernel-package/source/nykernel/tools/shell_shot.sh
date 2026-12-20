#!/usr/bin/env bash
#
# shell_shot.sh -- boots the live ISO in QEMU WITH a display (VNC, no window
# on the desktop), waits for the live shell, and captures the screen with the
# monitor's screendump. The image lands in target/shell-shot[-<mode>].ppm.
#
#   MENU=tablet bash tools/shell_shot.sh
#
# MENU picks the disc's OWN GRUB entry (desktop, tablet, phone, console) by
# driving the menu with the monitor's sendkey, then checks the kernel's
# device-mode line to prove the entry that booted is the one asked for.
# Without MENU, GRUB's default entry boots after the menu timeout.
#
# Used to answer the one question a serial log cannot: does the live clock sit
# where the bar's clock was, and does it cover the battery?

set -uo pipefail
cd "$(dirname "$0")/.."
source tools/boot_env.sh || exit 1

ISO="${1:-dist/nyrqis-live.iso}"
MENU="${MENU:-}"
TAG="${MENU:-default}"
SHOT="${2:-C:/Users/sxint/AppData/Local/Temp/shell-shot-$TAG.ppm}"
SERIAL="target/shell-shot-$TAG-serial.log"
PORT="${SHELL_SHOT_PORT:-6020}"
# GRUB entry order in the disc's grub.cfg: desktop, tablet, phone, console.
case "$MENU" in
    "") DOWNS=0 ;;
    desktop) DOWNS=0 ;;
    tablet) DOWNS=1 ;;
    phone) DOWNS=2 ;;
    console) DOWNS=3 ;;
    *) echo "FAIL: MENU must be desktop, tablet, phone or console"; exit 1 ;;
esac
rm -f "$SERIAL" "target/shell-shot-$TAG.ppm" "${SHOT%.ppm}.ppm"

timeout 1500 qemu-system-x86_64 \
    -cdrom "$ISO" -m "${MIB:-1024}" \
    -serial "file:$SERIAL" \
    -vnc "127.0.0.1:${VNCDISPLAY:-7}" \
    -monitor "tcp:127.0.0.1:$PORT,server,nowait" \
    -no-reboot \
    >"target/shell-shot-$TAG-qemu.log" 2>&1 &
QPID=$!
cleanup() { kill "$QPID" 2>/dev/null; wait "$QPID" 2>/dev/null; }
trap cleanup EXIT

# The monitor, opened before the menu so the entry can be chosen while it is
# still up. GRUB's own menu draws on the display, so the keys go to the
# emulated keyboard through the monitor, not to a serial console.
if ! { exec 3<>"/dev/tcp/127.0.0.1/$PORT"; } 2>/dev/null; then
    echo "FAIL: could not open the QEMU monitor"
    exit 1
fi
cat <&3 >/dev/null &
DRAIN=$!

if [[ "$DOWNS" != 0 ]]; then
    sleep "${GRUB_WAIT:-2}"
    for _ in $(seq 1 "$DOWNS"); do
        printf 'sendkey down\n' >&3
        sleep 0.3
    done
    printf 'sendkey ret\n' >&3
fi

echo "waiting for the kernel's device-mode line ..."
for _ in $(seq 1 180); do
    grep -aq "device-mode: " "$SERIAL" 2>/dev/null && break
    kill -0 "$QPID" 2>/dev/null || { echo "qemu exited early"; tail -5 "target/shell-shot-$TAG-qemu.log"; exit 1; }
    sleep 1
done
MODE_LINE=$(grep -a "device-mode: " "$SERIAL" 2>/dev/null | head -1)
echo "${MODE_LINE:-no device-mode line}"
if [[ -n "$MENU" ]] && [[ "${MODE_LINE#*device-mode: $MENU}" == "$MODE_LINE" ]]; then
    echo "FAIL: the disc booted a different entry than MENU=$MENU (GRUB timing)"
    exit 1
fi

echo "waiting for the live shell ..."
for _ in $(seq 1 1200); do
    grep -aq "shell: live session" "$SERIAL" 2>/dev/null && break
    kill -0 "$QPID" 2>/dev/null || { echo "qemu exited early"; tail -5 "target/shell-shot-$TAG-qemu.log"; exit 1; }
    sleep 1
done
if ! grep -aq "shell: live session" "$SERIAL" 2>/dev/null; then
    echo "FAIL: the live shell never started"
    tail -5 "$SERIAL"
    exit 1
fi
grep -a "shell: live session" "$SERIAL"

# Let the clock repaint at least once so the shot shows the live time, not
# the mock's first frame. A larger SHOT_DELAY lets the once-a-minute chrome
# re-render (the home screen's own clock) finish on a slow host.
sleep "${SHOT_DELAY:-3}"

printf 'screendump %s\n' "$SHOT" >&3
sleep 4
kill "$DRAIN" 2>/dev/null
exec 3>&-

# QEMU writes the path it was given; copy it into the project for reading.
if [[ -f "$SHOT" ]]; then
    cp "$SHOT" "target/shell-shot-$TAG.ppm"
fi
if [[ ! -s "target/shell-shot-$TAG.ppm" ]]; then
    echo "FAIL: no screendump was written"
    exit 1
fi
ls -l "target/shell-shot-$TAG.ppm"
grep -a "shell: clock \|shell: alive at" "$SERIAL" | tail -2
echo "SHELL SHOT OK ($TAG)"
