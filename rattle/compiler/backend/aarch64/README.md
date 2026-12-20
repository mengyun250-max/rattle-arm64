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
For cross-compilation on Linux the smoke script expects `qemu-aarch64`.
Use an executable temporary directory. The native executable needs no
dynamic loader. The compiler itself needs AnTT and the matching source tree.
If you move the binary, set `RATTLE_A64_ROOT` to this directory.

## Scope

- Single-file programs with `fn main() -> u8`. Exit status is the returned byte.
- Integer scalars through 64 bits, bool, control flow, direct calls, simple
  scoped storage and scalar loads and stores. Eight parameters and a 32 KiB
  frame are the current limits.
- Structs, arrays, fields, checked array indexes, nested value copies and
  aggregate returns. The bridge uses RattleLanguage.Layout to choose field
  offsets. Cross-function aggregate transfers use a private by-address ABI,
  with a result area in x8. They are internal calls only.
- Scalar f32 and f64 arithmetic, comparisons, exact numeric conversions and
  mixed integer/floating-point function calls. See [geometry.rt](examples/geometry.rt).
  Unsupported operators such as floating remainder are rejected.
- The minimal core declares Linux read and write intrinsics. See
  [echo.rt](examples/echo.rt) for an example using both and early return.
- `--emit-wire` prints the versioned MIR word stream instead of generating
  an ELF file. Unsupported constructs fail at the bridge or during lowering.
- No full standard library, ownership or contract verification, optimizing
  passes, self-hosting or ARM machine proof. Strict add, subtract, multiply,
  divide and shift faults branch to an undefined-instruction trap. This is
  a debugging aid. There are no guarantees for invalid
  programs. The reference compiler's scalar layout assumptions are still
  shared with its original little-endian 64-bit target.
- The driver executes AnTT in a private directory and passes the original
  source bytes as data. It does not translate the program to a host language.
  The frontend currently uses the native nat, char and string extensions.
  `--no-cache` also allows hosts without a usable `/proc/self/exe`.
- On a native Linux AArch64 host the first two examples returned 42 and 73.
  The error-path check preserves an existing binary on invalid input.
  Original Sculta-Rattle `src/main.rt` still needs `std::io` and other features.

## 概况

这是实验性的 Rattle ARM64 移植。可在 Linux ARM64 环境直接运行生成的
ELF 程序。请只编译可信源码，并显式传入 `--unproved`。目前可运行的范围
以 `examples/` 和 `tests/smoke.sh` 为准。原版 Sculta-Rattle、完整标准库、
编译器自举和 ARM 机器码证明仍待完成。
