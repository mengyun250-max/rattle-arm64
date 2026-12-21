# SPDX-License-Identifier: Apache-2.0
"""Locate deliberate mutations for negative tests only. Never run these images."""
import struct


def mutations(elf, main, crates):
    def read(offset):
        if not 0 <= offset <= len(elf) - 4:
            raise ValueError("expected the baseline main profile for mutation tests")
        return struct.unpack_from("<I", elf, offset)[0]

    # _start calls main immediately after the relocation loop.
    boot, = struct.unpack_from("<Q", elf, 24)
    pc = boot + 0xd8
    word = read(pc)
    if word >> 26 != 37:
        raise ValueError("missing main call for negative tests")
    start = pc + 4 * ((word & 0x1ffffff) - (word & 0x2000000))
    outer = next((p for p in range(start, start + 128, 4) if read(p) >> 26 == 37), None)
    if outer is None:
        raise ValueError("missing BL in main for negative tests")
    # The baseline compares either an immediate or a register after
    # materializing the whole u64 literal. CSET follows the CMP.
    cset = next((p for p in range(outer + 16, outer + 33, 4)
                 if read(p) & 0xffff0fe0 == 0x1a9f07e0), None)
    if cset is None or read(cset + 28) != 0xd503201f:
        raise ValueError("unexpected main comparison for negative tests")
    if read(boot + 0x150) != 0xaa1f03e2 or read(boot + 0x4c) != 0xf2e00005:
        raise ValueError("unexpected preamble for initial-state tests")
    # All three instructions are indistinguishable from the originals
    # on Script.begin. Each introduces a dependency on an unknown input.
    changes = [
        ("initial_x19", boot + 0x150, 0xaa1f03e2 ^ 0xaa1303e2, "requests"),
        ("initial_stack", boot + 0x150, 0xaa1f03e2 ^ 0xf94003e2, "requests"),
        ("initial_z", boot + 0x4c, 0xf2e00005 ^ 0x54000880, "requests"),
        ("startup_svc", boot + 0x15c, 1 << 5, "startup"),
        ("bl_to_b", outer, 1 << 31, "route"),
        ("test", cset - 4, 1 << 5, "comparison"),
        ("true_result", cset + 32, 1 << 5, "taken"),
        ("false_result", cset + 44, 1 << 5, "other"),
        ("read_x18", cset + 28, read(cset + 28) ^ 0xaa1203ff, "taken"),
        ("exit_svc", boot + 0xe4, 1 << 5, "taken", "other"),
    ]
    for label, pc, mask, *expected in changes:
        changed = bytearray(elf)
        struct.pack_into("<I", changed, pc, read(pc) ^ mask)
        yield label, changed, crates, expected

    body, = [b for fs, _ in crates for key, b in fs if key == main]
    if len(body) < 14 or body[-14:-11] != b"\x01\x06\x00":
        raise ValueError("cannot identify the last u8 literal in main")
    edited = bytearray(body)
    edited[-11] ^= 1
    units = [([(key, edited if key == main else b) for key, b in fs], ds) for fs, ds in crates]
    yield "mir_false_result", elf, units, ["other"]
