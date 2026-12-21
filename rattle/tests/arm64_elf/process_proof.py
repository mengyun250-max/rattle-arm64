# SPDX-License-Identifier: Apache-2.0
"""Bind the entire loaded image and the linked MIR to the machine theorem."""
import hashlib
import struct
from dataclasses import replace

from certificate import elftree, list_of
from scalar_proof import bind_input, direct_site

BIAS = 0x4000  # A64.Script.bias, verified by the loaded execution


def verify_process(src, template, elf, mir, main, main_symbol, symbols,
                   start, data, payload, depth, crates, ident, site, caller,
                   negative, check_tree, expect_mismatch):
    address, label = main_symbol
    bodies = [body for funcs, _ in crates for key, body in funcs if key == main]
    if len(bodies) != 1 or main in (ident, caller.ident):
        raise ValueError("expected a distinct linked entry")
    outer = direct_site(elf, symbols, site.start, site.size, None)
    if outer.caller != label or outer.start != address:
        raise ValueError("expected a direct call from main")
    if outer.pc + 64 > outer.start + outer.size:
        raise ValueError("short main suffix")

    def word(delta):
        return struct.unpack_from("<I", elf, outer.pc + delta)[0]

    # These are candidate witnesses only. Both the parsed main and
    # actual instruction semantics must agree with each one.
    comparison = word(12)
    test = (comparison >> 10 & 4095) << (12 if comparison & 0x400000 else 0)
    conditions = {0: "Equal", 1: "Different", 3: "Below", 9: "AtMost", 8: "Above", 2: "AtLeast"}
    condition = conditions.get((word(16) >> 12 & 15) ^ 1)
    if condition is None:
        raise ValueError("unsupported comparison in main")
    on, off = (word(delta) >> 5 & 65535 for delta in (48, 60))
    template = (template.replace("@TEST@", condition).replace("@LIMIT@", str(test))
                .replace("@ON@", str(on)).replace("@OFF@", str(off)))
    loaded = replace(site, pc=site.pc + BIAS, start=site.start + BIAS)
    link, = struct.unpack_from("<I", elf, site.pc)
    template = (template.replace("@MAIN_PC@", hex(address + BIAS))
              .replace("@OUTER@", hex(outer.pc + BIAS))
              .replace("@PREFIX@", str((outer.pc - address) // 4 - 1))
              .replace("@MAIN_ID@", str(main)))

    def bind(binary, units=crates, entry=bodies[0]):
        source = bind_input(template, start + BIAS, data, payload, depth, units, ident, loaded, link, caller)
        source = source.replace("@MAIN_BODY@", list_of(map(str, entry)))
        text = source.replace("@SIZE@", str(len(binary))).replace("@FILE@", elftree(binary))
        (src / "Lib.antt").write_text(text, encoding="utf-8")

    bind(elf)
    required = {"A64Candidate": {"exact", "read_all", "selected", "selected_caller", "place",
                                 "layout", "initialized", "always", "image", "startup", "entered",
                                 "reached", "input", "frames", "invoked", "boot", "exact_main",
                                 "selected_main", "ready_main", "main_body", "from_mir",
                                 "comparison", "taken", "other", "branches", "to_exit",
                                 "executes", "result"}}
    result = check_tree(src, required, ("nat", "char", "string"))
    result["instance"] = {
        "elf_sha256": hashlib.sha256(elf).hexdigest(),
        "mir_sha256": hashlib.sha256(mir).hexdigest(),
        "bias": BIAS, "depth": depth, "id": ident, "address": start,
        "caller": {"symbol": site.caller, "id": caller.ident, "address": site.start, "bl": site.pc},
        "main": {"symbol": label, "id": main, "address": address, "bl": outer.pc,
                 "test": condition, "limit": test, "true": on, "false": off},
    }
    if negative:
        rejected = result["negative"] = {}

        def mismatch(key, *expected):
            failures = expect_mismatch(src, "A64Candidate")
            if set(failures) != set(expected):
                raise ValueError(f"unexpected process rejection for {key}: {failures}")
            rejected[key] = failures

        # Keep every instruction and witness fixed except for the word
        # under test. Only the regenerated AnTT file sees these changes.
        boot, = struct.unpack_from("<Q", elf, 24)
        changes = [
            ("startup_svc", boot + 0x15c, 1 << 5, "startup"),
            ("bl_to_b", outer.pc, 1 << 31, "reached"),
            ("test", outer.pc + 12, 1 << 10, "comparison"),
            ("true_result", outer.pc + 48, 1 << 5, "taken"),
            ("false_result", outer.pc + 60, 1 << 5, "other"),
            ("read_x18", outer.pc + 44, word(44) ^ 0xaa1203ff, "taken"),
            ("exit_svc", boot + 0xe4, 1 << 5, "taken", "other"),
        ]
        for key, pc, mask, *expected in changes:
            changed = bytearray(elf)
            original, = struct.unpack_from("<I", elf, pc)
            struct.pack_into("<I", changed, pc, original ^ mask)
            bind(changed)
            mismatch(key, *expected)

        # Change the last u8 literal in BOTH the bytes selected for the
        # entry body and the linked crate. Selection and parsing still pass.
        body = bodies[0]
        if len(body) < 14 or body[-14:-11] != b"\x01\x06\x00":
            raise ValueError("cannot identify the last u8 literal in main")
        edited = bytearray(body)
        edited[-11] ^= 1
        units = [([(key, edited if key == main else b) for key, b in fs], ds) for fs, ds in crates]
        bind(elf, units, edited)
        mismatch("mir_false_result", "main_body")
        bind(elf)
    print(f"{label}: original Preserved theorem with a derived execution length "
          "(six startup replies, Android x18 audit, all prefixes, linked MIR MayEnd)")
    return result
