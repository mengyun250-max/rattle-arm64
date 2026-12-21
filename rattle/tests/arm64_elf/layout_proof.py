# SPDX-License-Identifier: Apache-2.0
"""ELF mapping and relocation proofs. The code itself is left arbitrary."""
import hashlib
import json
import struct
from pathlib import Path

from certificate import PROOFS, word_tree

START = 0x4000


def affine(values):
    """Compress exact sequences, without assuming the ELF entries are valid."""
    if not values:
        return "0"
    runs = []
    i = 0
    while i < len(values):
        initial = values[i]
        stride = 0 if i + 1 == len(values) else max(0, values[i + 1] - initial)
        j = i + 1
        while j < len(values) and values[j] == initial + stride * (j - i):
            j += 1
        term = str(initial) if stride == 0 else f"({initial} + {stride} * (i - {i}))"
        runs.append((i, term))
        i = j

    def tree(left, right):
        if right == left + 1:
            return runs[left][1]
        mid = (left + right) // 2
        return f"(cond (ltb i {runs[mid][0]}) {tree(left, mid)} {tree(mid, right)})\n"

    return tree(0, len(runs))


def metadata(elf):
    # The proof must establish these positions, discriminants and
    # the sizes from the headers themselves. We use them only to copy
    # the records the proof will inspect, never to skip a failed check.
    if len(elf) < START:
        raise ValueError("missing first ELF page")
    size, = struct.unpack_from("<Q", elf, 0x230)
    end = START + size
    if end > len(elf) or size % 24:
        raise ValueError("invalid candidate RELA extent")
    rows = list(struct.iter_unpack("<QQ8x", memoryview(elf)[START:end]))
    return end, rows


def render(elf):
    end, rows = metadata(elf)
    return f"""from A64.Machine use Bank
from A64Check.Exit use valid
from A64Launch.Layout use SafeImage
from A64Launch.Metadata use Same, applies, fill
from Prim.Native.Nat use ℕ, ◌+◌, ◌-◌, ◌*◌, ◌/◌, ◌%◌
from native.Bool use ltb
from std.Bool use cond, true
from std.Path use refl, ◌≡◌

abbrev header : Bank
header a = {word_tree(elf, START)}
abbrev dest : Bank
dest i = {affine([r[0] for r in rows])}
abbrev info : Bank
info i = {affine([r[1] for r in rows])}
abbrev prefix : Bank → Bank
prefix addend a =
    let offset = a - 16384 in
    let i = offset / 24 in
    let k = offset % 24 in
    let word = cond (ltb k 8) (dest i) (info i) in
    cond (ltb a 16384) (header a) (cond (ltb k 16)
        (cond (ltb (k % 8) 4) (word % 4294967296) (word / 4294967296))
        (addend a))

pub image : (addend rest : Bank) → valid (fill (prefix addend) {end} rest) {len(elf)} ≡ true
image addend rest = refl

pub maps : (addend file : Bank)
    → Same (prefix addend) {end} file → SafeImage file {len(elf)}
maps addend = applies (prefix addend) {end} {len(elf)} (image addend)
"""


def changes(elf):
    end, rows = metadata(elf)
    code, = struct.unpack_from("<Q", elf, 192)
    rw, = struct.unpack_from("<Q", elf, 248)
    writable, = struct.unpack_from("<Q", elf, 264)

    def altered(offset, value, kind="<I"):
        result = bytearray(elf)
        struct.pack_into(kind, result, offset, value)
        return result

    yield "write_code", altered(180, 7)
    yield "execute_data", altered(236, 7)
    yield "execute_stack", altered(348, 7)
    yield "entry_in_data", altered(24, rw, "<Q")
    yield "overlap", altered(216, rw - code + 16384, "<Q")
    yield "extra_load", altered(400, 1)
    yield "phnum", altered(56, 8, "<H")
    if rows:
        yield "text_relocation", altered(START, code, "<Q")
        yield "wrong_kind", altered(end - 16, 1026, "<Q")
        yield "partial_store", altered(end - 24, rw + writable, "<Q")
        yield "unaligned_store", altered(START, rw + 1, "<Q")


def verify(path, work, report, negative, check_tree, expect_mismatch, publish):
    if report and report.exists() and path.samefile(report):
        raise ValueError("report must not overwrite its input ELF")
    elf = path.read_bytes()
    end, rows = metadata(elf)
    config = json.loads((PROOFS / "launch/antt-project.json").read_text())
    config["name"] = "A64Mapping"
    config["mounts"]["A64Launch"] = "."
    config["mounts"] = {k: str((PROOFS / "launch" / v).resolve()) for k, v in config["mounts"].items()}
    (work / "antt-project.json").write_text(json.dumps(config), encoding="utf-8")
    src = work / "src"
    src.mkdir()
    unit = src / "Lib.antt"
    source = render(elf)
    unit.write_text(source, encoding="utf-8")
    result = check_tree(src, {"A64Mapping": {"image", "maps"}}, ("nat", "char", "string"))
    required = {"A64Launch." + name for name in
                ("Metadata", "Layout", "Pages", "Permissions", "Segments", "Relocations")}
    if required - {m["name"] for m in result["modules"]}:
        raise ValueError("missing ELF layout proof")
    rejected = {}
    if negative:
        for label, mutated in changes(elf):
            unit.write_text(render(mutated), encoding="utf-8")
            failures = expect_mismatch(src, "A64Mapping")
            if failures != ["image"]:
                raise ValueError(f"{label} did not invalidate the image: {failures}")
            rejected[label] = failures
        unit.write_text(source, encoding="utf-8")
    result["arm64"] = {
        "machine_sha256": hashlib.sha256(elf).hexdigest(),
        "layout_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "construction": "layout", "pages": [4096, 16384], "metadata_extent": end,
        "relocations": len(rows), "rejected": rejected,
        "scope": "A64Launch.Layout.SafeImage for all payloads and RELA addends. No execution or MIR claim.",
    }
    if report:
        publish(report, result)
    print(f"ARM64 layout checked at 4 and 16 KiB, {len(rows)} RELA entries, "
          f"{len(rejected)} mutations rejected")
