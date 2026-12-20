#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bind the A64 AnTT theorem to file-backed instructions from the Rattle ELF.

This program reads the load map, not a disassembly. Only bounded integer
literals cross from the executable into AnTT. The theorem checks every fetch.
Run from rattle/. The input ELF is never executed.
"""
import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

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


# Reviewed virtual addresses relative to the load bias. Leave UDF padding
# and instructions beyond the specified return or trap out of each slice.
CASES = {
    "contract": Case(
        "contract", "arm64_contract", 0xc050,
        ((0xc010, 0xc044), (0xc050, 0xc138), (0xc140, 0xc544)),
        ((0xc02c, 32, "A64.Body"), (0xc020, 1, "A64.Frame"),
         (0xc128, 1, "A64.Frame"), (0xc134, 32, "A64.Body"),
         (0xc058, 0x400, "A64.Process"), (0xc14c, 0x1000, "A64.Guard"),
         (0xc1ac, 32, "A64.Trace"), (0xc0ec, 0x20000000, "A64.Startup"),
         (0x4008, 1, "A64.Startup"), (0xc534, 0x1000, "A64.Allocation"),
         (0xc23c, 18, "A64.Platform"), (0xc33c, 0x10000, "A64.Override")),
        "entry to exit_group(7) in 264 steps under the stated syscall responses"),
    "minimum": Case(
        "minimum", "arm64_min", 0xc120,
        ((0xc010, 0xc08c), (0xc0c4, 0xc0c8), (0xc610, 0xc614)),
        ((0xc048, 0x1000, "A64.Minimum"), (0xc060, 1, "A64.Minimum"),
         (0xc078, 0x8000, "A64.Minimum"), (0xc088, 32, "A64.Minimum")),
        "all pairs of u64, BL through RET in 29 or 27 steps, or BRK #0 in 8"),
    "wide": Case(
        "wide", "arm64_wide", 0x114c0,
        ((0xf120, 0xf190), (0xf1d0, 0xf240),
         (0x1120c, 0x11210), (0x112bc, 0x112c0), (0x119b0, 0x119b4),
         (0x12040, 0x1205c)),
        ((0xf16c, 0x20000000, "A64.Wide"), (0xf220, 0x40000000, "A64.Wide"),
         (0x12048, 32, "A64.Syscall"), (0x12054, 0x10000, "A64.Syscall")),
        "u128 wrapping_add and wrapping_sub in 28 steps, or BRK #0 in 8, plus write ABI"),
}

REQUIRED = {
    "A64.WideImage": {"image"},
    "A64.Wide": {"classify", "all_u128"},
    "A64.Syscall": {"write_abi"},
    "A64.ContractImage": {"image", "offset", "info", "addend"},
    "A64.Platform": {"allocator", "allocator_effect", "allocator_step", "program", "select_min",
                     "wide_and_syscall", "preserve"},
    "A64.Override": {"override_64k", "exact_fit", "undersized", "zero_size"},
    "A64.Guard": {"enter", "refuse"},
    "A64.Process": {"arguments", "to_helper"},
    "A64.Startup": {"descriptor", "exit7", "short_path", "null_stack"},
    "A64.Allocation": {"success", "too_small", "failure"},
    "A64.Trace": {"from_entry", "no_limit", "no_protection", "no_stack", "no_arguments",
                  "no_exit_stack", "no_sigaction"},
    "A64.Verdict": {"contract", "exit7", "stack_trap"},
    "A64.MinimumImage": {"image"},
    "A64.Minimum": {"minimum", "all_u64", "classify", "stack_trap"},
}


def words(elf, case):
    if len(elf) < 64 or elf[:7] != b"\x7fELF\x02\x01\x01":
        raise ValueError("expected little-endian ELF64")
    typ, machine, version, entry, start = struct.unpack_from("<HHIQQ", elf, 16)
    size, stride, count = struct.unpack_from("<HHH", elf, 52)
    if (typ, machine, version, entry) != (3, 183, 1, case.entry):
        raise ValueError("unexpected ARM64 PIE or entry point")
    if size != 64 or stride != 56 or start + count * stride > len(elf):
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
                or (va - off) % align != 0 or va % align or flags & 3 == 3):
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

    result = {}
    for first, end in case.ranges:
        for pc in range(first, end, 4):
            result[pc] = block(pc, 4, 5)
    if case.name == "contract":
        # This PIE contains one read-only Elf64_Rela, with offset and
        # addend consumed by _start. Require the dynamic tags to agree.
        if len(dynamic) != 1:
            raise ValueError("expected one PT_DYNAMIC")
        va, off, size = dynamic[0]
        if not 0 < size <= 4096 or size % 16 or mapped(va, size, 4) != off:
            raise ValueError("invalid PT_DYNAMIC mapping")
        tags = {}
        for tag, val in struct.iter_unpack("<QQ", block(va, size, 4)):
            if tag == 0:
                break
            if tag in tags:
                raise ValueError("duplicate dynamic tag")
            tags[tag] = val
        else:
            raise ValueError("unterminated PT_DYNAMIC")
        if (tags.get(7), tags.get(8), tags.get(9)) != (0x4000, 24, 24):
            raise ValueError("unexpected DT_RELA, DT_RELASZ or DT_RELAENT")
        for addr in range(0x4000, 0x4018, 4):
            result[addr] = block(addr, 4, 4)
        for addr in (0x18000, 0x1c000, 0x1c008):
            if not any(f == 6 and b <= addr and addr + 8 <= b + ms for b, _, _, f, ms in loads):
                raise ValueError(f"not a mapped writable cell at {addr:#x}")
    return result


def render(code, case):
    def value(addr):
        return "bytes " + " ".join(f"0x{b:02x}" for b in code[addr])

    lines = [
        "-- SPDX-License-Identifier: Apache-2.0",
        f"-- Generated by tests/arm64_elf/machine.py from the linked {case.name} PIE.",
        "-- Each row contains the four bytes at an ELF virtual address, in file order.",
        "from Prim.Native.Nat use ℕ" + (", ◌+◌, ◌*◌" if case.name == "contract" else ""),
        "from native.Bool use eqb" + (", ltb" if case.name == "contract" else ""),
        "from std.Bool use cond",
        "from A64.Word use bytes",
        "",
        "abbrev pub image : ℕ → ℕ",
        "image address =",
    ]
    text = [pc for lo, hi in case.ranges for pc in range(lo, hi, 4)]
    def branch(rows, indent):
        if len(rows) > 8 and case.name == "contract":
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

    branch(text, "    ")
    if case.name == "contract":
        lines.extend(["", "-- Elf64_Rela at 0x4000, low word before high word."])
        for name, addr in (("offset", 0x4000), ("info", 0x4008), ("addend", 0x4010)):
            lines.extend([f"abbrev pub {name} : ℕ",
                          f"{name} = {value(addr)} + 4294967296 * {value(addr + 4)}"])
    return "\n".join(lines) + "\n"


def check_tree(root, code, case, report_file=None, rejected_module=None):
    # Keep the project's proof text read-only and replace just the byte table.
    src = root / "src"
    (src / case.image).write_text(render(code, case), encoding="utf-8")
    proc = subprocess.run(["antt", "report", "--declared", "--no-cache", "-j", "2", "--memory-limit", "1920MiB",
                           "--arena-nodes", "48000000", str(src)], stdout=subprocess.PIPE)
    if not proc.stdout:
        raise ValueError(f"AnTT supplied no verdict (status {proc.returncode})")
    result = json.loads(proc.stdout)
    modules = {r["name"]: r for r in result["modules"]}
    if rejected_module:
        if (proc.returncode != 1 or not result["verdict"].startswith("rejected")
                or not modules.get(rejected_module, {}).get("counts", {}).get("rejected")):
            raise ValueError(f"mutation did not cause the expected rejection in {rejected_module}")
        return
    if proc.returncode or result["verdict"] != "accepted" or result["exit_status"] != 0:
        bad = [n for n, r in modules.items() if r["counts"]["rejected"]]
        raise ValueError("AnTT did not accept the machine proof: " + result["verdict"] + " " + ", ".join(bad))
    trust = result["trust"]
    if (trust["assumed"] or trust["native_extensions"] != ["nat"] or trust["on_trust_by_module"]
            or result["sums"]["not_admitted"] or result["sums"]["files_that_are_no_modules"]):
        raise ValueError("unexpected trust assumptions or incomplete proof")
    for name, required in REQUIRED.items():
        if name not in modules or not required.issubset(result["declared"].get(name, [])):
            raise ValueError(f"missing theorem or byte table in {name}")
    for name, module in modules.items():
        if (not module["kernel_checked"] or module["holes"]["goals"] or module["counts"]["with_holes"]
                or any(module["counts"][k] for k in ("axioms", "admitted_by_signature", "rejected", "undetermined"))):
            raise ValueError(f"incomplete or unchecked module {name}")
    if report_file is not None:
        report_file.write_bytes(proc.stdout)
    print(f"AnTT accepted {result['sums']['admitted']} project declarations, no axioms, holes or cache; native nat")


def verify(elf, work, case, report=None, negative=False):
    code = words(elf, case)
    root = work / "proofs"
    root.mkdir()
    settings = json.loads((PROJECT / "antt-project.json").read_text())
    settings["mounts"] = {k: str((PROJECT / v).resolve()) for k, v in settings["mounts"].items()}
    (root / "antt-project.json").write_text(json.dumps(settings), encoding="utf-8")
    shutil.copytree(PROJECT / "src", root / "src")
    count = sum((hi - lo) // 4 for lo, hi in case.ranges)
    print(f"ELF SHA-256 {hashlib.sha256(elf).hexdigest()}, {count} instruction words")
    check_tree(root, code, case, report)
    if render(code, case) != (PROJECT / "src" / case.image).read_text(encoding="utf-8"):
        raise ValueError("checked image differs from the reviewed slice")
    print(f"{case.crate}: {case.result}")
    if negative:
        # Ask the kernel again on the changed input, without the textual
        # comparison to the committed byte table. A parser error isn't a pass.
        for pc, delta, module in case.mutations:
            changed = dict(code)
            raw = code[pc]
            changed[pc] = (int.from_bytes(raw, "little") ^ delta).to_bytes(4, "little")
            check_tree(root, changed, case, rejected_module=module)
            print(f"AnTT rejected modified word at {pc:#06x} in {module}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, default="contract", help="proof and matching program")
    parser.add_argument("--elf", type=Path, help="check this already built PIE without running it")
    parser.add_argument("--report", type=Path, help="write the full AnTT JSON report of the positive check")
    parser.add_argument("--negative", action="store_true", help="also check deliberate byte changes")
    parser.add_argument("--sdk", type=Path, help="installed ARM64 SDK root (needed to build wide)")
    args = parser.parse_args()
    case = CASES[args.case]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = args.elf
        if path is None:
            path = work / case.name
            source = Path("tests/arm64_elf") / case.name / "src/main.rt"
            compiler = os.environ.get("RATTLE_COMPILER", "rattle")
            build = [compiler, "build", "--unproved", "--crate-name", case.crate,
                     "--target", "aarch64-android", "--threads", "1", "--output", str(path)]
            crate = f"{case.crate}={source}"
            if case.name == "wide":
                sdk = args.sdk or Path(shutil.which(compiler) or compiler).resolve().parent.parent
                libs = ["core", "os", "access", "heap", "global", "alloc", "std"]
                build.extend(["--library-crates", ",".join(libs)])
                for lib in libs:
                    interface = sdk / "lib" / f"{lib}.rti"
                    if not interface.is_file():
                        parser.error(f"missing {interface}, specify --sdk or --elf")
                    build.append(f"{lib}={interface}")
                crate += ",core,std"
            subprocess.run([*build, crate], check=True, env=dict(os.environ, RATTLE_STACK_BYTES="67108864"))
        if args.report and args.report.exists() and path.samefile(args.report):
            parser.error("report and ELF paths must differ")
        verify(path.read_bytes(), work, case, args.report, args.negative)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"machine check: {exc}")
