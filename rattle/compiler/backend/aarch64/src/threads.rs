// SPDX-License-Identifier: Apache-2.0
//! Linux thread fragments shared with bootstrap/seed.rt. See runtime/threads.S
//! for the assembly and tools/thread-code.py for regenerating these words.
use crate::a64::Assembler;

// BEGIN generated from runtime/threads.S
pub fn after_fork(a: &mut Assembler) {
    a.emit(0xb5000069);
    a.emit(0xb400005b);
    a.emit(0xb900037f);
}

pub fn initial_tls(a: &mut Assembler) {
    a.emit(0xd2800000);
    a.emit(0xd2800062);
    a.emit(0xd2800443);
    a.emit(0x92800004);
    a.emit(0xd2800005);
    a.emit(0xd2801bc8);
    a.emit(0xd4000001);
    a.emit(0xb6f800a0);
    a.emit(0xd2800fe0);
    a.emit(0xd2800bc8);
    a.emit(0xd4000001);
    a.emit(0xd4200000);
    a.emit(0xaa0003fc);
}

pub fn spawn(a: &mut Assembler) {
    a.emit(0xaa0003e9);
    a.emit(0xaa0103ea);
    a.emit(0xd36ffc4b);
    a.emit(0xb500064b);
    a.emit(0xb5000042);
    a.emit(0xd2a01002);
    a.emit(0x9140c04d);
    a.emit(0xd10005ad);
    a.emit(0x9270bdad);
    a.emit(0x8b0301ae);
    a.emit(0xb500017b);
    a.emit(0xd2800000);
    a.emit(0xd2a00021);
    a.emit(0xd2800062);
    a.emit(0xd2800443);
    a.emit(0x92800004);
    a.emit(0xd2800005);
    a.emit(0xd2801bc8);
    a.emit(0xd4000001);
    a.emit(0xb7f80440);
    a.emit(0xaa0003fb);
    a.emit(0xd2800000);
    a.emit(0xaa0e03e1);
    a.emit(0xd2800002);
    a.emit(0xd2800443);
    a.emit(0x92800004);
    a.emit(0xd2800005);
    a.emit(0xd2801bc8);
    a.emit(0xd4000001);
    a.emit(0xb7f80300);
    a.emit(0xaa0003ef);
    a.emit(0x914041e0);
    a.emit(0xd14041c1);
    a.emit(0xd2800062);
    a.emit(0xd2801c48);
    a.emit(0xd4000001);
    a.emit(0xb50001a0);
    a.emit(0xd281e000);
    a.emit(0xf2a004a0);
    a.emit(0x8b0d01e1);
    a.emit(0xd2800002);
    a.emit(0xd2800003);
    a.emit(0xaa1b03e4);
    a.emit(0xd2801b88);
    a.emit(0xd4000001);
    a.emit(0xb4000140);
    a.emit(0xb7f80060);
    a.emit(0xd2800029);
    a.emit(0x1400001d);
    a.emit(0xaa0f03e0);
    a.emit(0xaa0e03e1);
    a.emit(0xd2801ae8);
    a.emit(0xd4000001);
    a.emit(0xd2800009);
    a.emit(0x14000017);
    a.emit(0x910003fc);
    a.emit(0xd280001d);
    a.emit(0xa9bf3bef);
    a.emit(0xaa0a03e0);
    a.emit(0xd63f0120);
    a.emit(0x885fff6b);
    a.emit(0x3500018b);
    a.emit(0x5280002b);
    a.emit(0x880c7f6b);
    a.emit(0x35ffff8c);
    a.emit(0xa8c107e0);
    a.emit(0x9140437f);
    a.emit(0xd2801ae8);
    a.emit(0xd4000001);
    a.emit(0xd2800000);
    a.emit(0xd2800ba8);
    a.emit(0xd4000001);
    a.emit(0xd4200000);
    a.emit(0xd5033f5f);
    a.emit(0xd2800f88);
    a.emit(0xd4000001);
    a.emit(0x17fffff0);
}
// END generated from runtime/threads.S
