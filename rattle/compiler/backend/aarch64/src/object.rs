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

// Arithmetic model: proofs/src/Lib.antt (field, insert, branch_target).
// pc and word are instruction indices. Use widened arithmetic for both
// the inclusive backward and exclusive forward limits.
fn branch(template: u32, bits: u32, pc: usize, word: usize) -> Res<u32> {
    let (h, radix): (u128, u128) = match bits {
        26 if matches!(template, 0x14000000 | 0x94000000) => (1 << 25, 1),
        19 if template & !15 == 0x54000000 || template & !31 == 0xb4000000 => (1 << 18, 32),
        _ => {
            return Err(format!(
                "unsupported branch template {template:#010x}/{bits}"
            ));
        }
    };
    let pc = pc as u128;
    let target = word as u128;
    if target + h < pc || target >= pc + h {
        return Err(format!(
            "A64 branch at word {pc} exceeds its signed {bits}-bit range"
        ));
    }
    let span = h + h;
    let field = (target + span - pc) % span;
    u32::try_from(u128::from(template) + field * radix)
        .map_err(|_| "A64 branch does not fit one instruction word".into())
}

impl Object {
    pub fn link(mut self) -> Res<Sections> {
        let code = &mut self.sections.code;
        let base = elf::data_base(code.len());
        for (pc, target) in self.relocations {
            match target {
                Target::Branch { word, bits } => {
                    if word >= code.len() {
                        return Err("branch target outside text".into());
                    }
                    code[pc] = branch(code[pc], bits, pc, word)?;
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

#[cfg(test)]
mod tests {
    use super::branch;

    #[test]
    fn branch_boundaries_and_preserved_bits() {
        for (bits, shift, op) in [
            (26u32, 0, 0x14000000),
            (26, 0, 0x94000000),
            (19, 5, 0x5400000e),
            (19, 5, 0xb400001f),
        ] {
            let h = 1usize << (bits - 1);
            let mask = ((1u32 << bits) - 1) << shift;
            for pc in [2 * h, usize::MAX - h] {
                for target in [pc - h - 1, pc - h, pc - 1, pc, pc + 1, pc + h - 1, pc + h] {
                    let result = branch(op, bits, pc, target);
                    if target == pc - h - 1 || target == pc + h {
                        assert!(result.is_err());
                        continue;
                    }
                    let word = result.unwrap();
                    assert_eq!(word & !mask, op);
                    // Recover the signed immediate independently, using
                    // the high bit of a signed 32-bit lane.
                    let shift_left = 32 - bits;
                    let value = ((word >> shift << shift_left) as i32) >> shift_left;
                    assert_eq!(pc as i128 + i128::from(value), target as i128);
                }
            }
        }
    }

    #[test]
    fn reject_reserved_bit_and_dirty_immediates() {
        for (bits, op) in [
            (19, 0x54000010),
            (19, 0xb4000021),
            (26, 0x14000001),
            (19, 0x14000000),
            (0, 0x94000000),
        ] {
            assert!(branch(op, bits, 0, 0).is_err());
        }
    }
}
