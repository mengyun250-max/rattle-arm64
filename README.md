# Rattle ARM64

**简体中文** · [English](README.en.md) · [构建指南](rattle/docs/ARM64_ELF.md) · [证明开发分支](https://github.com/mengyun250-max/rattle-arm64/tree/proofs/arm64-refinement)

这是 [Anthropic Rattle](https://github.com/anthropics/rattle) 的独立 ARM64 移植。你可以在 Android 终端或 ARM64 Linux 上编译 Rattle 程序，用 AnTT 检查合约，并为支持的程序核对可执行文件里的机器码。

- **直接使用**　下载下方的 0.20.0 SDK。默认构建会检查证明，`clamp` 示例可在 SDK 内完成。
- **复验新证明**　使用 `proofs/arm64-refinement` 分支和配套编译器。新增的 `process` 和 `chain` 模式可以证明部分整数程序的长循环与多层调用。
- **了解边界**　这是研究用工具链。请只处理可信代码和缓存，避免用于生产部署或验证不可信输入。详见[威胁模型](rattle/docs/THREAT_MODEL.md)。

## 下载 0.20.0

按**运行编译器的环境**选择 SDK。两个版本的默认编译目标都是 `aarch64-android`。

| 运行环境或用途 | 下载 | 说明 |
| --- | --- | --- |
| Android ARM64 终端 | [Android SDK](https://github.com/mengyun250-max/rattle-arm64/archive/refs/tags/aarch64-v0.20.0-android-arm64.tar.gz) | 使用 Bionic 和 `/system/bin/linker64` |
| ARM64 Linux | [Linux SDK](https://github.com/mengyun250-max/rattle-arm64/archive/refs/tags/aarch64-v0.20.0-linux-arm64.tar.gz) | 静态链接 musl |
| 重建发布版 | [源码归档](https://github.com/mengyun250-max/rattle-arm64/archive/refs/tags/aarch64-v0.20.0.tar.gz) | [浏览发布源码](https://github.com/mengyun250-max/rattle-arm64/tree/aarch64-v0.20.0) |

将压缩包解到允许执行程序的目录。Android 上建议使用终端应用的私有主目录。保留 `bin/`、`lib/`、`share/` 和 `examples/` 的相对位置，使用同版编译器、标准库和证明库。

## 第一个带证明的程序

在解压后的 SDK 根目录运行。`clamp(12, 3, 7)` 把 12 限制到 3 至 7 之间。程序确认结果为 7 后，以 **7** 退出。最后一行检查这个特意选择的退出码。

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

成功后，`$out/clamp` 是可执行文件，`$out/clamp.certificate.antt` 是包含程序内容的证书。`.typed` 和 `.theorem` 是中间文件。指定的证明未通过时，驱动会拒绝生成可执行文件。

<details>
<summary>运行整程序优化示例 bank（显式跳过证明）</summary>

0.20.0 支持 ARM64 栈局部变量复用、整程序 MIR 优化和带缓冲的数值输出。下例在 SDK 根目录使用同版的七个库模块，最后比较程序输出与预期文件。使用 `--unproved` 的构建没有机器码证明。详见[优化选项与限制](rattle/docs/ARM64_ELF.md#0200-的-arm64-优化)。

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

## ARM64 证明进度

[开发分支](https://github.com/mengyun250-max/rattle-arm64/tree/proofs/arm64-refinement)把链接后的 MIR（编译器中间表示）与实际 ELF 字节放在同一份证书中检查。`RATTLE_ARM64_PROOF` 选择检查方式。显式选择的模式失败后，驱动不会自动降级。

| 模式 | 证明什么 | 适用范围 |
| --- | --- | --- |
| `replay`（默认） | 在固定启动条件下，ARM64 程序的退出字节是原版 MIR 允许的结果 | 有步数上限的回放。0.20.0 已具备这条默认路径 |
| [`process`](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/compiler/backend/arm64/proofs/README.md#由终止证明构造进程级证书) | 用函数终止证明构造进程退出证书，无须逐次展开长循环 | 开发分支支持的整数调用、分支和递减循环 |
| [`chain`](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/compiler/backend/arm64/proofs/README.md#多层直接调用与全输入证明) | 在 `process` 之上，从 `main` 的实际调用指令开始，证明每组合法 `u64` 实参的返回值，并求出所需栈空间 | 通过检查的无环直接调用链，最多六个参数 |

### 从入口到退出

1. **启动**　[Linux 输入证明](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/compiler/backend/arm64/proofs/README.md#linux-参数与装载后的-mir)核对参数、环境变量、栈限制和装载后的 MIR 内存。默认启动使用 `/app`，可用 `--invocation` 逐份复验其他配置。
2. **执行**　[内存与寄存器证明](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/compiler/backend/arm64/proofs/README.md#进程行为与内存权限)覆盖六段启动执行和主程序。每条已执行指令都从可执行段取出，保持 Android 的 `x18`，并保留所有不可写单元的内容。同一映射阶段内，修改不可访问的单元不会影响可观察结果。
3. **行为**　从第六次成功回复到 `exit_group`，上游 [`RattleBehavior`](rattle/compiler/backend/refinement/behavior/src/Behavior.antt) 的同一条公平 MIR 运行解释所有观察时刻，并给出 `Explanation` 和 `Allows`。六次启动请求单独验证。

`process` 和 `chain` 允许任意初始通用寄存器、NZCV 标志和未占用的初始栈内容。进程结论仍使用程序中写下的实参。模型限于指定地址、六次成功的内核回复，以及无用户 I/O 的单线程程序。任意 MIR、内核失败、并发和所有装载地址上的执行仍待证明。上游面向 x86-64 Linux 的 [`IsCompiledFrom`](rattle/compiler/backend/refinement/linux/specs/Executable.antt) 是更广的目标。

### 先用现有 SDK 检查证明库

把 0.20.0 SDK 的 `bin/` 加入 `PATH`，准备 Git、Python 3 和支持符号链接的文件系统。下面的检查只用独立的 AnTT，无需重建编译器。已有该分支的读者可直接在 `rattle/` 目录执行最后两行。

```sh
set -eu
git clone --single-branch --branch proofs/arm64-refinement \
  https://github.com/mengyun250-max/rattle-arm64.git rattle-arm64-proof
cd rattle-arm64-proof/rattle
export ANTT="$(command -v antt)"
python3 tests/arm64_elf/machine.py --case behavior --negative --report behavior.json
```

检查会重新核验全部依赖，并要求九个故意改错的样例在指定定理上失败。报告写入 `behavior.json`。核验依赖 AnTT 内核、自然数、字符和字符串原生扩展，以及手写的 ARM64 和装载模型。

### 复验购票样例

[源程序](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/tests/arm64_elf/chain/src/main.rt)有四个函数。预算 9，票价 5，手续费 1，`spent(5, 9)` 应返回 6，因此 `main` 以 7 退出。证明还覆盖从该调用点传入的其他价格和预算。

在同一开发分支上，按[源码构建](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/docs/ARM64_ELF.md#从源码重建)和[安装证明库](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/docs/ARM64_ELF.md#独立证明-sdk)准备同一版本的完整驱动与证明库。将 `PROOF_SDK` 设为该 SDK 的绝对路径，确保 `antt` 和 Python 3 在 `PATH` 中。以下命令在该分支的 `rattle/` 目录运行。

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

[额外启动配置](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/tests/arm64_elf/chain/invocation.json)含四个参数、两个环境变量和 4 MiB 可用栈。复验结果写入 `$out/chain.json`，报告调用链需要 384 字节，加上 `main` 共 496 字节。[该版证明](https://github.com/mengyun250-max/rattle-arm64/commit/da6e4a1fa28ddd564aa2b7b18bf001f80aa188e6)在 Linux 和 Android 两版驱动上生成了逐字节相同的 ELF、MIR 和证书。

另一个长循环回归样例包含 2⁶⁴ 次 MIR 循环重启，**只验证证书，切勿运行该 ELF**。

## 代码与资料

| 主题 | 入口 |
| --- | --- |
| 编译器和运行时 | [命令行](rattle/compiler/cli/rattle/src/main.rt) · [A64 汇编器](rattle/compiler/backend/arm64/assembler/src) · [ELF 链接器](rattle/compiler/backend/link/src/arm64_elf.rt) · [系统调用](rattle/compiler/backend/runtime/src/arm64_linux.rt) |
| 构建与复验 | [引导包与校验值](https://github.com/mengyun250-max/rattle-arm64/tree/aarch64-seed-v0.19.0/rattle/bootstrap/prebuilt) · [断点续编](rattle/docs/ARM64_ELF.md#0191-断点续编) · [逐程序验证](rattle/compiler/backend/arm64/proofs/README.md#从验证后的-mir-直接构建) · [ELF 页权限与重定位](https://github.com/mengyun250-max/rattle-arm64/blob/proofs/arm64-refinement/rattle/compiler/backend/arm64/proofs/README.md#elf-页权限与重定位) |
| 语言与证明 | [Rattle 指南](rattle/docs/GUIDE.md) · [AnTT 入门](antt/docs/primer.md) · [上游项目、示例与致谢](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/README.md) |
| 历史与应用 | [早期版本和原有命令](https://github.com/mengyun250-max/rattle-arm64/blob/117bdf251d4a3c51ca1cc0d1b240123f527d00f0/README.md) · [实验性 Linux 后端](rattle/compiler/backend/aarch64/README.md) · [独立维护的 Sculta-Rattle](https://github.com/ShuaixinHuang/sculta-rattle) |

本移植基于 Anthropic Rattle `3237c149`，A64 编码、汇编和构建工作包含 [punnerud/rattle 的 arm64-macos 移植](https://github.com/punnerud/rattle/tree/cb2ebf0f7f3bf5e59cddfd7fcca5cf2bfb5372b7)的贡献。移植版本号独立于上游。

Copyright 2026 Anthropic PBC。除另有声明的目录外，代码遵循 [Apache License 2.0](LICENSE)。第三方来源与许可见 [NOTICE](NOTICE)。
