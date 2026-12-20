// SPDX-License-Identifier: Apache-2.0
//! The numeric wire format originates in frontend/src/Wire.antt. Only the
//! Rattle reference compiler can produce it. Unknown tags are hard errors.
use crate::atomic::Action;
use crate::bulk::Op;
use crate::data::{Initial, Static};
use crate::layout::{Kind, Layouts, Shape, Tag};
use std::collections::BTreeMap;
pub type Res<T> = Result<T, String>;
pub const MAX_ARGS: usize = 256;
const MAX_FUNCTIONS: u64 = 8192;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Ty(pub u16);
impl Ty {
    pub fn bits(self) -> u32 {
        (self.0 % 100) as u32
    }
    pub fn integer(self) -> bool {
        matches!(self.0, 8 | 16 | 32 | 64 | 108 | 116 | 132 | 164)
    }
    pub fn signed(self) -> bool {
        self.0 >= 100 && self.0 < 200
    }
    pub fn float(self) -> bool {
        matches!(self.0, 232 | 264 | 632 | 664)
    }
    pub fn maybe_nan(self) -> bool {
        matches!(self.0, 632 | 664)
    }
    pub fn common_float(self, other: Self) -> Res<Self> {
        if !self.float() || !other.float() || self.bits() != other.bits() {
            return Err("expected floating operands of the same width".into());
        }
        Ok(if self.maybe_nan() { self } else { other })
    }
    pub fn pointer(self) -> bool {
        matches!(self.0, 364 | 464)
    }
    pub fn aggregate(self) -> bool {
        self.0 >= 1000
    }
    pub fn scalar(self) -> Res<Self> {
        if self.aggregate() {
            return Err("expected scalar, got aggregate".into());
        }
        self.value()
    }
    pub fn value(self) -> Res<Self> {
        if self.0 == 500 {
            return Err("uninhabited value".into());
        } else if self.0 == 999 {
            Err("unsupported or unspecialized value".into())
        } else {
            Ok(self)
        }
    }
}
#[derive(Clone, Copy, Debug)]
pub enum Arg {
    Local(usize),
    Const(Ty, u64),
    Literal(Ty, usize),
}
#[derive(Debug)]
pub enum Place {
    Deref(Ty, Arg),
    Field(usize, usize, Box<Place>),
    Index(Arg, Box<Place>),
    Further(Arg, Box<Place>),
}
#[derive(Debug)]
pub enum Expr {
    Use(Arg),
    FunctionPointer(u64),
    Wait(Arg, Arg, Option<Arg>),
    Wake(Arg, Option<Arg>),
    Unary(u64, Ty, Arg),
    Binary(u64, u64, Ty, Arg, Arg),
    Fused(Ty, Arg, Arg, Arg),
    Wide(u64, Ty, Vec<Arg>),
    Cast(u64, Ty, Ty, Arg),
    Size(Ty, bool),
    Load(Place),
    Address(Place),
    Construct(Ty, usize, Vec<Arg>),
    Extract(usize, usize, Arg),
    VariantAt(Place),
    VariantOf(Arg),
    Static(usize),
    Spawn(Arg, Arg, Arg),
    Inputs,
    Addr(Arg),
    WithAddr(Arg, Arg),
    Repeat(Ty, Arg),
    Io(u64, Arg, Arg, Arg),
    System(u64, Option<Arg>),
    Linux(u64, Vec<Arg>),
    Map(Arg),
    Unmap(Arg, Arg),
    Remap(Arg, Arg, Arg),
    Offset(Arg, Arg),
    Distance(Arg, Arg),
    Atomic(Action, bool, Ty, Arg),
    Fence,
    Yield,
    Select(Ty, Arg, Arg, Arg),
    Prefetch(Arg),
    Exposed(Arg),
}
#[derive(Debug)]
pub enum Stmt {
    Assign(usize, Expr),
    Return(Arg),
    If(Arg, Body, Body),
    Block(Body),
    Loop(Body),
    Exit(usize),
    Call(usize, u64, Vec<Arg>),
    Indirect(usize, Arg, Vec<Arg>),
    Vector(usize, Vector),
    Storage(usize, Ty, Body),
    Store(Place, Arg),
    Bulk(usize, Op, Arg, Arg, Arg),
    Trap,
    Switch(Arg, Vec<(Vec<u64>, Body)>, Body),
}
#[derive(Debug, Clone, Copy)]
pub enum Vector {
    Each(Arg),
    FromArray(Arg),
    ToArray(Arg),
    Select {
        bits: bool,
        mask: Arg,
        yes: Arg,
        no: Arg,
    },
    Bitmask(Arg),
    Binary {
        test: bool,
        op: u64,
        mode: u64,
        lane: Ty,
        left: Arg,
        right: Arg,
    },
}
pub type Body = Vec<Stmt>;
#[derive(Debug)]
pub struct Function {
    pub result: Ty,
    pub nargs: usize,
    pub locals: Vec<Ty>,
    pub body: Body,
}
#[derive(Debug)]
pub struct Program {
    pub main: u64,
    pub inputs: bool,
    pub layouts: Layouts,
    pub statics: Vec<Static>,
    pub tls_size: u64,
    pub functions: BTreeMap<u64, Function>,
}

// Only fully decoded slots in this function can be type backreferences.
struct Reader<'a>(&'a [u64], Layouts, bool, Vec<Static>, Vec<Ty>);
impl Reader<'_> {
    fn n(&mut self) -> Res<u64> {
        let (&n, rest) = self.0.split_first().ok_or("truncated MIR")?;
        self.0 = rest;
        Ok(n)
    }
    fn idx(&mut self) -> Res<usize> {
        usize::try_from(self.n()?).map_err(|_| "MIR index out of range".to_string())
    }
    fn count(&mut self) -> Res<usize> {
        let n = self.idx()?;
        if n > self.0.len() {
            return Err("MIR length exceeds input".into());
        }
        Ok(n)
    }
    fn ty(&mut self) -> Res<Ty> {
        self.nested_ty(0)
    }
    fn word32(&mut self) -> Res<u32> {
        self.n()?
            .try_into()
            .map_err(|_| "oversized MIR extent".into())
    }
    fn optional(&mut self) -> Res<Option<u64>> {
        match self.n()? {
            0 => Ok(None),
            1 => Ok(Some(self.n()?)),
            _ => Err("bad optional tag".into()),
        }
    }
    fn nominal(&mut self, wide: bool) -> Res<u128> {
        let lo = u128::from(self.n()?);
        Ok(if wide {
            lo | u128::from(self.n()?) << 64
        } else {
            lo
        })
    }
    fn nested_ty(&mut self, depth: u32) -> Res<Ty> {
        if depth >= 32 {
            return Err("aggregate nesting exceeds 32".into());
        }
        match self.n()? {
            510 if depth == 0 => {
                let slot = self.idx()?;
                self.4
                    .get(slot)
                    .copied()
                    .ok_or_else(|| format!("unresolved local type reference {slot}"))
            }
            t @ (505 | 506) => self.1.add(Shape {
                kind: Kind::Int128 { signed: t == 506 },
                size: 16,
                align: 16,
            }),
            504 => {
                let inner = self.nested_ty(depth + 1)?.value()?;
                self.1.add(Shape {
                    kind: Kind::Uninit(inner),
                    size: self.1.size(inner),
                    align: self.1.align(inner),
                })
            }
            t @ (501 | 507) => {
                let id = self.nominal(t == 507)?;
                let size = self.word32()?;
                let align = self.word32()?;
                let fields = (0..self.count()?)
                    .map(|_| Ok((self.word32()?, self.nested_ty(depth + 1)?.value()?)))
                    .collect::<Res<_>>()?;
                self.1.add(Shape {
                    kind: Kind::Struct(id, fields),
                    size,
                    align,
                })
            }
            t @ (503 | 508) => {
                let id = self.nominal(t == 508)?;
                let size = self.word32()?;
                let align = self.word32()?;
                let off = self.word32()?;
                let bytes = self.word32()?;
                let fallback = self
                    .optional()?
                    .map(usize::try_from)
                    .transpose()
                    .map_err(|_| "large variant index")?;
                let n = self.count()?;
                let values = (0..n).map(|_| self.optional()).collect::<Res<_>>()?;
                let tag = Tag {
                    off,
                    size: bytes,
                    fallback,
                    values,
                };
                let mut variants = Vec::new();
                for _ in 0..n {
                    let fields = (0..self.count()?)
                        .map(|_| Ok((self.word32()?, self.nested_ty(depth + 1)?.value()?)))
                        .collect::<Res<_>>()?;
                    variants.push(fields);
                }
                self.1.add(Shape {
                    kind: Kind::Enum(id, tag, variants),
                    size,
                    align,
                })
            }
            509 => {
                let count = self.word32()?;
                let lane = self.nested_ty(depth + 1)?;
                if !matches!(count, 16 | 32) || !matches!(lane, Ty(8 | 108)) {
                    return Err(format!("unsupported vector of {count} x {lane:?}"));
                }
                self.1.add(Shape {
                    kind: Kind::Vector(lane, count),
                    size: count,
                    align: count,
                })
            }
            502 => {
                let n = self.word32()?;
                let elem = self.nested_ty(depth + 1)?.value()?;
                let size = self.1.size(elem).checked_mul(n).ok_or("oversized array")?;
                self.1.add(Shape {
                    kind: Kind::Array(elem, n),
                    size,
                    align: self.1.align(elem),
                })
            }
            t @ (0 | 1 | 8 | 16 | 32 | 64 | 108 | 116 | 132 | 164 | 232 | 264 | 632 | 664 | 364
            | 464 | 500 | 999) => Ok(Ty(t as u16)),
            t => Err(format!("unsupported MIR type tag {t}")),
        }
    }
    fn arg(&mut self) -> Res<Arg> {
        match self.n()? {
            0 => Ok(Arg::Local(self.idx()?)),
            tag @ (1 | 2) => {
                let ty = self.ty()?;
                let low = self.n()?;
                if self.1.int128(ty).is_some() {
                    let high = if tag == 2 { self.n()? } else { 0 };
                    let i = self.3.len();
                    self.3.push(Static {
                        writable: false,
                        ty,
                        initial: Initial::Bits(u128::from(low) | (u128::from(high) << 64)),
                    });
                    Ok(Arg::Literal(ty, i))
                } else if tag == 1 {
                    Ok(Arg::Const(ty, low))
                } else {
                    Err("large constant requires 128-bit integer".into())
                }
            }
            n => Err(format!("bad operand tag {n}")),
        }
    }
    fn place(&mut self, d: u32) -> Res<Place> {
        if d > 64 {
            return Err("place nesting exceeds 64".into());
        }
        Ok(match self.n()? {
            0 => Place::Deref(self.ty()?, self.arg()?),
            1 => Place::Field(self.idx()?, self.idx()?, Box::new(self.place(d + 1)?)),
            2 => Place::Index(self.arg()?, Box::new(self.place(d + 1)?)),
            3 => Place::Further(self.arg()?, Box::new(self.place(d + 1)?)),
            n => return Err(format!("unsupported place tag {n}")),
        })
    }
    fn initial(&mut self, d: u32) -> Res<Initial> {
        if d > 32 {
            return Err("static initializer too deep".into());
        }
        Ok(match self.n()? {
            0 => Initial::Bits(u128::from(self.n()?)),
            5 => Initial::Bits(u128::from(self.n()?) | (u128::from(self.n()?) << 64)),
            1 => {
                let variant = self.idx()?;
                let mut fields = Vec::new();
                loop {
                    match self.n()? {
                        0 => break,
                        1 => fields.push(self.initial(d + 1)?),
                        _ => return Err("invalid static fields".into()),
                    }
                }
                Initial::Fields(variant, fields)
            }
            2 => Initial::Repeat(self.word32()?, Box::new(self.initial(d + 1)?)),
            3 => Initial::Address(self.idx()?, self.idx()?),
            4 => Initial::Zero,
            6 => Initial::Code(self.n()?),
            n => return Err(format!("unsupported static initializer {n}")),
        })
    }
    fn expr(&mut self) -> Res<Expr> {
        Ok(match self.n()? {
            1 => Expr::Use(self.arg()?),
            t @ (2 | 3 | 13 | 14 | 23..=27 | 45 | 47..=52 | 58 | 59) => {
                Expr::Unary(t, self.ty()?, self.arg()?)
            }
            4 => Expr::Binary(self.n()?, self.n()?, self.ty()?, self.arg()?, self.arg()?),
            t @ (5..=7 | 15 | 44 | 53) => Expr::Cast(t, self.ty()?, self.ty()?, self.arg()?),
            t @ (8 | 9) => Expr::Size(self.ty()?, t == 9),
            10 => Expr::Load(self.place(0)?),
            11 => Expr::Address(self.place(0)?),
            12 => Expr::Io(self.n()?, self.arg()?, self.arg()?, self.arg()?),
            16 => Expr::Construct(
                self.ty()?,
                self.idx()?,
                (0..self.count()?).map(|_| self.arg()).collect::<Res<_>>()?,
            ),
            17 => Expr::Extract(self.idx()?, self.idx()?, self.arg()?),
            29 => Expr::VariantAt(self.place(0)?),
            30 => Expr::VariantOf(self.arg()?),
            18 => Expr::Static(self.idx()?),
            19 => {
                self.2 = true;
                Expr::Inputs
            }
            20 => Expr::Addr(self.arg()?),
            21 => Expr::WithAddr(self.arg()?, self.arg()?),
            22 => Expr::Repeat(self.ty()?, self.arg()?),
            28 => Expr::Fused(self.ty()?, self.arg()?, self.arg()?, self.arg()?),
            31 => Expr::Map(self.arg()?),
            32 => Expr::Unmap(self.arg()?, self.arg()?),
            33 => Expr::Remap(self.arg()?, self.arg()?, self.arg()?),
            34 => Expr::Offset(self.arg()?, self.arg()?),
            35 => Expr::Distance(self.arg()?, self.arg()?),
            op @ 36..=40 => {
                let seq = match self.n()? {
                    0 => false,
                    1 => true,
                    _ => return Err("unknown atomic ordering".into()),
                };
                let ty = self.ty()?;
                let p = self.arg()?;
                let action = match op {
                    36 => Action::Load,
                    37 => Action::Store(self.arg()?),
                    38 => Action::Swap(self.arg()?),
                    39 => Action::Add(self.arg()?),
                    40 => Action::Compare(self.arg()?, self.arg()?),
                    _ => unreachable!(),
                };
                Expr::Atomic(action, seq, ty, p)
            }
            41 => Expr::Fence,
            42 => Expr::Yield,
            43 => Expr::Select(self.ty()?, self.arg()?, self.arg()?, self.arg()?),
            46 => Expr::Prefetch(self.arg()?),
            54 => Expr::Exposed(self.arg()?),
            55 => Expr::System(self.n()?, None),
            56 => Expr::System(self.n()?, Some(self.arg()?)),
            57 => Expr::Wide(
                self.n()?,
                self.ty()?,
                (0..self.count()?).map(|_| self.arg()).collect::<Res<_>>()?,
            ),
            65 => {
                let op = self.n()?;
                let n = self.count()?;
                // renameat2 and linkat carry two path lengths after the
                // five Linux arguments. No other operation takes seven.
                if n > 6 && !(matches!(op, 25 | 35) && n == 7) {
                    return Err("too many Linux arguments".into());
                }
                Expr::Linux(op, (0..n).map(|_| self.arg()).collect::<Res<_>>()?)
            }
            901 => return Err("missing static initializer".into()),
            902 => return Err("missing thread-local object".into()),
            60 => Expr::FunctionPointer(self.n()?),
            61 => Expr::Wait(self.arg()?, self.arg()?, None),
            62 => Expr::Wait(self.arg()?, self.arg()?, Some(self.arg()?)),
            63 => Expr::Wake(self.arg()?, None),
            64 => Expr::Wake(self.arg()?, Some(self.arg()?)),
            66 => Expr::Spawn(self.arg()?, self.arg()?, self.arg()?),
            903 => return Err("unsupported wide integer operation".into()),
            904 => return Err("unsupported intrinsic or system call".into()),
            905 | 906 => return Err("unsupported generic layout query".into()),
            907 => return Err("unsupported function pointer".into()),
            908 => return Err("unsupported witness table pointer".into()),
            909 => return Err("unsupported unary operation".into()),
            t => return Err(format!("unsupported MIR rvalue {t}")),
        })
    }
    fn body(&mut self, depth: usize) -> Res<Body> {
        if depth > 384 {
            return Err("MIR nesting exceeds 384".into());
        }
        let mut body = Vec::new();
        loop {
            let stmt = match self.n()? {
                0 => break,
                1 => Stmt::Assign(self.idx()?, self.expr()?),
                2 => Stmt::Return(self.arg()?),
                3 => Stmt::If(self.arg()?, self.body(depth + 1)?, self.body(depth + 1)?),
                4 => Stmt::Block(self.body(depth + 1)?),
                5 => Stmt::Loop(self.body(depth + 1)?),
                6 => Stmt::Exit(self.idx()?),
                7 => Stmt::Call(
                    self.idx()?,
                    self.n()?,
                    (0..self.count()?).map(|_| self.arg()).collect::<Res<_>>()?,
                ),
                8 | 9 => Stmt::Trap,
                10 => {
                    let arg = self.arg()?;
                    let mut cases = Vec::new();
                    loop {
                        match self.n()? {
                            0 => break,
                            1 => cases.push((
                                (0..self.count()?).map(|_| self.n()).collect::<Res<_>>()?,
                                self.body(depth + 1)?,
                            )),
                            tag => return Err(format!("invalid switch arm tag {tag}")),
                        }
                    }
                    Stmt::Switch(arg, cases, self.body(depth + 1)?)
                }
                11 => Stmt::Storage(self.idx()?, self.ty()?, self.body(depth + 1)?),
                12 => Stmt::Store(self.place(0)?, self.arg()?),
                13 => {
                    let i = self.idx()?;
                    let op = match self.n()? {
                        1 => Op::Move,
                        2 => Op::Copy,
                        3 => Op::Fill,
                        4 => Op::Compare,
                        _ => return Err("unsupported bulk operation".into()),
                    };
                    Stmt::Bulk(i, op, self.arg()?, self.arg()?, self.arg()?)
                }
                14 => {
                    let i = self.idx()?;
                    let op = match self.n()? {
                        1 => Vector::Each(self.arg()?),
                        2 => Vector::FromArray(self.arg()?),
                        3 => Vector::Bitmask(self.arg()?),
                        kind @ (4 | 5) => Vector::Binary {
                            test: kind == 5,
                            op: self.n()?,
                            mode: self.n()?,
                            lane: self.ty()?,
                            left: self.arg()?,
                            right: self.arg()?,
                        },
                        6 => Vector::ToArray(self.arg()?),
                        kind @ (7 | 8) => Vector::Select {
                            bits: kind == 8,
                            mask: self.arg()?,
                            yes: self.arg()?,
                            no: self.arg()?,
                        },
                        _ => return Err("unsupported vector operation".into()),
                    };
                    Stmt::Vector(i, op)
                }
                15 => Stmt::Indirect(
                    self.idx()?,
                    self.arg()?,
                    (0..self.count()?).map(|_| self.arg()).collect::<Res<_>>()?,
                ),
                905 => return Err("no matching descriptor for a dynamic layout query".into()),
                907 => return Err("unresolved generic argument or target of a dynamic call".into()),
                t => return Err(format!("unsupported MIR statement {t}")),
            };
            body.push(stmt);
        }
        Ok(body)
    }
}

pub fn decode(words: &[u64]) -> Res<Program> {
    let mut s = Reader(words, Layouts::default(), false, Vec::new(), Vec::new());
    if s.n()? != 4 {
        return Err("unsupported MIR wire version".into());
    }
    let main = s.n()?;
    if main >= MAX_FUNCTIONS {
        return Err("invalid main function index".into());
    }
    let mut statics = Vec::new();
    let mut tls_size = 0u64;
    for index in 0..s.count()? {
        let storage = s.n()?;
        if storage > 2 {
            return Err("invalid static visibility".into());
        }
        let ty = s.ty().map_err(|e| format!("static {index}: {e}"))?;
        let initial = if storage == 2 {
            ty.value()?;
            if s.n()? != 4 {
                return Err("thread-local storage requires zero initialization".into());
            }
            let offset = tls_size.next_multiple_of(u64::from(s.1.align(ty)));
            tls_size = offset + u64::from(s.1.size(ty).max(1));
            if tls_size > 16 * 1024 * 1024 {
                return Err("thread-local storage exceeds 16 MiB".into());
            }
            Initial::Tls(offset)
        } else {
            s.initial(0).map_err(|e| format!("static {index}: {e}"))?
        };
        statics.push(Static {
            writable: storage == 1,
            ty,
            initial,
        });
    }
    s.3 = statics;
    let mut functions = BTreeMap::new();
    let count = s.count()?;
    if count as u64 > MAX_FUNCTIONS {
        return Err(format!("too many functions, maximum {MAX_FUNCTIONS}"));
    }
    for _ in 0..count {
        match s.n()? {
            1 => {}
            996 => {
                let id = s.n()?;
                let count = s.count()?;
                let bytes = (0..count)
                    .map(|_| u8::try_from(s.n()?).map_err(|_| "invalid name".to_string()))
                    .collect::<Res<Vec<_>>>()?;
                let name = String::from_utf8_lossy(&bytes);
                return Err(format!(
                    "missing or unspecializable function from item {id} ({name:?})"
                ));
            }
            998 => {
                return Err(format!(
                    "reachability limit of {MAX_FUNCTIONS} function instances exceeded"
                ));
            }
            997 => return Err("could not resolve static initializers in the library index".into()),
            _ => return Err("unsupported MIR definition".into()),
        }
        let id = s.n()?;
        if id >= MAX_FUNCTIONS {
            return Err(format!("invalid function index {id}"));
        }
        if s.n()? != 0 {
            return Err(format!("generic function {id} requires specialization"));
        }
        let result = s
            .ty()
            .map_err(|e| format!("result of function {id}: {e}"))?;
        let nargs = s.count()?;
        let nvars = s.count()?;
        // A stack home is at least eight bytes. Frame::new also checks the
        // actual byte count, including aggregates and nested storage.
        if nargs > MAX_ARGS || nargs + nvars > 4096 {
            return Err(format!(
                "function {id} exceeds frame limits ({nargs} parameters and {nvars} locals)"
            ));
        }
        s.4.reserve(nargs + nvars);
        for i in 0..nargs + nvars {
            let ty = s
                .ty()
                .map_err(|e| format!("function {id} local {i}: {e}"))?;
            s.4.push(ty);
        }
        let body = s.body(0).map_err(|e| format!("function {id}: {e}"))?;
        let locals = std::mem::take(&mut s.4);
        if functions
            .insert(
                id,
                Function {
                    result,
                    nargs,
                    locals,
                    body,
                },
            )
            .is_some()
        {
            return Err("duplicate function ID".into());
        }
    }
    if !s.0.is_empty() {
        return Err("trailing MIR data".into());
    }
    let entry = functions.get(&main).ok_or("missing main")?;
    if entry.nargs != 0 || !matches!(entry.result, Ty(8) | Ty(0)) {
        return Err("expected fn main() or fn main() -> u8".into());
    }
    Ok(Program {
        main,
        functions,
        layouts: s.1,
        inputs: s.2,
        statics: s.3,
        tls_size,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn reports_unavailable_items() {
        let missing = decode(&[4, 0, 0, 1, 996, 31, 3, 102, 111, 111]).unwrap_err();
        assert!(missing.contains("item 31") && missing.contains("foo"));
        assert!(decode(&[4, 0, 0, 1, 996, 31, 3, 102]).is_err());
        assert!(decode(&[4, 0, 0, 1, 998]).unwrap_err().contains("8192"));
    }
    #[test]
    fn local_type_references_are_bounded_to_completed_slots() {
        let mut wire = vec![4, 0, 0, 1, 1, 0, 0, 8, 0, 2, 8, 510, 0, 2, 1, 510, 1, 63, 0];
        let program = decode(&wire).unwrap();
        assert_eq!(program.functions[&0].locals, [Ty(8), Ty(8)]);
        wire[12] = 1;
        assert!(decode(&wire).unwrap_err().contains("unresolved local type"));
        wire[12] = 0;
        wire[3] = 2;
        wire.extend([1, 1, 0, 510, 1, 0, 0, 0]);
        assert!(decode(&wire).unwrap_err().contains("unresolved local type"));
        assert!(decode(&[4, 0, 1, 0, 510, 0, 4, 1, 1, 0, 0, 0, 0, 0, 0]).is_err());
    }
    #[test]
    fn checks_header_and_truncation() {
        let sample = [4, 5, 0, 1, 1, 5, 0, 8, 0, 0, 2, 1, 8, 42, 0];
        assert!(decode(&sample).is_ok());
        for i in 0..sample.len() {
            assert!(decode(&sample[..i]).is_err());
        }
        assert!(decode(&[2, 1, u64::MAX]).is_err());
        assert!(decode(&[2]).is_err());
    }
}
