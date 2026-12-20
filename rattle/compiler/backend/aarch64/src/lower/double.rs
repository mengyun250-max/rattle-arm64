// SPDX-License-Identifier: Apache-2.0
//! Native 128-bit integers. Storage follows the target's 16-byte layout.
//! A value travels by address at call boundaries. Within an operation
//! x11:x12 and x13:x14 hold two inputs, low limb first. x15..x17 are scratch.
use super::{EQ, GE, HS, LO, LT, Lower, NE, Res, Ty, VS, frame};

impl Lower<'_> {
    fn store_pair(&mut self, i: usize) {
        frame::address(self.a, 10, self.frame.homes[i]);
        self.a.emit(0xa900314b); // stp x11,x12,[x10]
    }

    pub(super) fn cast128(&mut self, i: usize, kind: u64, src: Ty, to: Ty) -> Res<()> {
        let layouts = &self.program.layouts;
        let from = layouts.int128(src);
        let dest = layouts.int128(to);
        if !matches!(kind, 5..=7) || (kind == 7 && (from.is_none() || dest.is_none())) {
            return Err(format!("unsupported 128-bit cast {kind}"));
        }
        if let Some(sign) = from {
            self.a.emit(0xa940312b); // ldp x11,x12,[x9]
            if let Some(outsign) = dest {
                if sign != outsign && kind == 5 {
                    self.a.emit(0xf100019f); // cmp x12,#0
                    self.a.cond(LT, self.trap);
                }
                self.store_pair(i);
                return Ok(());
            }
            if !to.integer() {
                return Err("expected integer after 128-bit conversion".into());
            }
            if kind == 5 {
                if sign && to.signed() {
                    self.a.emit(0xeb8bfd9f); // cmp x12,x11,asr #63
                } else {
                    self.a.emit(0xf100019f); // cmp x12,#0
                }
                self.a.cond(NE, self.trap);
                if !sign && to.signed() {
                    self.a.emit(0xf100017f);
                    self.a.cond(LT, self.trap);
                }
            }
            self.a.emit(0xaa0b03e9); // mov x9,x11
            if kind == 5 {
                self.check_width(to);
            }
            return self.store(i, 9);
        }
        if !src.integer() && src != Ty(1) {
            return Err("expected integer before 128-bit conversion".into());
        }
        self.a.emit(0xaa0903eb); // mov x11,x9
        if src.signed() {
            if dest == Some(false) && kind == 5 {
                self.a.emit(0xf100013f);
                self.a.cond(LT, self.trap);
            }
            self.a.emit(0x937ffd2c); // asr x12,x9,#63
        } else {
            self.a.imm(12, 0);
        }
        self.store_pair(i);
        Ok(())
    }

    fn negate_pair(&mut self, checked: bool) {
        self.a.emit(0xeb0b03eb); // negs x11,x11
        self.a.emit(0xfa0c03ec); // ngcs x12,x12
        if checked {
            self.a.cond(VS, self.trap);
        }
    }
    fn negate_if_negative(&mut self, cmp: u32, checked: bool) {
        let done = self.a.label();
        self.a.emit(cmp);
        self.a.cond(GE, done);
        self.negate_pair(checked);
        self.a.bind(done);
    }
    pub(super) fn unary128(&mut self, i: usize, op: u64, signed: bool) -> Res<()> {
        self.a.emit(0xa940312b);
        match op {
            2 if signed => self.negate_pair(true),
            3 => {
                self.a.emit(0xaa2b03eb); // mvn x11,x11
                self.a.emit(0xaa2c03ec); // mvn x12,x12
            }
            13 | 52 if signed => self.negate_if_negative(0xf100019f, op == 13),
            _ => return Err(format!("unsupported 128-bit unary {op}")),
        }
        self.store_pair(i);
        Ok(())
    }
    fn shift128(&mut self, op: u64, checked: bool, signed: bool) {
        if checked && matches!(op, 9 | 10) {
            self.a.emit(0xf102015f); // cmp x10,#128
            self.a.cond(HS, self.trap);
        }
        self.a.emit(0x9240194a); // and x10,x10,#127
        let done = self.a.label();
        let step = self.a.label();
        self.a.cbz(10, done);
        self.a.bind(step);
        match op {
            9 | 22 => {
                self.a.emit(0xab0b016b); // adds x11,x11,x11
                self.a.emit(0xba0c018c); // adcs x12,x12,x12
                if op == 22 {
                    self.a.emit(0x9a1f016b);
                } // adc x11,x11,xzr
            }
            10 => {
                self.a.emit(0x93cb058b); // extr x11,x12,x11,#1
                self.a.emit(if signed { 0x9341fd8c } else { 0xd341fd8c }); // asr / lsr
            }
            _ => {
                self.a.emit(0x93cc0569); // extr x9,x11,x12,#1
                self.a.emit(0x93cb058b);
                self.a.emit(0xaa0903ec); // mov x12,x9
            }
        }
        self.a.emit(0xf100054a); // subs x10,x10,#1
        self.a.cond(NE, step);
        self.a.bind(done);
    }
    // Record the result's sign while converting both operands to magnitude.
    fn unsigned_operands(&mut self, remainder: bool) {
        self.a.emit(if remainder { 0xaa0c03f1 } else { 0xca0e0191 }); // x17 = sign of x or x^y
        self.negate_if_negative(0xf100019f, false);
        let positive = self.a.label();
        self.a.emit(0xf10001df); // cmp x14,#0
        self.a.cond(GE, positive);
        self.a.emit(0xeb0d03ed); // negs x13,x13
        self.a.emit(0xda0e03ee); // ngc x14,x14
        self.a.bind(positive);
    }
    fn mul128(&mut self, checked: bool, signed: bool) {
        if signed && checked {
            self.unsigned_operands(false);
        }
        self.a.emit(0x9b0d7d70); // mul x16,x11,x13
        self.a.emit(0x9bcd7d6f); // umulh x15,x11,x13
        if checked {
            // Both high limbs nonzero imply at least 2^128.
            let ok = self.a.label();
            self.a.cbz(12, ok);
            self.a.cbz(14, ok);
            self.a.jump(self.trap);
            self.a.bind(ok);
        }
        for (hi, lo) in [(0x9bce7d69, 0x9b0e7d69), (0x9bcd7d89, 0x9b0d7d89)] {
            if checked {
                self.a.emit(hi); // umulh on a cross product
                self.a.emit(0xf100013f);
                self.a.cond(NE, self.trap);
            }
            self.a.emit(lo);
            self.a.emit(0xab0901ef); // adds x15,x15,x9
            if checked {
                self.a.cond(HS, self.trap);
            }
        }
        self.a.emit(0xaa1003eb); // mov x11,x16
        self.a.emit(0xaa0f03ec); // mov x12,x15
        if signed && checked {
            let ok = self.a.label();
            self.a.emit(0xf100019f);
            self.a.cond(GE, ok);
            // Only -2^127 can have a magnitude with its high bit set.
            self.a.emit(0xf100023f);
            self.a.cond(GE, self.trap);
            self.a.imm(9, 1u64 << 63);
            self.a.emit(0xeb09019f);
            self.a.cond(NE, self.trap);
            self.a.emit(0xf100017f);
            self.a.cond(NE, self.trap);
            self.a.bind(ok);
            self.negate_if_negative(0xf100023f, false);
        }
    }
    fn divide128(&mut self, remainder: bool, checked: bool, signed: bool) {
        self.a.emit(0xaa0e01a9); // orr x9,x13,x14
        self.a.cbz(9, self.trap);
        if signed {
            if checked {
                let ok = self.a.label();
                self.a.emit(0xb10005bf); // cmn x13,#1
                self.a.cond(NE, ok);
                self.a.emit(0xb10005df);
                self.a.cond(NE, ok);
                self.a.emit(0xf100017f);
                self.a.cond(NE, ok);
                self.a.imm(9, 1u64 << 63);
                self.a.emit(0xeb09019f);
                self.a.cond(EQ, self.trap);
                self.a.bind(ok);
            }
            self.unsigned_operands(remainder);
        }
        // Long division. At each step the remainder in x15:x16 cannot
        // exceed the prefix of the input that has already been consumed.
        self.a.imm(15, 0);
        self.a.imm(16, 0);
        self.a.imm(9, 128);
        let step = self.a.label();
        let next = self.a.label();
        self.a.bind(step);
        self.a.emit(0xab0b016b); // adds x11,x11,x11
        self.a.emit(0xba0c018c); // adcs x12,x12,x12
        self.a.emit(0xba0f01ef); // adcs x15,x15,x15
        self.a.emit(0x9a100210); // adc x16,x16,x16
        self.a.emit(0xeb0d01ff); // cmp x15,x13
        self.a.emit(0xfa0e021f); // sbcs xzr,x16,x14
        self.a.cond(LO, next);
        self.a.emit(0xeb0d01ef); // subs x15,x15,x13
        self.a.emit(0xda0e0210); // sbc x16,x16,x14
        self.a.emit(0x9100056b); // add x11,x11,#1
        self.a.bind(next);
        self.a.emit(0xf1000529); // subs x9,x9,#1
        self.a.cond(NE, step);
        if remainder {
            self.a.emit(0xaa0f03eb); // mov x11,x15
            self.a.emit(0xaa1003ec); // mov x12,x16
        }
        if signed {
            self.negate_if_negative(0xf100023f, false);
        }
    }
    pub(super) fn binary128(&mut self, i: usize, op: u64, mode: u64, signed: bool) -> Res<()> {
        if mode > 1 {
            return Err("unsupported 128-bit operation mode".into());
        }
        self.a.emit(0xa940312b); // ldp x11,x12,[x9]
        let checked = mode == 0;
        if matches!(op, 9 | 10 | 22 | 23) {
            self.shift128(op, checked, signed);
            self.store_pair(i);
            return Ok(());
        }
        self.a.emit(0xa940394d); // ldp x13,x14,[x10]
        match op {
            1 | 2 => {
                self.a.emit(if op == 1 { 0xab0d016b } else { 0xeb0d016b }); // adds/subs
                self.a.emit(if op == 1 { 0xba0e018c } else { 0xfa0e018c }); // adcs/sbcs
                if checked {
                    self.a.cond(
                        if signed {
                            VS
                        } else if op == 1 {
                            HS
                        } else {
                            LO
                        },
                        self.trap,
                    );
                }
            }
            3 => self.mul128(checked, signed),
            4 | 5 => self.divide128(op == 5, checked, signed),
            6 | 7 | 8 | 24 => {
                let (lo, hi) = match op {
                    7 => (0xaa0d016b, 0xaa0e018c),
                    8 => (0xca0d016b, 0xca0e018c),
                    _ => (0x8a0d016b, 0x8a0e018c),
                };
                self.a.emit(lo);
                self.a.emit(hi);
                if op == 24 {
                    self.a.emit(0xaa2b03eb);
                    self.a.emit(0xaa2c03ec);
                }
            }
            11..=18 => {
                let cc = if op <= 12 {
                    self.a.emit(0xca0d016b);
                    self.a.emit(0xca0e018c);
                    self.a.emit(0xaa0c0169); // orr x9,x11,x12
                    self.a.emit(0xf100013f);
                    if op == 11 { EQ } else { NE }
                } else {
                    // Compare in reverse for > and <=. Only C, N and V
                    // from the high-limb subtract-with-borrow are useful.
                    if matches!(op, 14 | 15) {
                        self.a.emit(0xeb0b01bf);
                        self.a.emit(0xfa0c01df);
                    } else {
                        self.a.emit(0xeb0d017f);
                        self.a.emit(0xfa0e019f);
                    }
                    let lt = if signed { LT } else { LO };
                    if matches!(op, 14 | 16 | 18) {
                        lt ^ 1
                    } else {
                        lt
                    }
                };
                if op < 17 {
                    self.a.emit(0x9a9f07e9 | (cc ^ 1) << 12);
                    return self.store(i, 9);
                }
                self.a.emit(0x9a8d016b | cc << 12);
                self.a.emit(0x9a8e018c | cc << 12);
            }
            _ => return Err(format!("unsupported 128-bit binary operator {op}")),
        }
        self.store_pair(i);
        Ok(())
    }
}
