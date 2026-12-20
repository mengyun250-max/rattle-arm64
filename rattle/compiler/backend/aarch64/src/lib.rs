// SPDX-License-Identifier: Apache-2.0
mod a64;
mod elf;

/// Make the initial image testable without an AnTT toolchain on the host.
pub fn test_program(value: u8) -> Result<Vec<u8>, String> {
    let mut a = a64::Assembler::default();
    let main = a.label();
    a.start(main);
    a.bind(main);
    a.imm(0, value as u64);
    a.emit(0xd65f03c0); // ret
    a.finish()
}
