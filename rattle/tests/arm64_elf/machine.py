#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind the A64 AnTT theorem to file-backed instructions from the Rattle ELF.

This program reads the load map, not a disassembly. Only bounded integer
literals cross from the executable into AnTT. The theorem checks every fetch.
The contracts and all cases also check MIR against Rattle's semantics.
Run from rattle/. The input ELF is never executed.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from scalar_proof import (AUTOMATIC, DEBIT, DIRECT, FORWARD, LINKED, UNIVERSAL, Wrapper,
                          bind_input, constant_mutations, direct_site, instance_template)

PROJECT = Path("compiler/backend/arm64/proofs")


@dataclass(frozen=True)
class Case:
    name: str
    crate: str
    entry: int
    ranges: tuple
    mutations: tuple
    result: str

    @property
    def image(self):
        return self.name.capitalize() + "Image.antt"


# Distinct instruction words on the examined wide executable paths.
# Tables embedded next to code are read-only data, not extra instructions.
WIDE_CODE = (
    (0xed10, 0xed24), (0xed28, 0xed68), (0xedc0, 0xee90), (0xf120, 0xf190),
    (0xf1d0, 0xf240), (0xf370, 0xf384), (0xf388, 0xf3c4), (0xf3d8, 0xf3f8),
    (0xf420, 0xf434), (0xf438, 0xf480), (0xf4a0, 0xf4b8), (0xfb60, 0xfb74),
    (0xfb78, 0xfba8), (0xfbc0, 0xfbd4), (0xfbd8, 0xfc20), (0xfc80, 0xfc94),
    (0xfc98, 0xfcd4), (0xfd70, 0xfd84), (0xfd88, 0xfe40), (0xfe8c, 0xfe98),
    (0x111c0, 0x111d4), (0x111d8, 0x11230), (0x11270, 0x11284), (0x11288, 0x112e0),
    (0x11300, 0x11314), (0x11318, 0x113d8), (0x113e8, 0x11484), (0x11494, 0x114bc),
    (0x114c0, 0x115a8), (0x115b0, 0x119b4), (0x12040, 0x1205c), (0x12060, 0x120b8),
    (0x122a0, 0x1232c), (0x12360, 0x12390), (0x12404, 0x12410), (0x12448, 0x12488),
    (0x12490, 0x124b8), (0x124c0, 0x125b8), (0x12600, 0x12614), (0x12620, 0x12660),
    (0x126c8, 0x126d4), (0x12704, 0x1275c), (0x12760, 0x12770), (0x12794, 0x127d0),
    (0x12830, 0x12840), (0x12868, 0x128a4), (0x12900, 0x129dc), (0x129e4, 0x12a00),
    (0x12a08, 0x12a6c), (0x12a70, 0x12a90), (0x12aa8, 0x12bb4), (0x12bc0, 0x12bf0),
    (0x12cb0, 0x12e48), (0x12e90, 0x12f10), (0x12f34, 0x12f6c), (0x12f94, 0x1303c),
    (0x13040, 0x13130), (0x13138, 0x13148), (0x13154, 0x1317c), (0x13180, 0x13204),
    (0x1321c, 0x13290), (0x132a8, 0x132c8), (0x132d0, 0x133d0), (0x13410, 0x13524),
    (0x13530, 0x13578), (0x135a8, 0x135c4), (0x135f0, 0x13684), (0x1368c, 0x13698),
    (0x136b4, 0x13718), (0x13ad0, 0x13b94), (0x13e90, 0x13eec), (0x13f04, 0x13f10),
    (0x14030, 0x140cc), (0x14540, 0x145b4), (0x1b0c0, 0x1b0d0), (0x1b0e8, 0x1b0f8),
    (0x1b12c, 0x1b254),
)
WIDE_TABLES = (
    (0xe5b0, 0xe5c0), (0xf510, 0xf518), (0xfce0, 0xfd70), (0x10ba0, 0x10bb0),
    (0x10c10, 0x10c20), (0x10c70, 0x10c80), (0x10f00, 0x10f08), (0x10f98, 0x10fa0),
    (0x11090, 0x11098), (0x110c0, 0x110c8), (0x11130, 0x11138), (0x11170, 0x11180),
)


# Reviewed virtual addresses relative to the load bias. Leave UDF padding
# and instructions beyond the specified return or trap out of each slice.
CASES = {
    "contract": Case(
        "contract", "arm64_contract", 0xc050,
        ((0xc010, 0xc044), (0xc050, 0xc13c), (0xc140, 0xc544)),
        ((0x10, 0x10000, "A64.Loader"), (0x218, 1, "A64.Loader"),
         (0xc02c, 32, "A64.Literal"), (0xc020, 1, "A64.Frame"),
         (0xc128, 1, "A64.Frame"), (0xc134, 32, "A64.Body"),
         (0xc058, 0x400, "A64.Process"), (0xc14c, 0x1000, "A64.Guard"),
         (0xc1ac, 32, "A64.Trace"), (0xc0ec, 0x20000000, "A64.Startup"),
         (0x4008, 1, "A64.Startup"), (0xc534, 0x1000, "A64.Allocation"),
         (0xc23c, 18, "A64.Platform"), (0xc33c, 0x10000, "A64.Override"),
         (0xc424, 0x1000000, "A64.Copy")),
        "entry to exit_group(7) in 264 steps under the stated syscall responses"),
    "minimum": Case(
        "minimum", "arm64_min", 0xc120,
        ((0xc010, 0xc08c), (0xc0a0, 0xc118), (0xc120, 0xc208), (0xc210, 0xc614)),
        ((0xc048, 0x1000, "A64.Minimum"), (0xc060, 1, "A64.Minimum"),
         (0xc078, 0x8000, "A64.Minimum"), (0xc088, 32, "A64.Minimum"),
         (0xc0c0, 0x100, "A64.MinimumRun"), (0x4028, 4, "A64.MinimumRun")),
        "u64 pairs in 29 or 27 steps, or BRK #0 in 8; example PIE from entry to exit_group(7) in 316"),
    "wide": Case(
        "wide", "arm64_wide", 0x114c0,
        WIDE_CODE,
        ((0xf16c, 0x20000000, "A64.Wide"), (0xf220, 0x40000000, "A64.Wide"),
         (0x12048, 32, "A64.Syscall"), (0x12054, 0x10000, "A64.Syscall"),
         (0x41e8, 1, "A64.WideBoot"), (0x11590, 0x2000, "A64.RelaLoop"),
         (0x1259c, 1, "A64.CompareExchange"), (0x115a0, 32, "A64.SdkRun")),
        "u128 wrapping_add/sub in 28 steps, or BRK #0 in 8, plus write ABI; "
        "single-thread example from entry to exit_group(7) in 10385"),
}

REQUIRED = {
    "A64.RelaLoop": {"contract_loop", "minimum_loop", "wide_loop", "apply_all", "finish", "relocate"},
    "A64.Access": {"little", "aligned", "crossing", "bottom", "top"},
    "A64.Monitor": {"acquired", "mismatch", "denied", "success"},
    "A64.SdkRun": {"from_entry", "adding", "subtracting", "leaving", "exit7"},
    "A64.CompareExchange": {"different", "exchange", "retry"},
    "A64.WideBoot": {"start", "relocated", "entered", "all_slots", "patched"},
    "A64.WideImage": {"image"},
    "A64.Wide": {"classify", "all_u128"},
    "A64.Syscall": {"write_abi"},
    "A64.ContractImage": {"image", "offset", "info", "addend"},
    "A64.Loader": {"contract_header", "minimum_header", "wide_header", "rela_table",
                   "contract_code", "minimum_code", "wide_code", "no_ro", "no_data", "no_wide_data"},
    "A64.Immediate": {"constant", "page_pair"},
    "A64.Carry": {"polarity", "condition", "invert_carry"},
    "A64.Patch": {"jump_to", "jump_if", "call_to"},
    "A64.Platform": {"allocator", "allocator_effect", "allocator_step", "program", "select_min",
                     "wide_and_syscall", "preserve"},
    "A64.Byte": {"lane", "stored", "unchanged", "fits"},
    "A64.Copy": {"once", "tail", "argv", "no_read", "no_write"},
    "A64.Override": {"override_64k", "exact_fit", "undersized", "zero_size"},
    "A64.Guard": {"enter", "refuse"},
    "A64.Process": {"arguments", "to_helper"},
    "A64.Startup": {"descriptor", "exit7", "short_path", "null_stack"},
    "A64.Allocation": {"success", "too_small", "failure"},
    "A64.MinimumRun": {"descriptor", "from_entry", "exit_group", "main_call"},
    "A64.Trace": {"from_entry", "no_limit", "no_protection", "no_stack", "no_arguments",
                  "no_exit_stack", "no_sigaction"},
    "A64.MoveWide": {"decode_n", "movz", "movn", "movk"},
    "A64.MoveStep": {"execute_move"},
    "A64.MovePlan": {"initial", "append", "fetch_at"},
    "A64.MoveHalves": {"write", "omit", "advance_ok", "generated"},
    "A64.MoveCost": {"total", "exact", "bounds", "best", "optimized"},
    "A64.MoveResult": {"all_u64", "linked"},
    "A64.LogicalMask": {"bits2", "bits4", "bits8", "bits16", "bits32", "bits64",
                        "round_trip", "reserved"},
    "A64.OrImmediate": {"decoding", "invalid", "constant", "run_of_ones"},
    "A64.Materialize": {"materialize", "size"},
    "A64.ConstantSite": {"placed", "accepted", "all_sites"},
    "A64.CompareImmediate": {"cmp_imm"},
    "A64.Selection": {"descriptor", "startup", "arguments", "main_call", "encode"},
    "A64.TestByte": {"pack", "same", "lower"},
    "A64.SelectionCall": {"enter", "ordered", "callee", "compare", "tested"},
    "A64.SelectionRun": {"pick", "materialize", "finish", "caller", "cost", "all_inputs", "from_entry"},
    "A64.ByteRun": {"descriptor", "boot", "prefix", "tail", "materialize", "from_entry", "all_bytes"},
    "A64.Literal": {"original", "variant", "decoded"},
    "A64.Verdict": {"contract", "exit7", "stack_trap", "all_bytes", "exit_byte", "trap_byte"},
    "A64.MinimumImage": {"image"},
    "A64.Minimum": {"minimum", "all_u64", "classify", "stack_trap"},
}


@dataclass(frozen=True)
class Image:
    size: int
    words: dict


def words(elf, case):
    if len(elf) < 64 or elf[:7] != b"\x7fELF\x02\x01\x01":
        raise ValueError("expected little-endian ELF64")
    typ, machine, version, entry, start = struct.unpack_from("<HHIQQ", elf, 16)
    size, stride, count = struct.unpack_from("<HHH", elf, 52)
    if (typ, machine, version, entry) != (3, 183, 1, case.entry):
        raise ValueError("unexpected ARM64 PIE or entry point")
    if (start, size, stride, count) != (64, 64, 56, 7) or start + count * stride > len(elf):
        raise ValueError("invalid program header table")
    loads, dynamic = [], []
    for i in range(count):
        kind, flags, off, va, _, fs, ms, align = struct.unpack_from("<IIQQQQQQ", elf, start + i * stride)
        if kind == 2:
            dynamic.append((va, off, fs))
        if kind == 3:
            raise ValueError("unexpected PT_INTERP")
        if kind != 1:
            continue
        if (fs > ms or off + fs > len(elf) or va + ms > 1 << 64 or align != 16384
                or va != off or va % align or flags & 3 == 3):
            raise ValueError("invalid PT_LOAD mapping")
        if any(va < base + mem and base < va + ms for base, _, _, _, mem in loads):
            raise ValueError("overlapping PT_LOAD mappings")
        loads.append((va, off, fs, flags, ms))

    def mapped(va, size, perms):
        match = [off + va - base for base, off, fs, flags, _ in loads
                 if flags == perms and base <= va and va + size <= base + fs]
        if len(match) != 1:
            raise ValueError(f"no unique file-backed PT_LOAD with flags {perms} at {va:#x}")
        return match[0]

    def block(va, size, perms):
        off = mapped(va, size, perms)
        return elf[off:off + size]

    # In these PIEs p_offset equals p_vaddr. Preserve the actual
    # file offsets for an independent ELF header and mapping proof in AnTT.
    result = {i: block(i, 4, 4) for i in range(0, 0x1c8, 4)}
    for i in range(0x208, 0x2a8, 4):
        result[i] = block(i, 4, 4)
    tables = WIDE_TABLES if case.name == "wide" else ()
    for first, end in (*case.ranges, *tables):
        for pc in range(first, end, 4):
            result[pc] = block(pc, 4, 5)
    if len(dynamic) != 1:
        raise ValueError("expected one PT_DYNAMIC")
    va, off, size = dynamic[0]
    if not 0 < size <= 4096 or size % 16 or mapped(va, size, 4) != off:
        raise ValueError("invalid PT_DYNAMIC mapping")
    if case.name == "boot":
        size, = struct.unpack_from("<Q", elf, 0x208 + 5 * 8)
        if size % 24 or 0x4000 + size > len(elf):
            raise ValueError("invalid RELA table size")
        # The AnTT layout proof checks these program header indices,
        # the dynamic pointer and every descriptor used by the loop.
        data, = struct.unpack_from("<Q", elf, 64 + 3 * 56 + 16)
        initialized, = struct.unpack_from("<Q", elf, 64 + 3 * 56 + 32)
        for a, n, flags in ((0x4000, size, 4), (data, initialized, 6)):
            if n % 4 or n > len(elf):
                raise ValueError("invalid data range in boot proof")
            region = block(a, n, flags)
            for i in range(0, n, 4):
                result[a + i] = region[i:i + 4]
        return Image(len(elf), result)
    if case.name in ("startup", "constants", "syscalls", "adapters", *AUTOMATIC) or case.name in SCALARS:
        return Image(len(elf), result)
    # Extract every Elf64_Rela consumed by _start, including its type.
    count, data_at, span = {"contract": (1, 0x18000, 16), "minimum": (2, 0x18000, 32),
                            "wide": (43, 0x20000, 0x700)}[case.name]
    tags = {}
    for tag, val in struct.iter_unpack("<QQ", block(va, size, 4)):
        if tag == 0:
            break
        if tag in tags:
            raise ValueError("duplicate dynamic tag")
        tags[tag] = val
    else:
        raise ValueError("unterminated PT_DYNAMIC")
    if (tags.get(7), tags.get(8), tags.get(9)) != (0x4000, 24 * count, 24):
        raise ValueError("unexpected DT_RELA, DT_RELASZ or DT_RELAENT")
    for addr in range(0x4000, 0x4000 + 24 * count, 4):
        result[addr] = block(addr, 4, 4)
    for addr in range(data_at, data_at + span, 4):
        result[addr] = block(addr, 4, 6)
    for addr in (data_at, data_at + 0x4000, data_at + 0x4008):
        if not any(f == 6 and b <= addr and addr + 8 <= b + ms for b, _, _, f, ms in loads):
            raise ValueError(f"not a mapped writable cell at {addr:#x}")
    for offset, raw in result.items():
        if raw != elf[offset:offset + 4]:
            raise ValueError(f"file offset mismatch at {offset:#x}")
    return Image(len(elf), result)


def render(code, case):
    def value(addr):
        return "bytes " + " ".join(f"0x{b:02x}" for b in code.words[addr])

    lines = [
        "-- SPDX-License-Identifier: Apache-2.0",
        f"-- Generated by tests/arm64_elf/machine.py from the linked {case.name} PIE.",
        "-- Selected 4-byte words at file offsets. Unlisted words are absent.",
        "from Prim.Native.Nat use ℕ",
        "from native.Bool use eqb, ltb",
        "from std.Bool use cond",
        "from A64.Word use bytes",
        "from A64.Elf use text" + (", rela" if case.name == "contract" else ""),
        "",
        "abbrev pub length : ℕ",
        f"length = {code.size:#x}",
        "",
        "abbrev pub file : ℕ → ℕ",
        "file address =",
    ]

    def branch(rows, indent):
        if len(rows) > 8:
            mid = len(rows) // 2
            lines.append(f"{indent}cond (ltb address {rows[mid]:#x}) (")
            branch(rows[:mid], indent + "    ")
            lines.append(indent + ") (")
            branch(rows[mid:], indent + "    ")
            lines.append(indent + ")")
            return
        for pc in rows:
            lines.append(f"{indent}cond (eqb address {pc:#x}) ({value(pc)}) (")
        lines.append(indent + "0" + ")" * len(rows))

    branch(sorted(code.words), "    ")
    lines.extend(["", "abbrev pub image : ℕ → ℕ", "image = text file length"])
    if case.name == "contract":
        lines.extend(["", "-- Elf64_Rela reached through PT_DYNAMIC."])
        for i, name in enumerate(("offset", "info", "addend")):
            lines.extend([f"abbrev pub {name} : ℕ", f"{name} = rela file {i}"])
    return "\n".join(lines) + "\n"


def antt_report(*args):
    command = [os.environ.get("ANTT", "antt"), "report", "--no-cache",
               "--memory-limit", "1920MiB", "--arena-nodes", "48000000"]
    return subprocess.run([*command, *args], stdout=subprocess.PIPE)


def expect_mismatch(src, module):
    # Recheck only the named theorem file with its full import closure.
    # A crash, timeout, parse failure, or an unrelated rejection is not evidence.
    path = src / ("Lib.antt" if "." not in module else module.rsplit(".", 1)[-1] + ".antt")
    proc = antt_report(str(path))
    result = json.loads(proc.stdout)
    failures = [row["name"] for row in result.get("declarations", [])
                if any(e["kind"] == "TypeMismatch" for e in row["errors"])]
    if (proc.returncode != 1 or result["verdict"] != "rejected:user"
            or result["module"] != module or result["caught"] or result["stopped"] or not failures):
        raise ValueError(f"expected a theorem mismatch in {module}, got {result.get('verdict')}")
    return failures


def check_tree(src, required_modules=REQUIRED, extensions=("nat",)):
    proc = antt_report("--declared", "-j", "2", str(src))
    if not proc.stdout:
        raise ValueError(f"AnTT supplied no verdict (status {proc.returncode})")
    result = json.loads(proc.stdout)
    modules = {r["name"]: r for r in result["modules"]}
    if proc.returncode or result["verdict"] != "accepted" or result["exit_status"] != 0:
        bad = [n for n, r in modules.items() if r["counts"]["rejected"]]
        raise ValueError("AnTT did not accept the machine proof: " + result["verdict"] + " " + ", ".join(bad))
    trust = result["trust"]
    if (result["caught"] or result["sums"]["modules_at_a_limit"]
            or result["sums"]["modules_stopped_early"] or trust["assumed"] or trust["native_extensions"] != list(extensions) or trust["on_trust_by_module"]
            or trust["cached_with_natives"] or result["sums"]["libraries_unchecked"]
            or result["sums"]["not_admitted"] or result["sums"]["files_that_are_no_modules"]):
        raise ValueError("unexpected trust assumptions or incomplete proof")
    for name, required in required_modules.items():
        if name not in modules or not required.issubset(result["declared"].get(name, [])):
            raise ValueError(f"missing theorem or byte table in {name}")
    for name, module in modules.items():
        if (not module["kernel_checked"] or module["stopped"] or module["reused_declarations"]
                or module["holes"]["goals"] or module["counts"]["with_holes"]
                or any(module["counts"][k] for k in ("axioms", "admitted_by_signature", "rejected", "undetermined"))):
            raise ValueError(f"incomplete or unchecked module {name}")
    return result


BRIDGE = PROJECT / "refinement"
MIR_REQUIRED = {
    "Arm64Proof.Selection": {"packed", "parsed", "matches"},
    "Arm64Proof.SelectionProof": {"initial", "invoke", "resumed", "agrees"},
    "Arm64Proof.SelectionBytes": {"contents", "instructions"},
    "Arm64Proof.SelectionInstance": {"envelope", "records", "callee_record", "caller_record",
                                     "exact_words", "from_entry"},
    "Arm64Proof.Candidate": {"candidate", "instruction"},
    "Arm64Proof.Literal": {"matches", "example", "semantics", "agrees", "short", "process"},
    "Arm64Proof.Instance": {"envelope", "exact_record", "exact_word", "returns", "exhausted", "from_entry"},
    "Arm64Proof.Images": {"contract", "minimum"},
    "Arm64Proof.CoreImages": {"wrappers", "methods"},
    "Arm64Proof.Bodies": {"boundaries", "initial", "branches", "calls"},
    "Arm64Proof.Core": {"sizes", "implementation", "delegation"},
    "Arm64Proof.Execute": {"simple_result", "minimum_result"},
    "Arm64Proof.Call": {"caller_request", "callee_reply", "accepted", "rejected"},
    "Arm64Proof.Operators": {"compare", "plus", "minus"},
    "Arm64Proof.Results": {"smaller", "wrapping_add", "wrapping_sub"},
    "Arm64Proof.Programs": {"function_agrees", "direct_agrees", "call_agrees"},
    "Arm64Proof.Methods": {"execute", "sdk_agrees"},
    "Arm64Proof.Forward": {"invokes", "forwards", "agrees"},
}
MIR_CAPTION = "Whole verdict --mir images. Regenerated in scratch by machine.py --mir-dir."
CORE_CAPTION = "Function records from the matching SDK and arm64_wide crate MIR."
# Include both the id and length-prefixed name of each function.
CORE_RECORDS = {
    "wrappers": ("wide.mir", 59, 236),
    "methods": ("core.mir", 2186832, 2187082),
}


def render_mir(images, caption):
    lines = [
        "-- SPDX-License-Identifier: Apache-2.0",
        "-- " + caption,
        "from Prim.Native.Nat use ℕ",
        "from std.List use List, [], ◌∷◌",
    ]
    for name, blob in images.items():
        lines += ["", f"abbrev pub {name} : List ℕ", name + " = ["]
        rows = [", ".join(map(str, blob[i:i + 16])) for i in range(0, len(blob), 16)]
        lines.append("    " + ",\n    ".join(rows) + " ]")
    return "\n".join(lines) + "\n"


def project_files(original, root, **overrides):
    root.mkdir()
    settings = json.loads((original / "antt-project.json").read_text(encoding="utf-8"))
    settings["mounts"] = {k: str(overrides.get(k, original / v).resolve())
                          for k, v in settings["mounts"].items()}
    (root / "antt-project.json").write_text(json.dumps(settings), encoding="utf-8")
    shutil.copytree(original / "src", root / "src")
    return root / "src"


LOWERING_REQUIRED = {
    "A64Lower.Binding": {"implementation", "numbers", "special"},
    "A64Lower.Registers": {"injective", "temporary", "protected"},
    "A64Lower.Homes": {"bound", "ordered", "arithmetic"},
    "A64Lower.Slots": {"interval", "distinct", "permission", "miss"},
    "A64Lower.Encoding": {"recover_scaled", "recover_unscaled", "recover_indexed"},
    "A64Lower.Lanes": {"field", "signed8to64", "signed16to64", "signed32to64"},
    "A64Lower.LaneStep": {"roundtrip", "denied"},
    "A64Lower.ImmediateFlags": {"recover"},
    "A64Lower.FlagStep": {"one"},
    "A64Lower.NarrowAccess": {"execute", "reject"},
    "A64Lower.NarrowBits": {"scale", "signed", "index"},
    "A64Lower.NarrowRoundTrip": {"same_address"},
    "A64Lower.Routing": {"conditional_words", "route"},
    "A64Lower.Tests": {"compare", "bit"},
    "A64Lower.RegisterJump": {"execute"},
    "A64Lower.RegisterOp": {"operation", "compare"},
    "A64Lower.Boolean": {"canonical", "make"},
    "A64Lower.AddOffset": {"offset"},
    "A64Lower.Limit": {"decision", "commit"},
    "A64Lower.OpenFrame": {"enter", "denied"},
    "A64Lower.CloseFrame": {"leave"},
    "A64Lower.RoundTrip": {"restore"},
    "A64Lower.Allocation": {"simulate"},
    "A64Lower.StackFunction": {"function"},
}


def register_binding():
    """Read the total, literal Register match. Fail closed if its syntax changes."""
    folder = PROJECT.parent
    encoder = (folder / "assembler/src/encode.rt").read_text(encoding="utf-8")
    constants = (folder / "encode/src/lib.rt").read_text(encoding="utf-8")
    values = {}
    for name, text in (("SP", constants), ("FP", constants), ("LR", constants),
                       ("TEMP", encoder), ("OPERAND", encoder)):
        ids = re.findall(r"^pub const " + name + r": u32 = ([0-9]+);$", text, re.M)
        if len(ids) != 1 or int(ids[0]) >= 32:
            raise ValueError(f"can't bind ARM64 register constant {name}")
        values[name] = int(ids[0])
    table = re.findall(r"^pub fn number\(r: Register\) -> u32 \{\s*match r \{([^{}]*)\}\s*\}",
                       encoder, re.M)
    if len(table) != 1:
        raise ValueError("unknown ARM64 logical register assignment")
    regs = {}
    for item in table[0].strip().removesuffix(",").split(","):
        arm = re.fullmatch(r"\s*Register::(R[a-z0-9]+)\s*=>\s*([0-9]+|SP)\s*", item)
        if not arm or arm[1] in regs:
            raise ValueError("unexpected ARM64 register case")
        regs[arm[1]] = values["SP"] if arm[2] == "SP" else int(arm[2])
    known = "Rax Rcx Rdx Rbx Rsp Rbp Rsi Rdi R8 R9 R10 R11 R12 R13 R14 R15".split()
    if set(regs) != set(known) or max(regs.values()) >= 32:
        raise ValueError("unexpected registers in ARM64 assembler")
    rows = ["-- Extracted from assembler/src/encode.rt and encode/src/lib.rt.",
            "from Prim.Native.Nat use ℕ", "from std.Path use refl, ◌≡◌",
            "from A64Lower.Registers use Reg, number, " + ", ".join(known),
            "abbrev pub implementation : Reg → ℕ"]
    rows += [f"implementation {r} = {regs[r]}" for r in known]
    rows.append("pub numbers : (r : Reg) → implementation r ≡ number r")
    rows += [f"numbers {r} = refl" for r in known]
    special = dict(SP=31, FP=29, LR=30, TEMP=16, OPERAND=17)
    rows += ["pub special : " + " × ".join(f"(◌≡◌ {{A = ℕ}} {values[k]} {v})" for k, v in special.items()),
             "special = (refl, refl, refl, refl, refl)"]
    return "\n".join(rows) + "\n", regs, values


def verify_lowering(work, report, negative):
    root = work / "lowering"
    src = project_files(PROJECT / "lowering", root)
    binding, regs, values = register_binding()
    with (src / "Lib.antt").open("a", encoding="utf-8") as lib:
        lib.write("pub mod Binding\n")
    path = src / "Binding.antt"
    path.write_text(binding, encoding="utf-8")
    result = check_tree(root, LOWERING_REQUIRED)
    modules = [m for m in result["modules"] if m["name"].startswith("A64Lower")]
    count = sum(m["counts"]["admitted"] for m in modules)
    result["register_assignment"] = {"logical": regs, "special": values}
    if negative:
        path.write_text(binding.replace("implementation Rax = 6\n", "implementation Rax = 18\n"),
                        encoding="utf-8")
        failed = expect_mismatch(src, "A64Lower.Binding")
        if failed != ["numbers"]:
            raise ValueError("unexpected register-binding rejection")
        result["negative"] = {"Rax_to_x18": failed}
    if report:
        publish(report, result)
    print(f"A64Lower: accepted {len(modules)} modules, {count} declarations, "
          f"{len(regs)} register bindings; no axioms, holes or cached proof")


@dataclass(frozen=True)
class Scalar:
    label: str
    size: int
    entry: int
    encoded: int
    folder: str
    scope: str
    # Each negative test changes one instruction word or one MIR byte.
    word: tuple[int, int, str]
    byte: tuple[int, int, str]


SCALARS = {
    "increment": Scalar("arm64_plus::plus", 68, 0xc0d0, 56, "increment",
                        "for every x < 1000, verdict MIR = machine result = x + 2",
                        (10, 1 << 10, "elf_add_3"), (45, 1, "mir_add_3")),
    "branches": Scalar("arm64_min::minimum", 128, 0xc100, 72, "minimum",
                       "for every u64 pair, verdict MIR = machine result = min(x, y)",
                       (20, 1, "elf_b_ne"), (39, 23 ^ 24, "mir_le")),
    "loop": Scalar("arm64_drain::drain", 128, 0xc100, 108, "drain",
                   "for every u64 x: MIR takes x internal restarts, MIR and ARM64 both return 0",
                   (20, 1 << 10, "elf_sub_0"), (85, 1, "mir_sub_0")),
    "debit": Scalar("arm64_debit::debit", 268, 0xc190, 235, "selector",
                    "for every u64 triple, returns max(x - y*z, 0) after y*(z+1) MIR restarts",
                    (46, 1 << 10, "elf_balance_sub_0"), (164, 1, "mir_balance_sub_0")),
    "charged": Scalar("arm64_debit::debit", 268, 0xc200, 235, "selector",
                      "charged(x,y,z) returns x - max(x - y*z, 0) on the linked MIR and ARM64",
                      (46, 1 << 10, "elf_balance_sub_0"), (164, 1, "mir_balance_sub_0")),
    "distance": Scalar("arm64_gap::gap", 144, 0xc110, 84, "gap",
                       "for every u64 pair, verdict MIR = machine result = abs(x - y)",
                       (24, 1 << 30, "elf_add_register"), (62, 1, "mir_wrong_left")),
}


def verify_integer(name, elf_path, mir_path, work, report, negative, symbol=None, function_id=None,
                   call_site=None, caller_id=None):
    """Specialize the unbounded integer theorem to two independently read byte sequences."""
    from certificate import decode_mir
    if report and report.exists() and any(p.samefile(report) for p in (elf_path, mir_path)):
        raise ValueError("report must not overwrite either input")
    elf, mir = elf_path.read_bytes(), mir_path.read_bytes()
    depth, main, crates = decode_mir(mir)
    spec = SCALARS.get(name)
    if spec:
        count = len(crates[0][0])
        # The original two-function debit fixture remains supported.
        if name == "debit" and count == 3:
            spec = replace(spec, entry=SCALARS["charged"].entry)
        expected = {"debit": (2, 3), "charged": (3,)}.get(name, (2,))
        if len(crates) != 1 or crates[0][1] or count not in expected:
            raise ValueError("unexpected scalar fixture contents")
        label, entry, folder, scope = spec.label, spec.entry, spec.folder, spec.scope
    else:
        if not symbol or len(elf) < 64:
            raise ValueError(f"{name} needs an ELF symbol and a valid ELF64 header")
        entry, = struct.unpack_from("<Q", elf, 24)
        label, folder = symbol, "selector"
        scope = "automatic MIR and ELF correspondence for all normal MIR returns under Stack and Arguments"
        if name in UNIVERSAL:
            scope = ("linked MIR MayEnd and finite ARM64 return with the same value for every "
                     "u64 argument vector of the selected arity")
        if name == "control":
            scope = ("automatic MIR and ELF correspondence for all normal returns after "
                     "any finite number of silent steps under Stack and Arguments")
        if name == "invoke":
            scope = ("direct BL, frame preservation and linked MIR invocation for all finite "
                     "normal returns under Stack and Arguments")
        if name == "forward":
            scope = ("linked caller and callee from argument spills through return for any finite "
                     "silent callee and continuation results, under Space and Arguments")
        if name == "forward-total":
            scope = ("linked MIR MayEnd and ARM64 return for every u64 input of the caller, "
                     "including the verified subcall and continuation")
    # Neither user-supplied strings nor symbol names enter the AnTT source.
    candidates = [(i, body) for funcs, _ in crates for i, body in funcs
                  if (i != main if function_id is None else i == function_id)
                  and (name not in DEBIT or len(body) == spec.encoded)]
    if len(candidates) != 1:
        raise ValueError("expected one MIR function; choose a unique --function-id")
    ident, payload = candidates[0]
    symbols = list(function_symbols(elf))
    named = [(addr, size) for sym, addr, size in symbols if sym == label]
    if len(named) != 1:
        raise ValueError("expected exactly one defined ELF function with the selected name")
    start, span = named[0]
    if start % 4 or span % 4 or not span or start + span > len(elf):
        raise ValueError("invalid function extent")
    if spec and (start != 0xc000 or span != spec.size or len(payload) != spec.encoded):
        raise ValueError("unexpected scalar function shape")
    ranges = [(start, start + span)]
    site = None
    if name in DIRECT:
        site = direct_site(elf, symbols, start, span, call_site)
        if name in FORWARD:
            ranges.append((site.start, site.start + site.size))
        else:
            ranges.append((site.pc, site.pc + 4))
    case = Case(name, label.split("::")[0], entry, tuple(ranges), (), "")
    rx = words(elf, case).words
    call_word = int.from_bytes(rx[site.pc], "little") if site else None
    caller = None
    if name in FORWARD:
        wrappers = [(i, body) for funcs, _ in crates for i, body in funcs if i != ident
                    and (i != main if caller_id is None else i == caller_id)]
        if len(wrappers) != 1:
            raise ValueError("expected one MIR caller; choose a unique --caller-id")
        if name == "charged" and site.caller != "arm64_debit::charged":
            raise ValueError("wrong debit caller")
        words_at = tuple(int.from_bytes(rx[pc], "little")
                         for pc in range(site.start, site.start + site.size, 4))
        caller = Wrapper(*wrappers[0], words_at)
    data = [int.from_bytes(rx[pc], "little") for pc in range(start, start + span, 4)]
    if elf[start:start+span] != b"".join(rx[p] for p in range(start, start + span, 4)):
        raise ValueError("unexpected scalar function file mapping")
    root = PROJECT / "replay"
    cfg = json.loads((root / "antt-project.json").read_text(encoding="utf-8"))
    cfg["name"] = "A64Candidate"
    cfg["mounts"].update(A64Replay=".", A64Lower="../lowering", A64Semantics="../semantics")
    cfg["mounts"] = {k: str((root / v).resolve()) for k, v in cfg["mounts"].items()}
    (work / "antt-project.json").write_text(json.dumps(cfg), encoding="utf-8")
    src = work / "src"
    src.mkdir()
    template = instance_template(src, name, folder)

    def bind(code, body, *, transfer=call_word, target=ident, wrapper=caller):
        source = bind_input(template, start, code, body, depth, crates, target, site, transfer, wrapper)
        (src / "Lib.antt").write_text(source, encoding="utf-8")

    bind(data, payload)
    needed = {"exact", "place", "all_inputs"}
    if spec:
        needed.add("start")
    elif name in ("control", "counted", *DIRECT):
        needed.add("observe_at_entry")
    else:
        needed.add("dichotomy_at_entry")
    if name in ("branches", "distance"):
        needed.update({"ready", "computed", "unconditionally"})
    if name in LINKED:
        needed.update({"read_all", "selected", "plain", "ready_to_call"})
    if name in UNIVERSAL:
        needed.update({"initialized", "signature", "start", "always", "all_words"})
    if site:
        needed.update({"call_word", "at_call", "may_end"})
    required = {"A64Candidate": needed}
    if name in DEBIT:
        needed.update({"matches", "computed", "unconditionally", "observe_at_entry", "all_calls"})
        required["A64Candidate.Debit"] = {"total", "one_round", "spend_round", "spend_one"}
    if caller:
        needed.update({"exact_caller", "selected_caller", "plain_caller", "ready_caller",
                       "layout", "parameters", "through", "linked_caller"})
    if name == "forward-total":
        needed.update({"initialized", "signature", "frames", "always", "all_words"})
    if name == "charged":
        needed.update({"all_charged", "remainder", "two_frames"})
    result = check_tree(src, required, ("nat", "char", "string"))
    result["instance"] = {"symbol": label, "id": ident, "address": start, "words": data,
                          "elf_sha256": hashlib.sha256(elf).hexdigest(),
                          "mir_sha256": hashlib.sha256(mir).hexdigest()}
    if site:
        result["instance"]["call"] = {"address": site.pc, "caller": site.caller, "word": call_word}
    if caller:
        result["instance"]["caller"] = {"symbol": site.caller, "id": caller.ident,
                                        "address": site.start, "words": list(caller.words)}
    if negative:
        changed = data.copy()
        index, mask, word_label = spec.word if spec else (0, 1, "elf_wrong_frame")
        changed[index] ^= mask
        bind(changed, payload)
        bad = expect_mismatch(src, "A64Candidate")
        modified = bytearray(payload)
        if spec:
            index, mask, byte_label = spec.byte
            modified[index] ^= mask
        else:
            byte_label = "mir_trailing_byte"
            modified.append(0)
        bind(data, modified)
        source = expect_mismatch(src, "A64Candidate")
        source_check = "place" if name in ("branches", "distance", *DEBIT) else "exact"
        if "place" not in bad or source_check not in source:
            raise ValueError(f"unexpected rejection in scalar function proof: {bad} {source}")
        result["negative"] = {word_label: bad, byte_label: source}
        if name in DEBIT and "matches" not in source:
            raise ValueError("the changed MIR still matched the totality proof")
        if site:
            # B instead of BL reaches the target but fails to set the link register.
            bind(data, payload, transfer=call_word ^ (1 << 31))
            broken = expect_mismatch(src, "A64Candidate")
            if broken != ["call_word"]:
                raise ValueError(f"unexpected failure on BL mutation: {broken}")
            result["negative"]["elf_bl_to_b"] = broken
        if name in LINKED:
            # Select an absent id without changing the callee bytes or its proof.
            ids = {k for functions, _ in crates for k, _ in functions}
            missing = next(k for k in range(len(ids) + 1) if k not in ids)
            bind(data, payload, target=missing)
            broken = expect_mismatch(src, "A64Candidate")
            expected = ["selected"]
            if caller:
                expected.append("layout")
            if name == "forward-total":
                expected.append("initialized")
            if name == "charged":
                expected.append("continuation")
            if broken != expected:
                raise ValueError(f"unexpected failure on missing MIR id: {broken}")
            result["negative"]["mir_unlinked_id"] = broken
        if caller:
            bind(data, payload, wrapper=replace(caller, ident=missing))
            broken = expect_mismatch(src, "A64Candidate")
            if broken != ["selected_caller"]:
                raise ValueError(f"unexpected failure on missing caller id: {broken}")
            result["negative"]["mir_unlinked_caller"] = broken
            call_index = (site.pc - site.start) // 4
            changes = [(call_index - 1, 1, "elf_before_bl"), (call_index + 1, 1, "elf_bad_spill")]
            if name == "charged":
                changes.append((call_index + 4, 1 << 30, "elf_charge_add"))
                modified = bytearray(caller.payload)
                modified[61] = 1  # pass rounds twice in place of width
                bind(data, payload, wrapper=replace(caller, payload=bytes(modified)))
                broken = expect_mismatch(src, "A64Candidate")
                if broken != ["selected_caller", "layout", "continuation"]:
                    raise ValueError(f"unexpected failure on a wrong MIR argument: {broken}")
                result["negative"]["mir_duplicate_argument"] = broken
            for index, mask, key in changes:
                changed = list(caller.words)
                changed[index] ^= mask
                bind(data, payload, wrapper=replace(caller, words=tuple(changed)))
                broken = expect_mismatch(src, "A64Candidate")
                if broken != ["layout"]:
                    raise ValueError(f"unexpected failure at caller word {index}: {broken}")
                result["negative"][key] = broken
        if name in AUTOMATIC:
            # Probe each form used for u64 assignments to X6. Mutate an
            # immediate bit, preserving the destination and opcode.
            for kind, index, bit in constant_mutations(data):
                changed = data.copy()
                changed[index] ^= bit
                bind(changed, payload)
                failure = expect_mismatch(src, "A64Candidate")
                if failure != ["place"]:
                    raise ValueError(f"unexpected rejection for {kind} at word {index}: {failure}")
                result["negative"][f"elf_{kind}_{index}"] = failure
        if name in ("control", "counted", *DIRECT):
            # B with a negative imm26. Redirect every back edge in turn
            # by one instruction, leaving the other edges untouched.
            for index, word in enumerate(data):
                if word & 0xfe000000 == 0x16000000:
                    changed = data.copy()
                    changed[index] ^= 1
                    bind(changed, payload)
                    failure = expect_mismatch(src, "A64Candidate")
                    if failure != ["place"]:
                        raise ValueError(f"unexpected rejection for back edge at word {index}: {failure}")
                    result["negative"][f"elf_back_edge_{index}"] = failure
    if report:
        publish(report, result)
    print(f"{label}: {scope}")


SEMANTICS_REQUIRED = {
    "A64Semantics.Statement": {"evaluate_rhs", "action"},
    "A64Semantics.Immediate": {"paired"},
    "A64Semantics.Issue": {"issue", "source_step", "related"},
    "A64Semantics.Cycle": {"execute"},
    "A64Semantics.Simulation": {"simulate"},
    "A64Semantics.Returning": {"meaning"},
    "A64Semantics.Body": {"preserve"},
    "A64Semantics.Arguments": {"receive", "got"},
    "A64Semantics.Entry": {"prologue", "explains", "outside"},
    "A64Semantics.Function": {"function"},
    "A64Semantics.Composition": {"sequence", "branch"},
    "A64Semantics.Conditional": {"conditional", "delayed"},
    "A64Semantics.Choice": {"realize"},
    "A64Semantics.Whole": {"function", "delayed", "CallerMemory"},
    "A64Semantics.Ticks": {"plus", "pass"},
    "A64Semantics.Iteration": {"restart", "leave", "break_out"},
    "A64Semantics.Timed": {"sequence"},
    "A64Semantics.Loop": {"more", "done", "catch_exit"},
    "A64Semantics.ImmediateTest": {"perform"},
    "A64Semantics.CompareImmediate": {"immediate"},
    "A64Semantics.Math": {"arithmetic"},
    "A64Semantics.While": {"continuing", "stopping"},
    "A64Semantics.Rank": {"ranked", "total"},
    "A64Semantics.Countdown": {"base", "step_down", "realize"},
    "A64Semantics.Execute": {"copy_word", "check"},
    "A64Semantics.RegisterMath": {"exact", "run_pair", "realize"},
    "A64Semantics.Distance": {"arms", "realize"},
    "A64Semantics.VerifyCode": {"fetched", "placed_at", "at_end"},
    "A64Semantics.VerifyFrame": {"args", "automatic"},
    "A64Semantics.Direct": {"located_at", "addressable", "disjoint"},
    "A64Semantics.OperandsAt": {"loads", "binary"},
    "A64Semantics.OneAt": {"copied_at", "one"},
    "A64Semantics.TestAt": {"checked", "immediate_ok"},
    "A64Semantics.RouteAt": {"direct", "forked", "forward_arm"},
    "A64Semantics.MaskSearch": {"candidate", "select", "checked"},
    "A64Semantics.LoadConstant": {"issue", "check", "realize"},
    "A64Semantics.Line": {"realize"},
    "A64Semantics.Plan": {"verify", "Ready"},
    "A64Semantics.PlanSound": {"realize"},
    "A64Semantics.Select": {"literal", "select"},
    "A64Semantics.SelectBody": {"choose"},
    "A64Semantics.Selector": {"accepts", "accepted", "preserve"},
    "A64Semantics.Defined": {"assign", "start", "write", "mark", "left", "right"},
    "A64Semantics.GuardFact": {"from_pair", "from_immediate"},
    "A64Semantics.GuardMath": {"pair_ok", "immediate_ok"},
    "A64Semantics.Knowledge": {"learn", "compare", "registers", "constant"},
    "A64Semantics.StaticLine": {"check", "finish", "sound"},
    "A64Semantics.StaticPlan": {"check", "finish", "sound"},
    "A64Semantics.StaticTotal": {"safe", "ready", "total"},
    "A64Semantics.StaticTests": {"bounded", "swapped", "stale", "one_arm_only", "merged",
                                 "nonzero", "wrong_registers", "wraps"},
    "A64Semantics.Locate": {"span", "scan"},
    "A64Semantics.LiteralPath": {"check", "sound", "live"},
    "A64Semantics.LiteralCall": {"safe", "ends"},
    "A64Semantics.MainPlan": {"choice", "called", "dest", "prefix", "site"},
    "A64Semantics.ChainFrame": {"room", "frame", "next"},
    "A64Semantics.ChainLink": {"ready", "linked", "parameters"},
    "A64Semantics.ReplyBound": {"via", "from_input", "lift"},
    "A64Semantics.ChainReply": {"safe", "bound", "total"},
    "A64Semantics.ChainPlan": {"choose", "root", "bound", "safe", "placed"},
    "A64Semantics.ChainProof": {"Service", "total"},
    "A64Semantics.ChainSpace": {"bytes", "Fits", "split", "required", "code", "extract",
                                "install", "relocate", "Exact", "exact"},
    "A64Semantics.ChainWords": {"prepare", "given", "Audited", "execute", "erase"},
    "A64Semantics.ChainFamily": {"Certified", "Budget", "budget", "minimum", "Cutoff",
                                 "cutoff", "All", "all_words"},
    "A64Semantics.Dispatch": {"Verified", "Uniform", "uniform", "run"},
    "A64Semantics.Common": {"Across", "value"},
    "A64Semantics.MainCall": {"invoke", "finish"},
    "A64Semantics.Process": {"executes", "sound"},
    "A64Semantics.StackView": {"Span", "active", "agrees", "single", "same", "one", "all", "runs"},
    "A64Semantics.AtMain": {"bound", "ready"},
    "A64Semantics.MainFrame": {"restored", "expose"},
    "A64Semantics.MainTest": {"code", "evaluate"},
    "A64Semantics.MainSource": {"Shape", "reply", "source"},
    "A64Semantics.MainExit": {"Compare", "Halt", "Branches", "exit"},
    "A64Semantics.Construction": {"Executes", "preserved"},
    "A64Semantics.Screen": {"on_stack", "screen", "move", "guard", "transfer", "erase", "Boot", "exit", "discarded_read"},
    "A64Semantics.WordInputs": {"valid", "supplied", "given"},
    "A64Semantics.UpperBound": {"origin", "shared", "sequence", "left", "right"},
    "A64Semantics.BoundStep": {"assigned", "sound"},
    "A64Semantics.BoundLoop": {"across", "step", "exit", "trans"},
    "A64Semantics.ReplyInput": {"order", "valid"},
    "A64Semantics.ReplyProof": {"accepts", "total"},
    "A64Semantics.ForwardTotal": {"check", "safe", "computes", "uniform", "total"},
    "A64Semantics.Counted": {"source", "clean"},
    "A64Semantics.SelectCounted": {"select", "trim"},
    "A64Semantics.SourceLine": {"check", "executes", "untouched"},
    "A64Semantics.TagOrder": {"forget", "written", "joined"},
    "A64Semantics.CountedCheck": {"check", "counter", "invariant"},
    "A64Semantics.CountedPath": {"single", "sequence", "yes", "no"},
    "A64Semantics.CountedLoop": {"one", "loop", "total"},
    "A64Semantics.CountedSound": {"sound"},
    "A64Semantics.CountedTotal": {"parse", "verify", "safe", "termination", "ends", "from_input", "total"},
    "A64Semantics.CountedTests": {"countdown", "different_guard", "changed_slot", "wrong_input",
                                  "increment", "no_change", "overwritten", "reused", "nested"},
    "A64Semantics.Domain": {"supplied", "applied"},
    "A64Semantics.Failure": {"underflow", "overflow", "distinct"},
    "A64Semantics.Unsafe": {"strict", "pair_op", "check_op"},
    "A64Semantics.LineCase": {"decide", "result_valid"},
    "A64Semantics.ForkCase": {"next_arm", "route"},
    "A64Semantics.PlanCase": {"classify"},
    "A64Semantics.Abort": {"before_return", "at_return"},
    "A64Semantics.Invoke": {"enters", "invoke", "intact", "resume", "supplied"},
    "A64Semantics.CallStep": {"direct", "completes", "entered", "continue", "outcome"},
    "A64Semantics.FramePath": {"open_frame", "advance", "resume", "close"},
    "A64Semantics.ForwardArgs": {"check", "reload", "supplied"},
    "A64Semantics.ForwardSource": {"begins", "ask", "receive", "operands", "statement"},
    "A64Semantics.ForwardPlan": {"select", "accepts", "reply", "Space"},
    "A64Semantics.ForwardStart": {"prepare", "spill"},
    "A64Semantics.ForwardEnd": {"finish_call", "suffix"},
    "A64Semantics.ForwardSound": {"correct", "callable", "Agrees"},
    "A64Semantics.SourceRank": {"loop", "total"},
    "A64Semantics.CounterStep": {"subtract", "split", "stop", "continue"},
    "A64Semantics.Delay": {"raised", "follow", "excludes", "unique"},
    "A64Semantics.Observe": {"straight", "compose", "jump"},
    "A64Semantics.ObserveIf": {"cases", "blocked"},
    "A64Semantics.ObserveLoop": {"observe", "repeat", "pending_loop", "advance"},
    "A64Semantics.ObserveWhile": {"turns"},
    "A64Semantics.Control": {"source", "finish", "checks", "sound"},
    "A64Semantics.SelectControl": {"collect", "choose"},
    "A64Semantics.DelayReturn": {"unfinished", "invalid"},
    "A64Semantics.ControlCorrect": {"accepts", "observe", "preserves_result"},
    "A64Semantics.Correct": {"dichotomy", "correct", "preserves_result"},
    "A64Semantics.Order": {"meaning", "flags"},
}


LAUNCH_REQUIRED = {
    "A64Launch.Pages": {"Separate", "apart", "shifted"},
    "A64Launch.Segments": {"Sections", "sections", "loads", "exclude", "separate_ro"},
    "A64Launch.Relocations": {"Entry", "every", "Table", "table", "apart"},
    "A64Launch.Permissions": {"Instruction", "executable", "writable", "Protected", "protect"},
    "A64Launch.Layout": {"SafeImage", "checked", "preserved"},
    "A64Launch.Metadata": {"fill", "Same", "same", "applies"},
    "A64Launch.Retag": {"state", "result", "set_reg", "put_reg"},
    "A64Launch.RetagStep": {"commute"},
    "A64Launch.RetagTrace": {"trace", "safe", "length", "at_budget"},
    "A64Launch.RetagBoot": {"Segment", "segment", "respond", "Requests", "requests"},
    "A64Launch.PlatformRun": {"CleanOn", "Follows", "MatchesOn", "CleanAt", "Matches", "Launch", "Independent", "all"},
    "A64Launch.Boundary": {"x_read", "w_read"},
    # --declared lists names in the root project. Require the imported modules too.
    "A64Replay.Sound": set(),
    "A64Check.Android": set(),
    "A64Check.Reserved": set(),
}


def verify_launch(work, report, negative):
    src = project_files(PROJECT / "launch", work / "launch")
    result = check_tree(src, LAUNCH_REQUIRED, ("nat", "char", "string"))
    modules = [m for m in result["modules"] if m["name"].startswith("A64Launch")]
    count = sum(m["counts"]["admitted"] for m in modules)
    if negative:
        result["negative"] = {}
        mutations = [
            ("discard_x", "Boundary", "0xaa1203e0", "0xaa1203ff", "x_read"),
            ("w_to_x", "Boundary", "0x2a1203e0", "0xaa1203e0", "w_read"),
            ("guard_reply", "RetagBoot", "reply (state x (s6 p)) 0",
             "reply (state x (s6 p)) 1", "requests"),
            ("fixed_x18", "PlatformRun", "(t.r 18 ≡ x)", "(t.r 18 ≡ 0x12345678)", "clean"),
        ]
        for label, module, old, new, target in mutations:
            path = src / f"{module}.antt"
            text = path.read_text(encoding="utf-8")
            if text.count(old) != 1:
                raise ValueError(f"cannot locate the launch mutation {label}")
            path.write_text(text.replace(old, new), encoding="utf-8")
            failed = expect_mismatch(src, f"A64Launch.{module}")
            path.write_text(text, encoding="utf-8")
            if failed != [target]:
                raise ValueError(f"wrong theorem failed for {label}: {failed}")
            result["negative"][label] = failed
    if report:
        publish(report, result)
    print(f"A64Launch: accepted {len(modules)} modules, {count} declarations, "
          "no axioms, holes or cached proof")


INITIAL_REQUIRED = {
    "A64Initial.Environment": {"Input", "seed", "Same", "Requests", "protect"},
    "A64Initial.Vectors": {"Command", "descriptor", "globals", "inputs", "seed", "fits",
                            "incoming", "copied", "recorded"},
    "A64Initial.StackPlan": {"fallback", "requested", "usable", "allocation", "bounds", "fits"},
    "A64Initial.Segment": {"attempt", "Checked", "sound"},
    "A64Initial.Boot": {"Requests", "Arguments", "Contents", "Audit", "Trace", "checked"},
    "A64Initial.Body": {"Located", "Reached", "halt"},
    "A64Initial.Outcome": {"prefix", "Finishes", "Uniform", "finish", "launch", "allowed"},
    "A64Initial.Closed": {"Check", "Invocation", "Extends", "sound"},
    "A64Initial.Loaded": {"Stable", "stable"},
    "A64Initial.LinuxView": {"every", "same", "BlockAt", "View", "sound"},
    "A64Initial.Linux": {"where_at", "mir", "Prefixes", "Certificate", "validate", "Check",
                          "Run", "sound", "Basis", "Standard", "standard"},
    "A64Initial.Profiles": {"args", "embedded_zero", "fallback", "soft_limit", "override",
                             "last", "malformed", "no_overlap", "round_up", "reserve"},
    "RattleGuarantees.Verified": set(),
    "RattleLinuxInputs.Inputs": set(),
    "RattleMachine.Statics": set(),
    "RattleMachine.Machine": set(),
}


def verify_initial(work, report, negative):
    src = project_files(PROJECT / "initial", work / "initial")
    result = check_tree(src, INITIAL_REQUIRED, ("nat", "char", "string"))
    modules = [m for m in result["modules"] if m["name"].startswith("A64Initial")]
    count = sum(m["counts"]["admitted"] for m in modules)
    if negative:
        path = src / "Profiles.antt"
        text = path.read_text(encoding="utf-8")
        result["negative"] = {}
        changes = [
            ("no_spare_byte", "0) ≡ 49\n", "0) ≡ 48\n", "args"),
            ("first_setting", "[ key, four ]", "[ four, key ]", "last"),
            ("no_rounding", "481) ≡ 496", "481) ≡ 481", "round_up"),
            ("missing_guard", "0x1d1f0", "0x191f0", "reserve"),
        ]
        for label, old, new, target in changes:
            if text.count(old) != 1:
                raise ValueError(f"cannot locate the profile mutation {label}")
            path.write_text(text.replace(old, new), encoding="utf-8")
            failed = expect_mismatch(src, "A64Initial.Profiles")
            path.write_text(text, encoding="utf-8")
            if failed != [target]:
                raise ValueError(f"wrong theorem failed for {label}: {failed}")
            result["negative"][label] = failed
    if report:
        publish(report, result)
    print(f"A64Initial: accepted {len(modules)} modules, {count} declarations, "
          "no axioms, holes or cached proof")


def verify_behavior(work, report, negative):
    from certificate import BEHAVIOR_NEEDED
    src = project_files(PROJECT / "behavior", work / "behavior")
    required = {
        **BEHAVIOR_NEEDED,
        "A64Behavior.Boundary": {"invisible", "readable", "writable", "store", "invalid",
                                 "thread_exit", "exit_group", "svc", "before", "at_exit"},
    }
    result = check_tree(src, required, ("nat", "char", "string"))
    modules = [m for m in result["modules"] if m["name"].startswith("A64Behavior")]
    count = sum(m["counts"]["admitted"] for m in modules)
    if negative:
        result["negative"] = {}
        changes = [
            ("unmapped", "Boundary", "known 0 ≡ 99", "known 0 ≡ 17", "invisible"),
            ("read_only", "Boundary", "known 8 ≡ 17", "known 8 ≡ 99", "readable"),
            ("write_permission", "Boundary", "false 0 1 8", "false 0 1 16", "store"),
            ("thread_exit", "Boundary", "(cpu 93)) ≡ crashed", "(cpu 93)) ≡ exited 93", "thread_exit"),
            ("exit_tick", "Boundary", "3 9 2 ≡ 0", "3 9 3 ≡ 0", "before"),
            ("wrong_exit_group", "Boundary", "Svc 0 (cpu 94)", "Svc 0 (cpu 93)", "exit_group"),
            ("wrong_status", "Observe", "(exited (s.r 0 % 256))", "(exited (suc (s.r 0 % 256)))", "timeline"),
            ("wrong_clock", "Agreement", "why.clock t,", "0,", "correct"),
            ("guard_length", "Protocol", "0x30000000 0x4000", "0x30000000 0x1000", "checked"),
        ]
        for label, module, old, new, target in changes:
            path = src / f"{module}.antt"
            text = path.read_text(encoding="utf-8")
            if text.count(old) != 1:
                raise ValueError(f"cannot locate the behavior mutation {label}")
            path.write_text(text.replace(old, new), encoding="utf-8")
            failed = expect_mismatch(src, f"A64Behavior.{module}")
            path.write_text(text, encoding="utf-8")
            if failed != [target]:
                raise ValueError(f"wrong theorem failed for {label}: {failed}")
            result["negative"][label] = failed
    if report:
        publish(report, result)
    print(f"A64Behavior: accepted {len(modules)} modules, {count} declarations, "
          "no axioms, holes or cached proof")


def verify_semantics(work, report, negative):
    src = project_files(PROJECT / "semantics", work / "semantics")
    result = check_tree(src, SEMANTICS_REQUIRED, ("nat", "char", "string"))
    modules = [m for m in result["modules"] if m["name"].startswith("A64Semantics")]
    count = sum(m["counts"]["admitted"] for m in modules)
    if negative:
        path = src / "Instruction.antt"
        text = path.read_text(encoding="utf-8")
        needle = "instr = little (code (widths p.src) p.subtract p.flags"
        if text.count(needle) != 1:
            raise ValueError("cannot locate the instruction selection definition")
        path.write_text(text.replace(needle, needle.replace("p.subtract", "false")), encoding="utf-8")
        failed = expect_mismatch(src, "A64Semantics.Issue")
        if failed != ["issue"]:
            raise ValueError("wrong theorem failed on replacing SUB by ADD")
        result["negative"] = {"sub_to_add": failed}
    if report:
        publish(report, result)
    print(f"A64Semantics: accepted {len(modules)} modules, {count} declarations, "
          "no axioms, holes or cached proof")


INSTANCE_CAPTION = "One verdict MIR file and one instruction from the corresponding PIE."


def literal_table(mir, instruction):
    return render_mir({"candidate": mir, "instruction": instruction}, INSTANCE_CAPTION)


CONSTANTS_REQUIRED = {
    "A64Constants": {"layout", "backed", "ranges", "instructions", "execute"},
    "A64Constants.Image": {"file", "length", "image"},
    "A64Constants.Requests": {"sites"},
}
CONSTANT_SITES = (
    (0xc02c, 6, 0), (0xc07c, 6, 0xffffffffffffffff), (0xc0cc, 6, 0x0123000000000000),
    (0xc11c, 6, 0x1234ffff5678ffff), (0xc16c, 6, 0xabcdeffedcba), (0xc1bc, 6, 0x0123456789abcdef),
    (0xc21c, 6, 0xff00ff00ff00ff00), (0xc26c, 6, 0x5555555555555555), (0xc2bc, 6, 0xf800000000000007),
)


def constant_site(spec):
    try:
        pc, register, value = (int(n, 0) for n in spec.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError("expected OFFSET,REGISTER,VALUE in decimal or 0x notation") from None
    if pc % 4 or not 0 <= pc < 1 << 64:
        raise argparse.ArgumentTypeError("expected a nonnegative, word-aligned virtual offset")
    if not 0 <= register < 31 or register == 18:
        raise argparse.ArgumentTypeError("use a general register in 0..30 other than Android's x18")
    if not 0 <= value < 1 << 64:
        raise argparse.ArgumentTypeError("expected a u64 constant")
    return pc, register, value


def constant_table(sites):
    rows = [
        "-- SPDX-License-Identifier: Apache-2.0",
        "-- Requested virtual offsets, X register indices and u64 values.",
        "from std.List use List, [], ◌∷◌",
        "from A64.ConstantSite use Site",
        "",
        "abbrev pub sites : List Site",
        "sites = [",
    ]
    rows += [",\n".join(f"    record {{ offset = {a:#x}; dest = {d}; expected = {x:#x} }}" for a, d, x in sites)
             + " ]"]
    return "\n".join(rows) + "\n"


def constant_input(elf, sites):
    # Provide at most four words per request. AnTT determines the count
    # and the opcode fields, and requires every used word to be in RX.
    if len(elf) < 0x1c8:
        raise ValueError("short program header table")
    start, = struct.unpack_from("<Q", elf, 24)
    data, = struct.unpack_from("<Q", elf, 64 + 3 * 56 + 16)
    ranges = tuple((pc, min(pc + 16, data)) for pc, _, _ in sites)
    if any(end <= a for a, end in ranges):
        raise ValueError("constant location beyond the executable segment")
    case = Case("constants", "arm64_constants", start, ranges, (), "")
    return case, words(elf, case)


def verify_constants(path, sites, work, report, negative):
    if report and report.exists() and path.samefile(report):
        raise ValueError("report must not replace an input")
    elf = path.read_bytes()
    case, code = constant_input(elf, sites)
    src = project_files(PROJECT / "constants", work / "proof-constants")
    table = render(code, case)
    requests = constant_table(sites)
    (src / "Image.antt").write_text(table, encoding="utf-8")
    (src / "Requests.antt").write_text(requests, encoding="utf-8")
    result = check_tree(src, CONSTANTS_REQUIRED)
    print(f"AnTT accepted {len(sites)} constant loads, their register effects and PC changes", flush=True)
    rejected = []
    if negative:
        # A non-initial MOVK and an ORR field, or a user-selected start.
        changes = [(0xc1c4, 32), (0xc21c, 1024)] if sites == CONSTANT_SITES else [(sites[0][0], 32)]
        for offset, xor in changes:
            changed = Image(code.size, dict(code.words))
            changed.words[offset] = (int.from_bytes(code.words[offset], "little") ^ xor).to_bytes(4, "little")
            (src / "Image.antt").write_text(render(changed, case), encoding="utf-8")
            failures = expect_mismatch(src, "A64Constants")
            if "instructions" not in failures:
                raise ValueError("expected the constant word check to fail")
            rejected.append(dict(offset=offset, xor=xor, failures=failures))
            print(f"AnTT rejected the changed instruction at {offset:#x} in A64Constants.instructions", flush=True)
    if report:
        result["arm64_constants"] = dict(
            entry=case.entry, sha256=hashlib.sha256(elf).hexdigest(), file_size=len(elf),
            requested=[dict(offset=a, register=d, value=hex(x)) for a, d, x in sites],
            read_windows=case.ranges, image_sha256=hashlib.sha256(table.encode()).hexdigest(),
            requests_sha256=hashlib.sha256(requests.encode()).hexdigest(), rejected_mutations=rejected,
        )
        publish(report, result)


def boot_input(elf, main):
    if len(elf) < 0x2a8 or main % 4 or not 0 <= main < len(elf) - 3:
        raise ValueError("invalid main offset or short header")
    start, = struct.unpack_from("<Q", elf, 24)
    if start % 4 or start + 0x4f4 > len(elf):
        raise ValueError("invalid startup location")
    ranges = ((start, start + 0xec), (start + 0xf0, start + 0x4f4), (main, main + 4))
    case = Case("boot", "", start, ranges, (), "")
    code = words(elf, case)
    size, = struct.unpack_from("<Q", elf, 0x208 + 5 * 8)
    return case, code, size // 24


def boot_image(case, code, main):
    # The generated file bank defaults to zero. Omit known zeros only
    # after reading all mapped input cells, including writable data.
    sparse = Image(code.size, {a: w for a, w in code.words.items() if w != bytes(4)})
    body = render(sparse, case)
    return body + f"\nabbrev pub target : ℕ\ntarget = {main:#x}\n"


BOOT_REQUIRED = {
    "A64Boot": {"relocated", "main_call", "entered", "patched", "untouched", "from_entry"},
    "A64Boot.Prepare": {"layout", "backed", "start", "reached", "block"},
    "A64Boot.Entries": {"records", "ascending", "checked", "apart", "table", "initial"},
    "A64Boot.Image": {"file", "length", "image", "target"},
}


def function_symbols(elf):
    """Read defined function names and bounds independently of opcodes."""
    if len(elf) < 64 or elf[:7] != b"\x7fELF\x02\x01\x01":
        raise ValueError("invalid ELF64 header")
    offset, = struct.unpack_from("<Q", elf, 40)
    stride, count = struct.unpack_from("<HH", elf, 58)
    if not count or offset < 64 or stride != 64 or offset + stride * count > len(elf):
        raise ValueError("no ordinary ELF section table (--case boot also accepts --main-offset)")

    def section(index):
        if index >= count:
            raise ValueError("invalid ELF section link")
        fields = struct.unpack_from("<IIQQQQIIQQ", elf, offset + stride * index)
        if fields[1] != 8 and fields[4] + fields[5] > len(elf):
            raise ValueError("ELF section extends past end of file")
        return fields

    for index in range(count):
        sym = section(index)
        if sym[1] != 2:  # SHT_SYMTAB
            continue
        names = section(sym[6])
        if names[1] != 3 or sym[9] != 24 or sym[5] % 24:
            raise ValueError("invalid ELF symbol or string table")
        for pos in range(sym[4], sym[4] + sym[5], 24):
            name, info, _, shndx, address, size = struct.unpack_from("<IBBHQQ", elf, pos)
            if not shndx or info & 15 != 2:  # defined STT_FUNC
                continue
            text = section(shndx)
            # This ELF profile has identity file offsets. A symbol merely
            # naming a valid RX address without belonging to an allocated,
            # executable, file-backed section is not an independent target.
            if (text[1] != 1 or text[2] & 7 != 6 or text[3] != text[4] or
                    address % 4 or not size or size % 4 or
                    not text[3] <= address < address + size <= text[3] + text[5]):
                raise ValueError("ELF function outside a file-backed executable section")
            if name >= names[5]:
                raise ValueError("symbol name outside string table")
            begin = names[4] + name
            end = elf.find(b"\0", begin, names[4] + names[5])
            if end < 0:
                raise ValueError("unterminated symbol name")
            label = elf[begin:end].decode("utf-8", "replace")
            yield label, address, size


def main_symbol(elf):
    """Read a main expectation independently of the instruction at the call."""
    entries = [(address, label) for label, address, _ in function_symbols(elf)
               if label == "main" or label.endswith("::main")]
    if len(entries) != 1:
        raise ValueError("expected one defined main symbol, provide --main-offset")
    return entries.pop()


def verify_boot(path, main, work, report, negative):
    """Verify the exact entry-to-main path. Does not execute the ELF."""
    if report and report.exists() and path.samefile(report):
        raise ValueError("report must not replace an input")
    elf = path.read_bytes()
    main, symbol = main_symbol(elf) if main is None else (main, None)
    case, code, n = boot_input(elf, main)
    src = project_files(PROJECT / "boot", work / "boot")
    table = boot_image(case, code, main)
    (src / "Image.antt").write_text(table, encoding="utf-8")
    result = check_tree(src, BOOT_REQUIRED)
    print(f"AnTT accepted entry {case.entry:#x} to main {main:#x}, {n} RELATIVE writes, "
          f"{240 + 9 * n} steps under the A64.Script responses", flush=True)
    rejected = []
    if negative:
        changes = [(case.entry + 0xd8, 1, "A64Boot", "main_call")]
        if n:
            changes.append((0x4000 + 24 * (n - 1) + 8, 1, "A64Boot.Entries", "records"))
        for offset, xor, module, theorem in changes:
            changed = Image(code.size, dict(code.words))
            changed.words[offset] = (int.from_bytes(code.words[offset], "little") ^ xor).to_bytes(4, "little")
            (src / "Image.antt").write_text(boot_image(case, changed, main), encoding="utf-8")
            failures = expect_mismatch(src, module)
            if theorem not in failures:
                raise ValueError(f"expected {module}.{theorem} to fail")
            rejected.append(dict(offset=offset, xor=xor, module=module, failures=failures))
            print(f"AnTT rejected byte change at {offset:#x} in {module}.{theorem}", flush=True)
    if report:
        data, size = struct.unpack_from("<Q8xQ", elf, 64 + 3 * 56 + 16)
        result["arm64_boot"] = dict(
            entry=case.entry, sha256=hashlib.sha256(elf).hexdigest(), file_size=len(elf),
            target=main, target_source="symtab" if symbol else "explicit", symbol=symbol,
            rela_count=n, rela_range=[0x4000, 0x4000 + 24 * n], data_range=[data, data + size],
            text_ranges=case.ranges, image_sha256=hashlib.sha256(table.encode()).hexdigest(),
            assumptions="A64.Script", steps_to_main=240 + 9 * n, theorem="A64Boot.from_entry",
            rejected_mutations=rejected,
        )
        publish(report, result)


def adapter_image(code, case, target, span):
    return (render(code, case) + f"\nabbrev pub target : ℕ\ntarget = {target:#x}\n"
            f"\nabbrev pub span : ℕ\nspan = {span}\n")


def adapter_input(elf):
    from runtime_calls import DISPATCH_NAMES, adapter_slots, resolve
    symbols = list(function_symbols(elf))
    target, sites = resolve(symbols, DISPATCH_NAMES)
    span, = (size for name, _, size in symbols if name == "__a64_compat")
    if span != 3192:
        raise ValueError("unexpected __a64_compat layout for this revision")
    entry, = struct.unpack_from("<Q", elf, 24)
    ranges = tuple((q["offset"], q["offset"] + q["span"]) for q in sites)
    case = Case("adapters", "", entry, (*ranges, (target, target + span)), (), "")
    return case, words(elf, case), target, span, sites, adapter_slots(sites)


def verify_adapters(path, work, report, negative):
    """Prove concrete wrapper-to-kernel routes in the full incremental ELF."""
    from runtime_calls import CONDITIONAL_NAMES, DISPATCH_NAMES, FCNTL_NAMES, ROUTE_NAMES, TABLES
    if report and report.exists() and path.samefile(report):
        raise ValueError("report must not replace an input")
    elf = path.read_bytes()
    case, code, target, span, sites, slots = adapter_input(elf)
    src = project_files(PROJECT / "adapters", work / "proof-adapters")
    table = adapter_image(code, case, target, span)
    (src / "Image.antt").write_text(table, encoding="utf-8")
    (src / "Slots.antt").write_text(slots, encoding="utf-8")
    routes = {"open_call" if name == "open" else name for name in ROUTE_NAMES}
    models = sorted({site["model"] for site in sites})
    required = {
        "A64Adapters": routes,
        "A64Adapters.Image": {"file", "image", "target", "length", "span"},
        "A64Adapters.Slots": {f"slot{k}" for k in range(len(sites))},
        "A64Adapters.Motion": {"layout", "backed", "instr", "response", "unwind", "stack"},
        "A64Adapters.Routes": routes | {"Route"},
        "A64Adapters.Switch": {f"model{n}" for n in models},
        "A64Adapters.Labels": {f"via_{name}" for name in DISPATCH_NAMES},
        "A64Adapters.Commands": set(FCNTL_NAMES) | {"epoll_ctl_add", "epoll_ctl_del", "epoll_ctl_mod"},
        "A64Adapters.FileBits": {"fields", "inverse", "agrees", "correct"},
        "A64Adapters.Fcntl": {n[6:] for n in FCNTL_NAMES} | {"apply", "flags", "output"},
        "A64Adapters.FileCalls": set(FCNTL_NAMES) | {"service", "Linked", "join"},
        "A64Adapters.Bridge": {"service", "Resumed", "Service"},
        "A64Adapters.Link": {"join", "Linked"},
        "A64Adapters.Branch": {"Runs", "decision", "Follows"},
        "A64Adapters.Closure": {"back_to", "restore"},
        "A64Adapters.Connect": {"join", "Linked"},
        "A64Adapters.Descriptors": {"ne32", "lt_one", "negative", "linked_dup2", "linked_epoll_create"},
        "A64Adapters.Control": {"epoll_ctl_add_null", "epoll_ctl_mod_null", "epoll_ctl_del"},
        "A64Adapters.Packed": {"layout", "untouched", "original", "word"},
        "A64Adapters.Transfer": {"transfer", "run", "permission"},
        "A64Adapters.Event": {"epoll_ctl_add", "epoll_ctl_mod"},
        "A64Adapters.Handoff": {"verify", "fields"},
        "A64Adapters.EventLink": {"epoll_ctl_add", "epoll_ctl_mod"},
        "A64Adapters.Sizes": {
            "openat2", "dup2", "stat", "lstat", "fstat", "newfstatat",
            "epoll_create", "epoll_ctl_add", "epoll_ctl_del", "epoll_ctl_mod", "time",
        },
        "A64Adapters.Cells": {"Valid", "transfer", "result"},
        "A64Adapters.Stat": {"convert_fields", "keep_frame", "permission"},
        "A64Adapters.StatPath": {"stat", "lstat", "fstat", "newfstatat"},
        "A64Adapters.Site": {"Linked", "join"},
        "A64Adapters.Returns": {"send"},
        "A64Adapters.StatLink": {"stat", "lstat", "fstat", "newfstatat"},
        "A64Adapters.Clock": {"time", "success", "negative"},
        "A64Adapters.ClockLink": {"verify", "linked_time"},
        "A64Adapters.Millis": {"quotient", "remain", "duration", "fraction", "sign", "pointer"},
        "A64Adapters.TimeOps": {"execute"},
        "A64Adapters.Poll": {"poll", "fields", "linked_poll"},
        "A64Adapters.Null": {
            "linked_utime", "linked_utimes", "linked_futimesat",
            "linked_select", "linked_openat2",
        },
        "A64Adapters.Times": {"nanos", "seconds", "keep", "start_ok", "end_ok"},
        "A64Adapters.Stamp": {"utime", "Target"},
        "A64Adapters.Micro": {"utimes", "futimesat"},
        "A64Adapters.TimeLink": {"linked_utime"},
        "A64Adapters.MicroLink": {"linked_utimes", "linked_futimesat"},
        "A64Adapters.SignedTime": {"positive", "negative", "fraction"},
        "A64Adapters.Select": {"select", "Trap"},
        "A64Adapters.SelectBack": {"select_return"},
        "A64Adapters.Timeval": {"layout", "keep", "read_write"},
        "A64Adapters.SelectReturn": {"restore", "Returned"},
        "A64Adapters.SelectLink": {"linked_select"},
    }
    bound = (*ROUTE_NAMES, *FCNTL_NAMES, *CONDITIONAL_NAMES)
    pending = [name for name in DISPATCH_NAMES if name not in bound]
    if (len(sites) != 53 or len(models) != 37 or len(set(bound)) != len(bound)
            or not set(bound).issubset(DISPATCH_NAMES)
            or set(pending) != {"openat2", "getdents", "epoll_wait", "epoll_pwait", "epoll_pwait2"}):
        raise ValueError("unreviewed compatibility coverage")
    result = check_tree(src, required, ["nat", "char", "string"])
    print(f"AnTT accepted {len(sites)} dispatches ({len(models)} models) in __a64_compat "
          f"at {target:#x}, {len(bound)} linked conditional returns "
          f"({len(routes)} simple, {len(FCNTL_NAMES)} fcntl, {len(CONDITIONAL_NAMES)} branching), "
          f"{len(pending)} covered separately by --case buffers", flush=True)
    rejected = []
    if negative:
        # Mutate actual bytes independently. The shared UBFIZ change must
        # spare unlink. The ORR change affects only successful F_GETFL.
        for rel, xor, module, *names in (
            (0x9e0, 32, "Routes", "pipe"),
            (0x654, 0xf0000, "Routes", "rmdir"),
            (0x700, 32, "Routes", "open_call"),
            (0x78c, 1, "Fcntl", "getfl"),
            (0x324, 32, "Switch", "model72"),
            (0x0b8, 4096, "Descriptors", "dup2"),           # LT -> GE
            (0xa34, 1, "Event", "add", "modify"),          # user data source
            (0x7c8, 1, "StatPath", "stat", "lstat", "fstat"),
            (0x8dc, 1, "Clock", "success"),
            (0xabc, 32, "Poll", "poll"),                   # scaled milliseconds
            (0xbfc, 1, "Micro", "utimes", "futimesat"),
            (0x93c, 1, "SelectBack", "select_return"),     # error condition
        ):
            offset = target + rel
            changed = Image(code.size, dict(code.words))
            word = int.from_bytes(code.words[offset], "little") ^ xor
            changed.words[offset] = word.to_bytes(4, "little")
            (src / "Image.antt").write_text(adapter_image(changed, case, target, span), encoding="utf-8")
            failures = expect_mismatch(src, f"A64Adapters.{module}")
            if set(failures) != set(names):
                raise ValueError(f"expected only {names} in {module} to fail, got {failures}")
            rejected.append(dict(offset=offset, xor=xor, module=module, failures=failures))
            print(f"AnTT rejected the change at {offset:#x} in {module}: {', '.join(names)}", flush=True)
    if report:
        result["arm64_adapters"] = dict(
            entry=case.entry, sha256=hashlib.sha256(elf).hexdigest(), file_size=len(elf),
            metadata_sha256=TABLES, sites=sites, target=target, span=span, load_bias=0x4000,
            dispatch_names=list(DISPATCH_NAMES), dispatch_models=models,
            routes=list(ROUTE_NAMES), fcntl_commands=list(FCNTL_NAMES),
            conditional_names=list(CONDITIONAL_NAMES), pending_returns=pending,
            image_sha256=hashlib.sha256(table.encode()).hexdigest(),
            slots_sha256=hashlib.sha256(slots.encode()).hexdigest(),
            rejected_mutations=rejected,
        )
        publish(report, result)


def verify_buffers(path, work, report, negative):
    """Check the five buffer conversions on the same input used by the adapter suite."""
    from runtime_calls import CONDITIONAL_NAMES, DISPATCH_NAMES, FCNTL_NAMES, ROUTE_NAMES, TABLES
    if report and report.exists() and path.samefile(report):
        raise ValueError("report must not replace an input")
    elf = path.read_bytes()
    case, code, target, span, sites, slots = adapter_input(elf)
    adapters = project_files(PROJECT / "adapters", work / "proof-adapters")
    src = project_files(PROJECT / "buffers", work / "proof-buffers", A64Adapters=adapters.parent)
    table = adapter_image(code, case, target, span)
    (adapters / "Image.antt").write_text(table, encoding="utf-8")
    (adapters / "Slots.antt").write_text(slots, encoding="utf-8")
    waits = {"epoll_wait", "epoll_pwait", "epoll_pwait2"}
    names = waits | {"openat2", "getdents"}
    others = {*ROUTE_NAMES, *FCNTL_NAMES, *CONDITIONAL_NAMES}
    if (len(sites) != 53 or len(others) != 48 or set(DISPATCH_NAMES) - others != names):
        raise ValueError("unexpected compatibility buffer coverage")
    required = {
        "A64Buffers.Count": {"guard", "size", "mmap_result", "error"},
        "A64Buffers.Alu": {"step"},
        "A64Buffers.Wait": waits | {"Request", "Start"},
        "A64Buffers.Allocation": waits | {"Route", "Waiting"},
        "A64Buffers.Bytes": {"Words", "Region", "keep", "bounded", "copied", "other_cell"},
        "A64Buffers.Pack": {"pack", "location"},
        "A64Buffers.Many": {"fields", "fits", "outside", "cells"},
        "A64Buffers.EventStep": waits | {"step", "Cycle"},
        "A64Buffers.EventLoop": {"move", "execute", "Completed"},
        "A64Buffers.Cleanup": waits | {"Cleanup"},
        "A64Buffers.WaitReply": waits | {"empty", "failed", "positive"},
        "A64Buffers.Release": {"stable", "finish"},
        "A64Buffers.Batch": {"describe", "Packed"},
        "A64Buffers.BatchLink": {"Verified", "verify"},
        "A64Buffers.WaitLink": waits | {"Verified", "verify"},
        "A64Buffers.Slide": {"copied", "cell", "words", "away"},
        "A64Buffers.ByteStep": {"step", "openat2", "getdents"},
        "A64Buffers.ByteLoop": {"execute", "extend", "shift"},
        "A64Buffers.HowGuard": {"openat2", "inside", "outside"},
        "A64Buffers.HowFields": {"step", "Fields", "openat2"},
        "A64Buffers.HowStack": {"contents", "stage", "openat2"},
        "A64Buffers.HowMap": {"bad", "good", "openat2"},
        "A64Buffers.HowBytes": {"Copied", "describe"},
        "A64Buffers.HowEnd": {"Released", "finish"},
        "A64Buffers.HowCopy": {"Sent", "send"},
        "A64Buffers.HowLink": {"Verified", "verify", "openat2"},
        "A64Buffers.DirRecord": {"layout", "cells", "outside"},
        "A64Buffers.DirGuard": {"compare", "decode", "check", "good", "bad"},
        "A64Buffers.DirName": {"prepare", "copy"},
        "A64Buffers.ByteCount": {"chain", "ticks"},
        "A64Buffers.DirTail": {"end_addr", "finish"},
        "A64Buffers.DirStep": {"step"},
        "A64Buffers.DirBatch": {"Entries", "Output", "prepend", "keep"},
        "A64Buffers.DirLoop": {"Traversed", "execute"},
        "A64Buffers.DirCall": {"Route", "getdents"},
        "A64Buffers.DirEnd": {"success", "failure"},
        "A64Buffers.DirLink": {"Verified", "verify", "getdents"},
    }
    result = check_tree(src, required, ["nat", "char", "string"])
    print(f"AnTT accepted {len(names)} linked buffer paths at {target:#x}: "
          f"{', '.join(sorted(names))}", flush=True)
    rejected = []
    if negative:
        # Each isolated edit must be rejected by the specific declaration
        # for that loop, header or vector transfer, not by a parser error.
        for rel, xor, module, name in (
            (0x178, 1, "EventStep", "epoll_wait"),      # STUR W12 -> W13
            (0x864, 32, "HowFields", "openat2"),       # LDUR Q0 base register
            (0xc20, 1, "ByteStep", "openat2"),         # extension source byte
            (0x3a4, 1, "ByteStep", "getdents"),        # filename source byte
            (0x384, 1, "DirGuard", "compare"),         # B.HI -> B.LS
        ):
            offset = target + rel
            changed = Image(code.size, dict(code.words))
            word = int.from_bytes(code.words[offset], "little") ^ xor
            changed.words[offset] = word.to_bytes(4, "little")
            image = adapter_image(changed, case, target, span)
            (adapters / "Image.antt").write_text(image, encoding="utf-8")
            failures = expect_mismatch(src, f"A64Buffers.{module}")
            if failures != [name]:
                raise ValueError(f"expected only {name} in {module} to fail, got {failures}")
            rejected.append(dict(offset=offset, xor=xor, module=module, failures=failures))
            print(f"AnTT rejected the change at {offset:#x} in {module}: {name}", flush=True)
    if report:
        result["arm64_buffers"] = dict(
            entry=case.entry, sha256=hashlib.sha256(elf).hexdigest(), file_size=len(elf),
            metadata_sha256=TABLES, sites=sites, target=target, span=span, load_bias=0x4000,
            buffer_names=sorted(names),
            image_sha256=hashlib.sha256(table.encode()).hexdigest(),
            slots_sha256=hashlib.sha256(slots.encode()).hexdigest(),
            rejected_mutations=rejected,
        )
        publish(report, result)


CALL_REQUIRED = {
    "A64Calls": {"layout", "backed", "ranges", "instructions", "wrappers"},
    "A64Calls.Arguments": {"decode_mov", "skip", "extend", "narrow"},
    "A64Calls.Direct": {"words", "possible", "tail", "size", "all_masks"},
    "A64Calls.Compat": {"size", "invoke", "registers", "checked_call", "checked_prefix"},
    "A64Calls.Stack": {"access", "stored", "outside", "unaltered"},
    "A64Calls.Frame": {"step", "run", "length"},
    "A64Calls.Spill": {"opening", "contents", "absolute"},
    "A64Calls.Restore": {"closing", "loaded", "vectors", "scalars", "preserved"},
    "A64Calls.Slices": {"cut", "from_bytes", "opening", "closing"},
    "A64Calls.Dispatch": {"split", "possible", "deliver", "execute"},
    "A64Calls.Sites": {"bind", "all"},
    "A64Calls.Image": {"file", "length", "image"},
    "A64Calls.Requests": {"sites", "target"},
}


def verify_calls(path, selected, work, report, negative):
    from runtime_calls import COMPAT, TABLES, mutations, requests, resolve
    if report and report.exists() and path.samefile(report):
        raise ValueError("report must not replace an input")
    elf = path.read_bytes()
    target, sites = resolve(function_symbols(elf), selected)
    entry, = struct.unpack_from("<Q", elf, 24)
    ranges = tuple((q["offset"], q["offset"] + q["span"]) for q in sites)
    case = Case("syscalls", "", entry, ranges, (), "")
    image = words(elf, case)
    source = project_files(PROJECT / "syscalls", work / "proof-syscalls")
    table = render(image, case)
    params = requests(target, sites)
    (source / "Image.antt").write_text(table, encoding="utf-8")
    (source / "Requests.antt").write_text(params, encoding="utf-8")
    result = check_tree(source, CALL_REQUIRED)
    compat = sum(q["number"] == COMPAT for q in sites)
    count = sum(q["span"] // 4 for q in sites)
    print(f"AnTT accepted {len(sites) - compat} direct wrappers, {compat} adapter calls, "
          f"{count} instruction positions", flush=True)
    rejected = []
    if negative:
        for offset, xor, reason in mutations(sites):
            changed = Image(image.size, dict(image.words))
            word = int.from_bytes(image.words[offset], "little") ^ xor
            changed.words[offset] = word.to_bytes(4, "little")
            (source / "Image.antt").write_text(render(changed, case), encoding="utf-8")
            failures = expect_mismatch(source, "A64Calls")
            if "instructions" not in failures:
                raise ValueError("expected the syscall instruction check to fail")
            rejected.append(dict(offset=offset, xor=xor, reason=reason, failures=failures))
            print(f"AnTT rejected changed {reason} at {offset:#x} in A64Calls.instructions", flush=True)
    if report:
        result["arm64_syscalls"] = dict(
            entry=entry, sha256=hashlib.sha256(elf).hexdigest(), file_size=len(elf),
            metadata_sha256=TABLES, whole_catalog=not selected, sites=sites,
            direct=len(sites) - compat, compat=compat, compat_target=target if compat else None,
            instruction_words=count, image_sha256=hashlib.sha256(table.encode()).hexdigest(),
            requests_sha256=hashlib.sha256(params.encode()).hexdigest(),
            rejected_mutations=rejected,
        )
        publish(report, result)


STARTUP_REQUIRED = {
    "A64Startup": {"layout", "backed", "launcher", "helper", "traps",
                   "launcher_step", "helper_step", "call_helper", "after_main"},
    "A64Startup.Image": {"file", "length", "image"},
}


def verify_startup(path, work, report, negative):
    """Instantiate the register and exit proofs on a Rattle application."""
    if report and report.exists() and path.samefile(report):
        raise ValueError("report must not replace an input")
    elf = path.read_bytes()
    if len(elf) < 64:
        raise ValueError("short ELF header")
    start, = struct.unpack_from("<Q", elf, 24)
    if start % 4 or start + 0x4f4 > len(elf):
        raise ValueError("invalid startup location")
    ranges = ((start, start + 0xec), (start + 0xf0, start + 0x4f4))
    case = Case("startup", "", start, ranges, (), "")
    code = words(elf, case)
    src = project_files(PROJECT / "startup", work / "startup")
    table = render(code, case)
    (src / "Image.antt").write_text(table, encoding="utf-8")
    result = check_tree(src, STARTUP_REQUIRED)
    print(f"AnTT accepted 316 startup instruction sites at entry {start:#x}, x18 and the exit ABI")
    rejected = []
    if negative:
        # Former backend's LDRB W18,[X15]. This changes the helper only.
        offset = start + 0xf0
        code.words[offset] = (0x394001f2).to_bytes(4, "little")
        (src / "Image.antt").write_text(render(code, case), encoding="utf-8")
        failures = expect_mismatch(src, "A64Startup")
        if "helper" not in failures:
            raise ValueError("expected x18 violation in helper")
        rejected.append(dict(offset=offset, replacement=0x394001f2, failures=failures))
        print("AnTT rejected LDRB W18,[X15] in the actual helper slice")
    if report:
        result["arm64_startup"] = dict(
            entry=start, sha256=hashlib.sha256(elf).hexdigest(), file_size=len(elf),
            instruction_words=316, text_ranges=ranges, rejected_mutations=rejected,
            antt_image_sha256=hashlib.sha256(table.encode()).hexdigest(),
        )
        publish(report, result)


def check_types():
    from mir_types import declarations
    if (BRIDGE / "types/src/Lib.antt").read_text(encoding="utf-8") != declarations():
        raise ValueError("standalone Rattle.mir.types does not match compiler/mir/src")


def fixed_template(work, case, code, slots):
    """The proof patches exactly the given words, before ELF mapping."""
    restored = Image(code.size, dict(code.words))
    for offset, original in slots.items():
        if offset not in code.words:
            raise ValueError(f"missing variable word at {offset:#x}")
        restored.words[offset] = original.to_bytes(4, "little")
    reviewed = (PROJECT / "src" / case.image).read_text(encoding="utf-8")
    if render(restored, case) != reviewed:
        raise ValueError(f"{case.name} ELF differs outside permitted words in the reviewed slice")
    machine = project_files(PROJECT, work / "proofs")
    (machine / case.image).write_text(reviewed, encoding="utf-8")
    src = project_files(BRIDGE, work / "refinement", A64=machine.parent)
    return machine, src, restored


def verify_literal(path, mir_path, work, report, negative):
    """Check the u8 family from ELF entry and also at the final BL."""
    if report and report.exists() and (path.samefile(report) or mir_path.samefile(report)):
        raise ValueError("report must not replace an input")
    if mir_path.stat().st_size != 126:
        raise ValueError("expected the 126-byte verdict --mir file of arm64_contract")
    check_types()
    case = CASES["contract"]
    elf, mir = path.read_bytes(), mir_path.read_bytes()
    code = words(elf, case)
    # Canonical template uses MOVZ x6,#7. ByteRun.patched overwrites this
    # file slot with the four observed bytes before the first fetch.
    machine, src, restored = fixed_template(work, case, code, {0xc02c: 0xd28000e6})
    candidate = src / "Candidate.antt"
    inst = code.words[0xc02c]
    table = literal_table(mir, inst)
    candidate.write_text(table, encoding="utf-8")
    result = check_tree(src, MIR_REQUIRED, ["nat", "char", "string"])
    print(f"AnTT accepted u8 result {mir[80]} from MIR and ARM64 (entry to exit_group in 264 steps under the stated replies, plus BL and stack trap)")
    rejected = []
    if negative:
        changed = bytes([inst[0] ^ 32]) + inst[1:]
        candidate.write_text(literal_table(mir, changed), encoding="utf-8")
        failures = expect_mismatch(src, "Arm64Proof.Instance")
        if "exact_word" not in failures:
            raise ValueError("literal disagreement did not break exact_word")
        rejected.append({"offset": 0xc02c, "xor": 32, "failures": failures})
        print("AnTT rejected mismatched MIR and ELF in Arm64Proof.Instance.exact_word")
        candidate.write_text(table, encoding="utf-8")
        # Change the immediate of the first supervisor call from 0 to 1.
        site = 0xc1ac
        altered = Image(restored.size, dict(restored.words))
        altered.words[site] = (int.from_bytes(restored.words[site], "little") ^ 32).to_bytes(4, "little")
        (machine / case.image).write_text(render(altered, case), encoding="utf-8")
        failures = expect_mismatch(machine, "A64.ByteRun")
        if "boot" not in failures:
            raise ValueError("the first syscall change did not break the startup theorem")
        rejected.append({"offset": site, "xor": 32, "module": "A64.ByteRun", "failures": failures})
        print("AnTT rejected a changed prlimit64 trap in A64.ByteRun.boot")
    if report:
        result["arm64_literal"] = dict(
            value=mir[80], elf_sha256=hashlib.sha256(elf).hexdigest(),
            mir_sha256=hashlib.sha256(mir).hexdigest(), mir_record=[43, 91],
            word_at=0xc02c, word_bytes=inst.hex(), text_ranges=case.ranges,
            candidate_sha256=hashlib.sha256(table.encode()).hexdigest(),
            process=dict(entry=case.entry, steps_to_svc=264, syscall_steps=[50, 14, 52, 67, 13, 11],
                         after_guard_steps=57, assumptions="A64.Script", theorem="Arm64Proof.Instance.from_entry"),
            starts_at=0xc128, steps_to_svc=16, steps_to_brk=8, rejected_mutations=rejected,
        )
        publish(report, result)


SELECTION_CAPTION = "An actual minimum verdict file and its five caller instructions in address order."
# MOVZ X0,#7 / MOVZ X1,#10 / CMP X6,#7 / MOVZ X6,#7 / MOVZ X6,#1
SELECTION_SITES = {0xc0bc: 0xd28000e0, 0xc0c0: 0xd2800141, 0xc0d0: 0xf1001cdf,
                   0xc0f4: 0xd28000e6, 0xc100: 0xd2800026}


def selection_table(mir, code):
    return render_mir({"contents": mir, "instructions": b"".join(code.words[k] for k in SELECTION_SITES)},
                      SELECTION_CAPTION)


def verify_selection(path, mir_path, work, report, negative):
    """Check a complete minimum caller with freshly supplied operands."""
    if report and report.exists() and (path.samefile(report) or mir_path.samefile(report)):
        raise ValueError("report must not replace an input")
    if mir_path.stat().st_size != 312:
        raise ValueError("expected the 312-byte verdict --mir file of arm64_min")
    check_types()
    case = CASES["minimum"]
    elf, mir = path.read_bytes(), mir_path.read_bytes()
    code = words(elf, case)
    _, src, _ = fixed_template(work, case, code, SELECTION_SITES)
    candidate = src / "SelectionBytes.antt"
    table = selection_table(mir, code)
    candidate.write_text(table, encoding="utf-8")
    result = check_tree(src, MIR_REQUIRED, ["nat", "char", "string"])

    # For display only. The checked theorem obtains the operands on its
    # own, using read_le w64. No expected exit code is passed to AnTT.
    x, y, k, yes, no = (struct.unpack_from("<Q", mir, start)[0] for start in (195, 206, 225, 247, 266))
    hit = min(x, y) == k
    value = yes if hit else no
    steps = 312 + 2 * (x < y) + 2 * hit
    print(f"AnTT accepted minimum({x}, {y}) = {min(x, y)}, test == {k}, "
          f"exit_group({value}) in {steps} steps under the A64.Script responses", flush=True)
    rejected = []
    if negative:
        module = "Arm64Proof.SelectionInstance"
        # The non-taken branch must also have the right return literal.
        site = 0xc100 if hit else 0xc0f4
        altered = Image(code.size, dict(code.words))
        altered.words[site] = (int.from_bytes(code.words[site], "little") ^ 32).to_bytes(4, "little")
        candidate.write_text(selection_table(mir, altered), encoding="utf-8")
        failures = expect_mismatch(src, module)
        if "exact_words" not in failures:
            raise ValueError("unexecuted arm did not break the five-word correspondence")
        rejected.append(dict(input="elf", offset=site, xor=32, module=module, failures=failures))
        print(f"AnTT rejected the changed untaken arm at {site:#x} in {module}.exact_words", flush=True)
        # Mutate the MIR comparison operand alone, keeping it within u12.
        changed = bytearray(mir)
        changed[225] ^= 1
        candidate.write_text(selection_table(changed, code), encoding="utf-8")
        failures = expect_mismatch(src, module)
        if "exact_words" not in failures:
            raise ValueError("MIR comparison change did not break the correspondence")
        rejected.append(dict(input="mir", offset=225, xor=1, module=module, failures=failures))
        print(f"AnTT rejected a changed MIR test constant in {module}.exact_words", flush=True)
    if report:
        result["arm64_selection"] = dict(
            entry=case.entry, elf_sha256=hashlib.sha256(elf).hexdigest(),
            mir_sha256=hashlib.sha256(mir).hexdigest(), mir_records=[[41, 117], [141, 277]],
            word_bytes={hex(k): code.words[k].hex() for k in SELECTION_SITES}, text_ranges=case.ranges,
            candidate_sha256=hashlib.sha256(table.encode()).hexdigest(),
            theorem="Arm64Proof.SelectionInstance.from_entry", assumptions="A64.Script",
            arguments=[x, y], compare=k, arms=[yes, no], returned=min(x, y), exit_status=value,
            steps_to_svc=steps, rejected_mutations=rejected,
        )
        publish(report, result)


def publish(report, result):
    with tempfile.TemporaryDirectory(dir=report.parent) as output_dir:
        temporary = Path(output_dir) / "report.json"
        temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(report)


def checked_mir(root, mir_dir, crate_dir, report, negative):
    # Mount the SAME scratch ELF images used by the machine checker.
    # Type declarations are extracted from Rattle source, never from input MIR.
    check_types()
    src = project_files(BRIDGE, root / "refinement", A64=root)
    tables, metadata = {}, {}

    def read(path, key, length=None, start=0, end=None):
        if report and report.exists() and path.samefile(report):
            raise ValueError("report and MIR paths must differ")
        if length is not None and path.stat().st_size != length:
            raise ValueError(f"unexpected size for {path}, expected {length}")
        raw = path.read_bytes()
        if end is not None and len(raw) < end:
            raise ValueError(f"short MIR file: {path}")
        data = raw[start:end]
        metadata[key] = dict(file=path.name, file_sha256=hashlib.sha256(raw).hexdigest(),
                             range=[start, start + len(data)], sha256=hashlib.sha256(data).hexdigest())
        return data

    if mir_dir:
        tables["Images"] = (MIR_CAPTION, {
            "contract": read(mir_dir / "main.mir", "contract", 126),
            "minimum": read(mir_dir / "minimum" / "main.mir", "minimum", 312),
        })
    if crate_dir:
        tables["CoreImages"] = (CORE_CAPTION, {
            key: read(crate_dir / name, key, start=a, end=b)
            for key, (name, a, b) in CORE_RECORDS.items()
        })
    for name, (caption, data) in tables.items():
        (src / (name + ".antt")).write_text(render_mir(data, caption), encoding="utf-8")

    checked = check_tree(src, MIR_REQUIRED, ["nat", "char", "string"])
    for name in tables:
        path = src / (name + ".antt")
        if path.read_bytes() != (BRIDGE / "src" / path.name).read_bytes():
            raise ValueError(f"checked {name} differs from reviewed MIR bytes")
    print(f"AnTT accepted {checked['sums']['admitted']} refinement declarations, native nat/char/string")
    for name in ("Images", "CoreImages"):
        print(f"{name}: " + ("external MIR" if name in tables else "checked-in MIR"), flush=True)
    rejected = []
    if negative:
        # Mutate after file ingestion. Require the precise source-level
        # equality to break in AnTT, not a checksum or parser rejection.
        for name, key, index, xor, module, theorem in (
            ("Images", "minimum", 84, 2, "Arm64Proof.Bodies", "branches"),   # lt -> eq
            ("CoreImages", "methods", 114, 1, "Arm64Proof.Core", "implementation"),  # add -> sub
        ):
            if name not in tables:
                continue
            caption, blobs = tables[name]
            changed = bytearray(blobs[key])
            changed[index] ^= xor
            path = src / (name + ".antt")
            path.write_text(render_mir({**blobs, key: changed}, caption), encoding="utf-8")
            failures = expect_mismatch(src, module)
            if theorem not in failures:
                raise ValueError(f"expected {module}.{theorem} to fail")
            path.write_text(render_mir(blobs, caption), encoding="utf-8")
            offset = metadata[key]["range"][0] + index
            rejected.append(dict(case=key, offset=offset, xor=xor, module=module, failures=failures))
            print(f"AnTT rejected {key} MIR change at byte {offset} in {module}.{theorem}", flush=True)
    checked["mir_binding"] = {"external": metadata, "rejected_mutations": rejected}
    return checked


def build(case, work, sdk):
    compiler = os.environ.get("RATTLE_COMPILER", str(sdk / "bin/rattle") if sdk else "rattle")
    path = work / case.name
    source = Path("tests/arm64_elf") / case.name / "src/main.rt"
    command = [compiler, "build", "--unproved", "--crate-name", case.crate,
               "--target", "aarch64-android", "--threads", "1", "--output", str(path)]
    if case.name == "syscalls":
        # Only an incremental link retains every runtime wrapper, even for
        # the tiny contract program. EOF requests exactly the initial build.
        command.append("--incremental")
        source = Path("tests/arm64_elf/contract/src/main.rt")
    crate = f"{case.crate}={source}"
    if case.name == "wide":
        sdk = sdk or Path(shutil.which(compiler) or compiler).resolve().parent.parent
        libs = ["core", "os", "access", "heap", "global", "alloc", "std"]
        command.extend(["--library-crates", ",".join(libs)])
        for lib in libs:
            interface = sdk / "lib" / f"{lib}.rti"
            if not interface.is_file():
                raise ValueError(f"missing {interface}, specify --sdk or --elf")
            command.append(f"{lib}={interface}")
        crate += ",core,std"
    subprocess.run([*command, crate], check=True, stdin=subprocess.DEVNULL,
                   env=dict(os.environ, RATTLE_STACK_BYTES="67108864"))
    if not path.is_file():
        raise ValueError(f"build did not produce {case.name}")
    return path


def verify(inputs, work, report=None, negative=False, mir_dir=None, crate_dir=None,
           refinement=False, negative_mir=False):
    # Only the selected byte tables are regenerated. All theorem text
    # stays unchanged, including when checking deliberate mutations.
    root = work / "proofs"
    src = project_files(PROJECT, root)
    images, binding = {}, {}
    for case, path in inputs.items():
        if report and report.exists() and path.samefile(report):
            raise ValueError("report and ELF paths must differ")
        elf = path.read_bytes()
        code = images[case] = words(elf, case)
        text = render(code, case)
        (src / case.image).write_text(text, encoding="utf-8")
        count = sum((hi - lo) // 4 for lo, hi in case.ranges)
        digest = hashlib.sha256(elf).hexdigest()
        print(f"{case.name} ELF SHA-256 {digest}, {count} instruction words", flush=True)
        binding[case.name] = dict(sha256=digest, file_size=len(elf), entry=case.entry,
                                  text_ranges=case.ranges, instruction_words=count,
                                  rx_tables=WIDE_TABLES if case.name == "wide" else (),
                                  antt_image_sha256=hashlib.sha256(text.encode()).hexdigest())
    result = check_tree(src)
    for case in images:
        if (src / case.image).read_bytes() != (PROJECT / "src" / case.image).read_bytes():
            raise ValueError(f"checked {case.name} image differs from the reviewed slice")
    print(f"AnTT accepted {result['sums']['admitted']} project declarations, no axioms, holes or cache; native nat")
    print("ELF inputs checked this run: " + ", ".join(binding))
    for case in images:
        print(f"{case.crate}: {case.result}", flush=True)
    if refinement:
        result["arm64_refinement"] = checked_mir(root, mir_dir, crate_dir, report, negative or negative_mir)
    rejected = []
    if negative:
        for case, code in images.items():
            for pc, delta, module in case.mutations:
                # Recheck below the ELF reader. A parser error isn't a pass.
                changed = Image(code.size, dict(code.words))
                raw = int.from_bytes(code.words[pc], "little")
                changed.words[pc] = (raw ^ delta).to_bytes(4, "little")
                (src / case.image).write_text(render(changed, case), encoding="utf-8")
                failures = expect_mismatch(src, module)
                rejected.append(dict(case=case.name, offset=pc, xor=delta, module=module, failures=failures))
                print(f"AnTT rejected {case.name} change at {pc:#06x} in {module}", flush=True)
            (src / case.image).write_text(render(code, case), encoding="utf-8")
    if report:
        # Publish a positive report only after every requested check passes.
        result["arm64_binding"] = {"images": binding, "rejected_mutations": rejected}
        publish(report, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=[*CASES, "checked", "process", "chain", "layout", *AUTOMATIC, *SCALARS, "semantics", "lowering", "launch", "initial", "behavior", "startup", "boot", "literal", "selection", "constants", "syscalls", "adapters", "buffers", "contracts", "all"], default="contract",
                        help="replay checked builds or construct process or all-input call chain proofs, check ELF page isolation, x18 independence, Linux inputs, allocation and stack lowering, an ELF, startup, entry to main, literal, selection, constant loads, syscall wrappers, compatibility adapters, buffer conversions, both contracts, or all three main examples")
    inputs_group = parser.add_mutually_exclusive_group()
    inputs_group.add_argument("--elf", type=Path, help="read this already built PIE, never execute it")
    inputs_group.add_argument("--elf-dir", type=Path, help="read PIEs named contract, minimum, wide")
    inputs_group.add_argument("--sdk", type=Path, help="build from the ARM64 SDK (bin/rattle and lib/)")
    parser.add_argument("--literal-mir", type=Path, help="verdict --mir file for --case literal --elf PIE")
    parser.add_argument("--call-site", type=lambda x: int(x, 0),
                        help="ELF address of the direct BL when multiple calls exist, for invoke, forward or forward-total")
    parser.add_argument("--symbol", help="exact defined ELF function name for automatic integer proofs")
    parser.add_argument("--caller-id", type=lambda x: int(x, 0), help="verdict MIR item ID of the caller for forward or forward-total")
    parser.add_argument("--function-id", type=lambda x: int(x, 0), help="verdict MIR item ID for automatic integer proofs")
    parser.add_argument("--checked-mir", type=Path, help="verdict --mir of this checked executable")
    parser.add_argument("--invocation", type=Path,
                        help="add a process or chain proof for argv, envp and an optional stack_limit_bytes in JSON")
    parser.add_argument("--certificate", type=Path, help="also demand a byte-identical compiler certificate")
    parser.add_argument("--selection-mir", type=Path, help="verdict --mir file for --case selection --elf PIE")
    parser.add_argument("--main-offset", type=lambda n: int(n, 0),
                        help="pin --case boot to this virtual offset instead of reading the main symbol")
    parser.add_argument("--load", type=constant_site, action="append", metavar="OFFSET,REG,VALUE",
                        help="verify this X-register materialization with --case constants --elf (repeatable)")
    parser.add_argument("--call", action="append", metavar="NAME",
                        help="limit --case syscalls to a named runtime wrapper (repeatable, default all)")
    parser.add_argument("--mir-dir", type=Path,
                        help="bind verdict outputs main.mir and minimum/main.mir (contracts or all)")
    parser.add_argument("--crate-mir-dir", type=Path,
                        help="bind SDK core.mir and wide.mir function records (all)")
    parser.add_argument("--negative-mir", action="store_true", help="mutate only the supplied MIR inputs")
    parser.add_argument("--report", type=Path, help="write the AnTT JSON report plus ELF bindings")
    parser.add_argument("--negative", action="store_true", help="also check deliberate byte changes")
    args = parser.parse_args()
    refinement = args.case in ("contracts", "all")
    if args.invocation and args.case not in ("process", "chain"):
        parser.error("--invocation requires --case process or chain")
    if args.call and args.case != "syscalls":
        parser.error("--call requires --case syscalls")
    if args.main_offset is not None and args.case != "boot":
        parser.error("--main-offset requires --case boot")
    if args.load and (args.case != "constants" or not args.elf):
        parser.error("--load requires --case constants --elf")
    if args.mir_dir and not refinement:
        parser.error("--mir-dir requires --case contracts or all")
    if args.crate_mir_dir and args.case != "all":
        parser.error("--crate-mir-dir requires --case all")
    if args.negative_mir and not (args.mir_dir or args.crate_mir_dir):
        parser.error("--negative-mir requires a MIR input directory")
    if refinement and args.elf:
        parser.error("--elf requires a single case")
    if args.selection_mir and args.case != "selection":
        parser.error("--selection-mir requires --case selection")
    if args.caller_id is not None and args.case not in ("forward", "forward-total"):
        parser.error("--caller-id requires --case forward or forward-total")
    if args.call_site is not None and args.case not in ("invoke", "forward", "forward-total"):
        parser.error("--call-site requires --case invoke, forward or forward-total")
    if (args.symbol is not None or args.function_id is not None) and args.case not in AUTOMATIC:
        parser.error("--symbol and --function-id require an automatic integer proof")
    if args.case in SCALARS or args.case in AUTOMATIC:
        if not args.elf or not args.checked_mir or args.certificate or args.literal_mir:
            parser.error(f"--case {args.case} needs --elf and --checked-mir")
        with tempfile.TemporaryDirectory() as tmp:
            verify_integer(args.case, args.elf, args.checked_mir, Path(tmp), args.report, args.negative,
                           args.symbol, args.function_id, args.call_site, args.caller_id)
        return
    if args.case == "layout":
        if not args.elf or args.checked_mir or args.certificate or args.literal_mir:
            parser.error("--case layout requires --elf alone")
        from layout_proof import verify as verify_layout
        with tempfile.TemporaryDirectory() as tmp:
            verify_layout(args.elf, Path(tmp), args.report, args.negative, check_tree, expect_mismatch, publish)
        return
    if args.case in ("checked", "process", "chain"):
        if not args.elf or not args.checked_mir or args.literal_mir:
            parser.error(f"--case {args.case} requires --elf and --checked-mir")
        from certificate import replay
        with tempfile.TemporaryDirectory() as tmp:
            replay(args.elf, args.checked_mir, args.certificate, Path(tmp), args.report,
                   args.negative, check_tree, expect_mismatch, mode="replay" if args.case == "checked" else args.case,
                   invocation=args.invocation)
        return
    if args.checked_mir or args.certificate:
        parser.error("--checked-mir and --certificate require --case checked, process or chain")
    if args.case in ("lowering", "semantics", "launch", "initial", "behavior"):
        if args.elf or args.sdk or args.elf_dir or args.literal_mir:
            parser.error("this proof uses no input executable")
        with tempfile.TemporaryDirectory() as tmp:
            verify_case = {"lowering": verify_lowering, "semantics": verify_semantics,
                           "launch": verify_launch, "initial": verify_initial,
                           "behavior": verify_behavior}[args.case]
            verify_case(Path(tmp), args.report, args.negative)
        return
    if args.case == "literal":
        if not args.literal_mir or not args.elf:
            parser.error("--case literal requires --elf and --literal-mir")
        with tempfile.TemporaryDirectory() as tmp:
            verify_literal(args.elf, args.literal_mir, Path(tmp), args.report, args.negative)
        return
    if args.literal_mir:
        parser.error("--literal-mir requires --case literal")
    if args.case == "selection":
        if not args.selection_mir or not args.elf:
            parser.error("--case selection requires --elf and --selection-mir")
        with tempfile.TemporaryDirectory() as tmp:
            verify_selection(args.elf, args.selection_mir, Path(tmp), args.report, args.negative)
        return
    if args.case == "boot":
        if not args.elf:
            parser.error("--case boot requires --elf")
        with tempfile.TemporaryDirectory() as tmp:
            verify_boot(args.elf, args.main_offset, Path(tmp), args.report, args.negative)
        return
    if args.case == "startup":
        if not args.elf:
            parser.error("--case startup requires --elf")
        with tempfile.TemporaryDirectory() as tmp:
            verify_startup(args.elf, Path(tmp), args.report, args.negative)
        return
    if args.sdk and (args.sdk / "bin/antt").is_file():
        os.environ.setdefault("ANTT", str((args.sdk / "bin/antt").resolve()))
    if args.case in ("syscalls", "adapters", "buffers"):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            case = Case("syscalls", "arm64_contract", 0, (), (), "")
            path = args.elf_dir / "syscalls" if args.elf_dir else args.elf or build(case, work, args.sdk)
            if args.case == "buffers":
                verify_buffers(path, work, args.report, args.negative)
            elif args.case == "adapters":
                verify_adapters(path, work, args.report, args.negative)
            else:
                verify_calls(path, args.call, work, args.report, args.negative)
        return
    if args.case == "constants":
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            case = Case("constants", "arm64_constants", 0, (), (), "")
            path = args.elf_dir / "constants" if args.elf_dir else args.elf or build(case, work, args.sdk)
            verify_constants(path, args.load or CONSTANT_SITES, work, args.report, args.negative)
        return
    cases = CASES.values() if refinement else [CASES[args.case]]
    if args.case == "contracts":
        cases = [CASES["contract"], CASES["minimum"]]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        if args.elf_dir:
            inputs = {case: args.elf_dir / case.name for case in cases}
        elif args.case == "contracts" and args.mir_dir and not args.sdk:
            inputs = {CASES["contract"]: args.mir_dir / "contract-exe",
                      CASES["minimum"]: args.mir_dir / "minimum" / "contract-exe"}
        else:
            inputs = {case: args.elf or build(case, work, args.sdk) for case in cases}
        verify(inputs, work, args.report, args.negative, args.mir_dir, args.crate_mir_dir,
               refinement, args.negative_mir)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"machine check: {exc}")
