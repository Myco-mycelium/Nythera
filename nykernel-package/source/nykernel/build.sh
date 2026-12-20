#!/usr/bin/env bash
#
# build.sh -- builds boot/boot.o (GNU as), the Rust kernel staticlib
# (via cargo build-std for the freestanding target -- see
# .cargo/config.toml and IMPLEMENTATION_STATUS.md for why RUSTC_BOOTSTRAP
# is required in this environment), and links them into a single
# Multiboot2-bootable ELF using linker.ld.
#
# Usage: ./build.sh [--release] [--qemu-test]

set -euo pipefail
cd "$(dirname "$0")"

# The PE links' TimeDateStamp is time(2) at link time by default; the
# bound-import composition reads it back through SEVERAL files' own
# tables (the provider's .edata, whose stamp the bound/carrier
# descriptors must equal, and the forwarder host's, whose stamp the
# ref-aware descriptors declare), so two DLLs linked across a
# wall-clock second boundary compose into a build-second flake the
# layout gate (correctly) refuses. binutils' PE linker honors
# SOURCE_DATE_EPOCH -- a fixed epoch makes every PE link in one build
# carry the SAME stamp, deterministically. Verified empirically: two
# links two seconds apart produce identical stamps.
export SOURCE_DATE_EPOCH=946684800

# Say what this build is building, in the log itself: tools/source_state.py
# hashes the kernel source set (tracked or untracked-but-not-ignored, logs
# excluded) and names the commit, so tools/make_progress_zip.py can decide
# whether a log still describes the tree by comparing content instead of
# file mtimes. Missing python is not a build failure -- the line is
# provenance, and a run that cannot state it says so in one sentence.
_state_py="$(command -v python3 || command -v python || true)"
if [[ -n "$_state_py" ]]; then
    "$_state_py" "$(cd ../../.. && pwd)/tools/source_state.py" || true
fi

# The freestanding target spec asks for `rust-lld` by name (linker-flavor
# gnu-lld). A rustup toolchain ships rust-lld inside its sysroot bin
# directory, which is NOT on PATH by default, so a bare `./build.sh` would
# otherwise fail at the link step with "rust-lld not found". Prefer a
# rust-lld already reachable on PATH (e.g. a distro lld); otherwise prepend
# the active toolchain's sysroot bin directory. No-op when rust-lld is
# already available.
# Windows toolchains ship the linker as rust-lld.exe, so both the PATH probe
# and the sysroot search accept the .exe spelling; on Linux the bare name is
# all there is and this changes nothing.
if ! command -v rust-lld >/dev/null 2>&1 && ! command -v rust-lld.exe >/dev/null 2>&1; then
    _sysroot="$(rustc --print sysroot 2>/dev/null || true)"
    if [[ -n "$_sysroot" ]]; then
        _rust_lld="$(find "$_sysroot" \( -name rust-lld -o -name rust-lld.exe \) -type f 2>/dev/null | head -n1)"
        if [[ -n "$_rust_lld" ]]; then
            export PATH="$(dirname "$_rust_lld"):$PATH"
        fi
    fi
fi

PROFILE=debug
CARGO_FLAGS=()
FEATURES=()
if [[ "${1:-}" == "--release" || "${2:-}" == "--release" ]]; then
    PROFILE=release
    CARGO_FLAGS+=(--release)
fi
if [[ "${1:-}" == "--qemu-test" || "${2:-}" == "--qemu-test" ]]; then
    FEATURES+=(--features qemu_test)
fi
# Extra cargo features, set by tools/live_iso_selfcheck.sh for its size-gated
# mutant build. The selfcheck needs a failure that depends on the GUEST'S SIZE,
# so it asks this script to build the real sources with one feature armed --
# never a binary it patched by hand, which would prove nothing about this tree.
# Empty in every normal build.
if [[ -n "${NYKERNEL_EXTRA_FEATURES:-}" ]]; then
    FEATURES+=(--features "$NYKERNEL_EXTRA_FEATURES")
fi

# A Windows host (Git Bash/MSYS2) has no distro binutils or boot tooling, and
# no single GNU ld there supports both the ELF64 and the PE32+ links this
# build performs. tools/win_toolchain.sh puts dispatchers for both emulations
# plus GRUB/xorriso/QEMU on PATH; on Linux it is not reached at all.
if [[ "$(uname -s)" == MINGW* || "$(uname -s)" == MSYS* ]]; then
    # shellcheck disable=SC1091
    source tools/win_toolchain.sh || exit 1
fi

mkdir -p target

echo "==> building userprog/userprog.elf and userprog/userprog_b.elf (real ELF64 test executables for experimental::elf)"
as --64 userprog/prog.s -o userprog/prog.o
ld -n -T userprog/linker.ld -o userprog/userprog.elf userprog/prog.o
as --64 userprog/prog_b.s -o userprog/prog_b.o
ld -n -T userprog/linker.ld -o userprog/userprog_b.elf userprog/prog_b.o
as --64 userprog/prog_svc84.s -o userprog/prog_svc84.o
ld -n -T userprog/linker_svc84.ld -o userprog/userprog_svc84.elf userprog/prog_svc84.o
# The 0x84 proof's SECOND ring-3 process: its own load address (0x7...),
# linked and embedded the same way as the first.
as --64 userprog/prog_svc84_peer.s -o userprog/prog_svc84_peer.o
ld -n -T userprog/linker_svc84_peer.ld -o userprog/userprog_svc84_peer.elf userprog/prog_svc84_peer.o
as --64 userprog/prog_yield.s -o userprog/prog_yield.o
ld -n -T userprog/linker_yield.ld -o userprog/userprog_yield.elf userprog/prog_yield.o
as --64 userprog/prog_spin.s -o userprog/prog_spin.o
ld -n -T userprog/linker_yield.ld -o userprog/userprog_spin.elf userprog/prog_spin.o
as --64 userprog/prog_pie.s -o userprog/prog_pie.o
# `-z relro` is STATED rather than inherited: a Linux-targeted GNU ld defaults
# to it, but the generic x86_64-elf target used on Windows hosts does not, and
# pie_demo's premise ("a default `ld -pie` build always has one") is a claim
# about the FILE. Asking for it here makes that premise true on every host
# instead of only on the one whose linker happens to agree.
ld -pie -z relro --no-dynamic-linker -o userprog/userprog_pie.elf userprog/prog_pie.o
as --64 userprog/prog_dyn.s -o userprog/prog_dyn.o
echo "==> link userprog/userprog_dyn.elf (a real shared object, `ld -shared`: DT_HASH/DT_SYMTAB/DT_STRTAB + GLOB_DAT/64 relocations)"
# `-z relro` is stated, not inherited: elf_dyn_demo's premise is that the
# .so's GOT sits inside PT_GNU_RELRO (that is what exercises the loader's
# grant half), and the generic x86_64-elf ld does not lay that region out by
# default. The demo locates the slots by SYMBOL now, so the offsets below are
# free to differ between targets.
ld -shared -z relro --hash-style=both -o userprog/userprog_dyn.elf userprog/prog_dyn.o
# The SAME object linked WITHOUT `-z relro` -- a file with no PT_GNU_RELRO at
# all. `-z norelro` is stated for the same reason `-z relro` is above: a
# Linux-targeted GNU ld turns RELRO on by default, so "no -z relro" would
# still produce a PT_GNU_RELRO on this host and break the fixture's premise.
# elf_dyn_demo loads it as a second, distinct fixture and asserts its GLOB_DAT
# and R_X86_64_64 entries are still applied: the loader's relocation pass must
# not be gated on a RELRO region existing.
ld -shared -z norelro --hash-style=both -o userprog/userprog_dyn_norelro.elf userprog/prog_dyn.o
# The no-RELRO negative control: a relro-less object whose ONE GLOB_DAT entry
# names an undefined symbol, so the loader must REFUSE the load instead of
# succeeding with a zeroed slot.
as --64 userprog/prog_norelro_bad.s -o userprog/prog_norelro_bad.o
ld -shared -z norelro --hash-style=both -o userprog/userprog_norelro_bad.elf userprog/prog_norelro_bad.o
echo "==> link userprog/userprog_cross_{lib,app}.elf (real .so PAIR for cross-object resolution: lib exports cross_value/dup_symbol; app references cross_value UNDEF via GOTPCREL and re-exports dup_symbol as the interposition control)"
as --64 userprog/prog_cross_lib.s -o userprog/prog_cross_lib.o
# Same stated `-z relro` as the dyn demo: the cross demo's RELRO half is
# unreachable without a PT_GNU_RELRO in the app, and symbol-located slots keep
# the checks independent of where the linker puts .got.
ld -shared -z relro --hash-style=both -o userprog/userprog_cross_lib.elf userprog/prog_cross_lib.o
as --64 userprog/prog_cross_app.s -o userprog/prog_cross_app.o
ld -shared -z relro --hash-style=both -o userprog/userprog_cross_app.elf userprog/prog_cross_app.o
echo "==> link userprog/userprog_cross_all_*: the VERSIONED, SONAMED provider pair + the all-in-one DEPENDENT (DT_NEEDED + VERNEED/VERSYM + lazy-capable PLT)"
as --64 userprog/prog_cross_all_lib.s -o userprog/prog_cross_all_lib.o
ld -shared --hash-style=both -soname crosslib.so.1 --version-script=userprog/ver_lib_v1.ld -o userprog/userprog_cross_all_lib.elf userprog/prog_cross_all_lib.o
ld -shared --hash-style=both -soname crosslib.so.1 --version-script=userprog/ver_lib_v2.ld -o userprog/userprog_cross_all_lib2.elf userprog/prog_cross_all_lib.o
as --64 userprog/prog_cross_all.s -o userprog/prog_cross_all.o
ld -shared -z relro --hash-style=both -o userprog/userprog_cross_all.elf userprog/prog_cross_all.o userprog/userprog_cross_all_lib.elf
echo "==> link userprog/userprog_cross_all4.elf: provider D (SONAME crosslib4.so.1; the THIRD catalog hop -- the chain's reliance on provider A is recorded by link line, as always)"
as --64 userprog/prog_cross_all4_lib.s -o userprog/prog_cross_all4_lib.o
ld -shared --no-as-needed --hash-style=both -soname crosslib4.so.1 -o userprog/userprog_cross_all4.elf userprog/prog_cross_all4_lib.o userprog/userprog_cross_all_lib.elf
echo "==> link userprog/userprog_cross_all3.elf: provider C (SONAME crosslib3.so.1; its link against provider D gives the depth-3 chain its MIDDLE hop)"
as --64 userprog/prog_cross_all3_lib.s -o userprog/prog_cross_all3_lib.o
ld -shared --no-as-needed --hash-style=both -soname crosslib3.so.1 -o userprog/userprog_cross_all3.elf userprog/prog_cross_all3_lib.o userprog/userprog_cross_all4.elf
echo "==> link userprog/userprog_cross_all2.elf: provider B (SONAME crosslib2.so.1; its link against provider C records the chain's crosslib2 -> crosslib3 edge, the FIRST of THREE catalog hops)"
as --64 userprog/prog_cross_all2_lib.s -o userprog/prog_cross_all2_lib.o
ld -shared --no-as-needed --hash-style=both -soname crosslib2.so.1 -o userprog/userprog_cross_all2.elf userprog/prog_cross_all2_lib.o userprog/userprog_cross_all3.elf
echo "==> link userprog/userprog_interposer.elf: the interposition overlay (SONAME interposer.so.1; exports a CONFLICTING dup_symbol -- the interposition proof's other side)"
as --64 userprog/prog_interpos.s -o userprog/prog_interpos.o
ld -shared --hash-style=both -soname interposer.so.1 -o userprog/userprog_interposer.elf userprog/prog_interpos.o
echo "==> link userprog/userprog_deps.elf: dependent #3 -- lazy-capable PLT + versioned GLOB_DAT + INTERPOSED UNDEF GLOB_DAT + WEAK UNDEF (weak bind, no provider matches it at all)"
as --64 userprog/prog_deps_dep.s -o userprog/prog_deps_dep.o
ld -shared -z relro --no-as-needed --hash-style=both -o userprog/userprog_deps.elf userprog/prog_deps_dep.o userprog/userprog_cross_all2.elf userprog/userprog_cross_all_lib.elf
echo "==> link userprog/userprog_weak.elf: the WEAK VERSION-FLAG artifact -- its ONLY undefined symbol is a WEAK bind of cross_value@VERS_1.0, so GNU ld records the VERNEED dependency with VER_FLG_WEAK (the gate pins Flags: WEAK)"
as --64 userprog/prog_weak_dep.s -o userprog/prog_weak_dep.o
ld -shared -z relro --no-as-needed --hash-style=both -o userprog/userprog_weak.elf userprog/prog_weak_dep.o userprog/userprog_cross_all_lib.elf
echo "==> link userprog/userprog_plt_res.elf: the OWN-.plt GNU-protocol dependent -- an ORDINARY `ld -shared` product (real linker .plt + .got.plt + JUMP_SLOT cross_fn); the increment is that the KERNEL arms the object's OWN .plt/.got.plt (GOT[1] link-map cookie, GOT[2] resolver thunk) instead of emitting synthetic int-0x88 stubs"
as --64 userprog/prog_plt_res.s -o userprog/prog_plt_res.o
ld -shared --hash-style=both -o userprog/userprog_plt_res.elf userprog/prog_plt_res.o userprog/userprog_cross_all_lib.elf
echo "==> link userprog/userprog_pltprov.elf + userprog_multi.elf: the MULTI-ENTRY GNU pair -- a second sonamed provider (pltprov.so.1, two function exports fn_a/fn_b) and a dependent linking BOTH providers, so its .rela.plt carries TWO JUMP_SLOT entries bound lazily, one per first call, through one link-map cookie"
as --64 userprog/prog_pltprov.s -o userprog/prog_pltprov.o
ld -shared --hash-style=both -soname pltprov.so.1 -o userprog/userprog_pltprov.elf userprog/prog_pltprov.o
as --64 userprog/prog_multi_plt.s -o userprog/prog_multi_plt.o
ld -shared --hash-style=both --no-as-needed -o userprog/userprog_multi.elf userprog/prog_multi_plt.o userprog/userprog_cross_all_lib.elf userprog/userprog_pltprov.elf
echo "==> link userprog/userprog_pltless.elf: the PLT-LESS boundary artifact -- a real `ld -shared` dependent whose ONLY relocation is a versioned GLOB_DAT (no .rela.plt at all): requesting the GNU own-.plt mode on it is a typed MalformedDynamicTables refusal; its eager load resolves with no GNU side effects"
as --64 userprog/prog_pltless.s -o userprog/prog_pltless.o
ld -shared -z relro --no-as-needed --hash-style=both -o userprog/userprog_pltless.elf userprog/prog_pltless.o userprog/userprog_cross_all_lib.elf
# This environment's GNU ld records weak binds but never emits VER_FLG_WEAK
# on the vernaux; the weak-version-FLAG half of the kernel's rule needs a
# real flagged artifact, so the build composes it (readelf-verified by the gate).
python3 tools/patch_weak_verneed.py userprog/userprog_weak.elf || exit 1

echo "==> link userprog pe-import PAIR: the provider DLL (its own ld-synthesized .edata) + the client linked DIRECTLY against it -- GNU ld emits the client's REAL import table (IMAGE_DIRECTORY_ENTRY_IMPORT) and IAT; no dlltool, no import library"
as --64 userprog/prog_pe_import_dll.s -o userprog/prog_pe_import_dll.o
# ImageBase 0x180000000000: PML4 index 0x18. The bases must be OUTSIDE
# the shared PML4[0] identity subtree: pe_demo's program lives at
# 0x140000000 under index 0, and a shared-index collision surfaced as a
# PageAlreadyMapped on the second import demo's header page (boot-caught,
# fixed at cause by picking private indexes for both halves).
ld -m i386pep --shared --enable-auto-import --image-base=0x180000000000 -o userprog/userprog_pe_import_dll.dll userprog/prog_pe_import_dll.o
as --64 userprog/prog_pe_import_app.s -o userprog/prog_pe_import_app.o
as --64 userprog/prog_pe.s -o userprog/prog_pe.o
ld -m i386pep --subsystem native -e _start -o userprog/userprog_pe.exe userprog/prog_pe.o
as --64 userprog/prog_pe_reloc.s -o userprog/prog_pe_reloc.o
ld -m i386pep --subsystem native -e _start -o userprog/userprog_pe_reloc.exe userprog/prog_pe_reloc.o

# The FORWARDER HOST (a second real provider) and the checked
# COMPOSITION step: links DIRECTLY against the primary provider is how
# the client got its first two imports; this second provider is linked
# first LIKE a normal DLL -- three real exported stub functions -- and
# then tools/patch_pe_forwarders.py composes, self-verified:
# (a) the forwarder-host's three EAT entries become directory-internal
#     forwarder STRING references (into raw-section padding the
#     extension freshly owns -- the extension is checked to not touch
#     any other section's bytes), and
# (b) the CLIENT's crossmark OFT thunk becomes ORDINAL form with the
#     ordinal computed from the provider's own export tables (never
#     assumed). Patcher refuses the build on any mismatch it re-parses.
as --64 userprog/prog_pe_import_fwdprov.s -o userprog/prog_pe_import_fwdprov.o
ld -m i386pep --shared --enable-auto-import --image-base=0x1c0000000000 -o userprog/userprog_pe_import_fwdprov.dll userprog/prog_pe_import_fwdprov.o
ld -m i386pep --subsystem native -e _start --image-base=0x140000000000 -o userprog/userprog_pe_import_app.exe userprog/prog_pe_import_app.o userprog/userprog_pe_import_dll.dll userprog/userprog_pe_import_fwdprov.dll
python3 tools/patch_pe_forwarders.py userprog/userprog_pe_import_fwdprov.dll userprog/userprog_pe_import_dll.dll userprog/userprog_pe_import_app.exe

# The BOUND-IMPORT composition: GNU ld emits neither bound-import
# directories, pre-filled IAT thunks, nor forwarder REF entries
# naturally, so a third checked patcher composes them
# (tools/patch_pe_bound.py):
# (a) the good CLIENT gains a 3-entry bound-import directory composed
#     into its .idata in-block padding -- the provider's OWN .edata
#     TimeDateStamp read from the file (the HONOR entry, whose slots
#     are PRE-FILLED with the provider's freshly-resolved absolute
#     addresses), a stamp+1 STALE entry for the forwarder host (the
#     DISCARD path; its slots stay untouched), and an inert
#     unregistered 'nobody.dll' entry;
# (b) the BAD client (its own small .s; imports crossfn_fwd THROUGH
#     the forwarder host) carries a fresh-stamp descriptor (the host's
#     OWN .edata stamp) with ONE all-fresh forwarder REF naming the
#     primary provider (ref counts from the real
#     NumberOfModuleForwarderRefs field) and its single IAT slot holds
#     a deliberately WRONG value: the honor path is gated ON, so the
#     verify sees the chase target contradicting the slot and must
#     refuse with the typed BoundValueCorrupt;
# (c) the REFSTALE client is byte-for-byte the same composition except
#     the REF's stamp is provider stamp + 1 (a stamp NO file carries):
#     the gate flips OFF by the ref alone, the same wrong slot is
#     DISCARDED (StaleRefDiscarded) and resolved fresh through the
#     same forwarder chase. One stamp byte decides refuse-vs-discard.
#     Both carriers are embedded (include_bytes!) so the boot runs
#     both ref-aware rulings against real object-file bytes every
#     time. Patcher refuses the build on any re-parse mismatch.
as --64 userprog/prog_pe_bound_bad.s -o userprog/prog_pe_bound_bad.o
ld -m i386pep --subsystem native -e _start --image-base=0x200000000000 -o userprog/userprog_pe_bound_bad.exe userprog/prog_pe_bound_bad.o userprog/userprog_pe_import_fwdprov.dll
as --64 userprog/prog_pe_bound_refstale.s -o userprog/prog_pe_bound_refstale.o
ld -m i386pep --subsystem native -e _start --image-base=0x300000000000 -o userprog/userprog_pe_bound_refstale.exe userprog/prog_pe_bound_refstale.o userprog/userprog_pe_import_fwdprov.dll
as --64 userprog/prog_pe_bound_ref2bad.s -o userprog/prog_pe_bound_ref2bad.o
ld -m i386pep --subsystem native -e _start --image-base=0x500000000000 -o userprog/userprog_pe_bound_ref2bad.exe userprog/prog_pe_bound_ref2bad.o userprog/userprog_pe_import_fwdprov.dll
as --64 userprog/prog_pe_bound_ref2stale.s -o userprog/prog_pe_bound_ref2stale.o
ld -m i386pep --subsystem native -e _start --image-base=0x600000000000 -o userprog/userprog_pe_bound_ref2stale.exe userprog/prog_pe_bound_ref2stale.o userprog/userprog_pe_import_fwdprov.dll
python3 tools/patch_pe_bound.py userprog/userprog_pe_import_dll.dll userprog/userprog_pe_import_fwdprov.dll userprog/userprog_pe_import_app.exe userprog/userprog_pe_bound_bad.exe userprog/userprog_pe_bound_refstale.exe userprog/userprog_pe_bound_ref2bad.exe userprog/userprog_pe_bound_ref2stale.exe

echo "==> link userprog/kernel32.dll, userprog/nyrqis.dll and userprog/win32_console.exe (the Win32 API surface v0 carriers: a real PE32+ DLL whose twenty-two exports are ring-3 trap stubs, a SECOND provider DLL whose two exports are ordinary ring-3 code so the module table's rows are per-module and whose export table declares OrdinalBase 10 so the ordinal form of GetProcAddress is not an index guess, and a real PE32+ console client that imports the first)"
as --64 userprog/prog_win32_kernel32.s -o userprog/prog_win32_kernel32.o
ld -m i386pep --shared --enable-auto-import --image-base=0x190000000000 -o userprog/kernel32.dll userprog/prog_win32_kernel32.o
as --64 userprog/prog_win32_nyrqis.s -o userprog/prog_win32_nyrqis.o
ld -m i386pep --shared --enable-auto-import --image-base=0x190100000000 -o userprog/nyrqis.dll userprog/prog_win32_nyrqis.o userprog/nyrqis.def
# The RUNTIME provider: a fourth PE32+ image that the kernel never embeds.
# Its bytes go into the read-only volume (`win32_fs` include_bytes!s this
# file), so the only way it can ever become a module-table row is the ring-3
# client's own LoadLibraryA. ImageBase 0x190200000000, one gigabyte past the
# second provider, the same non-overlap rule the other two images follow.
as --64 userprog/prog_win32_nyrqis_dyn.s -o userprog/prog_win32_nyrqis_dyn.o
ld -m i386pep --shared --enable-auto-import --image-base=0x190200000000 -o userprog/nyrqis_dyn.dll userprog/prog_win32_nyrqis_dyn.o userprog/nyrqis_dyn.def
as --64 userprog/prog_win32_app.s -o userprog/prog_win32_app.o
ld -m i386pep --subsystem console -e _start --image-base=0x1A0000000000 -o userprog/win32_console.exe userprog/prog_win32_app.o userprog/kernel32.dll
# The IAT is written at load time, so `.idata` must DECLARE writable. ld 2.45
# stopped emitting that flag (2.42 did), and the loader's rule is to refuse an
# undeclared write rather than grant one -- so the artifact is corrected here,
# the same way the composed PE carriers restore flags their files mean.
python3 tools/patch_pe_idata.py userprog/win32_console.exe || exit 1
# The kernel pins these addresses (`experimental::win32`): the DLL's .text
# window, its .data call block, and the client's ImageBase/SizeOfImage. A
# linker change that moves one is a layout drift the BOOT must never be the
# first to notice -- refuse it here, where the reason is obvious.
_win32_text=$(objdump -h userprog/kernel32.dll | awk '$2==".text"{print $4" "$3}')
_win32_data=$(objdump -h userprog/kernel32.dll | awk '$2==".data"{print $4" "$3}')
_win32_nyr=$(objdump -h userprog/nyrqis.dll | awk '$2==".text"{print $4" "$3}')
_win32_nyr_ordbase=$(objdump -p userprog/nyrqis.dll | awk '/Export Address Table -- Ordinal Base/{print $NF}')
_win32_nyr_fwd=$(objdump -p userprog/nyrqis.dll | awk '/Forwarder RVA/{print $NF}' | sort | tr '\n' ' ')
_win32_dyn=$(objdump -h userprog/nyrqis_dyn.dll | awk '$2==".text"{print $4" "$3}')
_win32_appbase=$(objdump -p userprog/win32_console.exe | awk '/ImageBase/{print $2}')
_win32_appsize=$(objdump -p userprog/win32_console.exe | awk '/SizeOfImage/{print $2}')
# `.text` ends at the last export's `ret` padded to 16 bytes: the Linux GNU ld
# pads that tail less and MinGW's ld more (different amounts of trailing
# NOPs, no code difference), while every export's RVA -- the only thing the
# module table's RIP window is checked against -- is identical in both. The
# two values are therefore accepted BY NAME; a third one is drift. Tranche 11
# (GetProcessHeap, HeapAlloc, HeapFree) moved both by 0x50: same three stubs,
# same 32-byte tail difference. Tranche 12 (HeapSize, HeapReAlloc) moved them
# again by 0x60: two stubs appended last, so every earlier RVA is unchanged.
# GNU ld 2.42 on Linux pads the SAME tranche-12 code by a further 0x18
# (0x328): the last export is still RVA 0x12d4, inside the kernel's 0x310
# window, and every EAT entry is byte-identical -- only the trailing NOPs
# differ. The CI runner's binutils pads the same code to 0x308 instead: RVA
# 0x1000 and every EAT entry are still identical, and 0x308 is still inside
# the 0x310 window. Each value below is a NAMED layout, not a range; a new
# one is drift and must arrive with the same evidence.
if [[ "$_win32_text" != "0000190000001000 00000310" && \
      "$_win32_text" != "0000190000001000 000002f0" && \
      "$_win32_text" != "0000190000001000 00000328" && \
      "$_win32_text" != "0000190000001000 00000308" ]]; then
    echo "FAIL: kernel32.dll .text drifted ($_win32_text); update experimental::win32's TEXT_RVA/TEXT_SIZE pins" >&2; exit 1
fi
if [[ "$_win32_data" != "0000190000002000 00000040" ]]; then
    echo "FAIL: kernel32.dll .data drifted ($_win32_data); update experimental::win32's BLOCK_RVA pin" >&2; exit 1
fi
# The runtime provider's window: `LoadLibraryA` maps this image at its own
# ImageBase, and the boot parses its export table out of the mapped bytes --
# so a linker change that moved `.text` (or the export it names) is caught
# here, where the reason is obvious, rather than as a boot-time ProcNotFound.
# The CI runner's toolchain emits the same single-export stub with an
# 8-byte `.text` (it adds no tail padding at all). The export RVA, the
# DYNAMIC_IMAGE_BASE and every `.data` address are unchanged, so this is the
# same named minimal layout.
if [[ "$_win32_dyn" != "0000190200001000 00000028" && \
      "$_win32_dyn" != "0000190200001000 00000010" && \
      "$_win32_dyn" != "0000190200001000 00000008" ]]; then
    echo "FAIL: nyrqis_dyn.dll .text drifted ($_win32_dyn); update experimental::win32_demo's DYNAMIC_IMAGE_BASE and expected dynamic export pins" >&2; exit 1
fi
# The second provider's window: its two exports must stay inside it, and its
# ImageBase is pinned by `experimental::win32::SECOND_IMAGE_BASE`.
# Two linker layouts, named rather than bracketed: Linux GNU ld pads each
# provider's `.text` tail and MinGW ld does not (0x28/0x30 vs 0x10 for the same
# instructions), and MinGW ld gives the client's `.idata` its own page
# (SizeOfImage 0x5000 vs 0x4000). No export RVA or `.data` address moves, so
# the kernel's EAT/RIP pins see the same answers from either layout.
if [[ "$_win32_nyr" != "0000190100001000 00000030" && \
      "$_win32_nyr" != "0000190100001000 00000010" ]]; then
    echo "FAIL: nyrqis.dll .text drifted ($_win32_nyr); update experimental::win32's SECOND_IMAGE_BASE and win32_demo's export pins" >&2; exit 1
fi
# The declared ordinal base is a pin too: the boot's ordinal proof is only
# discriminating while this provider's exports are ordinals 10/11 rather than
# the linker default 1/2, so a DEF file this ld stopped honoring fails HERE.
if [[ "$_win32_nyr_ordbase" != "10" ]]; then
    echo "FAIL: nyrqis.dll export OrdinalBase drifted ($_win32_nyr_ordbase); update userprog/nyrqis.def and experimental::win32_demo's EXPECTED_NYRQIS_ORDINAL_BASE" >&2; exit 1
fi
# The forwarder strings are pins too: the module table's chase proof is only
# about a REAL forwarded export while ld writes these strings into the EAT.
# The third one names a module that is a volume file, so it is also the pin
# that the runtime-load proof's target is an export of a file this build built.
if [[ "$_win32_nyr_fwd" != "kernel32.dll.GetTickCount kernel32.dll.NoSuchExport nyrqis_dyn.dll.NyrqisDynValue " ]]; then
    echo "FAIL: nyrqis.dll's forwarded exports drifted ($_win32_nyr_fwd); update userprog/nyrqis.def and experimental::win32_demo's EXPECTED_NYRQIS_FORWARDERS" >&2; exit 1
fi
if [[ "$_win32_appbase" != "00001a0000000000" ]] || \
   [[ "$_win32_appsize" != "00006000" && "$_win32_appsize" != "00005000" ]]; then
    echo "FAIL: win32_console.exe layout drifted (base $_win32_appbase, image $_win32_appsize); update experimental::win32_demo's pins" >&2; exit 1
fi

echo "==> link userprog pe-delay CARRIERS (ten no-import, toolchain-raw PE32+ clients; the DELAY-LOAD increment probes their composed IMAGE_DELAYLOAD_DESCRIPTOR surfaces: eager-resolve, MissingDelayDllImport refusal, dwTimeStamp!=0 refusal, the STRUCTURAL refusals -- unknown grAttrs, broken INT==IAT, pre-VC7 VA form fields below the base, and a REAL VA-form descriptor loaded away from its preferred base -- and the CAP-BOUNDARY pair: a 17-descriptor table and a 65-thunk array the walk must refuse, plus the LEGAL maxima at once (exactly 16 descriptors whose first carries exactly 64 thunks), which it must ACCEPT, so 'exclusive cap' is a fact and not an assertion)"
as --64 userprog/prog_pe_delay.s -o userprog/prog_pe_delay.o
ld -m i386pep --subsystem native -e _start --image-base=0x700000000000 -o userprog/userprog_pe_delay_good.exe userprog/prog_pe_delay.o
ld -m i386pep --subsystem native -e _start --image-base=0x410000000000 -o userprog/userprog_pe_delay_bad.exe userprog/prog_pe_delay.o
ld -m i386pep --subsystem native -e _start --image-base=0x420000000000 -o userprog/userprog_pe_delay_mut.exe userprog/prog_pe_delay.o
# The three STRUCTURAL-refusal carriers: same machinery, one composed
# property broken each (unknown grAttrs bit, broken INT==IAT pre-state,
# pre-VC7 VA form), so every MalformedDelayImport reason the walk can
# report has a composed surface the boot refuses for real.
ld -m i386pep --subsystem native -e _start --image-base=0x430000000000 -o userprog/userprog_pe_delay_attrs.exe userprog/prog_pe_delay.o
ld -m i386pep --subsystem native -e _start --image-base=0x440000000000 -o userprog/userprog_pe_delay_mis.exe userprog/prog_pe_delay.o
ld -m i386pep --subsystem native -e _start --image-base=0x450000000000 -o userprog/userprog_pe_delay_va.exe userprog/prog_pe_delay.o
# The VA-FORM carrier must be linked LOW: the pre-VC7 descriptor's fields
# are 32-bit ABSOLUTE VAs, so its preferred base has to fit in one --
# 0x40_0000, the classic PE base. It is never loaded there (that is PML4
# index 0, the shared identity subtree); the demo loads it at a bias,
# which is exactly the case the descriptor's staleness ruling covers.
ld -m i386pep --subsystem native -e _start --image-base=0x400000 -o userprog/userprog_pe_delay_vabias.exe userprog/prog_pe_delay.o
# The CAP-BOUNDARY carriers: the descriptor-array (16) and thunk-array
# (64) caps are EXCLUSIVE -- the terminator is read before the cap, so
# the legal maxima must be accepted and only a real 17th descriptor /
# 65th entry refused. delaymany/delaythunks prove the refusal side;
# delayfull (16 descriptors, the first with 64 thunks) proves the legal
# side, which a refusal alone cannot distinguish from a cap checked
# before the terminator.
ld -m i386pep --subsystem native -e _start --image-base=0x470000000000 -o userprog/userprog_pe_delay_many.exe userprog/prog_pe_delay.o
ld -m i386pep --subsystem native -e _start --image-base=0x480000000000 -o userprog/userprog_pe_delay_thunks.exe userprog/prog_pe_delay.o
ld -m i386pep --subsystem native -e _start --image-base=0x490000000000 -o userprog/userprog_pe_delay_full.exe userprog/prog_pe_delay.o
python3 tools/patch_pe_delay.py userprog/userprog_pe_import_dll.dll userprog/userprog_pe_delay_good.exe userprog/userprog_pe_delay_bad.exe userprog/userprog_pe_delay_mut.exe userprog/userprog_pe_delay_attrs.exe userprog/userprog_pe_delay_mis.exe userprog/userprog_pe_delay_va.exe userprog/userprog_pe_delay_vabias.exe userprog/userprog_pe_delay_many.exe userprog/userprog_pe_delay_thunks.exe userprog/userprog_pe_delay_full.exe

echo "==> link userprog pe-EXCEPTION CARRIERS (three no-import, toolchain-raw PE32+ clients of ONE assembled program; the EXCEPTION-TABLE increment probes their composed IMAGE_DIRECTORY_ENTRY_EXCEPTION surfaces -- .pdata runtime-function tables laid into .idata's in-block padding: the good carrier's two-entry sorted table must pass the walked facts and its client run in ring 3, while the MIS carrier's genuinely OVERLAPPING second entry and the VER carrier's UNWIND_INFO version nibble of 3 must each refuse the load with the typed MalformedExceptionTable)"
as --64 userprog/prog_pe_pdata.s -o userprog/prog_pe_pdata.o
# ImageBase 0x550000000000 (private PML4 index 0xAA, canonical): the
# shared PML4[0] identity subtree already carries pages in the low
# region's range and a PE mapped there would PageAlreadyMap -- the same
# boot-caught lesson the pe-import pair recorded in its link-line
# comment above, applied before the first boot this time.
ld -m i386pep --subsystem native -e _start --image-base=0x550000000000 -o userprog/userprog_pe_pdata_good.exe userprog/prog_pe_pdata.o
ld -m i386pep --subsystem native -e _start --image-base=0x560000000000 -o userprog/userprog_pe_pdata_mis.exe userprog/prog_pe_pdata.o
ld -m i386pep --subsystem native -e _start --image-base=0x570000000000 -o userprog/userprog_pe_pdata_ver.exe userprog/prog_pe_pdata.o
python3 tools/patch_pe_pdata.py userprog/userprog_pe_pdata_good.exe userprog/userprog_pe_pdata_mis.exe userprog/userprog_pe_pdata_ver.exe

echo "==> link userprog pe-RESOURCE CARRIERS (four no-import, toolchain-raw PE32+ clients of ONE assembled program; the RESOURCE-DIRECTORY increment probes their composed IMAGE_DIRECTORY_ENTRY_RESOURCE surfaces -- the resource tree laid into .idata's in-block padding with dir[2] pointed at it: the good carrier's one-named/one-subdirectory/one-ID/one-leaf tree must pass the walked facts and its client run in ring 3, while the RBAD carrier's leaf Size running past the image footprint, the RNAME carrier's empty length-0 name string, and the RMANY carrier's 17-ID over-cap array must each refuse the load with the typed MalformedResourceDirectory)"
as --64 userprog/prog_pe_res.s -o userprog/prog_pe_res.o
# ImageBases 0x5800..0x5B00 (private PML4 indexes 0xB0/0xB2/0xB4/0xB6,
# canonical): the pdata family's lesson (0x54/0x56 etc. stay private,
# below 2^47, and never the shared index-0 subtree).
ld -m i386pep --subsystem native -e _start --image-base=0x580000000000 -o userprog/userprog_pe_res_good.exe userprog/prog_pe_res.o
ld -m i386pep --subsystem native -e _start --image-base=0x590000000000 -o userprog/userprog_pe_res_bad.exe userprog/prog_pe_res.o
ld -m i386pep --subsystem native -e _start --image-base=0x5a0000000000 -o userprog/userprog_pe_res_rname.exe userprog/prog_pe_res.o
ld -m i386pep --subsystem native -e _start --image-base=0x5b0000000000 -o userprog/userprog_pe_res_rmany.exe userprog/prog_pe_res.o
python3 tools/patch_pe_res.py userprog/userprog_pe_res_good.exe userprog/userprog_pe_res_bad.exe userprog/userprog_pe_res_rname.exe userprog/userprog_pe_res_rmany.exe

echo "==> readelf LAYOUT GATE: every embedded userprog artifact is fact-checked (SONAMEs, version tables, NEEDED chains, PLT/JUMP_SLOT, WEAK dynsym, PE edata/idata) BEFORE kernel code ever sees them"
./tools/verify_prog_layout.sh

echo "==> svc84 ledger GATE: the surface's call numbers stay out of the release's ledger (0..28), and the ring-3 proof exercises every served call -- the surface's first version numbered itself 0..4 and colliding there would have ANSWERED a release-typed program's yield instead of refusing it"
python3 tools/check_svc84_ledger.py || exit 1

echo "==> assembling boot/boot.s"
# boot.s's static page tables are sized from the identity window, whose ONE
# definition is src/identity_window.rs (the same file the kernel and the UEFI
# stub compile). The assembler cannot read a Rust constant, so read it here
# and pass it as --defsym; boot.s `.error`s if the symbol is missing, so a
# reformat of the constant fails this build instead of silently assembling a
# window nothing else agrees with.
IDENTITY_WINDOW_BYTES="$(
    sed -n 's/^pub const IDENTITY_WINDOW_BYTES: u64 = \(0x[0-9A-Fa-f_]*\);$/\1/p' \
        src/identity_window.rs | tr -d '_'
)"
if [[ -z "$IDENTITY_WINDOW_BYTES" ]]; then
    echo "FAIL: could not read IDENTITY_WINDOW_BYTES from src/identity_window.rs" >&2
    exit 1
fi
as --64 --defsym IDENTITY_WINDOW_BYTES="$IDENTITY_WINDOW_BYTES" boot/boot.s \
    -o target/boot.o --gdwarf-2 2>/dev/null || {
    as --64 --defsym IDENTITY_WINDOW_BYTES="$IDENTITY_WINDOW_BYTES" boot/boot.s -o target/boot.o
}

echo "==> building nykernel staticlib (${PROFILE})"
# -Zjson-target-spec is required by newer toolchains (>=1.8x) to accept
# the custom `x86_64-nyrqis-kernel.json` target specified in
# .cargo/config.toml; older rustc (the apt 1.75 documented in
# IMPLEMENTATION_STATUS.md) accepted a bare .json target without it.
# Harmless/no-op on those older toolchains under RUSTC_BOOTSTRAP=1.
RUSTC_BOOTSTRAP=1 cargo build -Zjson-target-spec "${CARGO_FLAGS[@]}" "${FEATURES[@]}"

# ---- the shadowing gate ------------------------------------------------
# Runs on every build, before the link, because the bug it exists for was a
# REPORTING bug: two locals named `info` (and two named `info_ok`) in the
# 0x84 verdict made the block-device geometry leg print the PLATFORM_INFO
# record under the BLOCK-INFO label and made the verdict chain read the
# platform flag where the block leg's result belonged -- a failing claim
# that could never fail. Clippy's shadow lints are `restriction` lints, so
# they are OFF by default and clippy's silence never meant anything; this
# step turns them on and fails the build on any shadowing the reviewed
# baseline does not already account for (tools/shadow_baseline.txt).
#
# `tools/shadow_check.sh` exits 0 with a SKIPPED message when clippy is not
# installed, so a rustc-only host still builds; SKIP_SHADOW_CHECK=1 skips it
# deliberately (a tight edit/run loop, or a machine where clippy is slow).
if [[ "${SKIP_SHADOW_CHECK:-0}" == "1" ]]; then
    echo "==> shadowing check skipped (SKIP_SHADOW_CHECK=1)"
else
    echo "==> shadowing check (clippy shadow_unrelated/shadow_same vs tools/shadow_baseline.txt)"
    ./tools/shadow_check.sh
fi
# ---- the abort/truncation ratchet ---------------------------------------
# The same mechanism, for the lints whose failure mode is an abort or a wrong
# table row rather than a comment: unwrap_used, expect_used, indexing_slicing.
# A panic in this kernel is an abort, and in a proof gate that reads as a hang
# rather than as the wrong answer it is. tools/lint_ratchet.py explains why
# as_conversions and arithmetic_side_effects are deliberately NOT ratcheted
# yet (they need a conversion pass first, not a 2000-line baseline).
if [[ "${SKIP_LINT_RATCHET:-}" == "1" ]]; then
    echo "==> abort/truncation ratchet skipped (SKIP_LINT_RATCHET=1)"
else
    echo "==> abort/truncation ratchet (clippy unwrap/expect/indexing vs tools/lint_baseline.txt)"
    ./tools/lint_ratchet.py
fi

LIBDIR="target/x86_64-nyrqis-kernel/${PROFILE}"

echo "==> linking kernel.elf"
ld -n --gc-sections -T linker.ld -o target/kernel.elf target/boot.o \
    "${LIBDIR}/libnykernel.a"

# Optional debug-info strip. THIS MUST HAPPEN BEFORE THE CARRIER AND THE
# DIGEST ARE COMPUTED: the stub verifies both the embedded image and the
# carrier's signed digest, so stripping afterwards would leave an image
# whose two pins describe different bytes. `--strip-debug` keeps the symbol
# table -- the UEFI stub resolves `uefi_entry` by name -- and drops only the
# DWARF, which is most of the file. `make_live_iso.sh` sets this so the
# committed discs do not carry ~5 MiB of symbols each.
if [[ "${NYKERNEL_STRIP_DEBUG:-0}" == "1" ]]; then
    before="$(stat -c %s target/kernel.elf)"
    strip --strip-debug target/kernel.elf
    echo "==> stripped debug info: $((before / 1024)) KiB -> $(( $(stat -c %s target/kernel.elf) / 1024 )) KiB (NYKERNEL_STRIP_DEBUG=1)"
fi

echo "==> done: target/kernel.elf"
# Stage-2 integrity pin (the ADR-0014 chain's first landed link): record
# the kernel image's SHA-256 as exactly 64 lowercase hex characters so
# the stub can include_bytes! it and hash the embedded image against it
# at every boot, refusing a corrupted or mismatched payload by name.
# tr strips cut's trailing newline: the stub include_bytes!s this as
# a fixed [u8; 64] and must not get 65 bytes.
sha256sum target/kernel.elf | cut -d' ' -f1 | tr -d '\n' > uefi/src/kernel.sha256
echo "==> recorded uefi/src/kernel.sha256 (the stub's Stage-2 expected digest)"
# ADR-0014's AUTHENTICATED half (the integrity pin's follow-up link):
# sign the kernel image just linked into the detached PKCS#7 carrier
# the stub walks at every boot. tools/make_carrier.sh generates the
# dev signer key + self-signed anchor on first use, writes BOTH
# include_bytes!-ed DER inputs (uefi/src/carrier.der +
# uefi/src/trusted-root.der, gitignored and regenerated every build
# like kernel.sha256 above), and self-verifies its own output before
# returning -- a broken signing chain fails the BUILD, never the boot.
./tools/make_carrier.sh target/kernel.elf uefi/src/carrier.der uefi/src/trusted-root.der
echo "==> signed uefi/src/carrier.der + wrote uefi/src/trusted-root.der + the seven negative carriers + the three dbx negative blobs (the stub's ADR-0014 chain: one-hop root->leaf carrier)"
# ADR-0029's UPDATE side, delivered where a real firmware verifies it: a
# KeK-signed EFI_VARIABLE_AUTHENTICATION_2 package the stub writes to dbx
# at boot, so firmware ACCEPTANCE at SetVariable time is covered and not
# only the host-side binding (tools/dbx_update_gate.sh). Its twin is
# signed by a NON-KeK key over the same list, so a difference in their
# verdicts is attributable to the signer alone. The payload revokes the
# negative-only stray certificate's To-Be-Signed hash -- an entry that
# covers nothing this chain trusts, so the write is safe on a live boot.
python3 tools/patch_carrier_negatives.py make-dbx-hashlist \
    uefi/tools/trust/carrier-neg-stray-cert.der 2020 uefi/src/dbx-update-payload.der
# Stamped 2027-01-01: edk2 accepts a time-based write only when its
# stamp is not older than the stored variable's, and the enforcing
# stores carry a dummy dbx entry (virt-fw-vars) whose own stamp the
# firmware compares against. Deterministic, and newer than any dev
# store's, so the verdict never depends on the build clock.
./tools/make_dbx_update_package.sh uefi/src/dbx-update-payload.der \
    uefi/tools/trust/carrier-dev-cert.pem uefi/tools/trust/carrier-dev-key.pem \
    2027 uefi/src/dbx-update-kek.der
echo "==> embedded a KeK-signed dbx update package (uefi/src/dbx-update-kek.der)"
./tools/make_dbx_update_package.sh uefi/src/dbx-update-payload.der \
    uefi/tools/trust/carrier-neg-stray-cert.pem uefi/tools/trust/carrier-neg-stray-key.pem \
    2027 uefi/src/dbx-update-stranger.der
echo "==> embedded the NON-KeK-signed twin (uefi/src/dbx-update-stranger.der) -- the refusal control"
# The carrier set's gate, host-side: the stub's OWN walk code proves
# the good carrier verifying over the real kernel image AND all seven
# negatives refusing for their named reasons, then the dbx revocation
# walk refusing all three generated blobs and skipping an
# unknown-type entry -- before the stub ever compiles. run after
# make_carrier.sh so a dead refusal path fails the BUILD, not a boot.
./tools/verify_carrier.sh target/kernel.elf
file target/kernel.elf
