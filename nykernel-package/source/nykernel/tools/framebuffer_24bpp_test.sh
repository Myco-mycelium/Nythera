#!/usr/bin/env bash
# framebuffer_24bpp_test.sh -- force a 24bpp linear framebuffer and prove the
# driver + shell renderer handle it, not just the 32bpp mode QEMU picks by
# default.
#
# The boot request leaves depth 0 (no preference), so GRUB's gfxmode decides.
# This builds a throwaway ISO whose GRUB config asks for 1024x768x24 and
# asserts the kernel's own display line says 24bpp, then that the shell
# rendered and its read-back verified. A host whose GRUB refuses 24bpp fails
# this gate loudly instead of silently testing 32bpp again.
set -euo pipefail
cd "$(dirname "$0")/.."
# QEMU/GRUB/binutils on a Windows host come from the one shared file (a
# no-op on Linux); tools/check_toolchain_sourcing.sh requires this line.
source tools/boot_env.sh || exit 1
. tools/deadline.sh

WORK=target/fb24
SERIAL="$WORK/serial.log"
TIMEOUT=${FB24_TIMEOUT:-300}
rm -rf "$WORK"
mkdir -p "$WORK/boot/grub"
cp target/kernel.elf "$WORK/boot/kernel.elf"
cat > "$WORK/boot/grub/grub.cfg" <<'GRUB'
set timeout=0
set default=0
insmod all_video
set gfxmode=1024x768x24
set gfxpayload=keep
menuentry "Nyrqis 24bpp" {
    multiboot2 /boot/kernel.elf nyrqis.mode=tablet
}
GRUB
grub-mkrescue -o "$WORK/fb24.iso" "$WORK" >/dev/null 2>&1 \
    || { echo "FAIL: grub-mkrescue failed"; exit 1; }

rm -f "$SERIAL"
setsid qemu-system-x86_64 -m 512 \
    -drive file="$WORK/fb24.iso",format=raw,if=ide,index=0,media=cdrom \
    -boot d -serial "file:$SERIAL" -display none -vga std -no-reboot \
    >"$WORK/qemu.log" 2>&1 &
QPID=$!
trap 'kill -- -"$QPID" 2>/dev/null || true' EXIT

deadline=$(deadline_in "$TIMEOUT")
while ! deadline_passed "$deadline"; do
    grep -q "screen: settled" "$SERIAL" 2>/dev/null && break
    grep -q "KERNEL PANIC\|EXCEPTION:" "$SERIAL" 2>/dev/null && break
    sleep 0.2
done
kill -- -"$QPID" 2>/dev/null || true
wait "$QPID" 2>/dev/null || true
trap - EXIT

if grep -q "KERNEL PANIC\|EXCEPTION:" "$SERIAL"; then
    echo "FAIL: the kernel faulted in the 24bpp leg"
    grep -A4 "KERNEL PANIC\|EXCEPTION:" "$SERIAL" | head -8
    exit 1
fi

display=$(grep -m1 "devices: display --" "$SERIAL" || true)
echo "display: ${display:-<none>}"
if ! grep -q "devices: display -- .* 24bpp " "$SERIAL"; then
    echo "FAIL: GRUB did not hand the kernel a 24bpp mode (the driver was not exercised)"
    exit 1
fi
if ! grep -q "device-mode: shell rendered .*read-back verified" "$SERIAL"; then
    echo "FAIL: the shell did not render and read back under 24bpp"
    tail -8 "$SERIAL"
    exit 1
fi
echo "PASS: 24bpp framebuffer bound, shell rendered, and read-back verified"
