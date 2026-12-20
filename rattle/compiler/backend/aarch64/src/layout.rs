// SPDX-License-Identifier: Apache-2.0
//! Validate and intern layouts supplied by RattleLanguage.Layout. A nominal
//! type keeps its id even when another struct has identical physical fields.
use crate::mir::{Res, Ty};

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Tag {
    pub off: u32,
    pub size: u32,
    pub fallback: Option<usize>,
    pub values: Vec<Option<u64>>,
}
impl Tag {
    pub fn ty(&self) -> Ty {
        Ty((self.size * 8) as u16)
    }
}
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Kind {
    Struct(u128, Vec<(u32, Ty)>),
    Array(Ty, u32),
    Vector(Ty, u32),
    // Exact extent and alignment of the inner type, but with no projections.
    Uninit(Ty),
    Int128 { signed: bool },
    Enum(u128, Tag, Vec<Vec<(u32, Ty)>>),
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
            || shape.align > 32
            || shape.size > 16 * 1024 * 1024
            || !shape.size.is_multiple_of(shape.align)
        {
            return Err(format!(
                "unsupported aggregate extent of {} bytes with alignment {}",
                shape.size, shape.align
            ));
        }
        let check_fields = |fields: &[(u32, Ty)]| -> Res<()> {
            for &(off, t) in fields {
                let bytes = self.size(t);
                if !off.is_multiple_of(self.align(t))
                    || off > shape.size
                    || bytes > shape.size - off
                {
                    return Err("invalid MIR field offset".into());
                }
            }
            Ok(())
        };
        match &shape.kind {
            Kind::Struct(_, fields) => check_fields(fields)?,
            Kind::Array(_, _) | Kind::Vector(_, _) | Kind::Uninit(_) | Kind::Int128 { .. } => {}
            Kind::Enum(_, tag, cases) => {
                if !matches!(tag.size, 0 | 1 | 2 | 4 | 8)
                    || tag.off > shape.size
                    || tag.size > shape.size - tag.off
                    || tag.values.len() != cases.len()
                    || tag
                        .fallback
                        .is_some_and(|i| i >= cases.len() || tag.values[i].is_some())
                {
                    return Err("invalid enum layout".into());
                }
                let mut distinct = std::collections::BTreeSet::new();
                for &value in tag.values.iter().flatten() {
                    if tag.size == 0
                        || (tag.size < 8 && value >= 1u64 << (8 * tag.size))
                        || !distinct.insert(value)
                    {
                        return Err("invalid enum tag".into());
                    }
                }
                for case in cases {
                    check_fields(case)?;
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
    pub fn int128(&self, t: Ty) -> Option<bool> {
        if t.aggregate()
            && let Kind::Int128 { signed } = self.shape(t).kind
        {
            Some(signed)
        } else {
            None
        }
    }
    pub fn wide_align(&self) -> bool {
        self.0.iter().any(|shape| shape.align > 16)
    }
    pub fn vector(&self, t: Ty) -> Res<(Ty, u32)> {
        if t.aggregate()
            && let Kind::Vector(lane, count) = self.shape(t).kind
        {
            return Ok((lane, count));
        }
        Err("expected byte vector".into())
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
    pub fn tag(&self, t: Ty) -> Res<Option<&Tag>> {
        if !t.aggregate() {
            return Err("expected aggregate for variant".into());
        }
        Ok(match &self.shape(t).kind {
            Kind::Enum(_, tag, _) => Some(tag),
            _ => None,
        })
    }
    // An untagged case carries its discriminant in its data (a niche).
    pub fn write_tag(&self, t: Ty, variant: usize) -> Res<Option<(u32, Ty, u64)>> {
        let Some(tag) = self.tag(t)? else {
            return if variant == 0 {
                Ok(None)
            } else {
                Err("invalid record variant".into())
            };
        };
        if tag.fallback == Some(variant) {
            return Ok(None);
        }
        let value = tag
            .values
            .get(variant)
            .copied()
            .flatten()
            .ok_or("invalid or uninhabited variant")?;
        Ok(Some((tag.off, tag.ty(), value)))
    }
    pub fn fields(&self, t: Ty, variant: usize) -> Res<usize> {
        if !t.aggregate() {
            return Err("expected aggregate".into());
        }
        Ok(match &self.shape(t).kind {
            Kind::Struct(_, fields) if variant == 0 => fields.len(),
            Kind::Array(_, n) | Kind::Vector(_, n) if variant == 0 => *n as usize,
            Kind::Enum(_, _, v) => v.get(variant).ok_or("invalid enum variant")?.len(),
            _ => return Err("invalid variant".into()),
        })
    }
    pub fn field(&self, t: Ty, variant: usize, i: usize) -> Res<(u32, Ty)> {
        if i >= self.fields(t, variant)? {
            return Err("invalid field index".into());
        }
        Ok(match &self.shape(t).kind {
            Kind::Struct(_, fields) => fields[i],
            Kind::Array(elem, _) | Kind::Vector(elem, _) => (self.size(*elem) * i as u32, *elem),
            Kind::Enum(_, _, v) => v[variant][i],
            Kind::Uninit(_) | Kind::Int128 { .. } => {
                return Err("cannot project opaque bytes".into());
            }
        })
    }
}
