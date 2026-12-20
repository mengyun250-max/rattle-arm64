// SPDX-License-Identifier: Apache-2.0
//! Baseline AArch64 lowering. Locals have stack homes and remain live across
//! calls. X9-X12 and V16-V18 are scratch. Never use the platform register X18.
use crate::a64::{Assembler, Label};
use crate::fp;
use crate::mir::{Arg, Body, Expr, Function, Program, Res, Stmt, Ty};
use std::collections::BTreeMap;

const RET: u32 = 0xd65f03c0;
const TRAP: u32 = 0; // UDF #0, for invalid operations and unreachable MIR.
const EQ: u32 = 0;
const NE: u32 = 1;
const HS: u32 = 2;
const LO: u32 = 3;
const VS: u32 = 6;
const HI: u32 = 8;
const LS: u32 = 9;
const GE: u32 = 10;
const LT: u32 = 11;
const GT: u32 = 12;
const LE: u32 = 13;

fn normalize(a: &mut Assembler, rd: u32, t: Ty) {
    match t.bits() {
        64 => {}
        0 => a.imm(rd, 0),
        b => {
            let op = if t.signed() { 0x93400000 } else { 0xd3400000 };
            a.emit(op | (b - 1) << 10 | rd << 5 | rd);
        }
    }
}

// Reserve different stack locations for overlapping storage lifetimes.
// Siblings can safely reuse an address. Locals themselves have separate homes.
fn storage_slots(code: &Body) -> usize {
    code.iter()
        .map(|stmt| match stmt {
            Stmt::Storage(_, _, b) => 1 + storage_slots(b),
            Stmt::Block(b) | Stmt::Loop(b) => storage_slots(b),
            Stmt::If(_, a, b) => storage_slots(a).max(storage_slots(b)),
            Stmt::Switch(_, arms, b) => arms
                .iter()
                .map(|(_, a)| storage_slots(a))
                .fold(storage_slots(b), usize::max),
            _ => 0,
        })
        .max()
        .unwrap_or(0)
}

fn memory_op(t: Ty, load: bool) -> Res<u32> {
    // [x10], data in x9. Caller handles unit (no memory access).
    let base = match t.scalar()?.bits() {
        1 | 8 => 0x39000000,
        16 => 0x79000000,
        32 => 0xb9000000,
        64 => 0xf9000000,
        _ => return Err(format!("unsupported memory width for {t:?}")),
    };
    Ok(base | (u32::from(load) << 22) | 10 << 5 | 9)
}

struct Lower<'a> {
    a: &'a mut Assembler,
    program: &'a Program,
    labels: &'a BTreeMap<u64, Label>,
    func: &'a Function,
    leave: Label,
    trap: Label,
    exits: Vec<Label>,
    slots: u32,
}

impl Lower<'_> {
    fn local(&self, l: usize) -> Res<Ty> {
        self.func
            .locals
            .get(l)
            .copied()
            .ok_or_else(|| format!("invalid local {l}"))?
            .scalar()
    }
    fn store(&mut self, l: usize, r: u32) -> Res<()> {
        let ty = self.local(l)?;
        normalize(self.a, r, ty);
        self.a.emit(0xf90003e0 | (l as u32) << 10 | r);
        Ok(())
    }
    fn arg(&mut self, arg: Arg, r: u32) -> Res<Ty> {
        match arg {
            Arg::Local(l) => {
                let t = self.local(l)?;
                self.a.emit(0xf94003e0 | (l as u32) << 10 | r);
                Ok(t)
            }
            Arg::Const(t, value) => {
                t.scalar()?;
                self.a.imm(r, value);
                normalize(self.a, r, t);
                Ok(t)
            }
        }
    }
    fn require(t: Ty, expected: Ty) -> Res<()> {
        if t == expected {
            Ok(())
        } else {
            Err(format!("type mismatch: {t:?} vs {expected:?}"))
        }
    }
    fn pointer(&mut self, arg: Arg, r: u32) -> Res<()> {
        if !self.arg(arg, r)?.pointer() {
            return Err("expected pointer operand".into());
        }
        Ok(())
    }
    // Conversion and arithmetic results must fit their declared width.
    fn check_width(&mut self, t: Ty) {
        if t.bits() == 64 {
            return;
        }
        self.a.emit(0xaa0903ec); // mov x12,x9
        normalize(self.a, 9, t);
        self.a.emit(0xeb09019f); // cmp x12,x9
        self.a.cond(NE, self.trap);
    }
    fn assign(&mut self, i: usize, e: &Expr) -> Res<()> {
        let dst = self.local(i)?;
        match *e {
            Expr::Use(x) => Self::require(self.arg(x, 9)?, dst)?,
            Expr::Size(t, align) => {
                Self::require(dst, Ty(64))?;
                let bytes = (t.scalar()?.bits() as u64).div_ceil(8);
                self.a.imm(9, bytes.max(u64::from(align)));
            }
            Expr::Load(t, p) => {
                Self::require(t, dst)?;
                self.pointer(p, 10)?;
                if t != Ty(0) {
                    self.a.emit(memory_op(t, true)?);
                }
            }
            Expr::Io(call, file, ptr, count) => {
                Self::require(dst, Ty(164))?;
                Self::require(self.arg(file, 0)?, Ty(32))?;
                self.pointer(ptr, 1)?;
                Self::require(self.arg(count, 2)?, Ty(64))?;
                let nr = match call {
                    1 => 64,
                    2 => 63,
                    _ => return Err("unsupported Linux syscall".into()),
                };
                self.a.imm(8, nr);
                self.a.emit(0xd4000001); // svc #0
                self.a.emit(0xaa0003e9); // mov x9, x0
            }
            Expr::Address(p) => {
                if !dst.pointer() {
                    return Err("expected address destination".into());
                }
                self.pointer(p, 9)?;
            }
            Expr::Unary(op, t, x) => {
                Self::require(t, dst)?;
                Self::require(self.arg(x, 9)?, t)?;
                if t.float() {
                    fp::unary(self.a, self.trap, t, op)?;
                } else {
                    match op {
                        2 => {
                            self.a.emit(0xeb0903e9); // negs
                            self.a.cond(VS, self.trap);
                            self.check_width(t);
                        }
                        3 => self.a.emit(0xaa2903e9), // mvn
                        _ => return Err(format!("unsupported integer unary {op}")),
                    }
                }
            }
            Expr::Binary(op, mode, t, x, y) => {
                Self::require(self.arg(x, 9)?, t)?;
                let rhs = self.arg(y, 10)?;
                if !matches!(op, 9 | 10) {
                    Self::require(rhs, t)?;
                }
                Self::require(dst, if (11..=16).contains(&op) { Ty(1) } else { t })?;
                self.binary(op, mode, t)?;
            }
            Expr::Cast(kind, src, to, x) => {
                Self::require(self.arg(x, 9)?, src)?;
                Self::require(to, dst)?;
                if kind == 7 {
                    if src.bits() != to.bits() {
                        return Err("bit cast changes size".into());
                    }
                } else if src.float() || to.float() {
                    fp::convert(self.a, self.trap, src, to, kind)?;
                    if !to.float() {
                        self.check_width(to);
                    }
                } else if kind == 5 {
                    if src.signed() != to.signed() {
                        self.a.emit(0xf100013f); // cmp x9,#0
                        self.a.cond(LT, self.trap);
                    }
                    self.check_width(to);
                }
            }
        }
        self.store(i, 9)
    }
    fn binary(&mut self, op: u64, mode: u64, t: Ty) -> Res<()> {
        if t.float() {
            return fp::binary(self.a, self.trap, t, op, mode);
        }
        if mode > 1 {
            return Err(format!("unsupported operator {op} for {t:?}, mode {mode}"));
        }
        let signed = t.signed();
        match op {
            1 | 2 => {
                self.a.emit(if op == 1 { 0xab0a0129 } else { 0xeb0a0129 }); // adds / subs
                if mode == 0 {
                    if t.bits() == 64 {
                        let overflow = if signed {
                            VS
                        } else if op == 1 {
                            HS
                        } else {
                            LO
                        };
                        self.a.cond(overflow, self.trap);
                    } else {
                        self.check_width(t);
                    }
                }
            }
            3 => {
                if mode == 0 && t.bits() == 64 {
                    self.a.emit(if signed { 0x9b4a7d2b } else { 0x9bca7d2b }); // smulh / umulh
                }
                self.a.emit(0x9b0a7d29);
                if mode == 0 {
                    if t.bits() == 64 {
                        if signed {
                            self.a.emit(0xeb89fd7f); // cmp x11, x9, asr #63
                        } else {
                            self.a.emit(0xf100017f); // cmp x11, #0
                        }
                        self.a.cond(NE, self.trap);
                    } else {
                        self.check_width(t);
                    }
                }
            }
            4 | 5 => {
                self.a.cbz(10, self.trap);
                if mode == 0 && signed {
                    // MIN / -1 is also invalid for the strict remainder.
                    let valid = self.a.label();
                    self.a.emit(0xb100055f); // cmn x10,#1
                    self.a.cond(NE, valid);
                    self.a.imm(11, 1u64 << (t.bits() - 1));
                    normalize(self.a, 11, t);
                    self.a.emit(0xeb0b013f); // cmp x9,x11
                    self.a.cond(EQ, self.trap);
                    self.a.bind(valid);
                }
                let div = if signed { 0x9aca0d20 } else { 0x9aca0920 };
                if op == 4 {
                    self.a.emit(div | 9);
                } else {
                    self.a.emit(div | 11);
                    self.a.emit(0x9b0aa569); // msub x9,x11,x10,x9
                }
            }
            6 => self.a.emit(0x8a0a0129),
            7 => self.a.emit(0xaa0a0129),
            8 => self.a.emit(0xca0a0129),
            9 | 10 => {
                if mode == 0 {
                    self.a.emit(0xf100015f | t.bits() << 10); // cmp x10, #width
                    self.a.cond(HS, self.trap); // includes negative signed counts
                } else if t.bits() < 64 {
                    self.a.imm(11, (t.bits() - 1) as u64);
                    self.a.emit(0x8a0b014a);
                }
                self.a.emit(if op == 9 {
                    0x9aca2129
                } else if signed {
                    0x9aca2929
                } else {
                    0x9aca2529
                });
            }
            11..=18 => {
                self.a.emit(0xeb0a013f); // cmp x9,x10
                let cc = match op {
                    11 => EQ,
                    12 => NE,
                    13 | 17 => {
                        if signed {
                            LT
                        } else {
                            LO
                        }
                    }
                    14 => {
                        if signed {
                            LE
                        } else {
                            LS
                        }
                    }
                    15 | 18 => {
                        if signed {
                            GT
                        } else {
                            HI
                        }
                    }
                    16 => {
                        if signed {
                            GE
                        } else {
                            HS
                        }
                    }
                    _ => unreachable!(),
                };
                if op >= 17 {
                    self.a.emit(0x9a8a0129 | (cc << 12));
                } else {
                    self.a.emit(0x9a9f07e9 | ((cc ^ 1) << 12));
                }
            }
            _ => return Err(format!("unsupported MIR binary operator {op}")),
        }
        Ok(())
    }
    fn statements(&mut self, code: &Body) -> Res<()> {
        for stmt in code {
            match stmt {
                Stmt::Assign(i, e) => self.assign(*i, e)?,
                Stmt::Return(v) => {
                    let ty = self.func.result;
                    Self::require(self.arg(*v, 0)?, ty)?;
                    if ty.float() {
                        fp::to_fp(self.a, ty, 0, 0);
                    }
                    self.a.jump(self.leave);
                    break;
                }
                Stmt::If(arg, left, right) => {
                    Self::require(self.arg(*arg, 9)?, Ty(1))?;
                    let other = self.a.label();
                    let end = self.a.label();
                    self.a.cbz(9, other);
                    self.statements(left)?;
                    self.a.jump(end);
                    self.a.bind(other);
                    self.statements(right)?;
                    self.a.bind(end);
                }
                Stmt::Block(block) => {
                    let done = self.a.label();
                    self.exits.push(done);
                    self.statements(block)?;
                    self.exits.pop();
                    self.a.bind(done);
                }
                Stmt::Loop(body) => {
                    let start = self.a.label();
                    self.a.bind(start);
                    self.exits.push(start);
                    self.statements(body)?;
                    self.exits.pop();
                    self.a.jump(start);
                }
                Stmt::Exit(depth) => {
                    let dest = self
                        .exits
                        .iter()
                        .rev()
                        .nth(*depth)
                        .ok_or("invalid block exit depth")?;
                    self.a.jump(*dest);
                    break;
                }
                Stmt::Call(dst, f, args) => {
                    let target = self
                        .program
                        .functions
                        .get(f)
                        .ok_or_else(|| format!("unresolved function {f}"))?;
                    if target.nargs != args.len() {
                        return Err("invalid call arity".into());
                    }
                    let (mut x, mut v) = (0, 0);
                    for (i, &arg) in args.iter().enumerate() {
                        let t = target.locals[i];
                        if t.float() {
                            Self::require(self.arg(arg, 9)?, t)?;
                            fp::to_fp(self.a, t, v, 9);
                            v += 1;
                        } else {
                            Self::require(self.arg(arg, x)?, t)?;
                            x += 1;
                        }
                    }
                    Self::require(self.local(*dst)?, target.result)?;
                    self.a.call(self.labels[f]);
                    if target.result.float() {
                        fp::from_fp(self.a, target.result, 0, 0);
                    }
                    self.store(*dst, 0)?;
                }
                Stmt::Storage(l, t, b) => {
                    if *t != Ty(500) {
                        t.scalar()?;
                    }
                    Self::require(self.local(*l)?, Ty(464))?;
                    self.a.emit(0x910003e9 | self.slots * 8 << 10); // add x9,sp,#offset
                    self.store(*l, 9)?;
                    self.a.emit(0xf900013f); // str xzr,[x9]
                    self.slots += 1;
                    self.statements(b)?;
                    self.slots -= 1;
                }
                Stmt::Store(t, p, v) => {
                    Self::require(self.arg(*v, 9)?, *t)?;
                    self.pointer(*p, 10)?;
                    if *t != Ty(0) {
                        self.a.emit(memory_op(*t, false)?);
                    }
                }
                Stmt::Trap => {
                    self.a.jump(self.trap);
                    break;
                }
                Stmt::Switch(a, cases, other) => {
                    let t = self.arg(*a, 9)?;
                    let end = self.a.label();
                    for (keys, arm) in cases {
                        let take = self.a.label();
                        let next = self.a.label();
                        for &key in keys {
                            self.a.imm(10, key);
                            normalize(self.a, 10, t);
                            self.a.emit(0xca0a012b); // eor x11,x9,x10
                            self.a.cbz(11, take);
                        }
                        self.a.jump(next);
                        self.a.bind(take);
                        self.statements(arm)?;
                        self.a.jump(end);
                        self.a.bind(next);
                    }
                    self.statements(other)?;
                    self.a.bind(end);
                }
            }
        }
        Ok(())
    }
    fn function(&mut self) -> Res<()> {
        let frame = ((self.slots + storage_slots(&self.func.body) as u32) * 8).next_multiple_of(16);
        if frame > 4080 {
            return Err("frame exceeds 4080 bytes".into());
        }
        self.a.emit(0xa9bf7bfd); // stp x29,x30,[sp,#-16]!
        self.a.emit(0x910003fd); // mov x29,sp
        if frame > 0 {
            self.a.emit(0xd10003ff | frame << 10);
        }
        let (mut x, mut v) = (0, 0);
        for i in 0..self.func.nargs {
            let t = self.local(i)?;
            if t.float() {
                fp::from_fp(self.a, t, 9, v);
                self.store(i, 9)?;
                v += 1;
            } else {
                self.store(i, x)?;
                x += 1;
            }
        }
        self.statements(&self.func.body)?;
        self.a.emit(TRAP); // falling off the end is not an implicit return
        self.a.bind(self.leave);
        self.a.emit(0x910003bf); // mov sp,x29
        self.a.emit(0xa8c17bfd); // ldp x29,x30,[sp],#16
        self.a.emit(RET);
        Ok(())
    }
}

pub fn compile(p: &Program) -> Res<Vec<u8>> {
    let mut a = Assembler::default();
    let labels: BTreeMap<_, _> = p.functions.keys().map(|&id| (id, a.label())).collect();
    a.start(labels[&p.main]);
    let trap = a.label();
    for (id, f) in &p.functions {
        a.bind(labels[id]);
        let leave = a.label();
        let mut lower = Lower {
            a: &mut a,
            program: p,
            labels: &labels,
            func: f,
            leave,
            trap,
            exits: Vec::new(),
            slots: f.locals.len() as u32,
        };
        lower
            .function()
            .map_err(|e| format!("function {id}: {e}"))?;
    }
    a.bind(trap);
    a.emit(TRAP);
    a.finish()
}
