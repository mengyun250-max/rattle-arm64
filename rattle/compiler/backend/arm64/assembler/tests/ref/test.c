// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

// Tests of ref.c on this Mac: every sequence it makes runs natively (MAP_JIT) and its results are
// compared with a model of what the x86 instruction would do; the golden sequences are also written
// as .s files for run.sh to assemble with clang and diff word by word.
//
//   1. the flag table: 12 conditions x {cmp, sub, adds, and, or+tst, xor+tst, ucomis double and single
//      with NaN, infinities, zeros and subnormals}, read through cset, csel, a jump to a label (both
//      ways, near and over 2 MiB), a conditional jump to a symbol and an explicit Relative distance,
//      and read twice in a row (a CFINV that one read emits must not spoil the next);
//   2. carries: sub 1; adc 0, 128-bit add/adc, sub/sbb and cmp/sbb with every condition, and adc or
//      sbb after and, add and cmp (cfinv placement);
//   3. Locked at each width: swap, add and compare-swap, with rax, r, memory and the flags;
//   4. Wide: load, store, equal, signs and spread, at offsets that need each address form; and the
//      float lowerings (add, sub, mul, div, sqrt, each rounding, fma, conversions with x86's 2^63 for
//      NaN and out of range);
//   5. labels and relaxation: forward and backward jumps, b.cond over 2 MiB both ways, adr slots far
//      and near, finish_before-style joining, and the plan's `l: b.ne l; b l; bl sym; adr; ret`.

#include "ref.c"

#include <libkern/OSCacheControl.h>
#include <math.h>
#include <pthread.h>
#include <sys/mman.h>

// The sanitizers check ref.c, the twin of the crate. The x86 model and the harness wrap on purpose.
#pragma clang attribute push(__attribute__((no_sanitize("integer", "implicit-conversion"))), apply_to = function)

static int failures;
static long checks;
#define CHECK(cond, ...) do { checks++; if (!(cond)) { failures++; if (failures < 40) { fprintf(stderr, "FAIL %s:%d: ", __FILE__, __LINE__); fprintf(stderr, __VA_ARGS__); fprintf(stderr, "\n"); } } } while (0)

// ---- JIT

typedef u64 (*Snippet)(u64, u64, u64, u64);
static u32 *jit;
static const size_t JIT_BYTES = 16u << 20;

static void jit_open(void) {
    jit = mmap(NULL, JIT_BYTES, PROT_READ | PROT_WRITE | PROT_EXEC, MAP_PRIVATE | MAP_ANON | MAP_JIT, -1, 0);
    if (jit == MAP_FAILED) { perror("mmap MAP_JIT"); exit(2); }
}

static void jit_load(const unsigned char *bytes, size_t len) {
    if (len > JIT_BYTES) { fprintf(stderr, "snippet too large\n"); exit(2); }
    pthread_jit_write_protect_np(0);
    memcpy(jit, bytes, len);
    pthread_jit_write_protect_np(1);
    sys_icache_invalidate(jit, len);
}

static u64 jit_call(u64 a, u64 b, u64 c, u64 d) { return ((Snippet)(void *)jit)(a, b, c, d); }

// Code and the flags kind, as encode.rt's callers hold them.
typedef struct { Buf out; Flags flags; } Machine;

static u64 run_machine(const Machine *m, u64 a, u64 b, u64 c, u64 d) {
    jit_load(m->out.bytes, m->out.len);
    return jit_call(a, b, c, d);
}

static void reset(Machine *m) { m->out.len = 0; m->flags = KUnknown; }

// ---- A model of x86 flags

typedef struct { bool cf, zf, sf, of, pf; } X86Flags;

static bool parity(u64 r) { return (__builtin_popcount((unsigned)(r & 0xFF)) & 1) == 0; }

static X86Flags x86_result(u64 r, bool cf, bool of) {
    X86Flags f = {cf, r == 0, (r >> 63) != 0, of, parity(r)};
    return f;
}
static X86Flags x86_sub(u64 a, u64 b, u64 borrow) {
    u64 r = a - b - borrow;
    bool cf = (unsigned __int128)a < (unsigned __int128)b + borrow;
    bool of = (((a ^ b) & (a ^ r)) >> 63) != 0;
    return x86_result(r, cf, of);
}
static X86Flags x86_add(u64 a, u64 b, u64 carry) {
    u64 r = a + b + carry;
    bool cf = ((unsigned __int128)a + b + carry) >> 64 != 0;
    bool of = ((~(a ^ b) & (a ^ r)) >> 63) != 0;
    return x86_result(r, cf, of);
}
static X86Flags x86_logic(u64 r) { return x86_result(r, false, false); }
static X86Flags x86_ucomis(double a, double b) {
    X86Flags f = {false, false, false, false, false};
    if (isnan(a) || isnan(b)) { f.zf = f.pf = f.cf = true; }
    else if (a < b) f.cf = true;
    else if (a == b) f.zf = true;
    return f;
}

static bool x86_holds(Condition c, X86Flags f) {
    switch (c) {
    case Below: return f.cf;
    case AboveOrEqual: return !f.cf;
    case Equal: return f.zf;
    case NotEqual: return !f.zf;
    case BelowOrEqual: return f.cf || f.zf;
    case Above: return !f.cf && !f.zf;
    case Parity: return f.pf;
    case NoParity: return !f.pf;
    case Less: return f.sf != f.of;
    case GreaterOrEqual: return f.sf == f.of;
    case LessOrEqual: return f.zf || f.sf != f.of;
    case Greater: return !f.zf && f.sf == f.of;
    }
    return false;
}

static const char *condition_name[CONDITIONS] = {
    "b", "ae", "e", "ne", "be", "a", "p", "np", "l", "ge", "le", "g"
};

// ---- What the tests lower themselves, as encode.rt (P3.4b) does in the crate: the flag-setting ALU
// ops, Set and Cmov.

static void alu(Machine *m, AluOp op, u32 rd, u32 rn) {
    Buf *o = &m->out;
    switch (op) {
    case AluAdd: put(o, arith_reg(X, Adds, rd, rd, rn, Lsl, 0)); m->flags = KAddLike; break;
    case AluSub: put(o, arith_reg(X, Subs, rd, rd, rn, Lsl, 0)); m->flags = KSubLike; break;
    case AluCmp: put(o, arith_reg(X, Subs, ZR, rd, rn, Lsl, 0)); m->flags = KSubLike; break;
    case AluAnd: put(o, logic_reg(X, Ands, false, rd, rd, rn, Lsl, 0)); m->flags = KLogic; break;
    case AluOr:
        put(o, logic_reg(X, Orr, false, rd, rd, rn, Lsl, 0));
        put(o, logic_reg(X, Ands, false, ZR, rd, rd, Lsl, 0));
        m->flags = KLogic;
        break;
    case AluXor:
        put(o, logic_reg(X, Eor, false, rd, rd, rn, Lsl, 0));
        put(o, logic_reg(X, Ands, false, ZR, rd, rd, Lsl, 0));
        m->flags = KLogic;
        break;
    case AluAdc:
        flags_carry(o, &m->flags, KAddLike);
        put(o, carry(X, Adds, rd, rd, rn));
        m->flags = KAddLike;
        break;
    case AluSbb:
        flags_carry(o, &m->flags, KSubLike);
        put(o, carry(X, Subs, rd, rd, rn));
        m->flags = KSubLike;
        break;
    }
}

// rd = 1 where the condition holds, else 0.
static void set_bit(Machine *m, Condition c, u32 rd) {
    Cond a = flags_condition(&m->out, &m->flags, c);
    put(&m->out, cset(X, rd, a));
}

// rd = rn where the condition holds.
static void cmov(Machine *m, Condition c, u32 rd, u32 rn) {
    Cond a = flags_condition(&m->out, &m->flags, c);
    put(&m->out, select_(X, Csel, rd, rn, rd, a));
}

static X86Flags x86_alu(AluOp op, u64 a, u64 b, bool cf_in, u64 *result) {
    X86Flags f;
    switch (op) {
    case AluAdd: f = x86_add(a, b, 0); *result = a + b; break;
    case AluSub: f = x86_sub(a, b, 0); *result = a - b; break;
    case AluCmp: f = x86_sub(a, b, 0); *result = a; break;
    case AluAnd: *result = a & b; f = x86_logic(*result); break;
    case AluOr: *result = a | b; f = x86_logic(*result); break;
    case AluXor: *result = a ^ b; f = x86_logic(*result); break;
    case AluAdc: f = x86_add(a, b, cf_in); *result = a + b + cf_in; break;
    case AluSbb: f = x86_sub(a, b, cf_in); *result = a - b - cf_in; break;
    default: abort();
    }
    return f;
}

static const u64 EDGES[] = {
    0, 1, 2, 0x7FFFFFFFFFFFFFFF, 0x8000000000000000, 0x8000000000000001, 0xFFFFFFFFFFFFFFFF,
    0xFFFFFFFFFFFFFFFE, 0x00000000FFFFFFFF, 0x0000000100000000, 0x5555555555555555, 0xAAAAAAAAAAAAAAAA,
    0x0123456789ABCDEF,
};
#define EDGE_COUNT (sizeof EDGES / sizeof EDGES[0])

// =====================================================================================================
// 1. The flag table
// =====================================================================================================

static Machine m;

static void ret_x(u32 r) {
    if (r != 0) put(&m.out, mov_reg(X, 0, r));
    put(&m.out, ret());
}

// Set and Cmov after an integer op on x0, x1.
static void integer_table(void) {
    const AluOp ops[] = {AluCmp, AluSub, AluAdd, AluAnd, AluOr, AluXor};
    for (size_t o = 0; o < 6; o++) {
        for (size_t i = 0; i < EDGE_COUNT; i++) {
            for (size_t j = 0; j < EDGE_COUNT; j++) {
                u64 a = EDGES[i], b = EDGES[j], result;
                X86Flags f = x86_alu(ops[o], a, b, false, &result);
                for (int c = 0; c < CONDITIONS; c++) {
                    if (c == Parity || c == NoParity) continue;
                    bool want = x86_holds((Condition)c, f);
                    // Set
                    reset(&m);
                    alu(&m, ops[o], 0, 1);
                    set_bit(&m, (Condition)c, 2);
                    ret_x(2);
                    u64 got = run_machine(&m, a, b, 0, 0);
                    CHECK(got == (u64)want, "set%s after op %zu %llx,%llx: got %llu want %d", condition_name[c], o,
                          (unsigned long long)a, (unsigned long long)b, (unsigned long long)got, want);
                    // Cmov: x2 = 111, x3 = 222
                    reset(&m);
                    alu(&m, ops[o], 0, 1);
                    cmov(&m, (Condition)c, 2, 3);
                    ret_x(2);
                    got = run_machine(&m, a, b, 111, 222);
                    CHECK(got == (want ? 222u : 111u), "cmov%s after op %zu: got %llu", condition_name[c], o,
                          (unsigned long long)got);
                }
            }
        }
    }
}

static const double FLOATS[] = {
    0.0, -0.0, 1.0, -1.0, 1.5, INFINITY, -INFINITY, NAN, -NAN, 5e-324, -5e-324, 1.7976931348623157e308,
};
#define FLOAT_COUNT (sizeof FLOATS / sizeof FLOATS[0])

static u64 bits_d(double d) { u64 b; memcpy(&b, &d, 8); return b; }
static u64 bits_s(float f) { u32 b; memcpy(&b, &f, 4); return b; }

// ucomis xmm0, xmm1 after fmov d0/s0, d1/s1 from x0, x1.
static void float_table(void) {
    for (int precision = 0; precision < 2; precision++) {
        Precision p = precision ? Double : Single;
        for (size_t i = 0; i < FLOAT_COUNT; i++) {
            for (size_t j = 0; j < FLOAT_COUNT; j++) {
                double a = FLOATS[i], b = FLOATS[j];
                X86Flags f = p == Double ? x86_ucomis(a, b) : x86_ucomis((float)a, (float)b);
                u64 xa = p == Double ? bits_d(a) : bits_s((float)a);
                u64 xb = p == Double ? bits_d(b) : bits_s((float)b);
                for (int c = 0; c < CONDITIONS; c++) {
                    bool want = x86_holds((Condition)c, f);
                    for (int form = 0; form < 2; form++) {
                        reset(&m);
                        Float ff = p == Double ? FD : FS;
                        put(&m.out, convert(p == Double ? X : W, ff, FromGeneral, 0, 0));
                        put(&m.out, convert(p == Double ? X : W, ff, FromGeneral, 1, 1));
                        machine_ucomis(&m.out, &m.flags, p, Xmm0, Xmm1);
                        if (form == 0) set_bit(&m, (Condition)c, 2);
                        else cmov(&m, (Condition)c, 2, 3);
                        ret_x(2);
                        u64 got = run_machine(&m, xa, xb, 111, 222);
                        u64 expect = form == 0 ? (u64)want : (want ? 222u : 111u);
                        CHECK(got == expect, "%s %s ucomis %g,%g: got %llu want %llu", form ? "cmov" : "set",
                              condition_name[c], a, b, (unsigned long long)got, (unsigned long long)expect);
                    }
                }
            }
        }
    }
}

// A jump to a label, forward or back, near or over `gap` bytes of nops, after `producer`.
// The code returns 2 where it jumped and 1 where it fell through.
typedef void (*Producer)(Machine *);
static AluOp producer_op;
static Precision producer_precision;
static void integer_producer(Machine *mm) { alu(mm, producer_op, 0, 1); }
static void float_producer(Machine *mm) {
    Float ff = producer_precision == Double ? FD : FS;
    Size s = producer_precision == Double ? X : W;
    put(&mm->out, convert(s, ff, FromGeneral, 0, 0));
    put(&mm->out, convert(s, ff, FromGeneral, 1, 1));
    machine_ucomis(&mm->out, &mm->flags, producer_precision, Xmm0, Xmm1);
}

static Assembler A, B;

// The assembler starts with the same two fields, so the producers can write into it.
#define AM(a) ((Machine *)(void *)(a))
_Static_assert(offsetof(Assembler, out) == offsetof(Machine, out) && offsetof(Assembler, flags) == offsetof(Machine, flags),
               "Assembler starts as Machine");

static void pad(Assembler *a, size_t gap) { for (size_t i = 0; i < gap; i += 4) put(&a->out, nop()); }

static void returns(Assembler *a, u32 value) {
    put(&a->out, move_wide(X, Movz, 0, 0, value));
    put(&a->out, ret());
}

static u64 run_assembler(const Assembler *a, u64 x0, u64 x1) {
    size_t len;
    unsigned char *bytes = asm_finish(a, &len);
    if (!bytes) { fprintf(stderr, "finish: TooLarge\n"); failures++; return 99; }
    jit_load(bytes, len);
    free(bytes);
    return jit_call(x0, x1, 0, 0);
}

static void jump_case(Producer produce, Condition c, bool backward, size_t gap, u64 x0, u64 x1, bool want) {
    asm_new(&A);
    RelativeOp op = {RelJumpIf, c, Rax};
    if (!backward) {
        u32 l = asm_new_label(&A);
        produce(AM(&A));
        asm_jump(&A, op, l);
        returns(&A, 1);
        pad(&A, gap);
        asm_bind(&A, l);
        returns(&A, 2);
    } else {
        u32 start = asm_new_label(&A);
        RelativeOp to = {RelJump, Below, Rax};
        asm_jump(&A, to, start);
        u32 l = asm_label_here(&A);
        returns(&A, 2);
        pad(&A, gap);
        asm_bind(&A, start);
        produce(AM(&A));
        asm_jump(&A, op, l);
        returns(&A, 1);
    }
    u64 got = run_assembler(&A, x0, x1);
    CHECK(got == (want ? 2u : 1u), "j%s %s gap %zu (%llx,%llx): got %llu want %d", condition_name[c],
          backward ? "back" : "forward", gap, (unsigned long long)x0, (unsigned long long)x1,
          (unsigned long long)got, want);
}

// A conditional jump to a symbol: the relocation is filled as the linker would, with the symbol's
// code at the end.
static void refer_case(Producer produce, Condition c, u64 x0, u64 x1, bool want) {
    asm_new(&A);
    RelativeOp op = {RelJumpIf, c, Rax};
    produce(AM(&A));
    asm_refer(&A, op, 7);
    returns(&A, 1);
    u32 symbol_at = here(&A);
    returns(&A, 2);
    size_t len;
    unsigned char *bytes = asm_finish(&A, &len);
    for (size_t i = 0; i < A.relocation_count; i++) {
        Relocation r = A.relocations[i];
        CHECK(r.field == FieldBranch26 && r.symbol == 7, "refer relocation");
        u32 w;
        memcpy(&w, bytes + r.offset, 4);
        w |= imm_branch26(distance(r.offset, symbol_at)).value;
        memcpy(bytes + r.offset, &w, 4);
    }
    jit_load(bytes, len);
    free(bytes);
    u64 got = jit_call(x0, x1, 0, 0);
    CHECK(got == (want ? 2u : 1u), "refer j%s (%llx,%llx): got %llu", condition_name[c], (unsigned long long)x0,
          (unsigned long long)x1, (unsigned long long)got);
}

static void jump_table(void) {
    const AluOp ops[] = {AluCmp, AluAdd, AluAnd, AluXor};
    const size_t gaps[] = {0, 64};
    for (size_t o = 0; o < 4; o++) {
        producer_op = ops[o];
        for (size_t i = 0; i < EDGE_COUNT; i += 2) {
            for (size_t j = 0; j < EDGE_COUNT; j++) {
                u64 a = EDGES[i], b = EDGES[j], result;
                X86Flags f = x86_alu(ops[o], a, b, false, &result);
                for (int c = 0; c < CONDITIONS; c++) {
                    if (c == Parity || c == NoParity) continue;
                    bool want = x86_holds((Condition)c, f);
                    for (int back = 0; back < 2; back++)
                        for (size_t g = 0; g < 2; g++) jump_case(integer_producer, (Condition)c, back, gaps[g], a, b, want);
                    refer_case(integer_producer, (Condition)c, a, b, want);
                }
            }
        }
    }
    for (int precision = 0; precision < 2; precision++) {
        producer_precision = precision ? Double : Single;
        for (size_t i = 0; i < FLOAT_COUNT; i++) {
            for (size_t j = 0; j < FLOAT_COUNT; j++) {
                double a = FLOATS[i], b = FLOATS[j];
                bool dbl = producer_precision == Double;
                X86Flags f = dbl ? x86_ucomis(a, b) : x86_ucomis((float)a, (float)b);
                u64 xa = dbl ? bits_d(a) : bits_s((float)a), xb = dbl ? bits_d(b) : bits_s((float)b);
                for (int c = 0; c < CONDITIONS; c++) {
                    bool want = x86_holds((Condition)c, f);
                    for (int back = 0; back < 2; back++) jump_case(float_producer, (Condition)c, back, 16, xa, xb, want);
                    refer_case(float_producer, (Condition)c, xa, xb, want);
                }
            }
        }
    }
}

// Over 2 MiB: every condition once per kind, both ways, so each form (one, either, both) goes far.
static void far_jumps(void) {
    const size_t gap = (2u << 20) + 64;
    producer_op = AluCmp;
    for (int c = 0; c < CONDITIONS; c++) {
        if (c == Parity || c == NoParity) continue;
        for (int k = 0; k < 3; k++) {
            u64 a = EDGES[k * 3], b = EDGES[k * 2 + 1], r;
            bool want = x86_holds((Condition)c, x86_alu(AluCmp, a, b, false, &r));
            jump_case(integer_producer, (Condition)c, false, gap, a, b, want);
            jump_case(integer_producer, (Condition)c, true, gap, a, b, want);
        }
    }
    producer_op = AluAdd;
    for (int c = 0; c < CONDITIONS; c++) {
        if (c == Parity || c == NoParity) continue;
        u64 a = 0xFFFFFFFFFFFFFFFF, b = 1, r;
        bool want = x86_holds((Condition)c, x86_alu(AluAdd, a, b, false, &r));
        jump_case(integer_producer, (Condition)c, false, gap, a, b, want);
        jump_case(integer_producer, (Condition)c, true, gap, a, b, want);
    }
    producer_precision = Double;
    const double pairs[][2] = {{1, 2}, {2, 1}, {1, 1}, {NAN, 1}};
    for (int c = 0; c < CONDITIONS; c++) {
        for (int k = 0; k < 4; k++) {
            double a = pairs[k][0], b = pairs[k][1];
            bool want = x86_holds((Condition)c, x86_ucomis(a, b));
            jump_case(float_producer, (Condition)c, false, gap, bits_d(a), bits_d(b), want);
            jump_case(float_producer, (Condition)c, true, gap, bits_d(a), bits_d(b), want);
        }
    }
}

// =====================================================================================================
// 2. Carries
// =====================================================================================================

// x0:x1 op x2:x3 as (low op, high op), then the condition into x0. Returns the A64 result.
static u64 pair_case(AluOp low, AluOp high, Condition c, u64 al, u64 ah, u64 bl, u64 bh, bool set) {
    reset(&m);
    alu(&m, low, 0, 2);
    alu(&m, high, 1, 3);
    if (set) { set_bit(&m, c, 0); put(&m.out, ret()); }
    else ret_x(1);
    return run_machine(&m, al, ah, bl, bh);
}

static void carries(void) {
    // sub 1; adc 0: decrements unless zero.
    for (size_t i = 0; i < EDGE_COUNT; i++) {
        u64 x = EDGES[i], r1, r2;
        X86Flags f = x86_alu(AluSub, x, 1, false, &r1);
        x86_alu(AluAdc, r1, 0, f.cf, &r2);
        reset(&m);
        put(&m.out, move_wide(X, Movz, 1, 0, 1));
        put(&m.out, move_wide(X, Movz, 2, 0, 0));
        alu(&m, AluSub, 0, 1);
        alu(&m, AluAdc, 0, 2);
        ret_x(0);
        u64 got = run_machine(&m, x, 0, 0, 0);
        CHECK(got == r2, "sub 1; adc 0 of %llx: got %llx want %llx", (unsigned long long)x, (unsigned long long)got,
              (unsigned long long)r2);
    }
    // Pairs: (add, adc), (sub, sbb), (cmp, sbb), and mixed polarities.
    const AluOp lows[] = {AluAdd, AluSub, AluCmp, AluAnd, AluAnd, AluAdd, AluCmp, AluXor};
    const AluOp highs[] = {AluAdc, AluSbb, AluSbb, AluAdc, AluSbb, AluSbb, AluAdc, AluAdc};
    for (size_t p = 0; p < 8; p++) {
        for (size_t i = 0; i < EDGE_COUNT; i += 3) {
            for (size_t j = 0; j < EDGE_COUNT; j += 2) {
                for (size_t k = 0; k < EDGE_COUNT; k += 3) {
                    for (size_t l = 0; l < EDGE_COUNT; l += 2) {
                        u64 al = EDGES[i], ah = EDGES[j], bl = EDGES[k], bh = EDGES[l], rl, rh;
                        X86Flags fl = x86_alu(lows[p], al, bl, false, &rl);
                        X86Flags fh = x86_alu(highs[p], ah, bh, fl.cf, &rh);
                        u64 got = pair_case(lows[p], highs[p], Below, al, ah, bl, bh, false);
                        CHECK(got == rh, "pair %zu high: got %llx want %llx", p, (unsigned long long)got,
                              (unsigned long long)rh);
                        for (int c = 0; c < CONDITIONS; c++) {
                            if (c == Parity || c == NoParity) continue;
                            bool want = x86_holds((Condition)c, fh);
                            got = pair_case(lows[p], highs[p], (Condition)c, al, ah, bl, bh, true);
                            CHECK(got == (u64)want, "pair %zu set%s: got %llu want %d", p, condition_name[c],
                                  (unsigned long long)got, want);
                        }
                    }
                }
            }
        }
    }
    // The 128-bit compare from long/comparison.rt: mov rcx, hi; cmp lo, lo'; sbb rcx, hi'; setl/setb.
    for (size_t i = 0; i < EDGE_COUNT; i++) {
        for (size_t j = 0; j < EDGE_COUNT; j++) {
            unsigned __int128 a = ((unsigned __int128)EDGES[i] << 64) | EDGES[(i + 5) % EDGE_COUNT];
            unsigned __int128 b = ((unsigned __int128)EDGES[j] << 64) | EDGES[(j + 3) % EDGE_COUNT];
            bool below = a < b, less = (__int128)a < (__int128)b;
            u64 got_b = pair_case(AluCmp, AluSbb, Below, (u64)a, (u64)(a >> 64), (u64)b, (u64)(b >> 64), true);
            u64 got_l = pair_case(AluCmp, AluSbb, Less, (u64)a, (u64)(a >> 64), (u64)b, (u64)(b >> 64), true);
            u64 got_ae = pair_case(AluCmp, AluSbb, AboveOrEqual, (u64)a, (u64)(a >> 64), (u64)b, (u64)(b >> 64), true);
            u64 got_ge = pair_case(AluCmp, AluSbb, GreaterOrEqual, (u64)a, (u64)(a >> 64), (u64)b, (u64)(b >> 64), true);
            CHECK(got_b == below && got_l == less && got_ae == !below && got_ge == !less, "128-bit compare");
        }
    }
    // cfinv appears exactly where the polarity differs.
    // A CFINV appears exactly where the polarity differs.
    const Flags befores[] = {KSubLike, KAddLike, KLogic, KFloat};
    const size_t adc_words[] = {1, 0, 0, 1}, sbb_words[] = {0, 1, 1, 0};
    for (int k = 0; k < 4; k++) {
        Buf b = {0};
        Flags f = befores[k];
        flags_carry(&b, &f, KAddLike);
        CHECK(b.len == 4 * adc_words[k] && f == KAddLike, "adc after kind %d: %zu bytes", k, b.len);
        b.len = 0;
        f = befores[k];
        flags_carry(&b, &f, KSubLike);
        CHECK(b.len == 4 * sbb_words[k] && f == KSubLike, "sbb after kind %d: %zu bytes", k, b.len);
        free(b.bytes);
    }
}

// =====================================================================================================
// 3. Locked
// =====================================================================================================

static u64 memory_word[8];

static u64 width_mask(Width w) { return w == Bits64 ? ~(u64)0 : ((u64)1 << bits_of(w)) - 1; }

// x86: what the op leaves in rax, r and memory, and its flags.
static void x86_locked(LockedOp op, Width w, u64 *mem, u64 *rax, u64 *r, X86Flags *f) {
    u64 mask = width_mask(w);
    u64 old = *mem & mask;
    switch (op) {
    case LockSwap:
        *mem = (*mem & ~mask) | (*r & mask);
        *r = w == Bits32 ? old : w == Bits64 ? old : (*r & ~mask) | old;
        break;
    case LockAdd: {
        u64 sum = (old + *r) & mask;
        *mem = (*mem & ~mask) | sum;
        *r = w == Bits32 ? old : w == Bits64 ? old : (*r & ~mask) | old;
        break;
    }
    case LockCompareSwap: {
        u64 expected = *rax & mask;
        u32 shift = 64 - bits_of(w);
        *f = x86_sub(expected << shift, old << shift, 0);
        if (expected == old) {
            *mem = (*mem & ~mask) | (*r & mask);
        } else {
            *rax = w == Bits32 ? old : w == Bits64 ? old : (*rax & ~mask) | old;
        }
        break;
    }
    }
}

// Runs a Locked op with rax = x6, r = rcx (x3), memory at [rdx + offset] (x2).
static void locked_case(LockedOp op, Width w, i32 offset, u64 mem0, u64 rax0, u64 r0) {
    for (int c = -1; c < CONDITIONS; c++) {
        if (c == Parity || c == NoParity) continue;
        if (c >= 0 && op != LockCompareSwap) break;
        reset(&m);
        put(&m.out, mov_reg(X, 6, 0));         // rax = x0
        put(&m.out, mov_reg(X, 3, 1));         // rcx = x1
        Address a = {Rdx, offset};
        machine_locked(&m.out, &m.flags, op, w, a, Rcx);
        if (c >= 0) {
            set_bit(&m, (Condition)c, 0);
            put(&m.out, ret());
        } else {
            // Returns rax in x0, and r in x9 is stored to memory_word[4], which x3 points at? Keep it
            // simple: x0 = rax, and r goes through x4 = &out.
            put(&m.out, load_store_scaled(Store, Eight, 3, 4, 0));
            ret_x(6);
        }
        memset(memory_word, 0, sizeof memory_word);
        memcpy((char *)&memory_word[2] + 0, &mem0, 8);
        u64 out = 0;
        u64 base = (u64)(uintptr_t)&memory_word[2] - (u64)(i64)offset;
        jit_load(m.out.bytes, m.out.len);
        u64 got = ((u64 (*)(u64, u64, u64, u64, u64 *))(void *)jit)(rax0, r0, base, 0, &out);
        u64 mem = mem0, rax = rax0, r = r0;
        X86Flags f = {0};
        x86_locked(op, w, &mem, &rax, &r, &f);
        if (c >= 0) {
            bool want = x86_holds((Condition)c, f);
            CHECK(got == (u64)want, "cas%d set%s mem %llx rax %llx: got %llu want %d", (int)bits_of(w),
                  condition_name[c], (unsigned long long)mem0, (unsigned long long)rax0, (unsigned long long)got, want);
        } else {
            CHECK(memory_word[2] == mem && got == rax && out == r,
                  "locked %d w%d off %d: mem %llx/%llx rax %llx/%llx r %llx/%llx", op, (int)bits_of(w), offset,
                  (unsigned long long)memory_word[2], (unsigned long long)mem, (unsigned long long)got,
                  (unsigned long long)rax, (unsigned long long)out, (unsigned long long)r);
        }
    }
}

static void locked(void) {
    const Width widths[] = {Bits8, Bits16, Bits32, Bits64};
    const i32 offsets[] = {0, 8, -16, 4095 * 8, 1 << 20, -(1 << 20) - 24, 0x12345};
    const u64 mems[] = {0x1122334455667788, 0xFFFFFFFFFFFFFF80, 0x8000000000000000};
    for (int op = 0; op < 3; op++)
        for (int w = 0; w < 4; w++)
            for (int o = 0; o < 7; o++)
                for (int k = 0; k < 3; k++) {
                    u64 mem0 = mems[k];
                    u64 r0 = 0xA5A5A5A5A5A5A5A5u ^ (u64)o;
                    // rax equal to memory at the width, and not.
                    u64 equal = 0xDEADBEEF00000000u | (mem0 & width_mask(widths[w]));
                    if (widths[w] == Bits64) equal = mem0;
                    locked_case((LockedOp)op, widths[w], offsets[o], mem0, equal, r0);
                    locked_case((LockedOp)op, widths[w], offsets[o], mem0, equal ^ 1, r0);
                    locked_case((LockedOp)op, widths[w], offsets[o], mem0, equal ^ 0x80, r0);
                }
}

// =====================================================================================================
// 4. Wide
// =====================================================================================================

static u64 wide_buffer[4096];

static void wide(void) {
    const i32 offsets[] = {0, 16, -32, 1008, -1024, 1024, 8, 3, 4100, -5000, 100000};
    const u64 src[4] = {0x8000000000000001, 0x7FFFFFFFFFFFFFFF, 0xFFFFFFFFFFFFFFFF, 0x0123456789ABCDEF};
    const u64 other[4] = {0x8000000000000001, 0x7FFFFFFFFFFFFFFE, 0xFFFFFFFFFFFFFFFF, 0};
    for (size_t o = 0; o < sizeof offsets / sizeof offsets[0]; o++) {
        i32 off = offsets[o];
        // LoadWide [rdi + off] with rdi = mid - off; StoreWide [rsi]; SignsWide rax; EqualWide [rdx];
        // StoreWide [rcx - 64].
        char *mid = (char *)wide_buffer + 16384;
        memset(wide_buffer, 0, sizeof wide_buffer);
        memcpy(mid, src, 32);
        u64 stored[4] = {0}, equal[4] = {0};
        reset(&m);
        Address load = {Rdi, off}, store = {Rsi, 0}, eq = {Rdx, 0}, store2 = {Rcx, -64};
        machine_load_wide(&m.out, load);
        machine_store_wide(&m.out, store);
        machine_signs_wide(&m.out, Rax);
        machine_equal_wide(&m.out, eq);
        machine_store_wide(&m.out, store2);
        ret_x(6);
        u64 got = run_machine(&m, (u64)(uintptr_t)mid - (u64)(i64)off, (u64)(uintptr_t)stored, (u64)(uintptr_t)other,
                              (u64)(uintptr_t)equal + 64);
        CHECK(memcmp(stored, src, 32) == 0, "wide load/store at %d", off);
        u64 signs = 0;
        for (int q = 0; q < 4; q++) signs |= (src[q] >> 63) << q;
        CHECK(got == signs, "signs at %d: got %llx want %llx", off, (unsigned long long)got, (unsigned long long)signs);
        for (int q = 0; q < 4; q++) CHECK(equal[q] == (src[q] == other[q] ? ~(u64)0 : 0), "equal quarter %d", q);
    }
    // SpreadWide xmm3, then StoreWide [rdi], ClearHighHalves, StoreWide [rsi].
    u64 out1[4] = {0}, out2[4] = {9, 9, 9, 9};
    reset(&m);
    put(&m.out, convert(X, FD, FromGeneral, 3, 2));
    machine_spread_wide(&m.out, Xmm3);
    Address a1 = {Rdi, 0}, a2 = {Rsi, 0};
    machine_store_wide(&m.out, a1);
    machine_store_wide(&m.out, a2);
    put(&m.out, ret());
    run_machine(&m, (u64)(uintptr_t)out1, (u64)(uintptr_t)out2, 0x0BADF00D12345678, 0);
    for (int q = 0; q < 4; q++) CHECK(out1[q] == 0x0BADF00D12345678, "spread %d", q);
    for (int q = 0; q < 4; q++) CHECK(out2[q] == 0x0BADF00D12345678, "spread, stored twice %d", q);
}

// =====================================================================================================
// 5. Labels, relaxation and golden words
// =====================================================================================================

static FILE *golden(const char *name, const char *dir) {
    char path[512];
    snprintf(path, sizeof path, "%s/%s", dir, name);
    FILE *f = fopen(path, "w");
    if (!f) { perror(path); exit(2); }
    return f;
}

static void write_expect(const char *dir, const char *name, const unsigned char *bytes, size_t len) {
    FILE *f = golden(name, dir);
    for (size_t i = 0; i < len; i += 4) { u32 w; memcpy(&w, bytes + i, 4); fprintf(f, "%08x\n", w); }
    fclose(f);
}

// The plan's case, plus every slot form near: words for clang, relocations listed.
static void plan_case(const char *dir) {
    asm_new(&A);
    u32 l = asm_label_here(&A);
    alu(AM(&A), AluCmp, 0, 1);
    RelativeOp jne = {RelJumpIf, NotEqual, Rax}, jmp = {RelJump, Below, Rax}, call = {RelCall, Below, Rax};
    asm_jump(&A, jne, l);
    asm_jump(&A, jmp, l);
    asm_refer(&A, call, 1);
    RelativeOp lea = {RelLoadAddress, Below, Rax};
    asm_jump(&A, lea, l);
    asm_refer(&A, lea, 2);
    // Forward: one of each slot, then the label.
    u32 f = asm_new_label(&A);
    alu(AM(&A), AluCmp, 0, 1);
    RelativeOp jb = {RelJumpIf, Below, Rax};
    asm_jump(&A, jb, f);
    asm_jump(&A, jmp, f);
    asm_jump(&A, lea, f);
    RelativeOp lea_sp = {RelLoadAddress, Below, Rsp};
    asm_jump(&A, lea_sp, f);
    machine_ucomis(&A.out, &A.flags, Double, Xmm0, Xmm1);
    RelativeOp je = {RelJumpIf, Equal, Rax}, jp = {RelJumpIf, Parity, Rax};
    asm_jump(&A, je, f);
    asm_jump(&A, jp, f);
    asm_refer(&A, je, 3);
    asm_refer(&A, jp, 3);
    // After adds, below-or-equal needs C inverted first; then the flags read as SubLike.
    alu(AM(&A), AluAdd, 0, 1);
    RelativeOp jbe = {RelJumpIf, BelowOrEqual, Rax}, ja = {RelJumpIf, Above, Rax};
    asm_jump(&A, jbe, f);
    asm_refer(&A, ja, 3);
    asm_bind(&A, f);
    put(&A.out, ret());
    size_t len;
    unsigned char *bytes = asm_finish(&A, &len);
    write_expect(dir, "plan.expect", bytes, len);
    FILE *s = golden("plan.s", dir);
    fprintf(s,
            ".text\n"
            "l:\n  cmp x0, x1\n  b.ne l\n  b l\n  bl _sym1\n  adr x6, l\n"
            "  adrp x6, _sym2@PAGE\n  add x6, x6, _sym2@PAGEOFF\n"
            "  cmp x0, x1\n  b.lo f\n  nop\n  b f\n  adr x6, f\n  nop\n  adr x16, f\n  nop\n  mov sp, x16\n"
            "  fcmp d0, d1\n  csetm x16, vs\n  axflag\n  rmif x16, #0, #9\n"
            "  b.eq f\n  nop\n  b.vs f\n  nop\n"
            "  b.ne 1f\n  b _sym3\n1:\n  b.vc 2f\n  b _sym3\n2:\n"
            "  adds x0, x0, x1\n  cfinv\n  b.ls f\n  nop\n  b.ls 3f\n  b _sym3\n3:\n"
            "f:\n  ret\n");
    fclose(s);
    FILE *r = golden("plan.relocs", dir);
    for (size_t i = 0; i < A.relocation_count; i++)
        fprintf(r, "%08x %s %u\n", A.relocations[i].offset, A.relocations[i].field == FieldBranch26 ? "Branch26" : "AdrpAdd",
                A.relocations[i].symbol);
    fclose(r);
    free(bytes);
}

// A forward b.cond, adr and b over 2 MiB, then a b.cond and adr back over it: the far forms, in words
// for clang.
static void far_golden(const char *dir) {
    const size_t gap = (2u << 20);
    asm_new(&A);
    u32 s0 = asm_label_here(&A);
    u32 f = asm_new_label(&A);
    alu(AM(&A), AluCmp, 0, 1);
    RelativeOp jg = {RelJumpIf, Greater, Rax}, jmp = {RelJump, Below, Rax}, lea = {RelLoadAddress, Below, R8};
    asm_jump(&A, jg, f);
    asm_jump(&A, lea, f);
    asm_jump(&A, jmp, f);
    pad(&A, gap);
    asm_bind(&A, f);
    alu(AM(&A), AluCmp, 0, 1);
    asm_jump(&A, jg, s0);
    asm_jump(&A, lea, s0);
    put(&A.out, ret());
    size_t len;
    unsigned char *bytes = asm_finish(&A, &len);
    write_expect(dir, "far.expect", bytes, len);
    free(bytes);
    FILE *s = golden("far.s", dir);
    long d = 12 + (long)gap;  // from the adr at 12 to f at 24 + gap
    long low = d & 4095, pages = (d - low) / 4096;
    fprintf(s, ".text\ns:\n  cmp x0, x1\n  b.le 1f\n  b f\n1:\n  adr x4, . + %ld\n  add x4, x4, #%ld, lsl #12\n", low, pages);
    fprintf(s, "  b f\n  .rept %zu\n  nop\n  .endr\nf:\n  cmp x0, x1\n  b.le 2f\n  b s\n2:\n", gap / 4);
    d = -(36 + (long)gap);  // from the adr at 36 + gap back to s
    low = d & 4095;
    pages = (d - low) / 4096;
    fprintf(s, "  adr x4, . + %ld\n  sub x4, x4, #%ld, lsl #12\n  ret\n", low, -pages);
    fclose(s);
}

// Each adr form computes the label's address: x0 = forward far, x1 = backward far differences.
static void address_runs(void) {
    const size_t gaps[] = {0, 1u << 20, (1u << 20) + 4096, (3u << 20) + 12, (15u << 20)};
    for (size_t g = 0; g < 5; g++) {
        for (int back = 0; back < 2; back++) {
            asm_new(&A);
            RelativeOp lea = {RelLoadAddress, Below, Rax};
            RelativeOp lea_here = {RelLoadAddress, Below, Rcx};
            if (!back) {
                u32 f = asm_new_label(&A);
                asm_jump(&A, lea, f);              // rax = &f
                u32 me = asm_label_here(&A);       // the next instruction
                asm_jump(&A, lea_here, me);        // rcx = &me
                put(&A.out, arith_reg(X, Sub, 0, 6, 3, Lsl, 0));
                put(&A.out, ret());
                pad(&A, gaps[g]);
                asm_bind(&A, f);
                put(&A.out, ret());
                u64 got = run_assembler(&A, 0, 0);
                u64 want = 4 + 8 + gaps[g] + (gaps[g] < (1u << 20) - 64 ? 0 : 0) ;
                // me is right after the 8-byte slot; f is after: [me: 8 or 4 bytes lea][sub][ret][gap]
                // me's lea is backward to itself: one word. So f - me = 4 + 4 + 4 + gap.
                want = 12 + gaps[g];
                CHECK(got == want, "adr forward gap %zu: got %lld want %lld", gaps[g], (long long)got, (long long)want);
            } else {
                u32 b = asm_label_here(&A);
                put(&A.out, nop());
                pad(&A, gaps[g]);
                asm_jump(&A, lea, b);              // rax = &b
                u32 me = asm_label_here(&A);
                asm_jump(&A, lea_here, me);        // rcx = &me
                put(&A.out, arith_reg(X, Sub, 0, 3, 6, Lsl, 0));
                put(&A.out, ret());
                // enter after the pad: a b at the start jumps over it
                size_t len;
                unsigned char *bytes = asm_finish(&A, &len);
                if (!bytes) { CHECK(false, "adr back gap %zu too large", gaps[g]); continue; }
                u32 skip = branch(false, imm_branch26((i64)(4 + gaps[g])).value);
                memcpy(bytes, &skip, 4);
                jit_load(bytes, len);
                free(bytes);
                u64 got = jit_call(0, 0, 0, 0);
                bool near = gaps[g] + 4 <= (1u << 20);
                u64 want = 4 + gaps[g] + (near ? 4 : 8);
                CHECK(got == want, "adr back gap %zu: got %lld want %lld", gaps[g], (long long)got, (long long)want);
            }
        }
    }
    // Beyond 16 MiB an adr doesn't reach: finish is TooLarge.
    asm_new(&A);
    u32 f = asm_new_label(&A);
    RelativeOp lea = {RelLoadAddress, Below, Rax};
    asm_jump(&A, lea, f);
    pad(&A, 17u << 20);
    asm_bind(&A, f);
    size_t len;
    unsigned char *bytes = asm_finish(&A, &len);
    CHECK(bytes == NULL, "adr over 16 MiB must be TooLarge");
    free(bytes);
}

// finish_before: the first part's relocations stay, the rest's move by its length.
static void joining(void) {
    asm_new(&A);
    asm_new(&B);
    u32 l = asm_label_here(&B);
    alu(AM(&B), AluSub, 0, 1);
    RelativeOp jne = {RelJumpIf, NotEqual, Rax}, jmp = {RelJump, Below, Rax};
    asm_jump(&B, jne, l);
    asm_refer(&B, jmp, 5);
    size_t rest_len;
    unsigned char *rest = asm_finish(&B, &rest_len);
    u32 l2 = asm_label_here(&A);
    alu(AM(&A), AluSub, 0, 1);
    asm_jump(&A, jne, l2);
    asm_refer(&A, jmp, 5);
    size_t first_len = A.out.len;
    asm_append(&A, rest, rest_len, B.relocations, B.relocation_count);
    CHECK(A.flags == KUnknown, "append forgets the flags");
    size_t len;
    unsigned char *bytes = asm_finish(&A, &len);
    CHECK(len == first_len + rest_len && memcmp(bytes, rest, rest_len) == 0 && memcmp(bytes + first_len, rest, rest_len) == 0,
          "joined bytes");
    CHECK(A.relocation_count == 2 && A.relocations[0].offset == 8 && A.relocations[1].offset == first_len + 8,
          "joined relocations");
    free(bytes);
    free(rest);
}


// Two reads after one producer: the second must still see x86's flags, whatever the first emitted.
static void double_reads(void) {
    const AluOp ops[] = {AluCmp, AluAdd, AluAnd, AluOr};
    for (size_t o = 0; o < 4; o++) {
        for (size_t i = 0; i < EDGE_COUNT; i += 2) {
            for (size_t j = 0; j < EDGE_COUNT; j += 3) {
                u64 a = EDGES[i], b = EDGES[j], r;
                X86Flags f = x86_alu(ops[o], a, b, false, &r);
                for (int c1 = 0; c1 < CONDITIONS; c1++) {
                    for (int c2 = 0; c2 < CONDITIONS; c2++) {
                        if (c1 == Parity || c1 == NoParity || c2 == Parity || c2 == NoParity) continue;
                        reset(&m);
                        alu(&m, ops[o], 0, 1);
                        set_bit(&m, (Condition)c1, 2);
                        set_bit(&m, (Condition)c2, 3);
                        put(&m.out, logic_reg(X, Orr, false, 0, 3, 2, Lsl, 1));
                        put(&m.out, ret());
                        u64 got = run_machine(&m, a, b, 0, 0);
                        u64 want = (u64)x86_holds((Condition)c1, f) * 2 + x86_holds((Condition)c2, f);
                        CHECK(got == want, "set%s then set%s after op %zu: got %llu want %llu", condition_name[c1],
                              condition_name[c2], o, (unsigned long long)got, (unsigned long long)want);
                    }
                }
            }
        }
    }
    // The same after ucomis, which baseline reads twice for == and != (Equal and NoParity).
    for (size_t i = 0; i < FLOAT_COUNT; i++) {
        for (size_t j = 0; j < FLOAT_COUNT; j++) {
            double a = FLOATS[i], b = FLOATS[j];
            X86Flags f = x86_ucomis(a, b);
            for (int c1 = 0; c1 < CONDITIONS; c1++) {
                for (int c2 = 0; c2 < CONDITIONS; c2++) {
                    reset(&m);
                    put(&m.out, convert(X, FD, FromGeneral, 0, 0));
                    put(&m.out, convert(X, FD, FromGeneral, 1, 1));
                    machine_ucomis(&m.out, &m.flags, Double, Xmm0, Xmm1);
                    set_bit(&m, (Condition)c1, 2);
                    set_bit(&m, (Condition)c2, 3);
                    put(&m.out, logic_reg(X, Orr, false, 0, 3, 2, Lsl, 1));
                    put(&m.out, ret());
                    u64 got = run_machine(&m, bits_d(a), bits_d(b), 0, 0);
                    u64 want = (u64)x86_holds((Condition)c1, f) * 2 + x86_holds((Condition)c2, f);
                    CHECK(got == want, "ucomis %g,%g: set%s then set%s: got %llu", a, b, condition_name[c1],
                          condition_name[c2], (unsigned long long)got);
                }
            }
        }
    }
}

// ---- Floats: each lowering against C's IEEE result, which is x86's.

static u64 x86_cvtt(double x) {
    if (isnan(x) || x >= 9223372036854775808.0 || x < -9223372036854775808.0) return 0x8000000000000000u;
    return (u64)(i64)x;
}

typedef u64 (*FloatSnippet)(u64, u64, u64);

static u64 float_run(u64 a, u64 b, u64 c) {
    jit_load(m.out.bytes, m.out.len);
    return ((FloatSnippet)(void *)jit)(a, b, c);
}

static void float_ops(void) {
    const double values[] = {0.0, -0.0, 1.0, -1.5, 2.5, 3.5, -2.5, 1e300, -1e-310, INFINITY, -INFINITY, NAN, 0.1,
                             9.2233720368547758e18, -9.2233720368547758e18, 9.2233720368547748e18, 4294967296.5,
                             -4294967297.75, 123456789.123};
    const size_t n = sizeof values / sizeof values[0];
    // rax = x0's double op x1's: ToXmm xmm2, rdi; ToXmm xmm3, rsi; op xmm2, xmm3; FromXmm rax, xmm2
    for (int k = 0; k < 9; k++) {
        for (size_t i = 0; i < n; i++) {
            for (size_t j = 0; j < n; j++) {
                double a = values[i], b = values[j], want;
                FloatOp op = {FloatAdd, TiesEven};
                switch (k) {
                case 0: op.kind = FloatAdd; want = a + b; break;
                case 1: op.kind = FloatSub; want = a - b; break;
                case 2: op.kind = FloatMul; want = a * b; break;
                case 3: op.kind = FloatDiv; want = a / b; break;
                case 4: op.kind = FloatSqrt; want = sqrt(b); break;
                case 5: op.kind = FloatRound; op.rounding = TiesEven; want = nearbyint(b); break;
                case 6: op.kind = FloatRound; op.rounding = TowardNegative; want = floor(b); break;
                case 7: op.kind = FloatRound; op.rounding = TowardPositive; want = ceil(b); break;
                default: op.kind = FloatRound; op.rounding = TowardZero; want = trunc(b); break;
                }
                reset(&m);
                machine_to_xmm(&m.out, Xmm2, Rdi);
                machine_to_xmm(&m.out, Xmm3, Rsi);
                machine_float(&m.out, op, Double, Xmm2, Xmm3);
                machine_from_xmm(&m.out, Double, Rax, Xmm2);
                ret_x(6);
                u64 got = float_run(bits_d(a), bits_d(b), 0);
                bool same = got == bits_d(want) || (isnan(want) && isnan(*(double *)&got));
                CHECK(same, "float op %d (%g, %g): got %llx want %llx", k, a, b, (unsigned long long)got,
                      (unsigned long long)bits_d(want));
                // Single: the same on floats.
                float fa = (float)a, fb = (float)b, fw;
                switch (k) {
                case 0: fw = fa + fb; break;
                case 1: fw = fa - fb; break;
                case 2: fw = fa * fb; break;
                case 3: fw = fa / fb; break;
                case 4: fw = sqrtf(fb); break;
                case 5: fw = nearbyintf(fb); break;
                case 6: fw = floorf(fb); break;
                case 7: fw = ceilf(fb); break;
                default: fw = truncf(fb); break;
                }
                reset(&m);
                put(&m.out, convert(W, FS, FromGeneral, 2, 0));
                put(&m.out, convert(W, FS, FromGeneral, 3, 1));
                machine_float(&m.out, op, Single, Xmm2, Xmm3);
                machine_from_xmm(&m.out, Single, Rax, Xmm2);
                ret_x(6);
                got = float_run(bits_s(fa), bits_s(fb), 0);
                same = got == bits_s(fw) || (isnan(fw) && isnan(*(float *)&got));
                CHECK(same, "single op %d (%g, %g): got %llx want %llx", k, fa, fb, (unsigned long long)got,
                      (unsigned long long)bits_s(fw));
            }
        }
    }
    for (size_t i = 0; i < n; i++) {
        double x = values[i];
        // FloatToInt from double and single, with a flag kept across it.
        reset(&m);
        put(&m.out, arith_reg(X, Subs, ZR, 2, 2, Lsl, 0));  // Z = 1, kept through the conversion
        machine_to_xmm(&m.out, Xmm1, Rdi);
        machine_float_to_int(&m.out, Double, Rax, Xmm1);
        put(&m.out, select_(X, Csel, 0, 6, ZR, Eq));
        put(&m.out, ret());
        u64 got = float_run(bits_d(x), 0, 0);
        CHECK(got == x86_cvtt(x), "cvttsd2si %g: got %llx want %llx", x, (unsigned long long)got,
              (unsigned long long)x86_cvtt(x));
        float fx = (float)x;
        reset(&m);
        put(&m.out, arith_reg(X, Subs, ZR, 2, 2, Lsl, 0));
        put(&m.out, convert(W, FS, FromGeneral, 1, 0));
        machine_float_to_int(&m.out, Single, Rax, Xmm1);
        put(&m.out, select_(X, Csel, 0, 6, ZR, Eq));
        put(&m.out, ret());
        got = float_run(bits_s(fx), 0, 0);
        CHECK(got == x86_cvtt((double)fx), "cvttss2si %g: got %llx want %llx", (double)fx, (unsigned long long)got,
              (unsigned long long)x86_cvtt((double)fx));
        // IntToFloat of an integer, both precisions.
        i64 iv = (i64)(bits_d(values[i]) ^ (i * 0x9E3779B97F4A7C15u));
        reset(&m);
        machine_int_to_float(&m.out, Double, Xmm4, Rdi);
        machine_from_xmm(&m.out, Double, Rax, Xmm4);
        ret_x(6);
        got = float_run((u64)iv, 0, 0);
        CHECK(got == bits_d((double)iv), "cvtsi2sd %lld", (long long)iv);
        reset(&m);
        machine_int_to_float(&m.out, Single, Xmm4, Rdi);
        machine_from_xmm(&m.out, Single, Rax, Xmm4);
        ret_x(6);
        got = float_run((u64)iv, 0, 0);
        CHECK(got == bits_s((float)iv), "cvtsi2ss %lld", (long long)iv);
        // FloatToFloat both ways.
        reset(&m);
        machine_to_xmm(&m.out, Xmm1, Rdi);
        machine_float_to_float(&m.out, Single, Xmm5, Xmm1);
        machine_from_xmm(&m.out, Single, Rax, Xmm5);
        ret_x(6);
        got = float_run(bits_d(x), 0, 0);
        CHECK(got == bits_s((float)x) || (isnan(x) && isnan(*(float *)&got)), "cvtsd2ss %g", x);
        reset(&m);
        put(&m.out, convert(W, FS, FromGeneral, 1, 0));
        machine_float_to_float(&m.out, Double, Xmm5, Xmm1);
        machine_from_xmm(&m.out, Double, Rax, Xmm5);
        ret_x(6);
        got = float_run(bits_s(fx), 0, 0);
        CHECK(got == bits_d((double)fx) || (isnan(fx) && isnan(*(double *)&got)), "cvtss2sd %g", (double)fx);
        // MulAdd: xmm0 += xmm1 * xmm2, rounded once.
        for (size_t j = 0; j < n; j += 3) {
            double y = values[j], z = values[(i + j) % n];
            reset(&m);
            machine_to_xmm(&m.out, Xmm0, Rdi);
            machine_to_xmm(&m.out, Xmm1, Rsi);
            machine_to_xmm(&m.out, Xmm2, Rdx);
            machine_mul_add(&m.out, Double, Xmm0, Xmm1, Xmm2);
            machine_from_xmm(&m.out, Double, Rax, Xmm0);
            ret_x(6);
            got = float_run(bits_d(x), bits_d(y), bits_d(z));
            double w = fma(y, z, x);
            CHECK(got == bits_d(w) || (isnan(w) && isnan(*(double *)&got)), "fma %g + %g * %g", x, y, z);
        }
    }
}

// Relative with explicit distances, counted from the end of the words, as x86 counts them.
static void relative_runs(void) {
    // cmp x0, x1; Relative(JumpIf c, 8) over `movz x0, #1; ret` to `movz x0, #2; ret`.
    for (int c = 0; c < CONDITIONS; c++) {
        if (c == Parity || c == NoParity) continue;
        for (size_t i = 0; i < EDGE_COUNT; i += 2) {
            for (int add = 0; add < 2; add++) {
                u64 a = EDGES[i], b = EDGES[(i * 7 + 3) % EDGE_COUNT], r;
                X86Flags f = x86_alu(add ? AluAdd : AluCmp, a, b, false, &r);
                reset(&m);
                alu(&m, add ? AluAdd : AluCmp, 0, 1);
                RelativeOp op = {RelJumpIf, (Condition)c, Rax};
                CHECK(machine_relative(&m.out, &m.flags, op, 8), "relative reaches");
                put(&m.out, move_wide(X, Movz, 0, 0, 1));
                put(&m.out, ret());
                put(&m.out, move_wide(X, Movz, 0, 0, 2));
                put(&m.out, ret());
                u64 got = run_machine(&m, a, b, 0, 0);
                CHECK(got == (x86_holds((Condition)c, f) ? 2u : 1u), "relative j%s", condition_name[c]);
            }
        }
    }
    // Relative(Jump, -12) back over ret; ret to the first word; Relative(LoadAddress) both ways.
    reset(&m);
    put(&m.out, move_wide(X, Movz, 0, 0, 7));       // 0
    put(&m.out, ret());                              // 4
    RelativeOp jmp = {RelJump, Below, Rax}, lea = {RelLoadAddress, Below, Rcx}, lea_sp = {RelLoadAddress, Below, Rsp};
    RelativeOp entry = {RelJump, Below, Rax};
    machine_relative(&m.out, &m.flags, entry, 4);   // 8: skips the next word
    machine_relative(&m.out, &m.flags, jmp, (u32)-16); // 12: back to 0
    machine_relative(&m.out, &m.flags, lea, (u32)-20);  // 16: rcx = address of 0
    put(&m.out, mov_sp(X, 9, SP));                  // 20: keep sp (x16 is the scratch)
    machine_relative(&m.out, &m.flags, lea_sp, 0);  // 24, 28: sp = address of 32
    put(&m.out, mov_sp(X, 1, SP));                  // 32: x1 = sp
    put(&m.out, mov_sp(X, SP, 9));                  // 36: sp back
    put(&m.out, arith_reg(X, Sub, 0, 1, 3, Lsl, 0)); // 40: x0 = x1 - rcx = 32
    put(&m.out, ret());                              // 44
    jit_load(m.out.bytes, m.out.len);
    u64 got = ((Snippet)(void *)((char *)jit + 16))(0, 0, 0, 0);
    CHECK(got == 32, "relative lea: got %llu", (unsigned long long)got);
    got = ((Snippet)(void *)((char *)jit + 12))(0, 0, 0, 0);
    CHECK(got == 7, "relative jump back: got %llu", (unsigned long long)got);
    got = ((Snippet)(void *)((char *)jit + 8))(0, 0, 0, 0);
    CHECK(got == 32, "relative jump forward: got %llu", (unsigned long long)got);
    // A b.cond doesn't reach 2 MiB.
    reset(&m);
    alu(&m, AluCmp, 0, 1);
    RelativeOp far = {RelJumpIf, Equal, Rax};
    CHECK(!machine_relative(&m.out, &m.flags, far, 2u << 20), "relative b.cond over 2 MiB must fail");
}

int main(int argc, char **argv) {
    const char *dir = argc > 1 ? argv[1] : "out";
    jit_open();
    integer_table();
    long after_table = checks;
    float_table();
    long after_floats = checks;
    jump_table();
    long after_jumps = checks;
    far_jumps();
    long after_far = checks;
    carries();
    long after_carries = checks;
    locked();
    long after_locked = checks;
    wide();
    long after_wide = checks;
    double_reads();
    long after_double = checks;
    float_ops();
    long after_float_ops = checks;
    relative_runs();
    long after_relative = checks;
    plan_case(dir);
    far_golden(dir);
    address_runs();
    joining();
    printf("flag table (set, cmov): %ld checks\n", after_table);
    printf("float compare (set, cmov): %ld checks\n", after_floats - after_table);
    printf("jumps to labels and symbols: %ld checks\n", after_jumps - after_floats);
    printf("b.cond over 2 MiB both ways: %ld checks\n", after_far - after_jumps);
    printf("carries: %ld checks\n", after_carries - after_far);
    printf("locked: %ld checks\n", after_locked - after_carries);
    printf("wide: %ld checks\n", after_wide - after_locked);
    printf("two reads in a row: %ld checks\n", after_double - after_wide);
    printf("float lowerings: %ld checks\n", after_float_ops - after_double);
    printf("explicit distances: %ld checks\n", after_relative - after_float_ops);
    printf("labels, adr, joining: %ld checks\n", checks - after_relative);
    printf("%d failures in %ld checks\n", failures, checks);
    return failures ? 1 : 0;
}

#pragma clang attribute pop
