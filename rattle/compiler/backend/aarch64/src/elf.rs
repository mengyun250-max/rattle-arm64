// SPDX-License-Identifier: Apache-2.0
//! Standalone little-endian Linux ELF64. No dynamic interpreter or relocations.
//! Separate RX, R and RW load segments, a non-executable stack and section names.

pub const BASE: u64 = 0x0040_0000;
pub const START: usize = 0x140;
pub const PAGE: u64 = 65536;

pub fn data_base(code_len: usize) -> u64 {
    BASE + ((START + code_len * 4) as u64).next_multiple_of(PAGE)
}
const STRINGS: &[u8] = b"\0.text\0.rodata\0.data\0.shstrtab\0";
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

fn load(out: &mut [u8], index: usize, flags: u32, offset: usize, size: usize) {
    let at = 64 + index * PHDR;
    word(out, at, 1); // PT_LOAD
    word(out, at + 4, flags);
    let addr = BASE + offset as u64;
    for (i, x) in [offset as u64, addr, addr, size as u64, size as u64, PAGE]
        .iter()
        .enumerate()
    {
        quad(out, at + 8 + i * 8, *x);
    }
}

pub fn image(text: &[u32], rodata: &[u8], data: &[u8]) -> Vec<u8> {
    let code_end = START + text.len() * 4;
    let ro_off = (data_base(text.len()) - BASE) as usize;
    let rw_off = (ro_off + rodata.len()).next_multiple_of(PAGE as usize);
    let segments = 2 + usize::from(!rodata.is_empty()) + usize::from(!data.is_empty());
    let loaded = if !data.is_empty() {
        rw_off + data.len()
    } else if !rodata.is_empty() {
        ro_off + rodata.len()
    } else {
        code_end
    };
    let shoff = (loaded + STRINGS.len()).next_multiple_of(8);
    let mut out = vec![0; shoff + 5 * SHDR];
    out[..7].copy_from_slice(b"\x7fELF\x02\x01\x01");
    half(&mut out, 16, 2); // ET_EXEC
    half(&mut out, 18, 183); // EM_AARCH64
    word(&mut out, 20, 1);
    quad(&mut out, 24, BASE + START as u64);
    quad(&mut out, 32, 64);
    quad(&mut out, 40, shoff as u64);
    for (i, field) in [64, PHDR as u16, segments as u16, SHDR as u16, 5, 4]
        .iter()
        .enumerate()
    {
        half(&mut out, 52 + i * 2, *field);
    }
    load(&mut out, 0, 5, 0, code_end);
    let mut seg = 1;
    if !rodata.is_empty() {
        load(&mut out, seg, 4, ro_off, rodata.len());
        out[ro_off..ro_off + rodata.len()].copy_from_slice(rodata);
        seg += 1;
    }
    if !data.is_empty() {
        load(&mut out, seg, 6, rw_off, data.len());
        out[rw_off..rw_off + data.len()].copy_from_slice(data);
        seg += 1;
    }
    word(&mut out, 64 + seg * PHDR, 0x6474_e551);
    word(&mut out, 68 + seg * PHDR, 6);
    quad(&mut out, 112 + seg * PHDR, 16);
    for (i, inst) in text.iter().enumerate() {
        word(&mut out, START + 4 * i, *inst);
    }
    out[loaded..loaded + STRINGS.len()].copy_from_slice(STRINGS);
    for (i, (name, ty, flags, offset, len, align)) in [
        (1, 1, 6, START, text.len() * 4, 4),
        (
            7,
            1,
            2,
            if rodata.is_empty() { 0 } else { ro_off },
            rodata.len(),
            16,
        ),
        (
            15,
            1,
            3,
            if data.is_empty() { 0 } else { rw_off },
            data.len(),
            16,
        ),
        (21, 3, 0, loaded, STRINGS.len(), 1),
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
        let bytes = image(&[0xd65f_03c0], b"payload", b"mutable");
        assert_eq!(&bytes[..7], b"\x7fELF\x02\x01\x01");
        assert_eq!(bytes[18], 183);
        assert_eq!(bytes[68], 5);
        assert_eq!(bytes[68 + PHDR], 4);
        assert_eq!(bytes[68 + 2 * PHDR], 6);
        assert_eq!(bytes[68 + 3 * PHDR], 6);
        assert_eq!(&bytes[START..START + 4], &0xd65f_03c0u32.to_le_bytes());
        assert_eq!(&bytes[65536..65543], b"payload");
        assert_eq!(&bytes[131072..131079], b"mutable");
    }
}
