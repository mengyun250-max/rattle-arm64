// SPDX-License-Identifier: Apache-2.0
//! A64 instructions are little-endian 32-bit words. Branch displacements are
//! signed word indices measured from the branch itself, never from PC + 4.
use crate::elf;

#[derive(Clone, Copy, Debug)]
pub(crate) struct Label(usize);
#[derive(Default)]
pub(crate) struct Assembler {
    code: Vec<u32>,
    labels: Vec<Option<usize>>,
    fixups: Vec<(usize, Label, u32, u32)>,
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
    fn relative(&mut self, op: u32, dest: Label, bits: u32, shift: u32) {
        self.fixups.push((self.code.len(), dest, bits, shift));
        self.emit(op);
    }
    pub fn call(&mut self, dest: Label) {
        self.relative(0x94000000, dest, 26, 0);
    }
    pub fn jump(&mut self, dest: Label) {
        self.relative(0x14000000, dest, 26, 0);
    }
    pub fn cond(&mut self, condition: u32, dest: Label) {
        self.relative(0x54000000 | condition, dest, 19, 5);
    }
    pub fn cbz(&mut self, reg: u32, dest: Label) {
        self.relative(0xb4000000 | reg, dest, 19, 5);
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
    pub fn start(&mut self, main: Label) {
        self.call(main);
        self.imm(8, 93); // Linux AArch64 exit(x0)
        self.emit(0xd4000001); // svc #0
        self.emit(0xd4200000); // brk if exit unexpectedly returns
    }

    pub fn finish(mut self) -> Result<Vec<u8>, String> {
        for (pc, dest, bits, shift) in self.fixups {
            let to = self.labels[dest.0].ok_or("unresolved A64 branch")?;
            let offset = to as i64 - pc as i64;
            let limit = 1i64 << (bits - 1);
            if !(-limit..limit).contains(&offset) {
                return Err(format!(
                    "A64 branch at word {pc} exceeds its signed {bits}-bit range"
                ));
            }
            self.code[pc] |= ((offset as u32) & ((1 << bits) - 1)) << shift;
        }
        Ok(elf::image(&self.code, &[]))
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
