// SPDX-License-Identifier: Apache-2.0
//! Machine code and executable image generation for the experimental port.
mod a64;
mod bulk;
mod data;
mod elf;
mod fp;
mod frame;
mod layout;
mod lower;
mod mir;

/// Translate an encoded, trusted reference MIR program into a static ELF image.
/// This doesn't check proofs or establish memory safety.
pub fn compile_words(input: &[u64]) -> Result<Vec<u8>, String> {
    lower::compile(&mir::decode(input)?)
}
