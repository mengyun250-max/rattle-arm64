// SPDX-License-Identifier: Apache-2.0
// Linux AArch64, static Rattle programs only. Each section is a block of
// position-independent instructions inlined by both instruction selectors.
// Regenerate with tools/thread-code.py using an AArch64 C compiler.
//
// X19 holds input bounds. X27 points at a shared exit stack (zero before
// the first spawn). X28 holds the current thread's private TLS base.
// No code below uses X18 or assumes a C runtime at TPIDR_EL0.

.section .text.initial_tls, "ax"
// X1 = nonzero bytes of TLS; the kernel supplies zeroed storage.
    mov x0, #0
    mov x2, #3                  // PROT_READ | PROT_WRITE
    mov x3, #0x22               // MAP_PRIVATE | MAP_ANONYMOUS
    mov x4, #-1
    mov x5, #0
    mov x8, #222                // mmap
    svc #0
    tbz x0, #63, .Lmapped
    mov x0, #127
    mov x8, #94                 // exit_group
    svc #0
    brk #0
.Lmapped:
    mov x28, x0

.section .text.spawn, "ax"
// X0 = function, X1 = argument, X2 = requested stack, X3 = TLS size.
// Returns 0 or 1 in X9 to the parent. This block is entered by fallthrough.
    mov x9, x0
    mov x10, x1
    lsr x11, x2, #47
    cbnz x11, .Lfailed          // reject excessive requests before rounding
    cbnz x2, .Lrequested
    mov x2, #0x800000           // default usable stack: 8 MiB
.Lrequested:
    // One extra 64 KiB covers the private frame and padding. Protect the
    // lowest 64 KiB of the mapping, independent of the kernel page size.
    add x13, x2, #48, lsl #12
    sub x13, x13, #1
    and x13, x13, #-65536       // child SP offset, aligned for TLS
    add x14, x13, x3            // bytes in the whole mapping
    // Only the first spawning thread can see a null X27. Its descendants
    // inherit the mapping. Reserve it once, outside all of their stacks.
    cbnz x27, .Lallocate
    mov x0, #0
    mov x1, #65536
    mov x2, #3
    mov x3, #0x22
    mov x4, #-1
    mov x5, #0
    mov x8, #222
    svc #0
    tbnz x0, #63, .Lfailed
    mov x27, x0
.Lallocate:
    mov x0, #0
    mov x1, x14
    mov x2, #0                  // PROT_NONE
    mov x3, #0x22
    mov x4, #-1
    mov x5, #0
    mov x8, #222                // mmap
    svc #0
    tbnz x0, #63, .Lfailed
    mov x15, x0
    add x0, x15, #16, lsl #12
    sub x1, x14, #16, lsl #12
    mov x2, #3
    mov x8, #226                // mprotect(stack and TLS, RW)
    svc #0
    cbnz x0, .Lunmap
    mov x0, #0xf00
    // VM | FS | FILES | SIGHAND | THREAD | SYSVSEM | CHILD_CLEARTID
    movk x0, #0x25, lsl #16
    add x1, x15, x13
    mov x2, #0
    mov x3, #0
    mov x4, x27                 // kernel releases the exit stack at thread exit
    mov x8, #220                // clone
    svc #0
    cbz x0, .Lchild
    tbnz x0, #63, .Lunmap
    mov x9, #1
    b .Ldone
.Lunmap:
    mov x0, x15
    mov x1, x14
    mov x8, #215                // munmap
    svc #0
.Lfailed:
    mov x9, #0
    b .Ldone
.Lchild:
    // The new stack grows down and thread-local objects grow up from
    // the same boundary. Never touch the parent's stack or return to it.
    mov x28, sp
    mov x29, #0
    stp x15, x14, [sp, #-16]!
    mov x0, x10
    blr x9
    // Keep SP valid through the last syscall. The word at the bottom
    // of the shared mapping stays locked until Linux clears child_tid.
.Lacquire:
    ldaxr w11, [x27]
    cbnz w11, .Lbusy
    mov w11, #1
    stxr w12, w11, [x27]
    cbnz w12, .Lacquire
    ldp x0, x1, [sp], #16
    add sp, x27, #16, lsl #12
    mov x8, #215                // munmap the entire private region
    svc #0
    mov x0, #0                  // no stack accesses past this point
    mov x8, #93                 // exit only this thread
    svc #0
    brk #0
.Lbusy:
    clrex
    mov x8, #124                // sched_yield
    svc #0
    b .Lacquire
.Ldone:
.section .text.after_fork, "ax"
// A fork child owns its copy of the mapping. The thread that held the
// exit stack lock in the parent will never clear it in this process.
    cbnz x9, .Lkeep
    cbz x27, .Lkeep
    str wzr, [x27]
.Lkeep:
