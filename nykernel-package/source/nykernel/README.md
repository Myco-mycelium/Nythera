# Nyrqis Kernel

![Nyrqis kernel logo](assets/nyrqis-logo.jpeg)

The lychee mark above is the official kernel logo and the boot-screen mark.
`tools/make_logo_asset.py` turns it into `assets/boot-logo.rgba`.

A real, boot-verified x86_64 kernel for the Nyrqis platform (hybrid
microkernel per ADR-0006), built in phases against the repo's own
governance rules (NPC-001 §3.1/§6 -- see `engineering/RFC-0001-nykernel-bringup-plan.md`
at the repo root). This file is the entry point; it tells you what
this actually is and how to try it. For the full evidence -- every
boot transcript, every bug found and fixed, every negative control --
see `IMPLEMENTATION_STATUS.md` (this directory) and `PHASES.md` (repo
root).

## What this is, in one paragraph

A Multiboot2-bootable x86_64 kernel, written in Rust (`no_std`) plus a
small hand-written assembly boot stub, that boots to a running,
interrupt-driven, memory-managed state (Phases 1-2, grounded in the
already-`Accepted` NPS-001/NPS-017), then demonstrates -- as explicitly
labeled, pre-normative proofs of concept, not NPS-002/NPS-003
conformance -- cooperative multitasking, timer-driven (preemptive)
ring-3 task switching, inter-task IPC, real ring-3
(user-mode) execution with genuine ELF loading (both fixed-address and
position-independent), per-process address-space isolation integrated
into the scheduler, and real memory reclamation. On top of those
prerequisites, it also now loads and executes a real, genuine Windows
PE32+ executable's own code in ring 3 -- the first actual Phase 5
capability, not just another prerequisite -- and parses and validates
a real, checksum-correct Android DEX file's container format, the
first actual Phase 6 capability. It also now runs a real Windows
console program against a real `kernel32.dll` whose twenty-two exports --
`GetStdHandle`, `WriteFile`, `GetTickCount`, `ExitProcess`,
`CreateFileA`, `ReadFile`, `CloseHandle`, `GetLastError`, `SetLastError`,
`GetCommandLineA`, `GetModuleHandleA`, `GetProcAddress`, `LoadLibraryA`,
`GetModuleFileNameA`, `GetProcessHeap`, `HeapAlloc`, `HeapFree`, `HeapSize`,
`HeapReAlloc`, `FreeLibrary` -- the kernel performs itself
in ring 0, the file calls against a small read-only in-memory volume and
a client-writable heap region:
twenty functions out of the tens of thousands kernel32 exposes, and not
Windows compatibility (no NT system-call layer under them, no
directories or writes, and `ExitProcess` records its code and
returns), but the first actual Win32 API surface. A second provider
DLL (`nyrqis.dll`, which the client never imports from) registers as its
own row of loader state, so a name now resolves only in the module that
exports it -- proving the module table's rows are per-module rather than
one list consulted for any handle. `GetProcAddress` also serves Windows'
ordinal form: the number is resolved through the provider's own declared
`OrdinalBase` (the second provider declares 10, so its exports are ordinals
10 and 11), never treated as a bare EAT index. The same table now CHASES a
forwarded export: `nyrqis.dll`'s `NyrqisTick` slot holds the string
`kernel32.dll.GetTickCount`, so the call answers kernel32's real
`GetTickCount` (which the client then calls), while a forwarder to an export
the target module lacks answers `ERROR_PROC_NOT_FOUND`. The table now GROWS AT
RUNTIME: `LoadLibraryA` reads a real PE32+ DLL (`nyrqis_dyn.dll`, a file on
the volume, never embedded in the kernel), maps it at its own `ImageBase`,
adds a row, and the same forwarder question that failed before the load now
answers that module's own export -- which the client calls (42) -- while
`FreeLibrary` drops the row and the question fails again. Loading one file
twice answers the same handle and bumps a reference count; the table's fourth
row is the runtime one, and a fifth registration is `ERROR_OUTOFMEMORY`. Every
claim below is backed by an
actual QEMU boot transcript, not a design document.

## Try it

On a fresh Debian/Ubuntu host, `../../setup.sh` (run from this
directory) installs every dependency -- the `apt` packages, plus
`rustup` and the `rust-src` component -- and then runs both commands
below. It is idempotent and takes `SUDO_PASSWORD` for non-interactive
`sudo`.

```bash
./build.sh                    # build the kernel + all test userprograms
./tools/qemu_boot_test.sh     # automated boot test, real pass/fail exit code

# or, to watch it boot interactively:
./build.sh
mkdir -p target/isofiles/boot/grub && cp target/kernel.elf target/isofiles/boot/
cat > target/isofiles/boot/grub/grub.cfg <<'EOF'
set timeout=0
menuentry "Nyrqis Kernel" { multiboot2 /boot/kernel.elf; boot }
EOF
grub-mkrescue -o target/nyrqis.iso target/isofiles
qemu-system-x86_64 -cdrom target/nyrqis.iso -serial stdio -display none
```

Requires: `rustc`/`cargo` (current stable -- see "Toolchain notes" in
`IMPLEMENTATION_STATUS.md`), the `rust-src` component (`rustup component
add rust-src`), GNU `as`/`ld`, a `rust-lld` (it ships inside the rustup
toolchain; `build.sh` locates it automatically), `grub-mkrescue`/`xorriso`,
and `qemu-system-x86_64`. On Ubuntu the last three are `apt` packages;
`build.sh` and `tools/qemu_boot_test.sh` are self-contained otherwise.

Without root, `./tools/install_boot_tools.sh` installs QEMU, GRUB, xorriso
and mtools into a user-space root (proot + an Ubuntu base rootfs) and puts
shims on `PATH`, so the boot gates run unchanged.

From Windows (Git Bash or MSYS2), every entry point that builds or boots
sources `tools/boot_env.sh`: a three-line file whose Windows branch sources
`tools/win_toolchain.sh` and whose Linux path does nothing.
`tools/check_toolchain_sourcing.sh` fails any script that boots QEMU without
that line. `tools/win_toolchain.sh` exposes a private userspace toolchain
under `~/.cache/nyrqis-win-tools` (no admin
rights): MSYS2 with `mingw-w64-ucrt-x86_64-{binutils,gcc,qemu,mtools}` plus
`xorriso`, the ELF cross binutils, GRUB's Windows build, and the OVMF blobs
copied to `uefi/tools/OVMF_{CODE,VARS}_4M.fd`. That script's header lists the
exact layout, and it explains the three Windows-specific shapes the gates
learned: two GNU ld emulations behind `as`/`ld` dispatchers, `pe_stamp`
writing `SOURCE_DATE_EPOCH` over both PE timestamp copies because MinGW's
linker ignores it, the `rust-lld.exe` spelling, and the one argument MSYS
does not translate: a path behind qemu's `file:` prefix. `-serial
"file:/tmp/x.log"` reaches the native qemu as `C:\tmp\x.log`, so the
transcript lands outside the tree (or qemu refuses to start), and the gates
therefore pass repo-relative disc and serial paths; an absolute temp path
would need `cygpath -m` at the call site.

That cache is created by `./tools/setup_win_toolchain.sh`, one command on an
empty tree: it downloads the pinned MSYS2 base, GRUB and OVMF archives, runs
`pacman` for the hosted packages, and verifies every resulting version against
the numbers the gates expect. `--plan` prints the steps and URLs without
fetching anything; `--verify` re-checks an existing cache and exits non-zero
if any piece is missing. It is the first thing to run on a new Windows box,
before `build.sh`.

Host-side build scripts link through the `x86_64-pc-windows-gnu` port of the
same pinned rustc, since the MSVC port needs Visual Studio's `link.exe` and
the Windows SDK, which a plain Windows box does not have.

`./tools/gate_env.sh` checks what the gates assume -- a path short enough for
a 108-byte unix socket (proot's monitor-socket trap), the QEMU/GRUB pair, the
`/tmp/nybin` shims, clippy, and whether `/usr/bin/time` exists (on this image
it does not) -- and names the broken assumption instead of leaving a 127 or a
hang. All three boot gates run it first (`--quiet`), so a missing requirement
fails at the top with a sentence rather than in the middle with a 127. A
missing `grub-mkrescue` is the one case it reports instead of failing: the
disc and test-image gates fall back to `grub-mkimage` + `xorriso`, so the
environment stays READY; only when `xorriso` is also missing does a
`blocked gates` line name the gates that cannot build their own test ISO.

`build.sh` runs two style gates on every build, so all four boot gates inherit
them. Both skip cleanly when clippy is absent (install it with `rustup
component add clippy`; `rust-toolchain.toml` lists it), and
`SHADOW_CHECK_REQUIRED=1` turns that skip into a failure -- which is what CI
sets, so a runner without clippy fails there rather than passing with the
check never having run.

* `./tools/shadow_check.sh` turns on clippy's `shadow_unrelated` /
  `shadow_same` lints (off by default, so clippy's silence never meant
  anything) and fails the build on any shadowing beyond
  `tools/shadow_baseline.txt` -- the bug class that once let a failing
  block-device claim print another leg's record and still say `matches`. The
  baseline is now EMPTY: all ten recorded sites were renamed rather than
  excused. `--update` refuses to baseline more than `SHADOW_GROW_MAX` (2) new
  sites unless `--allow-grow` is passed, so "just re-baseline it" cannot
  erase the allowance in one command.
* `./tools/lint_ratchet.py` applies the same ratchet to the lints whose
  failure mode is an abort or a wrong table row: `unwrap_used`,
  `expect_used`, `indexing_slicing`, scoped to `src/` minus `src/porting/`
  and `src/experimental/`, baselined in `tools/lint_baseline.txt`.
  `as_conversions` and `arithmetic_side_effects` are deliberately NOT
  ratcheted yet (842 and 404 sites in scope: they need a conversion pass
  first, not a baseline nobody can review). `SKIP_LINT_RATCHET=1` opts out.

The verdict function writes the words `matches`/`MISMATCH` in exactly one
place (`verdict_word!` in `src/service84.rs`) and folds every printed leg
into the running verdict through `claim!`, so a leg cannot be printed without
being counted. That is not cosmetic: before this, eight printed legs
(`cap_ok`, `ipc_ok`, `shm_ok`, `reply_ok`, `input_poll_ok`, `two_ok`,
`map_ok`, `peer_ok`) were missing from the hand-written `ok` chain and
`stored_ok` was counted twice -- the block-info bug's shape, one layer up.

`./tools/gate_selfcheck.sh` is the meta-gate: it takes a real transcript
(`target/svc84-proof-last.log`, saved by every passing proof run), deletes one
piece of evidence at a time -- the CPL 3 claim, a leg's `matches`, the
kernel's `-- OK` -- and requires the proof gate to reject each mutation for
the right reason, while the unmutated transcript still passes. The proof gate
also COUNTS the distinct legs in the verdict (26) so a leg that stops running
cannot leave a smaller, quieter green.

`./tools/live_iso_selfcheck.sh` is the same idea for the live discs, on the
real artefacts instead of a transcript: it gives the UEFI disc an unloadable
`BOOTX64.EFI` (same El Torito layout, its own digest re-recorded, so the
integrity check has nothing to complain about), requires `check_live_iso.sh
--boot --uefi-boot` to exit non-zero and mint a receipt that reads
`verdict: FAIL` with no booted kernel for that leg -- not the PASS already on
disk -- then restores both discs from a backup and re-earns the PASS, leaving
`dist/` unmodified. It refuses to start without a PASS receipt covering the
discs, since a red gate proves nothing when there was no claim a failed boot
could have inherited.

`./tools/run_gate.sh <gate>` wraps any gate: it keeps the transcript in
`target/receipts/`, writes a JSON receipt (verdict, OK/PASS/FAIL line counts,
leg count, pinned hashes) and compares it with a reference, so a verdict that
shrank is reported as drift instead of scrolling past. The reference is the
previous run here if there is one, otherwise the committed known-good receipt
in `tools/receipts_known_good/` -- which is why a fresh clone can diff its
first run. With neither it prints `drift comparison SKIPPED` and the command
that fixes that, rather than a reassuring nothing. `--record` promotes a
passing run's receipt to the committed reference (refreshed deliberately, in a
reviewable diff; growth in the counts is never drift, only shrinkage is). CI
runs the BIOS and device gates through it, requires the receipt to say PASS
when the gate does, and uploads `target/receipts/` as an artifact.
The proof gate can also replay a saved transcript with no QEMU
(`./tools/svc84_proof_test.sh --replay <log>`), which is what makes the
meta-gate possible and what makes a verdict re-checkable in a second.

### What these gates cannot see

A green board is not a proof of everything, and the gaps are worth naming:

| Gate | Blind spot | Why it is not covered yet |
|---|---|---|
| shadow check | field/type-name reuse, and `src/porting/` by scope | those are not locals; the lint is about locals |
| abort ratchet | `as` truncation and arithmetic wrap | 1246 sites in scope: needs a conversion pass before a baseline can mean anything |
| proof gate | a per-row REFUSAL matrix beyond the twenty-five cells probed: 43 rows are served, and a row that validates before acting is only proven to refuse the arguments `tools/svc84_refusals.md` names (forged handle, handle above `u32::MAX`, zero or oversized length, misaligned non-user pointer, read-only destination, absent state). The matrix (`REFUSAL_MATRIX` in `src/service84.rs`, probes at `BUF+12288`, destinations on the deliberately non-writable `PROOF_RO` page) pins each probed cell's errno and each cell's NO-EFFECT witness (the canary the refused call would have written, the caller's live capability still answering `0x4c`, the boot-adopted region's live window still reading its `WITNESS!` marker through a fresh `0x4c`, LBA 16 byte-identical to a pre-probe baseline), and the gate pins one fold over every answer followed by every witness; rows that mutate before they validate need a probe in their own process | the remaining rows are a `RefusalRow` plus ~10 instructions each (`tools/svc84_refusals.md` has the steps); the known blockers are rows whose refusal can only be reached after they already allocate or queue (`0x4f` is a cell, not a blocker: it settles its length before it maps) |
| proof gate | timing and interrupt interaction during the proof | the gate asserts values, not schedules |
| boot gates | anything the kernel prints but does not assert | the gate's patterns are the contract |
| device gate | layout correctness beyond the measured landmarks | screendumps are checked at named coordinates |

## What's proven, at a glance

| Capability | Where | Status |
|---|---|---|
| Multiboot2 boot, long mode, GDT/IDT, exception handling | `boot/boot.s`, `src/gdt.rs`, `src/idt.rs` | ✅ NPS-001-grounded |
| Physical frame allocation + dynamic paging + kernel heap | `src/memory/` | ✅ NPS-001-grounded |
| PIC remap + real hardware timer interrupts | `src/pic.rs` | ✅ NPS-001-grounded |
| RTC periodic interrupt (IRQ8, slave-PIC cascade) | `src/rtc.rs` | ✅ NPS-001-grounded |
| PS/2 keyboard interrupt (IRQ1, input-free injection test) | `src/keyboard.rs` | ✅ NPS-001-grounded |
| ATA/ATAPI IDE interrupts (IRQ14/15, conditional on a device) | `src/ata.rs` | ✅ NPS-001-grounded |
| NX (no-execute) enforcement, W^X | `src/memory/paging.rs`, `src/experimental/elf.rs` | ✅ verified with a positive control |
| Cooperative kernel-mode task scheduling | `src/experimental/scheduler.rs` | 🔶 pre-normative (NPS-002 Draft) |
| Inter-task IPC (mailboxes) | `src/experimental/ipc.rs` | 🔶 pre-normative (NPS-003 Draft) |
| Ring-3 (user-mode) execution | `src/experimental/usermode.rs` | 🔶 pre-normative |
| Minimal ELF64 loader (`ET_EXEC`) | `src/experimental/elf.rs` | 🔶 pre-normative |
| Position-independent (`ET_DYN`) loading + relocations | `src/experimental/elf.rs`, `pie_demo.rs` | 🔶 pre-normative |
| Per-process address-space isolation | `src/experimental/address_space.rs`, `isolation_demo.rs` | 🔶 pre-normative |
| Address-space switching integrated into the scheduler | `src/experimental/isolated_tasks.rs` | 🔶 pre-normative |
| Real ring-3 task scheduling, 3 tasks (full-GPR trap handler) | `src/experimental/ring3_scheduler.rs` | 🔶 pre-normative |
| Timer-driven (preemptive) ring-3 switching of non-yielding tasks | `src/experimental/ring3_scheduler.rs`, `userprog/prog_spin.s` | 🔶 pre-normative (NPS-002 Draft) |
| Both hash mechanisms: DT_HASH walk + glibc-style DT_GNU_HASH walk (answer equality pinned) | `src/experimental/elf.rs`, `elf_dyn_deps_demo.rs` | 🔶 pre-normative |
| Depth-3 catalog-driven dependency chains + weak `VER_FLG_WEAK` artifact | `src/experimental/elf.rs`, `elf_dyn_deps_demo.rs`, `tools/patch_weak_verneed.py` | 🔶 pre-normative |
| Address-space teardown + frame reclamation | `src/experimental/address_space.rs`, `teardown_demo.rs` | 🔶 pre-normative |
| TLB invalidation (`invlpg`) on unmap | `src/memory/paging.rs`, `tlb_demo.rs` | ✅ NPS-001-grounded |
| Guard pages for stack-overflow detection (probe) | `src/memory/guard_demo.rs` | ✅ NPS-001-grounded |
| Guarded kernel stacks under every live task | `src/memory/kernel_stack.rs`, `experimental/address_space.rs`, `experimental/scheduler.rs` | ✅ NPS-001-grounded |
| ACPI RSDP validation + reclaimable-memory release | `src/acpi.rs`, `src/memory/frame_allocator.rs` | ✅ NPS-001-grounded |
| Minimal PE32+ (Windows) loader | `src/experimental/pe.rs`, `pe_demo.rs` | 🔷 first real Phase 5 capability |
| PE32+ import resolution: GetProcAddress-complete (named/ordinal/forwarded exports) + bound imports (stamp-verified honor / visible stale discard, forwarder refs incl. two-ref chains) + delay-load imports (eager resolve through the same registry, typed refusals of old-BIND descriptors and of structural corruption: unknown grAttrs, broken INT==IAT, pre-VC7 VA form, and a real VA-form descriptor in a relocated image; the descriptor-array 16 / thunk-array 64 caps proven EXCLUSIVE from both sides -- 17 descriptors and 65 thunks refused, exactly 16 with exactly 64 accepted) | `src/experimental/pe_import_demo.rs` | 🔷 Phase 5 increment |
| PE32+ exception-table (`.pdata`) walk: startup `IMAGE_DIRECTORY_ENTRY_EXCEPTION` composed from the client's own section-table facts by a checked patcher, runtime-function entries bounds-checked against the section table, UNWIND_INFO version nibble walked; typed `MalformedExceptionTable` refusals every boot (genuinely overlapping second entry, undefined ABI version 3) | `src/experimental/pe_exception_demo.rs`, `tools/patch_pe_pdata.py` | 🔷 Phase 5 increment |
| PE32+ resource-directory walk: startup `IMAGE_DIRECTORY_ENTRY_RESOURCE` composed the same way, two-level resource tree walked to a ring-3 leaf string; typed `MalformedResourceDirectory` refusals every boot (leaf size past the image footprint, empty length-0 name string, array slot past the named/ID cap) | `src/experimental/pe_resource_demo.rs`, `tools/patch_pe_res.py` | 🔷 Phase 5 increment |
| Win32 API surface v0: a real PE32+ `kernel32.dll` whose twenty-two exports (`GetStdHandle`, `WriteFile`, `GetTickCount`, `ExitProcess`, `CreateFileA`, `ReadFile`, `CloseHandle`, `GetLastError`, `SetLastError`, `GetCommandLineA`, `GetModuleHandleA`, `GetProcAddress`, `LoadLibraryA`, `FreeLibrary`, `GetModuleFileNameA`, `GetProcessHeap`, `HeapAlloc`, `HeapFree`, `HeapSize`, `HeapReAlloc`, `GetFileSize`, `SetFilePointer`) are ring-3 trap stubs into the kernel call block, and a real PE32+ console program that calls them through its kernel-resolved IAT -- `WriteFile` reaches the console, `GetTickCount` returns PIT-granular milliseconds, `ExitProcess` records its code, the file calls open, read (in pieces, at EOF, and byte-exactly from a non-text file), reuse and close handles on a read-only in-memory `C:` volume, with a missing file reported as `INVALID_HANDLE_VALUE`, and every failure is explainable through `GetLastError` (a 28-row table derived from the typed refusals: `ERROR_FILE_NOT_FOUND` for a miss, `ERROR_INVALID_HANDLE` for an unissued or closed handle, `ERROR_ACCESS_DENIED` for `GENERIC_WRITE`, `ERROR_NOACCESS` for a pointer outside the client, and so on; `SetLastError` writes, a successful call leaves the code alone), and a refused call returns its export's own Windows failure value rather than a blanket 0 -- `INVALID_HANDLE_VALUE` from a refused `CreateFileA` or `GetStdHandle` (`HANDLE`), 0 from the `BOOL`/`DWORD`/`void` calls and from `GetCommandLineA`/`GetModuleHandleA` (whose documented failure is NULL, even though `HMODULE` is a handle type) -- so the client's handle test reads the refusal the way it reads a Windows failure before it asks `GetLastError`; the two calls a CRT makes first answer with loader state rather than constants -- `GetCommandLineA` returns a stable pointer to the command-line string the kernel's loader placed in the client's own page, and `GetModuleHandleA(NULL)` returns the base the client was actually mapped at -- and the loader's module table (this process's image plus TWO provider DLLs, each row carrying that module's own parsed export directory, plus a runtime slot the client fills with `LoadLibraryA`) answers a NAMED `GetModuleHandleA` case-insensitively and serves `GetProcAddress` PER MODULE: the client resolves `kernel32.dll` and the second provider `nyrqis.dll` by name to different bases, binds `GetTickCount` from the first and `NyrqisBuild`/`NyrqisMode` from the second out of each module's own export directory, proves the first answer equals the address the loader bound into its IAT, CALLS through the runtime pointers (the second provider's exports have no IAT slot at all), and then asks each provider for the other's export name -- `ERROR_PROC_NOT_FOUND` on both sides, so a name resolves only in the row that exports it -- and resolves the second provider in Windows' ORDINAL form too: its `nyrqis.def` declares `OrdinalBase 10`, so its exports are ordinals 10 and 11 (the ordinal answers equal the named ones, and the client calls through the pointer ordinal 11 returned), while ordinals 9 and 15 -- below the base and past the last EAT slot -- answer `ERROR_PROC_NOT_FOUND` rather than an index guess, and a forwarded export (`nyrqis.dll`'s `NyrqisTick`, whose EAT slot is the string `kernel32.dll.GetTickCount`) is chased through the module table to the target module's real address (answered BY NAME and BY ORDINAL, and called through), with a forwarder to an export that module lacks still answering `ERROR_PROC_NOT_FOUND`; the table then GROWS AT RUNTIME: `LoadLibraryA("C:\\nyrqis\\nyrqis_dyn.dll")` maps a real PE32+ file out of the read-only volume at its own ImageBase and makes it a fourth row, a second load of the same file answers the same handle and only bumps a reference count, the SAME `NyrqisDyn` forwarder that failed before the load now answers that module's own export at +0x1000 (which the client calls for 42) and its name answers the base, `FreeLibrary` drops the row at reference count zero so the name answers `ERROR_MOD_NOT_FOUND` and the forwarder `ERROR_PROC_NOT_FOUND` again, a fifth registration while the runtime row is live is `ERROR_OUTOFMEMORY`, and a DLL the volume does not have answers NULL with `ERROR_MOD_NOT_FOUND` -- while an unloaded module and an absent export answer `ERROR_MOD_NOT_FOUND` / `ERROR_PROC_NOT_FOUND` -- so a client can bind its imports at runtime from more than one module, by name or by ordinal, and load another one while it runs; every row also remembers the PATH its loader was given, so `GetModuleFileNameA` answers WHICH FILE a handle came from -- the client's own path through NULL (Windows' rule for the executable), `C:\nyrqis\kernel32.dll` for the provider's handle, and, for the row `LoadLibraryA` created, the very path the client handed the loader, a string that exists nowhere in the client's image -- each compared byte-for-byte by the client, with Windows' truncation contract proved at both edges (an 8-byte buffer answers `nSize` with a 7-byte NUL-terminated prefix and `ERROR_INSUFFICIENT_BUFFER`, `nSize` 0 writes nothing and answers 0 with the same code) and a base that names no row answering `ERROR_INVALID_HANDLE`; and a file's SIZE and CURSOR are readable, settable state rather than a stream: `GetFileSize` answers the volume entry's own byte count (writing the optional high dword, so a caller's variable is never left stale), and `SetFilePointer` moves the very cursor `ReadFile` advances, by a SIGNED distance from the file's start, the current position, or its end -- the client opens a fresh handle, reads the 33-byte file's size, seeks to 3 and reads `lo f` THERE, asks the current position and gets the 7 the read left it at, seeks -4 from the end and reads the last four bytes, then proves the two failure shapes: a seek before the first byte answers `INVALID_SET_FILE_POINTER` with `ERROR_NEGATIVE_SEEK` and leaves the cursor at 33, a move method this volume does not implement is refused with `ERROR_INVALID_PARAMETER`, and `GetFileSize` of the console handle is refused with `ERROR_INVALID_HANDLE`; twenty-three typed refusals are exercised every boot, and every one asserts its Windows code | `src/experimental/win32.rs`, `win32_fs.rs`, `win32_demo.rs`, `userprog/prog_win32_kernel32.s`, `userprog/prog_win32_nyrqis.s`, `userprog/nyrqis.def`, `userprog/prog_win32_nyrqis_dyn.s`, `userprog/nyrqis_dyn.def`, `userprog/prog_win32_app.s` | 🔷 Phase 5 increment |
| DEX (Android) parser: the header + self-describing map_list, the Adler-32/SHA-1 integrity pair, and the string/type/class tables -- `string_ids` resolved through ULEB128-length MUTF-8 `string_data_item`s (encoding and declared UTF-16 length both checked), `type_ids` resolved to their descriptors, and `class_defs` resolved to a class's name, superclass and source file; then the FIELD and CODE tables -- `field_ids` resolved to a declared field's class, type and name, and `code_item` read as its register frame plus its raw 16-bit code units (bounded against the file, with `ins_size <= registers_size` checked and the try-array padding part of the bound), reachable because `class_data` now reads the whole `encoded_method` -- three ULEB128s, the third being `code_off` -- and refuses a method whose flags and `code_off` disagree (native/abstract with a body, or an ordinary method without one); `class_data` member indices are also read as the format's DELTAS (accumulated per list, so the three-method fixture resolves indices 0, 1, 2 and its instance-field delta resolves from its own list), with a zero delta after a list's first entry -- the only representable way to repeat a member, since deltas are unsigned -- refused as `ClassDataDuplicateMember`; then the METHOD tables -- `proto_ids` (shorty, return type, parameter list), `type_list` parameters, `method_ids` (u2 class_idx, u2 proto_idx, u4 name_idx) and `class_data` (static and instance fields, direct and virtual methods, access flags), with the shorty checked for one character per return value plus one per parameter and `class_data` counts checked against the bytes actually left; typed refusals for every malformed table (index past its section, `string_data` offset past EOF, over-long ULEB128, unterminated string, non-MUTF-8 bytes, declared length mismatch, non-class descriptor, proto/method/field index past its section, `type_list` past EOF, `class_data` past EOF or truncated, a `class_data` member list that repeats a member, shorty length or character mismatch, `code_off` past EOF, a `code_item` whose words run past EOF or whose argument window exceeds its frame, and a `code_off` of zero asked for directly); then the ANNOTATION tables and encoded arrays -- `class_def.annotations_off` resolved through `annotations_directory_item` (its `class_annotations_off` set and its field/method/parameter rows, each row's member checked against `field_ids`/`method_ids` and its set resolved through `annotation_set_item` to `annotation_item`s whose visibility is BUILD/RUNTIME/SYSTEM and whose encoded_annotation's type index and element names resolve), and `class_def.static_values_off` read as an `encoded_array_item` -- whose `encoded_value`s cover every form the format defines (byte/short/char/int/long, float and double as their bit patterns, string/type/field/method/enum/method-type indices each resolved through the table it names, nested arrays, nested annotations, null and boolean), with the header's `width - 1` checked against its type's own maximum before it decides how many bytes to read (the fixture's two-byte int 1000 would otherwise read as 232), a stated bound on inline nesting depth, and typed refusals for an offset past EOF (directory, set, item, static values), an overrunning directory/set/array count, a visibility byte outside the three, a value type the format does not define, a width its type cannot have, and an index past its table; every malformed-shape control is the real fixture with one claim broken, spliced into its 22-byte `class_data` span by a builder that refuses an encoding grown past that span rather than cutting it, so no control can pass on a file that is malformed for a second, unstated reason; then the MAP as the file's table of contents -- every entry's item type known, offsets strictly ascending, fixed-size sections inside the file, the header-declared tables agreeing with their entries, and the map describing itself -- which is what makes the sections only the map names reachable: `method_handle_item` (the handle type decides whether the id indexes `field_ids` or `method_ids`), `call_site_id_item` (the format's three-element `(handle, name, method type)` array, with `VALUE_METHOD_HANDLE` now resolved through that table instead of carried raw), the parameter row's `annotation_set_ref_list` (one annotation set per parameter -- the level the directory's parameter row had been missing), and `debug_info_item`'s DWARF3-style state machine (parameter names, emitted positions and locals, walked to `DBG_END_SEQUENCE` with ULEB128/SLEB128/`uleb128p1` operands and every string and type index checked); typed refusals for an unknown map item type, an unsorted map, a section past EOF, a map/header disagreement, a map without its own entry, either map-only table asked for where the file has none, a handle index or type outside its domain, a call site of the wrong shape, a ref list past EOF, overrunning its bytes or naming a set past EOF, and a debug stream past EOF, with an undefined opcode, one cut before its terminator, or one whose operand is encoded over-long (`BadUleb128`, not a truncation); and the five id TABLES are held to the format's ordering and uniqueness rules -- `string_ids` sorted by UTF-16 code point values and de-duplicated, `type_ids` sorted by string index, `proto_ids` by (return type, parameter list), `field_ids` by (class, name, type) and `method_ids` by (class, name, proto) -- with a distinct out-of-order and duplicate refusal per table (`StringIdsNotSorted`/`StringIdsDuplicate` and the same pair on the other four), checked by `parse` on every file; the fixtures are now built in canonical order (the class descriptor is type 1 in `classes_methods.dex` because "Ljava/lang/Object;" sorts first, and `method_ids` sorted by name makes the fields fixture's methods make/run/size), and ten permanent controls swap a table pair or copy an entry to require each named refusal; `class_data`'s member lists are also unique ACROSS the two lists of each kind -- the same field declared both static and instance, or the same method both direct and virtual, is `ClassDataDuplicateAcrossLists` (a repeat inside one list stays `ClassDataDuplicateMember`), decided by a merge walk over the ascending absolute indices and never comparing a field index with a method index, with two permanent controls and a positive one where the three methods split 2+1 across direct and virtual; the transcript lines this status document quotes are themselves checked against the boot's own log by `tools/check_status_transcripts.py`, so a quoted dex-demo line the boot no longer prints has to say, in a `transcript-at` marker, which run printed it; and the parser is finally exercised by a file this repository did NOT build -- `userprog/classes_d8.dex` (1036 bytes), the output of Eclipse Temurin 17's `javac` plus Android's own `d8` 8.3.37 for `tools/dex-origin/Beacon.java` -- whose FIRST boot found that `dex.rs` was refusing `DBG_END_LOCAL` (0x05) as part of an "undefined" 0x05..=0x08 range, when the format defines all four (END_LOCAL and RESTART_LOCAL with one register operand, SET_PROLOGUE_END and SET_EPILOGUE_BEGIN with none), so the range is decoded, `BadDebugInfoOpcode` is gone (every byte above 0x09 is a special opcode, so no opcode byte was ever undefined), and the control that demanded 0x05 be refused now requires an `END_LOCAL` with no register left to be `DebugInfoTruncated` while a hand-written sequence proves all four are decoded; the compiler's file parses and verifies as 21 strings / 6 types / 4 protos / 4 fields / 5 methods / 1 class in 13 map entries, the demo asserts its composed `counter:I`, `stamp:J`, `advance(I)I` and `stamp()J` signatures, its `class_data` four lists, `advance()`'s 5-register 18-word `code_item`, its 6 debug positions and 2 locals (two START_LOCALs closed by that END_LOCAL), the `Object.<init>` method it names but does not define, and d8's own build-record string (`~~D8{..."8.3.37"}`), with twelve permanent refusals on copies of it whose offsets are read out of its HEADER rather than written down as numbers, and one whole-file resolution pass (`dex::resolve`) holds every stored index to the table it names -- each `type_ids` entry a type descriptor, each proto parameter a non-void type, each field's declaring class a class and its type non-void, each method's declaring class a class, each `class_def`'s superclass and interfaces CLASSES, and each `method_id` on a class THIS file defines to being declared by that class's `class_data` (a method id naming a class outside the file, such as the fixture's `Object.<init>`, is the format's own external reference and is counted, not refused), reading every class's `class_data`, annotations directory and static values in the same pass and reporting 21/6/4/4/5/1 with 4 declared and 1 external method, with six permanent refusals on the d8 file (a superclass naming the int type, an interface list of ints, a void parameter behind a matching shorty, a virtual count cut so `stamp()` is undeclared, a type string index past the pool, and `I` rewritten to `H`); and the INSTRUCTION DECODER -- `decode` reads every `code_item` into typed instructions at each opcode's own width, including the inline `packed-switch`, `sparse-switch` and `fill-array-data` payloads whose own headers state their lengths, then checks that every branch and switch case lands on an instruction boundary (never inside an instruction or a payload), that every register operand is below `registers_size`, and that every `invoke-*`'s encoded register count equals its callee's argument words (two per `long`/`double`) plus a receiver unless static -- typed refusals for an undefined opcode, an instruction cut off by `insns_size`, a target out of the code or off a boundary, a register past the frame, an arity mismatch, a misaligned payload, a payload not preceded by a control transfer, a switch payload overrunning the item, and a fill-array width outside 1/2/4/8 (`UnknownOpcode`, `InstructionTruncated`, `BranchTargetOutOfBounds`, `BranchTargetNotAligned`, `RegisterOutOfRange`, `InvokeArityMismatch`, `BadPayloadAlignment`, `PayloadNotAfterBranch`, `BadSwitchPayload`, `BadFillArrayPayload`), with the compiler's file decoding its four methods into 20 instructions over 32 code units, `advance()`'s 18 units tiling into 12 with both loop targets on boundaries, and ten permanent controls; the FRAME GAPS that decoder left are closed -- a wide (64-bit) operand's register PAIR is held to the frame (its second register too, which the per-register bound cannot see), the widest `invoke-*` must fit the item's own `outs_size`, and `class_data` holds each method's `code_item.ins_size` to the words that method's OWN prototype takes (two per `long`/`double` parameter, plus the receiver unless static); and `code_item` now DECODES its try/catch -- the `try_item` array read at the format's 4-byte boundary, each `handler_off` resolved against the `encoded_catch_handler_list` that follows (whose size is a SIGNED LEB128: positive for typed catches, zero or negative for a catch-all), every catch type resolved through `type_ids`, every range and catch address bounded by `insns_size`, and every handler address held to an instruction boundary by `decode` -- with typed refusals for a pair leaving the frame (`WideRegisterPairOutOfRange`), an invoke wider than `outs_size` (`OutsSizeExceeded`), an argument window its prototype contradicts (`InsSizeMismatch`), a try past the code (`TryItemOutOfBounds`), a handler offset or catch address outside the item (`CatchHandlerOutOfBounds`) and a catch off a boundary (`CatchAddressNotAligned`), three new permanent controls on copies of the compiler's own file and five on a synthetic item appended past its last byte | `src/experimental/dex.rs`, `crypto.rs`, `dex_demo.rs`, `tools/make_dex_fixture.py`, `tools/make_d8_fixture.sh`, `tools/dex-origin/Beacon.java`, `userprog/classes.dex`, `userprog/classes_d8.dex`, `userprog/classes_methods.dex`, `userprog/classes_fields.dex`, `userprog/classes_annotations.dex`, `userprog/classes_map.dex` | 🔷 Phase 6 increment (format and structural verification -- no bytecode execution) |
| APK container + bounded Dalvik execution: a real ZIP/APK reader (EOCD, central directory, local headers, stored and raw DEFLATE entries with CRC-32 and size verification, typed refusals for encryption, ZIP64, multi-disk, unsupported methods and malformed archives), a binary `AndroidManifest.xml` parser (UTF-8/UTF-16 string pool, start element, `package`), and a Dalvik bytecode interpreter core executing a real DEX inside the APK plus the third-party d8-compiled `classes_d8.dex` (`Beacon` constructor, loop arithmetic, `long` accessor, static string field), with array support (`new-array`, `filled-new-array`, `fill-array-data`, `array-length`, `aget`/`aput` for int, wide, object and narrow primitive elements, typed bounds/null/type refusals) proven by `classes_arrays.dex`, real `invoke-virtual`/`invoke-interface` dispatch through a class hierarchy proven by `classes_flow.dex` (`Derived.value` overrides `Base.value`), `packed-switch`/`sparse-switch` execution over payload targets resolved relative to the switch instruction (also in `classes_flow.dex`), real `throw` and try/catch transfer for typed catches (matched through the thrown object's superclass chain), catch-all and runtime faults (divide-by-zero, array bounds, null, negative array size) proven by `classes_throw.dex`, `invoke-super` parent selection resolved from the executing method's declaring class through its superclass chain proven by `classes_super.dex`, interface default-method dispatch after the class chain through implemented, inherited and super-interfaces proven by `classes_interface.dex` (with abstract declarations refused), `const-class`/`check-cast`/`instance-of` with cached class-literal handles, superclass and interface-aware type tests, and `ClassCastException` as a catchable runtime fault proven by `classes_type.dex`, reference-array covariance (class/interface element assignability, nested arrays, `int[]` refused as `Object[]`) and `ArrayStoreException` on `aput-object` proven by `classes_cov.dex`, real catch-handler `move-exception` for thrown objects and runtime faults (synthetic exception handles when the class is not defined) proven by `classes_moveexc.dex`, intrinsic `monitor-enter`/`monitor-exit` with per-object depth and catchable `IllegalMonitorStateException` proven by `classes_monitor.dex`, real `java.lang.String` bridge methods `charAt`/`equals`/`hashCode`/`substring`/`concat`/`toString`/`isEmpty` over the DEX MUTF-8 table and runtime-built string handles, with catchable `StringIndexOutOfBoundsException` proven by `classes_stringops.dex`, `String.startsWith`/`endsWith`/`indexOf`/`lastIndexOf`/`contains` over UTF-16 code units with code-point search proven by `classes_strsearch.dex`, `String.valueOf(int/long/char/boolean/Object)`, `trim` and literal `replace` proven by `classes_strconv.dex`, synthetic `String` constructors `()`, `(String)`, `(char[])` and `(byte[])`, `getBytes()`, `toCharArray()`, `compareTo(String)` and `String.valueOf(char[])` proven by `classes_strbytes.dex`, `String.valueOf(char[],int,int)`, `copyValueOf(char[])`/`copyValueOf(char[],int,int)` and `String(char[],int,int)` with null and bounds refusals proven by `classes_strchars.dex`, `String(byte[],int,int)` UTF-8 range constructor with null and bounds refusals proven by `classes_strbytes2.dex`, charset-aware `String(byte[],String)` and `String(byte[],int,int,String)` plus `getBytes(String)` for UTF-8, US-ASCII, ISO-8859-1 and UTF-16/UTF-16BE/UTF-16LE with null, bounds and catchable `UnsupportedEncodingException` refusals proven by `classes_strcharset.dex`, synthetic `java.nio.charset.Charset` and `StandardCharsets` objects with `forName`, `isSupported`, `defaultCharset`, `name`, `toString`, `equals`, the `String(byte[],Charset)` and `String(byte[],int,int,Charset)` constructors and `getBytes(Charset)` with catchable `IllegalCharsetNameException`, `UnsupportedCharsetException` and `NullPointerException` refusals proven by `classes_charsetobj.dex`, `String.toUpperCase()`/`toLowerCase()` full Unicode case mapping (BMP and supplementary planes, multi-code-point expansions such as `\u00df` to `SS`) plus Unicode-aware `equalsIgnoreCase`/`regionMatches` proven by `classes_strcase.dex`, locale-aware `toUpperCase(Locale)`/`toLowerCase(Locale)` with Turkish/Azeri dotted and dotless I, Greek final sigma and Lithuanian dot-above rules plus a synthetic `java.util.Locale` (`ROOT`/country constants, `forLanguageTag`, constructors, `getLanguage`, `getCountry`, `toString`, `toLanguageTag`, `equals`) proven by `classes_strlocale.dex`, `String.compareToIgnoreCase(String)`, `String.contentEquals(CharSequence)` (including builder text), `String.repeat(int)` with a catchable `OutOfMemoryError` limit, static `String.join(CharSequence, CharSequence...)` with a null-delimiter refusal and null elements rendered as `null` proven by `classes_strjoin.dex`, `String.lines()` plus synthetic `java.util.stream.Stream`/`java.util.List`/`java.util.Iterator` handles (`count`, `toList`, `iterator`, `forEach`, `size`, `isEmpty`, `get`, `contains`, `toString`, with catchable `UnsupportedOperationException` for unimplemented methods) and `String.join(CharSequence, Iterable)` walking a real DEX `Iterable` proven by `classes_strlines.dex`, Java whitespace-aware `String.strip`/`stripLeading`/`stripTrailing`/`isBlank` with non-breaking-space refusals proven by `classes_strip.dex`, `String.valueOf(float)`/`String.valueOf(double)` using Java `Float.toString`/`Double.toString` text proven by `classes_strvalueof.dex`, `String.indexOf`/`lastIndexOf` with a `String` needle and `fromIndex` overloads proven by `classes_strfind.dex`, a synthetic `java.lang.StringBuilder` with `new-instance`, `append(String)`/`append(I)`/`append(C)`/`append(J)`/`append(Z)`, `length()`, `charAt`, `setCharAt` with catchable `IndexOutOfBoundsException`, `reverse` and `toString()` proven by `classes_builder.dex` and `classes_builder2.dex`, `insert(int,String)`, `insert(int,char)`, `delete(int,int)` and `deleteCharAt(int)` with `null` string text, end clamping and catchable `StringIndexOutOfBoundsException` proven by `classes_builder3.dex`, `append(float)`, `append(double)`, `append(char[])` and `append(char[],int,int)` with null text and catchable `IndexOutOfBoundsException` proven by `classes_builder4.dex`, `StringBuilder(String)`, `StringBuilder(CharSequence)`, `StringBuilder(int)` capacity, `append(CharSequence)` and builder-to-builder append with null and negative-capacity refusals proven by `classes_builder5.dex`, `insert` overloads for int/long/float/double/boolean/char[]/char[] range/CharSequence/CharSequence range/Object with null and bounds refusals proven by `classes_builder6.dex`, `indexOf`/`lastIndexOf` for String/int with from-index, `substring`, `subSequence` and `replace` with clamping and null/bounds refusals proven by `classes_builder7.dex`, `getChars`, `setLength`, `ensureCapacity`, `trimToSize`, `appendCodePoint`, `codePointAt`, `codePointBefore`, `codePointCount` and `offsetByCodePoints` with surrogate pairs and catchable bounds/argument exceptions proven by `classes_builder8.dex`, `StringBuilder.append(CharSequence,int,int)` range append with null, builder and Unicode sources and catchable bounds refusals plus `StringBuilder.isEmpty()` proven by `classes_builder9.dex`, `java.lang.Integer.parseInt`/`toString` with catchable `NumberFormatException` proven by `classes_integer.dex`, `Integer.parseInt(String,int)` radix 2..36, `Integer.toString(int,int)` (invalid radix uses 10), and unsigned `toHexString`/`toBinaryString`/`toOctalString` proven by `classes_intradix.dex`, `Long.parseLong(String,int)` radix 2..36, `Long.toString(long,int)` (invalid radix uses 10), and unsigned `toHexString`/`toBinaryString`/`toOctalString` over 64 bits proven by `classes_longradix.dex`, `java.lang.Long.parseLong`/`toString` with wide register values and catchable `NumberFormatException` proven by `classes_long.dex`, `java.lang.Boolean.parseBoolean` (case-insensitive `"true"`, `null` gives false) and `toString(boolean)` proven by `classes_boolean.dex`, boxed `java.lang.Integer`/`Long`/`Boolean` wrappers (`valueOf`, constructors, `intValue`/`longValue`/`booleanValue`, `toString`, `equals`, `hashCode`, `compareTo`) proven by `classes_boxed.dex`, `android.util.Log` `v`/`d`/`i`/`w`/`e` with two-argument and `(tag, message, Throwable)` overloads (serial log line and message byte count) proven by `classes_log.dex`, `java.lang.Math.abs` for int/long and `min`/`max` for int proven by `classes_math.dex`, long `min`/`max` and `floorDiv`/`floorMod` for int/long proven by `classes_mathops.dex`, boxed `Integer`/`Long` static `compare`/`sum`/`signum`/`bitCount`/`numberOfLeadingZeros`/`numberOfTrailingZeros`/`highestOneBit`/`lowestOneBit` proven by `classes_boxedbits.dex`, `Integer`/`Long` `rotateLeft`/`rotateRight`/`reverse`/`reverseBytes` proven by `classes_rotbits.dex`, boxed `Integer`/`Long` text helpers `valueOf(String[,int])`/`decode`/`parseUnsignedInt`/`parseUnsignedLong`/`toUnsignedString` and `Integer.toUnsignedLong` proven by `classes_boxedtext.dex`, `java.lang.Math` float/double `abs`/`min`/`max`/`signum`/`copySign` (NaN and signed-zero rules) proven by `classes_mathfp.dex`, `java.lang.Math` float/double `floor`/`ceil`/`round` (signed zero, NaN and overflow rules) proven by `classes_mathround.dex`, `java.lang.Math` float/double `sqrt` with exact integer rounding and NaN, negative, infinity and signed-zero rules proven by `classes_mathsqrt.dex`, `java.lang.Float`/`Double` bit conversions, `isNaN`/`isInfinite`/`isFinite`, `compare` and `hashCode` (canonical NaN payloads, signed zero) proven by `classes_floatbits.dex`, `java.lang.Math` exact int/long helpers `addExact`/`subtractExact`/`multiplyExact`/`negateExact`/`incrementExact`/`decrementExact`/`absExact`/`toIntExact` (overflow throws `ArithmeticException`) proven by `classes_mathexact.dex`, pure software double-double `Math.exp`/`log`/`log10`/`pow`/`sin`/`cos`/`tan`/`asin`/`acos`/`atan`/`atan2`/`sinh`/`cosh`/`tanh`/`expm1`/`log1p`/`cbrt`/`hypot`/`toRadians`/`toDegrees` proven by `classes_mathsoft.dex`, `String.startsWith(String,int)`, `regionMatches` (4- and 5-argument) and `equalsIgnoreCase` (ASCII case fold) proven by `classes_strregion.dex`, boxed `Float`/`Double` wrappers (`valueOf`, numeric constructors, `floatValue`/`doubleValue`/`intValue`/`longValue`, `isNaN`/`isInfinite`, `equals`, `hashCode`, `compareTo`, `toString`, static `toString`, `Number` assignability) with Java plain/scientific text rules proven by `classes_boxedfloat.dex`, `Float`/`Double`/`Integer`/`Long` static constant fields via `sget` and `Float`/`Double` `parseFloat`/`parseDouble`/`valueOf(String)` (decimal, exponent, suffix, trim, `NaN`, `Infinity`, catchable `NumberFormatException`) proven by `classes_floatconst.dex`, `java.lang.System.arraycopy` with overlap, null, bounds and element-type checks proven by `classes_system.dex`, a binary `AndroidManifest.xml` element tree with typed attributes and the first launchable activity (MAIN/LAUNCHER) expanded to a DEX class descriptor, instantiating and running `MainActivity.onCreate()` proven by `classes_launch.dex` and `launch.apk`, and the small native bridge for `java.lang.Object.<init>`, `java.lang.String` constructors `()`/`(String)`/`(char[])`/`(byte[])`, `length`/`charAt`/`equals`/`hashCode`/`substring`/`concat`/`toString`/`isEmpty`/`startsWith`/`endsWith`/`indexOf`/`lastIndexOf`/`contains`/`valueOf`/`trim`/`replace`/`getBytes()`/`getBytes(String)`/`toCharArray`/`compareTo`/`startsWith(String,int)`/`regionMatches`/`equalsIgnoreCase`, `java.lang.StringBuilder` `append`/`length`/`charAt`/`setCharAt`/`reverse`/`insert`/`delete`/`deleteCharAt`/`getChars`/`setLength`/`ensureCapacity`/`trimToSize`/`appendCodePoint`/`codePointAt`/`codePointBefore`/`codePointCount`/`offsetByCodePoints`/`toString`, and `java.lang.Integer` `parseInt`/`toString`/`toHexString`/`toBinaryString`/`toOctalString`, `java.lang.Long` `parseLong`/`toString`/`toHexString`/`toBinaryString`/`toOctalString`, `java.lang.Boolean` `parseBoolean`/`toString`, boxed `Integer`/`Long`/`Boolean` wrappers (`valueOf`, constructors, `intValue`/`longValue`/`booleanValue`, `toString`, `equals`, `hashCode`, `compareTo`; `String.valueOf(Object)` and `StringBuilder.append(Object)` also render boxed values), boxed `Float`/`Double` wrappers (`valueOf`, numeric constructors, `floatValue`/`doubleValue`/`intValue`/`longValue`, `isNaN`/`isInfinite`, `equals`, `hashCode`, `compareTo`, `toString`, static `toString`, `parseFloat`/`parseDouble`/`valueOf(String)`) and their static constant fields (`MAX_VALUE`, `MIN_VALUE`, `MIN_NORMAL`, `NaN`, infinities, exponents, `SIZE`, `BYTES`) plus `Integer`/`Long` `MAX_VALUE`/`MIN_VALUE`/`SIZE`/`BYTES`, `java.lang.Math` `abs`/`min`/`max` for int/long/float/double, `signum`/`copySign`/`floor`/`ceil`/`round` for float/double, and `floorDiv`/`floorMod` for int/long, `java.lang.Integer`/`Long` static `compare`/`sum`/`signum`/`bitCount`/`numberOfLeadingZeros`/`numberOfTrailingZeros`/`highestOneBit`/`lowestOneBit`, `java.lang.Integer`/`Long` `rotateLeft`/`rotateRight`/`reverse`/`reverseBytes`, `java.lang.Integer`/`Long` `valueOf(String[,int])`/`decode`/`parseUnsignedInt`/`parseUnsignedLong`/`toUnsignedString` and `Integer.toUnsignedLong`, `java.lang.System.arraycopy` and `android.util.Log` `v`/`d`/`i`/`w`/`e` with two-argument and `Throwable` overloads (class-name suffix, no stack frames); every other external method is a typed refusal. This is not ART, an Android framework, JNI or Binder | `src/experimental/apk.rs`, `dalvik.rs`, `case_map.rs`, `apk_demo.rs`, `tools/make_apk_fixture.py`, `tools/make_case_map.py`, `tools/make_strcase_fixture.py`, `tools/make_strlocale_fixture.py`, `tools/make_strjoin_fixture.py`, `tools/make_strip_fixture.py`, `tools/make_arrays_fixture.py`, `tools/make_flow_fixture.py`, `tools/make_throw_fixture.py`, `tools/make_super_fixture.py`, `tools/make_interface_fixture.py`, `tools/make_type_fixture.py`, `tools/make_cov_fixture.py`, `tools/make_moveexc_fixture.py`, `tools/make_monitor_fixture.py`, `tools/make_stringops_fixture.py`, `tools/make_strsearch_fixture.py`, `tools/make_strconv_fixture.py`, `tools/make_strfind_fixture.py`, `tools/make_builder_fixture.py`, `tools/make_builder2_fixture.py`, `tools/make_builder3_fixture.py`, `tools/make_builder4_fixture.py`, `tools/make_builder5_fixture.py`, `tools/make_builder6_fixture.py`, `tools/make_builder7_fixture.py`, `tools/make_integer_fixture.py`, `tools/make_long_fixture.py`, `tools/make_log_fixture.py`, `tools/make_boolean_fixture.py`, `tools/make_intradix_fixture.py`, `tools/make_longradix_fixture.py`, `tools/make_boxed_fixture.py`, `tools/make_strbytes_fixture.py`, `tools/make_strchars_fixture.py`, `tools/make_strbytes2_fixture.py`, `tools/make_math_fixture.py`, `tools/make_mathops_fixture.py`, `tools/make_boxedbits_fixture.py`, `tools/make_rotbits_fixture.py`, `tools/make_boxedtext_fixture.py`, `tools/make_mathfp_fixture.py`, `tools/make_mathround_fixture.py`, `tools/make_mathsqrt_fixture.py`, `tools/make_floatbits_fixture.py`, `tools/make_mathextact_fixture.py`, `tools/make_strregion_fixture.py`, `tools/make_boxedfloat_fixture.py`, `tools/make_floatconst_fixture.py`, `tools/make_system_fixture.py`, `tools/make_launch_fixture.py`, `userprog/hello.apk`, `userprog/launch.apk`, `userprog/classes_apk.dex`, `userprog/classes_arrays.dex`, `userprog/classes_flow.dex`, `userprog/classes_throw.dex`, `userprog/classes_super.dex`, `userprog/classes_interface.dex`, `userprog/classes_type.dex`, `userprog/classes_cov.dex`, `userprog/classes_moveexc.dex`, `userprog/classes_monitor.dex`, `userprog/classes_stringops.dex`, `userprog/classes_strsearch.dex`, `userprog/classes_strconv.dex`, `userprog/classes_strfind.dex`, `userprog/classes_builder.dex`, `userprog/classes_builder2.dex`, `userprog/classes_builder3.dex`, `userprog/classes_builder4.dex`, `userprog/classes_builder5.dex`, `userprog/classes_builder6.dex`, `userprog/classes_builder7.dex`, `userprog/classes_builder8.dex`, `userprog/classes_builder9.dex`, `userprog/classes_integer.dex`, `userprog/classes_long.dex`, `userprog/classes_log.dex`, `userprog/classes_boolean.dex`, `userprog/classes_intradix.dex`, `userprog/classes_longradix.dex`, `userprog/classes_boxed.dex`, `userprog/classes_strbytes.dex`, `userprog/classes_strchars.dex`, `userprog/classes_strbytes2.dex`, `userprog/classes_strcharset.dex`, `userprog/classes_charsetobj.dex`, `userprog/classes_strcase.dex`, `userprog/classes_strlocale.dex`, `userprog/classes_strjoin.dex`, `userprog/classes_strip.dex`, `userprog/classes_strvalueof.dex`, `userprog/classes_math.dex`, `userprog/classes_mathops.dex`, `userprog/classes_boxedbits.dex`, `userprog/classes_rotbits.dex`, `userprog/classes_boxedtext.dex`, `userprog/classes_mathfp.dex`, `userprog/classes_mathround.dex`, `userprog/classes_mathsqrt.dex`, `userprog/classes_floatbits.dex`, `userprog/classes_mathexact.dex`, `userprog/classes_mathsoft.dex`, `userprog/classes_strregion.dex`, `userprog/classes_boxedfloat.dex`, `userprog/classes_floatconst.dex`, `userprog/classes_system.dex`, `userprog/classes_launch.dex`, `userprog/classes_d8.dex` | 🔷 Phase 6 increment (bounded runtime core; no full Android app support) |
| Platform identities: native Nyrqis (the mycelium mark), Android, Windows, macOS and console postures -- palette + chrome contract each, auto-detected per machine from the ACPI FADT OEM ID, PCI vendor IDs and the panel's own width, selected explicitly with `nyrqis.persona=`, and switchable at runtime with keys 1..5 (every switch repaints and re-verifies) | `src/platform_mode.rs`, `src/acpi.rs`, `src/devices/pci.rs`, `src/lib.rs` | ✅ implemented, self-tested on boot |
| Console mode's prompt and session lines rendered with the release's real 5x7 font instead of rule-block stand-ins | `src/device_mode.rs` | ✅ placeholder removed |

🔶 **"Pre-normative" is a real, repo-enforced distinction, not hedging.**
NPS-002 (Process/Thread Model) and NPS-003 (IPC/Capability Passing) are
still `Draft` per `NPC-004 Specification Index`; per `NPC-001 §5`, a
Draft spec isn't binding. Every 🔶 item above lives in
`src/experimental/` specifically so that's visible in the source tree,
with an explicit banner in `src/experimental/mod.rs`. None of it should
be read as "the kernel's real process model" -- it's a technology
proof for the mechanical primitives NPS-002/003 will eventually need
underneath their actual policy.

🔷 **Marks the one item that's different in kind, not just degree.**
`experimental::pe` isn't a mechanical prerequisite for Phase 5 -- it's
an actual first piece of Phase 5 itself (loading Windows' own
executable format). It's still not Windows *application* compatibility
(see "What's honestly still missing" below), but it's a genuinely
different category of progress than everything else in this table.

## Live session: what it saves, and its keys

The live session runs from a read-only disc. It has a writable in-memory
filesystem, so files saved during a boot can be read back during that boot,
but nothing is written to a disc or a USB stick and each boot starts empty.

The shell reads these keys:

* `1..5` switch the platform identity (see below) and repaint the chrome.
* `F2` opens the file console. Its commands are `save NAME TEXT`,
  `read NAME`, `list` and `delete NAME`; hold `Shift` for capital letters.
  `Esc` closes the console and the saved files stay in memory until power
  off.
* `Ctrl+Alt+Del` reboots the machine through the PCI reset register, with the
  8042 keyboard-controller reset as a fallback.
* `Ctrl+Alt+P` asks ACPI for soft off (S5). It halts with a serial message when
  the firmware names no usable PM1 control block and `\_S5` package.

At shell start it prints one `shell: hardware report` line to the serial port:
panel size, posture, identity, pointer kind (USB or PS/2), firmware OEM id and
table id, and whether ACPI poweroff is available. A real-hardware test can
capture that line from the host serial port; the guest cannot write it to disk.

## Platform identities

`crate::device_mode` picks the **form factor** (desktop, tablet, phone,
console) from the panel. `crate::platform_mode` picks the **identity**
the session presents on it, and the two are independent:

| identity | chrome | accent |
|---|---|---|
| `nyrqis` | the kernel's own look: spore-cluster mark, wordmark, accent rule under the status strip | bio-luminescent mint `#2eeea6` |
| `android` | status strip with an accent chip, bottom gesture pill | Material You blue `#a8c7ff` |
| `windows` | bottom taskbar with the four-square start mark, window title bar with minimise / maximise / close | Windows blue `#4cc2ff` |
| `macos` | top menu bar (mark, menus, clock), bottom dock, traffic lights on the content window | system blue `#0a84ff` |
| `console` | no desktop chrome: terminal frame with the identity mark and wordmark | terminal green `#3ddc84` |

Selection is a per-machine decision printed with the signal behind it:

* explicit — `nyrqis.persona=nyrqis|android|windows|macos|console` on the
  loader command line; an unknown token is reported, never silently
  replaced by the default;
* automatic — the ACPI FADT's OEM ID first (`APPLE`, `MSFT`), then the
  PCI vendor IDs on the bus (`0x106b` Apple, `0x1414` Microsoft), then a
  phone-sized panel (`< 800 px` wide) as an Android posture, otherwise
  the native identity;
* runtime — keys `1..5` during the boot session's one-second hotkey
  window call the same `platform_mode::switch` a session owner would:
  the device chrome is repainted first (no pixel of the previous
  posture can survive), the identity is applied, its landmarks are read
  back, and the surface hash is published.

The `qemu_test` boot gate (or `nyrqis.persona_selftest=1`) additionally
runs the cycle proof: all five identities are rendered, each one's
read-back landmark is checked, the five surface hashes are asserted
distinct, and the selected identity is restored. The live ISO's GRUB
menu carries one entry per identity beside the per-device-mode entries.

A ring-3 session can drive the identity itself through the `0x84` gate:
`PLATFORM_GET` (0x5d) answers the live identity, `PLATFORM_SET` (0x5e)
switches and repaints it (verified through the skin's own landmark,
refused `-EINVAL`/`-ENODEV`/`-EIO` by name), and `PLATFORM_INFO` (0x5f)
writes one record -- identity, form factor, display width and height,
status-bar height and accent -- that the boot proof compares word-for-word
against the kernel's live values. `PLATFORM_MODE_SET` (0x60) is the other
direction: it re-renders the device chrome at a requested form factor,
re-applies the current identity, publishes the new layout only after both
read-backs verify, and is therefore refused `-EIO` (nothing published)
when either render fails.

Who may change the display is decided by a small supervisor in
`src/display.rs`, and there are two forms of it. `DISPLAY_SERVE` (0x64)
makes the calling session the display SERVER and publishes a POLICY mask
(`1` identity, `2` form factor, `3` both); `DISPLAY_ATTACH` (0x65) then
attaches another session as a CLIENT, granted `requested & policy` and
returned as `(slot << 32) | grant`; `DISPLAY_DETACH` (0x66) frees the
slot, `DISPLAY_CLIENT` (0x67) queries any session's grant, and
`DISPLAY_STATUS` (0x68) answers `server | client count | caller grant` in
one word. The server always may mutate; a client may call exactly the rows
its own bits name, and nothing else gets through -- `-EACCES`. Without a
server, `DISPLAY_ACQUIRE` (0x61) is the older, blunter form: one session
holds the display outright (`DISPLAY_OWNER` 0x63 answers it,
`DISPLAY_RELEASE` 0x62 gives it back), and the two forms refuse each other
with `-EBUSY`.

A server outlives its clients by construction: a client's withdrawal frees
its slot and nothing else, so the policy and the remaining clients keep
supervising the display. A server's own withdrawal dissolves it and
detaches every client, because an orphaned policy would refuse every later
session for the rest of the boot. The identity and form factor are kernel
state, so they survive both -- the authority dies, the picture stays.

Each client can then own a surface, and a surface is a MAPPED REGION.
`DISPLAY_SURFACE` (0x69) requests one page for the calling client, maps it
into a window the kernel chooses, mints the caller a capability over it,
and hands back `{base, len, rights, handle}` -- the client DRAWS INTO `base`
with ordinary stores. `DISPLAY_COMPOSE` (0x6a) is the server's alone: it
reads each client's region through the **window the region machine mirrored
into the server's own address space** (same frames, same VA, installed by
`allocate_region_mapping` when the region was requested), blits the tiles
onto the display in slot order, reads its own work back, and answers how
many tiles it composed. That mirror is the cross-address-space window -- no
CR3 switch, no copy -- and it is the same mechanism that made the earlier
capability handover work. A client can only address its own slot: the slot
comes from the kernel's client record, not from arithmetic, and the surface
goes away with the slot.

Two facts had to stop being proof-only for that to work on a plain boot.
`src/experimental/space_registry.rs` is a small table from SESSION id to the
PML4 of the space that session runs in: the 0x84 proof registers its two
processes when it builds their spaces, a display server registers the space
it is running in when it starts serving, and a session's row leaves with its
withdrawal. `src/experimental/region_window.rs` installs the general region
windows over the boot's own frame allocator: a requested region is mapped at
a window of its own, and mirrored into the DISPLAY SERVER's registered space
when that space is known and different -- which is what lets composition read
a client's surface in a boot that never ran the 0x84 proof. When the server
shares the caller's space, no mirror is needed and the same address is the
window. Windows are SLOTS rather than an ever-advancing address: a window's
base comes from its slot, a release clears the slot so its base is handed out
again, and each slot remembers the space its mirror was placed in so the
release removes the mirror from the space that actually has it. That is what
keeps a server that opens and closes surfaces for hours down to the same few
windows.

Surface tiles come from a SECOND table of the same shape, deliberately
separate from the capability machine's region windows: a surface is opened,
drawn into, composed and given back for as long as a server runs, so it must
not spend the same budget as a transferable region -- and on the proof boot
it must not take one of the monotonic window slots the region verdict pins.
`DISPLAY_SURFACE` (0x69) maps the tile from that table and mints the
capability over the mapping the kernel already made, so nothing in the
capability machine owns those frames; `DISPLAY_SURFACE_RELEASE` (0x6c) gives
the record back first, then the capability, then the window itself -- frames,
mirror and slot -- and answers the table's packed live and issued counts, so
a caller can watch the issue count climb while the live count returns to
where it started. A session that withdraws gives its surface window back with
it. `DISPLAY_SPACES` (0x6b) reports the registry as three facts -- how
many sessions are registered, whether the caller is one, whether the server
is -- and never the PML4 addresses themselves.

## How it's organized

```
boot/boot.s          Multiboot2 header, 32->64-bit transition, identity paging
linker.ld             Load-address layout, kernel image symbols
src/
  lib.rs              kernel_main -- the boot sequence, in order
  gdt.rs, idt.rs       GDT/TSS, IDT, CPU exception handlers
  acpi.rs              RSDP validation, RSDT/XSDT enumeration (reclaim support)
  ata.rs               ATA/ATAPI IDE channel interrupts (IRQ14/15)
  pic.rs               8259 PIC remap, timer interrupt
  rtc.rs               CMOS/RTC periodic interrupt (IRQ8)
  keyboard.rs          PS/2 keyboard interrupt (IRQ1) + injection self-test
  multiboot.rs         Multiboot2 info-structure parsing
  memory/
    frame_allocator.rs Physical frames -- allocate + free-list deallocate
    paging.rs           Dynamic page mapping, NX enable
    heap.rs             Kernel heap (#[global_allocator])
    tlb_demo.rs         TLB-invalidation-on-unmap self-test
    guard_demo.rs       Guard-page stack-overflow detection + proof
    kernel_stack.rs     Shared guarded kernel stacks (all live task stacks)
  experimental/         Everything NOT NPS-001/017-grounded -- see its
                         own mod.rs banner before assuming any of it is
                         spec-conformant
tools/qemu_boot_test.sh Automated boot test (real pass/fail exit code)
userprog/                Real, separately-built test executables the
                          kernel loads and runs (not synthetic bytes)
```

## Every claim here is boot-verified, not asserted

Every capability in the table above has an actual transcript in
`IMPLEMENTATION_STATUS.md` from a real `qemu_boot_test.sh` run, most
with an accompanying **negative control** -- a temporary, deliberately
broken build that confirms the check would actually catch the failure
it claims to catch, reverted immediately after. Several negative
controls this session produced results *different* from what was
predicted (failing louder or earlier than expected) -- documented as
they actually happened, not adjusted to match the prediction. Real
bugs found along the way are documented with root cause, not just
"fixed" -- see IMPLEMENTATION_STATUS.md's "Bugs found and fixed"
sections throughout.

## What's honestly still missing

Read `IMPLEMENTATION_STATUS.md`'s "What does NOT exist yet" section in
full before assuming this kernel does something it doesn't. Headlines:
the `ld.so`-grade remainder of dynamic linking (the in-object,
registry-scoped cross-object, AND full-contract halves landed
2026-10-13/14: `GLOB_DAT`/`JUMP_SLOT`/`64` relocations,
DT_HASH/DT_SYMTAB/DT_STRTAB, by-name SysV lookup, a documented
self-first/load-order-resolution registry, enforced `DT_NEEDED`/`DT_SONAME`
dependency contracts, `DT_VERSYM`/`DT_VERDEF`/`DT_VERNEED` versioned
symbol resolution, and trap-based LAZY PLT binding through a genuine
shared service; the seventh round (2026-10-14) additionally closed:
recursive `DT_NEEDED` discovery through a named in-memory catalog
(the storage client, when Phase 8 lands, replaces the catalog's file
entries and the loader's shape stands), `SymbolRegistry::interpose`
interposition overlays beyond load order, weak-version symbol
semantics (`STB_WEAK`/`VER_FLG_WEAK`: tolerated-unresolved resolves
the NULL slot, never a guess), and a readelf CI gate that refuses the
BUILD on fact drift in the embedded .so files; the eighth round
(2026-10-15) additionally closed: DT_GNU_HASH as a real second lookup
mechanism (glibc-style bloom + bucket/chain walk, GNU hash function,
GNU-preferred resolution with DT_HASH kept as the authority for the
symbol count and the GNU table's undefined-symbol exclusion, and the
two walkers' answer equality pinned every boot), per-stage guarded
RSP0 stack ownership (`run_on_fresh_stack`; the shared default is back
to 5 pages,the
deepest stage declares its own), a DEPTH-3 catalog
chain (dep → B → C → D → A, all link-recorded edges,
auto-load count == 3, per-provider marker immediates pinned at each
loaded base, and the depth cap checked by a real negative control),
and the weak VERNEED
flag on a real readelf-verified artifact (built by a checked, gate-
pinned patch step that discloses rather than simulates the toolchain,
and whose idempotence is verified with a real second run), a lazy-
binder typed-refusal negative control (unregistered trampoline page =
typed `UnregisteredTrampoline`, handler panic demonstrated; the
EMPTY-registry branch pinned as typed `ServiceEmpty` at the site of
the chain's first registration), and a
guarded-stack exact-slot reuse mechanism (allocate/release/re-hand-out
byte-identically, guard intact, exact page-count matching proven both
directions, whole-slot absorption for smaller requests (best-fit,
never split — the guard invariant is the reason), and the FIRST LIVE
hand-back proven through the real
teardown site — `AddressSpace::destroy` routes its reclamation through
`kernel_stack::release`, so the ring-3 scheduler's destroyed task F's
RSP0 slot is re-handed out as another live task's stack, boot-proved) —
plus a CI-gate rule pinning the kernel's negative-control scratch
windows against artifact PT_LOAD ranges — and the ninth round
(2026-10-17) closed the GNU OWN-`.plt` lazy protocol itself: the
dependent's REAL linker `.plt`/`.got.plt` machinery (GOT[1] = a
per-object link-map id cookie, GOT[2] = the user-executable resolver
thunk, JUMP_SLOT slots at GNU lazy bias state), the real
cookie/index/caller-ret spill identification, resolution through the
same registry + version contract, and the guided return that drops
only the two spilled words and enters the resolved callee directly,
with one registry serving the 0x88 trap-stub path AND the 0x8B GNU
protocol path, where the same dependent artifact loaded TWICE at
two bases carries two distinct link-map cookies, each bound
EXACTLY once through the one gate, and a THIRD genuinely different
artifact (linked against both providers) carries a MULTI-ENTRY
.plt relocation table under ONE cookie -- two first-use binds,
each resolved by its own index -- and the protocol is OPT-IN PER
LOAD with its own absence pinned: requested on a PLT-LESS GLOB_DAT-
only dependent it is a typed `MalformedDynamicTables` refusal, and
the same artifact loads eagerly with ZERO GNU side effects -- but GNU-`ld.so` resolver internals (a
ring-3-executable resolver body with its own private hash tables,
and symbol merging across unregistered scopes) stay open;
unresolvable requirements are still
refused with typed errors (except the weak NULL-slot rule), never
mis-resolved), and -- the
largest
gap by far --
everything an actual Windows or Android compatibility layer needs on
top of these kernel-level prerequisites: the other ~99.9% of the Win32
API surface (the first twelve functions are in -- see above -- with no
NT system-call layer beneath them), the APK reader and bounded DEX
interpreter that exist today are a foundation only -- not ART, JNI,
an emulator, or Android's framework/Binder surfaces. See `PHASES.md`
(repo root) Phase 5/6 for that scope, stated precisely.

## Governance

This kernel is built against `NPS-001` and `NPS-017` (both `Accepted`)
and the language rule in `ADR-0020` (Rust/C++/C for platform-critical
paths -- this kernel is 100% Rust + hand-written assembly, no Python
anywhere). See `engineering/RFC-0001-nykernel-bringup-plan.md` (repo
root) for the full alignment check, including what remains an honestly
open action item (NPS-007's exact text on the Windows kernel-mode
exclusion boundary, not yet retrievable in this environment).

### Math edge methods (2026-12-28)

`Math.ulp`, `Math.nextUp`, `Math.nextDown` and `Math.nextAfter` now use
software IEEE-754 bit arithmetic for `double` and `float`, including zeros,
infinity, subnormals and maximum finite values. `Math.IEEEremainder` now uses
a software remainder with round-to-nearest-even quotient, tie handling and
infinite divisor behavior.

`userprog/classes_mathedge.dex` (built by `tools/make_mathedge_fixture.py`)
proves 35 cases on every boot: `ulp` for one, zero, max and negative infinity;
`nextUp` and `nextDown` across signs and infinities; double `nextAfter` up,
down, equal, zero and negative; six `IEEEremainder` cases including ties and
an infinite divisor; float `ulp`, `nextUp`, `nextDown` and `nextAfter`.

### String code point methods (2026-12-28)

`String.codePointAt(int)`, `String.codePointBefore(int)`,
`String.codePointCount(int, int)` and `String.offsetByCodePoints(int, int)`
now work over real UTF-16 code units, including surrogate pairs, negative
offsets and Java's string and index bounds exceptions.

`userprog/classes_stringcodepoints.dex` (built by
`tools/make_stringcodepoints_fixture.py`) proves 16 cases on every boot:
ASCII and surrogate code points, low surrogates, last code point,
`codePointBefore` for ASCII and surrogate pairs, empty and surrogate counts,
positive and negative offsets, and catchable
`StringIndexOutOfBoundsException` and `IndexOutOfBoundsException` refusals.

### StringBuilder capacity (2026-12-28)

`java.lang.StringBuilder` now tracks a real character capacity. The default
constructor starts at 16, `StringBuilder(int)` uses the requested capacity,
`StringBuilder(String)` uses the text length plus 16, `capacity()` reports the
current capacity, `ensureCapacity(int)` grows only above the current capacity,
and `trimToSize()` reduces the capacity to the current length.

`userprog/classes_builder10.dex` (built by
`tools/make_builder10_fixture.py`) proves 11 cases on every boot: default
capacity, explicit and zero capacities, string constructor capacity, append
within and beyond capacity, `ensureCapacity` growth and negative request,
`trimToSize`, append after trimming, and catchable
`NegativeArraySizeException` for a negative constructor capacity.

### String indent and translateEscapes (2026-12-28)

`String.indent(int)` now splits lines on `\n`, `\r` and `\r\n`, normalizes
them to `\n`, adds spaces for positive counts, removes up to the requested
Java whitespace characters for negative counts, handles `Integer.MIN_VALUE`
and suffixes every non-empty result with a line feed. `String.translateEscapes()`
now translates `\b`, `\t`, `\n`, `\f`, `\r`, `\s`, quotes, backslash, octal
escapes and line continuations, and rejects malformed escapes with
`IllegalArgumentException`.

`userprog/classes_stringindent.dex` (built by
`tools/make_stringindent_fixture.py`) proves 20 cases on every boot: positive,
zero, negative and minimum indentation, CR/LF/CRLF normalization, blank and
empty lines, tab removal, all supported escape forms, octal limits, line
continuation, mixed text, empty input and three malformed escape refusals.

### String stripIndent (2026-12-28)

`String.stripIndent()` now removes the common leading Java whitespace from
every non-blank line when the string does not end with a line terminator.
It trims trailing whitespace on each line, turns blank lines into empty lines,
normalizes CR, LF and CRLF to `\n`, and preserves a trailing line terminator
without adding one when the input has none.

`userprog/classes_stringstripindent.dex` (built by
`tools/make_stringstripindent_fixture.py`) proves 18 cases on every boot,
including mixed tabs and spaces, blank lines, trailing whitespace, line ending
normalization, all-blank input, empty input and single-line input.

### String format and formatted (2026-12-29)

`String.format(String, Object[])` and `String.formatted(Object[])` now build
real strings from the format text and the argument array. They support the
conversions `%s`, `%S`, `%b`, `%B`, `%d`, `%o`, `%x`, `%X`, `%n` and `%%`, the
flags `-`, `+`, space, `0`, `,`, `(` and `#`, width, precision for `%s`,
argument index `n$` and the `<` previous-argument flag. Conversion characters
that are not implemented (floating point, date/time, hash codes), a missing
argument, a wrong argument type and malformed format text raise a catchable
`IllegalArgumentException`. A null format string or argument array raises
`NullPointerException`. The `Locale` overload is not implemented.

`userprog/classes_stringformat.dex` (built by
`tools/make_stringformat_fixture.py`) proves 27 cases on every boot: string
and boxed argument formatting, null values, booleans, uppercase forms,
negative and signed integers, zero padding, left justification, precision,
grouping, parentheses, long values, hex, octal, percent and newline literals,
argument index reuse, `String.formatted(Object[])`, and seven typed refusals.

### Character class (2026-12-29)

`java.lang.Character` now implements real Unicode character operations over
generated Unicode 15.0.0 tables (`src/experimental/char_map.rs`, built by
`tools/make_char_map.py`). It supports `isLetter`, `isDigit`,
`isLetterOrDigit`, `isUpperCase`, `isLowerCase`, `isSpaceChar`,
`isWhitespace`, `isISOControl`, `isHighSurrogate`, `isLowSurrogate`,
`isSurrogate`, `isSurrogatePair`, `isSupplementaryCodePoint`,
`isValidCodePoint`, `charCount`, `toCodePoint`, `toUpperCase`, `toLowerCase`,
`reverseBytes`, `digit`, `forDigit`, `getNumericValue`, `compare`, `hashCode`,
`toString`, and the boxed wrapper `valueOf`, `charValue`, `toString`,
`equals`, `compareTo` and `hashCode`. `toUpperCase(char)` and
`toLowerCase(char)` keep multi-unit expansions unchanged. The `int` overloads,
`isTitleCase`, `isDefined`, `getType` and the public type constants are proved
by the extras fixture below. `isAlphabetic` is implemented and proved by the
alphabetic fixture below.

`userprog/classes_character.dex` (built by
`tools/make_character_fixture.py`) proves 71 cases on every boot: Unicode
letters, digits and spacing classes, Java whitespace, control units, surrogate
and code point helpers, one-unit case mapping, `reverseBytes`, radix digit
conversion, numeric values, comparison differences, string and hash results,
and the boxed `Character` wrapper.

### Character extras (2026-12-29)

`java.lang.Character` now also supports the `int` classification overloads
with Java's `IllegalArgumentException` on code points outside the Unicode
range, `isTitleCase`, `isDefined`, `getType`, `toUpperCase(int)`,
`toLowerCase(int)`, and reads the public static fields `MIN_RADIX`,
`MAX_RADIX`, `MIN_CODE_POINT`, `MAX_CODE_POINT`,
`MIN_SUPPLEMENTARY_CODE_POINT`, the surrogate bounds, `SIZE`, `BYTES` and the
30 general-category type constants through `sget`. The generated Unicode table
now also holds titlecase ranges, assigned ranges and the general-category
type map, and the `Alphabetic` property is stored in
`tools/alphabetic_ranges.txt`, extracted from Unicode 15.0.0
`DerivedCoreProperties.txt`.

`userprog/classes_character2.dex` (built by
`tools/make_character2_fixture.py`) proves 36 cases on every boot: int
classification overloads, titlecase and defined checks, `getType` across ten
categories, supplementary int case mapping, five invalid code point refusals
caught as `IllegalArgumentException`, and nine static constant reads.

### Character isAlphabetic (2026-12-29)

`Character.isAlphabetic(int)` now reads the real Unicode `Alphabetic` property
from 732 ranges in `tools/alphabetic_ranges.txt`, extracted from the Unicode
15.0.0 `DerivedCoreProperties.txt` file. Letters, letter numbers and
`Other_Alphabetic` combining marks are accepted. An int outside the Unicode
range raises a catchable `IllegalArgumentException`.

`userprog/classes_character3.dex` (built by
`tools/make_character3_fixture.py`) proves 8 cases on every boot: an ASCII
letter, a digit, Han, a letter number, an `Other_Alphabetic` combining mark, a
non-alphabetic combining mark, a supplementary letter and an invalid code
point refusal.

### String regex methods (2026-12-29)

`String.matches`, `String.replaceAll`, `String.replaceFirst` and both
`String.split(String)` and `String.split(String, int)` now use a bounded
backtracking regex engine in `src/experimental/regex.rs`. It supports
literals, `.`, `^`, `$`, character classes with ranges and negation, the
ASCII predefined classes `\d \D \w \W \s \S`, escapes `\t \n \r \f \e
\a \xhh` and escaped punctuation, capturing groups, non-capturing groups
`(?:...)`, alternation, greedy and lazy quantifiers `* + ? {m} {m,} {m,n}`,
and word boundaries `\b \B`. Lookahead, lookbehind, backreferences and named
groups are described in the next regex section. Replacements support `$n`
group references, `${name}` named group references and backslash escapes.
Split follows Java's trailing-empty removal and limit rules. Unsupported
constructs (unknown escapes, malformed groups or ranges, variable-width
lookbehind) and invalid group references throw a
catchable
`IllegalArgumentException`. A null string or pattern throws
`NullPointerException`. Matching uses Unicode code points decoded from UTF-16
and Java's default pattern flags.

`userprog/classes_regex.dex` (built by `tools/make_regex_fixture.py`) proves
54 cases on every boot: 26 full-match checks, 10 replacement checks including
groups and lazy quantifiers, 12 split checks including limits and empty
pieces, and 6 refusals caught as `IllegalArgumentException` or
`NullPointerException`.

### String format with Locale (2026-12-29)

`String.format(Locale, String, Object[])` now works. The locale is used for
`%S` upper-case conversion through the existing locale case tables. The `,`
grouping flag works for the root and English locales; other locales throw a
catchable `IllegalArgumentException` instead of printing the wrong separator.
A null locale or null format string throws `NullPointerException`. The existing
`String.format(String, Object[])` and `String.formatted(Object[])` paths keep
the root rules.

`userprog/classes_formatlocale.dex` (built by
`tools/make_formatlocale_fixture.py`) proves 12 cases on every boot: root,
English, German and Turkish locales, grouping with comma, width and argument
order, the unchanged `formatted` path, and three catchable refusals.

### Character mirroring, ideographs and directionality (2026-12-30)

`Character.isMirrored(char/int)`, `Character.isIdeographic(int)` and
`Character.getDirectionality(char/int)` now use real Unicode 15.0.0 data:
`Bidi_Mirrored` and `Ideographic` ranges from `PropList.txt` and
`DerivedBinaryProperties.txt`, and the full `Bidi_Class` directionality table
from `DerivedBidiClass.txt` (including the default classes for unassigned code
points and the four isolate classes 19..22). The 23 `DIRECTIONALITY_*` byte
constants are served by the static bridge, and static field reads of external
byte/short/char/boolean constants now consult the bridge too. Invalid code
points return false or `DIRECTIONALITY_UNDEFINED`, matching Java's undefined
character data.

`userprog/classes_character4.dex` (built by
`tools/make_character4_fixture.py`) proves 41 cases on every boot: mirrored
brackets, a non-mirrored letter, a supplementary mirrored code point, the
invalid int refusal, Han and ideographic mark checks, all 23 directionality
values through the char overload, three int overload checks and six
`DIRECTIONALITY_*` constant reads.

### Character identifier classification (2026-12-30)

`Character.isJavaIdentifierStart/Part`, `Character.isUnicodeIdentifierStart/Part`,
`Character.isIdentifierIgnorable` and the deprecated `isJavaLetter`/
`isJavaLetterOrDigit` aliases now work for `char` and `int` overloads. Java
identifier rules use the Unicode general categories (letters, letter numbers,
currency symbols, connector punctuation, decimal digits, spacing and
non-spacing marks, and format characters); enclosing marks are not included,
matching OpenJDK. Unicode identifier rules use the Unicode 15.0.0 `ID_Start`
and `ID_Continue` properties from `DerivedCoreProperties.txt`, with Java's
U+2E2F backward-compatibility exception and ignorable controls. Invalid code
points return false instead of throwing.

`userprog/classes_character5.dex` (built by
`tools/make_character5_fixture.py`) proves 60 cases on every boot across the
five methods, both deprecated aliases, and `char`/`int` overloads, including
supplementary code points, combining spacing/non-spacing/enclosing marks,
control ranges, format characters, `Other_ID_Start` and `Other_ID_Continue`.

### Character code-point construction and CharSequence helpers (2026-12-30)

`Character.isBmpCodePoint(int)`, `Character.highSurrogate(int)`,
`Character.lowSurrogate(int)` and both `Character.toChars` overloads
(`toChars(int)` and `toChars(int, char[], int)`) now work. The one-argument
form returns a real `char[]` with one BMP unit or the surrogate pair for a
supplementary code point; invalid code points throw a catchable
`IllegalArgumentException`. The array form writes into `dst`, returns 1 or 2,
and throws catchable `NullPointerException` or
`ArrayIndexOutOfBoundsException` for a null array or a destination range that
cannot hold the result. `Character.codePointAt/Before(CharSequence, int)`,
`Character.codePointCount(CharSequence, int, int)` and
`Character.offsetByCodePoints(CharSequence, int, int)` now decode real UTF-16
units from a `String` or `StringBuilder`, count surrogate pairs as one code
point, and throw catchable `NullPointerException` or
`IndexOutOfBoundsException` for null or out-of-range arguments.

`userprog/classes_character6.dex` (built by
`tools/make_character6_fixture.py`) proves 60 cases on every boot: BMP and
supplementary surrogate values, `toChars` array lengths/contents and both
`char[]` writes, code point access before/after surrogate pairs, counts and
offsets over `String` and `StringBuilder`, and the typed refusals.

### Regex lookaround, backreferences and named groups (2026-12-30)

`String.matches`, `String.replaceAll` and `String.replaceFirst` now also
support positive and negative lookahead `(?=...)` `(?!...)`, fixed-width
positive and negative lookbehind `(?<=...)` `(?<!...)`, numbered
backreferences `\1`..`\9`, named groups `(?<name>...)`, named
backreferences `\k<name>`, and `$n` and `${name}` replacement references.
Captures inside positive lookaround are kept for later use and replacement.
Variable-width lookbehind, wildcard lookbehind, duplicate or invalid group
names, unknown group names and out-of-range backreferences still throw a
catchable `IllegalArgumentException` instead of guessing. The
`classes_regex.dex` fixture keeps 54 cases; its two old lookaround refusal
cases now check variable-width lookbehind and an undefined group reference.

`userprog/classes_regex2.dex` (built by `tools/make_regex2_fixture.py`) proves
51 cases on every boot: 27 full-match checks for lookahead, lookbehind,
numbered and named backreferences, 15 replacement checks including capture
groups inside lookaround and `${name}` references, and 9 catchable refusals.

### Regex flags and anchors (2026-12-30)

`String.matches`, `String.replaceAll`, `String.replaceFirst` and `String.split`
now support the inline regex flags `(?i)` case-insensitive (ASCII letters only
unless `(?u)` is also set), `(?m)` multiline `^`/`$`, `(?s)` dot-all,
`(?x)` comments mode and `(?u)` Unicode case folding, scoped forms such as
`(?i:...)`, and negation such as `(?-i)`. Flags apply to the rest of the enclosing group, do not leak out of a
group, and apply to literals, character-class ranges and backreferences. The
`(?U)` and `(?d)` flags are supported, unknown flags and malformed flag groups
throw a catchable `IllegalArgumentException`. The anchors `\A` (start of input),
`\z` (end of input) and `\Z` (end of input or before the final line
terminator) now follow Java rules; they no longer all act as end of input.

`userprog/classes_regex3.dex` (built by `tools/make_regex3_fixture.py`) proves
50 cases on every boot: 31 full-match checks for flags, scoping and flag
interaction with lookaround, classes, named groups and backreferences, 13
replacement checks including multiline anchors and `\A` `\z` `\Z`, and 6
catchable refusals.

### String.lines() and join(CharSequence, Iterable) (2026-12-31)

`String.lines()` now splits real UTF-16 text on `\n`, `\r` and `\r\n` with
Java's trailing-empty-line rule and returns a synthetic
`java.util.stream.Stream` handle. Stream supports `count()`, `toList()`,
`iterator()` and `forEach(Consumer)` with real callbacks into DEX classes;
`toList()` returns a synthetic `java.util.List` handle that supports `size()`,
`isEmpty()`, `get(int)` (catchable `IndexOutOfBoundsException`), `contains`,
`iterator()` and `toString()`; the iterator supports `hasNext()` and `next()`
(catchable `NoSuchElementException`). Stream also supports `filter(Predicate)`,
`map(Function)`, `toArray()`, `limit(long)`, `skip(long)`,
`anyMatch(Predicate)`, `allMatch(Predicate)`, `noneMatch(Predicate)`,
`sorted()`, `sorted(Comparator)`, `distinct()`, `flatMap(Function)` and
`collect(Collector)` with `Collectors.toList()`, `Collectors.toSet()` and the
three `Collectors.joining(...)` overloads, with real callbacks into DEX
classes and short-circuit evaluation. Other
Stream/List/Iterator methods throw a catchable `UnsupportedOperationException`;
unimplemented stream pipeline operations are not faked. `String.join(CharSequence, Iterable)` calls `iterator()`, `hasNext()`
and `next()` on a real DEX object that implements the interface (and a null
element appends the text `null`). The array form of `String.join` was also
corrected to append `null` for a null element instead of throwing, and
`classes_strjoin.dex` was updated to prove that result.

`userprog/classes_strlines.dex` (built by `tools/make_strlines_fixture.py`)
proves 27 cases on every boot: line splitting for LF/CRLF/CR, empty, trailing
and missing final newlines; Stream count, toList size/get/isEmpty/contains and
toString; iterator hasNext/next/end and refused remove; List.get out-of-range
and List.add refusals; `forEach` callback execution and null-consumer refusal;
and Iterable join for basic, empty, null-element, null-delimiter,
null-elements and repeated-iteration cases, using real `ArrayIterable`,
`ArrayIterator` and `Collector` classes declared with instance/static fields,
interfaces and constructors.

### Regex Unicode case flag (2026-12-31)

`(?u)` (`UNICODE_CASE`) now works in inline, scoped and negated forms. Without
`(?i)`, `(?u)` has no effect, as in Java. With `(?i)` it replaces ASCII-only
folding by Unicode simple case folding for literals, character-class ranges,
lookaround and backreferences: one code point folds to one code point using
the existing Unicode case tables, so `Ä`/`ä`, `Σ`/`σ`/`ς`, Cyrillic pairs and
the Kelvin sign match, while non-ASCII pairs still fail under `(?i)` alone.
`(?U)` (`UNICODE_CHARACTER_CLASS`) and `(?d)` (`UNIX_LINES`) are now
implemented; the old `classes_regex3.dex` refusal cases now use unknown flags
`flagUnknownUpper` and `flagScopedUnknown`.

`userprog/classes_regex4.dex` (built by `tools/make_regex4_fixture.py`) proves
26 cases on every boot: Unicode literal folding and ASCII-only misses, Greek
and Cyrillic pairs, Kelvin sign, Unicode class ranges with ASCII miss, negated
and scoped `u` flags, Unicode lookahead and named backreference matches, exact
`(?u)`-only behavior, 3 Unicode replacements with captured-group expansion,
and 3 catchable refusals (two unknown flags and an unclosed `(?iu`).

### Character.getName(int) algorithmic names (2026-12-31)

`Character.getName(int)` now returns Java's algorithmic names for the ranges
that Java derives without a name table: Hangul syllables (L/V/T composition),
CJK unified ideographs (BMP and supplementary planes), CJK compatibility
ideographs, Tangut components (decimal `TANGUT COMPONENT-001`..`768`), Khitan
small script characters and Nushu characters. A code point outside these
ranges throws a catchable `UnsupportedOperationException`; an invalid code
point (below 0 or above `0x10FFFF`) throws a catchable
`IllegalArgumentException`. Explicit names for other scripts still need a
real Unicode name table, so they are refused instead of guessed.

`userprog/classes_character7.dex` (built by `tools/make_character7_fixture.py`)
proves 25 cases on every boot: four Hangul syllables, CJK unified and
compatibility start/middle/end cases across BMP and supplementary planes,
the three Tangut component boundaries, Khitan and Nushu boundaries, and
catchable refusals for Latin text, the unassigned Hangul gap and invalid code
points.

### Character char[] code-point overloads (2026-12-31)

`Character.codePointAt(char[], int)`, `Character.codePointAt(char[], int, int)`,
`Character.codePointBefore(char[], int)`, `Character.codePointBefore(char[], int, int)`,
`Character.codePointCount(char[], int, int)` and
`Character.offsetByCodePoints(char[], int, int, int, int)` now decode the real
`char[]` array handle. They cover surrogate pairs, exclusive limits and
subarray starts, and throw catchable `NullPointerException` or
`IndexOutOfBoundsException` for null arrays and invalid ranges.

`userprog/classes_character8.dex` (built by
`tools/make_character8_fixture.py`) proves 41 cases on every boot: BMP and
supplementary `codePointAt` with and without a limit, `codePointBefore` with
and without a start index, `codePointCount` ranges including split surrogate
pairs and empty ranges, `offsetByCodePoints` forward/backward and inside a
subarray, and the typed refusals.

### String and StringBuilder IntStream (2026-12-31)

`String.chars()`, `String.codePoints()`, `StringBuilder.chars()` and
`StringBuilder.codePoints()` now return a synthetic
`java.util.stream.IntStream`. The stream supports `count()`, `sum()`,
`toArray()`, `forEach(IntConsumer)` and `iterator()`. The iterator is a
`java.util.PrimitiveIterator.OfInt` that supports `hasNext()` and
`nextInt()`, and refuses `remove()` with a catchable
`UnsupportedOperationException`. `chars()` yields UTF-16 code units and
`codePoints()` yields Unicode code points, including surrogate pairs.
Stream methods that are not implemented yet throw a catchable
`UnsupportedOperationException`; they do not return fake data.

`userprog/classes_intstream.dex` (built by
`tools/make_intstream_fixture.py`) proves 38 cases on every boot: plain,
empty and surrogate text for both `String` and `StringBuilder`, `count`,
`sum`, `toArray` length and elements, `forEach` with a real `IntConsumer`
and a null-consumer refusal, iterator traversal and end checks, `remove`
refusal, and one catchable refusal of an unimplemented stream method.

### Regex Unicode character class and UNIX_LINES flags (2026-12-31)

`(?U)` (`UNICODE_CHARACTER_CLASS`) now works in inline, scoped and negated
forms. It makes `\d` match any Unicode decimal digit, `\w` match Unicode
alphabetic characters, marks, decimal digits, connector punctuation and the
ZWNJ/ZWJ joiners, `\s` match Unicode white space, and `\b`/`\B` use the
same Unicode word definition. `(?U)` also implies `(?u)` Unicode case folding.
`(?d)` (`UNIX_LINES`) now makes only `\n` a line terminator for `.`, `^`,
`$` and `\Z`, so `\r`, `\u0085`, `\u2028` and `\u2029` are literal
characters and line boundaries only follow `\n`. Both flags support scoped
and negated forms. Unknown flags still throw a catchable
`IllegalArgumentException`.

`userprog/classes_regex5.dex` (built by `tools/make_regex5_fixture.py`)
proves 36 cases on every boot: Unicode digit, word, space, mark, connector
and joiner matches with ASCII-only misses, implied Unicode case, scoped and
negated `U`, dot matching or skipping terminators with and without `d`,
multiline `^`/`$` replacement boundaries on CR/LF/NEL/LS text, `\Z` behavior
with and without `d`, and 2 catchable refusals for unknown and unclosed flags.

### Stream pipeline operations (2027-01-01)

The synthetic `java.util.stream.Stream` now supports `filter(Predicate)`,
`map(Function)`, `toArray()`, `limit(long)`, `skip(long)`, `anyMatch(Predicate)`,
`allMatch(Predicate)` and `noneMatch(Predicate)`. Callbacks call the real DEX
methods `test(Object)` and `apply(Object)`. The match methods stop early when
the result is known. A null predicate or function throws a catchable
`NullPointerException`, and a negative `limit` or `skip` count throws a
catchable `IllegalArgumentException`. Methods not implemented yet, such as
`iterator()` and `parallel()`, still throw a catchable
`UnsupportedOperationException`.

`userprog/classes_streampipeline.dex` (built by
`tools/make_streampipeline_fixture.py`) proves 49 cases on every boot: filter
and map results through `toList().toString()`, chained pipelines,
`toArray()` length and elements, empty streams, the three match methods with
true/false results and callback call counts for short-circuit proofs,
`limit`/`skip` boundaries and combinations, and catchable refusals for null
arguments, negative counts and unimplemented methods.

### Stream sorted and distinct (2027-01-01)

The synthetic `java.util.stream.Stream` now supports `sorted()` (natural
UTF-16 order of String elements, stable), `sorted(Comparator)` (calls the
real DEX `compare(Object, Object)` method) and `distinct()` (keeps the first
occurrence in encounter order, comparing String content and handles). A null
element in `sorted()` or a null comparator throws a catchable
`NullPointerException`; a non-text element in `sorted()` throws a catchable
`ClassCastException`. Both methods return a new synthetic Stream, so they
chain with `filter`, `map`, `limit`, `skip` and the match methods.

`userprog/classes_streamsort.dex` (built by
`tools/make_streamsort_fixture.py`) proves 34 cases on every boot: natural
sorting (duplicates, empty, single, case, prefix and accent order), count
and filter/map/limit/skip composition, encounter-order distinct with
duplicates and null items, `distinct` after filter/map, reverse
`sorted(Comparator)` with a real DEX `RevCmp` class calling
`String.compareTo`, comparator composition with map and limit, and
catchable refusals for a null comparator and a null element.

### Stream flatMap and collect (2027-01-01)

The synthetic `java.util.stream.Stream` now supports `flatMap(Function)`: it
calls the real DEX `apply(Object)` method on each element, expects a Stream
result and joins the items in encounter order. A null mapped Stream counts
as an empty Stream, as Java defines. A null function throws a catchable
`NullPointerException`; a non-Stream result throws a catchable
`ClassCastException`.

`collect(Collector)` accepts the collector handles made by
`Collectors.toList()`, `Collectors.toSet()` and `Collectors.joining()`,
`joining(CharSequence)` and `joining(CharSequence, CharSequence, CharSequence)`.
`toList()` returns a synthetic `java.util.List`; `toSet()` returns a synthetic
`java.util.Set` that keeps the first occurrence of each element in encounter
order and supports `size()`, `isEmpty()`, `contains()`, `iterator()` and
`toString()`. `joining` returns one String, inserts the delimiter between
elements, adds the prefix and suffix, and writes a null element as `null`.
A null collector or null joining part throws a catchable
`NullPointerException`. A handle that is not a collector throws a catchable
`ClassCastException`; other `Collectors` factories throw a catchable
`UnsupportedOperationException`.

`userprog/classes_streamcollect.dex` (built by
`tools/make_streamcollect_fixture.py`) proves 41 cases on every boot:
`flatMap` with a real DEX `SplitFn` function (split, empty, single, count,
filter/map/sorted/distinct/limit/skip composition, chained `flatMap`, map
then `flatMap`, null mapped Stream), all three `collect` targets with empty,
filter, sorted, map, distinct and `flatMap` inputs, set deduplication and
size, the three `joining` overloads with empty and null elements, and
catchable refusals for a null function, a non-Stream result, a null
collector, a non-collector, a null joining delimiter or affix and an unknown
`Collectors` factory.

### Stream terminal operations and Optional (2027-01-02)

The synthetic `java.util.stream.Stream` now supports `peek(Consumer)`,
`findFirst()`, `findAny()`, `min(Comparator)`, `max(Comparator)` and both
`reduce()` overloads. `peek` calls the real DEX `accept(Object)` method on
each element and returns a new Stream with the same items. `findFirst` and
`findAny` return a synthetic `java.util.Optional` with the first item, or an
empty Optional when the Stream is empty. `min` and `max` call the real DEX
`compare(Object, Object)` method and return an Optional with the smallest or
largest item, or an empty Optional when the Stream is empty. `reduce(identity,
op)` calls `apply(Object, Object)` from left to right, starting with the
identity, and returns the final value. `reduce(op)` returns an Optional with
the first item for a one-item Stream, an empty Optional for an empty Stream,
and the left-fold result otherwise. A null consumer, comparator or operator
throws a catchable `NullPointerException`; a non-interface callback throws a
catchable `ClassCastException`.

The synthetic `java.util.Optional` handle supports `isPresent()`, `isEmpty()`,
`get()` (empty throws a catchable `NoSuchElementException`), `orElse(Object)`
and `toString()` (`Optional[x]` or `Optional.empty`). Other Optional methods
throw a catchable `UnsupportedOperationException`.

`userprog/classes_streamterminal.dex` (built by
`tools/make_streamterminal_fixture.py`) proves 44 cases on every boot:
`findFirst` and `findAny` with present, empty, after filter, after map and
after sort input; `min` and `max` with a real DEX `AscCmp` comparator
(task order, single item, duplicates, empty); both `reduce` overloads with a
real DEX `ConcatOp` operator (identity, empty, single, order, two items,
after filter, after map); `peek` call counts, match counts, empty stream,
with `toList` and with `filter`; and catchable refusals for a null comparator,
a null operator, a null consumer, a null reduced item and calling `get` on an
empty Optional.

### Optional factories and transforms (2027-01-02)

The synthetic `java.util.Optional` handle now has the static factories
`Optional.of(Object)`, `Optional.ofNullable(Object)` and `Optional.empty()`,
and the instance methods `map(Function)`, `filter(Predicate)`,
`flatMap(Function)`, `ifPresent(Consumer)`, `ifPresentOrElse(Consumer,
Runnable)`, `orElseGet(Supplier)`, both `orElseThrow()` overloads,
`equals(Object)` and `hashCode()`. `map`, `filter` and `flatMap` call the real
DEX `apply(Object)` and `test(Object)` methods. `Optional.of(null)` throws a
catchable `NullPointerException`; `ofNullable(null)` and `empty()` return an
empty Optional. A null function, predicate, consumer, supplier or action
throws a catchable `NullPointerException` on the branch that uses it. A
non-interface callback or a `flatMap` result that is not an Optional throws a
catchable `ClassCastException`; a `flatMap` function that returns null throws
a catchable `NullPointerException`. `orElseThrow()` on an empty Optional
throws a catchable `NoSuchElementException`; `orElseThrow(Supplier)` throws
the exception object the supplier returns. `equals` compares presence and
String content (or calls `equals` on a DEX object); `hashCode` returns 0 for
an empty Optional and the UTF-16 String hash for a present text value.

`userprog/classes_optional.dex` (built by `tools/make_optional_fixture.py`)
proves 57 cases on every boot: the three factories, present/empty flags and
`toString()`, `map`, `filter` and `flatMap` with real DEX callbacks (empty,
single, chained, map-to-null and flatMap-to-non-Optional refusals), `ifPresent`
and `ifPresentOrElse` call counts with a Consumer and a Runnable, `orElseGet`
with a real DEX Supplier, both `orElseThrow` overloads including a Supplier
that returns a real DEX exception object, `equals` and `hashCode`, and
catchable refusals for null arguments.

### Stream factories and Optional.stream (2027-01-02)

The synthetic `java.util.stream.Stream` now has the static factories
`Stream.empty()`, `Stream.of(Object)`, `Stream.of(Object[])`,
`Stream.ofNullable(Object)` and `Stream.concat(Stream, Stream)`. The varargs
form takes the elements from the real DEX `Object[]` array in order. A null
array or null Stream argument throws a catchable `NullPointerException`; a
non-Stream argument to `concat` throws a catchable `ClassCastException`. A
null element in `Stream.of` is allowed, as Java defines. The synthetic
`java.util.Optional` now also has `stream()`, which returns a Stream with the
present item or an empty Stream, so the Stream factories and pipeline
operations compose with Optional.

`userprog/classes_streamfactory.dex` (built by
`tools/make_streamfactory_fixture.py`) proves 35 cases on every boot: empty,
single, varargs and nullable factory counts and `toList().toString()`, a null
single element, factory pipelines through filter, map, flatMap, sorted,
distinct and findFirst, `concat` with left, right and both empty, null and
non-Stream refusals, and `Optional.stream()` with empty and present input
through count, `toList`, findFirst, map, filter and concat.

