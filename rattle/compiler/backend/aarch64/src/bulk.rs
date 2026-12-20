// SPDX-License-Identifier: Apache-2.0
//! Byte counts are dynamic. x9 and x10 hold the two operands, x11 the
//! remaining count. x14 is the comparison result, also for an empty range.
use crate::a64::Assembler;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Op {
    Move,
    Copy,
    Fill,
    Compare,
}

pub fn emit(a: &mut Assembler, op: Op) {
    let done = a.label();
    let forward = a.label();
    a.imm(14, 0);
    a.cbz(11, done);
    if op == Op::Move {
        let backward = a.label();
        a.emit(0xeb0a013f); // cmp x9,x10
        a.cond(9, forward); // b.ls
        a.bind(backward);
        a.emit(0xf100056b); // subs x11,x11,#1
        a.emit(0x386b694c); // ldrb w12,[x10,x11]
        a.emit(0x382b692c); // strb w12,[x9,x11]
        a.cond(1, backward);
        a.jump(done);
    }
    a.bind(forward);
    match op {
        Op::Copy | Op::Move => {
            a.emit(0x3840154c); // ldrb w12,[x10],#1
            a.emit(0x3800152c); // strb w12,[x9],#1
        }
        Op::Fill => a.emit(0x3800152a), // strb w10,[x9],#1
        Op::Compare => {
            a.emit(0x3840152c); // ldrb w12,[x9],#1
            a.emit(0x3840154d); // ldrb w13,[x10],#1
            a.emit(0x6b0d019f); // cmp w12,w13
            a.emit(0x9a9f97ee); // cset x14,hi
            a.emit(0xda9f21ce); // csinv x14,x14,xzr,hs
            a.cond(1, done);
        }
    }
    a.emit(0xf100056b); // subs x11,x11,#1
    a.cond(1, forward);
    a.bind(done);
}
