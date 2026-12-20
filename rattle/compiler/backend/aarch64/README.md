# Rattle on Linux AArch64

This fork adds a small, experimental, **unproved** native code generator.
It accepts freestanding Rattle files through the original AnTT reference
front end and emits little-endian Linux ELF64. Only use trusted source code.
The x86-64 refinement theorem does not cover this backend.

## Build and run

Run from the repository root on Linux with the pinned Rust nightly and a
working C toolchain. Keep the repository symlinks intact.

```sh
(cd antt && cargo build --release --locked -p antt)
export ANTT="$PWD/antt/target/release/antt"
cd rattle/compiler/backend/aarch64
cargo build --release --offline
target/release/rattle-aarch64 --unproved examples/calls.rt -o /tmp/calls
/tmp/calls
echo "$?"   # 73
```

Run `cargo test --offline` for the backend, `"$ANTT" check --no-cache frontend/src`
for the AnTT bridge and `bash tests/smoke.sh` for source-to-execution checks.
From a source checkout, run `bash tests/upstream.sh` for original reference
programs and a module from the Rattle optimizing backend.
For cross-compilation on Linux the smoke script expects `qemu-aarch64`.
Use an executable temporary directory. The native executable needs no
dynamic loader. The compiler itself needs AnTT and the matching source tree.
If you move the binary, set `RATTLE_A64_ROOT` to this directory.

## Scope

- Safe `fn main() -> u8` or `fn main()`. The latter exits with zero.
- Byte strings, static objects, interior address relocations and
  single-thread zeroed storage for promoted constants. ELF separates code,
  read-only data and writable data. No native thread creation is available.
- Linux `argv` and `envp` bounds via `core::process::inputs()`. See
  [args.rt](examples/args.rt) for raw arguments, including the program path.
- Integer scalars through 64 bits, bool, control flow, direct calls, simple
  scoped storage and scalar loads and stores. Eight parameters and a 32 KiB
  frame are the current limits.
- Width-aware rotations, bit counts, saturating integer arithmetic and
  conversions. See [bitops.rt](examples/bitops.rt) and [saturated.rt](examples/saturated.rt).
  The native runtime uses addresses for exposed pointers. It does not
  track provenance or validate arbitrary pointer accesses.
  [wide.rt](examples/wide.rt) exercises overflow flags, carry-in, borrow-in
  and two-word products of signed and unsigned integers up to 64 bits.
- [int128.rt](examples/int128.rt) uses u128 and i128 literals, statics,
  full-width arithmetic, signed division and remainder, shifts, rotations
  and integer casts. The private calling convention passes 128-bit values
  by address. Floating conversions to or from these types, saturating
  128-bit arithmetic and 128-bit atomic operations remain unsupported.
- Reachability and monomorphization for direct calls and statically resolved
  methods, including array destructors. The worklist stops at 2048 instances.
  Dynamic dispatch and indirect calls are unsupported.
- Enum construction and matching, including explicit discriminants, static
  enum values and pointer niches. [niche.rt](examples/niche.rt) demonstrates
  a pointer-sized optional reference. Tag widths are limited to eight bytes.
- Structs, arrays, repeated initializers, fields, checked array indexes, nested value copies and
  aggregate returns. The bridge uses RattleLanguage.Layout to choose field
  offsets. Cross-function aggregate transfers use a private by-address ABI,
  with a result area in x8. They are internal calls only.
- Scalar f32 and f64 arithmetic, comparisons, exact numeric conversions,
  fused multiply-add, five rounding operations, sign copying, square root and
  mixed integer/floating-point function calls. See [geometry.rt](examples/geometry.rt).
  [nan.rt](examples/nan.rt) covers MaybeNan in both precisions, including
  square root, signed zero and choosing a quiet NaN representation. Strict
  arithmetic on plain floats still traps on NaN. The panic reporter writes
  to file descriptor 2 before the normal abort. Unsupported operators such
  as floating remainder are rejected.
- Integer, boolean and pointer atomic loads, stores, swaps and compare-exchanges,
  plus wrapping atomic addition for integers. Uses acquire/release and exclusive
  loads and stores with barriers for sequential consistency. Only single-thread
  tests are available. See [atomics.rt](examples/atomics.rt).
- Anonymous Linux mappings and growth via `core::operations` in [pages.rt](examples/pages.rt).
  The profile currently assumes 4 KiB pages. Transparent huge-page hints
  and a general-purpose allocator remain open.
- Dynamic byte copies with overlap, nonoverlapping copies, fills and comparisons.
  See [bulk.rt](examples/bulk.rt) for the freestanding runtime intrinsics.
- The minimal core declares Linux read and write intrinsics. See
  [echo.rt](examples/echo.rt) for an example using both and early return.
  [iov.rt](examples/iov.rt) uses readv, writev, close, getpid and exit_group.
  For three calls outside Encoding.Lang, Linux.antt supplies typed MIR
  bodies for the exact external system call names. No general syscall
  passthrough or dynamic linker is involved.
- `--emit-wire` prints the versioned MIR word stream instead of generating
  an ELF file. Use --from-wire INPUT.mir -o OUTPUT to rerun the backend
  with no AnTT process. Only replay trusted output from the matching
  release. No source validation or proof checking occurs during replay.
  Unsupported constructs fail at the bridge or during lowering.
- No full standard library, ownership or contract verification, optimizing
  passes, self-hosting or ARM machine proof. Strict add, subtract, multiply,
  divide and shift faults branch to an undefined-instruction trap. This is
  a debugging aid. There are no guarantees for invalid programs.
- The bridge rechecks layouts using its ARM64 profile. The original reference
  front end also performs its initial checks and constant handling with its
  own little-endian 64-bit assumptions. No x86 code generator is involved.
- The driver executes AnTT in a private directory and passes the original
  source bytes as data. It does not translate the program to a host language.
  The frontend currently uses the native nat, char and string extensions.
  `--no-cache` also allows hosts without a usable `/proc/self/exe`.
- On a native Linux AArch64 host the first two examples returned 42 and 73.
  The error-path check preserves an existing binary on invalid input.
  Original Sculta-Rattle `src/main.rt` still needs `std::io` and other features.

## Optional Sculta-Rattle kernel check

With an existing trusted Sculta-Rattle source tree and reference CLI, run
`python3 tests/sculta.py /path/to/sculta-rattle/src/main.rt`. This compiles the
original dialect header, Point and corners declarations plus a small Linux
output harness. The test compares all eight vertices of one rectangular
frustum with the original CLI. It leaves the source tree untouched. Tested
against Sculta-Rattle e6a02c60fc92 and its Rust compatibility build.
The full application and its standard-library calls are outside this check.

## 概况

这是实验性的 Rattle ARM64 移植。可在 Linux ARM64 环境直接运行生成的
ELF 程序。请只编译可信源码，并显式传入 `--unproved`。目前可运行的范围
以 `examples/` 和 `tests/smoke.sh` 为准。原版 Sculta-Rattle、完整标准库、
编译器自举和 ARM 机器码证明仍待完成。

## Distributing a Linux ARM64 build

From a clean checkout, after building the matching driver and AnTT on
AArch64, run the following with Python 3.11+, Cargo and Rust on PATH.

    python3 tools/package.py target/release/rattle-aarch64 "$ANTT" /tmp/dist

To include a trusted, precomputed library index and the matching Rattle
ELF writer in the distribution, append these arguments to that command.

    --core-index /tmp/arm-core --elf-writer /tmp/rattle-elf

This collects the native executables, source mounts, port code, examples and
third-party notices. The tarball includes SHA256SUMS. Extract it on a Linux
filesystem and run bin/rattle-aarch64. No host Rust installation is needed
to use the bundled compiler. The host binaries use glibc. This is a CLI
distribution for Linux, including a Linux environment on an Android device.
It contains no Android app or system-wide changes.

## Source modules and dependencies

The default invocation reads one source file. Add --modules to supply all
.rt files under the main file's directory, following the paths used by the
reference bootstrap. Keep each crate in its own directory. For example

    target/release/rattle-aarch64 --unproved --modules \
        --crate scale=examples/multi/scale/lib.rt \
        examples/multi/app/main.rt -o /tmp/perimeter

This example exits with 28. Each --crate NAME=ROOT.rt[,DEP...] loads the
root and its module tree. List dependencies first. All listed libraries
are visible in the app. Providing core as the first library replaces the
minimal runtime declarations. Processing the full upstream standard library
as one normal form is currently too expensive. Use small trusted libraries.

## Experimental indexed core

Use the following commands in a trusted source checkout. This operation
runs the syntax and name phases of the reference bootstrap. It needs
GNU userland, Bash, Python 3, AnTT and several GiB of available memory.
The working directory is kept at the chosen path with a .work suffix.
Reusing the same command can resume an interrupted build.

    tools/core-index.sh --unproved /tmp/arm-core
    target/release/rattle-aarch64 --unproved --core-index /tmp/arm-core \
        tests/indexed/layout.rt -o /tmp/layout
    /tmp/layout
    echo "$?"  # expected 44
    target/release/rattle-aarch64 --unproved --core-index /tmp/arm-core \
        tests/indexed/options.rt -o /tmp/options
    /tmp/options
    echo "$?"  # expected 39

The index for the initial upstream release contains 18,059 entries.
The reference naming stage can mark a declaration as refused, so the
entry count does not measure how many methods compile. The two tests
exercise real core layout functions and Option/Result methods and matches.
Processing the index can take a minute and several GiB per compilation.

An index contains AnTT source, so only use one you built or trust. Its
mounts refer to the matching checkout. Indexed mode replaces the tiny
built-in core declarations. The driver requests library definitions by ID
from the reference compiler on demand. Unsupported or unavailable
definitions can still prevent code generation. The linker follows references from
reachable code to static objects and their initializers. Missing targets
are errors. Thread-local data belongs to the initial thread only. General
external definitions remain unsupported. The full standard library and
compiler bootstrap remain open work.

### Multiple indexed libraries

Pass --alloc to include os, access, heap, global and alloc in dependency
order. Use --extern for each indexed library that the application imports.
The combined index from the initial release has 19,509 entries. The test
below reads the real RawLock, Heap and Vec<u8> layouts and matches an Option.

    tools/core-index.sh --unproved /tmp/arm-libs --alloc
    target/release/rattle-aarch64 --unproved --core-index /tmp/arm-libs \
        --extern os --extern access --extern heap --extern alloc \
        tests/indexed/libraries.rt -o /tmp/libs
    /tmp/libs
    echo "$?"  # expected 51

Compile an actual growing Vec using the upstream bump allocator from
the rattle/library tree. This exercises the mapping and thread-local
intrinsics on the initial thread. It pushes 57 bytes, checks the length
and capacity, removes the last byte and returns it.

    target/release/rattle-aarch64 --unproved --core-index /tmp/arm-libs \
        --extern alloc --crate bump=../../../library/bump/src/lib.rt \
        tests/indexed/vector.rt -o /tmp/vector
    /tmp/vector
    echo "$?"  # expected 56

A second sample checks stable, distinct addresses for the static behind
Waker::noop and the heap's thread-local ENDING object. Opaque storage
such as MaybeUninit keeps the size and alignment of its inner type.

    target/release/rattle-aarch64 --unproved --core-index /tmp/arm-libs \
        --extern heap tests/indexed/objects.rt -o /tmp/objects
    /tmp/objects
    echo "$?"  # expected 63

### Experimental standard library

The seven-crate index includes 31,672 entries. The build tool adapts
the constant std::env::consts::ARCH in the generated index, checking the
declaration path and both syntax representations before replacing the
pinned x86_64 string with aarch64. Original library sources stay unchanged.
The rest of the library can still contain Linux or target assumptions.
Naming a library does not establish that all its functions can be compiled.

    tools/core-index.sh --unproved /tmp/arm-std --std
    target/release/rattle-aarch64 --unproved --core-index /tmp/arm-std \
        --extern std --emit-wire tests/indexed/stdout.rt > /tmp/stdout.mir
    target/release/rattle-aarch64 --unproved --from-wire /tmp/stdout.mir -o /tmp/out
    /tmp/out
    echo "$?"  # Rattle std on ARM64, then 20

The example calls std::io::write through a safe byte slice, forwards the
descriptor to Linux and matches the Result. Compiling with the full
index costs more time and memory than using the built-in declarations.
The packaged index avoids rebuilding library syntax and names.

With `--core-index`, the optional `--stage0-libs` switch uses
`RattleReference.Program.Definitions.translate` for indexed items,
just as `reference/stage0` does when bootstrapping the pinned libraries.
Use it only for an index built from trusted library sources. It assumes
the library bodies are valid, disables rival searches there and skips
an elaboration check on very large library functions. Headers already
marked refused stay unavailable. The default uses `define`; so do all
source files passed to the driver, including extra `--crate` arguments.
The application layout checks still run in either mode. This helps
when the reference checker cannot decide a generic constraint in a
library such as `alloc::vec::Vec`'s implementation of `Extend`.

## Native ELF writer and linker in Rattle

The driver can delegate ELF writing or both code relocation and ELF
writing to a Rattle program. Use a trusted Linux AArch64 executable. The driver
writes into a private staging directory and replaces the destination only
after a successful exit and a basic executable header check.

    cc=target/release/rattle-aarch64
    "$cc" --unproved bootstrap/elf.rt -o /tmp/rattle-elf
    "$cc" --unproved --elf-writer /tmp/rattle-elf examples/bytes.rt -o /tmp/bytes
    /tmp/bytes
    "$cc" --unproved --linker /tmp/rattle-elf bootstrap/elf.rt -o /tmp/second
    cmp /tmp/rattle-elf /tmp/second
    bash tests/bootstrap-elf.sh

The --elf-writer mode reads 8 bytes (ASCII RA64ELF followed by byte 1), three
little-endian 64-bit byte counts, then code, read-only data and writable
data. It computes all ELF file and program headers, padding, section
headers and names, streaming the payload in 2048-byte chunks. The test
checks byte identity when producing the writer itself and a program
that needs all three segments. The --linker mode changes the version to 2 and appends a 64-bit
relocation count. Each record gives four little-endian 64-bit words

- The instruction index, counted from the start of the text.
- The branch field width (19 or 26), or zero for a static address.
- The target instruction index, or byte offset from the first data segment.
- Zero for branches, or the destination register for MOVZ/MOVK.

After each record come the input instructions from the previous record's
end through this patch, then the next record. After the last patch come
the remainder of text and both data segments. The Rattle program checks
the range, direction, site and opcode, computes signed PC-relative
displacements and writes the high and low halves of static addresses.
It can link itself with the same bytes as the Rust linker. The host
still selects instructions, places data, resolves symbol positions and
applies relocations inside static initializers. Full compiler
self-hosting remains open.
