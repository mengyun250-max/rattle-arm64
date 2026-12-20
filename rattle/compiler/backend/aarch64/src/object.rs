// SPDX-License-Identifier: Apache-2.0
//! Native relocations after label and static placement. Both the in-process
//! linker and the standalone Rattle linker consume the same object.
use crate::{Sections, elf, mir::Res};
use std::io::{self, BufWriter, Write};

pub(crate) enum Target {
    Branch { word: usize, bits: u32 },
    Address { offset: u64, register: u32 },
}

pub struct Object {
    pub(crate) sections: Sections,
    pub(crate) relocations: Vec<(usize, Target)>,
}

impl Object {
    pub fn link(mut self) -> Res<Sections> {
        let code = &mut self.sections.code;
        let base = elf::data_base(code.len());
        for (pc, target) in self.relocations {
            match target {
                Target::Branch { word, bits } => {
                    let offset = word as i64 - pc as i64;
                    let limit = 1i64 << (bits - 1);
                    if !(-limit..limit).contains(&offset) {
                        return Err(format!(
                            "A64 branch at word {pc} exceeds its signed {bits}-bit range"
                        ));
                    }
                    let shift = if bits == 26 { 0 } else { 5 };
                    code[pc] |= ((offset as u32) & ((1 << bits) - 1)) << shift;
                }
                Target::Address { offset, register } => {
                    let addr =
                        u32::try_from(base + offset).map_err(|_| "static beyond low 4 GiB")?;
                    code[pc] = 0xd2800000 | (addr & 65535) << 5 | register;
                    code[pc + 1] = 0xf2a00000 | (addr >> 16) << 5 | register;
                }
            }
        }
        Ok(self.sections)
    }

    /// Version 2 transmits unpatched code. Each record precedes the span
    /// ending at its fixup, so the target needs no whole-image buffer.
    pub fn send(mut self, writer: impl Write) -> io::Result<()> {
        let mut out = BufWriter::new(writer);
        out.write_all(b"RA64ELF\x02")?;
        let Sections { code, data } = self.sections;
        for n in [
            code.len() * 4,
            data[0].len(),
            data[1].len(),
            self.relocations.len(),
        ] {
            out.write_all(&(n as u64).to_le_bytes())?;
        }
        self.relocations.sort_unstable_by_key(|&(pc, _)| pc);
        let mut next = 0;
        for (pc, target) in self.relocations {
            let (kind, value, reg, words) = match target {
                Target::Address { offset, register } => (0, offset, u64::from(register), 2),
                Target::Branch { word, bits } => (u64::from(bits), word as u64, 0, 1),
            };
            for value in [pc as u64, kind, value, reg] {
                out.write_all(&value.to_le_bytes())?;
            }
            for instruction in &code[next..pc + words] {
                out.write_all(&instruction.to_le_bytes())?;
            }
            next = pc + words;
        }
        for instruction in &code[next..] {
            out.write_all(&instruction.to_le_bytes())?;
        }
        for segment in data {
            out.write_all(&segment)?;
        }
        out.flush()
    }
}
