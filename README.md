# Rattle for Android ARM64 · 0.20.0

[中文构建与验证说明](rattle/docs/ARM64_ELF.md) · [引导包和校验值](https://github.com/mengyun250-max/rattle-arm64/tree/aarch64-seed-v0.19.0/rattle/bootstrap/prebuilt) · [汇编器](rattle/compiler/backend/arm64/assembler/src) · [ELF 链接器](rattle/compiler/backend/link/src/arm64_elf.rt) · [系统调用](rattle/compiler/backend/runtime/src/arm64_linux.rt)

本开发分支包含[ARM64 机器码证明](rattle/compiler/backend/arm64/proofs/README.md)的新工作。
原有回放保持默认。使用同版源码和驱动，可另外选择无须展开长循环的 `process`，
或增加调用点全输入证明的 `chain`。这些选项和独立的 ELF 布局检查见[复验说明](rattle/docs/ARM64_ELF.md#当前分支的已验证构建)。
两个新模式都验证上游 Linux 装载器的输入内存、每段执行的内存权限，以及启动后上游
[行为模型允许的退出过程](rattle/compiler/backend/arm64/proofs/README.md#进程行为与内存权限)。独立复验还可提供一份含参数、环境变量与栈限制的
[启动配置](rattle/compiler/backend/arm64/proofs/README.md#linux-参数与装载后的-mir)。
下方 0.20.0 下载仍对应已发布版本。

## 下载 0.20.0

| 用途 | 对应归档 |
| --- | --- |
| Android 终端，使用 Bionic | [Android ARM64 SDK](https://github.com/mengyun250-max/rattle-arm64/archive/refs/tags/aarch64-v0.20.0-android-arm64.tar.gz) |
| ARM64 Linux 开发环境，使用静态 musl | [Linux ARM64 SDK](https://github.com/mengyun250-max/rattle-arm64/archive/refs/tags/aarch64-v0.20.0-linux-arm64.tar.gz) |
| 重建编译器与复验机器码 | [0.20.0 源码](https://github.com/mengyun250-max/rattle-arm64/tree/aarch64-v0.20.0) |

两个 SDK 都可以生成 `aarch64-android` 可执行程序。请将所选归档解压到允许执行程序的目录，进入解压目录后运行 `sha256sum -c --quiet SHA256SUMS` 校验文件。

[Sculta-Rattle](https://github.com/ShuaixinHuang/sculta-rattle) 是单独维护的应用。运行相关编译器兼容性测试时，请使用独立检出的上游源码。

本版新增 ARM64 栈局部变量复用、整程序 MIR 优化和带缓冲的数值输出。可信程序可用 `build --unproved -O3 --whole-program --no-fallback` 并配套使用同版库的 `.rtb`、`.rti` 和 `.rtc`。命令示例及限制见[ARM64 优化](rattle/docs/ARM64_ELF.md#0200-的-arm64-优化)。

本仓库是独立维护的 ARM64 移植。0.20.0 直接构建上游 Rattle 的
[命令行入口](rattle/compiler/cli/rattle/src/main.rt)、解析器、类型检查器、MIR、
标准库与 AnTT 接口。原有基线代码生成器通过 A64 汇编器输出 ARMv8-A 指令。
Android 是默认目标，普通程序由编译器自己链接为静态 PIE，带 C 导入或导出的程序
输出可交给 NDK 的 ELF 目标文件。源码和引导过程见[移植说明](rattle/docs/ARM64_ELF.md)。

**证明范围**　当前源码支持[逐程序验证的 ARM64 构建](rattle/compiler/backend/arm64/proofs/README.md#从验证后的-mir-直接构建)，可直接从单个源码模块或整程序 `.typed` 文件生成可执行文件。原始目标文件、整程序优化和未验证程序仍需显式使用 `--unproved`。
本开发分支还可在限定的整数调用和循环上[由终止证明构造进程级证书](rattle/compiler/backend/arm64/proofs/README.md#由终止证明构造进程级证书)。这项功能需从源码重建驱动与证明库，已发布的 0.20.0 SDK 保持原样。
任意 MIR 到 ARM64 机器码的语义保持证明仍在开发中。ARM64 整程序构建使用通用 MIR 优化和 ARM64 基线指令生成。x86-64 专用指令选择与寄存器分配器仍限于 x86-64。只处理可信源码。

### 0.19.2 机器码证明与 Android 启动修复

AnTT 直接检查从三个 ELF 提取的字节。在指定系统调用应答下，三个程序均从入口走到
`exit_group(7)`。另外证明了任意 `u64` 的取小、任意 `u128` 的回绕加减、参数复制、
相对重定位和一次原子比较交换。启动辅助代码已重新生成，避开 Android 保留的 `x18`。
复验工具还直接读取七个 MIR 函数记录，用 Rattle 原版函数语义核对执行结果。
对固定代码形状的 `main`，结论覆盖全部 256 种字节常量。可用 `--case startup --elf 应用路径`
检查其他 Rattle 应用的启动寄存器及退出约定。

在仓库的 `rattle/` 目录中使用本版 SDK 复验。命令中的 `SDK` 指向解压后含 `bin` 和 `lib` 的目录。

```sh
python3 tests/arm64_elf/machine.py --case all --sdk "$SDK" --report arm64.json
```

[可证明的结论、假设、反例与复验方法](rattle/compiler/backend/arm64/proofs/README.md) · [移植记录](rattle/docs/ARM64_ELF.md#0192-机器码证明)

### 0.19.1 新增断点续编

在配置好 AnTT、`RATTLE_SEED` 与 ARM64 构建环境的 `rattle/` 中执行以下命令。
中断后重新执行同一行，复用校验通过的模块和阶段备份。

```sh
RATTLE_RESUME=1 RATTLE_JOBS=2 RATTLE_JOB_GIB=2 bash bootstrap/arm64-elf.sh all
```

这次更新构建工具，继续兼容 0.19.0 SDK。宿主链接、内存预算和独立重建见[续编说明](rattle/docs/ARM64_ELF.md#0191-断点续编)。

### 用 0.19 工具包跑上游示例

将对应的工具包解压到可执行文件系统，进入含 `bin`、`lib`、`examples` 的目录。
Android 的共享存储常常不能直接执行 ELF。请在终端应用的私有主目录中解压。

```sh
./bin/rattle build --unproved --target aarch64-android --threads 2 \
  --library-crates core,os,access,heap,global,alloc,std \
  --crate-name bank --output ./bank \
  core=lib/core.rti os=lib/os.rti access=lib/access.rti heap=lib/heap.rti \
  global=lib/global.rti alloc=lib/alloc.rti std=lib/std.rti \
  bank=examples/bank/src/main.rt,core,std
./bank
```

The 0.19 port builds the upstream 210-crate Rattle CLI for AArch64 ELF.
See [the build and ABI notes](rattle/docs/ARM64_ELF.md) for the bootstrap
seed, the NDK link and the limits of proof coverage.

<details>
<summary>0.18 及更早版本的实验性 Linux 后端与历史用法</summary>

[Build and test the experimental AArch64 compiler](rattle/compiler/backend/aarch64/README.md)
· [示例程序](rattle/compiler/backend/aarch64/examples)

This independent fork adds an unproved Linux AArch64 target. It can build
the [Sculta-Rattle CLI](rattle/compiler/backend/aarch64/README.md#full-sculta-rattle-cli-with-a-staged-front-end)
and rebuild its [native source driver and MIR compiler](rattle/compiler/backend/aarch64/README.md#native-source-driver-in-rattle)
from Rattle sources. AnTT is still required for the reference front end.
The bundled `--std` path talks to AnTT directly from Rattle. It runs the
upstream `fraction_arithmetic`, `sequences` and `lunar_lander` examples with
byte-identical expected output. Use only trusted sources. The [checked arithmetic models](rattle/compiler/backend/aarch64/README.md#checked-branch-and-callback-address-arithmetic)
cover branch displacements, bit fields, static callback addresses and
byte-vector bitmasks. A separate [native parser](rattle/compiler/backend/aarch64/bootstrap/parse.rt)
runs the original compiler's `syntax` library on single Rattle files.
The complete upstream compiler,
optimizations and machine-code correctness theorem still target x86-64.

### 0.18 历史工具链快速开始

在 Linux ARM64 上使用仓库指定的 Rust 工具链。先构建 AnTT，再生成
原生驱动、代码生成器和链接器。脚本会从源码重建前两个组件并核对字节。

```sh
(cd antt && cargo build --release --locked -p antt)
export ANTT="$PWD/antt/target/release/antt"
cd rattle/compiler/backend/aarch64
work=$(mktemp -d)
bash tools/bootstrap-native.sh --unproved "$work/compiler"
"$work/compiler/local/bin/rattle-native" --unproved examples/echo.rt -o "$work/echo"
printf 'Rattle ARM64\n' | "$work/echo"
```

发布包解压后可以直接运行 `./bin/rattle-native --help`。只编译可信源码。
[多文件工程和 Sculta-Rattle 编译示例](rattle/compiler/backend/aarch64/README.md#native-source-driver-in-rattle)
说明了标准库、内存和运行环境要求。0.12 起支持最多 256 个参数的内部调用。
0.13 新增部分 `impl Trait` 支持。0.14 接入文件读写和目录操作。
0.15 支持共享、可变和堆上对象的部分 `dyn Trait` 调用。[原版示例检查](rattle/compiler/backend/aarch64/tests/first-programs.sh)
会逐字节核对分数运算、序列、月球着陆模拟和形状报告的输出。
0.16 支持[静态函数表](rattle/compiler/backend/aarch64/examples/static_fn.rt)、
标准库的 [`Result` 返回和流刷新](rattle/compiler/backend/aarch64/examples/buffered.rt)，
可编译原编译器的 [`limits` 与 `base` 两个库](rattle/compiler/backend/aarch64/README.md#compiler-crate-check)并调用其中的函数。
0.17 增加有符号和无符号字节向量比较。带编译器索引的发布包可运行
`./bin/rattle-parse < 程序.rt`，通过原版 `syntax` 库检查声明和函数体，
报错时给出行号和字节列。此工具只解析单个文件，不展开宏，也不检查类型或契约。
0.18 增加 [Linux 线程、独立线程局部存储和计时](rattle/compiler/backend/aarch64/README.md#linux-threads)。
两个后端都通过原版 [tied](rattle/tests/programs/tied/src/main.rt) 的双线程测试。
新增[向量掩码选择和数组转换](rattle/compiler/backend/aarch64/examples/lanes_select.rt)，
可以运行[上游线程池、编码和数据结构示例](rattle/compiler/backend/aarch64/tests/indexed/compiler_jobs.rt)。
编译器索引合计 35,816 项，按需编译的验证范围见[说明](rattle/compiler/backend/aarch64/README.md#compiler-crate-check)。
这些检查尚未覆盖整个上游编译器。下方保留上游项目介绍。

</details>

---

# Rattle

Research preview. Not maintained and not accepting contributions.

> [!WARNING]
> Rattle is not security audited, so it should not be used for deployment or verification of untrusted or malicious code.

Rattle is a Rust-like, dependently-typed language with the following goals:

- **Correctness**: Rattle enables end-to-end verification of general-purpose programs, all the way down to their executable's bytes running on the target processor. It includes memory safety by default but scales up to functional correctness proofs of large systems, and it clearly states its assumptions on its environment.
- **Fast compilation**: Rattle aims for 10x faster debug builds than Rust and fast incremental builds, with less than 100ms from an edit to a binary in incremental mode.
- **Fast binaries**: Rattle is as expressive as Rust and is suitable for low-level systems programming, from OS kernels and drivers to language runtimes to distributed systems. It has a fully verified, self-hosted O3 backend that is competitive with LLVM O3.

We built Rattle to enable the development of high-performance, general-purpose programs with strong correctness guarantees and a relatively small trusted codebase. Our design of Rattle is intended to scale to large codebases and with increasing model intelligence, where smarter models can assist with mechanizing the proofs for increasingly complex implementations. We believe formal verification of programs is a critical technology for enabling the correct and secure development of software when LLMs write most code.

This repository contains several major artifacts:

| Folder | Contents |
|---|---|
| [`rattle/`](rattle/README.md) | The Rattle language: its compiler, program logic, standard library and examples |
| [`antt/`](antt/README.md) | AnTT, the dependent type theory and proof assistant in which contracts and proofs are written |
| [`x86-model/`](x86-model/README.md) | A formal model of x86 processors and Linux processes, in both Lean and AnTT |

## Overview

Rattle functions are annotated with `requires` and `ensures` contracts, which are expressed in AnTT. For example, this accessor of [a `Vec`](rattle/tests/programs/vec/vec/src/lib.rt) has no bounds check, since each caller proves that the index is in bounds.

```rattle
#[total]
pub fn at(&self, index: usize) -> &T
    requires { index < length self.now }
    ensures { specs.IsAt self.now index result.now }
{
    unsafe { &*self.buffer.as_ptr().add(index) }
}
```

Rattle has fully defined formal semantics on its MIR, the compiler's intermediate representation, and a function's contracts are lifted into proof obligations over its MIR. The compiler then lowers MIR into an x86 Linux executable via its verified backends, and each backend has to prove that it preserves the original program's semantics. Because the surface language does not currently have defined semantics, the frontend's compilation of Rattle source to MIR is trusted. 

The compiler itself is [bootstrapped directly from AnTT](rattle/README.md#bootstrapping). See [the threat model](rattle/docs/THREAT_MODEL.md) for more details.

## Demos

### Rattle

- [A verified compiler](rattle/examples/exprc/README.md) from a small expression language to x86 executables. Its specification is just an interpreter, and its theorem is one line: when Linux loads and runs the bytes it emits, they print what the interpreter returns.
- [A verified zlib](rattle/examples/zlib/README.md) that decompresses whole files about 1.5x as fast as libdeflate, the fastest unverified library in our preliminary benchmark. Three implementations meet the same 500-line specification, and even the inline AVX-512 assembly is proved.
- [A verified ray tracer](rattle/examples/ray_tracer/README.md), proved from the physics over real numbers down to floating point, SIMD and threads. Its specification is proven to converge to the rendering equation, and the implementation is competitive with industry ray tracers on millions of shapes (preliminary).

### AnTT

- [Nearly all of Lean's Mathlib](antt/mathlib/README.md), as an AnTT library: over 230,000 theorems, translated and checked.
- [An existing Lean proof of the Generalized Riemann Hypothesis](antt/mathlib/README.md), based on Levent Alpöge's proof with Claude, and translated into 1.4 GB of AnTT proof terms and checked. The same checker that verifies your Rattle programs scales to research mathematics. Note that this proof has not been peer-reviewed yet.

### The formal x86 processor model

- [Linux boots on the model](x86-model/x86-examples/README.md), from reset to a shell on four processors. It can also boot a second Linux inside a virtual machine. The model is executable (in Lean) and complete enough to run a real kernel.
- [Full user-space applications](x86-model/x86-examples/README.md), such as GCC, Python, Java with its JIT, nginx and Doom run. Even Lean runs on the model, where it checks a proof about the model while running on the model.
- [A verified compiler for a small expression language in Lean](x86-model/x86-demo/README.md), the counterpart of the Rattle one, shows how to prove programs against the model.

## Getting Started

- To write Rattle programs, [build the compiler](rattle/README.md#building-from-source) and read [the guide](rattle/docs/GUIDE.md).
- To learn AnTT, read [the primer](antt/docs/primer.md).
- To work with an AI model, give it [the two skills](skills). They follow the Agent Skills format, so you can copy them into your tool's folder of skills.
- To run binaries on the x86 processor model, follow [its build instructions](x86-model/README.md#building) and look at [the demo applications](x86-model/x86-examples/README.md).

## Security considerations

[The threat model](rattle/docs/THREAT_MODEL.md) enumerates the trusted base, and lists known holes. [AnTT's README](antt/README.md#trusted-base) describes the proof checker's trusted base.

- AnTT and Rattle both have known holes, and there may be more. Please do not use either for production use cases.
- Bootstrapping the Rattle toolchain depends on AnTT, which is currently unverified, which then uses the Rust toolchain. Theorems about Rattle's compiler do not strictly carry over to the `rattle` executable since it statically links AnTT and musl.
- Our proofs end at a model of x86 and Linux, whose match with the real ones is tested, not proved. It makes assumptions about its environment, and nothing checks them at run time. For example, it assumes the processor and kernel have no bugs, no debugger is attached, and nobody (including the program itself) writes to its memory through `/proc`. See [the threat model summary](rattle/docs/THREAT_MODEL.md#the-machine) and the full lists of assumptions for [Linux](x86-model/x86-user/docs/CLAIM.md) and [the processor](x86-model/x86/docs/CLAIM.md).
- A check does not defend against hostile build files or forged caches. Do not share AnTT's or Bazel's cache with people or jobs that you do not trust.
- Rattle makes no guarantees for a program that's built without proofs.
- The scripts under `tools` and `tests` folders are for trusted input only.

## Open questions

- **Effects**: Contracts can say which system calls a function makes and whether it may panic or fail to terminate, but each statement has its own mechanism. Can we unify these with an effect system in the surface language?
- **Contract legibility**: How can we make contracts legible to human readers that aren't familiar with AnTT? And how can we design the "pit of success" for adopting formal methods?
- **Proving abort-freedom with stack and heap overflows**: Rattle's semantics model stack and heap overflows but currently don't provide a mechanism to rule them out. How should resource bounds look in contracts and get passed to the optimizing backend?
- **Proving liveness and constant time**: We can prove termination but can't show liveness or security properties around timing or side channels.
- **Proving FFI**: Calls to C take their declared contract as an axiom, and no theorem covers the resulting executable. Is there a way we can easily compose theorems across languages?
- **Rattle for kernel development**: Rattle is ideal for high assurance kernel development but needs a freestanding target, model of the hardware, and assembly stubs that don't conform to the calling convention.
- **More targets**: How should library crates be proven across multiple target architectures and operating systems? We currently only support x86-64 Linux with no glibc.
- **Scaling verification**: Rattle currently verifies a single userspace Linux process. How can it scale up to theorems for large distributed systems?
- **Incremental adoption**: How can we make it easy to incrementally adopt Rattle within an existing Rust crate graph as well as from other language ecosystems, like JavaScript, the JVM, and .NET?
- **Toolchain and package management**: Rattle currently assumes a monorepo-like setup driven by Bazel and doesn't provide any package registry.

## Acknowledgments

Rattle builds on decades of work from the programming languages community. We owe the most to:

- **Rust**: Rattle's syntax, type system, MIR, and standard library all follow Rust's, and our borrow checker follows Polonius. Our design for pinning comes from withoutboats's articles, especially Pinned Places (withoutboats, 2024).
- **RustBelt and its successors**: Our program logic builds on Iris (Jung et al., JFP 2018), RustBelt (Jung et al., POPL 2018), RustBelt Meets Relaxed Memory (Dang et al., POPL 2020), RustHornBelt (Matsushita et al., PLDI 2022), RefinedRust (Gäher et al., PLDI 2024) and its follow-up (Gäher et al., OOPSLA 2026), and Nola (Matsushita et al., PLDI 2025).
- **Semantics**: MIR's semantics draw on MiniRust, Miri (Jung et al., POPL 2026), Interaction Trees (Xia et al., POPL 2020), Choice Trees (Chappe et al., POPL 2023), and VIP (Lepigre et al., POPL 2022).
- **Termination and deadlock freedom**: We follow Deadlock-Free Channels and Locks (Leino et al., ESOP 2010), Modular Termination Verification (Jacobs et al., ECOOP 2015), and Ghost Signals (Reinhard et al., CAV 2021).
- **Verified compilation**: Our backend's proofs follow the papers on CompCert (Leroy, CACM 2009) and Concurrent CompCert (Cuellar et al., Princeton TR 2020), along with Sequential Reasoning for Optimizing Compilers under Weak Memory Concurrency (Cho et al., PLDI 2022).
- **Compilers and runtimes**: We take our approach to generics from Swift, many optimizations from LLVM, our compiler's data-oriented design from Zig, and our allocator's design from Mimalloc (Leijen et al., APLAS 2019).
- **Type theory**: AnTT implements Cartesian cubical type theory (Angiuli et al., MSCS 2021) with higher inductive types (Cavallo et al., POPL 2019). It draws on cooltt, redtt, Agda, and András Kovács's cctt and smalltt, and its libraries follow Lean and Mathlib.
- **Processor and memory modeling**: We implement a standard non-deterministic operational semantics that describe x86 processors. The instruction semantics are based on the Intel and AMD manuals, as well as on synthesis of observed experimental data, similar to Stratified Synthesis (Heule et al., PLDI 2016). We implement an x86-TSO memory model (Sewell et al., CACM 2010).

See [Rattle's related work](rattle/RELATED_WORK.md), [AnTT's sources](antt/docs/sources.md), and [the notices](NOTICE) for the full lists.

## License

Copyright 2026 Anthropic PBC

The code is under the [Apache License 2.0](LICENSE), except where a folder's `NOTICE` or license file says otherwise. [`NOTICE`](NOTICE) lists the notices for the work of others.
