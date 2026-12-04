# Release 1-71 import — port manifest

This directory is the **in-tree copy of the shell and device stack from
`nyrqis-release-1-71`**, imported so the merge is one repository instead of
two folders. It is source-of-record for what the release built. Most of it is
staged; two files are **compiled by our kernel right now** (`shell/src/ui.rs`
and `shell/src/font_data.rs`, via `#[path]` in `src/lib.rs` — no copy, so the
host checker and the kernel render the same source). Every file below is
listed with its port status, and the measured ABI gap that blocks the rest is
in the last section.

Provenance, so the copy can be re-derived rather than trusted:

- upstream: `nyrqis-release-1-71/nyrqis-release-1-71/nykernel-package-source.zip`
- zip SHA-256: `466dd8dbf5c4d71121e377df2aecf3685ed2f24dfcdecdf94d1004bb97979233`
  (the release's own `SHA256SUMS`)
- imported 2026-11-02; 46 files, 796 KiB; binaries (`*.iso`, `target/`) are
  deliberately not imported.

## Status

| Imported path | Port status | Where it lives now / what is missing |
|---|---|---|
| `src/experimental/framebuffer.rs` | **ported** | `src/devices/framebuffer.rs` (owned by the autoloader, not a demo), plus the Multiboot2 tag-8 decoder in `src/multiboot.rs` and the header request in `boot/boot.s` |
| `src/experimental/pci.rs` | **ported** | `src/devices/pci.rs`, widened from the USB-controller mask to the inventory the autoloader reports |
| `src/experimental/input.rs` | **ported (kernel half)** | `src/ps2_aux.rs`: i8042 aux enable, IRQ12 handler (vector 0x2C, cascade unmasked), 3-byte packet assembler with signed deltas and button bits, device-ID/ACK protocol-word handling, and a boot self-test. Measured on QEMU: `ps2-aux input bound`, device id 0x00, reply bytes delivered by IRQ12. Two defects found while porting, both recorded in the module: the polled setup sequence lost its replies to the IRQ1 keyboard handler until it ran with interrupts off, and `0xFA` (bit 3 set) was being assembled as a packet start. The release's *decoders* stay in user space (`ps2dec.inc`), so nothing is delivered to a shell yet |
| `src/experimental/usb.rs`, `xhci.rs` | staged | USB HID pointer; the autoloader reports `usb-hid unbound` on machines that have a controller, rather than pretending |
| `src/experimental/syscall_demo.rs` | **partly ported** — still **blocking** for a session | the `int 0x84` gate (`src/service84.rs`, DPL 3) serves NINE answers this kernel owns — `INPUT_STATE` (0x40), `GFX_MODE` (0x41), the pointer-taking `GFX_MODE_INTO` (0x42, `memory::paging::user_range_ok` refuses anything not PRESENT\|USER_ACCESSIBLE\|WRITABLE before the kernel writes), the proof's read-back `PROOF_DONE` (0x43), the first process-side answer `PROCESS_SELF` (0x44, `experimental::scheduler::current_task()`), the IPC rows `IPC_SEND` (0x45) / `IPC_RECV` (0x46) through `experimental::ipc`'s real mailbox primitive (the `(sender, seq)` message body plus, since 2026-11-06, the release's payload dials — `SEND(a0, buf=a1, len=a2)` with the bytes kernel-validated and COPIED into the mailbox, bounded at 64, and `RECV(idx, buf=a1, buflen>=64)` answering the byte count; transfer tokens and rights are still REFUSED `EINVAL` rather than half-served; blocking RECV is SERVED for its instant half and parks for its parked half when the caller has a schedulable session home, refusing `EAGAIN` by name otherwise; an empty-vs-nonexistent endpoint is distinguishable: `ENODATA` vs `ENOENT`), and the capability rows `CAP_SEND` (0x47) / `CAP_RECV` (0x48, whose `r8` is now the release's second return register expressed as an OUT-POINTER for a transferred capability's handle) through `experimental::caps` — the release's ENDPOINT capability half (per-holder tables, SEND through a HANDLE of the caller's own table, kernel-copied bounded payloads, attenuation-only transfer in the dedicated field, O(1) generation revocation, every check before any queue touch), with the caller's identity being its scheduler task (un-sessioned ring-3 callers share task 0's table until the session machine lands — documented, not hidden) — with every unported call refused as `-ENOSYS` rather than answered with zeroes, and the entry stub passes the release's FULL five-argument ABI (rdi/rsi/rdx/r10/r8 into dispatch). The numbers are deliberately in the surface's OWN range `0x40..`: the release's ledger spans `0..28` contiguously, and the FIRST version's numbering collided at every served call — a release-typed program's `yield` (0) would have been ANSWERED with `INPUT_STATE` instead of refused; `tools/check_svc84_ledger.py` (runs in build.sh) pins disjointness and proof coverage. plus the release's CALL/REPLY pair `CAP_CALL` (0x4a) / `CAP_REPLY` (0x4b), which serve the REPLY capability kind: a call queues its request carrying a kernel-minted, one-shot, SEND-only reply capability naming the caller, the receiver answers once through the handle RECV installed for it, and the answer lands at the caller's own endpoint; the second use of the handle is `EBADF` and a wrong-kind handle is `EACCES`. The pair's BLOCKING dial is served too: given an answer buffer the caller PARKS mid-call (the release's call + wait) until the server answers, and a boot proof runs the exchange between two DISTINCT sessions/tasks, so the call crosses tables in both directions rather than looping inside one. and the shared-memory kind `CAP_SHM` (0x4c), which reports the geometry of a region the KERNEL mapped (base, length, rights out of the holder's own capability) -- a ring-3 proof reads a sentinel the kernel wrote before the transition, writes its own value through the same frames, and the kernel's read-back finds it, so the two rings genuinely share one page. Since 2026-11-09 the resource kinds are served too: BlockDevice, IoPort and FrameBuffer are kernel-minted windows (sector / port / scan-out-row ranges) that only narrow, and 0x54 DEVICE_INFO reports the kind code and window to ring 3; badges (0x51), notify (0x52/0x53), the NPS-007 container admission policy, blocking RECV and spawn are ported, with the I/O-port and framebuffer DATA PLANES served (0x55/0x56 port in/out, 0x57/0x58 pixel read/write, authority checked before the hardware is touched); the block device's sector data plane is served as 0x59 BLOCK_READ -- one logical sector via the ATAPI packet path (or LBA28 for ATA), after kind/READ/window checks; the registers they need (rdi/rsi/rdx/r10/r8) are already passed |
| `src/experimental/capability.rs` | **partly ported** — the endpoint half, the Input kind, the Reply kind and the SharedMem kind are `src/experimental/caps.rs` (kernel-owned handle tables over scheduler task ids; the kernel-side self-test proves every ported clause positive AND negative on a multi-holder system, and the `0x84` proof boots ring-3 processes that send/receive a payload by HANDLE, call/reply through a one-shot reply capability, and request/map/close a region across the gate, handing one of those regions to the other process through the transfer field) Badges and notify are ported too (2026-11-09): `badge` mints a one-time immutable tag on an endpoint capability that every message sent through the copy carries (`Message.badge`), and `notify`/`take_notify` are the release's payload-free signal word (OR-ed by senders, cleared by the owner, never queued). Both are served through the gate as 0x51/0x52/0x53 and exercised ring-3. The resource kinds are ported too (2026-11-09): `BlockDevice`, `IoPort` and `FrameBuffer` carry `[lo,hi)` windows (sectors / ports / scan-out rows) that `narrow_device` can only shrink, the kernel alone mints them, and 0x54 `DEVICE_INFO` reports kind code + window -- the ring-3 proof reads block/port/framebuffer answers and their refusals. Containers (NPS-007 §3) enforce an admission mask and member quota at delivery (`Contained`), with root id 0 admitting all. The I/O-port and framebuffer data planes are served too (2026-11-09): 0x55/0x56 move bytes through a port after kind/right/window checks, 0x57/0x58 round-trip a raw scan-out word after the row window check. The block device's sector data plane is 0x59 BLOCK_READ: up to eight logical sectors in one call via ATAPI READ(10) (or LBA28 ATA), polled PIO, copied to a validated buffer after kind/READ/window checks over the WHOLE span; 0x5a BLOCK_INFO reports the drive's own geometry (ATAPI READ CAPACITY / IDENTIFY DEVICE); 0x5b BLOCK_WRITE is the write half behind WRITE (ATAPI media is read-only, so it answers EROFS after authority passes). The ring-3 proof reads the ISO9660 descriptor chain through the span and hands the volume id back for the kernel's own comparison, then walks the root directory in ring 3. 0x5c BLOCK_CACHE_STATS exposes the kernel's small sector cache (repeated reads are hits), and a block capability names its IDE channel so the proof can write to an attached scratch ATA disk (verified by reading the same LBA back in both rings). 0x6d BLOCK_PREFETCH is the cache's readahead hint: kind/READ/window are checked over the whole run before the device is touched, already-cached sectors are skipped, and the answer is how many were actually fetched (a short fill, not an error, when the device stops answering). Ring 3 also OPENS A PATH: it looks HELLO.TXT;1 up in the root records it walked, takes the extent and data length from the record, and reads a 512-byte prefix through 0x59 -- the kernel looks the same name up in its own read and compares every byte. Since 2026-11-10 the LOOKUP itself is the kernel's too: 0x6e BLOCK_LOOKUP takes the path as bytes and walks the ISO9660 volume/root itself, window-checking every sector it reads against the handle before touching the device, and answers {extent, length} (ENOENT for a name no record carries, EIO for a non-ISO9660 disc) -- while the file READ stays the caller's 0x59 span. The proof opens a 9120-byte file by path and reads it in three spans, compares every byte against the kernel's own read, and refuses a missing name; the sector cache is now 64 direct-mapped entries, and the readahead hint is measured across sizes (cold 1/2/4-sector spans versus the same spans after 0x6d, timed with rdtsc in ring 3, each warmed read strictly cheaper). The lookup also descends `/`-separated components (so `NESTED/NOTE.TXT;1` resolves one level down, with `.`/`..` refused EINVAL and a chained multi-extent record refused EIO). | a filesystem layer and a real mount stay staged |
| `src/experimental/shm.rs` | **partly ported** | the SharedMem KIND, its REQUEST and its LIFETIME are `src/experimental/caps.rs`: a holder can ASK for a region (0x4f `CAP_SHM_MAP`, the kernel chooses the window, zero-fills the frames and mints the capability), the region record counts live capabilities and dies with its LAST holder (close 0x4d, or the holder's exit 0x4e) -- and a REQUESTED region's death unmaps its pages and returns the frames, while the kernel-mapped ones are only recorded. Geometry refuses `ENOENT` afterwards, and the two-process proof shares one region between two ring-3 tasks in both directions. A requested region can also be HANDED to a second holder through CAP_SEND's dedicated transfer field: the queued copy counts as a holder from the moment it is queued (so the sender's own close frees nothing and the page stays mapped), 0x48's out-pointer installs the receiver's capability and the count is handed OVER rather than added, and a discarded queue gives its counts back and releases if it was the last -- the ring-3 proof has one process close its capability while the copy is queued, read the page again, and the receiver's read of the sender's marker plus its own write at offset 8 are both recorded by the kernel's releaser when the receiver closes last. A region's mapping can be REVOKED by the kernel half while holders still live (`revoke_region`: the releaser fires once, the record dies, the holders' capabilities survive as STALE), and the WINDOW is tracked per holder: 0x50 `CAP_SHM_UNMAP` drops the caller's own window while the frames and every other holder's window stay (the capability keeps answering geometry, the second drop is `ENOENT` by name, and the proof has the other space read the dropped holder's marker at that window) | the release's remaining mmap surface stays staged: a fresh VA per HOLDER (the window is fresh per REQUEST; two holders of one region read the same VA, and the per-holder record tracks the holder, not a VA of its own), per-region mmap/munmap syscalls |
| `src/secure_boot.rs` | staged — **not** part of this merge | it is the release's BIOS/GRUB boot verification; this repository's UEFI chain (ADR-0014/0028/0029) stays authoritative |
| `userprog/prog_shell.s`, `prog_livesh.s`, `prog_kbdrt.s` | staged | the shell UI, its live session and the keyboard router |
| `userprog/prog_gfxsvc.s`, `prog_inputsvc.s`, `prog_typist.s`, `prog_surf.s`, `prog_ntf.s`, `prog_rtcd.s`, `ps2dec.inc` | staged | the user-space services the shell talks to |
| `userprog/desk/` | staged | the no_std Rust desktop (`desk`), with its assets and independent renderer |
| `shell/src/ui.rs`, `shell/src/font_data.rs` | **ported and running** | compiled into the kernel from this path (`src/lib.rs`'s `#[path]` modules), drawn into each device mode's content pane by `src/device_mode.rs`. `ui.rs` is a pure renderer (a pixel buffer in, no syscalls), which is why it needed no part of the `0x84` surface. `font_data` sits at the crate root because `ui.rs` names `crate::font_data` |
| `shell/host/hostrender.rs` | staged | the independent host renderer/checker; it needs a std host build, not the kernel |
| `tools/*` | staged | asset generators (Roboto/icon rasterizers) and the shell checkers; they need Python `fontTools` + Pillow, and Chromium for the re-render checks |
| `docs/UI_DESIGN_LANGUAGE.md` | imported | NDL-1, the design contract the four device modes implement |
| `docs/RULE_CHANGES.md` | imported | the release's rule-deviation register (its RC-IDs are referenced by the imported code) |

## What runs today (our kernel)

`src/device_mode.rs` and `src/devices/` implement, on this repository's
kernel and boot path:

- the hardware probe (framebuffer tag, i8042, ATA IDENTIFY, PCI scan) and the
  driver autoload transcript, including drivers that are **not** bound and why;
- four device modes (`desktop`, `tablet`, `phone`, `console`) with their real
  layout contracts, selected by `nyrqis.mode=` or by display class, drawn to
  the framebuffer and verified by read-back *and* by an independent QEMU
  screendump check (`tools/device_mode_test.sh`);
- **the Material 3 home screen itself** (`shell::render`, i.e. `ui.rs` above)
  in every mode but console, into the content pane that mode's contract
  reserves. The shell's own window-size-class logic then picks a different
  real layout per pane width: measured on a 1024x768 display — desktop pane
  920x588 -> `Expanded`, 6 columns, 3 quick-setting tiles; tablet pane
  1024x652 -> `Expanded`; phone pane 480x632 -> `Compact`, 4 columns, **0**
  tiles (its compact rule), and 1024x768 UEFI -> tablet pane 1280x684.

What is **not** running: the shell as a *session*. There is no input routed
into it and no user-space process owning it (`userprog/desk` needs the full
`0x84` IPC/capability/shm surface, and the shell's PS/2 router is assembled
user-space code that talks to it). What runs today is the shell's rendering
path end to end — the same source the release's `nyshell` process calls,
drawing into the kernel's real framebuffer mapping.

## The measured ABI gap (why the shell programs do not run yet)

The shell stack talks to the kernel over **`int $0x84`** with the call number
in `rax` (0–3, 10, 20–22 in `prog_gfxsvc.s` / `prog_inputsvc.s` /
`prog_shell.s`). That surface is `src/experimental/syscall_demo.rs`
(118 KiB upstream). This kernel currently has:

| vector | this repository | release 1-71 |
|---|---|---|
| `0x80` | ring-3 syscall (existing demos) | ring-3 syscall |
| `0x81` | yield / task switch | yield / task switch |
| `0x84` | **absent** | capability/IPC/process/gfx/input service calls |

Porting order that keeps every step verifiable:

0a. ~~the pointer~~ — **done**: `ps2_aux` packets move a drawn cursor
   (`src/cursor.rs`), proven with QEMU-driven motion;
0b. ~~the gfx/input service calls~~ — **done as far as answers exist**:
   `int 0x84` serves `GFX_MODE`, `INPUT_STATE`, `GFX_MODE_INTO`,
   `PROCESS_SELF`, the IPC rows' `(sender, seq)` mailbox form and the
   capability rows' endpoint-capability half (send/receive by HANDLE,
   attenuation-only transfers, O(1) revocation), and refuses the rest by
   name. Since then the resource kinds (BlockDevice, IoPort,
   FrameBuffer), badges (0x51/0x52/0x53), notify and the NPS-007
   container policy have landed too; blocking RECV and the trap-saved
   sessions were the remaining parked steps at that point;
0. ~~the shell's renderer~~ — **done** (see above). It was possible before
   step 2 because `ui.rs` draws into a caller's buffer and makes no calls;
   the ordering that remains is about *input and a session*, not pixels;
1. port `input.rs` (PS/2 aux) and register it, replacing the `ps2-aux
   unbound` row with a bound one;
2. port the `0x84` surface's **gfx and input** calls only, plus the
   `prog_gfxsvc` / `prog_inputsvc` services, and drive them from a kernel-side
   test before any shell pixel is drawn;
3. port `prog_shell` + `prog_kbdrt` and the `shell/` host model, then assert
   the shell's own pixel-for-pixel check (the release's `check_shell.py`) on
   this tree;
4. port `userprog/desk` last: it is the largest surface and it consumes the
   scheduler/IPC paths our tree has reworked (our `experimental/scheduler.rs`
   and `ipc.rs` are larger than the release's, so that port is API surgery,
   not a copy);
5. `usb.rs`/`xhci.rs` when a USB HID pointer is wanted on real hardware.

Each step lands with its own refusal-path test; no step is "copy the file and
see".
