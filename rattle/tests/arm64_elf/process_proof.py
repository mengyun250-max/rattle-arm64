# SPDX-License-Identifier: Apache-2.0
"""Locate deliberate mutations for negative tests only. Never run these images."""
import struct


def mutations(elf, main, crates, *, chain=False):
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

    if chain:
        yield from chain_mutations(elf, crates, outer, read)


def chain_mutations(elf, crates, outer, read):
    """Discover internal calls in the accepted baseline, for negative tests only."""
    def target(site):
        word = read(site)
        return site + 4 * ((word & 0x1ffffff) - (word & 0x2000000))

    def replace(pc, word):
        result = bytearray(elf)
        struct.pack_into("<I", result, pc, word)
        return result

    required = ["route", "open_route", "certified"]
    site = outer
    links = []
    for level in range(1, 1 + sum(len(fs) for fs, _ in crates)):
        entry = target(site)
        if read(entry) != 0xa9bf7bfd:
            raise ValueError("missing call frame in an accepted chain")
        end = min(entry + 128, len(elf) - 3)
        transfer = next((pc for pc in range(entry, end, 4)
                         if read(pc) >> 26 == 37 or read(pc) == 0xd65f03c0), None)
        if transfer is None or read(transfer) == 0xd65f03c0:
            break
        site = transfer
        links.append(site)
        yield f"inner_{level}_bl_to_b", replace(site, read(site) ^ 1 << 31), crates, required

    if not links:
        return
    # Target the deepest frame. Change its stack allocation, then
    # redirect the call to its own caller while keeping the BL opcode.
    child = target(links[-1])
    yield "child_frame", replace(child + 8, read(child + 8) ^ 1 << 14), crates, required
    parent = target(links[-2] if len(links) > 1 else outer)
    back = 0x94000000 | (((parent - links[-1]) // 4) & 0x3ffffff)
    yield "back_edge", replace(links[-1], back), crates, required

    # The ticket fixture has exactly two forwarding links. Change
    # both representations to subtract from price, not from budget.
    # For (5, 9) the subtraction would still fit: the *uniform*
    # argument bound is what the checker must refuse to assume.
    suffix = bytes.fromhex("020201000603000100030d0002")
    if len(links) != 2 or read(links[0] + 8) != 0xf85e03a6:
        return
    matches = [(key, body) for fs, _ in crates for key, body in fs if body.endswith(suffix)]
    if len(matches) != 1:
        return
    key, body = matches[0]
    edited = bytearray(body)
    edited[-6] = 0
    if edited == body:
        raise ValueError("missing operand of ticket subtraction")
    units = [([(k, edited if k == key else b) for k, b in fs], ds) for fs, ds in crates]
    yield "wrong_bound", replace(links[0] + 8, 0xf85e83a6), units, required

    # A call cycle with syntactically consistent instruction and MIR
    # targets must fail too. Identify the unique inner call by id.
    functions, = [fs for fs, _ in crates if len(fs) == 4]
    leaf, middle, root, _ = functions
    prior = struct.pack("<Q", leaf[0])
    if root[0] != key or middle[1].count(prior) != 1:
        raise ValueError("missing ticket callee id")
    edited = middle[1].replace(prior, struct.pack("<Q", middle[0]))
    units = [([(k, edited if k == middle[0] else b) for k, b in fs], ds) for fs, ds in crates]
    yield "recursive_pair", replace(links[-1], back), units, required
