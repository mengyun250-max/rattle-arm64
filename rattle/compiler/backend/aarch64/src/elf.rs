// SPDX-License-Identifier: Apache-2.0
//! Standalone little-endian Linux ELF64. No dynamic interpreter or relocations.
//! One RX load segment, a non-executable stack, and section names for objdump.

const BASE: u64 = 0x0040_0000;
pub const START: usize = 0x100;
const STRINGS: &[u8] = b"\0.text\0.rodata\0.shstrtab\0";
const SHDR: usize = 64;
const PHDR: usize = 56;

fn half(out: &mut [u8], at: usize, x: u16) {
    out[at..at + 2].copy_from_slice(&x.to_le_bytes());
}
fn word(out: &mut [u8], at: usize, x: u32) {
    out[at..at + 4].copy_from_slice(&x.to_le_bytes());
}
fn quad(out: &mut [u8], at: usize, x: u64) {
    out[at..at + 8].copy_from_slice(&x.to_le_bytes());
}

pub fn image(text: &[u32], rodata: &[u8]) -> Vec<u8> {
    let data = START + text.len() * 4;
    let loaded = data + rodata.len();
    let shoff = (loaded + STRINGS.len()).next_multiple_of(8);
    let mut out = vec![0; shoff + 4 * SHDR];
    out[..7].copy_from_slice(b"\x7fELF\x02\x01\x01");
    half(&mut out, 16, 2); // ET_EXEC
    half(&mut out, 18, 183); // EM_AARCH64
    word(&mut out, 20, 1);
    quad(&mut out, 24, BASE + START as u64);
    quad(&mut out, 32, 64);
    quad(&mut out, 40, shoff as u64);
    for (i, field) in [64, PHDR as u16, 2, SHDR as u16, 4, 3].iter().enumerate() {
        half(&mut out, 52 + i * 2, *field);
    }
    word(&mut out, 64, 1); // PT_LOAD
    word(&mut out, 68, 5); // PF_R | PF_X
    for (i, x) in [0, BASE, BASE, loaded as u64, loaded as u64, 65536]
        .iter()
        .enumerate()
    {
        quad(&mut out, 72 + 8 * i, *x);
    }
    word(&mut out, 64 + PHDR, 0x6474_e551); // PT_GNU_STACK
    word(&mut out, 68 + PHDR, 6); // PF_R | PF_W
    quad(&mut out, 112 + PHDR, 16);
    for (i, inst) in text.iter().enumerate() {
        word(&mut out, START + 4 * i, *inst);
    }
    out[data..loaded].copy_from_slice(rodata);
    out[loaded..loaded + STRINGS.len()].copy_from_slice(STRINGS);
    for (i, (name, ty, flags, offset, len, align)) in [
        (1, 1, 6, START, text.len() * 4, 4),
        (7, 1, 2, data, rodata.len(), 1),
        (15, 3, 0, loaded, STRINGS.len(), 1),
    ]
    .into_iter()
    .enumerate()
    {
        let a = shoff + (i + 1) * SHDR;
        word(&mut out, a, name);
        word(&mut out, a + 4, ty);
        quad(&mut out, a + 8, flags);
        if flags != 0 {
            quad(&mut out, a + 16, BASE + offset as u64);
        }
        quad(&mut out, a + 24, offset as u64);
        quad(&mut out, a + 32, len as u64);
        quad(&mut out, a + 48, align);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn load_segment_and_stack_do_not_allow_rwx() {
        let bytes = image(&[0xd65f_03c0], b"payload");
        assert_eq!(&bytes[..7], b"\x7fELF\x02\x01\x01");
        assert_eq!(bytes[18], 183);
        assert_eq!(bytes[68], 5);
        assert_eq!(bytes[68 + PHDR], 6);
        assert_eq!(&bytes[START..START + 4], &0xd65f_03c0u32.to_le_bytes());
        assert_eq!(&bytes[START + 4..START + 11], b"payload");
    }
}
