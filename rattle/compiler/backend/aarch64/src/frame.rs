// SPDX-License-Identifier: Apache-2.0
//! Keep lexical allocations distinct from locals. Disjoint scopes share space.
use crate::{
    a64::Assembler,
    layout::Layouts,
    mir::{Body, Function, Res, Stmt, Ty},
};

pub struct Frame {
    pub homes: Vec<u32>,
    pub next: u32,
    extent: u32,
}
pub fn allocate(layouts: &Layouts, start: u32, t: Ty) -> (u32, u32) {
    let off = start.next_multiple_of(layouts.align(t).max(8));
    let end = off + layouts.size(t).max(8).next_multiple_of(8);
    (off, end)
}
fn high_water(layouts: &Layouts, code: &Body, start: u32) -> u32 {
    code.iter()
        .map(|s| match s {
            Stmt::Storage(_, t, b) => high_water(layouts, b, allocate(layouts, start, *t).1),
            Stmt::Block(b) | Stmt::Loop(b) => high_water(layouts, b, start),
            Stmt::If(_, a, b) => high_water(layouts, a, start).max(high_water(layouts, b, start)),
            Stmt::Switch(_, arms, b) => arms
                .iter()
                .map(|(_, a)| high_water(layouts, a, start))
                .fold(high_water(layouts, b, start), u32::max),
            _ => start,
        })
        .max()
        .unwrap_or(start)
}
impl Frame {
    pub fn new(f: &Function, layouts: &Layouts) -> Res<Self> {
        // The caller provides a return area in x8 for aggregate results.
        let mut next = if f.result.aggregate() { 8 } else { 0 };
        let mut homes = Vec::new();
        for &t in &f.locals {
            let (off, end) = allocate(layouts, next, t);
            homes.push(off);
            next = end;
            if next > 32768 {
                return Err(format!("local area of {next} bytes exceeds 32 KiB"));
            }
        }
        let extent = high_water(layouts, &f.body, next).next_multiple_of(16);
        if extent > 32768 {
            return Err(format!("frame of {extent} bytes exceeds 32 KiB"));
        }
        Ok(Self {
            homes,
            next,
            extent,
        })
    }
    pub fn reserve(&self, a: &mut Assembler) {
        if self.extent >= 4096 {
            a.emit(0xd14003ff | (self.extent >> 12) << 10);
        }
        if self.extent & 4095 != 0 {
            a.emit(0xd10003ff | (self.extent & 4095) << 10);
        }
    }
}
pub fn address(a: &mut Assembler, r: u32, offset: u32) {
    relative(a, r, 31, offset);
}
pub fn relative(a: &mut Assembler, r: u32, base: u32, offset: u32) {
    a.emit(0x91000000 | base << 5 | (offset & 4095) << 10 | r);
    if offset >= 4096 {
        a.emit(0x91400000 | (offset >> 12) << 10 | r << 5 | r);
    }
}

// The addresses are distinct live ranges or identical. Keep the emitted
// code bounded for large aggregate assignments. Clobbers x11..x14.
pub fn copy(a: &mut Assembler, mut dst: u32, mut src: u32, mut bytes: u32) {
    if bytes >= 64 {
        a.emit(0xaa0003eb | src << 16); // mov x11,source
        a.emit(0xaa0003ec | dst << 16); // mov x12,destination
        a.imm(14, (bytes / 8).into());
        let again = a.label();
        a.bind(again);
        a.emit(0xf840856d); // ldr x13,[x11],#8
        a.emit(0xf800858d); // str x13,[x12],#8
        a.emit(0xf10005ce); // subs x14,x14,#1
        a.cond(1, again);
        src = 11;
        dst = 12;
        bytes %= 8;
    }
    let mut at = 0;
    for (n, store) in [
        (8, 0xf9000000),
        (4, 0xb9000000),
        (2, 0x79000000),
        (1, 0x39000000),
    ] {
        while bytes - at >= n {
            let op = store | (at / n) << 10 | 13;
            a.emit(op | 1 << 22 | src << 5);
            a.emit(op | dst << 5);
            at += n;
        }
    }
}
