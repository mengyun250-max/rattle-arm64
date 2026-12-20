// SPDX-License-Identifier: Apache-2.0
//! Baseline AArch64 lowering. Locals have stack homes and remain live across
//! calls. X9-X17 and V16-V18 are scratch. Never use the platform register X18.
use crate::a64::{Assembler, Label};
use crate::atomic::{self, Action};
use crate::bulk::{self, Op};
use crate::fp;
use crate::frame::{self, Frame};
use crate::mir::{Arg, Body, Expr, Function, Place, Program, Res, Stmt, Ty};
use std::collections::BTreeMap;

mod double;
mod integer;
mod vector;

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
    frame: Frame,
}

impl Lower<'_> {
    fn local(&self, l: usize) -> Res<Ty> {
        self.func
            .locals
            .get(l)
            .copied()
            .ok_or_else(|| format!("invalid local {l}"))?
            .value()
    }
    fn store(&mut self, l: usize, r: u32) -> Res<()> {
        let ty = self.local(l)?;
        let off = self.frame.homes[l];
        if ty.aggregate() {
            frame::address(self.a, 10, off);
            frame::copy(self.a, 10, r, self.program.layouts.size(ty));
        } else {
            normalize(self.a, r, ty);
            self.a.emit(0xf90003e0 | (off / 8) << 10 | r);
        }
        Ok(())
    }
    fn arg(&mut self, arg: Arg, r: u32) -> Res<Ty> {
        self.arg_from(arg, r, 31)
    }
    fn arg_from(&mut self, arg: Arg, r: u32, base: u32) -> Res<Ty> {
        match arg {
            Arg::Local(l) => {
                let t = self.local(l)?;
                let off = self.frame.homes[l];
                if t.aggregate() {
                    frame::relative(self.a, r, base, off);
                } else {
                    self.a.emit(0xf9400000 | base << 5 | (off / 8) << 10 | r);
                }
                Ok(t)
            }
            Arg::Literal(t, id) => {
                self.a.static_address(id, r);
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
    // Preserve the original frame base in x15 so stack homes remain
    // addressable even with a full 32 KiB frame. x16 may hold a callee.
    // Each aggregate travels as a pointer in this private convention.
    fn arguments(&mut self, args: &[Arg], expected: Option<&[Ty]>) -> Res<(u32, u32)> {
        if args.len() > crate::mir::MAX_ARGS {
            return Err("call exceeds the 256 parameter limit".into());
        }
        // A conservative upper bound permits one pass over arguments.
        let space = (args.len().saturating_sub(8) as u32 * 8).next_multiple_of(16);
        let base = if space == 0 {
            31
        } else {
            self.a.emit(0x910003ef); // mov x15,sp
            self.a.emit(0xd10003ff | space << 10);
            15
        };
        let (mut x, mut v, mut spill) = (0, 0, 0);
        for (i, &arg) in args.iter().enumerate() {
            let r = if x < 8 { x } else { 9 };
            let t = self.arg_from(arg, r, base)?;
            if let Some(types) = expected {
                Self::require(t, types[i])?;
            }
            if t.float() && v < 8 {
                fp::to_fp(self.a, t, v, r);
                v += 1;
            } else if !t.float() && x < 8 {
                x += 1;
            } else {
                self.a.emit(0xf90003e0 | spill << 10 | r);
                spill += 1;
            }
        }
        Ok((base, space))
    }
    fn release_arguments(&mut self, space: u32) {
        if space != 0 {
            self.a.emit(0x910003ff | space << 10);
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
    fn offset(&mut self, off: u32) {
        if off != 0 {
            self.a.imm(12, off.into());
            self.a.emit(0x8b0c014a); // add x10,x10,x12
        }
    }
    // Resolve a place into x10 without disturbing x9.
    fn place(&mut self, p: &Place) -> Res<Ty> {
        match p {
            Place::Deref(t, v) => {
                self.pointer(*v, 10)?;
                t.value()
            }
            Place::Field(variant, index, base) => {
                let parent = self.place(base)?;
                let (off, t) = self.program.layouts.field(parent, *variant, *index)?;
                self.offset(off);
                Ok(t)
            }
            Place::Index(i, base) | Place::Further(i, base) => {
                let parent = self.place(base)?;
                let it = self.arg(*i, 11)?;
                if !matches!(it, Ty(64) | Ty(164)) {
                    return Err("bad place index".into());
                }
                let t = if matches!(p, Place::Index(..)) {
                    let (elem, n) = self.program.layouts.array(parent)?;
                    self.a.imm(12, n.into());
                    self.a.emit(0xeb0c017f); // cmp x11,x12
                    self.a.cond(HS, self.trap);
                    elem
                } else {
                    parent
                };
                self.a.imm(12, self.program.layouts.size(t).into());
                self.a.emit(0x9b0c296a); // madd x10,x11,x12,x10
                Ok(t)
            }
        }
    }
    fn read_at(&mut self, t: Ty) -> Res<()> {
        if t.aggregate() {
            self.a.emit(0xaa0a03e9);
        }
        // mov x9,x10
        else if t != Ty(0) {
            self.a.emit(memory_op(t, true)?);
        }
        Ok(())
    }
    fn write_at(&mut self, t: Ty) -> Res<()> {
        if t.aggregate() {
            frame::copy(self.a, 10, 9, self.program.layouts.size(t));
        } else if t != Ty(0) {
            self.a.emit(memory_op(t, false)?);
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
    // x10 points at an aggregate. MIR wants the zero-based variant number,
    // even when an explicit discriminant or a niche has a different value.
    fn variant(&mut self, t: Ty) -> Res<()> {
        let Some(tag) = self.program.layouts.tag(t)? else {
            self.a.imm(9, 0);
            return Ok(());
        };
        let done = self.a.label();
        if tag.size > 0 {
            self.offset(tag.off);
            self.read_at(tag.ty())?;
            for (i, val) in tag.values.iter().enumerate() {
                if let Some(bits) = val {
                    let next = self.a.label();
                    self.a.imm(11, *bits);
                    self.a.emit(0xeb0b013f); // cmp x9,x11
                    self.a.cond(NE, next);
                    self.a.imm(9, i as u64);
                    self.a.jump(done);
                    self.a.bind(next);
                }
            }
        }
        if let Some(i) = tag.fallback {
            self.a.imm(9, i as u64);
        } else {
            self.a.jump(self.trap);
        }
        self.a.bind(done);
        Ok(())
    }
    fn assign(&mut self, i: usize, e: &Expr) -> Res<()> {
        let dst = self.local(i)?;
        match *e {
            Expr::Select(t, test, left, right) => {
                Self::require(dst, t)?;
                Self::require(self.arg(test, 11)?, Ty(1))?;
                Self::require(self.arg(left, 9)?, t)?;
                Self::require(self.arg(right, 10)?, t)?;
                // For aggregates, select the address before the normal copy.
                self.a.emit(0xf100017f); // cmp x11,#0
                self.a.emit(0x9a8a1129); // csel x9,x9,x10,ne
            }
            Expr::Prefetch(ptr) => {
                Self::require(dst, Ty(0))?;
                self.pointer(ptr, 9)?;
                self.a.emit(0xf9800120); // prfm pldl1keep,[x9]
            }
            Expr::Wait(word, expected, ns) => {
                Self::require(dst, Ty(0))?;
                self.pointer(word, 0)?;
                Self::require(self.arg(expected, 2)?, Ty(32))?;
                if let Some(nanos) = ns {
                    Self::require(self.arg(nanos, 9)?, Ty(64))?;
                    self.a.imm(11, 1_000_000_000);
                    self.a.emit(0x9acb092a); // udiv x10,x9,x11
                    self.a.emit(0x9b0ba549); // msub x9,x10,x11,x9
                    self.a.emit(0xa9bf27ea); // stp x10,x9,[sp,#-16]!
                    self.a.emit(0x910003e3); // mov x3,sp
                } else {
                    self.a.imm(3, 0);
                }
                self.a.imm(1, 128); // FUTEX_WAIT_PRIVATE
                self.a.imm(8, 98);
                self.a.emit(0xd4000001);
                if ns.is_some() {
                    self.a.emit(0x910043ff);
                } // add sp,sp,#16
                // Waiting may return spuriously, including on EAGAIN or EINTR.
            }
            Expr::Wake(word, amount) => {
                Self::require(dst, Ty(0))?;
                self.pointer(word, 0)?;
                let skip = self.a.label();
                if let Some(count) = amount {
                    Self::require(self.arg(count, 2)?, Ty(32))?;
                    self.a.cbz(2, skip);
                    self.a.imm(10, i32::MAX as u64);
                    self.a.emit(0xeb0a005f); // cmp x2,x10
                    self.a.emit(0x9a8a9042); // csel x2,x2,x10,ls
                } else {
                    self.a.imm(2, i32::MAX as u64);
                }
                self.a.imm(1, 129); // FUTEX_WAKE_PRIVATE
                self.a.imm(8, 98);
                self.a.emit(0xd4000001);
                self.a.bind(skip);
            }
            Expr::FunctionPointer(id) => {
                Self::require(dst, Ty(464))?;
                let target = self.labels.get(&id).ok_or("unknown function pointer")?;
                self.a.function_address(*target);
            }
            Expr::Use(x) => {
                let source = self.arg(x, 9)?;
                if source.pointer() && dst.pointer() {
                    if source == Ty(364) && dst == Ty(464) {
                        self.a.cbz(9, self.trap);
                    }
                } else {
                    Self::require(source, dst)?;
                }
            }
            Expr::Size(t, align) => {
                Self::require(dst, Ty(64))?;
                t.value()?;
                let layouts = &self.program.layouts;
                self.a.imm(
                    9,
                    if align {
                        layouts.align(t)
                    } else {
                        layouts.size(t)
                    }
                    .into(),
                );
            }
            Expr::Load(ref p) => {
                let t = self.place(p)?;
                Self::require(t, dst)?;
                self.read_at(t)?;
            }
            Expr::Construct(t, variant, ref fields) => {
                Self::require(t, dst)?;
                if self.program.layouts.fields(t, variant)? != fields.len() {
                    return Err("wrong number of fields".into());
                }
                for (index, &v) in fields.iter().enumerate() {
                    let (off, field) = self.program.layouts.field(t, variant, index)?;
                    Self::require(self.arg(v, 9)?, field)?;
                    frame::address(self.a, 10, self.frame.homes[i] + off);
                    self.write_at(field)?;
                }
                if let Some((off, word, tag)) = self.program.layouts.write_tag(t, variant)? {
                    frame::address(self.a, 10, self.frame.homes[i] + off);
                    self.a.imm(9, tag);
                    self.write_at(word)?;
                }
                return Ok(());
            }
            Expr::VariantAt(ref p) => {
                Self::require(dst, Ty(32))?;
                let t = self.place(p)?;
                self.variant(t)?;
            }
            Expr::VariantOf(arg) => {
                Self::require(dst, Ty(32))?;
                let t = self.arg(arg, 10)?;
                self.variant(t)?;
            }
            Expr::Extract(variant, index, v) => {
                let parent = self.arg(v, 10)?;
                let (off, field) = self.program.layouts.field(parent, variant, index)?;
                Self::require(field, dst)?;
                self.offset(off);
                self.read_at(field)?;
            }
            Expr::Repeat(t, v) => {
                Self::require(dst, t)?;
                let (element, n) = self.program.layouts.array(t)?;
                Self::require(self.arg(v, 9)?, element)?;
                if n > 0 && self.program.layouts.size(element) > 0 {
                    frame::address(self.a, 10, self.frame.homes[i]);
                    self.a.imm(15, n.into());
                    self.a.imm(16, self.program.layouts.size(element).into());
                    let again = self.a.label();
                    self.a.bind(again);
                    self.write_at(element)?;
                    self.a.emit(0x8b10014a); // add x10,x10,x16
                    self.a.emit(0xf10005ef); // subs x15,x15,#1
                    self.a.cond(NE, again);
                }
                return Ok(());
            }
            Expr::Inputs => {
                if !dst.pointer() {
                    return Err("expected pointer to input bounds".into());
                }
                self.a.emit(0xaa1303e9); // mov x9,x19
            }
            Expr::Addr(ptr) => {
                Self::require(dst, Ty(64))?;
                self.pointer(ptr, 9)?;
            }
            Expr::Exposed(n) => {
                // The native, unoptimized runtime represents pointers by address.
                // This does not establish that the address is safe to access.
                Self::require(dst, Ty(364))?;
                Self::require(self.arg(n, 9)?, Ty(64))?;
            }
            Expr::WithAddr(ptr, n) => {
                if !dst.pointer() {
                    return Err("expected destination pointer".into());
                }
                self.pointer(ptr, 10)?;
                Self::require(self.arg(n, 9)?, Ty(64))?;
            }
            Expr::Static(id) => {
                if !dst.pointer() {
                    return Err("expected static pointer".into());
                }
                let item = self
                    .program
                    .statics
                    .get(id)
                    .ok_or("unknown static pointer")?;
                if let crate::data::Initial::Tls(off) = item.initial {
                    self.a.imm(9, off);
                    self.a.emit(0x8b090389); // add x9,x28,x9
                } else {
                    self.a.static_address(id, 9);
                }
            }
            Expr::Spawn(entry, argument, stack) => {
                Self::require(dst, Ty(1))?;
                self.pointer(entry, 0)?;
                self.pointer(argument, 1)?;
                Self::require(self.arg(stack, 2)?, Ty(64))?;
                self.a.imm(3, self.program.tls_size);
                crate::threads::spawn(self.a);
            }
            Expr::Atomic(op, seq, t, p) => {
                self.pointer(p, 10)?;
                match op {
                    Action::Store(value) | Action::Swap(value) | Action::Add(value) => {
                        Self::require(self.arg(value, 11)?, t)?;
                    }
                    Action::Compare(expected, desired) => {
                        Self::require(self.arg(expected, 11)?, t)?;
                        Self::require(self.arg(desired, 12)?, t)?;
                    }
                    Action::Load => {}
                }
                Self::require(
                    dst,
                    if matches!(op, Action::Store(_)) {
                        Ty(0)
                    } else {
                        t
                    },
                )?;
                atomic::emit(self.a, op, seq, t)?;
            }
            Expr::Fence => {
                Self::require(dst, Ty(0))?;
                atomic::fence(self.a);
            }
            Expr::Yield => {
                Self::require(dst, Ty(0))?;
                self.a.emit(0xd503203f); // yield
            }
            Expr::Map(n) => {
                Self::require(dst, Ty(364))?;
                self.a.imm(0, 0);
                Self::require(self.arg(n, 1)?, Ty(64))?;
                self.a.imm(2, 3); // PROT_READ | PROT_WRITE
                self.a.imm(3, 0x22); // MAP_PRIVATE | MAP_ANONYMOUS
                self.a.emit(0x92800004); // mov x4,#-1
                self.a.imm(5, 0);
                self.map_call(222);
            }
            Expr::Remap(p, old, new) => {
                Self::require(dst, Ty(364))?;
                self.pointer(p, 0)?;
                Self::require(self.arg(old, 1)?, Ty(64))?;
                Self::require(self.arg(new, 2)?, Ty(64))?;
                self.a.imm(3, 1); // MREMAP_MAYMOVE
                self.a.imm(4, 0);
                self.map_call(216);
            }
            Expr::Unmap(p, n) => {
                Self::require(dst, Ty(0))?;
                self.pointer(p, 0)?;
                Self::require(self.arg(n, 1)?, Ty(64))?;
                self.a.imm(8, 215);
                self.a.emit(0xd4000001); // svc #0
                self.a.emit(0xf100001f); // cmp x0,#0
                self.a.cond(NE, self.trap);
            }
            Expr::Offset(p, n) => {
                if !dst.pointer() {
                    return Err("expected pointer offset result".into());
                }
                self.pointer(p, 9)?;
                Self::require(self.arg(n, 10)?, Ty(164))?;
                self.a.emit(0x8b0a0129); // add x9,x9,x10
            }
            Expr::Distance(p, q) => {
                Self::require(dst, Ty(164))?;
                self.pointer(p, 9)?;
                self.pointer(q, 10)?;
                self.a.emit(0xcb0a0129); // sub x9,x9,x10
            }
            Expr::Io(call, file, ptr, count) => {
                Self::require(dst, Ty(164))?;
                Self::require(self.arg(file, 0)?, Ty(32))?;
                self.pointer(ptr, 1)?;
                Self::require(self.arg(count, 2)?, Ty(64))?;
                let nr = match call {
                    1 => 64,
                    2 => 63,
                    3 => 66, // writev
                    4 => 65, // readv
                    _ => return Err("unsupported Linux syscall".into()),
                };
                self.a.imm(8, nr);
                self.a.emit(0xd4000001); // svc #0
                self.a.emit(0xaa0003e9); // mov x9, x0
            }
            Expr::Linux(call, ref args) => {
                Self::require(dst, Ty(164))?;
                // Each wire ID has a fixed signature. The kernel ignores the
                // trailing lengths for NUL-terminated strings on this target.
                let (number, params): (u64, &[u16]) = match call {
                    8 => (56, &[32, 364, 32, 32, 64]),            // openat
                    9 => (34, &[32, 364, 32, 64]),                // mkdirat
                    10 => (35, &[32, 364, 32, 64]),               // unlinkat
                    11 => (38, &[32, 364, 32, 364, 64, 64]),      // renameat
                    12 => (52, &[32, 32]),                        // fchmod
                    13 => (24, &[32, 32, 32]),                    // dup3
                    14 => (49, &[364, 64]),                       // chdir
                    15 => (220, &[]),                             // fork
                    16 => (221, &[364, 364, 364]),                // execve
                    17 => (260, &[32, 364, 32, 364]),             // wait4
                    18 => (79, &[32, 364, 364, 32, 64]),          // newfstatat
                    19 => (61, &[32, 364, 32]),                   // getdents64
                    20 => (59, &[364, 32]),                       // pipe2
                    21 => (56, &[32, 364, 32, 32, 64]),           // std_openat
                    22 => (79, &[32, 364, 364, 32, 64]),          // std_newfstatat
                    23 => (80, &[32, 364]),                       // std_fstat
                    24 => (291, &[32, 364, 32, 32, 364, 64]),     // statx
                    25 => (276, &[32, 364, 32, 364, 32, 64, 64]), // renameat2
                    26 => (62, &[32, 64, 32]),                    // lseek
                    27 => (67, &[32, 364, 64, 64]),               // pread64
                    28 => (68, &[32, 364, 64, 64]),               // pwrite64
                    29 => (46, &[32, 64]),                        // ftruncate
                    30 => (82, &[32]),                            // fsync
                    31 => (83, &[32]),                            // fdatasync
                    32 => (80, &[32, 364]),                       // fstat
                    33 => (17, &[364, 64]),                       // getcwd
                    34 => (78, &[32, 364, 364, 32, 64]),          // readlinkat
                    35 => (37, &[32, 364, 32, 364, 32, 64, 64]),  // linkat
                    36 => (36, &[364, 32, 364, 64, 64]),          // symlinkat
                    37 => (53, &[32, 364, 32, 64]),               // fchmodat
                    38 => (32, &[32, 32]),                        // flock
                    39 => (285, &[32, 364, 32, 364, 64, 32]),     // copy_file_range
                    40 => (88, &[32, 364, 364, 32, 64]),          // utimensat
                    41 => (48, &[32, 364, 32, 64]),               // faccessat
                    42 => (50, &[32]),                            // fchdir
                    43 => (55, &[32, 32, 32]),                    // fchown
                    44 => (54, &[32, 364, 32, 32, 32, 64]),       // fchownat
                    45 => (178, &[]),                             // gettid
                    46 => (123, &[32, 32, 364]),                  // sched_getaffinity
                    47 => (113, &[32, 364]),                      // clock_gettime
                    48 => (114, &[32, 364]),                      // clock_getres
                    49 => (101, &[364, 364]),                     // nanosleep
                    50 => (115, &[32, 32, 364, 364]),             // clock_nanosleep
                    51 => (169, &[364, 364]),                     // gettimeofday
                    _ => return Err(format!("unavailable Linux operation {call}")),
                };
                if params.len() != args.len() {
                    return Err(format!("incorrect arity for Linux operation {call}"));
                }
                for (i, (&t, &arg)) in params.iter().zip(args).enumerate() {
                    if t == 364 {
                        self.pointer(arg, i as u32)?;
                    } else {
                        Self::require(self.arg(arg, i as u32)?, Ty(t))?;
                    }
                }
                if call == 15 {
                    // AArch64 has no fork syscall. No shared VM or signal handlers.
                    self.a.imm(0, 17); // SIGCHLD
                    for i in 1..5 {
                        self.a.imm(i, 0);
                    }
                }
                if call == 21 {
                    // Rotate the x86 std flag groups DIRECT/LARGEFILE and
                    // DIRECTORY/NOFOLLOW. Preserve every other flag.
                    self.a.emit(0x530e444a); // ubfx w10, w2, #14, #4
                    self.a.emit(0x531e754b); // lsl w11, w10, #2
                    self.a.emit(0x2a4a096a); // orr w10, w11, w10, lsr #2
                    self.a.emit(0x33120d42); // bfi w2, w10, #14, #4
                }
                self.a.imm(8, number);
                self.a.emit(0xd4000001);
                self.a.emit(0xaa0003e9);
                if call == 15 {
                    crate::threads::after_fork(self.a);
                }
                if call == 22 || call == 23 {
                    // Only indexed std expects the x86-64 layout. Load all
                    // overlapping fields before storing any of them.
                    self.a
                        .emit(if call == 22 { 0xaa0203ea } else { 0xaa0103ea }); // mov x10, x2 or x1
                    self.a.emit(0xb50001a9); // cbnz x9, +52 (leave the buffer alone on error)
                    self.a.emit(0xb940114b); // ldr w11, [x10, #16] mode
                    self.a.emit(0xb940154c); // ldr w12, [x10, #20] nlink
                    self.a.emit(0xb940194d); // ldr w13, [x10, #24] uid
                    self.a.emit(0xb9401d4e); // ldr w14, [x10, #28] gid
                    self.a.emit(0xf940114f); // ldr x15, [x10, #32] rdev
                    self.a.emit(0xf900094c); // str x12, [x10, #16] nlink widened
                    self.a.emit(0xb900194b); // str w11, [x10, #24] mode
                    self.a.emit(0xb9001d4d); // str w13, [x10, #28] uid
                    self.a.emit(0xf900114e); // str x14, [x10, #32] gid and zero padding
                    self.a.emit(0xf900154f); // str x15, [x10, #40] rdev
                    self.a.emit(0xb940394b); // ldr w11, [x10, #56] blksize
                    self.a.emit(0xf9001d4b); // str x11, [x10, #56] blksize widened
                }
            }
            Expr::System(call, arg) => {
                Self::require(dst, Ty(164))?;
                let nr = match (call, arg) {
                    (5, None) => 172, // getpid
                    (6, Some(code)) => {
                        Self::require(self.arg(code, 0)?, Ty(8))?;
                        94 // exit_group
                    }
                    (7, Some(fd)) => {
                        Self::require(self.arg(fd, 0)?, Ty(32))?;
                        57 // close
                    }
                    _ => return Err("unsupported Linux syscall signature".into()),
                };
                self.a.imm(8, nr);
                self.a.emit(0xd4000001);
                self.a.emit(0xaa0003e9);
            }
            Expr::Address(ref p) => {
                if !dst.pointer() {
                    return Err("expected address destination".into());
                }
                self.place(p)?;
                self.a.emit(0xaa0a03e9);
            }
            Expr::Unary(op, t, x) => {
                let result = match op {
                    58 if t.float() => Ty(200 + t.bits() as u16),
                    59 if t.float() => Ty(1),
                    58 | 59 => return Err("expected floating NaN operation".into()),
                    _ => t,
                };
                Self::require(result, dst)?;
                Self::require(self.arg(x, 9)?, t)?;
                if op == 45 {
                    // black_box has no observable effect in this unoptimized backend.
                } else if let Some(sign) = self.program.layouts.int128(t) {
                    return self.unary128(i, op, sign);
                } else if t.float() {
                    fp::unary(self.a, self.trap, t, op)?;
                } else {
                    match op {
                        2 => {
                            self.a.emit(0xeb0903e9); // negs
                            self.a.cond(VS, self.trap);
                            self.check_width(t);
                        }
                        3 => self.a.emit(0xaa2903e9), // mvn
                        13 | 52 if t.signed() => {
                            self.a.emit(0xf100013f); // cmp x9,#0
                            self.a.emit(0xda89a529); // cneg x9,x9,lt
                            if op == 13 {
                                self.a.emit(0xf100013f);
                                self.a.cond(LT, self.trap);
                                self.check_width(t);
                            }
                        }
                        47..=51 => self.bit_unary(t, op)?,
                        _ => return Err(format!("unsupported integer unary {op}")),
                    }
                }
            }
            Expr::Binary(op, mode, t, x, y) => {
                Self::require(self.arg(x, 9)?, t)?;
                let rhs = self.arg(y, 10)?;
                let t = if t.float() {
                    t.common_float(rhs)?
                } else if !matches!(op, 9 | 10 | 22 | 23) {
                    Self::require(rhs, t)?;
                    t
                } else {
                    t
                };
                Self::require(
                    dst,
                    if (11..=16).contains(&op) {
                        Ty(1)
                    } else if op == 25 {
                        Ty(108)
                    } else {
                        t
                    },
                )?;
                if matches!(op, 9 | 10 | 22 | 23) && !rhs.integer() {
                    return Err("expected a scalar shift count".into());
                }
                if let Some(sign) = self.program.layouts.int128(t) {
                    return self.binary128(i, op, mode, sign);
                }
                t.scalar()?;
                self.binary(op, mode, t)?;
            }
            Expr::Wide(op, pair, ref args) => {
                Self::require(pair, dst)?;
                return self.wide(i, op, pair, args);
            }
            Expr::Fused(t, x, y, z) => {
                Self::require(self.arg(x, 9)?, t)?;
                let t = t
                    .common_float(self.arg(y, 10)?)?
                    .common_float(self.arg(z, 11)?)?;
                Self::require(dst, t)?;
                fp::fused(self.a, self.trap, t)?;
            }
            Expr::Cast(kind, src, to, x) => {
                Self::require(self.arg(x, 9)?, src)?;
                Self::require(to, dst)?;
                if kind == 44 {
                    let layouts = &self.program.layouts;
                    if layouts.size(src) != layouts.size(to) {
                        return Err("transmute changes size".into());
                    }
                    if src.aggregate() && !to.aggregate() {
                        self.a.emit(0xaa0903ea); // mov x10,x9
                        self.read_at(to)?;
                    } else if !src.aggregate() && to.aggregate() {
                        frame::address(self.a, 10, self.frame.homes[i]);
                        return self.write_at(src);
                    }
                } else if self.program.layouts.int128(src).is_some()
                    || self.program.layouts.int128(to).is_some()
                {
                    return self.cast128(i, kind, src, to);
                } else if kind == 53 {
                    if src.float() {
                        fp::saturating(self.a, src, to);
                        self.clamp(if to.signed() { Ty(164) } else { Ty(64) }, to)?;
                    } else {
                        self.clamp(src, to)?;
                    }
                } else if kind == 7 {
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
    // The Linux syscall ABI returns -errno. Mapping intrinsics return null
    // on failure, including failed growth where the old mapping stays live.
    fn map_call(&mut self, nr: u64) {
        self.a.imm(8, nr);
        self.a.emit(0xd4000001); // svc #0
        self.a.emit(0xb13ffc1f); // cmn x0,#4095
        self.a.emit(0x9a9f3009); // csel x9,x0,xzr,lo
    }
    fn binary(&mut self, op: u64, mode: u64, t: Ty) -> Res<()> {
        if t.float() {
            return fp::binary(self.a, self.trap, t, op, mode);
        }
        if mode == 2 {
            return self.saturating_integer(op, t);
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
            22 | 23 if t.integer() => {
                if op == 22 {
                    self.a.emit(0xcb0a03ea);
                } // neg x10,x10
                if t.bits() == 64 {
                    self.a.emit(0x9aca2d29); // ror x9,x9,x10
                } else {
                    normalize(self.a, 9, Ty(t.bits() as u16));
                    self.a.imm(11, (t.bits() - 1).into());
                    self.a.emit(0x8a0b014a); // and x10,x10,x11
                    self.a.imm(11, t.bits().into());
                    self.a.emit(0xcb0a016b); // sub x11,x11,x10
                    self.a.emit(0x9acb212b); // lsl x11,x9,x11
                    self.a.emit(0x9aca2529); // lsr x9,x9,x10
                    self.a.emit(0xaa0b0129); // orr x9,x9,x11
                }
            }
            24 => {
                self.a.emit(0x8a0a0129); // and x9,x9,x10
                self.a.emit(0xaa2903e9); // mvn x9,x9
            }
            25 => {
                self.a.emit(0xeb0a013f);
                self.a.emit(if signed { 0x9a9fd7eb } else { 0x9a9f97eb }); // cset x11,gt/hi
                self.a.emit(if signed { 0xda9fa169 } else { 0xda9f2169 }); // csinv x9,x11,xzr,ge/hs
            }
            _ => return Err(format!("unsupported MIR binary operator {op}")),
        }
        Ok(())
    }
    // Storage does not introduce a branch target. Propagate divergence
    // through it so a never-returning call cannot reach its result store.
    fn statements(&mut self, code: &Body) -> Res<bool> {
        for stmt in code {
            match stmt {
                Stmt::Assign(i, e) => self
                    .assign(*i, e)
                    .map_err(|why| format!("local {i}: {why}"))?,
                Stmt::Return(v) => {
                    let ty = self.func.result;
                    if ty == Ty(500) {
                        self.a.jump(self.trap);
                        return Ok(false);
                    }
                    Self::require(self.arg(*v, 0)?, ty)?;
                    if ty.float() {
                        fp::to_fp(self.a, ty, 0, 0);
                    } else if ty.aggregate() {
                        self.a.emit(0xf94003ea); // ldr x10,[sp]
                        frame::copy(self.a, 10, 0, self.program.layouts.size(ty));
                    }
                    self.a.jump(self.leave);
                    return Ok(false);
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
                    return Ok(false);
                }
                Stmt::Vector(i, op) => self.vector(*i, *op)?,
                Stmt::Indirect(dst, pointer, args) => {
                    let result = *self.func.locals.get(*dst).ok_or("indirect result local")?;
                    self.pointer(*pointer, 16)?;
                    let (base, space) = self.arguments(args, None)?;
                    if result.aggregate() {
                        frame::relative(self.a, 8, base, self.frame.homes[*dst]);
                    }
                    self.a.emit(0xd63f0200); // blr x16
                    self.release_arguments(space);
                    if result == Ty(500) {
                        self.a.jump(self.trap);
                        return Ok(false);
                    }
                    if result.aggregate() {
                        continue;
                    }
                    if result.float() {
                        fp::from_fp(self.a, result, 0, 0);
                    }
                    self.store(*dst, 0)?;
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
                    let (base, space) = self.arguments(args, Some(&target.locals))?;
                    if target.result == Ty(500) {
                        // An uninhabited result has no value to materialize.
                        // Prevent fall-through even if the callee ever returns.
                        if self.func.locals.get(*dst) != Some(&target.result) {
                            return Err("invalid destination for diverging call".into());
                        }
                        self.a.call(self.labels[f]);
                        self.a.jump(self.trap);
                        return Ok(false);
                    }
                    Self::require(self.local(*dst)?, target.result)?;
                    if target.result.aggregate() {
                        frame::relative(self.a, 8, base, self.frame.homes[*dst]);
                    }
                    self.a.call(self.labels[f]);
                    self.release_arguments(space);
                    if target.result.aggregate() {
                        continue;
                    }
                    if target.result.float() {
                        fp::from_fp(self.a, target.result, 0, 0);
                    }
                    self.store(*dst, 0)?;
                }
                Stmt::Storage(l, t, b) => {
                    if *t != Ty(500) {
                        t.value()?;
                    }
                    Self::require(self.local(*l)?, Ty(464))?;
                    let before = self.frame.next;
                    let (off, end) = frame::allocate(&self.program.layouts, before, *t);
                    frame::address(self.a, 9, off);
                    self.store(*l, 9)?;
                    self.frame.next = end;
                    let falls_through = self.statements(b)?;
                    self.frame.next = before;
                    if !falls_through {
                        return Ok(false);
                    }
                }
                Stmt::Bulk(i, op, left, right, count) => {
                    self.pointer(*left, 9)?;
                    if *op == Op::Fill {
                        Self::require(self.arg(*right, 10)?, Ty(8))?;
                    } else {
                        self.pointer(*right, 10)?;
                    }
                    Self::require(self.arg(*count, 11)?, Ty(64))?;
                    Self::require(
                        self.local(*i)?,
                        if *op == Op::Compare { Ty(108) } else { Ty(0) },
                    )?;
                    bulk::emit(self.a, *op);
                    self.store(*i, 14)?;
                }
                Stmt::Store(p, v) => {
                    let t = self.place(p)?;
                    Self::require(self.arg(*v, 9)?, t)?;
                    self.write_at(t)?;
                }
                Stmt::Trap => {
                    self.a.jump(self.trap);
                    return Ok(false);
                }
                Stmt::Switch(a, cases, other) => {
                    let t = self.arg(*a, 9)?.scalar()?;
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
        Ok(true)
    }
    fn function(&mut self) -> Res<()> {
        self.a.emit(0xa9bf7bfd); // stp x29,x30,[sp,#-16]!
        self.a.emit(0x910003fd); // mov x29,sp
        if self.program.layouts.wide_align() {
            // x29 still points at the saved pair for the epilogue.
            self.a.emit(0x910003e9); // mov x9,sp
            self.a.emit(0x927be93f); // and sp,x9,#-32
        }
        self.frame.reserve(self.a);
        if self.func.result.aggregate() {
            self.a.emit(0xf90003e8);
        } // str x8,[sp]
        let (mut x, mut v, mut spill) = (0, 0, 0);
        for i in 0..self.func.nargs {
            let t = self.local(i)?;
            if t.float() && v < 8 {
                fp::from_fp(self.a, t, 9, v);
                self.store(i, 9)?;
                v += 1;
            } else if !t.float() && x < 8 {
                self.store(i, x)?;
                x += 1;
            } else {
                // The saved x29/x30 pair lies just below incoming SP.
                self.a.emit(0xf94003a9 | (spill + 2) << 10);
                self.store(i, 9)?;
                spill += 1;
            }
        }
        self.statements(&self.func.body)?;
        // Keep conditional fault edges within the signed 19-bit branch
        // range even when all code in the image spans several MiB.
        self.a.bind(self.trap);
        self.a.emit(TRAP); // falling off the end is not an implicit return
        self.a.bind(self.leave);
        self.a.emit(0x910003bf); // mov sp,x29
        self.a.emit(0xa8c17bfd); // ldp x29,x30,[sp],#16
        self.a.emit(RET);
        Ok(())
    }
}

pub fn compile(p: &Program) -> Res<crate::Object> {
    let mut a = Assembler::default();
    let labels: BTreeMap<_, _> = p.functions.keys().map(|&id| (id, a.label())).collect();
    if p.inputs {
        a.load_inputs();
    }
    if p.tls_size != 0 {
        a.imm(1, p.tls_size);
        crate::threads::initial_tls(&mut a);
    }
    a.start(labels[&p.main]);
    for (id, f) in &p.functions {
        let trap = a.label();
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
            frame: Frame::new(f, &p.layouts).map_err(|e| format!("function {id}: {e}"))?,
        };
        lower
            .function()
            .map_err(|e| format!("function {id}: {e}"))?;
    }
    a.object(&p.statics, &p.layouts, &labels)
}
