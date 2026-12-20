// SPDX-License-Identifier: Apache-2.0
//! Machine code and executable image generation for the experimental port.
mod a64;
mod atomic;
mod bulk;
mod data;
mod elf;
mod fp;
mod frame;
mod layout;
mod lower;
mod mir;
mod object;
mod threads;
pub use object::Object;

/// Translate an encoded, trusted reference MIR program into a static ELF image.
/// This doesn't check proofs or establish memory safety.
pub fn compile_words(input: &[u64]) -> Result<Vec<u8>, String> {
    Ok(compile_sections(input)?.image())
}

/// Relocated segments before ELF headers and inter-segment padding.
pub struct Sections {
    code: Vec<u32>,
    data: [Vec<u8>; 2],
}

pub fn compile_sections(input: &[u64]) -> Result<Sections, String> {
    compile_object(input)?.link()
}

/// Instruction templates, data sections and unapplied code relocations.
pub fn compile_object(input: &[u64]) -> Result<Object, String> {
    lower::compile(&mir::decode(input)?)
}

impl Sections {
    pub fn image(&self) -> Vec<u8> {
        elf::image(&self.code, &self.data[0], &self.data[1])
    }
    /// Stream format consumed by bootstrap/elf.rt. All counts are bytes.
    pub fn send(&self, writer: impl std::io::Write) -> std::io::Result<()> {
        use std::io::{BufWriter, Write};
        let mut out = BufWriter::new(writer);
        out.write_all(b"RA64ELF\x01")?;
        for n in [self.code.len() * 4, self.data[0].len(), self.data[1].len()] {
            out.write_all(&(n as u64).to_le_bytes())?;
        }
        for word in &self.code {
            out.write_all(&word.to_le_bytes())?;
        }
        for segment in &self.data {
            out.write_all(segment)?;
        }
        out.flush()
    }
}
