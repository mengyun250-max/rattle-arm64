// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

// Twins of the A64 routines that compiler/backend/runtime/src/macos_arm64/ writes, word for word,
// with the test's own symbols where the runtime has relocations. test_threads.c runs them against
// threads.c and shim.c, and compare_words.py checks that the Rattle code writes these same words
// (with the relocated fields masked). Each twin runs from `_twin_<name>` to `_twin_<name>_end`.
//
// The constants are the ones the comparison app passes: a default stack of 8 MiB, tables of
// 256 MiB, a reserve of 100 KiB (0x19000) and the tables 128 bytes into the settings.

#define PAGE(sym) sym@PAGE
#define OFF(sym) sym@PAGEOFF
#define ADDRESS(reg, sym) adrp reg, PAGE(sym) %% add reg, reg, OFF(sym)

// routines.rt open_frame and close_frame.
.macro OPEN
  stp x29, x30, [sp, #-192]!
  mov x29, sp
  stp x0, x1, [sp, #16]
  stp x2, x4, [sp, #32]
  str x5, [sp, #48]
  stp q0, q1, [sp, #64]
  stp q2, q3, [sp, #96]
  stp q4, q5, [sp, #128]
  stp q6, q7, [sp, #160]
.endm

.macro CLOSE
  mov x6, x0
  ldp x0, x1, [sp, #16]
  ldp x2, x4, [sp, #32]
  ldr x5, [sp, #48]
  ldp q0, q1, [sp, #64]
  ldp q2, q3, [sp, #96]
  ldp q4, q5, [sp, #128]
  ldp q6, q7, [sp, #160]
  ldp x29, x30, [sp], #192
  ret
.endm

// start.rt open_c_frame and close_c_frame.
.macro OPEN_C
  stp x29, x30, [sp, #-96]!
  mov x29, sp
  stp x19, x20, [sp, #16]
  stp x21, x22, [sp, #32]
  stp x23, x24, [sp, #48]
  stp x25, x26, [sp, #64]
  stp x27, x28, [sp, #80]
.endm

.macro CLOSE_C
  mov sp, x22
  ldp x19, x20, [sp, #16]
  ldp x21, x22, [sp, #32]
  ldp x23, x24, [sp, #48]
  ldp x25, x26, [sp, #64]
  ldp x27, x28, [sp, #80]
  ldp x29, x30, [sp], #96
  ret
.endm

.macro SYSTEM_CALL name, number
  .globl _twin_\name
  .p2align 4
_twin_\name:
  OPEN
  movz x6, #\number
  bl _rattle_linux_call
  CLOSE
  .globl _twin_\name\()_end
_twin_\name\()_end:
.endm

.macro CALLING name, function
  .globl _twin_\name
  .p2align 4
_twin_\name:
  OPEN
  bl _\function
  CLOSE
  .globl _twin_\name\()_end
_twin_\name\()_end:
.endm

  .text

// start.rt head, then tail, with no tables between.
  .globl _twin_start
  .p2align 4
_twin_start:
  OPEN_C
  ADDRESS(x3, _test_bounds)
  ADDRESS(x4, _test_settings)
  mov x23, x4
  movz x5, #0
  movk x5, #0x80, lsl #16
  movk x5, #0, lsl #32
  movk x5, #0, lsl #48
  movz x6, #0x9000
  movk x6, #1, lsl #16
  movk x6, #0, lsl #32
  movk x6, #0, lsl #48
  bl _rattle_darwin_start
  cbnz x0, 1f
  b _test_overflow
1:
  add x9, x23, #128
  str x9, [x23]
  movz x10, #0
  movk x10, #0x1000, lsl #16
  movk x10, #0, lsl #32
  movk x10, #0, lsl #48
  str x10, [x23, #8]
  mov x22, sp
  mov sp, x0
  mov x27, x1
  movz x28, #0
  movz x29, #0
  ADDRESS(x9, _test_load_address)
  ADDRESS(x10, _test_pointers_start)
  ADDRESS(x11, _test_pointers_end)
2:
  cmp x10, x11
  b.eq 3f
  ldr x12, [x10]
  ldr x13, [x10, #16]
  add x12, x12, x9
  add x13, x13, x9
  str x13, [x12]
  add x10, x10, #24
  b 2b
3:
  .globl _twin_start_head_end
_twin_start_head_end:
  bl _test_main
  and w0, w6, #0xff
  CLOSE_C
  .globl _twin_start_end
_twin_start_end:

// spawn.rt spawn, with enter after it.
  .globl _twin_spawn
  .p2align 4
_twin_spawn:
  OPEN
  adr x3, 1f
  movz x4, #0x9000
  movk x4, #1, lsl #16
  movk x4, #0, lsl #32
  movk x4, #0, lsl #48
  ADDRESS(x9, _test_locals_end)
  ADDRESS(x10, _test_locals_start)
  sub x5, x9, x10
  ADDRESS(x9, _test_settings)
  ldr x6, [x9, #16]
  bl _rattle_darwin_spawn
  CLOSE
1:
  OPEN_C
  mov x22, sp
  mov x23, x2
  mov x24, x3
  ADDRESS(x9, _test_locals_align)
  ADDRESS(x10, _test_load_address)
  sub x9, x9, x10
  sub x11, x9, #1
  add x11, x0, x11
  udiv x11, x11, x9
  mul x11, x11, x9
  ADDRESS(x10, _test_first_local)
  sub x28, x11, x10
  mov x27, x1
  and x0, x0, #0xfffffffffffffff0
  mov sp, x0
  movz x29, #0
  mov x0, x24
  mov x7, x23
  ldur x6, [x7, #-8]
  blr x6
  CLOSE_C
  .globl _twin_spawn_end
_twin_spawn_end:

// routines.rt system_call for four calls: getpid (39, narrow 0), close (3, narrow 1), write (1,
// narrow 1), and copy_file_range (326, narrow 37: x0, x2 and x5).
SYSTEM_CALL getpid, 39

  .globl _twin_close
  .p2align 4
_twin_close:
  mov w0, w0
  OPEN
  movz x6, #3
  bl _rattle_linux_call
  CLOSE
  .globl _twin_close_end
_twin_close_end:

  .globl _twin_write
  .p2align 4
_twin_write:
  mov w0, w0
  OPEN
  movz x6, #1
  bl _rattle_linux_call
  CLOSE
  .globl _twin_write_end
_twin_write_end:

  .globl _twin_copy_file_range
  .p2align 4
_twin_copy_file_range:
  mov w0, w0
  mov w2, w2
  mov w5, w5
  OPEN
  movz x6, #326
  bl _rattle_linux_call
  CLOSE
  .globl _twin_copy_file_range_end
_twin_copy_file_range_end:

CALLING map_pages, rattle_darwin_map_pages
CALLING unmap_pages, rattle_darwin_unmap_pages
CALLING wait, rattle_darwin_wait
CALLING wake, rattle_darwin_wake
CALLING report, rattle_darwin_report

  .globl _twin_remap_pages
  .p2align 4
_twin_remap_pages:
  movz x6, #0
  ret
  .globl _twin_remap_pages_end
_twin_remap_pages_end:

  .globl _twin_panic
  .p2align 4
_twin_panic:
  udf #0
  .globl _twin_panic_end
_twin_panic_end:

  .globl _twin_overflow
  .p2align 4
_twin_overflow:
  brk #0
  udf #0
  .globl _twin_overflow_end
_twin_overflow_end:

// ---- The test's side, not twins.

// _test_main stands for Rattle's main: it records sp, x27, x28 and x29 as it was entered, and
// gives in x6 what test_main_c answers.
  .globl _test_main
  .p2align 4
_test_main:
  ADDRESS(x9, _test_seen)
  mov x10, sp
  stp x10, x27, [x9]
  stp x28, x29, [x9, #16]
  stp x29, x30, [sp, #-16]!
  mov x29, sp
  bl _test_main_c
  mov x6, x0
  ldp x29, x30, [sp], #16
  ret

// The code of a thread's entry: x0 is a struct test_thread *, whose first words get sp, x27, x28,
// x29 and x7 as they were. Then it goes on as test_entry_c(x0), which returns to `enter`.
  .globl _test_entry_code
  .p2align 4
_test_entry_code:
  mov x10, sp
  stp x10, x27, [x0]
  stp x28, x29, [x0, #16]
  str x7, [x0, #32]
  b _test_entry_c

// The overflow routine of the test: as the runtime's, so that a failed start ends with SIGTRAP.
  .globl _test_overflow
  .p2align 4
_test_overflow:
  brk #0

// test_call(routine, in, out, q_in, q_out) calls a routine as Rattle code does. in[0..8] go to
// x0-x8 and in[9..15] to x22-x28; out gets x0-x8, x22-x28 and x29 after the call, and q_out q0-q7.
  .globl _test_call
  .p2align 4
_test_call:
  stp x29, x30, [sp, #-96]!
  mov x29, sp
  stp x19, x20, [sp, #16]
  stp x21, x22, [sp, #32]
  stp x23, x24, [sp, #48]
  stp x25, x26, [sp, #64]
  stp x27, x28, [sp, #80]
  mov x19, x0
  mov x20, x2
  mov x21, x4
  ldp q0, q1, [x3]
  ldp q2, q3, [x3, #32]
  ldp q4, q5, [x3, #64]
  ldp q6, q7, [x3, #96]
  ldp x22, x23, [x1, #72]
  ldp x24, x25, [x1, #88]
  ldp x26, x27, [x1, #104]
  ldr x28, [x1, #120]
  ldp x2, x3, [x1, #16]
  ldp x4, x5, [x1, #32]
  ldp x6, x7, [x1, #48]
  ldr x8, [x1, #64]
  ldp x0, x1, [x1]
  blr x19
  stp x0, x1, [x20]
  stp x2, x3, [x20, #16]
  stp x4, x5, [x20, #32]
  stp x6, x7, [x20, #48]
  str x8, [x20, #64]
  stp x22, x23, [x20, #72]
  stp x24, x25, [x20, #88]
  stp x26, x27, [x20, #104]
  stp x28, x29, [x20, #120]
  stp q0, q1, [x21]
  stp q2, q3, [x21, #32]
  stp q4, q5, [x21, #64]
  stp q6, q7, [x21, #96]
  ldp x19, x20, [sp, #16]
  ldp x21, x22, [sp, #32]
  ldp x23, x24, [sp, #48]
  ldp x25, x26, [sp, #64]
  ldp x27, x28, [sp, #80]
  ldp x29, x30, [sp], #96
  ret

  .data
  .p2align 14
  .globl _test_load_address
_test_load_address:
  .space 16384
  .globl _test_locals_align
_test_locals_align:
  // The thread locals: 16 KiB whose first local is at their start.
  .globl _test_locals_start
  .globl _test_first_local
_test_locals_start:
_test_first_local:
  .space 16384
  .globl _test_locals_end
_test_locals_end:
  .p2align 4
  .globl _test_settings
_test_settings:
  .space 128 + 4096
  .globl _test_bounds
_test_bounds:
  .space 48
  .globl _test_seen
_test_seen:
  .space 32
  // One pointer for the start's loop to fill: _test_pointer gets the address of _test_pointee, both
  // counted from _test_load_address.
  .p2align 3
  .globl _test_pointers_start
_test_pointers_start:
  .quad _test_pointer - _test_load_address
  .quad 8
  .quad _test_pointee - _test_load_address
  .globl _test_pointers_end
_test_pointers_end:
  .globl _test_pointer
_test_pointer:
  .quad 0
  .globl _test_pointee
_test_pointee:
  .quad 0
