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
    a.emit(0x910003e0 | (offset & 4095) << 10 | r); // add xR,sp,#low
    if offset >= 4096 {
        a.emit(0x91400000 | (offset >> 12) << 10 | r << 5 | r);
    }
}

// Copy an exact byte count. The addresses are distinct live ranges or
// identical. Only the scratch register x13 may be clobbered.
pub fn copy(a: &mut Assembler, dst: u32, src: u32, bytes: u32) {
    let mut at = 0;
    for (n, store) in [
        (8, 0xf9000000),
        (4, 0xb9000000),
        (2, 0x79000000),
        (1, 0x39000000),
    ] {
        while bytes - at >= n {
            // The last few bytes of a large odd-sized object might not fit
            // the scaled addressing mode. In that case use x14 as an index.
            if at / n < 4096 {
                let op = store | (at / n) << 10 | 13;
                a.emit(op | 1 << 22 | src << 5);
                a.emit(op | dst << 5);
            } else {
                a.imm(14, at as u64);
                let op = match n {
                    4 => 0xb82e680d,
                    2 => 0x782e680d,
                    _ => 0x382e680d,
                };
                a.emit(op | 1 << 22 | src << 5);
                a.emit(op | dst << 5);
            }
            at += n;
        }
    }
}
