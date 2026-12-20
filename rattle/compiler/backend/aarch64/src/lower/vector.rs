// SPDX-License-Identifier: Apache-2.0
//! Byte SIMD used by UTF-8 scans, memchr and decimal parsing.
//! A 32-byte Rattle vector is two consecutive 128-bit Neon registers.
use super::{Arg, Lower, Res, Ty, frame};
use crate::mir::Vector;

impl Lower<'_> {
    fn lanes(&mut self, value: Arg, reg: u32, lane: Ty, count: u32) -> Res<bool> {
        let ty = self.arg(value, reg)?;
        if ty == lane {
            // DUP v16.16b,w9 or DUP v17.16b,w10.
            self.a.emit(if reg == 9 { 0x4e010d30 } else { 0x4e010d51 });
            return Ok(false);
        }
        if self.program.layouts.vector(ty)? != (lane, count) {
            return Err("mismatched SIMD operands".into());
        }
        Ok(true)
    }
    pub(super) fn vector(&mut self, i: usize, op: Vector) -> Res<()> {
        let dst = self.local(i)?;
        if let Vector::Bitmask(arg) = op {
            Self::require(dst, Ty(64))?;
            let src = self.arg(arg, 10)?;
            let (_, count) = self.program.layouts.vector(src)?;
            self.a.imm(9, 0);
            // Push the highest lane first so that lane 0 becomes bit 0.
            for offset in (0..count).rev() {
                self.a.emit(0x3940014b | offset << 10); // ldrb w11,[x10,#offset]
                self.a.emit(0x53077d6b); // lsr w11,w11,#7
                self.a.emit(0xaa090569); // orr x9,x11,x9,lsl #1
            }
            return self.store(i, 9);
        }
        if let Vector::ToArray(a) = op {
            let src = self.arg(a, 9)?;
            if self.program.layouts.vector(src)? != self.program.layouts.array(dst)? {
                return Err("mismatched SIMD result array".into());
            }
            return self.store(i, 9);
        }
        let (element, count) = self.program.layouts.vector(dst)?;
        let invert = matches!(
            op,
            Vector::Binary {
                test: true,
                op: 12,
                ..
            }
        );
        let (left_mem, right_mem, instr) = match op {
            Vector::Bitmask(_) | Vector::ToArray(_) => unreachable!(),
            Vector::Select {
                bits,
                mask,
                yes,
                no,
            } => {
                let selector = self.arg(mask, 9)?;
                if bits {
                    Self::require(selector, Ty(64))?;
                } else if self.program.layouts.vector(selector)?.1 != count {
                    return Err("wrong number of SIMD mask lanes".into());
                }
                let a = self.arg(yes, 10)?;
                let b = self.arg(no, 11)?;
                if self.program.layouts.vector(a)? != (element, count)
                    || self.program.layouts.vector(b)? != (element, count)
                {
                    return Err("mismatched SIMD select operands".into());
                }
                frame::address(self.a, 12, self.frame.homes[i]);
                if bits {
                    self.a.imm(13, 0x8040201008040201);
                    self.a.emit(0x4e080db4); // dup v20.2d,x13
                }
                for part in 0..count / 16 {
                    if bits {
                        // Spread successive mask bytes over two groups of eight lanes.
                        self.a.emit(0x0e010d32); // dup v18.8b,w9
                        self.a.emit(0xd348fd29); // lsr x9,x9,#8
                        self.a.emit(0x0e010d33); // dup v19.8b,w9
                        self.a.emit(0xd348fd29); // lsr x9,x9,#8
                        self.a.emit(0x6e180672); // ins v18.d[1],v19.d[0]
                        self.a.emit(0x4e348e52); // cmtst v18.16b,v18.16b,v20.16b
                    } else {
                        self.a.emit(0x3dc00132 | part << 10); // ldr q18,[x9]
                        // Only the high bit selects a lane. Expand it to all eight bits.
                        self.a.emit(0x4f090652); // sshr v18.16b,v18.16b,#7
                    }
                    self.a.emit(0x3dc00150 | part << 10); // ldr q16,[x10]
                    self.a.emit(0x3dc00171 | part << 10); // ldr q17,[x11]
                    self.a.emit(0x6e711e12); // bsl v18.16b,v16.16b,v17.16b
                    self.a.emit(0x3d800192 | part << 10); // str q18,[x12]
                }
                return Ok(());
            }
            Vector::Each(a) => (self.lanes(a, 9, element, count)?, false, None),
            Vector::FromArray(a) => {
                let src = self.arg(a, 9)?;
                if self.program.layouts.array(src)? != (element, count) {
                    return Err("mismatched SIMD array".into());
                }
                (true, false, None)
            }
            Vector::Binary {
                test,
                op,
                mode,
                lane,
                left,
                right,
            } => {
                Self::require(element, if test { Ty(108) } else { lane })?;
                let inst = match (test, op, mode, lane) {
                    (false, 1, 1, _) => 0x4e318610, // add
                    (false, 2, 1, _) => 0x6e318610, // sub
                    (false, 6, 0, _) => 0x4e311e10, // and
                    (false, 7, 0, _) => 0x4eb11e10, // orr
                    (false, 8, 0, _) => 0x6e311e10, // eor
                    // Compare bytes. For < and <=, exchange the inputs.
                    (true, 11 | 12, 0, Ty(8 | 108)) => 0x6e318e10, // cmeq, optionally inverted
                    (true, 15, 0, Ty(8)) => 0x6e313610,            // cmhi
                    (true, 13, 0, Ty(8)) => 0x6e303630,            // cmhi v16,v17,v16
                    (true, 14, 0, Ty(8)) => 0x6e303e30,            // cmhs v16,v17,v16
                    (true, 16, 0, Ty(8)) => 0x6e313e10,            // cmhs
                    (true, 15, 0, Ty(108)) => 0x4e313610,          // cmgt
                    (true, 13, 0, Ty(108)) => 0x4e303630,          // cmgt v16,v17,v16
                    (true, 14, 0, Ty(108)) => 0x4e303e30,          // cmge v16,v17,v16
                    (true, 16, 0, Ty(108)) => 0x4e313e10,          // cmge
                    _ => return Err(format!("unsupported byte SIMD operation {op}/{mode}")),
                };
                (
                    self.lanes(left, 9, lane, count)?,
                    self.lanes(right, 10, lane, count)?,
                    Some(inst),
                )
            }
        };
        frame::address(self.a, 11, self.frame.homes[i]);
        for part in 0..count / 16 {
            if left_mem {
                self.a.emit(0x3dc00130 | part << 10);
            }
            // ldr q16,[x9]
            else if part > 0 && instr.is_some() {
                self.a.emit(0x4e010d30);
            }
            if right_mem {
                self.a.emit(0x3dc00151 | part << 10);
            } // ldr q17,[x10]
            if let Some(inst) = instr {
                self.a.emit(inst);
                if invert {
                    self.a.emit(0x6e205a10); // mvn v16.16b,v16.16b
                }
            }
            self.a.emit(0x3d800170 | part << 10); // str q16,[x11]
        }
        Ok(())
    }
}
