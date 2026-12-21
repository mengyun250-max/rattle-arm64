# SPDX-License-Identifier: Apache-2.0
"""Render the checked function inputs. No names or paths enter the AnTT text."""
import shutil
import struct
from dataclasses import dataclass
from pathlib import Path

from certificate import list_of, raw


AUTOMATIC = {"selector": "Selector", "control": "ControlCorrect", "invoke": "ControlCorrect"}
BASE = Path(__file__).parent


@dataclass(frozen=True)
class Site:
    pc: int
    caller: str


def direct_site(elf, symbols, dest, span, requested):
    """Find a BL outside the callee. AnTT checks its encoding and actual transfer."""
    found = set()
    for caller, start, size in symbols:
        if start < dest + span and dest < start + size:
            continue
        if requested is not None and not start <= requested < start + size:
            continue
        for pc in range(start, start + size, 4):
            if requested is not None and pc != requested:
                continue
            word, = struct.unpack_from("<I", elf, pc)
            if word & 0xfc000000 != 0x94000000:
                continue
            delta = (word & 0x1ffffff) - (word & 0x2000000)
            if pc + 4 * delta == dest:
                found.add(Site(pc, caller))
    if not found:
        raise ValueError("no external BL to the selected function at the requested site")
    if len(found) != 1:
        raise ValueError("multiple BL sites or overlapping symbols; select a unique --call-site")
    return found.pop()


def instance_template(src, name, folder):
    def read(file):
        return (BASE / file).read_text(encoding="utf-8")

    template = read(f"{folder}/Instance.antt.in")
    if folder != "selector":
        return template
    mode = "selector" if name == "selector" else "control"
    template = template.replace("@CHECKER@", AUTOMATIC[mode])
    template = read(f"{mode}/Result.antt.in").replace("@INSTANCE@", template)
    if name in ("invoke", "debit"):
        template = read("control/Invocation.antt.in").replace("@CONTROL@", template)
    if name == "debit":
        shutil.copyfile(BASE / "control/Debit.antt", src / "Debit.antt")
        template = read("control/Total.antt.in").replace("@CONTROL@", template)
        template = read("control/InvokeDebit.antt.in").replace("@TOTAL@", template)
    for key in ("Grammar", "Shapes"):
        template = template.replace(f"@{key.upper()}@", read(f"selector/{key}.antt.in").strip())
    return template


def bind_input(template, start, code, body, depth, crates, ident, site, call_word):
    base = min(start, site.pc) if site else start
    expression = "0"
    if site:
        units = list_of(f"({raw(fs)}, {raw(ds)})" for fs, ds in crates)
        template = (template.replace("@CRATES@", units).replace("@DEPTH@", str(depth))
                    .replace("@ID@", str(ident)).replace("@SITE@", hex(site.pc)))
        expression = f"cond (eqb a {site.pc - base}) 0x{call_word:08x} 0"
    for i in reversed(range(len(code))):
        offset = start - base + 4 * i
        expression = f"cond (eqb a {offset}) 0x{code[i]:08x}\n    ({expression})"
    return (template.replace("@WORDS@", expression).replace("@MIR@", list_of(map(str, body)))
            .replace("@PC@", hex(start)).replace("@BASE@", hex(base)))
