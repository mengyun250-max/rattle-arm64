#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Keep each resolved item table and only the final set of lookup indexes."""
from pathlib import Path
import argparse
import json
import os
import re

backend = Path(__file__).resolve().parents[1]
reference = backend.parents[2] / "reference"


def project(path):
    """Use relative paths and exactly the reference front end's source mounts."""
    obj = json.loads((reference / "antt-project.json").read_text())
    obj["name"] = "Build"
    obj["mounts"]["RattleReference"] = "."
    obj["mounts"] = {
        name: os.path.relpath(reference / src, path)
        for name, src in obj["mounts"].items()
    }
    return (json.dumps(obj, indent=2) + "\n").encode()


def read_crate(stage, start):
    header, sep, value = stage.read_text().partition("abbrev pub value : Named\nvalue = ")
    leading = f"record {{failures = []; count = {start}; own = "
    if not sep or not value.startswith(leading):
        raise SystemExit(f"expected a resolved crate starting at {start}: {stage}")
    table, sep, indexes = value[len(leading):].rpartition("; indexes = ")
    indexes = indexes.rstrip()
    if not sep or not indexes.endswith("}"):
        raise SystemExit(f"invalid Named term: {stage}")
    count = re.search(r"; count = (\d+); table = empty;", indexes[:1024])
    if not count or int(count[1]) <= start:
        raise SystemExit(f"invalid item count: {stage}")
    # Preserve the aliases in the upstream value printer. The compact
    # form does not import RattleMini, stage0 or a machine model.
    header = header.split("from RattleStage0 use", 1)[0].replace(
        "from RattleMini.Source use Source\n", "")
    return header, table, indexes[:-1], int(count[1])


def std_path(table, root, path):
    """Identify one definition in the resolved std module hierarchy."""
    parent = root
    for name in path.split("::"):
        pattern = (r'record \{id = (\d+); name = text "' + name +
                   r'" \+\+ \[\]; parent = ' + str(parent) + '; crate = ' + str(root) + ';')
        matches = list(re.finditer(pattern, table))
        if len(matches) != 1:
            raise SystemExit(f"expected one {path} component: {name}")
        found, = matches
        parent = int(found[1])
    begin = found.start()
    end = table.find('record {id = ', begin + 1)
    return begin, end if end >= 0 else len(table)


def target_linux(table, root):
    """Route only the std declarations with an x86-specific ABI.

    Both std::intrinsics and std::os::linux::raw call the same underlying
    kernel. Their callers expect a 144-byte struct stat and x86 flag bits.
    Raw calls in the compiler's separate core runtime remain native.
    """
    edits = []
    for module in ("std::intrinsics", "std::os::linux::raw"):
        names = ["openat", "fstat", "newfstatat"]
        if module == "std::os::linux::raw":
            names.extend(["open", "stat", "lstat"])
        for name in names:
            path = f"{module}::{name}"
            begin, end = std_path(table, root, path)
            item = table[begin:end]
            key = '(text "system_call" ++ [], '
            value = f'{ord(name[0])} ∷ text "{name[1:]}" ++ [])'
            if (item.count(key + value) != 1 or "Items.a_function " not in item
                    or "body = RattleReference.Names.Items.missing" not in item):
                raise SystemExit(f"inspect the declaration and signature of {path}")
            replacement = key + f'text "std_{name}" ++ [])'
            edits.append((begin, end, item.replace(key + value, replacement)))
    for begin, end, changed in sorted(edits, reverse=True):
        table = table[:begin] + changed + table[end:]
    return table


def target_std(table, root):
    """Adapt the std index without changing the pinned library sources."""
    table = target_linux(table, root)
    begin, end = std_path(table, root, "std::env::consts::ARCH")
    it = table[begin:end]
    literal = r'A.literal (text "\"x86_64\"" ++ [])'
    if it.count(literal) != 2 or "Items.a_constant " not in it:
        raise SystemExit("std::env::consts::ARCH definition changed, inspect env.rt")
    changed = it.replace(literal, literal.replace("x86_64", "aarch64"))
    return table[:begin] + changed + table[end:]


def export(work, target, crates):
    if not crates or crates[0] != "core" or any(not n.isidentifier() for n in crates):
        raise SystemExit("expected a list of crate names beginning with core")
    src = target / "src"
    src.mkdir(parents=True, exist_ok=True)
    start = 0
    with (src / "Every.new").open("w") as f:
        f.write("-- Copyright 2026 Anthropic PBC\n-- SPDX-License-Identifier: Apache-2.0\n")
        f.write("-- Generated with RattleStage0. Lookup follows then_named and items_of.\n")
        for i, name in enumerate(crates):
            head, table, indexes, end = read_crate(work / f"src/Crate_{name}.antt", start)
            if name == "std":
                table = target_std(table, start)
            if i == 0:
                f.write(head)
                f.write("""from RattleReference.Names.Items use Item
from RattleReference.Prelude use get_or, if◌then◌else◌
from RattleReference.Tries use Trie, at
""")
            f.write(f"\nabbrev table{i} : Unit {{0}} → Trie Item\ntable{i} = {table}\n")
            f.write(f"abbrev item{i} : ℕ → Item\nitem{i} id = ")
            if i:
                f.write(f"if id < {start} then item{i-1} id else ")
            f.write(f"get_or (at (table{i} tt) id) 0 no_item\n")
            start = end
        f.write(f"\nabbrev last : Unit {{0}} → Items\nlast = {indexes}\n")
        f.write(f"\nabbrev pub value : Items\nvalue = record (last tt) {{ earlier = item{i} }}\n")
    (target / "antt-project.json").write_bytes(project(target))
    (target / "crates.txt").write_text("".join(name + "\n" for name in crates))
    (src / "Lib.antt").write_text("pub mod Every\n")
    (src / "Every.new").replace(src / "Every.antt")
    print(f"Indexed {start} entries across {len(crates)} crate(s)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("crates", nargs="*", default=["core"])
    args = parser.parse_args()
    export(args.work, args.target, args.crates)
