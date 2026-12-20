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
        ((0xc010, 0xc044), (0xc050, 0xc138), (0xc140, 0xc544)),
        ((0x10, 0x10000, "A64.Loader"), (0x218, 1, "A64.Loader"),
         (0xc02c, 32, "A64.Body"), (0xc020, 1, "A64.Frame"),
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
    "A64.Verdict": {"contract", "exit7", "stack_trap"},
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

    # In these three PIEs p_offset equals p_vaddr. Preserve the actual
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
    # Extract every Elf64_Rela consumed by _start, including its type.
    count, data_at, span = {"contract": (1, 0x18000, 16), "minimum": (2, 0x18000, 32),
                            "wide": (43, 0x20000, 0x700)}[case.name]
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


ANTT = ["antt", "report", "--no-cache", "--memory-limit", "1920MiB", "--arena-nodes", "48000000"]


def expect_mismatch(src, module):
    # Recheck only the named theorem file with its full import closure.
    # A crash, timeout, parse failure, or an unrelated rejection is not evidence.
    path = src / (module.removeprefix("A64.") + ".antt")
    proc = subprocess.run([*ANTT, str(path)], stdout=subprocess.PIPE)
    result = json.loads(proc.stdout)
    failures = [row["name"] for row in result.get("declarations", [])
                if any(e["kind"] == "TypeMismatch" for e in row["errors"])]
    if (proc.returncode != 1 or result["verdict"] != "rejected:user"
            or result["module"] != module or result["caught"] or result["stopped"] or not failures):
        raise ValueError(f"expected a theorem mismatch in {module}, got {result.get('verdict')}")
    return failures


def check_tree(src):
    proc = subprocess.run([*ANTT, "--declared", "-j", "2", str(src)], stdout=subprocess.PIPE)
    if not proc.stdout:
        raise ValueError(f"AnTT supplied no verdict (status {proc.returncode})")
    result = json.loads(proc.stdout)
    modules = {r["name"]: r for r in result["modules"]}
    if proc.returncode or result["verdict"] != "accepted" or result["exit_status"] != 0:
        bad = [n for n, r in modules.items() if r["counts"]["rejected"]]
        raise ValueError("AnTT did not accept the machine proof: " + result["verdict"] + " " + ", ".join(bad))
    trust = result["trust"]
    if (trust["assumed"] or trust["native_extensions"] != ["nat"] or trust["on_trust_by_module"]
            or trust["cached_with_natives"] or result["sums"]["libraries_unchecked"]
            or result["sums"]["not_admitted"] or result["sums"]["files_that_are_no_modules"]):
        raise ValueError("unexpected trust assumptions or incomplete proof")
    for name, required in REQUIRED.items():
        if name not in modules or not required.issubset(result["declared"].get(name, [])):
            raise ValueError(f"missing theorem or byte table in {name}")
    for name, module in modules.items():
        if (not module["kernel_checked"] or module["stopped"] or module["reused_declarations"]
                or module["holes"]["goals"] or module["counts"]["with_holes"]
                or any(module["counts"][k] for k in ("axioms", "admitted_by_signature", "rejected", "undetermined"))):
            raise ValueError(f"incomplete or unchecked module {name}")
    return result


def build(case, work, sdk):
    compiler = os.environ.get("RATTLE_COMPILER", str(sdk / "bin/rattle") if sdk else "rattle")
    path = work / case.name
    source = Path("tests/arm64_elf") / case.name / "src/main.rt"
    command = [compiler, "build", "--unproved", "--crate-name", case.crate,
               "--target", "aarch64-android", "--threads", "1", "--output", str(path)]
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
    subprocess.run([*command, crate], check=True, env=dict(os.environ, RATTLE_STACK_BYTES="67108864"))
    return path


def verify(inputs, work, report=None, negative=False):
    # Only the selected byte tables are regenerated. All theorem text
    # stays unchanged, including when checking deliberate mutations.
    root = work / "proofs"
    root.mkdir()
    settings = json.loads((PROJECT / "antt-project.json").read_text())
    settings["mounts"] = {k: str((PROJECT / v).resolve()) for k, v in settings["mounts"].items()}
    (root / "antt-project.json").write_text(json.dumps(settings), encoding="utf-8")
    src = root / "src"
    shutil.copytree(PROJECT / "src", src)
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
    for case in images:
        print(f"{case.crate}: {case.result}", flush=True)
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
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=[*CASES, "all"], default="contract",
                        help="select a program, or build and check all three together")
    inputs_group = parser.add_mutually_exclusive_group()
    inputs_group.add_argument("--elf", type=Path, help="read this already built PIE, never execute it")
    inputs_group.add_argument("--elf-dir", type=Path, help="read PIEs named contract, minimum, wide")
    inputs_group.add_argument("--sdk", type=Path, help="build from the ARM64 SDK (bin/rattle and lib/)")
    parser.add_argument("--report", type=Path, help="write the AnTT JSON report plus ELF bindings")
    parser.add_argument("--negative", action="store_true", help="also check deliberate byte changes")
    args = parser.parse_args()
    if args.case == "all" and args.elf:
        parser.error("--elf requires a single case")
    cases = CASES.values() if args.case == "all" else [CASES[args.case]]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        if args.elf_dir:
            inputs = {case: args.elf_dir / case.name for case in cases}
        else:
            inputs = {case: args.elf or build(case, work, args.sdk) for case in cases}
        verify(inputs, work, args.report, args.negative)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"machine check: {exc}")
