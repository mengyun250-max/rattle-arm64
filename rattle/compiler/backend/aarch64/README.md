# Rattle on Linux AArch64

This fork adds a small, experimental, **unproved** native code generator.
It accepts Rattle files through the original AnTT reference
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

- A safe synchronous `fn main() -> u8` or `fn main()`. The latter exits
  with zero. With the standard library, another result type can implement
  `std::process::Termination`. The checked entry adapter calls the original
  `report` method and `ExitCode::to_u8`, including the library's error
  printing for `Result`. Both unit and byte entry points work without std.
  See [termination.rt](examples/termination.rt) and `tests/termination.sh`.
  A main with parameters, generics or an unsupported result is rejected.
  A diverging `fn main() -> !` calls through a never-returning adapter.
  With std available, unconfined entry points call its `enter_main` and
  `leave_main`. The Rust dialect selects the unconfined prelude unless
  `main` declares a contract. A `total` or `never_panics` declaration
  can suppress buffering. This selection does not verify the contract.
  See [buffered.rt](examples/buffered.rt) for normal, error and panic paths.
- [Static callbacks](examples/static_fn.rt), including generic function
  instances, arrays and repeats. Both generators resolve the addresses
  after code layout, including callbacks reachable only from initializers.
- Byte strings, static objects, interior address relocations and separate
  zero-initialized thread-local storage. ELF separates code, read-only data
  and writable data. See [Linux threads](#linux-threads).
- Linux `argv` and `envp` bounds via `core::process::inputs()`. See
  [args.rt](examples/args.rt) for raw arguments, including the program path.
- Integer scalars through 64 bits, bool, control flow, direct calls, simple
  scoped storage and scalar loads and stores. Up to 256 parameters per
  function, 32 KiB of local storage and 384 levels of nested MIR statements.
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
  methods, including array destructors. The worklist stops at 8192 instances.
  Function pointers can be taken and called via the internal convention.
  [Trait objects](examples/dyn.rt) support borrowing distinct implementations
  at one call site. [Mutable receivers](examples/dyn_mut.rt) also support
  default and overridden methods. In the small built-in core,
  [dyn_layout.rt](examples/dyn_layout.rt) demonstrates runtime queries of
  the hidden concrete type's size and alignment.
- [Argument-position impl Trait](examples/impl_args.rt) in a value or
  reference parameter introduces a fresh type parameter per occurrence.
  For [whole opaque results](examples/impl_result.rt) of non-generic,
  synchronous functions with bodies, the bridge infers the representation
  and checks the bounds. Callers see distinct opaque types. Method selection
  happens before substituting the representation for code generation.
  Generic or async opaque returns, nested opaque types and trait declarations
  with opaque results are outside this subset. Use
  `bash tests/impl-trait.sh` for the dispatch and rejection checks.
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
  loads and stores with barriers for sequential consistency. Linux futex
  wait, timed wait and wake use the
  private flag. See [atomics.rt](examples/atomics.rt) and [wait.rt](examples/wait.rt).
- Anonymous Linux mappings and growth via `core::operations` in [pages.rt](examples/pages.rt).
  The profile currently assumes 4 KiB pages. Transparent huge-page hints
  and a general-purpose allocator remain open.
- Byte SIMD for parsing and scanning, including splats, bitwise operations,
  wrapping add/subtract, all six signed and unsigned byte comparisons
  and mask extraction. A 32-byte vector uses two 128-bit NEON parts.
  Version 0.18 also lowers a vector to an array and selects whole bytes
  using either the high bit of each mask lane or bit *i* of a u64. The
  `sshr` instruction expands noncanonical high-bit masks before `bsl`.
  [lanes_select.rt](examples/lanes_select.rt) checks both representations
  and the byte boundaries. MIR v4 vector operations 6, 7 and 8 encode
  `to_array`, `select` with top bits and `select` with packed bits.
  [lanes_compare.rt](examples/lanes_compare.rt) checks both register halves
  and the sign boundary. Other SIMD types are unsupported.
- Dynamic byte copies with overlap, nonoverlapping copies, fills and comparisons.
  See [bulk.rt](examples/bulk.rt) for the freestanding runtime intrinsics.
- The minimal core declares Linux read and write intrinsics. See
  [echo.rt](examples/echo.rt) for an example using both and early return.
  [iov.rt](examples/iov.rt) uses readv, writev, close, getpid and exit_group.
  [process.rt](examples/process.rt) uses openat, fork and wait4. File and
  process calls used by bootstrap/driver.rt include mkdirat, unlinkat,
  renameat, fchmod, dup3, chdir, newfstatat, getdents64 and execve.
  The standard-library tool uses pipe2 with close-on-exec. The AArch64 fork
  wrapper uses clone with SIGCHLD and a private address space.
  For calls outside Encoding.Lang, Linux.antt supplies typed MIR
  bodies for the exact external system call names. No general syscall
  passthrough or dynamic linker is involved.
- `--emit-wire` prints the versioned MIR word stream instead of generating
  an ELF file. Use --from-wire INPUT.mir -o OUTPUT to rerun the backend
  with no AnTT process. Only replay trusted output from the matching
  release. No source validation or proof checking occurs during replay.
  Unsupported constructs fail at the bridge or during lowering.
  In 0.17, MIR v4 type tag 510 followed by a slot number reuses the layout
  of an earlier local variable or parameter in this function. This avoids
  expanding the same enum for hundreds of temporaries in a large match.
  Neither decoder allows this tag inside an aggregate, in a static, in a
  result type, or as a forward reference. Use matching generators for new
  MIR. Legacy streams with explicit layouts remain readable. Run
  `bash tests/local-types.sh "$bundle/bin/rattle-aarch64" "$bundle/bin/rattle-a64-seed"`.
- No full standard library, ownership or contract verification, optimizing
  passes, full upstream compiler bootstrap or ARM machine proof. Strict add, subtract, multiply,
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
  The optional staged build runs the original Sculta-Rattle 0.1.0 CLI.

## Trait objects

The port uses closed-world dispatch. A value such as `&dyn Weight` has a
data pointer and the address of a small descriptor function. That function
returns a stable index assigned during specialization. The compiler pairs
every reachable dynamic call with the reachable concrete witnesses, using
`part_of` and `method_of` from the reference semantics. New witnesses can
appear after their callers. New methods can expose further witnesses.
The worklist handles both directions. At run time the code reads the index
and switches to the selected implementation, trapping on an unexpected
index. The internal representation cannot be exchanged with foreign
vtables or dynamically loaded code. In a closed program, an optional
callback can have no matching receiver at all. Its empty switch retains
the trap for an invalid receiver. Missing method bodies and unknown
extra generic arguments still fail compilation. See
[dyn_none.rt](examples/dyn_none.rt) and the default std panic hook.

Each distinct descriptor takes one of the 8192 function slots. The same
index is used for the standalone and paged MIR encoders. Sites with a
dynamic method or layout query reserve one extra machine word in their
frame. A method must have statically known extra generic arguments.
Opening an arbitrary `with_witness` scope, trait-object constant
initializers, and general runtime `Any` comparisons remain unsupported.
The opt-in bridge also supplies the `std::fmt::DynDebug` and
`std::fmt::DynDisplay` forwarding implementations for a `dyn` that
declares the corresponding trait or inherits it through a supertrait.
This lets `Box<dyn std::error::Error>` use the original standard library
formatters and `Termination` even on a `?` error. The method index is
resolved from the declared interface, and the correct table part comes
from `dyn_parts`. The implementation checks the crate, module and sibling
relationship. Other automatic trait twins remain outside this subset.
Neither backend proves memory safety.

    bash tests/dyn-error.sh "$bundle/bin/rattle-native"
    bash tests/first-programs.sh "$bundle/bin/rattle-native" bank

For applications the AArch64 bridge asks the reference trait solver to
postpone an ambiguous choice between thin and wide receivers. Inference
revisits the obligation once a closure parameter or another argument
supplies the pointee type. An unsolved obligation still fails the final
check. The reference entry points `define` and `translate` retain their
previous policy. The unmodified `shape_report` example exercises an
iterator filter over boxed trait objects.

    bash tests/first-programs.sh "$bundle/bin/rattle-native" shape_report matrix_product

The harness checks stdout and the exit status recorded by upstream. Some
first programs deliberately end in a panic. For example, `matrix_product`
transposes a rectangular matrix into a buffer with the original dimensions.
The expected outcome is the 224-byte output file and a panic with status
132. This is a runtime check. No safety proof is produced.

Run the focused checks from the backend directory with a 0.16+ bundle.

    bash tests/dyn.sh "$bundle/bin/rattle-aarch64" "$bundle/bin/rattle-a64-seed"

The four test programs return 46, 80, 42 and 43 on both backends.
The negative cases reject a missing implementation and a hidden field,
preserving the existing executable.

With the 0.16+ Linux AArch64 bundle, check static function tables and
stdout buffering from the same directory.

    bash tests/static-fn.sh "$bundle/bin/rattle-aarch64" "$bundle/bin/rattle-a64-seed" "$bundle/bin/rattle-a64-elf"
    bash tests/buffered.sh "$bundle/bin/rattle-native"

The table check uses both code generators and the standalone ELF writer.
Malformed relocations must fail and leave an existing executable intact.
The stream check examines stdout, stderr and the process status separately.

## Compiler crate check

From this directory in a complete source checkout, run
`bash tests/compiler-limits.sh "$bundle/bin/rattle-native"`. This passes
the upstream `compiler/limits/src/lib.rt` and its module tree to the port
unchanged, then executes a program using `CompilationConfig`. It checks
the default, zero and maximum depths, including saturating multiplication.
The bridge accepts the crate's original `targets` attribute as metadata.
It checks source bodies but emits code only for reachable functions.
The companion `bash tests/compiler-base.sh "$bundle/bin/rattle-native"`
also builds `compiler/base` from its original module tree and runs a client
using `Span`, `IdVec`, `ItemId` and `CompilationConfig` together. Neither
test builds the full upstream driver or validates its proofs.

### Trusted compiler library indexes

The native driver accepts `--core-index /absolute/path` after `--std` or
`--stage0-std CACHE`. A custom index must include std and match the front
end. The native path expects a matching `stage0.native` table. Use
`--extern NAME` before any `--crate` options to expose another indexed
library. Core is implicit, and std is already visible in both modes.
An indexed library is a trusted input. Its reachable bodies are translated
on demand. This does not validate all bodies or proofs in that library.

The following optional experiment needs a complete checkout. Supply a
trusted standard library index produced by `tools/core-index.sh --unproved
... --std` or the corresponding directory in a matching bundle.

    work=$(mktemp -d)
    bash tools/compiler-index.sh --unproved "$bundle/core-index" "$work/compiler"
    cat "$work/compiler/crates.txt"

The script uses the upstream stage0 parser on batches of files and then
names `limits`, `base` and `syntax` in dependency order. It leaves the std
index untouched. An interrupted run can resume with the same arguments
and source revision. Keep the work directory private. Since a new crate
can affect method lookup, the extended table initially contains no cached
library bodies. With the pinned sources, the script indexed 73 files in
16 parser batches. It added 335 items for `limits`, 361 for `base` and
1,576 for `syntax` to the standard 31,672 entries.

Run the same script again with that directory as the base for the
optional 0.18 compiler libraries. Each invocation creates a new index.

    bash tools/compiler-index.sh --unproved "$work/compiler" "$work/support"
    bash tests/compiler-jobs.sh "$bundle/bin/rattle-native" "$work/support"

The second stage uses 19 parser batches. It appends encoding (415), pool
(167), memo (10), stack (28), walk (123), parallel (111) and expansion
(1,018), giving 35,816 items across 17 crates including std. The separate
compiler index supplied in the 0.18 binary bundle already includes these
two stages. Pass its directory as the second argument to the test.

[compiler_jobs.rt](tests/indexed/compiler_jobs.rt) checks a stack, a
distinct-value traversal, the compiler's `Numbers` encoding and a filled
memo slot. It starts a two-thread compiler `Pool`, partitions a slice,
maps a closure over five inputs, checks the results and shuts the pool
down. Using 1,296 function instances, both code generators produced
programs that exited with 57. This tests just the reachable operations
of the six libraries. The rest of the compiler still needs porting.

Run from the backend checkout using either the index above or a matching
bundle's `compiler-index`. The following example loads `syntax` only for
this build. It exercises upstream `trivia_len`, `first_token`, `parse_file`
and its syntax error reporting. The resolved types and calls come from
the original library. The bridge does not validate the crate's x86 target
or transport its proofs.

    bash tests/compiler-syntax.sh "$bundle/bin/rattle-native" "$work/compiler"

A bundle that includes `compiler-index` can also include a separately
compiled `rattle-parse` command. It reads one UTF-8 source file on stdin
and reports the source byte count, item count and number of function
bodies parsed. No build tools or AnTT processes are needed to run it.

    "$bundle/bin/rattle-parse" < examples/calls.rt
    bash tests/parse.sh "$bundle/bin/rattle-parse"

[The command](bootstrap/parse.rt) calls `syntax::parse_file` first. Because
that parser defers function bodies, it calls `syntax::parse_body` for each
body it finds. It traverses methods, inline modules, extern blocks and
local declarations. Error locations use one-based lines and byte columns,
with a zero-based byte offset. Status 0 means success for that file,
1 means a syntax error and 2 indicates an input or internal span error.
It does not open external modules, expand macros, check types or verify
contracts. The compiler still uses the reference front end. This command
is a separate port of part of the upstream compiler.

On the Linux ARM64 development host the 0.18 build produced 1,598
function instances, 11,509,190 bytes of MIR and a 2,347,768 byte ELF.
Two 64-instance pages hit the stack budget and succeeded when split.
The maximum reported worker RSS was 5,678 MiB for this staged build.
Checking Sculta-Rattle `e6a02c60fc92` reports 23 items including the
function-local `use` and 17 function bodies. The parser itself accepts
no command line options and needs only stdin.

To rebuild it, use a private cache on a Linux filesystem. This may take
several minutes and several GiB of RAM. Use `--std` in place of
`--stage0-std "$work/parser-cache"` to run without Python.

    "$bundle/bin/rattle-native" --unproved --stage0-std "$work/parser-cache" \
        --core-index "$work/compiler" --extern syntax bootstrap/parse.rt -o "$work/rattle-parse"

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
见 `examples/` 和 `tests/`。已编译并运行原版 Sculta-Rattle 0.1.0 的
`src/main.rt`。Rattle 编写的代码生成器已能从自身的 MIR 重建自己，并能编译上述完整应用。
发行包的 `bin/rattle-native` 能从 `.rt` 源码重建驱动和代码生成器。
从 0.10.0 起，可以用 `--modules` 扫描应用模块，用 `--crate` 指定依赖库。
0.11.0 新增 `--std`，由 Rattle 程序直接与 AnTT 通信，编译时无需 Python 和缓存目录。
可选的 `--stage0-std 缓存目录` 保留断点续编能力，使用 Python 3.11 或更高版本。
两条路径都可以复用发行包内已计算的标准库条目。请将整个发行包视作可信输入。
0.12 支持混合参数的栈传递。0.13 支持值和引用参数中的 `impl Trait`，
以及非泛型同步函数直接返回的 `impl Trait`。调用处只暴露声明的约束。
0.14 已通过 `std::fs` 的文件与目录创建、读写、属性读取、改名及删除测试。
使用此版本的标准库时，请用新版 `tools/compact_index.py` 重建索引或使用随包索引。
0.15 支持一部分 `dyn Trait` 动态调用，包括共享及可变引用、默认方法、
方法重写和隐藏类型的大小与对齐查询。详见[示例](examples/dyn_mut.rt)。
0.16 支持静态函数指针表、`main() -> !` 与实现 `Termination` 的入口返回值。
启用标准库的非受限入口会在主函数前后调用流处理钩子。单次编译的函数实例上限为 8192。
0.17 新增 `--core-index` 和 `--extern`，可以单独加载上游编译器库。
`bin/rattle-parse < 文件.rt` 使用移植的原版词法和语法解析器检查单个文件。
它不展开宏，不进行类型、借用和契约检查。语法错误会报告行号和字节位置。
0.18 新增 Linux 线程创建、独立的线程局部存储、时钟和休眠调用。
两个后端都能运行上游 `std::thread::join` 示例和编译器线程池，支持逐字节掩码选择及向量转数组。
编译驱动仍使用上游 AnTT 前端。`bin/rattle-aarch64` 保留 Rust 后端和更多选项。
完整标准库、完整编译器自举和 ARM 机器码证明仍待完成。

## Distributing a Linux ARM64 build

For a one-command bootstrap after building AnTT and setting ANTT as above,
run this in rattle/compiler/backend/aarch64 on a Linux ARM64 machine.
Choose a fresh location with execute permissions.

    work=$(mktemp -d)
    bash tools/bootstrap-native.sh --unproved "$work/compiler"
    "$work/compiler/local/bin/rattle-native" --help

The local development install uses the checkout and AnTT by symlink.
The files driver, second, elf and stage correspond to --native-driver,
--seed, --elf-writer and --native-std respectively. Keep this directory until packaging
is complete. The installed local launcher can compile freestanding files
and multi-crate projects. Staged std builds use the distribution below.

From a clean checkout, after building the matching driver and AnTT on
AArch64, run the following with Python 3.11+, Cargo and Rust on PATH.

    python3 tools/package.py target/release/rattle-aarch64 "$ANTT" /tmp/dist

To include a trusted, precomputed library index and the matching Rattle
ELF writer in the distribution, append these arguments to that command.

    --core-index /tmp/arm-std --elf-writer /tmp/rattle-elf --seed /tmp/seed-compiler \
        --native-driver /tmp/native-driver --native-std /tmp/stage \
        --query-worker tools/queries/target/release/rattle-antt-query

Add `--compiler-index "$work/compiler"` to package the syntax index and
its library sources. Use `--compiler-index "$work/support"` instead
to include the second group of compiler crates. The staged cache must
match the supplied index. The optional `--parser "$work/rattle-parse"`
includes the standalone tool. To ship trusted normal forms for this index,
use `--compiler-cache "$work/parser-cache"`. The two manifests, source
paths, table sizes and cache keys are computed independently.

To include reusable, evaluated standard-library items, add
--library-cache /path/to/private-cache after a successful staged
compilation with the same checkout, worker and index. Only use a cache
you control. tools/package.py selects successful, numeric library entries
from that exact namespace. The bundle includes no cached application data.
These normal forms are computed by RattleA64.Batch.piece from the library
index and item ID alone. A clean build can reuse them without writing into
the installation. A changed worker, index, staged script or AnTT source
will select a different namespace. New library items still go through
AnTT, as do the application, reachability and final MIR serialization.
The Python staging tool checks the namespace at runtime. The native
--std mode relies on a trusted, unmodified bundle. Verify SHA256SUMS
before use and repackage after changes. All stage0 trust assumptions
still apply.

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
as one normal form is currently too expensive. See the indexed and staged
modes below for larger applications.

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
are errors. Since 0.18, each Linux thread has a private TLS block. General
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

### File operations on Linux AArch64

From 0.14, use the matching bundled index or regenerate it with
[compact_index.py](tools/compact_index.py). The indexer checks the resolved
paths, attributes and body kinds of nine declarations in `std::intrinsics`
and `std::os::linux::raw`. These use the pinned library's x86-64 open flags
and 144-byte stat buffers. The port remaps the four architecture-specific
flag bits and rearranges fields in place after a successful kernel call.
`statx` has a common layout. The compiler's separate minimal core still
uses the [AArch64 flags](https://github.com/torvalds/linux/blob/master/arch/arm64/include/uapi/asm/fcntl.h)
and [kernel stat layout](https://github.com/torvalds/linux/blob/master/include/uapi/asm-generic/stat.h).
An older std index lacks the distinction between these interfaces.

[Linux.antt](frontend/src/Linux.antt) translates legacy path operations
to their directory-relative equivalents. The extra path lengths in
`linkat` and `renameat2` belong to the reference signatures. The kernel
receives five arguments. The wire numbers are internal, independent of the
[Linux call numbers](https://github.com/torvalds/linux/blob/master/include/uapi/asm-generic/unistd.h).
The compiler does not enforce syscall preconditions, buffer lengths or path
confinement. Run trusted programs in private working directories.

The following checks create their own temporary fixtures. Run them in this
directory with a version-matched ARM64 bundle on a filesystem that supports
symbolic and hard links.

    bash tests/linux-stat.sh "$bundle/bin/rattle-aarch64" "$bundle/bin/rattle-a64-seed"
    bash tests/files.sh "$bundle/bin/rattle-native"

The first runs both backends on the same MIR and checks raw and translated
status fields, flag behavior, failure paths, position-independent file I/O,
truncation, synchronization and link operations. The second builds a
[std::fs application](tests/indexed/files.rt) that creates a directory,
writes a binary payload, compares metadata by path and descriptor, renames
the file, reads it back, removes it, checks the error and cleans up. It
takes longer because it uses the standard library. Other filesystem
and operating system APIs may still be missing or target-specific.

### Upstream application checks

From this source directory, run `bash tests/first-programs.sh /absolute/path/to/bin/rattle-native`
with the 0.16+ standard library bundle on AArch64. This optional integration test
builds the unmodified [fraction arithmetic](../../../tests/first_programs/fraction_arithmetic),
[sequences](../../../tests/first_programs/sequences),
[lunar lander](../../../tests/first_programs/lunar_lander) and
[shape report](../../../tests/first_programs/shape_report) programs. Their
standard output matched all 320, 360, 521 and 229 bytes of the respective
upstream fixtures. The sequence example exercises opaque iterator returns
and associated types. The lander uses `Vec<Box<dyn Pilot>>`, defaults and
overrides of trait methods, and mutable dynamic receivers. To run just
one test, append its directory name, e.g. `lunar_lander`.
The optional `bank` and `matrix_product` cases also check the error
formatter and the intentional panic path respectively.
These checks can take several minutes and require the source checkout.

## Full Sculta-Rattle CLI with a staged front end

Use the matching [Sculta-Rattle source](https://github.com/ShuaixinHuang/sculta-rattle/tree/e6a02c60fc92f29e0bd5a2696163cb944dbc6f4d).
Its GPL-3.0-or-later sources are kept separate from this repository.
From a checkout, build the helper with the same pinned Rust toolchain.
Supply the seven-crate index created above. Use an executable filesystem
and a private working directory with several GiB of memory available.

    (cd tools/queries && cargo build --release --locked)
    export RATTLE_A64_QUERY="$PWD/tools/queries/target/release/rattle-antt-query"
    work=$(mktemp -d)
    app=/path/to/sculta-rattle
    target/release/rattle-aarch64 --unproved --core-index /tmp/arm-std \
        --extern std --stage0-libs --staged "$work/cache" \
        "$app/src/main.rt" -o "$work/native"
    "$work/native" --version
    "$work/native" box 2 3 4 > "$work/box.obj"
    python3 tests/sculta-native.py "$app" "$work/native" --reference "$app/build/sculta-rattle"

With a complete ARM64 bundle the Rattle driver can build the application
directly. It uses the packaged AnTT worker and does not need Python.

    work=$(mktemp -d)
    ./bin/rattle-native --unproved --std /path/to/sculta-rattle/src/main.rt -o "$work/native"
    "$work/native" box 2 3 4 > "$work/box.obj"

For resumable staged mode, use the following command with Python 3.11+.

    work=$(mktemp -d)
    ./bin/rattle-aarch64 --unproved --core-index ./core-index --extern std \
        --stage0-libs --staged "$work/cache" --linker ./bin/rattle-a64-elf \
        /path/to/sculta-rattle/src/main.rt -o "$work/native"
    "$work/native" torus 8 2 64 32 > "$work/torus.obj"

On Linux AArch64, the unmodified main.rt produced a standalone ELF. The
11 OBJ outputs from tests/compare_cli.py were byte-identical to the Rust
compatibility build of the same commit. The invalid negative box dimension
also matched stderr and exit status 2. This measures these cases only.

The driver passes a source query to tools/staged.py. The helper loads a
checked AnTT module and evaluates separate normal forms for the application
and library items. The Python worklist provides candidate IDs. The AnTT
survey computes the reachable specializations again and can request a missing
definition. The encoder emits at most 64 instances per query and subdivides
a page that hits a normalization limit. A single item or the survey itself
can still exceed a limit. The normalization format is revision-specific.

Keep the cache private. It contains program text and trusted, unverified
intermediates. An exclusive lock serializes writers. Restart the same command
to resume. The tool keys results by the worker, AnTT sources, index, driver
query and staged script. Remove the cache when done, or choose a fresh path
when changing a checkout. The Rattle front end still runs in AnTT. The
default ARM instruction selector is written in Rust. See below for the
self-compiled alternative.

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

## Native MIR compiler in Rattle

[bootstrap/seed.rt](bootstrap/seed.rt) is a separate native
AArch64 compiler for a subset of the same wire format. It reads decimal
MIR words from stdin and emits a static ELF on stdout. It implements its
own frame layout, instruction selector, branch relocation and ELF writer.
It uses Linux read, write, exit_group and anonymous memory mappings. There
is no host assembler, C compiler or Rust code generator inside this stage.
Only run it on trusted MIR. A nonzero status rejects the result.

On Linux AArch64 run `bash tests/bootstrap-seed.sh` from this directory,
or build each generation manually.

    cc=target/release/rattle-aarch64
    work=$(mktemp -d)
    "$cc" --unproved --emit-wire bootstrap/seed.rt > "$work/seed.mir"
    "$cc" --unproved --from-wire "$work/seed.mir" -o "$work/first"
    "$work/first" < "$work/seed.mir" > "$work/second"
    chmod 700 "$work/second"
    "$work/second" < "$work/seed.mir" > "$work/third"
    cmp "$work/second" "$work/third"
    "$cc" --unproved --codegen "$work/second" examples/calls.rt -o "$work/calls"
    "$work/calls"
    echo "$?"    # 73

The second and third executables were byte-identical on the test host.
Starting from the previous 0.7.0 Rattle compiler instead of the Rust backend
also led to the same second executable. This fixed point covers the MIR
compiler only. The reference source front end is still AnTT. Byte equality
alone does not establish the correctness of the generated machine code.

In an extracted 0.8.0 bundle, choose the native Rattle backend explicitly.

    work=$(mktemp -d)
    ./bin/rattle-aarch64 --unproved --rattle-backend examples/lanes.rt -o "$work/lanes"
    "$work/lanes"
    echo "$?"  # 83
    ./bin/rattle-aarch64 --unproved --core-index ./core-index --extern std \
        --stage0-libs --staged "$work/cache" --rattle-backend \
        /path/to/sculta-rattle/src/main.rt -o "$work/sculta-rattle-native"
    "$work/sculta-rattle-native" box 2 3 4 > "$work/box.obj"

The launcher sets RATTLE_A64_SEED to its copy of bin/rattle-a64-seed.
There is no silent fallback. Without --codegen or --rattle-backend the
default code generator is still Rust. The native backend accepts static
initializers and pointer fixups, 128-bit integers, scalar floats, structs,
tuples, arrays, enums, function pointers, byte SIMD, memory and atomic
intrinsics, and the Linux interface used by Sculta-Rattle. Its direct
compilation of the 1,416 reachable Sculta-Rattle function instances in 0.11
produced an executable matching the 11 OBJ cases and error test above.
Its file layout and instruction sequences differ from the default backend.

The Rattle compiler reserves a 192 MiB anonymous mapping and touches pages
as needed. It accepts less than 32 MiB of decimal input, up to 8192 functions
and 4096 eight-byte slots per frame. Text, read-only data and writable data
each have a 16 MiB address range. Type descriptors for local layouts are
reused between functions. Anonymous mapping, instruction cache behavior
and the generated ELF have only been exercised on Linux AArch64.

This is a trusted internal format. The Rattle path does not repeat all Rust
decoder checks. Its diagnostic on stderr gives three numbers, the reason
(also the exit code), offending value and decimal-stream byte offset. See
the corresponding fail call in the source. The driver stages output privately
and installs only successful outputs with an AArch64 ELF header. Invalid
input may still trap. No safety or semantic checks are promised.

## Native source driver in Rattle

Starting with 0.9.0, the distribution also includes
[bootstrap/driver.rt](bootstrap/driver.rt). It prepares the reference
query, runs AnTT, checks the returned normal form and starts the native
MIR compiler. The driver and the generator both rebuild from their own
source files without the port's Rust driver. AnTT itself remains a
Rust executable. This is a bootstrap of these two components. The full
upstream optimizer, proof checker and self-hosted compiler are separate.

From the root of a Linux AArch64 bundle, try

    work=$(mktemp -d)
    ./bin/rattle-native --help
    ./bin/rattle-native --unproved examples/calls.rt -o "$work/calls"
    "$work/calls"
    echo "$?"    # 73
    ./bin/rattle-native --unproved --emit-wire examples/echo.rt -o "$work/echo.mir"
    bash rattle/compiler/backend/aarch64/tests/native-driver.sh .

The last command copies just the native driver, launcher, generator and
AnTT executables into an isolated directory, mounts the reference sources
and rebuilds both Rattle executables. It compares the binaries byte for
byte, checks Linux file and child process calls and exercises failure
handling. This fixed point is a reproducibility check. It cannot establish
semantic correctness.

To reproduce the first generation with the port's Rust driver, run the
following from rattle/compiler/backend/aarch64 in a source checkout. Use
the resulting seed and driver as the --seed and --native-driver inputs to
tools/package.py.

    cc=target/release/rattle-aarch64
    work=$(mktemp -d)
    "$cc" --unproved --emit-wire bootstrap/seed.rt > "$work/seed.mir"
    "$cc" --unproved --from-wire "$work/seed.mir" -o "$work/first"
    "$work/first" < "$work/seed.mir" > "$work/seed"
    chmod 700 "$work/seed"
    "$cc" --unproved --codegen "$work/seed" bootstrap/driver.rt -o "$work/driver"

## Native standard-library compilation

Starting with 0.11.0 the native driver supports --std. This path needs
the matching trusted std index, bin/rattle-a64-std and bin/rattle-antt-query.
From a complete extracted distribution, run

    sha256sum --check --quiet SHA256SUMS
    work=$(mktemp -d)
    ./bin/rattle-native --unproved --std /path/to/sculta-rattle/src/main.rt -o "$work/sculta"
    "$work/sculta" box 2 3 4 > "$work/box.obj"
    bash rattle/compiler/backend/aarch64/tests/native-std.sh . --cold

The last test uses a small std application with all precomputed entries
removed. It runs the compiler with an empty search path and no Python
driver. It also tests rejection of a malformed table without overwriting
a previous output. Use --bundled to exercise the normal packaged table.

The [staging tool](bootstrap/std/main.rt) is itself a freestanding
multi-module Rattle program. The [channel](bootstrap/std/channel.rt)
sends query names and reads length-framed replies from a Rust worker built
with upstream AnTT.
The [collector](bootstrap/std/collect.rt) suggests candidate definitions
and follows aliases. The [pipeline](bootstrap/std/pipeline.rt) lets the
reference survey request additional items and decide all function
indices. The [batch encoder](bootstrap/std/batch.rt) checks the index
permutation, then requests pages of at most 64 functions, halving the
page on a resource limit. No application code or application MIR is
stored in the toolchain.

Allow several GiB for the checker. In addition to the main driver,
the staging tool reserves 304 MiB of virtual address space. The index
is limited to 131072 items. Library terms together, application IR,
each query and each answer must each fit in 64 MiB. The final MIR
must fit in 32 MiB. The reference survey limit is 8192 function instances.
Use `python3 tests/function-limit.py path/to/rattle-aarch64 path/to/rattle-a64-seed`
to exercise a forward call to the last slot and the three rejected overflow
cases in both backends. This small synthetic MIR test isolates the index
limit. Source-level programs can reach the normalization and memory limits
before reaching that many instances.
The native mode does not persist intermediate results.

The 0.18 staged build of Sculta-Rattle `e6a02c60fc92` used 1,498 library
items and emitted 1,573 function instances (2,751,221 bytes of MIR).
The 1,823,456 byte executable had SHA-256
`5e3ebc58331c814be7a611eeb49f57edeca6fa51a0e2d8f5f02f3370431937ff`.
The 11 sample OBJ files matched the reference CLI byte for byte, and
the invalid box had the same exit code of 2. The peak reported
worker RSS for this staged build was 5,039 MiB.


In the 0.11 release Sculta-Rattle e6a02c60fc92 produced 1,416 function instances using 1,363
precomputed library items. On the Linux AArch64 development host both
paths emitted byte-identical MIR (3,323,862 bytes) and ELF (1,497,960 bytes).
This result applies to that application and revision only. To resume interrupted
builds or reuse private application results, use a private cache directory
and the optional Python 3.11+ driver at /usr/bin/python3.

    ./bin/rattle-native --unproved --stage0-std "$work/cache" \
        /path/to/sculta-rattle/src/main.rt -o "$work/sculta"
    "$work/sculta" box 2 3 4 > "$work/box.obj"

## Multiple crates and modules

For a multi-file program, list each crate in dependency order as
--crate NAME=ROOT.rt[,DEP...]. Crates always include their modules. The
application collects its modules when --modules is present. Keep the main
file of each crate in its own directory. A relative path such as
geometry/mesh.rt becomes the module path geometry::mesh. Hidden directories
and symlinked directories below the root are skipped. Input files are
sorted by path component after the root. Files sharing the root's inode
are skipped. Directory depth is limited to 64, with at most 4,096 extra
files per crate and 128 visible crate names.

    ./bin/rattle-native --unproved --modules \
        --crate scale=examples/multi/scale/lib.rt \
        examples/multi/app/main.rt -o "$work/perimeter"
    "$work/perimeter"
    echo "$?"    # 28

The launcher supplies the absolute installation root and the query
worker path. The driver executes known programs directly using execve.
No shell evaluates file names or generated code. Input and output must
be distinct regular files, with an executable and writable output
directory. A private directory beside the output holds intermediates.
Publication uses a same-filesystem rename after success. A crash or
external termination may leave a directory named OUTPUT.rattle-PID.
Check it before removal. The driver refuses to reuse such a directory.

Each source file must be smaller than 8 MiB. The driver reserves a
128 MiB mapping plus 256 KiB of bookkeeping. The query and the normal
form must each fit in a 64 MiB buffer. The backend's limits still apply.
The native CLI requires flags in the order shown by --help. For alternative
indices, other --extern combinations or replaying MIR with a different
backend, use the bundled rattle-aarch64 driver.

## Direct and indirect calls

Version 0.12.0 raises the internal call limit from 8 to 256 parameters.
The first eight integer or pointer arguments use x0 through x7. Floating
arguments independently use v0 through v7. Once a bank is full, further
arguments of that class take consecutive eight-byte stack slots in
source order. The caller reserves an aligned upper bound before writing
any stack arguments. The callee finds them at x29 + 16 even after local
32-byte alignment. The caller restores SP before storing a scalar result.

The scalar split follows the [Arm procedure call standard](https://github.com/ARM-software/abi-aa/blob/main/aapcs64/aapcs64.rst#parameter-passing).
The port still uses a private convention for aggregates and 128-bit
integers, passing a pointer per argument and a result address in x8.
There is no general C ABI or variadic support. Local area and nesting
limits still apply to complex expressions and large aggregate parameters.

[stack_args.rt](examples/stack_args.rt) mixes 21 parameters, a large
record, signed integers, both floating widths and an aggregate result.
It also checks a nine-argument function pointer and an FP spill followed
by two integer arguments. To exercise both selectors and the 256/257
boundary with a source checkout, run

    bash tests/stack-args.sh target/release/rattle-aarch64 /path/to/rattle-a64-seed

## Linux threads

Version 0.18 adds the Rattle `spawn` intrinsic and thread-local storage
to both code generators. On the development host both built and ran the
[unmodified upstream tied test](../../../tests/programs/tied/src/main.rt)
using `std::thread::join` and a generic call on a `Cell`. Both programs
returned 42. [threads.rt](examples/threads.rt) checks different kernel
thread IDs and local addresses, rejection of an oversized request, and a
two-way handoff via atomic loads, stores and Linux futex wait and wake.
[clocks.rt](examples/clocks.rt) checks CPU affinity and clock calls.
The [retirement test](tests/retire.py) holds three workers at a gate,
counts the four live Linux tasks, releases the workers and verifies that
the main thread remains alone before letting the process exit. It needs
a mounted /proc filesystem. [thread_runtime.rt](tests/indexed/thread_runtime.rt)
checks TLS, a heap-allocated result returned from `std::thread::spawn`,
sleep, elapsed time, CPU availability and `std::thread::join`. It returned
44 with both generators.

    bash tests/threads.sh "$bundle/bin/rattle-aarch64" "$bundle/bin/rattle-a64-seed"
    bash tests/std-threads.sh "$bundle/bin/rattle-native"

[threads.S](runtime/threads.S) defines the three independent fragments of
machine code. They have no external relocations. Their instruction words
are checked in so that running the compiler needs no assembler. To verify
them from the backend directory, run `python3 tools/thread-code.py` on
AArch64 Linux, or pass `--cc aarch64-linux-gnu-gcc` to cross-assemble.
Use `--write` when updating the assembly. The tool reads ELF64 sections
and updates both [threads.rs](src/threads.rs) and [seed.rt](bootstrap/seed.rt).

- MIR v4 expression 66 takes an entry pointer, argument pointer and u64
  stack size. A size of zero selects 8 MiB. Sizes of 2⁴⁷ bytes or more
  are rejected before rounding. The parent receives a boolean result.
- The runtime allocates anonymous memory with a 64 KiB guard and a
  64 KiB reserve in addition to the requested stack. Only stack and
  thread-local memory are made readable and writable. The child starts
  with a 16-byte aligned stack. The runtime unmaps this region on
  `mprotect` or `clone` failure and after the child callback returns.
  The first spawn allocates one additional 64 KiB mapping per process.
  A returning child switches SP to this exit stack before unmapping its
  own stack. X27 addresses the mapping, shared by all descendants. The
  Linux `CLONE_CHILD_CLEARTID` operation releases the lock at its base.
  A fork child clears its private copy of that lock.
- Storage class 2 denotes a zero-filled TLS slot. Its offset is aligned
  independently of ordinary statics. Each thread uses X28 as its private
  base. The limit is 16 MiB in total per thread. Initializers referring
  from an ordinary static to a TLS address are rejected. X19 still
  points at the original process arguments.
- Returning from main calls `exit_group`. A returning child uses the
  thread-only `exit` syscall. The runtime provides no pthread ABI, foreign
  TLS, signal-stack setup or unwinding. Long-running contention, stack
  exhaustion and thread creation during fork have not been validated.

The runtime uses the Linux [clone flags](https://github.com/torvalds/linux/blob/master/include/uapi/linux/sched.h)
and [arm64 syscall numbers](https://github.com/torvalds/linux/blob/master/include/uapi/asm-generic/unistd.h).
See [clone(2)](https://man7.org/linux/man-pages/man2/clone.2.html) and
[_exit(2)](https://man7.org/linux/man-pages/man2/_exit.2.html).

## Checked branch and callback address arithmetic

[proofs/src/Lib.antt](proofs/src/Lib.antt) proves an arithmetic model of
the branch relocation formulas in [seed.rt](bootstrap/seed.rt),
[elf.rt](bootstrap/elf.rt) and [object.rs](src/object.rs).
It needs only the AnTT standard library. No native extensions are enabled
in this proof project. From the backend directory run

    antt check --no-cache proofs/src
    cargo test --offline branch
    python3 tests/branch-edges.py /path/to/compiled/elf

Use --wide on the last command to also link a 128 MiB test image.
The test independently decodes the emitted words. It never executes the
artificial image.

The model uses instruction indices. A byte position is the start of
text plus four times the index. If pc ≤ target + h and target < pc + h,
the theorem `branch_target` says the signed field decoded from the packed
instruction gives the original target. `preserved_high` and `preserved_low`
preserve the opcode and low bits. `fits_word` bounds the packed value
given bounds on all the parts.

| Instructions | h | Span | Low radix | Fields outside the immediate |
|---|---:|---:|---:|---|
| [B](https://www.scs.stanford.edu/~zyedidia/arm64/b_uncond.html), [BL](https://www.scs.stanford.edu/~zyedidia/arm64/bl.html) | 2²⁵ | 2²⁶ | 1 | 6 high bits |
| [B.cond](https://www.scs.stanford.edu/~zyedidia/arm64/b_cond.html) | 2¹⁸ | 2¹⁹ | 32 | 8 high bits, zero bit 4 and a 4-bit condition |
| [CBZ X](https://www.scs.stanford.edu/~zyedidia/arm64/cbz.html) | 2¹⁸ | 2¹⁹ | 32 | 8 high bits and a 5-bit register |

[proofs/src/Callbacks.antt](proofs/src/Callbacks.antt) models a successful
function label lookup. It relates the seed's one-based label to the other
writer's zero-based word index. The pointer preserves four-byte alignment,
recovers its instruction index and is distinct for distinct instruction
indices. All four bytes lie within the text region for an in-range index.

[proofs/src/Masks.antt](proofs/src/Masks.antt) models the byte-vector
bitmask loop shared by [vector.rs](src/lower/vector.rs) and the seed.
For any list of bytes, `recovered` proves that bit *i* contains the top
bit of byte *i*, with zeros above the last lane. The `fits` bound gives
a result below 2ⁿ for *n* lanes. The model includes the byte truncation
and shift. It assumes the inputs to this loop and does not verify the
NEON operations producing them.

[proofs/src/Selection.antt](proofs/src/Selection.antt) proves the relation
between a truncated mask byte, the bit inside it and the bit at the
corresponding position of the original mask. In `roundtrip`, making
a choice from a packed vector mask selects the same value as using the
corresponding lane's high bit. This assumes the operations perform the
shifts and selections in the model.

[proofs/src/Storage.antt](proofs/src/Storage.antt) shows alignment,
bounds on padding and separation of consecutive TLS slots. It relates
the requested stack size to the child stack boundary and the TLS area
above it. It assumes the mapping exists and the stack stays in range.

These lemmas concern unbounded natural-number arithmetic. Relating the
source implementations to that model, proving machine execution semantics
and carrying the MIR theorem to ARM64 remain open. This work gives no
reason to remove --unproved.
