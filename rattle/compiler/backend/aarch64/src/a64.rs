// SPDX-License-Identifier: Apache-2.0
//! A64 instructions are little-endian 32-bit words. Branch displacements are
//! signed word indices measured from the branch itself, never from PC + 4.
use crate::{
    data::{Data, Static},
    elf,
    layout::Layouts,
    object::{Object, Target},
};

#[derive(Clone, Copy, Debug)]
pub(crate) struct Label(usize);
#[derive(Default)]
pub(crate) struct Assembler {
    code: Vec<u32>,
    addresses: Vec<(usize, usize, u32)>,
    functions: Vec<(usize, Label)>,
    labels: Vec<Option<usize>>,
    fixups: Vec<(usize, Label, u32)>,
}

impl Assembler {
    pub fn emit(&mut self, instruction: u32) {
        self.code.push(instruction)
    }

    pub fn label(&mut self) -> Label {
        let l = Label(self.labels.len());
        self.labels.push(None);
        l
    }
    pub fn bind(&mut self, label: Label) {
        assert!(self.labels[label.0].replace(self.code.len()).is_none());
    }
    fn relative(&mut self, op: u32, dest: Label, bits: u32) {
        self.fixups.push((self.code.len(), dest, bits));
        self.emit(op);
    }
    pub fn call(&mut self, dest: Label) {
        self.relative(0x94000000, dest, 26);
    }
    pub fn jump(&mut self, dest: Label) {
        self.relative(0x14000000, dest, 26);
    }
    pub fn cond(&mut self, condition: u32, dest: Label) {
        self.relative(0x54000000 | condition, dest, 19);
    }
    pub fn cbz(&mut self, reg: u32, dest: Label) {
        self.relative(0xb4000000 | reg, dest, 19);
    }
    pub fn imm(&mut self, reg: u32, value: u64) {
        for n in 0..4 {
            let val = ((value >> (n * 16)) & 65535) as u32;
            if n != 0 && val == 0 {
                continue;
            }
            let mov = if n == 0 { 0xd2800000 } else { 0xf2800000 };
            self.emit(mov | n << 21 | val << 5 | reg);
        }
    }
    /// Translate Linux's entry stack into the six bounds used by
    /// library/std/src/env.rt. X19 is reserved across all internal calls.
    /// The last NUL is part of the last string. Either list may be empty.
    pub fn load_inputs(&mut self) {
        let pointers = self.label();
        let strings = self.label();
        let no_env = self.label();
        let empty = self.label();
        let scan = self.label();
        let finish = self.label();
        self.emit(0xf94003e9); // ldr x9,[sp] (argc)
        self.emit(0x910023ea); // add x10,sp,#8 (argv)
        self.emit(0x8b090d4b); // add x11,x10,x9,lsl #3
        self.emit(0x9100216b); // add x11,x11,#8 (envp)
        self.emit(0xaa0b03ec); // mov x12,x11
        self.bind(pointers);
        self.emit(0xf840858d); // ldr x13,[x12],#8
        self.cbz(13, strings);
        self.jump(pointers);
        self.bind(strings);
        self.emit(0xf940014e); // ldr x14,[x10] (first argument)
        self.emit(0xf940016f); // ldr x15,[x11] (first environment string)
        self.cbz(15, no_env);
        self.emit(0xf85f018d); // ldur x13,[x12,#-16] (last environment string)
        self.jump(scan);
        self.bind(no_env);
        self.cbz(14, empty);
        self.emit(0xf85f016d); // ldur x13,[x11,#-16] (last argument)
        self.bind(scan);
        self.emit(0x384015a9); // ldrb w9,[x13],#1
        self.cbz(9, finish);
        self.jump(scan);
        self.bind(empty);
        self.emit(0xaa0a03ed); // mov x13,x10
        self.bind(finish);
        self.emit(0xf10001ff); // cmp x15,#0
        self.emit(0x9a8f01af); // csel x15,x13,x15,eq
        self.emit(0xf10001df); // cmp x14,#0
        self.emit(0x9a8e01ee); // csel x14,x15,x14,eq
        self.emit(0xd100c3ff); // sub sp,sp,#48
        self.emit(0x910003f3); // mov x19,sp
        self.emit(0xa9003fee); // stp x14,x15,[sp]
        self.emit(0xa9012bed); // stp x13,x10,[sp,#16]
        self.emit(0xa90233eb); // stp x11,x12,[sp,#32]
    }

    pub fn start(&mut self, main: Label) {
        self.imm(27, 0); // lazily allocated shared thread exit stack
        self.call(main);
        self.imm(8, 94); // Returning from main ends the entire thread group.
        self.emit(0xd4000001); // svc #0
        self.emit(0xd4200000); // brk if exit unexpectedly returns
    }

    pub fn function_address(&mut self, target: Label) {
        self.functions.push((self.code.len(), target));
        self.emit(0x90000009); // adrp x9, target
        self.emit(0x91000129); // add x9,x9,:lo12:target
    }
    pub fn static_address(&mut self, i: usize, rd: u32) {
        self.addresses.push((self.code.len(), i, rd));
        self.emit(0);
        self.emit(0);
    }
    #[cfg(test)]
    pub fn finish(self) -> Result<Vec<u8>, String> {
        Ok(self
            .object(&[], &Layouts::default(), &Default::default())?
            .link()?
            .image())
    }
    pub fn object(
        mut self,
        items: &[Static],
        layouts: &Layouts,
        functions: &std::collections::BTreeMap<u64, Label>,
    ) -> Result<Object, String> {
        let base = elf::data_base(self.code.len());
        // Function labels are final. Both ELF writers use the same
        // fixed text base, so data can embed these addresses directly.
        let data = Data::place(items, layouts, base, &|id| {
            let label = functions.get(&id).ok_or("unknown static function")?;
            let word = self.labels[label.0].ok_or("unresolved static function")?;
            Ok(elf::BASE + (elf::START + 4 * word) as u64)
        })?;
        // Both ELF writers place code at START from a 64 KiB-aligned
        // image base. ADRP always uses 4 KiB units, even on 16 KiB Linux.
        for (pc, label) in self.functions {
            let word = self.labels[label.0].ok_or("unresolved function pointer")?;
            let here = (elf::START + 4 * pc) as i64;
            let target = (elf::START + 4 * word) as i64;
            let delta = (target >> 12) - (here >> 12);
            if !(-(1 << 20)..(1 << 20)).contains(&delta) {
                return Err("function address out of ADRP range".into());
            }
            let imm = delta as u32 & 0x1f_ffff;
            self.code[pc] |= ((imm & 3) << 29) | ((imm >> 2) << 5);
            self.code[pc + 1] |= ((target as u32) & 0xfff) << 10;
        }
        let mut relocations = Vec::with_capacity(self.addresses.len() + self.fixups.len());
        for (pc, i, register) in self.addresses {
            let addr = *data.addresses.get(i).ok_or("unresolved static address")?;
            relocations.push((
                pc,
                Target::Address {
                    offset: addr - base,
                    register,
                },
            ));
        }
        for (pc, dest, bits) in self.fixups {
            let word = self.labels[dest.0].ok_or("unresolved A64 branch")?;
            relocations.push((pc, Target::Branch { word, bits }));
        }
        Ok(Object {
            sections: crate::Sections {
                code: self.code,
                data: data.sections,
            },
            relocations,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn unresolved_jump_is_not_executable() {
        let mut a = Assembler::default();
        let end = a.label();
        a.jump(end);
        assert!(a.finish().is_err());
    }
    #[test]
    fn signed_fixups_and_wide_constant() {
        let mut a = Assembler::default();
        let top = a.label();
        let exit = a.label();
        a.bind(top);
        a.cbz(1, exit);
        a.jump(top);
        a.bind(exit);
        a.imm(9, 0x1234_0000_0000_00ff);
        let b = a.finish().unwrap();
        let words: Vec<_> = b[elf::START..elf::START + 16]
            .chunks_exact(4)
            .map(|w| u32::from_le_bytes(w.try_into().unwrap()))
            .collect();
        assert_eq!(words, [0xb4000041, 0x17ffffff, 0xd2801fe9, 0xf2e24689]);
    }
}
