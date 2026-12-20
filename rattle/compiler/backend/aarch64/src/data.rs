// SPDX-License-Identifier: Apache-2.0
//! Place static objects before running any fixups. Pointers can then refer to
//! a later definition or the same object, with an optional interior offset.
use crate::{
    layout::Layouts,
    mir::{Res, Ty},
};

#[derive(Debug)]
pub enum Initial {
    Zero,
    Tls(u64),
    Bits(u128),
    Fields(usize, Vec<Initial>),
    Repeat(u32, Box<Initial>),
    Address(usize, usize),
    Code(u64),
}
#[derive(Debug)]
pub struct Static {
    pub writable: bool,
    pub ty: Ty,
    pub initial: Initial,
}

#[derive(Default)]
pub struct Data {
    pub sections: [Vec<u8>; 2],
    pub addresses: Vec<u64>,
}

impl Data {
    pub fn place(
        items: &[Static],
        layouts: &Layouts,
        base: u64,
        code: &dyn Fn(u64) -> Res<u64>,
    ) -> Res<Self> {
        let mut data = Self::default();
        let mut offsets = Vec::new();
        for item in items {
            if matches!(item.initial, Initial::Tls(_)) {
                offsets.push(0);
                continue;
            }
            let ty = item.ty.value()?;
            let seg = &mut data.sections[item.writable as usize];
            let off = seg.len().next_multiple_of(layouts.align(ty) as usize);
            let end = off + layouts.size(ty).max(1) as usize;
            if end > 64 * 1024 * 1024 {
                return Err("static segment exceeds 64 MiB".into());
            }
            seg.resize(end, 0);
            offsets.push(off);
        }
        let bases = [
            base,
            (base + data.sections[0].len() as u64).next_multiple_of(crate::elf::PAGE),
        ];
        for (item, &off) in items.iter().zip(&offsets) {
            // Zero marks a per-thread address, unavailable to static initializers.
            data.addresses
                .push(if matches!(item.initial, Initial::Tls(_)) {
                    0
                } else {
                    bases[item.writable as usize] + off as u64
                });
        }
        for (item, off) in items.iter().zip(offsets) {
            if matches!(item.initial, Initial::Tls(_)) {
                continue;
            }
            let dest = &mut data.sections[item.writable as usize]
                [off..off + layouts.size(item.ty) as usize];
            write(layouts, &data.addresses, code, item.ty, dest, &item.initial)?;
        }
        Ok(data)
    }
}
fn write(
    layouts: &Layouts,
    addresses: &[u64],
    code: &dyn Fn(u64) -> Res<u64>,
    ty: Ty,
    dst: &mut [u8],
    init: &Initial,
) -> Res<()> {
    match init {
        Initial::Tls(_) => return Err("nested thread-local initializer".into()),
        Initial::Zero => dst.fill(0),
        Initial::Bits(x) => {
            if layouts.int128(ty).is_none() {
                ty.scalar()?;
            }
            dst.copy_from_slice(&x.to_le_bytes()[..dst.len()]);
        }
        Initial::Fields(variant, fields) => {
            if fields.len() != layouts.fields(ty, *variant)? {
                return Err("wrong number of static fields".into());
            }
            for (i, v) in fields.iter().enumerate() {
                let (offset, t) = layouts.field(ty, *variant, i)?;
                let start = offset as usize;
                write(
                    layouts,
                    addresses,
                    code,
                    t,
                    &mut dst[start..start + layouts.size(t) as usize],
                    v,
                )?;
            }
            if let Some((offset, word, tag)) = layouts.write_tag(ty, *variant)? {
                let bytes = layouts.size(word) as usize;
                let start = offset as usize;
                dst[start..start + bytes].copy_from_slice(&tag.to_le_bytes()[..bytes]);
            }
        }
        Initial::Repeat(count, item) => {
            let (t, n) = layouts.array(ty)?;
            if *count != n {
                return Err("wrong static repeat length".into());
            }
            let stride = layouts.size(t) as usize;
            if stride != 0 {
                for d in dst.chunks_exact_mut(stride) {
                    write(layouts, addresses, code, t, d, item)?;
                }
            }
        }
        Initial::Code(id) => {
            if !ty.pointer() {
                return Err("expected a code pointer destination".into());
            }
            dst.copy_from_slice(&code(*id)?.to_le_bytes());
        }
        Initial::Address(i, extra) => {
            if !ty.pointer() {
                return Err("expected static pointer destination".into());
            }
            let address = addresses.get(*i).ok_or("unresolved static reference")?;
            if *address == 0 {
                return Err("static initializer points into thread-local storage".into());
            }
            dst.copy_from_slice(
                &address
                    .checked_add(*extra as u64)
                    .ok_or("static offset overflow")?
                    .to_le_bytes(),
            );
        }
    }
    Ok(())
}
