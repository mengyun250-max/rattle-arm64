# ARM64 ELF 的机器码证明

[A64](antt-project.json) 是 Rattle ARM64 移植的独立 AnTT 工程。它把链接后的真实字节解释为 A64 指令，检查程序从何处取指、如何改变寄存器和内存，以及最终交给内核的参数。这里有两种结论，具体进程路径和带前提的全称定理。两者的输入范围不同。

## 从 ELF 入口开始的三条路径

| ELF 与入口 | 读入的指令位置 | 到退出请求的执行步数 | 关键结果 |
| --- | ---: | ---: | --- |
| [contract](src/Trace.antt) `0xc050` | 329 | 264 | 1 条相对重定位，`main` 返回 7 |
| [minimum](src/MinimumRun.antt) `0xc120` | 376 | 316 | 2 条重定位，调用 `minimum(7, 10)` 后检查返回值 |
| [wide](src/SdkRun.antt) `0x114c0` | 1,978 | 10,385 | 43 条重定位，跨 64 位进位和借位，标准库退出清理 |

指令位置按文件分别计数。执行步数会重复计算循环，包含最终的 `SVC #0`，排除内核处理时间。
三个 `from_entry` 结论均停在 `x8 = 94`、`x0 = 7` 的 `exit_group` 请求。入口是相对于加载基址的地址。

[Script](src/Script.antt) 固定加载偏移 `0x4000`、初始 SP `0x80000000`、一个名为 `/app` 的参数、
空环境和 8 MiB 栈限额。为每次系统调用检查请求再提供约定应答，依次经过 `prlimit64`、
退出栈和参数区的两次 `mmap`、`rt_sigaction`、栈映射与 `mprotect`。
[WideBoot](src/WideBoot.antt) 在第 627 步到达标准库样例的 `main`。
[SdkRun](src/SdkRun.antt) 从同一状态继续运行 9,758 步，验证两次运算的入参、返回寄存器和退出值。
采用单线程、普通小端内存、地址无别名、无外部干扰、独占标记有效时写入成功的条件。
屏障在这条单线程路径上不产生可见重排。

## 对任意输入成立的结论

| 经检查的定理 | 前提与保证 |
| --- | --- |
| [Verdict.contract](src/Verdict.antt) | 从最后的 `BL` 开始。可用栈至少 96 字节时 16 步发出退出请求。可用栈在 16 至 95 字节时 8 步触发 `BRK #0`。 |
| [Minimum.all_u64](src/Minimum.antt) | 对全部 `u64` 输入对，`x < y` 时 29 步，其他情况 27 步，`x6` 返回较小值。栈帧 128 字节。 |
| [Wide.all_u128](src/Wide.antt) | 两个任意 `u128` 的回绕加减。28 步返回，`x6` 为低位、`x2` 为高位。栈帧 144 字节。 |
| [Copy.argv](src/Copy.antt) | 可访问且互不重叠的两个字节范围，指针不回绕。复制 `n` 个非零字节和结尾零字节恰需 `3(n+1)` 步。范围外的字节不变。 |
| [RelaLoop.apply_all](src/RelaLoop.antt) | 对 `n` 个有效的 `R_AARCH64_RELATIVE` 记录，目标在表后、互不重复且可写。`9n+2` 步写完，写入值为加载偏移加上原始加数再取低 64 位。保留非目标单元。 |
| [CompareExchange](src/CompareExchange.antt) | 在样例中的实际比较交换位置，对任意有效旧值和期望值证明不匹配跳过、匹配写入和人为清除独占标记后的重试。没有并发进度保证。 |
| [Syscall.write_abi](src/Syscall.antt) | `write` 的 7 条指令。检查参数、调用号 64、寄存器保存及恢复。对满足返回约定的内核应答，把 `x0` 的原始值传给 `x6`，不假定写入成功。 |

[Frame.Entry](src/Frame.antt) 给出函数级证明的加载偏移、低半地址空间、栈对齐和栈限额前提。
`minimum` 与 `wide` 也检查栈不足时的 8 步陷阱和可修改的栈单元。
[Byte](src/Byte.antt) 与 [Access](src/Access.antt) 检查字节读写、跨单元的小端拼接、访问权限和相邻数据的保留。
[Arithmetic](src/Arithmetic.antt)、[Flags](src/Flags.antt) 与 [Carry](src/Carry.antt) 检查进位、借位、带符号溢出和条件码。
[Patch](src/Patch.antt) 与 [Immediate](src/Immediate.antt) 覆盖分支补丁、`ADRP + ADD` 和 `MOVZ/MOVK`。
[Platform](src/Platform.antt) 检查保留寄存器 `x18`，包括启动辅助函数的全部 256 个位置。

## 从实际 MIR 字节到寄存器

[Arm64Proof](refinement/antt-project.json) 和主工程分别检查。它挂载 Rattle 原版
[函数语法](../../../mir/specs/Internal/Grammar.antt)、[语法树解释](../../../mir/specs/Items.antt)
及 [run_function](../../../../logic/semantics/denotation/src/Denotation.antt)。
单独运行 AnTT 时，[类型适配脚本](../../../../tests/arm64_elf/mir_types.py)
从 `compiler/mir/src` 提取数据类型声明，核对独立工程需要的 `Rattle.mir.types`。
它不解析二进制 MIR。语义检查使用项目中的 AnTT 定义。

| 定理 | 输入与结论 |
| --- | --- |
| [Bodies](refinement/src/Bodies.antt) | 从两份 `verdict --mir` 读取 3 个完整的函数记录。检查入口和被调项编号、参数、结果、局部类型、分支、调用、返回及记录末尾。 |
| [Programs](refinement/src/Programs.antt) | 任意合法的两个 `u64`，在栈充足时，`run_function` 的结果等于 27 或 29 步之后的 `x6`。两个固定程序的函数树与实际 ELF 的退出寄存器相符。 |
| [Call](refinement/src/Call.antt) | 检查调用请求、参数、被调函数的结果以及调用方接到应答后的执行。调用 `minimum(7,10)` 应答 7 后返回 7，若收到 10 则返回 1。 |
| [Core](refinement/src/Core.antt) · [Methods](refinement/src/Methods.antt) · [Forward](refinement/src/Forward.antt) | 解析 `wide.mir` 与 `core.mir` 中的 4 个函数记录。按编号连接包装函数和标准库方法。任意合法 `u128` 在栈充足时，标准库方法返回值与被调位置执行 28 步后的 `x2:x6` 相等。包装函数的证明涵盖 MIR 调用请求和续算。 |
| [Literal](refinement/src/Literal.antt) · [Instance](refinement/src/Instance.antt) | 对 `0..255` 的任一字节，检查包含该常量的函数记录和在 `0xc02c` 装入它的 `MOVZ`。从 `0xc128` 的 `BL` 开始，16 步退出或 8 步栈陷阱。实例检查从输入自行读取常量。 |

`run_function` 在值树中保留跨函数的调用及其后续计算。这里显式验证调用方和被调方，
没有证明整个 Rattle 调度器或所有系统交互的等价性。`wide` 的四个函数来自逐库 MIR，
没有使用 `verdict` 为整个 Rust 方言程序出具源码证明。函数记录按审阅过的位置取出。
文件包头、尾部校验值和任意未检查的元数据不在通用反序列化证明之内。

## 如何复验

在仓库或复验包的 `rattle/` 中运行。需要 Python 3.9 及以上和本仓库版本的 `antt`。
`SDK` 指解包后包含 `bin` 和 `lib` 的目录。可通过 `ANTT` 和 `RATTLE_COMPILER` 显式指定命令。
使用旧 SDK 的编译结果会触发启动寄存器检查。

```sh
python3 tests/arm64_elf/machine.py --case all --sdk "$SDK" --report arm64.json
```

复验包内同时提供三份 ELF、两份 `verdict --mir`、两份逐库 MIR，以及常量为 255 的另一组文件。
以下命令只读取文件。已解包 SDK 中的 `bin/antt` 可直接用于这两种检查。

```sh
export ANTT="$SDK/bin/antt"
python3 tests/arm64_elf/machine.py --case all --elf-dir elf \
    --mir-dir mir --crate-mir-dir mir --report loaded.json
python3 tests/arm64_elf/machine.py --case literal --elf elf/byte-255 \
    --literal-mir mir/byte-255/main.mir --negative --report byte.json
```

`--case literal` 先将审阅区间中除单个指令槽外的内容与模板逐字节比对，再把该槽的四字节和
完整 MIR 写入临时 `Candidate` 模块。AnTT 核对 MIR 函数声明、操作数、指令与退出值。
此实例结论从最后一条调用 `main` 的 `BL` 开始。表中的 264 步入口结论专属原始返回 7 的程序。

`--case all` 和 `--case contracts` 检查两层工程，使用相同的临时 ELF 指令表。
未指定 `--mir-dir` 或 `--crate-mir-dir` 时，相应表使用库中的记录并在终端说明。
只查一个 ELF 可以用 `--case minimum --elf elf/minimum`。单样例模式只替换一个指令表，
报告中的声明总数仍覆盖整个机器码工程。

`--negative` 要求指定模块对每处临时变异产生声明级 `TypeMismatch`。
`--case all` 有 29 个 ELF 反例。再提供两个 MIR 目录会增加 2 个 MIR 反例。
仅检查 MIR 变异可用 `--negative-mir`。`--case literal --negative` 另有一个把常量位翻转的反例。
`arm64_binding` 记录本次读取的 ELF、SHA-256 和文件区间。`arm64_refinement.mir_binding`
记录外部 MIR 文件和取出的字节范围。常量检查使用 `arm64_literal`。报告只在所有请求的步骤通过后生成。

仅在完整源码仓库中，按[构建说明](../../../../docs/ARM64_ELF.md)准备逻辑库后，可将两个带合约程序的源码检查、
`verdict --mir`、解释执行、机器码检查及原生执行连在一起。该命令会执行本地构建的程序。

```sh
export ANTT="$SDK/bin/antt"
RATTLE_ARM64_MACHINE=1 bash tests/arm64_elf/contract/check.sh "$SDK/bin/rattle"
RATTLE_ARM64_BYTE=255 bash tests/arm64_elf/contract/check.sh "$SDK/bin/rattle"
```

设置 `RATTLE_ARM64_BYTE` 会单独生成相应的 `main.rt` 和返回值合约，默认产物位于
`build/arm64-contract/byte-255/` 等独立子目录。重新生成逐库 MIR 可使用下面的命令。

```bash
mkdir -p mir
libs=(core os access heap global alloc std)
common=(--threads 1 --target aarch64-android --library-crates core,os,access,heap,global,alloc,std)
args=()
for lib in "${libs[@]}"
do
    args+=(--interface "$SDK/lib/$lib.rti")
done
"$SDK/bin/rattle" mir --crate-name arm64_wide "${common[@]}" "${args[@]}" \
    --output mir/wide.mir tests/arm64_elf/wide/src/main.rt
"$SDK/bin/rattle" mir --crate-name core "${common[@]}" \
    --output mir/core.mir library/core/src/lib.rt
```

## 检查其他应用的启动 ABI

[启动工程](startup/src/Lib.antt)接受本版 Rattle 生成的自包含 ARM64 PIE，按程序头读取实际入口及只读、
可执行和可写段。以下命令只读文件。`APP` 是 Rattle 生成的应用可执行文件路径。

```sh
ANTT="$SDK/bin/antt" python3 tests/arm64_elf/machine.py --case startup \
    --elf "$APP" --report startup.json
```

在起始地址后的前 59 个指令位置和从偏移 `0xf0` 开始的 257 个位置检查全部显式寄存器。
跳过两段间一个填充字。检查从偏移 `0x60` 的 `BL` 到辅助函数的跳转和返回地址，
以及对齐且不回绕的映射下任意初态在所列各位置单步执行时的 `x18` 保留。
若应用返回到偏移 `0xdc`，再过三条指令会以 `x6 % 256` 为状态发出 `exit_group`。
这不保证应用能启动、一定返回或其余代码正确。`--negative` 把一个辅助函数指令换为
旧版出现过的 `LDRB W18,[X15]` 并要求 `helper` 定理失败。

## 可信边界

1. [读取脚本](../../../../tests/arm64_elf/machine.py)读取固定文件区间，只把整数常量注入模板，使用临时目录重新生成字节表。
   [Elf](src/Elf.antt) 与 [Loader](src/Loader.antt) 再检查 ELF64 架构、入口、段表、读写执行权限、16 KiB 对齐和动态重定位。
   表外取指失败。SHA-256 用于标识输入，核验约束限于所列的文件区域。
2. [Machine](src/Machine.antt) 和 [Sdk](src/Sdk.antt) 是手写的 A64 用户态指令子集。异常、未知指令和没有权限的访问均不能悄悄继续。
   模型正确性、读取器、AnTT 内核及原生自然数扩展 `nat` 在可信边界内。报告的 `trust.assumed` 为空，
   `trust.clean` 因启用原生计算而为 `false`。机器码层 961 项、MIR 层 93 项声明包括定义和定理，检查时禁用缓存。
   第二层还使用原生 `char` 和 `string` 扩展、上游 MIR 语法与类型声明适配。
3. 原版程序证明使用 Linux x86-64 语义。这里建立了特定函数、指令模板与目标字节之间的联系。
   仍缺从任意已验证 MIR 到机器码的语义保持定理，`rattle build` 仍要求 `--unproved`。
   没有证明 Android 加载器、内核实现、所有系统调用、并发内存模型或任意 ELF 的行为。

编码和 ABI 参考 [Arm A64 指令伪代码](https://www.scs.stanford.edu/~zyedidia/arm64/)、
[LDAXR](https://www.scs.stanford.edu/~zyedidia/arm64/ldaxr.html)、
[STLXR](https://www.scs.stanford.edu/~zyedidia/arm64/stlxr.html)、
[AAELF64](https://github.com/ARM-software/abi-aa/blob/main/aaelf64/aaelf64.rst)、
[Android 平台寄存器说明](https://developer.android.com/ndk/guides/abis)、
[Linux 系统调用约定](https://man7.org/linux/man-pages/man2/syscall.2.html)和
[通用系统调用号](https://github.com/torvalds/linux/blob/master/include/uapi/asm-generic/unistd.h)。
