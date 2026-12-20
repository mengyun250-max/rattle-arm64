#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Keep the trusted std tables intact and append the new Named tables."""
from pathlib import Path
import json
import os
import re
import sys

from compact_index import read_crate

if len(sys.argv) < 5:
    raise SystemExit("usage: extend_compiler.py BASE WORK NEW_DIRECTORY NAME ...")
base, work, dest = map(Path, sys.argv[1:4])
names = sys.argv[4:]
crates = (base / 'crates.txt').read_text().splitlines()
if not names or not crates or crates[0] != 'core' or not all(x.isidentifier() for x in crates + names):
    raise SystemExit('expected a core index and valid additional crate names')
if len(set(crates + names)) != len(crates + names):
    raise SystemExit('duplicate crate names')
if dest.exists() or dest.is_symlink():
    raise SystemExit('choose a new directory for the combined index')
data, sep, last = (work / 'src/Baseline.antt').read_text().partition(
    '\nabbrev last : Unit {0} → Items\nlast = ')
count = re.search(r'; count = (\d+); table = empty;', last[:1024])
if not sep or not count or f'earlier = item{len(crates) - 1}' not in last[-180:]:
    raise SystemExit('incompatible base index')
n = int(count[1])
tmp = work / 'combined'
src = tmp / 'src'
src.mkdir(exist_ok=True, parents=True)
with (src / 'Every.antt').open('w') as f:
    f.write(data)
    for i, name in enumerate(names, len(crates)):
        _, table, indexes, end = read_crate(work / f'src/Crate_{name}.antt', n)
        f.write(f"\nabbrev table{i} : Unit {{0}} → Trie Item\ntable{i} = {table}\n")
        f.write(f"abbrev item{i} : ℕ → Item\nitem{i} id = if id < {n} then item{i - 1} id else ")
        f.write(f"get_or (at (table{i} tt) id) 0 no_item\n")
        print(f"{name} added {end - n} items")
        n = end
    f.write(f"\nabbrev last : Unit {{0}} → Items\nlast = {indexes}\n")
    f.write(f"\nabbrev pub value : Items\nvalue = record (last tt) {{ earlier = item{i} }}\n")
# Resolve mounts relative to the supplied base, which may be in an
# extracted bundle instead of the source tree used by this script.
config = json.loads((base / 'antt-project.json').read_text())
if config['name'] != 'Build':
    raise SystemExit('expected a Build index')
config['mounts'] = {
    name: os.path.relpath(base / path, dest)
    for name, path in config['mounts'].items()
}
(tmp / 'antt-project.json').write_text(json.dumps(config, indent=2) + "\n")
(tmp / 'crates.txt').write_text("".join(k + "\n" for k in crates + names))
(src / 'Lib.antt').write_text("pub mod Every\n")
# A fresh index requires a fresh library table. The zero-record header
# lets the Rattle staging tool request bodies by ID, without reusing any
# normal forms from a different set of implementations.
if n > 131072:
    raise SystemExit('too many indexed items for the Rattle staging tool')
(tmp / 'stage0.native').write_text(f"RASTD1\n{n}\n0\n")
tmp.rename(dest)
print(f"{n} indexed items across {len(crates) + len(names)} crates")
