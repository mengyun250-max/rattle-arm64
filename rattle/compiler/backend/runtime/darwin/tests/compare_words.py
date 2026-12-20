# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

"""Checks that the Rattle code of compiler/backend/runtime/src/macos_arm64/ writes the words of the
twins in twins.S, which test_threads runs.

    python3 -I compare_words.py RATTLE_DUMP TWIN_DUMP

RATTLE_DUMP is what the stage0 app (tests/stage0/app/main.rt) prints: for each routine,
`name count word... | offset:field:target ...`, with zeros where a relocation goes. TWIN_DUMP is what
`test_threads --dump` prints: `twin name address count word...` and `symbol target address`, from the
linked test program, where ld has filled those fields in.

A word with no relocation must be equal. At a `b26` relocation the opcode bits must be equal, the
Rattle word's imm26 zero, and the twin's branch must go to the target's symbol. At an `adrp` one,
the adrp's and the add's other bits must be equal, the Rattle immediates zero, and the twin's pair
must give the target's address. Exits 0 if every routine matches.
"""

import sys


def sign(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def read_rattle(path):
    routines = {}
    for line in open(path):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        words_part, _, refs_part = line.partition("|")
        fields = words_part.split()
        name, count = fields[0], int(fields[1])
        words = [int(w, 16) for w in fields[2:]]
        refs = {}
        whole = True
        for ref in refs_part.split():
            if ref == "NOT-WHOLE":
                whole = False
                continue
            offset, kind, target = ref.split(":")
            refs[int(offset)] = (kind, target)
        routines[name] = (count, words, refs, whole)
    return routines


def read_twins(path):
    twins, symbols = {}, {}
    for line in open(path):
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "twin":
            name, at, count = fields[1], int(fields[2], 16), int(fields[3])
            twins[name] = (at, count, [int(w, 16) for w in fields[4:]])
        elif fields[0] == "symbol":
            symbols[fields[1]] = int(fields[2], 16)
    return twins, symbols


def compare(name, rattle, twin, symbols):
    count, words, refs, whole = rattle
    at, twin_count, twin_words = twin
    problems = []
    if not whole:
        problems.append("the Rattle words are not whole")
    if count != len(words) or count != twin_count:
        return problems + [f"{count} words (printed {len(words)}), the twin has {twin_count}"]
    skip = set()
    for index in range(count):
        if index in skip:
            continue
        mine, theirs, pc = words[index], twin_words[index], at + 4 * index
        ref = refs.get(4 * index)
        if ref is None:
            if mine != theirs:
                problems.append(f"word {index}: {mine:08x}, the twin has {theirs:08x}")
            continue
        kind, target = ref
        if target not in symbols:
            problems.append(f"word {index}: no symbol {target}")
            continue
        if kind == "b26":
            if mine & 0xFC000000 != theirs & 0xFC000000 or mine & 0x03FFFFFF:
                problems.append(f"word {index}: branch {mine:08x} against {theirs:08x}")
            elif pc + 4 * sign(theirs & 0x03FFFFFF, 26) != symbols[target]:
                problems.append(f"word {index}: the twin's branch doesn't go to {target}")
        elif kind == "adrp":
            if index + 1 >= count:
                problems.append(f"word {index}: adrp at the end")
                continue
            skip.add(index + 1)
            add_mine, add_theirs = words[index + 1], twin_words[index + 1]
            if mine & 0x9F00001F != theirs & 0x9F00001F or mine & 0x60FFFFE0:
                problems.append(f"word {index}: adrp {mine:08x} against {theirs:08x}")
            elif add_mine & 0xFFC003FF != add_theirs & 0xFFC003FF or add_mine & 0x003FFC00:
                problems.append(f"word {index + 1}: add {add_mine:08x} against {add_theirs:08x}")
            else:
                pages = sign(((theirs >> 5) & 0x7FFFF) << 2 | (theirs >> 29) & 3, 21)
                got = (pc & ~0xFFF) + (pages << 12) + ((add_theirs >> 10) & 0xFFF)
                if got != symbols[target]:
                    problems.append(f"word {index}: the twin's adrp+add isn't {target}")
        else:
            problems.append(f"word {index}: unknown relocation {kind}")
    for offset in refs:
        if offset % 4 or offset // 4 >= count:
            problems.append(f"a relocation at {offset} is outside the words")
    return problems


def main():
    rattle = read_rattle(sys.argv[1])
    twins, symbols = read_twins(sys.argv[2])
    failed = 0
    for name in twins:
        if name not in rattle:
            print(f"{name}: missing from the Rattle dump")
            failed += 1
            continue
        problems = compare(name, rattle[name], twins[name], symbols)
        if problems:
            failed += 1
            print(f"{name}: FAIL")
            for problem in problems:
                print(f"  {problem}")
        else:
            print(f"{name}: {rattle[name][0]} words, {len(rattle[name][2])} relocations: same")
    for name in rattle:
        if name not in twins:
            print(f"{name}: has no twin")
            failed += 1
    print(f"{len(twins)} routines, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
