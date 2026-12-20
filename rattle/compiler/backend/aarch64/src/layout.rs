// SPDX-License-Identifier: Apache-2.0
//! Validate and intern layouts supplied by RattleLanguage.Layout. A nominal
//! type keeps its id even when another struct has identical physical fields.
use crate::mir::{Res, Ty};

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Kind {
    Struct(u64, Vec<(u32, Ty)>),
    Array(Ty, u32),
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Shape {
    pub kind: Kind,
    pub size: u32,
    pub align: u32,
}
#[derive(Debug, Default)]
pub struct Layouts(Vec<Shape>);

impl Layouts {
    pub fn add(&mut self, shape: Shape) -> Res<Ty> {
        if !shape.align.is_power_of_two()
            || shape.align > 16
            || shape.size > 65536
            || !shape.size.is_multiple_of(shape.align)
        {
            return Err("unsupported aggregate extent".into());
        }
        if let Kind::Struct(_, fields) = &shape.kind {
            for &(off, t) in fields {
                let bytes = self.size(t);
                if !off.is_multiple_of(self.align(t))
                    || off > shape.size
                    || bytes > shape.size - off
                {
                    return Err("invalid MIR field offset".into());
                }
            }
        }
        let ix = self
            .0
            .iter()
            .position(|it| it == &shape)
            .unwrap_or_else(|| {
                self.0.push(shape);
                self.0.len() - 1
            });
        Ok(Ty(
            u16::try_from(1000 + ix).map_err(|_| "too many aggregate types")?
        ))
    }
    fn shape(&self, t: Ty) -> &Shape {
        &self.0[t.0 as usize - 1000]
    }
    pub fn size(&self, t: Ty) -> u32 {
        if t.aggregate() {
            self.shape(t).size
        } else if t == Ty(999) {
            0
        } else {
            t.bits().div_ceil(8)
        }
    }
    pub fn align(&self, t: Ty) -> u32 {
        if t.aggregate() {
            self.shape(t).align
        } else {
            self.size(t).max(1)
        }
    }
    pub fn array(&self, t: Ty) -> Res<(Ty, u32)> {
        if t.aggregate()
            && let Kind::Array(elem, count) = self.shape(t).kind
        {
            Ok((elem, count))
        } else {
            Err("indexing a non-array".into())
        }
    }
    pub fn fields(&self, t: Ty) -> Res<usize> {
        if !t.aggregate() {
            return Err("expected aggregate".into());
        }
        Ok(match &self.shape(t).kind {
            Kind::Struct(_, fields) => fields.len(),
            Kind::Array(_, n) => *n as usize,
        })
    }
    pub fn field(&self, t: Ty, i: usize) -> Res<(u32, Ty)> {
        if i >= self.fields(t)? {
            return Err("invalid field index".into());
        }
        Ok(match &self.shape(t).kind {
            Kind::Struct(_, fields) => fields[i],
            Kind::Array(elem, _) => (self.size(*elem) * i as u32, *elem),
        })
    }
}
