// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

// C reference for the A64 assembler crate (compiler/backend/arm64/assembler): the flag tracker of
// src/flags.rt (conditions and carry polarity), the lowerings of src/machine.rt (register map, floats
// with the float compare, Wide on v30:v31, Locked via LSE plus cmp, explicit distances), and the
// labels, fixups, relocations and relaxation of src/assembler.rt. encode.rt (P3.4b) has its own twin. Each function has a twin of the same name in
// the crate (`flags_`, `machine_` and `asm_` mark the module; enumerators carry a K or T in C, where
// ref.c already has the plain names). The words come from the C twin of
// arm64_encode (tools/arm64-port/P3.2/ref.c), so the same encoder is used on both sides.
//
// Rattle checks nothing at run time and its operators need a proof, so the arithmetic below uses the
// asserting helpers of ref.c (add64, sub64, as_u32, ...) wherever the crate relies on a bound.

#include "../../../../../../tools/arm64-port/P3.2/ref.c"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int32_t i32;

// =====================================================================================================
// instruction.rt (the x86-shaped interface, as far as this file uses it)
// =====================================================================================================

typedef enum { Rax, Rcx, Rdx, Rbx, Rsp, Rbp, Rsi, Rdi, R8, R9, R10, R11, R12, R13, R14, R15 } Register;
typedef enum { Xmm0, Xmm1, Xmm2, Xmm3, Xmm4, Xmm5, Xmm6, Xmm7 } Xmm;
typedef enum { Bits8, Bits16, Bits32, Bits64 } Width;
typedef enum { Single, Double } Precision;
typedef enum { AluAdd, AluOr, AluAdc, AluSbb, AluAnd, AluSub, AluXor, AluCmp } AluOp;
typedef enum { LockSwap, LockAdd, LockCompareSwap } LockedOp;
typedef enum {
    Below, AboveOrEqual, Equal, NotEqual, BelowOrEqual, Above, Parity, NoParity, Less, GreaterOrEqual,
    LessOrEqual, Greater
} Condition;
#define CONDITIONS 12
typedef enum { RelJump, RelJumpIf, RelCall, RelLoadAddress } RelativeKind;
typedef struct { RelativeKind kind; Condition condition; Register reg; } RelativeOp;
typedef struct { Register base; int32_t offset; } Address;

// =====================================================================================================
// flags.rt: what A64's NZCV means in x86's terms, after the last instruction that set it
// =====================================================================================================

typedef struct { unsigned char *bytes; size_t len; size_t cap; } Buf;

void put(Buf *out, u32 word) {
    if (out->len + 4 > out->cap) {
        out->cap = out->cap ? out->cap * 2 : 1024;
        out->bytes = realloc(out->bytes, out->cap);
    }
    memcpy(out->bytes + out->len, &word, 4);
    out->len += 4;
}

// N, Z and V always mean x86's SF, ZF and OF, but where noted. C is x86's CF or its inverse.
typedef enum {
    // subs, sbcs, cmp: C = NOT CF, as after an A64 subtraction.
    KSubLike,
    // adds, adcs: C = CF.
    KAddLike,
    // ands, or orr or eor then tst: C = V = 0, as x86's and, or and xor leave CF = OF = 0.
    KLogic,
    // ucomis, as fcmp and then machine_ucomis's three words: Z = ZF, C = NOT CF, and N = V = PF, so
    // that SF = OF reads as x86's (both 0) and parity as V.
    KFloat,
    // Nothing known: after a label, a call, a shift, a multiply or a division, or appended code.
    KUnknown,
} Flags;

// CFINV (FEAT_FlagM, on every Apple core): inverts C, which turns AddLike into SubLike and back.
#define CFINV 0xD500401Fu

static void flags_fail(const char *what, Flags f, int c) {
    fprintf(stderr, "flags: %s %d read after flags of kind %d\n", what, c, f);
    abort();
}

// Turns AddLike and Logic into SubLike, and SubLike and Float into AddLike, with the same meaning.
static void flags_invert_carry(Buf *out, Flags *flags) {
    put(out, CFINV);
    *flags = (*flags == KAddLike || *flags == KLogic) ? KSubLike : KAddLike;
}

// The one A64 condition that tests x86's `condition` now, after a CFINV where the flags need one.
// Reading Unknown flags, or parity after an integer op, is a bug in the code that emitted the read;
// the crate panics in a dev build, and this aborts.
Cond flags_condition(Buf *out, Flags *flags, Condition condition) {
    if (*flags == KUnknown) flags_fail("condition", *flags, condition);
    if (condition == Parity || condition == NoParity) {
        if (*flags != KFloat) flags_fail("parity", *flags, condition);
        return condition == Parity ? Vs : Vc;
    }
    // Below or equal is CF or ZF, which only the inverse of C gives in one condition (ls, hi).
    if ((*flags == KAddLike || *flags == KLogic) && (condition == BelowOrEqual || condition == Above)) {
        flags_invert_carry(out, flags);
    }
    bool inverse = *flags == KSubLike || *flags == KFloat;
    switch (condition) {
    case Below: return inverse ? Lo : Hs;
    case AboveOrEqual: return inverse ? Hs : Lo;
    case Equal: return Eq;
    case NotEqual: return Ne;
    case BelowOrEqual: return Ls;
    case Above: return Hi;
    case Less: return Lt;
    case GreaterOrEqual: return Ge;
    case LessOrEqual: return Le;
    case Greater: return Gt;
    default: abort();
    }
}

// Before an adcs (want AddLike, which adds C) or sbcs (want SubLike, which takes away NOT C), for
// x86's adc and sbb, which add and take away CF.
void flags_carry(Buf *out, Flags *flags, Flags want) {
    if (*flags == KUnknown) flags_fail("carry", *flags, -1);
    if (*flags == KLogic) *flags = KAddLike;
    if (*flags == KFloat) *flags = KSubLike;
    if (*flags != want) flags_invert_carry(out, flags);
}

// =====================================================================================================
// machine.rt: the register map and the lowerings that encode.rt sends here: floats, ymm15, locked,
// explicit distances and syscall
// =====================================================================================================

// Encoder scratch, never a mapped register (encode.rt's TEMP and OPERAND).
#define SCRATCH 16u
#define SCRATCH2 17u
// ymm15 is the pair v30:v31; v28 and v29 are its temporaries. v16 is a float temporary.
#define WIDE_LOW 30u
#define WIDE_HIGH 31u
#define WIDE_TEMP_LOW 28u
#define WIDE_TEMP_HIGH 29u
#define FLOAT_TEMP 16u

#define AXFLAG 0xD500405Fu

// The port's map (encode.rt's `number`): 31 for rsp, which only some fields read as sp.
u32 machine_x(Register r) {
    switch (r) {
    case Rdi: return 0; case Rsi: return 1; case Rdx: return 2; case Rcx: return 3;
    case R8: return 4; case R9: return 5; case Rax: return 6; case R10: return 7;
    case R11: return 8; case Rbx: return 19; case R12: return 20; case R13: return 21;
    case R14: return 28; case R15: return 27; case Rbp: return 29; case Rsp: return 31;
    }
    return 31;
}

u32 machine_v(Xmm x) { return (u32)x; }

static Float format_of(Precision p) { return p == Double ? FD : FS; }

static Bytes bytes_of(Width w) {
    switch (w) {
    case Bits8: return One;
    case Bits16: return Two;
    case Bits32: return Four;
    case Bits64: return Eight;
    }
    return Eight;
}

static u32 bits_of(Width w) {
    switch (w) {
    case Bits8: return 8;
    case Bits16: return 16;
    case Bits32: return 32;
    case Bits64: return 64;
    }
    return 64;
}

// rmif xn, #0, #mask: copies the low four bits of xn into NZCV where the mask has them (FEAT_FlagM).
u32 machine_rmif(u32 rn, u32 mask) { return 0xBA000400u | shl32(reg(rn), 5) | field(mask, 4); }

// ---- Floats. Each scalar op writes the whole register, where x86 keeps the bits above; nothing reads
// them.

// movq xmm, r: the upper half becomes 0, as x86's does.
void machine_to_xmm(Buf *out, Xmm x, Register r) {
    put(out, convert(X, FD, FromGeneral, machine_v(x), machine_x(r)));
}

// movd or movq r, xmm: a single's bits are zero-extended.
void machine_from_xmm(Buf *out, Precision p, Register r, Xmm x) {
    if (p == Double) put(out, convert(X, FD, ToGeneral, machine_x(r), machine_v(x)));
    else put(out, convert(W, FS, ToGeneral, machine_x(r), machine_v(x)));
}

typedef enum { FloatAdd, FloatSub, FloatMul, FloatDiv, FloatSqrt, FloatRound } FloatOpKind;
typedef enum { TiesEven, TowardNegative, TowardPositive, TowardZero } Rounding;
typedef struct { FloatOpKind kind; Rounding rounding; } FloatOp;

void machine_float(Buf *out, FloatOp op, Precision p, Xmm x, Xmm y) {
    Float f = format_of(p);
    u32 d = machine_v(x), m = machine_v(y);
    switch (op.kind) {
    case FloatAdd: put(out, float_two(f, FAdd, d, d, m)); break;
    case FloatSub: put(out, float_two(f, FSub, d, d, m)); break;
    case FloatMul: put(out, float_two(f, FMul, d, d, m)); break;
    case FloatDiv: put(out, float_two(f, FDiv, d, d, m)); break;
    case FloatSqrt: put(out, float_one(f, FSqrt, d, m)); break;
    case FloatRound: {
        FloatOne r = FRoundN;
        switch (op.rounding) {
        case TiesEven: r = FRoundN; break;
        case TowardNegative: r = FRoundM; break;
        case TowardPositive: r = FRoundP; break;
        case TowardZero: r = FRoundZ; break;
        }
        put(out, float_one(f, r, d, m));
        break;
    }
    }
}

// sum += x * y, rounded once.
void machine_mul_add(Buf *out, Precision p, Xmm sum, Xmm x, Xmm y) {
    u32 s = machine_v(sum);
    put(out, float_three(format_of(p), FMadd, s, machine_v(x), machine_v(y), s));
}

// cvtsi2sd/ss from a signed 64-bit integer, in the current rounding mode.
void machine_int_to_float(Buf *out, Precision p, Xmm x, Register r) {
    put(out, convert(X, format_of(p), Scvtf, machine_v(x), machine_x(r)));
}

// cvttsd2si and cvttss2si to 64 bits: x86 gives 2^63 for a NaN and for any value out of range, where
// fcvtzs saturates and gives 0 for a NaN. No in-range value converts to 2^63 - 1, so that one is
// moved to 2^63; then a NaN, which fcmeq finds without touching NZCV, is too. The flags stay.
void machine_float_to_int(Buf *out, Precision p, Register reg, Xmm x) {
    Float f = format_of(p);
    u32 r = machine_x(reg), v = machine_v(x);
    put(out, convert(X, f, Fcvtzs, r, v));
    // x17 = 1 where r = 2^63 - 1, else 0; then r + x17.
    put(out, logic_imm(X, Eor, SCRATCH2, r, imm_bitmask(0x7FFFFFFFFFFFFFFFu, X).value));
    put(out, one_source(X, Clz, SCRATCH2, SCRATCH2));
    put(out, lsr_imm(X, SCRATCH2, SCRATCH2, 6));
    put(out, arith_reg(X, Add, r, r, SCRATCH2, Lsl, 0));
    // x16 = all ones where x isn't a NaN (fcmeq gives 32 ones for a single, which sxtw widens);
    // then r = r & x16 | 2^63 & ~x16.
    put(out, (f == FD ? 0x5E60E400u : 0x5E20E400u) | shl32(v, 16) | shl32(v, 5) | FLOAT_TEMP);
    if (f == FD) {
        put(out, convert(X, FD, ToGeneral, SCRATCH, FLOAT_TEMP));
    } else {
        put(out, convert(W, FS, ToGeneral, SCRATCH, FLOAT_TEMP));
        put(out, sbfx(X, SCRATCH, SCRATCH, 0, 32));
    }
    put(out, logic_reg(X, And, false, r, r, SCRATCH, Lsl, 0));
    put(out, move_wide(X, Movz, SCRATCH2, 3, 0x8000));
    put(out, logic_reg(X, And, true, SCRATCH2, SCRATCH2, SCRATCH, Lsl, 0));
    put(out, logic_reg(X, Orr, false, r, r, SCRATCH2, Lsl, 0));
}

// cvtsd2ss or cvtss2sd: to this precision from the other.
void machine_float_to_float(Buf *out, Precision to, Xmm x, Xmm y) {
    put(out, float_one(to == Double ? FS : FD, to == Double ? FToD : FToS, machine_v(x), machine_v(y)));
}

// ucomis as fcmp, which raises no exception for a quiet NaN either. Then the flags are turned into
// x86's: v = PF (unordered) into x16, AXFLAG makes Z = ZF and C = NOT CF, and RMIF puts PF in N and V.
void machine_ucomis(Buf *out, Flags *flags, Precision p, Xmm x, Xmm y) {
    put(out, float_compare(format_of(p), false, machine_v(x), machine_v(y), false));
    put(out, csetm(X, SCRATCH, Vs));
    put(out, AXFLAG);
    put(out, machine_rmif(SCRATCH, 9));
    *flags = KFloat;
}

// ---- Addresses

// The register that holds base + offset: the base itself, or x17. A base of rsp is sp.
u32 machine_address(Buf *out, Address a) {
    u32 base = machine_x(a.base);
    if (a.offset == 0) return base;
    i64 offset = a.offset;
    u64 magnitude = offset < 0 ? (u64)(-offset) : (u64)offset;
    OptU32 imm = imm_arith(magnitude);
    if (imm.some) {
        put(out, arith_imm(X, offset < 0 ? Sub : Add, SCRATCH2, base, imm.value));
        return SCRATCH2;
    }
    u32 words[MAX_MATERIALIZE];
    size_t count = imm_materialize(SCRATCH2, cast_unsigned(offset), X, words, 0);
    for (size_t i = 0; i < count; i++) put(out, words[i]);
    // The extended form, where 31 in rn is sp.
    put(out, arith_ext(X, Add, SCRATCH2, base, SCRATCH2, Uxtx, 0));
    return SCRATCH2;
}

// ---- Locked

// Writes the old value from x16 to r as x86 does: a byte or a half into the low bits only, 32 bits
// zero-extended, or all 64.
static void put_back(Buf *out, Width w, u32 r) {
    switch (w) {
    case Bits8: put(out, bfi(X, r, SCRATCH, 0, 8)); break;
    case Bits16: put(out, bfi(X, r, SCRATCH, 0, 16)); break;
    case Bits32: put(out, mov_reg(W, r, SCRATCH)); break;
    case Bits64: put(out, mov_reg(X, r, SCRATCH)); break;
    }
}

// lock xchg, lock xadd and lock cmpxchg, as LSE atomics with acquire and release, which order as
// x86's locked instructions do (Linux maps its fully ordered atomics to the same). rax holds the
// expected value of a CompareSwap; on a mismatch it gets the old one at the width (all of rax for
// 32 bits, the low bits for 8 and 16), and the flags are those of `cmp rax, old` at the width. Swap
// keeps the flags, and after Add they are Unknown. r and the base are not sp.
void machine_locked(Buf *out, Flags *flags, LockedOp op, Width w, Address a, Register reg) {
    u32 r = machine_x(reg);
    u32 at = machine_address(out, a);
    Bytes b = bytes_of(w);
    switch (op) {
    case LockSwap:
        put(out, atomic(AtomSwp, b, true, true, r, SCRATCH, at));
        put_back(out, w, r);
        break;
    case LockAdd:
        put(out, atomic(AtomAdd, b, true, true, r, SCRATCH, at));
        put_back(out, w, r);
        *flags = KUnknown;
        break;
    case LockCompareSwap: {
        u32 rax = machine_x(Rax);
        put(out, mov_reg(X, SCRATCH, rax));
        put(out, compare_swap(b, true, true, SCRATCH, r, at));
        switch (w) {
        case Bits64:
            put(out, cmp_reg(X, rax, SCRATCH));
            put(out, mov_reg(X, rax, SCRATCH));
            break;
        case Bits32:
            put(out, cmp_reg(W, rax, SCRATCH));
            put(out, select_(X, Csel, rax, rax, SCRATCH, Eq));
            break;
        case Bits8: case Bits16: {
            // Both at the top, so that the flags are those of the narrow subtraction.
            u32 shift = sub32(64, bits_of(w));
            put(out, lsl_imm(X, SCRATCH2, rax, shift));
            put(out, arith_reg(X, Subs, ZR, SCRATCH2, SCRATCH, Lsl, shift));
            put(out, bfi(X, rax, SCRATCH, 0, bits_of(w)));
            break;
        }
        }
        *flags = KSubLike;
        break;
    }
    }
}

// ---- ymm15 as v30:v31

u32 machine_cmeq_2d(u32 rd, u32 rn, u32 rm) { return 0x6EE08C00u | shl32(reg(rm), 16) | shl32(reg(rn), 5) | reg(rd); }
u32 machine_sign_bits_2d(u32 rd, u32 rn) { return 0x6F410400u | shl32(reg(rn), 5) | reg(rd); }
u32 machine_dup_2d(u32 rd, u32 rn) { return 0x4E080400u | shl32(reg(rn), 5) | reg(rd); }

// ldp or stp of two q registers at the address.
static void pair_at(Buf *out, Access op, u32 first, Address a) {
    OptU32 imm7 = imm_pair(a.offset, Sixteen);
    if (imm7.some) {
        put(out, pair(op, Sixteen, PairOffset, first, add32(first, 1), machine_x(a.base), imm7.value));
        return;
    }
    u32 at = machine_address(out, a);
    put(out, pair(op, Sixteen, PairOffset, first, add32(first, 1), at, 0));
}

void machine_load_wide(Buf *out, Address a) { pair_at(out, LoadVector, WIDE_LOW, a); }
void machine_store_wide(Buf *out, Address a) { pair_at(out, StoreVector, WIDE_LOW, a); }

// Each 64-bit quarter of ymm15 becomes all ones where it equals that of the 32 bytes, else 0.
void machine_equal_wide(Buf *out, Address a) {
    pair_at(out, LoadVector, WIDE_TEMP_LOW, a);
    put(out, machine_cmeq_2d(WIDE_LOW, WIDE_LOW, WIDE_TEMP_LOW));
    put(out, machine_cmeq_2d(WIDE_HIGH, WIDE_HIGH, WIDE_TEMP_HIGH));
}

// The top bit of each quarter, as bits 0 to 3 of r, and 0 above.
void machine_signs_wide(Buf *out, Register reg) {
    u32 r = machine_x(reg);
    put(out, machine_sign_bits_2d(WIDE_TEMP_LOW, WIDE_LOW));
    put(out, machine_sign_bits_2d(WIDE_TEMP_HIGH, WIDE_HIGH));
    put(out, convert(X, FD, ToGeneral, SCRATCH, WIDE_TEMP_LOW));
    put(out, extract_d(SCRATCH2, WIDE_TEMP_LOW, 1));
    put(out, logic_reg(X, Orr, false, SCRATCH, SCRATCH, SCRATCH2, Lsl, 1));
    put(out, convert(X, FD, ToGeneral, SCRATCH2, WIDE_TEMP_HIGH));
    put(out, logic_reg(X, Orr, false, SCRATCH, SCRATCH, SCRATCH2, Lsl, 2));
    put(out, extract_d(SCRATCH2, WIDE_TEMP_HIGH, 1));
    put(out, logic_reg(X, Orr, false, r, SCRATCH, SCRATCH2, Lsl, 3));
}

void machine_spread_wide(Buf *out, Xmm x) {
    put(out, machine_dup_2d(WIDE_LOW, machine_v(x)));
    put(out, machine_dup_2d(WIDE_HIGH, machine_v(x)));
}

// ---- Explicit distances and syscall

// Relative(op, distance): x86 counts the distance from the end of the instruction, and so does this,
// from the end of its words. The code between must be counted in A64 bytes. Gives false where the
// distance doesn't reach (the crate panics).
bool machine_relative(Buf *out, Flags *flags, RelativeOp op, u32 distance) {
    i64 d = (i64)(int32_t)distance;
    switch (op.kind) {
    case RelJump: case RelCall: {
        OptU32 f = imm_branch26(addi(d, 4));
        if (!f.some) return false;
        put(out, branch(op.kind == RelCall, f.value));
        if (op.kind == RelCall) *flags = KUnknown;
        return true;
    }
    case RelJumpIf: {
        Cond c = flags_condition(out, flags, op.condition);
        OptU32 f = imm_branch19(addi(d, 4));
        if (!f.some) return false;
        put(out, branch_cond(c, f.value));
        return true;
    }
    case RelLoadAddress: {
        bool sp = op.reg == Rsp;
        OptU32 f = imm_adr(addi(d, sp ? 8 : 4));
        if (!f.some) return false;
        put(out, adr(sp ? SCRATCH : machine_x(op.reg), f.value));
        if (sp) put(out, arith_imm(X, Add, SP, SCRATCH, 0));
        return true;
    }
    }
    return false;
}

// A Linux `syscall` has no meaning here: the runtime's SystemCall routines are stubs into the shim
// (P2.2, P3.8), which the assembler can't name from an instruction. So it traps.
#define SYSCALL_TRAP 0x5C
void machine_syscall(Buf *out, Flags *flags) {
    put(out, exception(Brk, SYSCALL_TRAP));
    *flags = KUnknown;
}

// =====================================================================================================
// assembler.rt: labels, jumps, relocations and finishing
// =====================================================================================================

// object::Field, as far as the assembler makes them.
typedef enum { FieldBranch26, FieldAdrpAdd } FieldKind;
typedef struct { u32 offset; FieldKind field; u32 symbol; } Relocation;

// A jump to a label that wasn't bound yet. A Branch is a `b` or `bl`; a CondSlot is two words for a
// b.cond, which become `b.c L; nop` or `b.!c +8; b L`; an AddressSlot is two words for an `adr`,
// which become `adr; nop` or `adr` of the low 12 bits and an add or sub of the 4 KiB pages.
typedef enum { SlotBranch, SlotCond, SlotAddress } SlotKind;
typedef struct { SlotKind kind; bool link; Cond cond; u32 reg; } Slot;
typedef struct { u32 offset; Slot slot; u32 label; } Fixup;

#define UNBOUND 0xFFFFFFFFu
#define MAX_OFFSET 0x7FFFFFFFu

typedef struct {
    Buf out;
    Flags flags;
    Relocation relocations[4096];
    size_t relocation_count;
    Fixup fixups[4096];
    size_t fixup_count;
    u32 labels[4096];
    size_t label_count;
    // A jump back that doesn't reach; finishing fails.
    bool too_far;
} Assembler;

// Keeps the buffer, as `clear` does in the crate.
void asm_new(Assembler *a) {
    Buf out = a->out;
    memset(a, 0, sizeof *a);
    a->out = out;
    a->out.len = 0;
    a->flags = KUnknown;
}

static bool is_short(size_t len) { return len <= MAX_OFFSET; }
static u32 here(const Assembler *a) { return is_short(a->out.len) ? (u32)a->out.len : MAX_OFFSET; }

u32 asm_new_label(Assembler *a) { a->labels[a->label_count] = UNBOUND; return (u32)a->label_count++; }

// Code may reach a label from anywhere, so nothing is known of the flags there.
u32 asm_label_here(Assembler *a) {
    a->labels[a->label_count] = here(a);
    a->flags = KUnknown;
    return (u32)a->label_count++;
}

void asm_bind(Assembler *a, u32 label) {
    a->labels[label] = here(a);
    a->flags = KUnknown;
}

static void note(Assembler *a, Slot slot, u32 label) {
    if (is_short(a->out.len)) {
        Fixup f = {here(a), slot, label};
        a->fixups[a->fixup_count++] = f;
    }
}

// The distance from `from` to `to`, both offsets below 2^31.
static i64 distance(u32 from, u32 to) { return subi((i64)to, (i64)from); }

// ---- The words of each form, once the distance is known. Each says whether it reaches.

static bool branch_word(bool link, i64 d, u32 *out) {
    OptU32 f = imm_branch26(d);
    if (!f.some) return false;
    *out = branch(link, f.value);
    return true;
}

// `b.c` where it reaches, with a nop in a slot; else `b.!c +8; b`, whose `b` is 4 bytes further on.
static size_t cond_words(Cond c, i64 d, bool slot, u32 *out, bool *ok) {
    OptU32 near = imm_branch19(d);
    if (near.some) {
        out[0] = branch_cond(c, near.value);
        if (slot) { out[1] = nop(); return 2; }
        return 1;
    }
    OptU32 far = imm_branch26(subi(d, 4));
    if (!far.some) { *ok = false; return 2; }
    out[0] = branch_cond(invert(c), 2);
    out[1] = branch(false, far.value);
    return 2;
}

// `adr` where it reaches, with a nop in a slot; else `adr` of the low 12 bits, then the pages added
// or taken away, within 16 MiB.
static size_t address_words(u32 rd, i64 d, bool slot, u32 *out, bool *ok) {
    OptU32 near = imm_adr(d);
    if (near.some) {
        out[0] = adr(rd, near.value);
        if (slot) { out[1] = nop(); return 2; }
        return 1;
    }
    u64 low = cast_unsigned(d) & 4095;
    i64 pages = subi(d, (i64)low) / 4096;
    out[0] = adr(rd, as_u32(low));
    if (pages >= 0 && pages < 4096) {
        out[1] = arith_imm(X, Add, rd, rd, 4096 | (u32)pages);
    } else if (pages < 0 && pages > -4096) {
        out[1] = arith_imm(X, Sub, rd, rd, 4096 | (u32)(-pages));
    } else {
        *ok = false;
    }
    return 2;
}

static void put_all(Buf *out, const u32 *words, size_t n) { for (size_t i = 0; i < n; i++) put(out, words[i]); }

// A b.cond to a label: straight to it if it is bound, else a slot for finish.
static void cond_jump(Assembler *a, Cond c, u32 label) {
    u32 target = a->labels[label];
    if (target != UNBOUND) {
        u32 words[2];
        bool ok = true;
        size_t n = cond_words(c, distance(here(a), target), false, words, &ok);
        if (!ok) a->too_far = true;
        put_all(&a->out, words, n);
        return;
    }
    Slot s = {SlotCond, false, c, 0};
    note(a, s, label);
    put(&a->out, nop());
    put(&a->out, nop());
}

static void address_of_label(Assembler *a, u32 rd, u32 label) {
    u32 target = a->labels[label];
    if (target != UNBOUND) {
        u32 words[2];
        bool ok = true;
        size_t n = address_words(rd, distance(here(a), target), false, words, &ok);
        if (!ok) a->too_far = true;
        put_all(&a->out, words, n);
        return;
    }
    Slot s = {SlotAddress, false, Al, rd};
    note(a, s, label);
    put(&a->out, nop());
    put(&a->out, nop());
}

static void branch_to_label(Assembler *a, bool link, u32 label) {
    u32 target = a->labels[label];
    if (target != UNBOUND) {
        u32 word = branch(link, 0);
        if (!branch_word(link, distance(here(a), target), &word)) a->too_far = true;
        put(&a->out, word);
        return;
    }
    Slot s = {SlotBranch, link, Al, 0};
    note(a, s, label);
    put(&a->out, branch(link, 0));
}

// Jumps, calls or loads the address of a label. A jump back is as short as it can be; one forward
// takes two words, but for a `b` or `bl`.
void asm_jump(Assembler *a, RelativeOp op, u32 label) {
    switch (op.kind) {
    case RelJump: branch_to_label(a, false, label); break;
    case RelCall: branch_to_label(a, true, label); a->flags = KUnknown; break;
    case RelJumpIf: cond_jump(a, flags_condition(&a->out, &a->flags, op.condition), label); break;
    case RelLoadAddress:
        if (op.reg == Rsp) {
            address_of_label(a, SCRATCH, label);
            put(&a->out, arith_imm(X, Add, SP, SCRATCH, 0));
        } else {
            address_of_label(a, machine_x(op.reg), label);
        }
        break;
    }
}

static void relocate(Assembler *a, u32 at, FieldKind field, u32 symbol) {
    if (is_short(a->out.len)) {
        Relocation r = {at, field, symbol};
        a->relocations[a->relocation_count++] = r;
    }
}

// A `b` or `bl` to the symbol, which the linker fills in or sends to a stub (which overwrites x16).
static void branch_to(Assembler *a, bool link, u32 symbol) {
    relocate(a, here(a), FieldBranch26, symbol);
    put(&a->out, branch(link, 0));
}

// Refers to a symbol: `b` or `bl` with a Branch26; a conditional jump as `b.!c +8; b`, since a b.cond
// to another item may need a stub; an address as `adrp; add` with an AdrpAdd.
void asm_refer(Assembler *a, RelativeOp op, u32 symbol) {
    switch (op.kind) {
    case RelJump: branch_to(a, false, symbol); break;
    case RelCall: branch_to(a, true, symbol); a->flags = KUnknown; break;
    case RelJumpIf: {
        Cond c = flags_condition(&a->out, &a->flags, op.condition);
        put(&a->out, branch_cond(invert(c), 2));
        branch_to(a, false, symbol);
        break;
    }
    case RelLoadAddress: {
        u32 rd = op.reg == Rsp ? SCRATCH : machine_x(op.reg);
        relocate(a, here(a), FieldAdrpAdd, symbol);
        put(&a->out, adrp(rd, 0));
        put(&a->out, arith_imm(X, Add, rd, rd, 0));
        if (op.reg == Rsp) put(&a->out, arith_imm(X, Add, SP, SCRATCH, 0));
        break;
    }
    }
}

static void write_words(unsigned char *bytes, u32 at, const u32 *words, size_t n) {
    memcpy(bytes + at, words, n * 4);
}

// Fills in a slot, or gives false if it doesn't reach.
static bool fill(unsigned char *bytes, Fixup f, u32 target) {
    i64 d = distance(f.offset, target);
    u32 words[2];
    bool ok = true;
    switch (f.slot.kind) {
    case SlotBranch:
        if (!branch_word(f.slot.link, d, words)) return false;
        write_words(bytes, f.offset, words, 1);
        return true;
    case SlotCond:
        cond_words(f.slot.cond, d, true, words, &ok);
        if (ok) write_words(bytes, f.offset, words, 2);
        return ok;
    case SlotAddress:
        address_words(f.slot.reg, d, true, words, &ok);
        if (ok) write_words(bytes, f.offset, words, 2);
        return ok;
    }
    return false;
}

// The finished bytes, or NULL for TooLarge. Every label that a jump names must be bound.
unsigned char *asm_finish(const Assembler *a, size_t *len) {
    if (!is_short(a->out.len) || a->too_far) return NULL;
    unsigned char *bytes = malloc(a->out.len ? a->out.len : 1);
    memcpy(bytes, a->out.bytes, a->out.len);
    for (size_t i = 0; i < a->fixup_count; i++) {
        Fixup f = a->fixups[i];
        u32 target = a->labels[f.label];
        if (target == UNBOUND) { fprintf(stderr, "unbound label\n"); abort(); }
        if (!fill(bytes, f, target)) { free(bytes); return NULL; }
    }
    *len = a->out.len;
    return bytes;
}

// Appends finished code: its relocations move with it, and nothing is known of the flags after it.
void asm_append(Assembler *a, const unsigned char *bytes, size_t len, const Relocation *rs, size_t count) {
    u32 start = here(a);
    for (size_t i = 0; i < len; i += 4) { u32 w; memcpy(&w, bytes + i, 4); put(&a->out, w); }
    if (is_short(a->out.len)) {
        for (size_t i = 0; i < count; i++) {
            Relocation r = {add32(start, rs[i].offset), rs[i].field, rs[i].symbol};
            a->relocations[a->relocation_count++] = r;
        }
    }
    a->flags = KUnknown;
}
