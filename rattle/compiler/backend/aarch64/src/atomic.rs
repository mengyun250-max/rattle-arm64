// SPDX-License-Identifier: Apache-2.0
//! AArch64 baseline acquire/release operations. Use the exclusive monitor
//! for read-modify-write so the generated code needs no optional LSE feature.
//! No code using an address or calling out may enter the exclusive interval.
use crate::a64::Assembler;
use crate::mir::{Arg, Res, Ty};

#[derive(Clone, Copy, Debug)]
pub enum Action {
    Load,
    Store(Arg),
    Swap(Arg),
    Add(Arg),
    Compare(Arg, Arg),
}

pub fn fence(a: &mut Assembler) {
    a.emit(0xd5033bbf); // dmb ish
}

// Pointer x10, value (or expected) x11, desired x12. Return old bits
// in x9. Only memory-width bits of expected take part in a comparison.
pub fn emit(a: &mut Assembler, action: Action, seq: bool, t: Ty) -> Res<()> {
    t.scalar()?;
    if t.float() || (matches!(action, Action::Add(_)) && (t.pointer() || t == Ty(1))) {
        return Err("invalid atomic type".into());
    }
    let width = match t.bits() {
        1 | 8 => 0,
        16 => 1,
        32 => 2,
        64 => 3,
        _ => return Err("unsupported atomic width".into()),
    } << 30;
    if seq {
        fence(a);
    }
    match action {
        Action::Load => a.emit(0x08dffd49 | width),     // ldar
        Action::Store(_) => a.emit(0x089ffd4b | width), // stlr
        _ => {
            let retry = a.label();
            let fail = a.label();
            let done = a.label();
            if matches!(action, Action::Compare(..)) && t.bits() < 64 {
                a.emit(0xd340016b | ((t.bits() - 1) << 10)); // ubfx x11,x11,0,#bits
            }
            a.bind(retry);
            a.emit(0x085ffd49 | width); // ldaxr
            match action {
                Action::Compare(..) => {
                    a.emit(0xeb0b013f); // cmp x9,x11
                    a.cond(1, fail);
                    a.emit(0xaa0c03ed); // mov x13,x12
                }
                Action::Add(_) => a.emit(0x8b0b012d), // add x13,x9,x11
                Action::Swap(_) => a.emit(0xaa0b03ed), // mov x13,x11
                _ => unreachable!(),
            }
            a.emit(0x080efd4d | width); // stlxr w14,value,[x10]
            a.emit(0xf10001df); // cmp x14,#0
            a.cond(1, retry);
            if matches!(action, Action::Compare(..)) {
                a.jump(done);
            }
            a.bind(fail);
            if matches!(action, Action::Compare(..)) {
                a.emit(0xd5033f5f); // clrex
            }
            a.bind(done);
        }
    }
    if seq {
        fence(a);
    }
    Ok(())
}
