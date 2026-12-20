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

## 两个可变程序的入口定理

两个模板都从 ELF 文件的槽位读取实际指令，同时从独立生成的 `verdict --mir` 文件读取函数。
[ByteRun](src/ByteRun.antt) 和 [SelectionRun](src/SelectionRun.antt) 的参数化执行以
[Script](src/Script.antt) 指定的进程状态和内核应答为前提。机器初始化时使用的文件和执行
`main` 时取指的文件相同。相应的栈空间充足。先前关于小栈的结论仍以调用前的状态为起点。

| 模板 | 可以变化的字段 | 验证的结果 |
| --- | --- | --- |
| [字节返回](refinement/src/Instance.antt) | 任意 `u8` 和 `0xc02c` 的一条 `MOVZ` | 从 `e_entry` 起 264 步进入 `exit_group`，`x0` 与 MIR 求值一致 |
| [取小再选择](refinement/src/SelectionInstance.antt) | `x,y` 各 0 至 65535，`k` 为 0 至 4095，两个出口各为任意 `u8` | 调用 `minimum(x,y)`，取小值等于 `k` 时走第一个出口，否则走第二个出口 |

第二个模板使用两个 `u64` 操作数，数值范围由调用方的两条 `MOVZ` 及一条无移位的 `CMP` 限定。
单独的 [minimum 函数证明](src/Minimum.antt) 仍适用于任意 `u64` 对。
[SelectionProof](refinement/src/SelectionProof.antt) 检查 MIR 发出的调用请求、被调函数的结果和调用方接下来的计算。
中间的 `x6` 与被调函数返回值一致，最后的 `x0` 与调用方结果一致。
两条分支的常量都会检查，即使某一条未被当前输入执行。

执行步数为 312 加上两项增量。`x < y` 时加 2，`min(x,y) == k` 时再加 2。
定理覆盖给定范围内的全部字段组合，检查器要求实际文件符合模板。它没有证明编译器对所有输入都生成这种布局。

## 宽立即数与逻辑掩码

[MoveWide](src/MoveWide.antt) 和 [MoveStep](src/MoveStep.antt) 对照编码器中的
[move_wide](../encode/src/data.rt) 核对寄存器号、半字编号和 16 位字段。
[MoveHalves](src/MoveHalves.antt) 证明逐个写入和省略四个半字的效果。
[MoveCost](src/MoveCost.antt) 比较以 `MOVZ` 和 `MOVN` 开头的两种策略，跟随
[wide_moves](../encode/src/imm.rt) 的平局规则，对全零和全一保留一条初始化指令。
[MoveResult.all_u64](src/MoveResult.antt) 从任意初态出发，在对应机器字可取指的前提下，
用 1 至 4 步得到任意 64 位常量，同时证明 PC、栈、内存、标志位和其他寄存器的结果。

[LogicalMask](src/LogicalMask.antt) 覆盖 2、4、8、16、32、64 位的重复单元、旋转别名和保留字段。
[OrImmediate](src/OrImmediate.antt) 检查具有源寄存器的逻辑立即数指令 `ORR Xd,Xn,#imm`，并给出 `Xn = XZR` 的装载结论。
[Materialize](src/Materialize.antt) 证明若找到了有效且能还原目标值的掩码，超过一条的宽立即数序列可替换为一条 `ORR`。
未证明搜索代码总能找到可编码的掩码，也未证明 Rattle 编译器本身等价于这些编码公式。

[ConstantSite](src/ConstantSite.antt) 从实际首条指令恢复候选掩码。
[常量检查工程](constants/src/Lib.antt) 逐个核对被占用的机器字和可执行范围，
证明目的寄存器、其余寄存器和 PC 的变化。检查以调用方给出的地址和值为准，无需假定掩码搜索成功。
此处是局部执行结论，未要求程序一定会运行到给出的地址。拒绝目的寄存器 `x18` 和 `31`。


## 如何复验

在仓库或复验包的 `rattle/` 中运行。需要 Python 3.9 及以上和本仓库版本的 `antt`。
`SDK` 指解包后包含 `bin` 和 `lib` 的目录。可通过 `ANTT` 和 `RATTLE_COMPILER` 显式指定命令。
使用旧 SDK 的编译结果会触发启动寄存器检查。

```sh
python3 tests/arm64_elf/machine.py --case all --sdk "$SDK" --report arm64.json
```

第四版复验包内提供三份固定程序、一个字节返回程序、两个取小再选择的程序、九组常量的程序、全运行时入口样例及各证明所需的 MIR 输入。
以下命令只读取程序文件。检查器使用解包后 SDK 中的 `bin/antt`。

```sh
export ANTT="$SDK/bin/antt"
python3 tests/arm64_elf/machine.py --case all --elf-dir elf \
    --mir-dir mir --crate-mir-dir mir --report loaded.json
python3 tests/arm64_elf/machine.py --case literal --elf elf/byte-255 \
    --literal-mir mir/byte-255/main.mir --negative --report byte.json
python3 tests/arm64_elf/machine.py --case selection --elf elf/select-42 \
    --selection-mir mir/select-42/main.mir --negative --report select.json
python3 tests/arm64_elf/machine.py --case constants --elf elf/constants --report constants.json
```

`--case literal` 先将审阅区间中除单个指令槽外的内容与模板逐字节比对，再把该槽的四字节和
完整 MIR 写入临时 `Candidate` 模块。AnTT 核对 MIR 函数声明、操作数、指令与退出值。
实例包含从 `e_entry` 开始的 264 步结论，以及从最后一条调用 `main` 的 `BL` 开始的栈空间分类。

`--case selection` 允许变动五个指令槽。检查器把两条操作数、比较常量、两个出口的机器字和
实际 MIR 文件一同交给 AnTT。`select-42` 包含 `65535,257,12,88,42`，312 步后请求退出，
状态码为 42。将命令中的两个 `select-42` 改为 `select-0` 可检查相等分支，314 步后请求退出，状态码为 0。

`--case all` 和 `--case contracts` 检查两层工程，使用相同的临时 ELF 指令表。
未指定 `--mir-dir` 或 `--crate-mir-dir` 时，相应表使用库中的记录并在终端说明。
只查一个 ELF 可以用 `--case minimum --elf elf/minimum`。单样例模式只替换一个指令表，
报告中的声明总数仍覆盖整个机器码工程。

`--negative` 要求指定模块对每处临时变异产生声明级 `TypeMismatch`。
`--case all` 有 29 个 ELF 反例。再提供两个 MIR 目录会增加 2 个 MIR 反例。
仅检查 MIR 变异可用 `--negative-mir`。单独指定 `literal` 时对立即数及启动调用位置分别变异。
`selection` 会修改未执行分支，再单独修改 MIR 比较值。两项检查均要求 `exact_words` 失败。
`arm64_binding` 记录本次读取的 ELF、SHA-256 和文件区间。`arm64_refinement.mir_binding`
记录外部 MIR 文件和取出的字节范围。各单独检查的记录使用 `arm64_literal`、`arm64_selection`、`arm64_constants`、`arm64_boot` 或 `arm64_startup`。
报告只在所有请求的步骤通过后生成。

仅在完整源码仓库中，按[构建说明](../../../../docs/ARM64_ELF.md)准备逻辑库后，可将两个带合约程序的源码检查、
`verdict --mir`、解释执行、机器码检查及原生执行连在一起。该命令会执行本地构建的程序。

```sh
export ANTT="$SDK/bin/antt"
RATTLE_ARM64_MACHINE=1 bash tests/arm64_elf/contract/check.sh "$SDK/bin/rattle"
RATTLE_ARM64_BYTE=255 bash tests/arm64_elf/contract/check.sh "$SDK/bin/rattle"
RATTLE_ARM64_SELECT=65535,257,12,88,42 bash tests/arm64_elf/contract/check.sh "$SDK/bin/rattle"
```

设置 `RATTLE_ARM64_BYTE` 会单独生成相应的 `main.rt` 和返回值合约，默认产物位于
`build/arm64-contract/byte-255/` 等独立子目录。`RATTLE_ARM64_SELECT` 依次指定两个操作数、
相等测试常量、相等和不相等的退出码。二者请分开使用。重新生成逐库 MIR 可使用下面的命令。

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

## 从运行时符号检查系统调用

第四版证明使用 0.19.2 SDK。`--case syscalls` 检查 [Rattle 运行时](../../runtime/src/arm64_linux.rt) 生成的入口。
`--case adapters` 检查 [兼容适配器](../../runtime/arm64_linux/compat.c) 的全部 53 个分派，其中 33 个入口继续检查到请求和条件返回。
二者都只读取目标 ELF。用 `--sdk "$SDK"` 替换 `--elf elf/syscalls` 时会先调用 SDK，
以 `--incremental` 链接原有合约样例。这个链接模式保留全部运行时入口，无需让程序实际发出每种系统调用。

```sh
export ANTT="$SDK/bin/antt"
python3 tests/arm64_elf/machine.py --case syscalls --elf elf/syscalls --report calls.json
python3 tests/arm64_elf/machine.py --case adapters --elf elf/syscalls --report adapters.json
```

普通链接会裁去未使用的入口。检查 Sculta-Rattle `e231cde` 这份实际 CLI 可按名称选取保留的两个入口。

```sh
python3 tests/arm64_elf/machine.py --case syscalls --elf "$APP" \
    --call write --call exit_group --report app-calls.json
```

[读取器](../../../../tests/arm64_elf/runtime_calls.py)从 [calls.rt](../../runtime/src/calls.rt)
读取名称、原模型号和参数宽度掩码，再从 [numbers.rt](../../runtime/src/arm64_linux/numbers.rt)
读取目标号或兼容分派标记。两表按哈希锁定。301 个名称中有别名，共用 212 个原模型号。
期望值独立于指令，地址和长度取自 ELF 符号表。检查拒绝缺失、重复、交叠或超出可执行节的函数。
AnTT 复核每个入口的所有机器字、对齐、长度和可执行段范围。符号解析和元数据提取仍需信任读取器，
未证明表中每个编号与所有版本的 Android 内核相符。

### 两种入口

| 入口 | 数量 | 指令位置 | 形式化结论 |
| --- | ---: | ---: | --- |
| [直接调用](syscalls/src/Direct.antt) | 248 | 1,972 | 六个参数、`x8` 中的目标号、`SVC #0`、约定返回后的三条指令与原始结果 |
| [兼容调用](syscalls/src/Dispatch.antt) | 53 | 1,194 | 保存现场、`x6` 中的原模型号、实际 `BL` 目标、适配器按约定返回时恢复现场 |

[Arguments.narrow](syscalls/src/Arguments.antt) 证明对任意掩码，按升序只处理 `x0` 至 `x5`。
第 `i` 位为 1 时，`MOV Wi,Wi` 清除该寄存器的高 32 位。高于六个参数的掩码位不产生额外机器指令。
直接调用不假设内核会返回。若返回到下一条指令且保持 SP 和 `x1` 至 `x30`，返回原值经 `x0` 转到 `x6`，
`x0` 恢复为处理过宽度的第一个参数，保留内核应答时的内存和条件码。定理允许错误返回。

兼容调用以小端、SIMD 可用、SP 对齐到 16 字节、有 192 字节可用栈帧为前提。
[Frame](syscalls/src/Frame.antt) 对固定的九条保存指令和十条返回指令解释通用寄存器及向量寄存器。
[Slices](syscalls/src/Slices.antt) 证明每一步的 PC 在同一映像中取得相应机器字。
[Stack](syscalls/src/Stack.antt) 与 [Spill](syscalls/src/Spill.antt) 检查 24 个八字节单元的权限及内容。
若适配器返回到链接地址，保持帧底 SP、`x18` 和 23 个有效栈单元，偏移 56 处的填充及帧外内存可以改变。
[Restore](syscalls/src/Restore.antt) 证明返回值到达 `x6`，恢复原 SP、返回地址、
`x29`、`x30`、缩窄后的 `x0`、`x1`、`x2`、`x4`、`x5` 和 `Q0` 至 `Q7`。不要求恢复 `x3`。

### 53 个入口与 37 个模型号

[Switch](adapters/src/Switch.antt) 执行从适配器开头到每个分支目标的 17 至 22 条指令。
每个模型号都核对目标地址、首个机器码字、最后一次比较的标志、参数寄存器和栈状态。
不同模型号有时共用一段代码，故 37 个模型号可以对应相同的分支地址。
[Labels](adapters/src/Labels.antt) 再将全部 53 个符号各自的参数宽度、跳转指令、模型号与这些路径连接。
首个指令字只核对取值，进入分支后的行为需单独证明。

### 18 个参数转换与直接返回的入口

[Link](adapters/src/Link.antt) 连接同一 ELF 内的入口和 `__a64_compat`。
[Motion](adapters/src/Motion.antt) 限定每步取指在实际函数体内，另支持两种用来移位标志的 `UBFIZ`。
[Routes](adapters/src/Routes.antt) 对任意参数寄存器检查调用号及六个参数，包含清零的未用参数。
[Bridge](adapters/src/Bridge.antt) 证明内核按约定应答后，适配器的三条收尾指令满足外层返回条件。

| 原调用 | 送给内核的 ARM64 调用号 |
| --- | --- |
| `pipe`、`eventfd`、`inotify_init`、`getpgrp` | 59、19、26、155 |
| `access`、`mkdir`、`rename`、`link`、`symlink`、`readlink` | 48、34、38、37、36、78 |
| `mknod`、`chmod` | 33、53 |
| `unlink`、`rmdir` | 35，第三个参数分别为 0 和 512 |
| `chown`、`lchown` | 54，第五个参数分别为 0 和 256 |
| `open`、`openat` | 56，前者补 `AT_FDCWD`，二者转换文件标志 |

[FileBits](adapters/src/FileBits.antt) 分别定义了对照 C 源码手写的掩码表达式、指令实现和算术规格。
三者相等。对任意 64 位字，第 14 至 15 位与第 16 至 17 位互换，其余位保留，转换两次得到原值。
[Motion](adapters/src/Motion.antt) 只解码这些路径所需的移位、插入和按位运算形式。

### 15 个带命令条件的 fcntl 入口

[Commands](adapters/src/Commands.antt) 直接读取 [上游命令表](../../../../logic/linux/signatures/src/Commands.antt)，
核对 15 个 `fcntl` 名称的参数位置和命令值，也核对 3 个 `epoll_ctl` 条目。后者仅验证到分派。
[FileCalls](adapters/src/FileCalls.antt) 以入口的第二个参数经缩窄后等于指定命令为前提，
检查 27 步后发出调用 25 及参数 `(fd, cmd, arg, 0, 0, 0)`，再将返回路径接回原帧。
[Fcntl](adapters/src/Fcntl.antt) 对任意 64 位内核返回值证明以下三种行为。

| 命令与条件 | 内核应答后适配器的指令数 | 交给调用者的 `x6` |
| --- | ---: | --- |
| 其余 14 个命令 | 6 | 内核返回值 |
| `F_GETFL`，符号位为 1 | 7 | 原错误码 |
| `F_GETFL`，符号位为 0 | 15 | 按上述规格转换的文件标志 |

上游表的 15 个入口不含 `F_SETFL`，未证明任意来源的命令值、命令 4 或调用者遵守命令约束。

### 适用条件

本版适配器长 3,192 字节。上述 33 个入口从进入适配器至发出请求共 25 至 32 步。证明采用加载偏移 `0x4000`，
在外层 192 字节之外另需 32 字节栈空间。若内核应答，PC 前进四字节，`x0`、内存和标志可变，
其余寄存器、SP 和帧中有效单元保持。其余 20 个兼容入口已验证分派和外层条件返回，分支内部的结构体读写等操作尚未证明。
没有执行或证明内核，也没有证明应用一定调用这些入口。

`--negative` 在整表检查中改变参数宽度、调用号、恢复来源、适配器分支及向量目标。
在适配器检查中，改 `pipe` 调用号应只使 `pipe` 失败，把共用的移位量 9 改成 8 应只使 `rmdir` 失败。
另分别改动 `open` 的插入源寄存器、`F_GETFL` 的返回寄存器和模型 72 的跳转目标，应各自拒绝对应定理。
报告保存在 `arm64_syscalls` 和 `arm64_adapters` 下。两类输入的整文件 SHA-256 应一致。
复验依赖同一编译器版本和元数据。寄存器对与位域指令参考
[STP SIMD](https://www.scs.stanford.edu/~zyedidia/arm64/stp_fpsimd.html)、
[LDP SIMD](https://www.scs.stanford.edu/~zyedidia/arm64/ldp_fpsimd.html)、
[LDP](https://www.scs.stanford.edu/~zyedidia/arm64/ldp_gen.html)、
[UBFIZ](https://www.scs.stanford.edu/~zyedidia/arm64/ubfiz_ubfm.html)、
[BFI](https://www.scs.stanford.edu/~zyedidia/arm64/bfi_bfm.html)、
[LSR](https://www.scs.stanford.edu/~zyedidia/arm64/lsr_ubfm.html)、
[AND](https://www.scs.stanford.edu/~zyedidia/arm64/and_log_imm.html) 和
[ORR](https://www.scs.stanford.edu/~zyedidia/arm64/orr_log_shift.html)。

## 复验其他应用从入口到 main 的路径

[启动路径工程](boot/src/Lib.antt) 以本版 Rattle 自包含 PIE 为输入。
它对 `Script` 的固定参数、栈和六次系统调用应答给出从 `e_entry` 到调用目标第一条指令前的单线程结论。
它要求默认的栈分配路径和函数序言。`APP` 是待查 ELF。使用 `--elf` 时，读取器只读取程序文件。

```sh
export ANTT="$SDK/bin/antt"
python3 tests/arm64_elf/machine.py --case boot --elf "$APP" --report boot.json
```

默认从 ELF 符号表读取唯一的 `main` 或 `::main` 函数，独立检查最后一条调用的目标。
若没有符号表，可用 `--main-offset` 给出已知的目标虚拟偏移。此时结论以给定地址为准。
符号名解析属于读取器的可信边界。[Prepare](boot/src/Prepare.antt) 复核段表、入口路径和循环的九个指令位置。
[Entries](boot/src/Entries.antt) 检查每条 RELA 记录的来源、类型、目标对齐、写入权限、初值及地址顺序。
目标需在文件支持的可写范围内，原始槽为零且按地址严格递增、互不重叠。加数需在映像地址范围内。
提取的未初始化内存按零处理，未参与启动的其他应用数据没有被解释。

[循环证明](src/RelaLoop.antt) 一次归纳覆盖所有记录，保证每个目标单元得到加载偏移与加数之和的低 64 位，
并保留其他单元。到达调用目标需要 `240 + 9n` 步，`n` 为实际重定位数。还检查 `x18`、`x27`、SP 和返回地址。
它没有证明传入其他命令行参数的行为、符号对应的业务逻辑、程序退出或内核实现。

在 0.19.2 SDK 构建的 Sculta-Rattle `e231cde` 上，`0xa32a0` 到 `sculta::main` 的
`0xa0fb0` 共 7,755 步，含 835 条重定位。改变 `0xa3378` 的 `BL` 和 `0x8e38` 的最后一条记录的
`r_info` 会分别使 `main_call` 与 `records` 失败。
以下命令检查同一份 CLI 启动辅助函数里的两次装载，偏移只适用于这份文件。

```sh
python3 tests/arm64_elf/machine.py --case constants --elf "$APP" \
    --load 0xa33b4,8,0xfffffeffffffffff --load 0xa33b8,14,0xffffff0000000000
```

`--load` 的三项依次为相对映像的虚拟地址、寄存器编号和期望的无符号常量。可重复使用该选项。
省略 `--load` 时采用 [九组示例](../../../../tests/arm64_elf/constants/src/main.rt) 的已知位置。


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
   `trust.clean` 因启用原生计算而为 `false`。机器码层 1,145 项、MIR 层 123 项声明包括定义和定理，检查时禁用缓存。
   MIR 层和适配器层还使用原生 `char` 和 `string` 扩展，分别读取上游 MIR 语法及类型声明适配和 Linux 命令表。
   独立的系统调用层有 102 项声明，适配器层有 293 项声明。
3. 原版程序证明使用 Linux x86-64 语义。这里建立了特定函数、指令模板与目标字节之间的联系。
   仍缺从任意已验证 MIR 到机器码的语义保持定理，`rattle build` 仍要求 `--unproved`。
   没有证明 Android 加载器、内核实现、所有系统调用、并发内存模型或任意 ELF 的行为。

编码和 ABI 参考 [Arm A64 指令伪代码](https://www.scs.stanford.edu/~zyedidia/arm64/)、
[MOVN](https://www.scs.stanford.edu/~zyedidia/arm64/movn.html)、
[MOVK](https://www.scs.stanford.edu/~zyedidia/arm64/movk.html)、
[ORR](https://www.scs.stanford.edu/~zyedidia/arm64/orr_log_imm.html)、
[LDAXR](https://www.scs.stanford.edu/~zyedidia/arm64/ldaxr.html)、
[STLXR](https://www.scs.stanford.edu/~zyedidia/arm64/stlxr.html)、
[AAELF64](https://github.com/ARM-software/abi-aa/blob/main/aaelf64/aaelf64.rst)、
[Android 平台寄存器说明](https://developer.android.com/ndk/guides/abis)、
[Linux 系统调用约定](https://man7.org/linux/man-pages/man2/syscall.2.html)和
[通用系统调用号](https://github.com/torvalds/linux/blob/master/include/uapi/asm-generic/unistd.h)。
