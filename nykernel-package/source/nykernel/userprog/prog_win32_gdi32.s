/*
 * prog_win32_gdi32.s -- a real PE32+ `gdi32.dll` provider whose four exports
 * are ring-3 trap stubs into the kernel's display service:
 *
 *   GetDC(HWND)                         -> HDC (desktop DC only)
 *   ReleaseDC(HWND, HDC)                -> BOOL
 *   SetPixel(HDC, int X, int Y, COLORREF) -> COLORREF
 *   GetPixel(HDC, int X, int Y)         -> COLORREF
 *
 * The kernel performs each call in ring 0 against the bound scan-out
 * framebuffer. This is a pixel surface, not display-list GDI: there are no
 * windows, pens, bitmaps, clipping regions or user32 message loop.
 *
 * The call block is private to this DLL (its own .data), and the service gate
 * routes to the GDI dispatch only when the trapping RIP lies inside this
 * image's pinned .text window. All accesses are RIP-relative, so the image
 * needs no base relocations.
 *
 * Block layout (mirrors kernel32's, all little-endian u64):
 *   +0   magic 0x4e59524744495f31 ("NYRGDI_1")
 *   +8   arg0 (RCX)
 *   +16  arg1 (RDX)
 *   +24  arg2 (R8)
 *   +32  arg3 (R9)
 *   +40  result (written by the kernel, read by the stub into RAX)
 *   +48  function index
 */
    .text

    .globl GetDC
GetDC:
    mov %rcx, gdi_call_block+8(%rip)
    movq $0, gdi_call_block+48(%rip)
    int $0x90
    mov gdi_call_block+40(%rip), %rax
    ret

    .globl ReleaseDC
ReleaseDC:
    mov %rcx, gdi_call_block+8(%rip)
    mov %rdx, gdi_call_block+16(%rip)
    movq $1, gdi_call_block+48(%rip)
    int $0x90
    mov gdi_call_block+40(%rip), %rax
    ret

    .globl SetPixel
SetPixel:
    mov %rcx, gdi_call_block+8(%rip)
    mov %rdx, gdi_call_block+16(%rip)
    mov %r8,  gdi_call_block+24(%rip)
    mov %r9,  gdi_call_block+32(%rip)
    movq $2, gdi_call_block+48(%rip)
    int $0x90
    mov gdi_call_block+40(%rip), %rax
    ret

    .globl GetPixel
GetPixel:
    mov %rcx, gdi_call_block+8(%rip)
    mov %rdx, gdi_call_block+16(%rip)
    mov %r8,  gdi_call_block+24(%rip)
    movq $3, gdi_call_block+48(%rip)
    int $0x90
    mov gdi_call_block+40(%rip), %rax
    ret

    .data
    .p2align 4
gdi_call_block:
    .quad 0x4e59524744495f31   /* +0  magic "NYRGDI_1" */
    .quad 0                    /* +8  arg0 */
    .quad 0                    /* +16 arg1 */
    .quad 0                    /* +24 arg2 */
    .quad 0                    /* +32 arg3 */
    .quad 0                    /* +40 result */
    .quad 0                    /* +48 function index */
