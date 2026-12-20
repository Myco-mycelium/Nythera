#!/usr/bin/env bash
#
# boot_env.sh -- put the Windows build/boot toolchain on PATH, once, for every
# entry point that needs it.
#
#   source tools/boot_env.sh || exit 1
#
# Why this file exists: on Linux `as`, `ld`, `grub-mkrescue`, `xorriso`,
# `mtools` and `qemu-system-x86_64` come from distro packages and are already
# on PATH. On Windows (Git Bash / MSYS2) every one of them has to be arranged,
# and tools/win_toolchain.sh is that arrangement: a private userspace
# toolchain under ~/.cache/nyrqis-win-tools, with `as`/`ld` dispatchers that
# keep the ELF and PE link paths apart (its header explains the layout, the
# two GNU ld emulations, the pe_stamp workaround and the one MSYS argument--
# a path behind qemu's `file:` prefix--that is not translated).
#
# That five-line `if` used to be copied into each gate, and it drifted: within
# one session tools/ carried two spellings of the same act, and a gate that
# forgot it died at its own `command -v qemu-system-x86_64` check. There is now
# one line to read in each entry point, and one file to change when the
# toolchain grows.
#
# MUST BE SOURCED, NEVER EXECUTED. Its whole job is a PATH change in the
# caller's shell; a child process cannot deliver that, so running this file
# would print nothing, change nothing, and report success.
#
# On a Unix host the branch is not taken, so the same line stands in every
# entry point and does nothing there. tools/check_toolchain_sourcing.sh
# requires that line in every script that boots QEMU, so a new gate cannot
# silently run against whatever qemu happens to be on a Windows host's PATH.

if [[ "$(uname -s)" == MINGW* || "$(uname -s)" == MSYS* ]]; then
    _boot_env_here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    # shellcheck disable=SC1091
    source "$_boot_env_here/win_toolchain.sh" || return 1
    unset _boot_env_here
fi
