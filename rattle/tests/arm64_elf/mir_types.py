# SPDX-License-Identifier: Apache-2.0
"""Materialize Rattle.mir.types for standalone AnTT, as in reference/mounts.

Rattle normally supplies this module in-memory when it checks the crate.
Only reproduce the data declarations required by the upstream Grammar and
Items modules. No parsing of MIR bytes, evaluating MIR or emitting code here.
"""
from pathlib import Path
import re

SOURCE = Path(__file__).resolve().parents[2] / "compiler" / "mir" / "src"
HELD = ("Body", "Constants", "Repeated", "List", "SystemCall")
SCALARS = {s: "ℕ" for s in ("u32", "u64", "u128", "ItemId", "TermIndex", "Local")}
SCALARS.update({"bool": "Boolean", "i64": "ℤ", "(u64, u64)": "(ℕ × ℕ)"})
HEADER = """-- Copyright 2026 Anthropic PBC
-- SPDX-License-Identifier: Apache-2.0
-- Derived from compiler/mir/src by tests/arm64_elf/mir_types.py.
-- Data declarations only. Grammar, meaning and denotation come from Rattle.
from Prim.Native.Nat use ℕ
from RattleIntegers.Integer use ℤ
from std.Bool use Bool as Boolean
from std.Option use Option
"""


def declarations(source=SOURCE):
    names = {}
    out = [HEADER]

    def ty(name):
        if name in SCALARS:
            return SCALARS[name]
        if name in HELD:
            params.add(name)
            return name
        for container in ("List", "Option"):
            if name.startswith(container + "<") and name.endswith(">"):
                if container in HELD:
                    params.add(container)
                return f"({container} {ty(name[len(container)+1:-1])})"
        ref, dependencies = names[name]
        params.update(dependencies)
        return "(" + " ".join([ref] + dependencies) + ")" if dependencies else ref

    for module in ("ty", "operator", "rvalue", "constant", "item", "body"):
        text = (source / f"{module}.rt").read_text(encoding="utf-8")
        for kind, name, body in re.findall(r"^pub (enum|struct) (\w+)(?:<'a>)? \{(.*?)\n}", text, re.M | re.S):
            if name in HELD or name in ("BodyBuf", "ConstantBuf"):
                continue
            ident = f"{module}-{name}"
            params = set()
            fields = []
            body = re.sub(r"//.*", "", body).replace("<'a>", "").replace("<'a, ", "<")
            for line in body.splitlines():
                line = line.strip().removesuffix(",")
                if not line:
                    continue
                if kind == "struct":
                    field, member = line.removeprefix("pub ").split(": ")
                    fields.append(f"  pub {field} : {ty(member)}")
                else:
                    variant, _, args = line.partition("(")
                    if variant == "Type":
                        variant = "«Type»"
                    members = [ty(a) for a in args[:-1].split(", ")] if args else []
                    fields.append(f"  {variant} : " + "".join(a + " → " for a in members) + ident)
            held = [h for h in HELD if h in params]
            names[name] = (ident, held)
            if kind == "enum" and params:
                fields = [field + " " + " ".join(held) for field in fields]
            keyword = "record" if kind == "struct" else "data"
            binder = "".join(f" ({p} : {'Type 0 → Type 0' if p == 'List' else 'Type 0'})"
                             for p in held)
            out.append(f"pub {keyword} {ident}{binder} : Type 0 where\n" + "\n".join(fields) + "\n")
    return "\n".join(out)


if __name__ == "__main__":
    print(declarations(), end="")
