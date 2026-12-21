# Rattle ARM64

[简体中文](README.md) · **English** · [Build guide (Chinese)](rattle/docs/ARM64_ELF.md) · [Proof development branch](https://github.com/mengyun250-max/rattle-arm64/tree/proofs/arm64-refinement)

This independent port of [Anthropic Rattle](https://github.com/anthropics/rattle) runs on Android and ARM64 Linux. You can compile Rattle programs, check their contracts with AnTT, and verify the machine code in the resulting executable for supported programs.

- **Try the compiler.** Download the 0.20.0 SDK below. Builds check proofs by default. The SDK includes everything needed for the `clamp` example.
- **Check the new proofs.** Use `proofs/arm64-refinement` and a matching compiler. The new `process` and `chain` modes cover long loops and nested calls in a subset of integer programs.
- **Use trusted inputs.** This is a research toolchain. Use trusted sources and caches only. Avoid production deployment and verification of untrusted inputs. See the [threat model](rattle/docs/THREAT_MODEL.md).

## Download 0.20.0

Choose the SDK for **the system running the compiler**. Both packages target `aarch64-android` by default.

| Host or task | Download | Details |
| --- | --- | --- |
| Android ARM64 terminal | [Android SDK](https://github.com/mengyun250-max/rattle-arm64/archive/refs/tags/aarch64-v0.20.0-android-arm64.tar.gz) | Uses Bionic and `/system/bin/linker64` |
| ARM64 Linux | [Linux SDK](https://github.com/mengyun250-max/rattle-arm64/archive/refs/tags/aarch64-v0.20.0-linux-arm64.tar.gz) | Statically linked with musl |
| Rebuild the release | [Source archive](https://github.com/mengyun250-max/rattle-arm64/archive/refs/tags/aarch64-v0.20.0.tar.gz) | [Browse the release source](https://github.com/mengyun250-max/rattle-arm64/tree/aarch64-v0.20.0) |

Extract the archive to a directory that permits execution. On Android, use the terminal app's private home directory. Keep `bin/`, `lib/`, `share/` and `examples/` together. Use the compiler, standard library and proof libraries from the same build.

## Build a first program with proofs

Run these commands from the extracted SDK root. `clamp(12, 3, 7)` limits 12 to the range from 3 to 7. The program checks the result and deliberately exits with status **7**. The last line checks that status.

```sh
set -eu
sha256sum -c --quiet SHA256SUMS
export RATTLE_STACK_BYTES=67108864
export RATTLE_ARM64_SDK="$PWD/share/verify"
out=$(mktemp -d "$PWD/clamp.XXXXXX")
RATTLE_ARM64_EMIT_CERTIFICATE=1 ./bin/rattle build \
  --target aarch64-android --threads 2 --crate-name arm64_clamp \
  --output "$out/clamp" \
  --antt "Lib.antt=examples/arm64_clamp/proofs/Lib.antt" \
  "arm64_clamp=examples/arm64_clamp/src/main.rt"
status=0
"$out/clamp" || status=$?
printf 'clamp exit = %s\n' "$status"
test "$status" = 7
```

On success, `$out/clamp` is the executable and `$out/clamp.certificate.antt` is the certificate, which contains program data. The `.typed` and `.theorem` files are intermediate results. The driver refuses to emit the executable if the requested proof fails.

<details>
<summary>Run the bank example with whole-program optimization and proofs disabled</summary>

Version 0.20.0 adds reuse of stack locals on ARM64, whole-program MIR optimization and buffered numeric output. Run this example from the SDK root with all seven matching library modules. The last line compares the program's output against the expected file. Builds using `--unproved` have no machine-code proof. See [optimization options and limits (Chinese)](rattle/docs/ARM64_ELF.md#0200-的-arm64-优化).

```sh
set -eu
export RATTLE_STACK_BYTES=67108864
out=$(mktemp -d "$PWD/bank.XXXXXX")
./bin/rattle build --unproved -O3 --whole-program --no-fallback \
  --target aarch64-android --threads 2 --crate-name bank --output "$out/bank" \
  --library-crates core,os,access,heap,global,alloc,std \
  core=lib/core.rti os=lib/os.rti access=lib/access.rti heap=lib/heap.rti \
  global=lib/global.rti alloc=lib/alloc.rti std=lib/std.rti \
  bank=examples/bank/src/main.rt,core,std
"$out/bank" > "$out/result.txt"
cmp "$out/result.txt" examples/bank/expected.txt
```

</details>

## ARM64 proof coverage

The [development branch](https://github.com/mengyun250-max/rattle-arm64/tree/proofs/arm64-refinement) checks the linked MIR (the compiler's intermediate representation) and actual ELF bytes in the same certificate. `RATTLE_ARM64_PROOF` selects the mode. If the selected mode fails, the driver does not fall back to another mode.

| Mode | What it proves | Scope |
| --- | --- | --- |
| `replay` (default) | Under the reference launch conditions, the ARM64 exit byte is an outcome permitted by the original MIR | Bounded replay. This is also the default path in 0.20.0 |
| [`process`](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/compiler/backend/arm64/proofs/README.md#由终止证明构造进程级证书) | Function termination proofs establish the process exit without replaying every iteration of a long loop | Supported integer calls, branches and countdown loops on the development branch |
| [`chain`](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/compiler/backend/arm64/proofs/README.md#多层直接调用与全输入证明) | Adds a return-value proof for every valid vector of `u64` arguments at the actual call instruction in `main`, plus the required stack space | Checked acyclic chains of direct calls with up to six arguments |

### From entry to exit

1. **Startup.** The [Linux input proof](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/compiler/backend/arm64/proofs/README.md#linux-参数与装载后的-mir) checks arguments, environment variables, the stack limit and the loaded MIR memory. The reference launch uses `/app`. Pass `--invocation` to check an additional configuration individually.
2. **Execution.** The [memory and register proofs](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/compiler/backend/arm64/proofs/README.md#进程行为与内存权限) cover six startup segments and the program body. Every executed instruction comes from the executable segment, preserves Android's `x18` and leaves non-writable cells unchanged. Within a mapping phase, changing inaccessible cells cannot affect the observable result.
3. **Behavior.** From the sixth successful reply through `exit_group`, a single fair MIR run explains every observation in upstream [`RattleBehavior`](rattle/compiler/backend/refinement/behavior/src/Behavior.antt), establishing `Explanation` and `Allows`. The six startup requests are checked separately.

`process` and `chain` allow arbitrary initial general-purpose registers, NZCV flags and unused initial stack contents. The process theorem uses the arguments written in the program. It covers a single thread with fixed addresses, six successful kernel replies and no user I/O. Arbitrary MIR, kernel failures, concurrency and execution at every load address remain open. Upstream's [`IsCompiledFrom`](rattle/compiler/backend/refinement/linux/specs/Executable.antt) for x86-64 Linux has a broader scope.

### Check the proof library with the released SDK

Put the 0.20.0 SDK's `bin/` directory on `PATH`. You will also need Git, Python 3 and a filesystem that supports symbolic links. This check uses standalone AnTT and needs no compiler rebuild. If you already have the branch, run the last two lines from `rattle/`.

```sh
set -eu
git clone --single-branch --branch proofs/arm64-refinement \
  https://github.com/mengyun250-max/rattle-arm64.git rattle-arm64-proof
cd rattle-arm64-proof/rattle
export ANTT="$(command -v antt)"
python3 tests/arm64_elf/machine.py --case behavior --negative --report behavior.json
```

AnTT rechecks all dependencies without using cached proofs and requires nine deliberately altered cases to fail at the expected theorems. It writes `behavior.json`. The trusted base includes the AnTT kernel, its native extensions for natural numbers, characters and strings, and the handwritten ARM64 and loader models.

### Recheck the ticket example

The [example](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/tests/arm64_elf/chain/src/main.rt) has four functions. With a budget of 9, a ticket price of 5 and a service fee of 1, `spent(5, 9)` returns 6, so `main` exits with 7. The call-site theorem also covers every other price and budget.

On the same development branch, follow the [source build](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/docs/ARM64_ELF.md#从源码重建) and [proof SDK setup](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/docs/ARM64_ELF.md#独立证明-sdk) instructions to build the full driver and matching proof libraries. Set `PROOF_SDK` to the absolute path of that SDK. Put `antt` and Python 3 on `PATH`. Run these commands in the branch's `rattle/` directory.

```sh
set -eu
export RATTLE_STACK_BYTES=67108864
export RATTLE_ARM64_SDK="$PROOF_SDK/share/verify"
export ANTT="$(command -v antt)"
out=$(mktemp -d)
fixture=tests/arm64_elf/chain
RATTLE_ARM64_PROOF=chain RATTLE_ARM64_EMIT_CERTIFICATE=1 \
  "$PROOF_SDK/bin/rattle" build --target aarch64-android --threads 2 \
  --crate-name arm64_chain --output "$out/chain" \
  --antt "Lib.antt=$fixture/proofs/Lib.antt" "arm64_chain=$fixture/src/main.rt"
"$PROOF_SDK/bin/rattle" verdict --mir --target aarch64-android --threads 2 \
  --crate-name arm64_chain --output "$out/chain.mir" "$out/chain.typed"
python3 tests/arm64_elf/machine.py --case chain \
  --elf "$out/chain" --checked-mir "$out/chain.mir" \
  --certificate "$out/chain.certificate.antt" \
  --invocation "$fixture/invocation.json" --report "$out/chain.json"
```

The [additional launch configuration](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/tests/arm64_elf/chain/invocation.json) supplies four arguments, two environment entries and 4 MiB of usable stack. The report in `$out/chain.json` shows a stack requirement of 384 bytes for the chain and 496 bytes including `main`. At [this revision](https://github.com/mengyun250-max/rattle-arm64/commit/da6e4a1fa28ddd564aa2b7b18bf001f80aa188e6), the Linux and Android drivers produced byte-identical ELF files, MIR and certificates.

A separate long-loop regression case takes 2⁶⁴ MIR loop restarts. **Check its certificate only. Never run that ELF.**

## Code and reference material

| Topic | Links |
| --- | --- |
| Compiler and runtime | [CLI](rattle/compiler/cli/rattle/src/main.rt) · [A64 assembler](rattle/compiler/backend/arm64/assembler/src) · [ELF linker](rattle/compiler/backend/link/src/arm64_elf.rt) · [System calls](rattle/compiler/backend/runtime/src/arm64_linux.rt) |
| Building and verification | [Bootstrap seed and checksums](https://github.com/mengyun250-max/rattle-arm64/tree/aarch64-seed-v0.19.0/rattle/bootstrap/prebuilt) · [Resuming a build](rattle/docs/ARM64_ELF.md#0191-断点续编) · [Per-program verification](rattle/compiler/backend/arm64/proofs/README.md#从验证后的-mir-直接构建) · [ELF page permissions and relocations](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/compiler/backend/arm64/proofs/README.md#elf-页权限与重定位) |
| Language and proofs | [Rattle guide](rattle/docs/GUIDE.md) · [AnTT primer](antt/docs/primer.md) · [Upstream overview, demos and acknowledgments](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/README.md) |
| History and applications | [Earlier releases and commands](https://github.com/mengyun250-max/rattle-arm64/blob/117bdf251d4a3c51ca1cc0d1b240123f527d00f0/README.md) · [Experimental Linux backend](rattle/compiler/backend/aarch64/README.md) · [Separately maintained Sculta-Rattle](https://github.com/ShuaixinHuang/sculta-rattle) |

This port is based on Anthropic Rattle `3237c149`. The A64 encoding, assembly and build work incorporates contributions from [punnerud/rattle's arm64-macos port](https://github.com/punnerud/rattle/tree/cb2ebf0f7f3bf5e59cddfd7fcca5cf2bfb5372b7). The port uses its own version numbers.

Copyright 2026 Anthropic PBC. The [Apache License 2.0](LICENSE) applies except where a directory states otherwise. See [NOTICE](NOTICE) for third-party credits and licenses.
