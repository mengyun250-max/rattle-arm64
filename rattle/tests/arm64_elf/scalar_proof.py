# SPDX-License-Identifier: Apache-2.0
"""Render the checked function inputs. No names or paths enter the AnTT text."""
import shutil
import struct
from dataclasses import dataclass
from pathlib import Path

from certificate import list_of, raw


AUTOMATIC = {"selector": "Selector", "total": "Selector", "control": "ControlCorrect",
             "counted": "ControlCorrect", "invoke": "ControlCorrect",
             "forward": "ControlCorrect", "forward-total": "ControlCorrect",
             "process": "ControlCorrect"}
FORWARD = ("forward", "forward-total", "charged", "process")
DEBIT = ("debit", "charged")
DIRECT = ("invoke", "debit", *FORWARD)
UNIVERSAL = ("total", "counted")
LINKED = (*UNIVERSAL, *DIRECT)
BASE = Path(__file__).parent


@dataclass(frozen=True)
class Site:
    pc: int
    caller: str
    start: int
    size: int


@dataclass(frozen=True)
class Wrapper:
    ident: int
    payload: bytes
    words: tuple[int, ...]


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
                found.add(Site(pc, caller, start, size))
    if not found:
        raise ValueError("no external BL to the selected function at the requested site")
    if len(found) != 1:
        raise ValueError("multiple BL sites or overlapping symbols; select a unique --call-site")
    return found.pop()


def constant_mutations(code):
    # Probe at most one word of each kind to bound the number of full
    # negative checks even on functions with many literal assignments.
    first = {}
    for index, word in enumerate(code):
        kind = {0xd2800006: "movz", 0x92800006: "movn", 0xf2800006: "movk"}.get(word & 0xff80001f)
        if kind:
            first.setdefault(kind, (index, 1 << 5))
        elif word & 0xff8003ff == 0xb20003e6:
            first.setdefault("orr_mask", (index, 1 << 10))
    return [(kind, i, bit) for kind, (i, bit) in first.items()]


def instance_template(src, name, folder):
    def read(file):
        return (BASE / file).read_text(encoding="utf-8")

    template = read(f"{folder}/Instance.antt.in")
    if folder != "selector":
        return template
    memory = "process" if name == "process" else "selector"
    imports = "from native.Bool use eqb\nfrom std.Bool use false" if memory == "selector" else ""
    template = template.replace("@MAP_IMPORTS@", imports)
    template = template.replace("@MAP@", read(f"{memory}/Map.antt.in").strip())
    mode = "selector" if name in ("selector", "total") else "control"
    template = template.replace("@CHECKER@", AUTOMATIC[mode])
    template = read(f"{mode}/Result.antt.in").replace("@INSTANCE@", template)
    if name in LINKED:
        template = read("control/Linked.antt.in").replace("@RESULT@", template)
    if name in UNIVERSAL:
        template = read("selector/Words.antt.in").replace("@LINKED@", template)
        template = read(f"{mode}/TotalWords.antt.in").replace("@WORDS_PROOF@", template)
    if name in DIRECT:
        template = read("control/Invocation.antt.in").replace("@LINKED@", template)
    if name in DEBIT:
        shutil.copyfile(BASE / "control/Debit.antt", src / "Debit.antt")
        template = read("control/Total.antt.in").replace("@CONTROL@", template)
        template = read("control/InvokeDebit.antt.in").replace("@TOTAL@", template)
    if name in FORWARD:
        template = read("control/Forward.antt.in").replace("@INVOCATION@", template)
    if name in ("forward-total", "process"):
        template = read("control/Always.antt.in").replace("@FORWARD@", template)
        top = "process/Entry" if name == "process" else "control/ForwardTotal"
        template = read(f"{top}.antt.in").replace("@ALWAYS@", template)
    if name == "charged":
        template = read("control/Charged.antt.in").replace("@FORWARD@", template)
    for key in ("Grammar", "Shapes"):
        template = template.replace(f"@{key.upper()}@", read(f"selector/{key}.antt.in").strip())
    return template


def bind_input(template, start, code, body, depth, crates, ident, site, call_word, caller=None):
    image = {start + 4 * i: word for i, word in enumerate(code)}
    if "@CRATES@" in template:
        units = list_of(f"({raw(fs)}, {raw(ds)})" for fs, ds in crates)
        template = (template.replace("@CRATES@", units).replace("@DEPTH@", str(depth))
                    .replace("@ID@", str(ident)))
    if site:
        template = template.replace("@SITE@", hex(site.pc))
        if caller:
            template = (template.replace("@CALLER_MIR@", list_of(map(str, caller.payload)))
                        .replace("@CALLER_ID@", str(caller.ident))
                        .replace("@CALLER_PC@", hex(site.start)))
            image.update({site.start + 4 * i: word for i, word in enumerate(caller.words)})
        # Represent the BL once, also when mutating this word for a negative test.
        image[site.pc] = call_word
    base = min(image)
    expression = "0"
    for pc, word in sorted(image.items(), reverse=True):
        expression = f"cond (eqb a {pc - base}) 0x{word:08x}\n    ({expression})"
    return (template.replace("@WORDS@", expression).replace("@MIR@", list_of(map(str, body)))
            .replace("@PC@", hex(start)).replace("@BASE@", hex(base)))
