#!/usr/bin/env bash
#
# acpi_s5_test.sh -- boots a small QEMU test ISO whose GRUB config loads a
# synthetic DSDT with the `acpi` command before starting the kernel.
#
# The control DSDT has no _S5 and must make the hardware report say poweroff
# is unavailable, which proves the custom table is the one the kernel reads.
# The other DSDTs define \_S5 with an optional root prefix and each common AML
# integer encoding (Zero, Byte, Word, DWord, QWord); each must make poweroff
# available, and Ctrl+Alt+P must print the shell request and exit QEMU.
#
# Usage: ./tools/acpi_s5_test.sh

set -uo pipefail
cd "$(dirname "$0")/.."

# QEMU/GRUB/binutils on a Windows host come from the one shared file (a
# no-op on Linux); tools/check_toolchain_sourcing.sh requires this line.
source tools/boot_env.sh || exit 1

for tool in qemu-system-x86_64 grub-mkimage xorriso python3; do
    command -v "$tool" >/dev/null 2>&1 || {
        echo "FAIL: $tool is not on PATH (the ACPI S5 QEMU test needs it)"
        exit 1
    }
done

FAILS=0
ok()  { echo "  OK: $*"; }
bad() { echo "  FAIL: $*"; FAILS=$((FAILS + 1)); }

echo "==> building the kernel"
if ! ./build.sh > target/acpi-s5-build.log 2>&1; then
    echo "FAIL: build.sh failed (see target/acpi-s5-build.log)"
    tail -20 target/acpi-s5-build.log
    exit 1
fi

ISO_DIR=target/isofiles-acpi-s5
rm -rf "$ISO_DIR"
mkdir -p "$ISO_DIR/boot/grub"
cp target/kernel.elf "$ISO_DIR/boot/kernel.elf"
cat > "$ISO_DIR/boot/grub/grub.cfg" <<'EOF'
set timeout=0
set default=0
menuentry "Nyrqis ACPI S5 test" {
    acpi /boot/test-dsdt.aml
    multiboot2 /boot/kernel.elf nyrqis.mode=desktop
    boot
}
EOF
GRUB_MODDIR="${NYKERNEL_GRUB_MODULES:-$(dirname "$(command -v grub-mkimage)")/i386-pc}"
[[ -d "$GRUB_MODDIR" ]] || { echo "FAIL: GRUB module directory $GRUB_MODDIR not found"; exit 1; }
grub-mkimage -O i386-pc-eltorito -d "$GRUB_MODDIR" -p '(cd)/boot/grub' \
    -o "$ISO_DIR/boot/grub/eltorito.img" \
    biosdisk iso9660 normal search search_fs_file search_label acpi \
    multiboot2 all_video font gfxterm gfxterm_background video video_fb png jpeg \
    terminal relocator boot echo test configfile ls cat sleep serial minicmd halt reboot \
    part_msdos part_gpt >/dev/null 2>&1 || { echo "FAIL: grub-mkimage failed"; exit 1; }

# Write a complete DSDT with a valid header checksum and the requested body.
# $1 is the output file, $2 is none/root_zero/root_byte/root_word/root_dword/
# root_qword/plain_qword.
make_dsdt() {
    python3 - "$1" "$2" <<'PY'
import struct, sys

path, shape = sys.argv[1:3]
if shape == "none":
    body = b""
else:
    root = shape.startswith("root_")
    kind = shape.rsplit("_", 1)[-1]
    values = {
        "zero": b"\x00",
        "byte": b"\x0a\x00",
        "word": b"\x0b\x00\x00",
        "dword": b"\x0c\x00\x00\x00\x00",
        "qword": b"\x0e" + b"\x00" * 8,
    }
    if kind not in values:
        raise SystemExit("unknown DSDT shape: %s" % shape)
    content = b"\x04" + values[kind] + b"\x00\x00\x00"
    pkg_len = 1 + len(content)
    if pkg_len >= 0x40:
        raise SystemExit("test package length no longer fits one byte")
    body = b"\x08" + (b"\x5c" if root else b"") + b"_S5_" + bytes([0x12, pkg_len]) + content
header = bytearray()
header += b"DSDT"
header += struct.pack("<I", 36 + len(body))
header += bytes([2, 0])
header += b"NYRQIS"
header += b"S5TEST  "
header += struct.pack("<I", 1)
header += b"NSFT"
header += struct.pack("<I", 1)
table = header + body
table[9] = (-sum(table)) & 0xFF
open(path, "wb").write(table)
PY
}

QPID=""
DRAIN=""
MON_OPEN=0
cleanup_case() {
    if [[ "$MON_OPEN" -eq 1 ]]; then
        printf 'quit\n' >&3 2>/dev/null || true
    fi
    if [[ -n "$DRAIN" ]]; then
        kill "$DRAIN" 2>/dev/null || true
        DRAIN=""
    fi
    if [[ "$MON_OPEN" -eq 1 ]]; then
        exec 3>&- 2>/dev/null || true
        MON_OPEN=0
    fi
    if [[ -n "$QPID" ]]; then
        local i=0
        while kill -0 "$QPID" 2>/dev/null && [[ $i -lt 20 ]]; do
            sleep 0.25
            i=$((i + 1))
        done
        if kill -0 "$QPID" 2>/dev/null; then
            if [[ -r "/proc/$QPID/winpid" ]]; then
                taskkill //F //PID "$(cat "/proc/$QPID/winpid")" >/dev/null 2>&1 || true
            else
                kill "$QPID" 2>/dev/null || true
            fi
        fi
        wait "$QPID" 2>/dev/null || true
        QPID=""
    fi
}
trap cleanup_case EXIT

# $1 name, $2 DSDT shape, $3 "unavailable" or "available", $4 early or poweroff.
# The early cases stop at the acpi: S5 line during kernel init; the poweroff
# case also waits for the live shell, sends Ctrl+Alt+P, and requires QEMU to
# exit. Only root_qword needs the long live-shell boot.
run_case() {
    local name="$1" shape="$2" expect="$3" mode="$4"
    local log="target/acpi-s5-$name.log"
    local qlog="target/acpi-s5-$name.qemu.log"
    local iso="target/acpi-s5-test.iso"
    local port=$((6800 + RANDOM % 200))

    rm -f "$log" "$qlog" "$iso"
    make_dsdt "$ISO_DIR/boot/test-dsdt.aml" "$shape" || {
        bad "$name: could not create the custom DSDT"
        return
    }
    if ! xorriso -as mkisofs -o "$iso" -V NYRQIS \
        -b boot/grub/eltorito.img -no-emul-boot -boot-load-size 4 -boot-info-table \
        "$ISO_DIR" >/dev/null 2>&1; then
        bad "$name: could not build the test ISO"
        return
    fi

    qemu-system-x86_64 \
        -cdrom "$iso" -m 1024 \
        -serial "file:$log" -display none -no-reboot \
        -monitor "tcp:127.0.0.1:$port,server,nowait" \
        >"$qlog" 2>&1 &
    QPID=$!

    for _ in $(seq 1 80); do
        if { exec 3<>"/dev/tcp/127.0.0.1/$port"; } 2>/dev/null; then
            MON_OPEN=1
            break
        fi
        kill -0 "$QPID" 2>/dev/null || break
        sleep 0.25
    done
    if [[ "$MON_OPEN" -ne 1 ]]; then
        bad "$name: could not open the QEMU monitor (see $qlog)"
        cleanup_case
        return
    fi
    cat <&3 >/dev/null 2>&1 &
    DRAIN=$!

    if [[ "$mode" == "early" ]]; then
        local waited=0 line
        while [[ $waited -lt 180 ]]; do
            grep -aq "acpi: S5 poweroff" "$log" 2>/dev/null && break
            kill -0 "$QPID" 2>/dev/null || break
            sleep 0.5
            waited=$((waited + 1))
        done
        line="$(grep -a "acpi: S5 poweroff" "$log" 2>/dev/null | tail -1 | tr -d '\r')"
        if [[ -z "$line" ]]; then
            bad "$name: the boot printed no acpi: S5 poweroff line (see $log)"
        elif [[ "$line" == *"acpi: S5 poweroff $expect"* ]]; then
            ok "$name: custom DSDT shape $shape made the kernel report $expect"
        else
            bad "$name: custom DSDT shape $shape produced '$line'"
        fi
        cleanup_case
        return
    fi

    local waited=0
    while [[ $waited -lt 300 ]]; do
        grep -aq "shell: hardware report" "$log" 2>/dev/null && break
        kill -0 "$QPID" 2>/dev/null || break
        sleep 1
        waited=$((waited + 1))
    done
    local report
    report="$(grep -a "shell: hardware report" "$log" 2>/dev/null | tail -1 | tr -d '\r')"
    if [[ -z "$report" ]]; then
        bad "$name: the boot printed no hardware report (see $log)"
        cleanup_case
        return
    fi
    if [[ "$report" != *"ACPI poweroff available"* ]]; then
        bad "$name: custom DSDT shape $shape was not accepted: $report"
        cleanup_case
        return
    fi

    printf 'sendkey ctrl-alt-p\n' >&3
    for _ in $(seq 1 160); do
        grep -aq "shell: Ctrl+Alt+P -- power off requested" "$log" 2>/dev/null && break
        kill -0 "$QPID" 2>/dev/null || break
        sleep 0.25
    done
    local exited=0
    for _ in $(seq 1 80); do
        if ! kill -0 "$QPID" 2>/dev/null; then
            exited=1
            break
        fi
        sleep 0.25
    done
    if ! grep -aq "shell: Ctrl+Alt+P -- power off requested" "$log" 2>/dev/null; then
        bad "$name: the shell wrote no Ctrl+Alt+P poweroff line (see $log)"
    elif [[ "$exited" -ne 1 ]]; then
        bad "$name: the shell wrote the poweroff line but QEMU did not exit"
    else
        ok "$name: custom DSDT shape $shape was accepted and Ctrl+Alt+P powered off the VM"
    fi
    cleanup_case
}

echo "==> DSDT shapes (GRUB loads each custom DSDT before the kernel)"
run_case control none unavailable early
run_case root_zero root_zero available early
run_case root_byte root_byte available early
run_case root_word root_word available early
run_case root_dword root_dword available early
run_case root_qword root_qword available poweroff
run_case plain_qword plain_qword available early

echo
if [[ "$FAILS" -ne 0 ]]; then
    echo "FAIL: $FAILS ACPI S5 shape check(s) failed"
    exit 1
fi
echo "PASS: ACPI _S5 accepts optional root prefixes and common AML integer forms"
