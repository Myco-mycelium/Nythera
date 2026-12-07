#!/usr/bin/env bash
#
# check_toolchain_sourcing.sh -- fail when a script that boots QEMU does not
# source tools/boot_env.sh.
#
#   ./tools/check_toolchain_sourcing.sh           # report, exit 1 on a miss
#   ./tools/check_toolchain_sourcing.sh --quiet   # only failures (CI step)
#
# Why this exists: on Windows nothing puts qemu, GRUB or the GNU binutils on
# PATH, and the script that forgets to source tools/boot_env.sh fails in one
# of two ways -- loudly at its own `command -v qemu-system-x86_64` guard, or
# silently by using whatever qemu the host already had, which is a different
# build and therefore a different measurement. Both have happened here; the
# second is why a rule is cheaper than a memory.
#
# What counts as "boots QEMU": a logical command -- backslash continuations
# joined, comment lines dropped -- that runs qemu-system-x86_64 together with
# a machine option (-m, -kernel, -cdrom, -drive, -hda, -pflash, -append,
# -serial). A `command -v` probe or a `--version` call does not count: those
# scripts report on or install the binary rather than booting with it.
#
# Exit: 0 every QEMU-booting script sources the shared file; 1 otherwise.

set -uo pipefail
cd "$(dirname "$0")/.."

QUIET=0
[[ "${1:-}" == "--quiet" ]] && QUIET=1

# Named, with the reason each one is out of scope:
#   boot_env.sh              is the shared sourcing file itself
#   win_toolchain.sh         is the toolchain it sources
#   setup_win_toolchain.sh   CREATES the cache, so it cannot source one that
#                            may not exist yet (it verifies with --verify)
#   install_boot_tools.sh    installs the user-space QEMU/GRUB shims
#   gate_env.sh              reports whether the tools are present
#   check_toolchain_sourcing.sh  this file (the patterns it greps for)
EXEMPT=(
    tools/boot_env.sh
    tools/win_toolchain.sh
    tools/setup_win_toolchain.sh
    tools/install_boot_tools.sh
    tools/gate_env.sh
    tools/check_toolchain_sourcing.sh
)

is_exempt() {
    local f
    for f in "${EXEMPT[@]}"; do
        [[ "$f" == "$1" ]] && return 0
    done
    return 1
}

boots_qemu() {
    awk '
        { sub(/\r$/, ""); line = $0 }
        line ~ /^[[:space:]]*#/ { next }
        line ~ /\\[[:space:]]*$/ { acc = acc line " "; next }
        {
            cmd = acc line
            acc = ""
            if (cmd ~ /qemu-system-x86_64/ &&
                cmd ~ /([[:space:]]|^)-(m|kernel|cdrom|drive|hda|pflash|append|serial)([[:space:]]|=|$)/)
                found = 1
        }
        END {
            if (acc != "" && acc ~ /qemu-system-x86_64/ &&
                acc ~ /([[:space:]]|^)-(m|kernel|cdrom|drive|hda|pflash|append|serial)([[:space:]]|=|$)/)
                found = 1
            exit(found ? 0 : 1)
        }
    ' "$1"
}

FAILS=0
CHECKED=0
for f in tools/*.sh; do
    is_exempt "$f" && continue
    boots_qemu "$f" || continue
    CHECKED=$((CHECKED + 1))
    if grep -q '^[[:space:]]*source tools/boot_env.sh' "$f"; then
        [[ "$QUIET" == 1 ]] || echo "  OK: $f"
    else
        echo "FAIL: $f boots QEMU but does not source tools/boot_env.sh"
        echo "      (Windows hosts need it for QEMU/GRUB/binutils; on Linux it is a no-op)"
        FAILS=$((FAILS + 1))
    fi
done

if [[ "$FAILS" -gt 0 ]]; then
    echo "FAIL: $FAILS of $CHECKED QEMU-booting script(s) lack the shared toolchain sourcing"
    exit 1
fi
echo "PASS: every QEMU-booting script ($CHECKED checked) sources tools/boot_env.sh"
exit 0
