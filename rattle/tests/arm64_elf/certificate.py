# SPDX-License-Identifier: Apache-2.0
"""Independent replay of an ARM64 checked build from verdict --mir and ELF.

The Rattle emitter's *constant* theorem text is trusted like the other
proofs in this tree. No certificate input is executed or used as source.
Reconstruct all data fields, check the optional transcript byte for byte
and ask the standalone kernel to recheck from source, with no cache.
"""
import hashlib
import json
import os
import struct
import subprocess
from pathlib import Path

PROOFS = Path("compiler/backend/arm64/proofs")
TEMPLATE = Path("compiler/cli/rattle/src/arm64/certificate.rt")
NEEDED = {
    "A64Candidate": {"crates", "file", "depth", "main_id", "parsed", "image", "startup",
                     "stop", "platform", "meaning", "result"},
    "A64Replay.Sound": {"Allowed", "Matches", "Preserved", "refine", "checked", "at_exit"},
    "A64Replay.Progress": {"compose", "progress", "simulation"},
    "A64Replay.Silent": {"advance", "all_prefixes"},
    "A64Replay.Every": {"every", "observed"},
    "A64Replay.Packed": {"code_of", "linked", "AllRead"},
    "RattleMachineTests.Run": {"by_running"},
    "RattleMachine.Machine": {"MayEnd"},
    "A64Check.Android": {"Audited", "Protected", "protect"},
    "A64Check.Reserved": {"audit", "held", "sound", "Safe"},
    "A64Check.Exit": {"sound", "Exits"},
}


PROCESS_NEEDED = {
    "A64Candidate": {"crates", "file", "depth", "main_id", "parsed", "image", "pages", "startup", "boot",
                     "entered", "reached", "linked", "route", "inputs", "main_body", "comparison",
                     "taken", "other", "result", "requests", "audit", "start", "same",
                     "open_route", "open_inputs", "open_comparison", "open_taken", "open_other",
                     "free", "uniform"},
    "A64Initial.Closed": {"sound"},
    "A64Initial.Environment": {"seed", "Requests", "protect"},
    "A64Initial.Outcome": {"Uniform", "allowed", "launch"},
    "A64Initial.Body": {"halt"},
    "A64Semantics.Common": {"value"},
    "A64Semantics.ChainProof": {"total"},
    "A64Semantics.ChainPlan": {"choose", "safe", "placed"},
    "A64Semantics.ChainFrame": {"frame"},
    "A64Semantics.ChainLink": {"linked"},
    "A64Semantics.ChainReply": {"total"},
    "A64Semantics.ReplyBound": {"lift"},
    "A64Launch.Layout": {"SafeImage", "checked"},
    "A64Launch.PlatformRun": {"CleanAt", "Matches"},
    "A64Semantics.Process": {"sound"},
    "A64Semantics.Construction": {"preserved"},
    "A64Semantics.Screen": {"exit", "erase", "transfer"},
    "A64Semantics.Dispatch": {"run"},
    "A64Semantics.MainSource": {"source"},
    "A64Semantics.MainExit": {"exit"},
}


def checksum(payload):
    """The file checksum from compiler/encoding/src/checksum.rt."""
    mask = (1 << 64) - 1
    seed = 0x8f3ad52c69e41b7d

    def mix(state, word):
        state ^= (word * 0xd6b14c937e25a8f7) & mask
        return (((state << 29) | (state >> 35)) * seed) & mask

    lanes = [seed] * 4
    for words in struct.iter_unpack("<4Q", payload + bytes(32 - len(payload) % 32)):
        lanes = [mix(a, b) for a, b in zip(lanes, words)]
    result = len(payload)
    for word in lanes:
        result = mix(result, word)
    return struct.pack("<Q", result)


def decode_mir(mir):
    """Read cli::mir_file::MirFile, including every crate and all declarations."""
    data = mir[:-8]
    if len(data) < 13 or checksum(data) != mir[-8:]:
        raise ValueError("MIR file checksum mismatch")
    pos = 0

    def take(n):
        nonlocal pos
        if n > len(data) - pos:
            raise ValueError("truncated MIR file")
        pos += n
        return data[pos-n:pos]

    def number(n):
        return int.from_bytes(take(n), "little")

    def count():
        n = number(1)
        return n if n < 255 else number(4)

    def named():
        rows = []
        for _ in range(count()):
            ident = number(8)
            take(count()).decode("utf-8")  # diagnostic name
            payload = take(number(4))
            if not payload:
                raise ValueError("empty MIR record")
            rows.append((ident, payload))
        return rows

    depth, main = number(4), number(8)
    crates = [(named(), named()) for _ in range(count())]
    # Rope of optimization hints. Not an input to code_of.
    for _ in range(count()):
        take(number(8))
        number(8)
    if pos != len(data):
        raise ValueError("trailing MIR data")
    if sum(k == main for fs, _ in crates for k, _ in fs) != 1:
        raise ValueError("expected exactly one MIR entry")
    return depth, main, crates


def elftree(elf):
    if len(elf) < 272:
        raise ValueError("truncated ELF")
    read = lambda at: struct.unpack_from("<Q", elf, at)[0]
    entry, code, data = read(24), read(192), read(248)
    end = data + read(264)
    if not code <= entry < data <= end <= len(elf) or end % 4:
        raise ValueError("invalid segment boundaries")
    return word_tree(elf, end)


def word_tree(elf, end):
    runs = []
    for at in range(0, end, 4):
        value = struct.unpack_from("<I", elf, at)[0]
        if not runs or runs[-1][1] != value:
            runs.append((at, value))
    runs.append((end, 0))

    def branch(left, right):
        if right == left + 1:
            return str(runs[left][1])
        mid = (left + right) // 2
        return f"(cond (ltb a {runs[mid][0]}) {branch(left, mid)} {branch(mid, right)})\n"

    return branch(0, len(runs))


def list_of(values):
    items = ", ".join(values)
    return "[ " + items + " ]" if items else "[]"


def raw(rows):
    return list_of(f"({k}, {list_of(map(str, body))})" for k, body in rows)


def render(elf, depth, main, crates, *, mode="replay"):
    if mode not in ("replay", "process", "chain"):
        raise ValueError(f"unknown proof mode: {mode}")
    structural = mode != "replay"
    template = TEMPLATE.with_name("process.rt") if structural else TEMPLATE
    trusted = template.read_text(encoding="utf-8")

    def constant(name):
        marker = f'const {name}: &str = "\\\n'
        if trusted.count(marker) != 1:
            raise ValueError("unexpected theorem template")
        return trusted.split(marker, 1)[1].split('";', 1)[0]

    imports = constant("IMPORTS")
    statement = constant("STATEMENT")
    if mode == "chain":
        imports = constant("CHAIN_IMPORTS") + imports
        statement += constant("CHAIN")
    if structural:
        statement = statement.replace("@grammar@", constant("GRAMMAR"))
    units = list_of(f"({raw(fs)}, {raw(ds)})" for fs, ds in crates)
    budget = "" if structural else "abbrev fuel : ℕ\nfuel = 16384\n"
    return (imports + f"abbrev crates : Crates\ncrates = {units}\n"
            f"{budget}abbrev size : ℕ\nsize = {len(elf)}\nabbrev file : Bank\nfile a = {elftree(elf)}\n"
            f"abbrev depth : ℕ\ndepth = {depth}\nabbrev main_id : ℕ\nmain_id = {main}\n"
            + statement)


def stack_bytes(unit):
    # Normalize the very definition used by the checked frames theorem.
    # No symbol lookup, disassembly, or scan of a sample execution.
    result = subprocess.run(
        [os.environ.get("ANTT", "antt"), "nf", "--no-cache", "--memory-limit", "1920MiB",
         "--arena-nodes", "48000000", "-j", "2", str(unit), "stack_bytes"],
        stdout=subprocess.PIPE, check=True)
    raw = result.stdout.strip()
    if not raw.isdigit():
        raise ValueError("expected a closed stack footprint in bytes")
    return int(raw)


def replay(elf_path, mir_path, transcript, work, report, negative, check_tree, expect_mismatch,
           *, mode="replay"):
    if report and report.exists() and any(p and p.samefile(report) for p in (elf_path, mir_path, transcript)):
        raise ValueError("report must not overwrite an input")
    elf, mir = elf_path.read_bytes(), mir_path.read_bytes()
    depth, main, crates = decode_mir(mir)
    structural = mode != "replay"
    source = render(elf, depth, main, crates, mode=mode)
    if transcript and transcript.read_bytes() != source.encode():
        raise ValueError("certificate does not match the supplied MIR, ELF and trusted theorem")
    root = PROOFS / "replay"
    config = json.loads((root / "antt-project.json").read_text(encoding="utf-8"))
    config["name"] = "A64Candidate"
    config["mounts"]["A64Replay"] = "."
    needed = NEEDED
    if structural:
        needed = {**NEEDED, **PROCESS_NEEDED}
        if mode == "chain":
            needed["A64Candidate"] = needed["A64Candidate"] | {"certified", "stack_bytes", "frames", "all_words"}
            needed["A64Semantics.ChainWords"] = {"prepare", "erase", "Audited"}
            needed["A64Semantics.ChainFamily"] = {"Certified", "Budget", "budget", "All", "all_words"}
            needed["A64Semantics.ChainSpace"] = {"bytes", "required", "relocate", "exact"}
        config["mounts"].update(A64Lower="../lowering", A64Semantics="../semantics",
                                A64Launch="../launch", A64Initial="../initial")
    config["mounts"] = {k: str((root / v).resolve()) for k, v in config["mounts"].items()}
    (work / "antt-project.json").write_text(json.dumps(config), encoding="utf-8")
    src = work / "src"
    src.mkdir()
    unit = src / "Lib.antt"
    unit.write_text(source, encoding="utf-8")
    # --declared names only the root library. The checker also validates
    # every dependency in modules and rejects cached or partial admission.
    result = check_tree(src, {"A64Candidate": needed["A64Candidate"]}, ("nat", "char", "string"))
    missing = needed.keys() - {row["name"] for row in result["modules"]}
    if missing:
        raise ValueError(f"incomplete kernel dependency closure: {sorted(missing)}")
    footprint = stack_bytes(unit) if mode == "chain" else None
    rejected = {}

    def bad(label, text, expected):
        unit.write_text(text, encoding="utf-8")
        failures = expect_mismatch(src, "A64Candidate")
        if expected not in failures:
            raise ValueError(f"mutation {label} did not invalidate {expected}: {failures}")
        rejected[label] = failures

    if negative and structural:
        from process_proof import mutations
        for label, data, units, expected in mutations(elf, main, crates, chain=mode == "chain"):
            unit.write_text(render(data, depth, main, units, mode=mode), encoding="utf-8")
            failures = expect_mismatch(src, "A64Candidate")
            if not set(expected).issubset(failures):
                raise ValueError(f"unexpected process rejection for {label}: {failures}")
            if label.startswith("initial_"):
                # The new obligations alone must distinguish this state.
                reference = {"image", "pages", "startup", "boot", "parsed", "entered", "reached",
                             "linked", "route", "inputs", "main_body", "comparison",
                             "taken", "other", "result"}
                if reference.intersection(failures):
                    raise ValueError(f"{label} must preserve the reference launch: {failures}")
            rejected[label] = failures
        unit.write_text(source, encoding="utf-8")
    elif negative:
        wrong = bytearray(elf)
        wrong[18:20] = b"\x3e\x00"
        bad("x86-machine", render(wrong, depth, main, crates), "image")
        entry = struct.unpack_from("<Q", elf, 24)[0]
        wrong = bytearray(elf)
        wrong[entry:entry + 4] = bytes(4)
        bad("missing-first-instruction", render(wrong, depth, main, crates), "startup")
        # A self-move preserves the final x18 value but reads/writes
        # Android's reserved register. Replace the executed NOP in drain.
        code = struct.unpack_from("<Q", elf, 192)[0]
        drain_arm = (0xF10000DF, 0x540000C0, 0xD503201F, 0xF85E83A6, 0xF10004C6, 0xF81E83A6)
        if entry == code + 0x100 and elf[code + 64:code + 88] == struct.pack("<6I", *drain_arm):
            wrong = bytearray(elf)
            struct.pack_into("<I", wrong, code + 72, 0xaa1203f2)
            bad("reserved-x18", render(wrong, depth, main, crates), "platform")
        broken = [([(i, b + b"\0" if i == main else b) for i, b in fs], ds) for fs, ds in crates]
        bad("extra-main-byte", render(elf, depth, main, broken), "parsed")
        # Same MIR and valid startup. Change only the return immediate
        # of the direct literal example, keeping a clean exit_group.
        if entry == code + 64 and elf[code + 28:code + 32] == bytes.fromhex("e60080d2"):
            wrong = bytearray(elf)
            struct.pack_into("<I", wrong, code + 28, 0xd2800106)
            bad("return-7-as-8", render(wrong, depth, main, crates), "meaning")
        unit.write_text(source, encoding="utf-8")
    result["arm64"] = {
        "machine_sha256": hashlib.sha256(elf).hexdigest(),
        "mir_sha256": hashlib.sha256(mir).hexdigest(),
        "certificate_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "functions": sum(len(fs) for fs, _ in crates),
        "declarations": sum(len(ds) for _, ds in crates),
        "main_id": str(main), "max_type_depth": depth, "rejected": rejected,
        "construction": mode,
        "scope": "A64Replay.Sound.Preserved, /app with six successful startup replies",
        "initial_state": ("A64Initial.Outcome.Uniform: all GPRs, NZCV, unused initial stack cells"
                          if structural else "A64.Script.begin"),
    }
    if structural:
        result["arm64"]["layout"] = "A64Launch.Layout.SafeImage"
    if mode == "chain":
        result["arm64"]["stack_bytes"] = footprint
        result["arm64"]["all_words"] = (
            "A64Semantics.ChainFamily.All: main's actual BL with all u64 vectors of the "
            "selected arity, verified PC, any admissible SP/x27 with room for these frames, "
            "other registers, flags and memory arbitrary")
    if report:
        report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if mode == "chain":
        print(f"Verified stack requirement from main's BL: {footprint} bytes")
    print(f"{mode} linked MIR MayEnd and ELF checked: {len(result['modules'])} modules, "
          f"{result['arm64']['functions']} functions, {len(rejected)} mutations rejected")
