#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build a relocatable Linux AArch64 bundle from a clean, built checkout."""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import sys
sys.dont_write_bytecode = True
import compact_index
import tomllib

backend = Path(__file__).resolve().parents[1]
root = backend.parents[3]
parser = argparse.ArgumentParser()
parser.add_argument("driver", type=Path)
parser.add_argument("antt", type=Path)
parser.add_argument("output", type=Path)
parser.add_argument("--core-index", type=Path, help="compact index from tools/core-index.sh")
parser.add_argument("--compiler-index", type=Path, help="trusted std plus compiler libraries from tools/compiler-index.sh")
parser.add_argument("--compiler-cache", type=Path, help="private staged cache built with --compiler-index")
parser.add_argument("--parser", type=Path, help="standalone stdin parser compiled from bootstrap/parse.rt")
parser.add_argument("--elf-writer", type=Path, help="compiled bootstrap/elf.rt")
parser.add_argument("--query-worker", type=Path, help="rattle-antt-query from tools/queries")
parser.add_argument("--seed", type=Path, help="second generation of bootstrap/seed.rt")
parser.add_argument("--native-driver", type=Path, help="compiled bootstrap/driver.rt")
parser.add_argument("--native-std", type=Path, help="compiled bootstrap/std/main.rt (with --modules)")
parser.add_argument("--library-cache", type=Path, help="private trusted --staged directory for matching indexed library terms")
args = parser.parse_args()
if args.compiler_index and not args.native_std:
    parser.error("--compiler-index needs --native-std")
if (args.compiler_cache or args.parser) and not args.compiler_index:
    parser.error("--compiler-cache and --parser require --compiler-index")
if args.library_cache and not (args.core_index and args.query_worker):
    parser.error("--library-cache needs both --core-index and --query-worker")
if args.native_std and not (args.native_driver and args.core_index and args.query_worker):
    parser.error("--native-std needs --native-driver, --core-index and --query-worker")
if args.native_driver and not args.seed:
    parser.error("--native-driver needs --seed")

def output(*cmd, cwd=root):
    return subprocess.check_output(cmd, cwd=cwd, text=True).strip()

version = tomllib.loads((backend/"Cargo.toml").read_text())["package"]["version"]
tag = f"rattle-aarch64-{version}-linux-arm64"
commit = output("git", "rev-parse", "HEAD")
files = {}

def add(name, value, executable=False):
    files[str(name)] = (value, executable)

def notice(path):
    return path.name.upper().startswith(("LICENCE","LICENSE","UNLICENSE","COPYRIGHT","COPYING","AUTHORS","NOTICE"))

def include_tree(path, prefix, predicate):
    # Materialize symlinks in the project's mount tree. A distribution is
    # self-contained and doesn't need symlink support on shared storage.
    for directory, dirs, names in os.walk(path, followlinks=True):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in ("target", "__pycache__"))
        for name in sorted(names):
            file = Path(directory)/name
            if predicate(file):
                add(Path(prefix)/file.relative_to(path), file, file.suffix in (".sh", ".py"))

for exe in filter(None, (args.driver, args.antt, args.elf_writer, args.query_worker, args.seed, args.native_driver, args.native_std, args.parser)):
    head = exe.read_bytes()[:20]
    if head[:6] != b"\x7fELF\x02\x01" or head[18:20] != b"\xb7\0":
        raise SystemExit(f"expected AArch64 Linux binaries: {exe}")
if not output(str(args.driver.absolute()), "--version").startswith("rattle-aarch64 " + version + " "):
    raise SystemExit("driver version differs from Cargo.toml")

optional = []

def library_cache(label, directory, count, key):
    if not directory:
        return {}
    # Only pure library normal forms are distributable here. Never package a
    # user program, MIR file, path, diagnostic, or another cache namespace.
    cache = directory / key / "library"
    if not cache.is_dir():
        raise SystemExit("no library cache for this exact front end, worker and index")
    pieces = {}
    for entry in sorted(cache.iterdir()):
        if entry.name.isascii() and entry.name.isdigit() and not entry.is_symlink() and entry.is_file():
            value = entry.read_text(encoding="utf-8")
            if value.startswith("loaded "):
                pieces[entry.name] = value
    if not pieces:
        raise SystemExit("no reusable indexed library definitions")
    data = json.dumps(staged.checked_library(pieces, count), ensure_ascii=False, separators=(",", ":"))
    add(f"{label}/stage0-{key}.json", data.encode("utf-8"))
    optional.append(f"  # Includes {len(pieces)} precomputed library entries in {label}.")
    return pieces


def native_table(label, count, pieces):
    # Length-prefixed trusted normal forms, with numeric IDs only.
    # An empty table activates on-demand translation for every item.
    table = bytearray(f"RASTD1\n{count}\n{len(pieces)}\n", "ascii")
    for item in sorted(pieces, key=int):
        term = pieces[item].encode("utf-8")
        table.extend(f"{item} {len(term)}\n".encode("ascii"))
        table.extend(term)
    if len(table) >= 64 << 20:
        raise SystemExit("native library table exceeds 64 MiB")
    add(f"{label}/stage0.native", bytes(table))


if args.library_cache or args.native_std:
    import staged
    count, key = staged.signature(args.core_index, args.query_worker)
    pieces = library_cache("core-index", args.library_cache, count, key)
if args.core_index:
    for module in ("Lib.antt", "Every.antt"):
        add("core-index/src/" + module, args.core_index / "src" / module)
    add("core-index/antt-project.json", compact_index.project(root / "core-index"))
    manifest = args.core_index / "crates.txt"
    crates = manifest.read_text().splitlines() if manifest.exists() else ["core"]
    if not crates or crates[0] != "core" or any(not name.isidentifier() for name in crates):
        raise SystemExit("invalid indexed crate manifest")
    if args.native_std:
        if "std" not in crates or not 1 < count <= 131072:
            raise SystemExit("--native-std needs a supported std index")
        native_table("core-index", count, pieces)
        add("bin/rattle-a64-std", args.native_std, True)
        optional.append("  ./bin/rattle-native --unproved --std examples/indexed/stdout.rt -o ./native-stdout")
        optional.append('  ./native-stdout; echo "$?"  # Rattle std on ARM64 and 20')
        optional.append("  # --std uses the bundled AnTT worker and needs no Python or writable cache.")
        optional.append("  (cd rattle/compiler/backend/aarch64 && bash tests/files.sh ../../../../bin/rattle-native)")
    add("core-index/crates.txt", ("\n".join(crates) + "\n").encode())
    sources = list(crates)
    examples = ["layout.rt", "options.rt"]
    if "alloc" in crates:
        sources.append("bump")
        examples.extend(["libraries.rt", "vector.rt", "objects.rt"])
        optional.append("  ./bin/rattle-aarch64 --unproved --core-index ./core-index --extern alloc "
                        "--crate bump=rattle/library/bump/src/lib.rt examples/indexed/vector.rt -o ./vector")
        optional.append('  ./vector; echo "$?"  # 56')
    if "std" in crates:
        examples.extend(["stdout.rt", "platform.rt", "thread_runtime.rt"])
        tied = "rattle/tests/programs/tied/src/main.rt"
        add(tied, root / tied)
        optional.append("  ./bin/rattle-aarch64 --unproved --core-index ./core-index --extern std "
                        "examples/indexed/stdout.rt -o ./stdout")
        optional.append('  ./stdout; echo "$?"  # Rattle std on ARM64 and 20')
    for name in sources:
        directory = f"rattle/library/{name}/src"
        include_tree(root / directory, directory, lambda f: f.suffix == ".rt" or notice(f))
    for name in examples:
        add("examples/indexed/" + name, backend / "tests/indexed" / name)
    optional.append("  ./bin/rattle-aarch64 --unproved --core-index ./core-index examples/indexed/layout.rt -o ./layout")
if args.compiler_index:
    index = args.compiler_index
    names = ["limits", "base", "syntax"]
    manifest = index / "crates.txt"
    paths = {name: name for name in names}
    extensions = {"encoding": "encoding", "pool": "pool", "memo": "base/memo",
                  "stack": "base/stack", "walk": "base/walk",
                  "parallel": "pool/parallel", "expansion": "syntax/expand"}
    contents = manifest.read_text().splitlines()
    if contents == crates + names + list(extensions):
        paths.update(extensions)
    elif contents != crates + names:
        raise SystemExit("expected a syntax or extended compiler index built on this std index")
    # The prefix contains each original item table. The last lookup table
    # changes when the compiler crates are appended. Never transfer a
    # cached normal form between these two index namespaces.
    prefix, sep, _ = (args.core_index / "src/Every.antt").read_bytes().partition(b"\nabbrev last :")
    with (index / "src/Every.antt").open("rb") as stream:
        if not prefix or not sep or stream.read(len(prefix)) != prefix:
            raise SystemExit("compiler index does not extend this std index")
    del prefix, _
    size, signature = staged.signature(index, args.query_worker)
    if not count < size <= 131072:
        raise SystemExit("unsupported compiler index size")
    package = "compiler-index"
    for module in ("Lib.antt", "Every.antt"):
        add(f"{package}/src/{module}", index / "src" / module)
    add(f"{package}/crates.txt", manifest)
    add(f"{package}/antt-project.json", compact_index.project(root / package))
    terms = library_cache(package, args.compiler_cache, size, signature)
    native_table(package, size, terms)
    for path in paths.values():
        directory = f"rattle/compiler/{path}/src"
        include_tree(root / directory, directory, lambda f: f.suffix == ".rt" or notice(f))
    optional.append("  # Optional compiler crates are in a separate trusted index.")
    optional.append('  cat compiler-index/crates.txt')
    add("examples/indexed/compiler_syntax.rt", backend / "tests/indexed/compiler_syntax.rt")
    optional.append('  # Rebuild the parser test with the optional compiler index (memory intensive).')
    optional.append('  ./bin/rattle-native --unproved --std --core-index "$PWD/compiler-index" '
                    '--extern syntax examples/indexed/compiler_syntax.rt -o ./syntax-test')
    optional.append('  ./syntax-test; echo "$?"  # 63')
    if "parallel" in paths:
        add("examples/indexed/compiler_jobs.rt", backend / "tests/indexed/compiler_jobs.rt")
        optional.append('  # Run a job on the compiler\'s worker pool.')
        optional.append('  ./bin/rattle-native --unproved --std --core-index "$PWD/compiler-index" '
                        '--extern encoding --extern pool --extern memo --extern stack --extern walk '
                        '--extern parallel examples/indexed/compiler_jobs.rt -o ./jobs')
        optional.append('  ./jobs; echo "$?"  # 57')
    if args.parser:
        add("bin/rattle-parse", args.parser, True)
        optional.append('  # Fast syntax inspection of a single UTF-8 file. Does not check types or contracts.')
        optional.append('  ./bin/rattle-parse < examples/calls.rt')
        optional.append('  bash rattle/compiler/backend/aarch64/tests/parse.sh ./bin/rattle-parse')
if args.elf_writer:
    add("bin/rattle-a64-elf",args.elf_writer,True)
    optional.append("  ./bin/rattle-aarch64 --unproved --elf-writer ./bin/rattle-a64-elf examples/bytes.rt -o ./bytes")
    optional.append("  ./bin/rattle-aarch64 --unproved --linker ./bin/rattle-a64-elf "
                    "rattle/compiler/backend/aarch64/bootstrap/elf.rt -o ./second")
    # The bundled ELF writer can itself come from either instruction
    # selector. Compare two generations produced with the same selector.
    optional.append("  ./bin/rattle-aarch64 --unproved --linker ./second "
                    "rattle/compiler/backend/aarch64/bootstrap/elf.rt -o ./third")
    optional.append("  cmp ./second ./third")
if args.seed:
    add("bin/rattle-a64-seed", args.seed, True)
    optional.append("  ./bin/rattle-aarch64 --unproved --rattle-backend "
                    "examples/calls.rt -o ./native-calls")
    optional.append('  ./native-calls; echo "$?"  # 73')
if args.native_driver:
    banner = output(str(args.native_driver.absolute()), "/", "--version")
    if not banner.startswith("rattle-native " + version + " "):
        raise SystemExit("native driver version differs from Cargo.toml")
    add("bin/rattle-native", backend/"tools/rattle-native.sh", True)
    add("libexec/rattle-native", args.native_driver, True)
    optional.append("  ./bin/rattle-native --unproved examples/process.rt -o ./process")
    optional.append('  ./process; echo "$?"  # 71')
    optional.append("  ./bin/rattle-native --unproved examples/impl_result.rt -o ./parcel")
    optional.append('  ./parcel; echo "$?"  # 102')
    optional.append("  ./bin/rattle-native --unproved examples/dyn_mut.rt -o ./counter")
    optional.append('  ./counter; echo "$?"  # 80')
    optional.append("  ./bin/rattle-native --unproved --modules --crate scale=examples/multi/scale/lib.rt "
                    "examples/multi/app/main.rt -o ./perimeter")
    optional.append('  ./perimeter; echo "$?"  # 28')
    optional.append("  bash rattle/compiler/backend/aarch64/tests/native-driver.sh .")
if args.query_worker:
    add("bin/rattle-antt-query", args.query_worker, True)
    optional.append("  # --staged DIR requires Python 3.11+ and a private cache. See PORT.md.")
extra_examples = "\n".join(optional)
add("bin/antt",args.antt,True)
add("libexec/rattle-aarch64",args.driver,True)
add("bin/rattle-aarch64",b'''#!/bin/sh
set -eu
base=$(dirname "$(dirname "$(readlink -f "$0")")")
export RATTLE_A64_ROOT="$base/rattle/compiler/backend/aarch64"
export ANTT="$base/bin/antt"
if [ -x "$base/bin/rattle-a64-seed" ]; then
    export RATTLE_A64_SEED="$base/bin/rattle-a64-seed"
fi
if [ -x "$base/bin/rattle-antt-query" ]; then
    export RATTLE_A64_QUERY="$base/bin/rattle-antt-query"
fi
exec "$base/libexec/rattle-aarch64" "$@"
''',True)
for tree in ["rattle/antt/lib", "rattle/reference", "rattle/logic/semantics", "rattle/logic/guarantees/typecheck"]:
    include_tree(root/tree, tree, lambda f: f.suffix==".antt" or f.name=="antt-project.json")
for rel in output("git","ls-files",cwd=backend).splitlines():
    file=backend/rel
    if file.suffix in {".S",".md",".lock",".toml",".rt",".rs",".antt",".sh",".py",".json"}:
        add(file.relative_to(root),file,file.suffix in (".sh",".py"))
        if rel.startswith("examples/"):
            add(rel,file)
add("PORT.md", backend/"README.md")
add("REVISION", (commit+"\n").encode())
add("README.txt", f"""Rattle ARM64 {version} · Linux AArch64 / glibc
Experimental unproved target. Trusted source files only.
Source https://github.com/mengyun250-max/rattle-arm64/tree/{commit}
Includes AnTT and reference modules. No network, Cargo or Git needed to run.
Extract to an executable Linux filesystem. From this folder run

  ./bin/rattle-aarch64 --unproved examples/calls.rt -o ./calls
  ./calls
  echo "$?"    # 73
  ./bin/rattle-aarch64 --unproved examples/echo.rt -o ./echo
  printf 'Rattle ARM64\\n' | ./echo

{extra_examples}

仅适用于 Linux ARM64 glibc 环境。请解压到可执行的 Linux 目录。
使用 --unproved 编译可信源码。--staged 和 --stage0-std 需要 Python 3.11 以上版本及私有缓存。
已运行 Sculta-Rattle 0.1.0。完整标准库、独立于 AnTT 的编译器自举与 ARM 指令证明仍待完成。
详见 PORT.md 和 rattle/compiler/backend/aarch64/。
""".encode())

for f in ["LICENSE","NOTICE","antt/NOTICE.md","antt/LICENSE","rattle/LICENSE","rattle/NOTICE"]:
    add(f,root/f)
for tree in ["rattle/third_party","rattle/library/third_party","antt/third_party",
             "rattle/reference", "rattle/logic/semantics", "rattle/logic/guarantees/typecheck", "rattle/antt/lib"]:
    include_tree(root/tree,tree,notice)
registry=Path(os.environ.get("CARGO_HOME",Path.home()/".cargo"))/"registry/src"
packages=output("cargo","tree","-p","antt","--locked","--offline","--prefix","none","--format","{p}", cwd=root/"antt")
if args.query_worker:
    packages += "\n" + output("cargo", "tree", "--locked", "--offline", "--prefix", "none",
                              "--format", "{p}", cwd=backend/"tools/queries")
for name,vers in set(re.findall(r"^([\w-]+) v(\S+)(?: \(\*\))?$",packages,re.MULTILINE)):
    crate=f"{name}-{vers}"
    folder=next(registry.glob("*/"+crate))
    include_tree(folder,"notices/crates/"+crate,notice)
    if not any(k.startswith("notices/crates/"+crate+"/") for k in files):
        raise SystemExit(f"missing license for {crate}")
rust=Path(output("rustc","--print","sysroot"))/"share/doc/rust/COPYRIGHT-library.html"
add("notices/rust/"+rust.name,rust)

def write_entry(tar,path,data,mode):
    info=tarfile.TarInfo(tag+"/"+path)
    info.size=len(data)
    info.mode=mode
    info.mtime=0
    tar.addfile(info,io.BytesIO(data))

args.output.mkdir(parents=True,exist_ok=True)
artifact=args.output/(tag+".tar.gz")
with artifact.open("wb") as file, gzip.GzipFile(filename="",mode="wb",fileobj=file,mtime=0,compresslevel=5) as zipfile:
    with tarfile.open(mode="w|", fileobj=zipfile) as tar:
        manifest=[]
        for path,(part,mode) in sorted(files.items()):
            data=part if isinstance(part,bytes) else part.read_bytes()
            manifest.append(hashlib.sha256(data).hexdigest()+"  "+path+"\n")
            write_entry(tar,path,data,0o755 if mode else 0o644)
        write_entry(tar,"SHA256SUMS","".join(manifest).encode(),0o644)
digest=hashlib.sha256(artifact.read_bytes()).hexdigest()
artifact.with_name(artifact.name+".sha256").write_text(digest+"  "+artifact.name+"\n")
print(artifact, artifact.stat().st_size, digest)
