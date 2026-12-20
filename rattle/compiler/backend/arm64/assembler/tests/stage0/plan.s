// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0
// ARMv8-A ELF adaptation of the plan in ../ref/test.c.
// Compile with clang --target=aarch64-linux-android28 -march=armv8-a -c plan.s.
// The Rattle assembler records the ADRP+ADD pair as a single relocation.
.text
.Lstart:
    cmp x0, x1
    b.ne .Lstart
    b .Lstart
    bl sym1
    adr x6, .Lstart
    adrp x6, sym2
    add x6, x6, :lo12:sym2
    cmp x0, x1
    b.lo .Lend
    nop
    b .Lend
    adr x6, .Lend
    nop
    adr x16, .Lend
    nop
    mov sp, x16
    fcmp d0, d1
    mrs x16, nzcv
    and w16, w16, #0x60000000
    movz w17, #0xd000, lsl #16
    csel w16, w17, w16, vs
    msr nzcv, x16
    b.eq .Lend
    nop
    b.vs .Lend
    nop
    b.ne 1f
    b sym3
1:  b.vc 2f
    b sym3
2:  adds x0, x0, x1
    mrs x15, nzcv
    eor w15, w15, #0x20000000
    msr nzcv, x15
    b.ls .Lend
    nop
    b.ls 3f
    b sym3
3:
.Lend:
    ret
