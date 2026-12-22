#!/usr/bin/env bash
#
# host_shell_check.sh -- build and smoke-run the host shell renderer against
# the live ui.rs.
#
# porting/release-1-71/shell/host/hostrender.rs compiles the same ui.rs the
# kernel compiles, as a std host binary. This check keeps that path usable: it
# builds the renderer, then renders every posture and the lock screen and
# requires a layout line from each.
#
# Usage: ./tools/host_shell_check.sh

set -euo pipefail
cd "$(dirname "$0")/.."

OUT_DIR=target/host-shell
mkdir -p "$OUT_DIR"

RUSTC=(rustc)
LINKER=""
BIN="$OUT_DIR/hostrender"
case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*)
        BIN="$BIN.exe"
        # The default windows-msvc rustc needs link.exe and the Windows SDK
        # import libraries, which this host may not have. If a rustup
        # windows-gnu toolchain is installed, its rust-lld links against the
        # self-contained import libraries instead.
        gnu_tc="$( (rustup toolchain list 2>/dev/null || true) | awk '/x86_64-pc-windows-gnu/ { print $1; exit }' )"
        if [[ -n "$gnu_tc" ]]; then
            sysroot="$(rustup run "$gnu_tc" rustc --print sysroot 2>/dev/null || true)"
            lld="$sysroot/lib/rustlib/x86_64-pc-windows-gnu/bin/rust-lld.exe"
            if [[ -n "$sysroot" && -f "$lld" ]]; then
                LINKER="$(cygpath -w "$lld" 2>/dev/null || printf '%s' "$lld")"
                RUSTC=(rustup run "$gnu_tc" rustc)
            fi
        fi
        ;;
esac

echo "==> build host shell renderer"
BUILD=("${RUSTC[@]}" --edition 2021 porting/release-1-71/shell/host/hostrender.rs -o "$BIN")
if [[ -n "$LINKER" ]]; then
    BUILD+=(-C "linker=$LINKER")
fi
"${BUILD[@]}"

echo "==> render every posture and the lock screen"
for spec in "360 640 phone" "1024 700 tablet" "1024 768 dark" "1024 768 console" "1024 700 lock"; do
    # shellcheck disable=SC2086
    line="$("$BIN" $spec)"
    if [[ ! "$line" =~ ^0x[0-9a-f]+\ [A-Za-z]+\ [0-9]+\ [0-9]+\ [0-9]+$ ]]; then
        echo "FAIL: host renderer gave no layout line for '$spec': $line" >&2
        exit 1
    fi
    echo "  OK: $spec -> $line"
done
echo "PASS: the host shell renderer built against the live ui.rs and rendered every posture and the lock screen"
