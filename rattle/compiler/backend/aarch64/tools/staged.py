#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bounded-memory compilation of trusted applications against indexed libraries.

The compiler driver supplies an escaped AnTT source query on standard input.
Only the reference elaborator translates Rattle. This script requests and
caches normal forms, discovers candidate owners and slices the wire encoder.
Exact reachability and method selection are still computed in AnTT.
"""
import collections
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "frontend"
HEADER = """from RattleReference.Prelude use List, [], none, some, false, true, ℕ, ◌∷◌, ◌++◌
from RattleIeee.Float use binary32, binary64
use RattleIeee.Arithmetic as A
use RattleIeee.Float as F
use RattleLanguage.Syntax as M
use RattleLanguage.Types as C
use RattleReference.Encoding.BuiltIn as B
use RattleReference.Prelude.Failures as E
"""
START = time.monotonic()


def report(text):
    print(f"[{time.monotonic()-START:.1f}s] {text}", file=sys.stderr, flush=True)


def digest(files):
    result = hashlib.sha256()
    for path in files:
        with path.open("rb") as f:
            result.update(hashlib.file_digest(f, "sha256").digest())
    return result.hexdigest()


def write(path, text):
    tmp = path.with_suffix(".partial")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def normal_words(text):
    if not text.endswith("[]"):
        raise ValueError(f"not an AnTT word list: {text[:180]}")
    words = text[:-2].replace(" ∷ ", " ").strip()
    if not words or not all(w.isascii() and w.isdigit() for w in words.split()):
        raise ValueError(f"bad word list: {text[:180]}")
    return words


@contextlib.contextmanager
def session(helper, parent, source, index=None):
    """Use fresh source every time. The checked session lasts until EOF."""
    with tempfile.TemporaryDirectory(prefix="active-", dir=parent) as scratch:
        work = Path(scratch)
        project = json.loads((FRONT / "antt-project.json").read_text())
        mounts = {k: str((FRONT / v).resolve()) for k, v in project["mounts"].items()}
        mounts["RattleA64"] = str(FRONT)
        if index:
            mounts["Build"] = str(index)
        project.update(name="PortStage", mounts=mounts)
        (work / "antt-project.json").write_text(json.dumps(project))
        (work / "src").mkdir()
        (work / "src/Lib.antt").write_text(source, encoding="utf-8")
        with subprocess.Popen([helper, "src/Lib.antt"], cwd=work, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as child:
            def get(name):
                child.stdin.write((name + "\n").encode("ascii"))
                child.stdin.flush()
                size = child.stdout.readline()
                if not size.strip().isdigit():
                    raise RuntimeError(f"query process stopped during {name}")
                n = int(size)
                data = child.stdout.read(n)
                if len(data) != n:
                    raise RuntimeError(f"truncated AnTT reply for {name}")
                answer = data.decode("utf-8")
                if answer.startswith("ERROR "):
                    raise RuntimeError(f"{name}: {answer[:400]}")
                if "‹out of reach " in answer:
                    raise ValueError(f"{name}: unavailable name in AnTT result")
                return answer

            if child.stdout.readline() != b"READY\n":
                raise RuntimeError("query module was not accepted by AnTT")
            yield get
            child.stdin.close()
            if child.wait():
                raise RuntimeError("query process failed")


def crate_source(query, count):
    prefix, marker, data = query.partition("\nrun = emit_stage0 resolved ")
    if not marker or not prefix.endswith("pub run : Output"):
        raise ValueError("expected a --stage0-libs source query")
    # Only replace the typed driver prefix. Never rewrite any source bytes.
    return (HEADER + """from Build.Every use value as resolved
from RattleA64 use Translation, program, error, prepare, source_crate, joined, ascii
from RattleA64.Batch use Piece, loaded, omitted, profile, piece
pub info : List ℕ
info = profile resolved
pub app : Translation
app = prepare resolved """ + data + "\n" +
        "".join(f"pub d{i} : Piece\nd{i} = piece resolved {i}\n" for i in range(1, count)))


def needed(app, count, aliases, get, library, extra, prebuilt):
    """Trace concrete references and conservatively include candidate methods.

    A reference may come from a closure nested several times inside an item.
    Fetch the declaring item, including its generated glue. Trait candidates
    are a worklist hint only. AnTT recomputes actual witnesses in the survey.
    """
    pending = collections.deque()
    seen = set()
    methods = collections.defaultdict(set)
    impls = collections.defaultdict(set)

    def queue(item):
        item = int(item)
        while item >= 1 << 32:
            item = (item >> 32) - 1
        item = aliases.get(item, item)
        if 0 < item < count and item not in seen:
            seen.add(item)
            pending.append(item)

    def inspect(s):
        for item in re.findall(r"M\.(?:function|static_pointer|named|impl_term|named_term|"
                                r"static_constant|thread_local_pointer|in_static|"
                                r"function_constant|c_function_pointer) (\d+)", s):
            queue(item)
        for trait, number in re.findall(r"M\.method \(M\.known \d+\) (\d+) (\d+)", s):
            index = int(number)
            if index not in methods[trait]:
                methods[trait].add(index)
                for ids in impls[trait]:
                    if index < len(ids):
                        queue(ids[index])
        for trait, body in re.findall(r"record \{trait = (\d+); generics = .*?; methods = ([^}]+)\}", s):
            ids = tuple(re.findall(r"\((\d+), ", body))
            if ids not in impls[trait]:
                impls[trait].add(ids)
                for index in methods[trait]:
                    if index < len(ids):
                        queue(ids[index])

    inspect(app)
    for item in extra:
        queue(item)
    accepted = {}
    skipped = {}
    computed = 0
    while pending:
        item = pending.popleft()
        file = library / str(item)
        if str(item) in prebuilt:
            result = prebuilt[str(item)]
        elif file.exists():
            result = file.read_text()
        else:
            result = get(f"d{item}")
            if not result.startswith(("loaded ", "omitted ")):
                raise ValueError(f"unexpected library response for {item}: {result[:100]}")
            write(file, result)
            computed += 1
            if computed % 100 == 0:
                report(f"translated {computed} library items, {len(pending)} pending")
        if result.startswith("loaded "):
            accepted[item] = result[7:]
            inspect(accepted[item])
        else:
            skipped[item] = result[8:]
    report(f"library candidates {len(seen)}, reused {len(seen)-computed}, omitted {len(skipped)}")
    return accepted, skipped


def relink(traits, app, accepted):
    drop, fn, mut, once = traits
    definitions = [app] + [accepted[i] for i in sorted(accepted)]
    lines = [HEADER, "from RattleLanguage.Value use Callee", "use RattleA64.Batch as L"]
    groups = []
    for start in range(0, len(definitions), 80):
        name = "g" + str(start)
        groups.append(name)
        group = " ++ ".join(definitions[start:start + 80])
        lines.append(f"abbrev {name} : List B.Definition\n{name} = {group}")
    lines.append("abbrev defs : List B.Definition\ndefs = " + " ++ ".join(groups))
    lines.append(f"""abbrev traits : L.Traits
traits = record {{ drop_id = {drop}; fn_id = {fn}; mut_id = {mut}; once_id = {once} }}
""")
    return "\n".join(lines)


def survey(helper, work, source, main):
    with session(helper, work, source + f"pub visit : L.Survey\nvisit = L.survey traits {main} defs\n") as get:
        plan = get("visit")
    if plan.startswith("L.missing "):
        return int(plan.split()[1])
    if plan == "L.exhausted":
        raise ValueError("reachability limit of 8192 function instances exceeded")
    if not plan.startswith("L.visits "):
        raise ValueError(f"unknown reachability result: {plan[:100]}")
    entries = re.findall(r"\((record \{id = \d+; generic_args = .*?\}), (\d+)\)", plan)
    order = {int(i): text for text, i in entries}
    if (not entries or len(entries) != plan.count("record {id =") or
            sorted(order) != list(range(len(entries)))):
        raise ValueError("incomplete or duplicate function index in AnTT output")
    return [order[i] for i in range(len(entries))]


def encode(helper, work, source, order):
    """Split the normal forms, keeping the full program's stable indices."""
    n = len(order)
    report(f"emitting {n} function instances")
    lines = [source, "abbrev order : List Callee\norder = " + " ∷ ".join(order) + " ∷ []",
             f"pub metadata : List ℕ\nmetadata = L.header traits defs order {n}"]

    def declare(i, k):
        name = f"p{i}n{k}"
        lines.append(f"pub {name} : List ℕ\n{name} = L.page traits defs order {i} {k}")
        if k > 1:
            declare(i, k // 2)
            declare(i + k // 2, k - k // 2)

    for start in range(0, n, 64):
        declare(start, min(64, n - start))
    with session(helper, work, "\n".join(lines) + "\n") as get:
        def part(i, k):
            path = work / f"p{i}n{k}"
            if path.exists():
                return path.read_text()
            try:
                words = normal_words(get(path.name))
            except RuntimeError as error:
                if k < 2 or "ResourceLimit" not in str(error):
                    raise
                words = part(i, k // 2) + " " + part(i + k // 2, k - k // 2)
            write(path, words)
            return words

        parts = [normal_words(get("metadata"))]
        for i in range(0, n, 64):
            parts.append(part(i, min(64, n - i)))
        return " ".join(parts) + "\n"


def checked_library(library, count):
    """Only accept positive, in-index item IDs and successful normal forms."""
    if not isinstance(library, dict):
        raise ValueError("expected a library item table")
    for key, value in library.items():
        if not (isinstance(key, str) and key.isascii() and key.isdigit()
                and str(int(key)) == key and 0 < int(key) < count
                and isinstance(value, str) and value.startswith("loaded ")):
            raise ValueError("malformed prebuilt library item")
    return library


def compile_stages(base, helper, index, query, count):
    library = base / "library"
    library.mkdir(exist_ok=True)
    unit = base / hashlib.sha256(query.encode()).hexdigest()
    unit.mkdir(exist_ok=True)
    product = unit / "program.mir"
    if product.exists():
        report("reusing the staged program")
        return product
    # A package can carry normal forms of piece(resolved, id). These
    # depend only on the indexed libraries. Keep app, survey, translations
    # of any new items and generated code local to the caller.
    prebuilt = {}
    bundled = index / f"stage0-{base.name}.json"
    if bundled.is_file():
        prebuilt = checked_library(json.loads(bundled.read_text(encoding="utf-8")), count)
        report(f"bundled library items {len(prebuilt)}")
    with session(helper, unit, crate_source(query, count), index) as get:
        profile = list(map(int, normal_words(get("info")).split()))
        if len(profile) < 5 or profile[0] != count or (len(profile) - 5) % 2:
            raise ValueError("index size or external definitions changed")
        traits = profile[1:5]
        aliases = dict(zip(profile[5::2], profile[6::2]))
        saved = unit / "application"
        if not saved.exists():
            result = get("app")
            if not result.startswith("program "):
                raise ValueError(f"reference front end: {result[:400]}")
            write(saved, result)
        _, entry, app = saved.read_text().split(" ", 2)
        main = int(entry)
        report(f"checked application, entry {main}, {count} indexed items")
        extra = []
        while True:
            accepted, skipped = needed(app, count, aliases, get, library, extra, prebuilt)
            source = relink(traits, app, accepted)
            order = survey(helper, unit, source, main)
            if isinstance(order, list):
                break
            missing = order
            while missing >= 1 << 32:
                missing = (missing >> 32) - 1
            owner = aliases.get(missing, missing)
            if not (0 < owner < count) or owner in accepted or owner in skipped:
                raise ValueError(f"unavailable item {order} (owner {owner}) {skipped.get(owner, '')}")
            extra.append(owner)
    # A checkpoint is usable only with the same order, types and definitions.
    batch = unit / digest_text(source + "\n" + "\n".join(order))
    batch.mkdir(exist_ok=True)
    words = encode(helper, batch, source, order)
    write(product, words)
    return product


def digest_text(s):
    return hashlib.sha256(s.encode()).hexdigest()


def signature(index, helper):
    """Match only a bundle built with the same worker, sources and index."""
    table = index / "src/Every.antt"
    data = table.read_bytes()
    count = 1 + max(int(item[1]) for item in re.finditer(rb"record \{id = (\d+); name = ", data))
    del data
    files = [Path(__file__), helper, table, index / "src/Lib.antt"]
    for directory in [FRONT, ROOT / "../../../reference", ROOT / "../../../logic/semantics",
                      ROOT / "../../../logic/guarantees/typecheck", ROOT / "../../../antt/lib"]:
        files.extend(sorted(directory.rglob("*.antt")))
    return count, digest(files)


def main():
    os.umask(0o077)
    query = sys.stdin.buffer.read().decode("utf-8")
    index, cache = (Path(arg).resolve() for arg in sys.argv[1:])
    exe = os.environ.get("RATTLE_A64_QUERY", "rattle-antt-query")
    helper = shutil.which(exe)
    if not helper:
        raise ValueError("build tools/queries or set RATTLE_A64_QUERY to rattle-antt-query")
    helper = Path(helper).resolve()
    count, key = signature(index, helper)
    base = cache / key
    base.mkdir(parents=True, exist_ok=True)
    report(f"opening {count} library entries")
    with (base / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = compile_stages(base, helper, index, query, count)
        with path.open("rb") as src:
            shutil.copyfileobj(src, sys.stdout.buffer)
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    report(f"maximum single worker RSS {peak / 1024:.0f} MiB")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as err:
        sys.exit(f"staged build: {err}")
