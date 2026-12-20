// SPDX-License-Identifier: Apache-2.0
//! Width-aware integer operations and two-field products.
use super::{Arg, Lower, Res, Ty, frame, normalize};

impl Lower<'_> {
    // Keep the input sign extended for signed comparisons. Once a negative
    // number has been clamped to zero, both interpretations agree.
    pub(super) fn clamp(&mut self, src: Ty, dst: Ty) -> Res<()> {
        if !src.integer() || !dst.integer() {
            return Err("expected integers for clamp".into());
        }
        if src.signed() && (!dst.signed() || src.bits() > dst.bits()) {
            let low = if dst.signed() {
                u64::MAX << (dst.bits() - 1)
            } else {
                0
            };
            self.a.imm(11, low);
            self.a.emit(0xeb0b013f); // cmp x9,x11
            self.a.emit(0x9a89b169); // csel x9,x11,x9,lt
        }
        let magnitude = |t: Ty| t.bits() - u32::from(t.signed());
        if magnitude(src) > magnitude(dst) {
            self.a.imm(11, (1u64 << magnitude(dst)) - 1);
            self.a.emit(0xeb0b013f);
            self.a
                .emit(if src.signed() { 0x9a89c169 } else { 0x9a898169 }); // gt / hi
        }
        Ok(())
    }
    pub(super) fn bit_unary(&mut self, t: Ty, op: u64) -> Res<()> {
        if !t.integer() {
            return Err("expected integer for bit operation".into());
        }
        let padding = 64 - t.bits();
        normalize(self.a, 9, Ty(t.bits() as u16));
        if op == 49 {
            self.a.emit(0x9e670130); // fmov d16,x9
            self.a.emit(0x0e205a10); // cnt v16.8b,v16.8b
            self.a.emit(0x0e31ba10); // addv b16,v16.8b
            self.a.emit(0x0e013e09); // umov w9,v16.b[0]
            return Ok(());
        }
        if op != 47 {
            self.a.emit(if op == 50 { 0xdac00d29 } else { 0xdac00129 }); // rev or rbit
            if padding != 0 {
                self.a.emit(0xd340fd29 | padding << 16); // lsr x9,x9,#padding
            }
        }
        if matches!(op, 47 | 48) {
            self.a.emit(0xdac01129); // clz x9,x9
            if padding != 0 {
                self.a.emit(0xd1000129 | padding << 10); // subtract padding, even on zero
            }
        }
        Ok(())
    }
    // The first field is a wrapped result (or unsigned low half).
    // The second is a flag for overflowing_* or the high half of a product.
    pub(super) fn wide(&mut self, i: usize, op: u64, pair: Ty, args: &[Arg]) -> Res<()> {
        let layout = &self.program.layouts;
        if layout.fields(pair, 0)? != 2 || args.len() < 2 {
            return Err("invalid wide operation".into());
        }
        let (lo_off, lo) = layout.field(pair, 0, 0)?;
        let (hi_off, hi) = layout.field(pair, 0, 1)?;
        let t = self.arg(args[0], 9)?;
        Self::require(self.arg(args[1], 10)?, t)?;
        if !t.integer() {
            return Err("wide operation requires integer operands".into());
        }
        if op == 4 {
            Self::require(lo, Ty(t.bits() as u16))?;
            Self::require(hi, t)?;
        } else {
            Self::require(lo, t)?;
            Self::require(hi, Ty(1))?;
        }
        match (op, &args[2..]) {
            (1 | 2, [] | [_]) => {
                if let Some(&carry) = args.get(2) {
                    Self::require(self.arg(carry, 11)?, Ty(1))?;
                } else {
                    self.a.imm(11, 0);
                }
                if op == 1 {
                    self.a.emit(0xf100057f); // cmp x11,#1
                    self.a.emit(0xba0a0129); // adcs x9,x9,x10
                } else {
                    self.a.emit(0xeb0b03ff); // cmp xzr,x11 sets C = !borrow
                    self.a.emit(0xfa0a0129); // sbcs x9,x9,x10
                }
                if t.bits() == 64 {
                    self.a.emit(if t.signed() {
                        0x9a9f77ed
                    } else if op == 1 {
                        0x9a9f37ed
                    } else {
                        0x9a9f27ed
                    }); // cset x13,vs/cs/cc
                }
            }
            (3 | 4, []) | (4, [_, _]) => {
                if t.bits() == 64 {
                    self.a
                        .emit(if t.signed() { 0x9b4a7d2d } else { 0x9bca7d2d }); // smulh/umulh x13
                }
                self.a.emit(0x9b0a7d29); // mul x9,x9,x10
                for &term in &args[2..] {
                    Self::require(self.arg(term, 11)?, t)?;
                    self.a.emit(0xab0b0129); // adds x9,x9,x11
                    if t.bits() == 64 {
                        if t.signed() {
                            self.a.emit(0x937ffd6e); // asr x14,x11,#63
                            self.a.emit(0x9a0e01ad); // adc x13,x13,x14
                        } else {
                            self.a.emit(0x9a1f01ad);
                        } // adc x13,x13,xzr
                    }
                }
                if op == 4 && t.bits() < 64 {
                    self.a.emit(0xd340fd2d | t.bits() << 16); // lsr x13,x9,#width
                }
                if op == 3 && t.bits() == 64 {
                    self.a
                        .emit(if t.signed() { 0xeb89fdbf } else { 0xf10001bf });
                    self.a.emit(0x9a9f07ed); // cset x13,ne
                }
            }
            _ => {
                return Err(format!(
                    "unsupported wide operation {op} with {} inputs",
                    args.len()
                ));
            }
        }
        if t.bits() < 64 && op != 4 {
            self.a.emit(0xaa0903ee); // mov x14,x9
            normalize(self.a, 9, t);
            self.a.emit(0xeb0901df); // cmp x14,x9
            self.a.emit(0x9a9f07ed); // cset x13,ne
        }
        frame::address(self.a, 10, self.frame.homes[i] + lo_off);
        self.write_at(lo)?;
        self.a.emit(0xaa0d03e9); // mov x9,x13
        frame::address(self.a, 10, self.frame.homes[i] + hi_off);
        self.write_at(hi)
    }
    pub(super) fn saturating_integer(&mut self, op: u64, t: Ty) -> Res<()> {
        if !t.integer() || !matches!(op, 1..=3) {
            return Err("unsupported saturating arithmetic".into());
        }
        let instruction = match op {
            1 => 0xab0a0129, // adds
            2 => 0xeb0a0129, // subs
            _ => 0x9b0a7d29, // mul
        };
        if !t.signed() && op == 2 {
            self.a.emit(instruction);
            self.a.emit(0x9a8933e9); // csel x9,xzr,x9,cc
            return Ok(());
        }
        if t.bits() < 64 {
            // Even the full product of two 32-bit inputs fits in a register.
            self.a.emit(instruction);
            return self.clamp(if t.signed() { Ty(164) } else { Ty(64) }, t);
        }
        if t.signed() {
            // On signed overflow, the sign of the first operand chooses
            // which endpoint to use, except that a product uses both signs.
            if op == 3 {
                self.a.emit(0xca0a012b); // eor x11,x9,x10
                self.a.emit(0x937ffd6b); // asr x11,x11,#63
            } else {
                self.a.emit(0x937ffd2b); // asr x11,x9,#63
            }
            self.a.imm(12, i64::MAX as u64);
            self.a.emit(0xca0c016b); // eor x11,x11,x12
        } else {
            self.a.imm(11, u64::MAX);
        }
        if op == 3 {
            self.a
                .emit(if t.signed() { 0x9b4a7d2c } else { 0x9bca7d2c }); // smulh/umulh
            self.a.emit(instruction);
            self.a
                .emit(if t.signed() { 0xeb89fd9f } else { 0xf100019f }); // compare high half
            self.a.emit(0x9a891169); // csel x9,x11,x9,ne
        } else {
            self.a.emit(instruction);
            self.a
                .emit(if t.signed() { 0x9a896169 } else { 0x9a892169 }); // vs / cs
        }
        Ok(())
    }
}
