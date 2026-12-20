// SPDX-License-Identifier: Apache-2.0
//! Scalar floating-point lowering. Stack homes carry the raw IEEE bit pattern.
//! V0..V7 carry arguments independently of X0..X7. FPCR has the Linux startup
//! setting (nearest-even, no flush-to-zero). This target does not link a CRT.
use crate::{
    a64::{Assembler, Label},
    mir::{Res, Ty},
};
const EQ: u32 = 0;
const NE: u32 = 1;
const VS: u32 = 6;
const LO: u32 = 3;
const LS: u32 = 9;
const GE: u32 = 10;
const GT: u32 = 12;
fn width(ty: Ty) -> u32 {
    debug_assert!(ty.float());
    if ty.bits() == 64 { 1 << 22 } else { 0 }
}
pub fn to_fp(a: &mut Assembler, t: Ty, fp: u32, x: u32) {
    let base = if t.bits() == 64 {
        0x9e670000
    } else {
        0x1e270000
    };
    a.emit(base | x << 5 | fp);
}
pub fn from_fp(a: &mut Assembler, t: Ty, x: u32, fp: u32) {
    let base = if t.bits() == 64 {
        0x9e660000
    } else {
        0x1e260000
    };
    a.emit(base | fp << 5 | x);
}
fn reject_nan(a: &mut Assembler, trap: Label, t: Ty) {
    a.emit(0x1e302200 | width(t)); // fcmp v16,v16
    a.cond(VS, trap);
}
pub fn unary(a: &mut Assembler, trap: Label, t: Ty, op: u64) -> Res<()> {
    to_fp(a, t, 16, 9);
    if op == 58 || op == 59 {
        a.emit(0x1e302200 | width(t)); // fcmp v16,v16
        if op == 59 {
            a.emit(0x9a9f77e9); // cset x9,vs
        } else {
            // A MaybeNan NaN has no observable payload. At choose_bits,
            // use the same quiet NaN as the canonical operation.
            a.imm(
                10,
                if t.bits() == 64 {
                    0x7ff8_0000_0000_0000
                } else {
                    0x7fc0_0000
                },
            );
            a.emit(0x9a896149); // csel x9,x10,x9,vs
        }
        return Ok(());
    }
    let instr = match op {
        2 => 0x1e214210,  // fneg
        13 => 0x1e20c210, // fabs
        14 => 0x1e21c210, // fsqrt
        23 => 0x1e254210, // frintm
        24 => 0x1e24c210, // frintp
        25 => 0x1e25c210, // frintz
        26 => 0x1e264210, // frinta
        27 => 0x1e244210, // frintn
        _ => return Err(format!("unsupported floating unary {op}")),
    };
    a.emit(instr | width(t));
    if !t.maybe_nan() && matches!(op, 14 | 23..=27) {
        reject_nan(a, trap, t);
    }
    from_fp(a, t, 9, 16);
    Ok(())
}
pub fn fused(a: &mut Assembler, trap: Label, t: Ty) -> Res<()> {
    if !t.float() {
        return Err("expected floating mul_add".into());
    }
    to_fp(a, t, 16, 9);
    to_fp(a, t, 17, 10);
    to_fp(a, t, 18, 11);
    a.emit(0x1f114a10 | width(t)); // fmadd v16,v16,v17,v18
    if !t.maybe_nan() {
        reject_nan(a, trap, t);
    }
    from_fp(a, t, 9, 16);
    Ok(())
}
pub fn binary(a: &mut Assembler, trap: Label, t: Ty, op: u64, mode: u64) -> Res<()> {
    if !matches!(mode, 0 | 3) {
        return Err(format!("invalid floating mode {mode}"));
    }
    if op == 21 {
        // Keep the sign of x10. BFXIL replaces just the magnitude.
        a.emit(if t.bits() == 64 {
            0xb340f92a
        } else {
            0x3300792a
        });
        a.emit(0xaa0a03e9); // mov x9,x10
        return Ok(());
    }
    let w = width(t);
    to_fp(a, t, 16, 9);
    to_fp(a, t, 17, 10);
    match op {
        1 => a.emit(0x1e312a10 | w), // fadd
        2 => a.emit(0x1e313a10 | w), // fsub
        3 => a.emit(0x1e310a10 | w), // fmul
        4 => a.emit(0x1e311a10 | w), // fdiv
        11..=16 => {
            // Unordered must fail lt/le as well as gt/ge. Signed integer
            // LT/LE conditions would also select the unordered flag pattern.
            a.emit(0x1e312200 | w);
            let cc = [EQ, NE, LO, LS, GT, GE][(op - 11) as usize];
            a.emit(0x9a9f07e9 | (cc ^ 1) << 12);
            return Ok(());
        }
        17 | 18 => {
            // min/max prefer the first value on ties, including signed zeros,
            // and prefer the numeric value to a NaN.
            a.emit(0x1e312200 | w);
            let cc = if op == 17 { GT } else { LO };
            a.emit(0x1e300e30 | w | cc << 12);
            a.emit(0x1e302200 | w);
            a.emit(0x1e306e30 | w);
        }
        19 => a.emit(0x1e315a10 | w), // minimum
        20 => a.emit(0x1e314a10 | w), // maximum
        _ => return Err(format!("unsupported floating binary {op}")),
    }
    if mode == 0 && !t.maybe_nan() {
        reject_nan(a, trap, t);
    }
    from_fp(a, t, 9, 16);
    Ok(())
}

// checked cast (5), truncation (6), or round to nearest-even (15).
// Use architectural invalid/inexact flags to catch boundary cases such as
// converting a value just outside u64 that would saturate and round back.
pub fn convert(a: &mut Assembler, trap: Label, src: Ty, dst: Ty, kind: u64) -> Res<()> {
    let exact = kind == 5;
    a.emit(0xd51b443f); // msr fpsr,xzr
    if src.float() {
        if exact && !dst.float() {
            a.imm(11, 1u64 << (src.bits() - 1));
            a.emit(0xeb0b013f); // compare bits with negative zero
            a.cond(EQ, trap);
        }
        to_fp(a, src, 16, 9);
        if kind != 15 || !dst.maybe_nan() {
            reject_nan(a, trap, src);
        }
        if dst.float() {
            match (src.bits(), dst.bits()) {
                (32, 64) => a.emit(0x1e22c210),
                (64, 32) => a.emit(0x1e624210),
                _ => {}
            }
            from_fp(a, dst, 9, 16);
            // Rounding to MaybeNan permits every NaN, including one that
            // raised IOC while the hardware changed its precision.
            if kind == 15 && dst.maybe_nan() {
                return Ok(());
            }
        } else {
            let op = if dst.signed() { 0x9e380209 } else { 0x9e390209 };
            a.emit(op | width(src)); // fcvtzs or fcvtzu
        }
    } else if dst.float() {
        let op = if src.signed() { 0x9e220130 } else { 0x9e230130 };
        a.emit(op | width(dst)); // scvtf or ucvtf
        from_fp(a, dst, 9, 16);
    } else {
        return Err("expected floating conversion".into());
    }
    a.emit(0xd53b442b); // mrs x11,fpsr
    a.emit(if exact { 0xf240117f } else { 0xf240017f }); // tst x11, #31 or #1
    a.cond(NE, trap);
    Ok(())
}

// AArch64 FCVTZ saturates at the selected integer width and gives zero
// for NaN. The caller handles smaller integer destinations after conversion.
pub fn saturating(a: &mut Assembler, src: Ty, dst: Ty) {
    to_fp(a, src, 16, 9);
    a.emit((if dst.signed() { 0x9e380209 } else { 0x9e390209 }) | width(src));
}
