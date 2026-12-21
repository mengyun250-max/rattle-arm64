# ARM64 ELF 的机器码证明

[A64](antt-project.json) 是 Rattle ARM64 移植的独立 AnTT 工程。它把链接后的真实字节解释为 A64 指令，检查程序从何处取指、如何改变寄存器和内存，以及最终交给内核的参数。这里有两种结论，具体进程路径和带前提的全称定理。两者的输入范围不同。

## 从验证后的 MIR 直接构建

在 `rattle/` 下运行 `RATTLE_ARM64_MACHINE=1 bash tests/arm64_elf/contract/check.sh /path/to/rattle`。
需使用从本分支构建的完整驱动和匹配的 AnTT。脚本验证源码合约、类型、整程序 MIR 及 ELF，
再分别运行原版解释器和 ARM64 程序。单源码写法也支持 `build --crate-name arm64_contract`，
配合 `--antt Lib.antt=tests/arm64_elf/contract/proofs/Lib.antt`、验证库参数、
`--output "$out" arm64_contract=tests/arm64_elf/contract/src/main.rt`。

- [原生驱动](../../../cli/rattle/src/arm64.rt) 在原版 `check_program` 成功后取出同一份
  `verdict.crates()`。它交给基线后端、A64 汇编器和 ELF 链接器生成候选字节，同时将原始
  ID、类型深度、函数和声明的序列化字节写成 AnTT 数字。`--unproved-module`、未完成的程序、
  内联汇编、依赖额外公理的证明和机器证明失败都不能走这条输出路径。
- [Packed](replay/src/Packed.antt) 检查各项的结构和输入耗尽，用上游 MIR 语法和 `function_of`
  恢复程序，调用 `RattleGuarantees.Crates.link` 拼装原有各编译单元。
  [Sound](replay/src/Sound.antt) 复用上游 `RattleMachineTests.Run.by_running`，构造原版
  `RattleMachine.Machine.MayEnd` 的证明。涵盖本次调度实际走过的函数调用、返回、分支和内存步骤。
  [Progress](replay/src/Progress.antt) 对任意 MIR 程序给出局部模拟的组合定理。
  它要求初始状态相关，每条实际机器指令可由若干个原版 `Steps` 匹配，并且到达 SVC 时
  满足退出约束且 MIR 已停止。当前的[无事件实例](replay/src/Silent.antt) 在退出前允许
  MIR 停留在初始状态，在退出时取出已验证的完整调度。这给出可观察行为的保证，未要求
  两边每个中间局部变量都相等。[Every](replay/src/Every.antt) 覆盖任意长度的执行前缀。
  `Sound.at_exit` 对启动后所有能到达系统调用的指令计数给出实际返回值对应的 `MayEnd`。
  [A64Execution](execution/src/Closed.antt) 另有不依赖调度搜索的纯函数证明。
- [Exit](validation/src/Exit.antt) 检查装载布局、相对重定位和六次启动请求，从实际机器状态取出
  `exit_group` 的参数。要求 x18、栈顶、栈界限和退出状态满足约束。验证时没有传入预期退出码。
  [Reserved](validation/src/Reserved.antt) 逐步证明已执行指令的显式操作数均避开 x18 和 W18，
  并对每个执行前缀证明该寄存器不变。[Android](validation/src/Android.antt) 覆盖从进程入口到
  六次系统调用以及最后一次回复到退出之间的所有取指，内核回复沿用 `Started` 的假设。
  例如把 `drain` 在真分支执行的 NOP 改为 `MOV X18, X18`，退出码相同，但 `platform` 必须失败。
  [Finish](validation/src/Finish.antt) 证明搜索命中的结果可以按确切步数重新执行。
- `RATTLE_ARM64_EMIT_CERTIFICATE=1` 可保留 `输出文件.certificate.antt`，含有程序内容。
  单独的核对命令在下面。它只从本仓库固定模板和两个二进制文件构造证明，逐字节比对证书，
  使用 `--no-cache` 复验完整依赖。`--negative` 对常量 7 的样例另检查只把返回指令改成 8 后
  `meaning` 失效。证书只能与原始 MIR 和 ELF 一起使用。

```sh
python3 tests/arm64_elf/machine.py --case checked --elf "$out/contract-exe" \
    --checked-mir "$out/main.mir" --certificate "$out/contract-exe.certificate.antt" \
    --negative --report "$out/replay.json"
```

**范围**　`Preserved` 对通过检查的输入成立。它给出固定 `/app`、装载基址、初始寄存器、
8 MiB 栈和六次成功的内核回复下的一次返回行为，MIR 端没有外部事件。
默认回放模式的搜索上限为启动后 16384 条指令，MIR 调度器使用上游的 2000 步预算及其循环展开限制。
未知指令、未建模的内存访问、搜索耗尽或缺少证明会拒绝构建。证书包含整个可执行段和直到文件支持的 RW 段末尾的全部字节，以小端 32 位字为单位读取。
核验信任原版 AnTT 内核和原生字面量扩展、固定的证书模板、驱动对输入和文件字节的提取、
手写的 A64 语义与装载模型。跨所有输入、操作系统行为、并发和无限执行的通用编译器定理仍待完成。
改动证明库后从 `rattle/` 重新运行
`bash bootstrap/arm64-proof-hashes.sh > compiler/cli/rattle/src/arm64/hashes.rt` 后再构建编译器。

## ELF 页权限与重定位

在 `rattle/` 下可直接检查使用本移植固定布局的 ARM64 ELF。无需符号表和 MIR。
下面的例子检查自举编译器。SDK 中链接了宿主 C 库的完整驱动采用另一种装载布局。

```sh
python3 tests/arm64_elf/machine.py --case layout --elf "$sdk/bin/rattle-bootstrap" \
    --negative --report "$out/layout.json"
```

- [Segments](launch/src/Segments.antt) 从 `A64Check.Exit.valid` 推出七项程序头的分类、
  三个 `PT_LOAD` 段的字节区间和权限、入口四个字节的位置，以及不可执行的栈请求。
  对每个 16 KiB 对齐、地址加法不回绕的装载基址，[Pages](launch/src/Pages.antt) 证明
  只读段与代码段、代码段与可写段（含 BSS）在 4 KiB 和 16 KiB 页面上分别隔开。
- [Relocations](launch/src/Relocations.antt) 对表长归纳。每条记录的 24 个字节在只读段中，
  类型及符号字段为 1027，每次写入的 8 个字节都在可写段的文件范围内，起始地址按 8 字节对齐。
  [Permissions](launch/src/Permissions.antt) 对脚本固定的实际映射证明，
  非错误步骤取得完整的指令字，任意阶段允许写入的单元与这条指令不共页。
- [Layout.preserved](launch/src/Layout.antt) 可将这项结论应用于任何原有 `Preserved` 证书。
  新的 `process` 和 `chain` 证书也直接包含 `pages`。
  独立模式中，[检查器](../../../../tests/arm64_elf/layout_proof.py) 只编码第一个 16 KiB
  以及 RELA 目标、类型和符号字段。[Metadata](launch/src/Metadata.antt) 要求对任意后续字节、
  任意重定位加数成立。报告同时记录原 ELF 和生成命题的 SHA-256。

`layout` 只证明映射、取指权限和写入目的地，不检查代码行为、指针内容或 MIR。
页大小和装载基址的全称结论针对段的布局，执行证明仍采用脚本给出的地址。
`--negative` 分别改动段权限、栈权限、入口、区间和程序头。存在重定位时还检查指向代码、
类型错误、越界和未对齐的记录。测试从不执行改动的文件。

## Android 平台寄存器的任意初值

[PlatformRun.all](launch/src/PlatformRun.antt) 把任一通过核验的
`A64Replay.Sound.Preserved` 提升到 `Independent`。原来的 `Preserved` 在固定的 `x18 = 0x12345678` 上计算。
新定理先给出同一个退出字节、执行长度和参考终态，再对任意初始 `x18` 给出完整的进程行为。
两种构造的证书均适用，不需重新生成 ELF。其他启动条件仍按原模型固定。

- [RetagStep](launch/src/RetagStep.antt) 逐项证明，执行一条避开 `x18` 和 `w18` 的指令，
  与把状态中的 `x18` 改成任意值，这两个操作可交换。例外、访存、标志位与分支都在结果内。
  [Boundary](launch/src/Boundary.antt) 给出反例，读 `X18` 和读 `W18` 均不写平台寄存器，
  却足以让结果随初值变化，且后者截断高 32 位。
- [RetagTrace](launch/src/RetagTrace.antt) 对每个已审计前缀作归纳，证明所有搜索预算下的结果
  只有 `x18` 可能不同。[RetagBoot](launch/src/RetagBoot.antt) 把这条性质穿过六次内核回复。
  到达 `exit_group` 时，寄存器仍为来值，退出字节对应原版 MIR 的无事件 `MayEnd`。

在 `rattle/` 下独立复验该通用推论。它以原证书为前提，核验具体程序仍需同时检查
`--case checked` 或 `--case process`。

```sh
python3 tests/arm64_elf/machine.py --case launch --negative --report "$out/launch.json"
```

## 从 MIR 函数到返回指令

[A64Semantics.Function.function](semantics/src/Function.antt) 把原版
`RattleDenotation.Denotation.run_function` 与 `A64.Machine.run` 关联起来。
定理量化源函数、上下文、栈帧、初始状态、形参、寄存器、内存映射与任意长度的操作列表。
在合法布局上，给定输入必须能从寄存器读出，所有读取都要有定义，严格算术满足范围要求。
结论给出实际的步数、机器终态、返回的数值和同一结果的 MIR 表达式。
退出时 SP、FP、LR、x18 与 x27 保持，PC 到达原返回地址。
[Entry](semantics/src/Entry.antt) 处理栈检查成功路径和至多 6 个寄存器参数。
[Simulation](semantics/src/Simulation.antt) 按列表归纳，支持源、目标共用栈槽和反复使用同一寄存器。
[Instruction](semantics/src/Instruction.antt) 的这组操作是 u32/u64 与可编码立即数的加减，
允许严格和环绕模式以及更新或保留标志位，最后返回一个有效的局部变量。
证明需要给出实际指令布局、可用栈空间及有效源类型，不能从任意源程序直接推断这些条件。

[LaneStep](lowering/src/LaneStep.antt) 和 [Lanes](lowering/src/Lanes.antt)
证明对齐的 1、2、4、8 字节访问的写回、读取、其他字节保持与有符号扩展。
`A64.Machine` 在同一 64 位存储字内合并窄写入，拒绝未建模的未对齐访问。
这些单步性质可独立使用，`Function.function` 目前用整字栈槽。

在 `rattle/` 运行以下命令。使用完整 SDK 的默认逻辑库，或在 `opts` 中补充 `--logic`、`--logic-hashes` 和 `--checked-logic`。

```sh
python3 tests/arm64_elf/machine.py --case semantics --negative
out=$(mktemp -d)
opts=(--target aarch64-android --threads 1)
fixture=tests/arm64_elf/increment
rattle build --crate-name arm64_plus "${opts[@]}" --output "$out/inc" \
    --antt "Lib.antt=$fixture/proofs/Lib.antt" "arm64_plus=$fixture/main.rt"
rattle verdict --mir --crate-name arm64_plus "${opts[@]}" --output "$out/inc.mir" "$out/inc.typed"
python3 tests/arm64_elf/machine.py --case increment --elf "$out/inc" \
    --checked-mir "$out/inc.mir" --negative --report "$out/inputs.json"
```

第二个测试从原版 MIR 与 ELF 的 `arm64_plus::plus` 符号分别读出字节，
用 [Instance](../../../../tests/arm64_elf/increment/Instance.antt.in) 检查各项前提。
在给定的栈与装载位置，对任意上下文、任意 `x < 1000` 证明函数返回 `x + 2`。
还分别篡改指令选择、MIR 常数和 ELF 立即数，要求在对应定理处拒绝。
整程序构建仍使用上节的机器证书，不会用这一个函数的实例证明代替其他程序的检查。

## 条件、汇合与按地址访问

[Composition](semantics/src/Composition.antt) 定义 `Realizes`。对任意后续 MIR，
前缀必须给出相同的原版 `run_body`，还要给出从实际 PC 到后继标签的机器执行、
活跃栈槽对应、帧头及平台寄存器保持。它支持顺序组合、空语句和无条件跳转。
[Conditional](semantics/src/Conditional.antt) 组合任意已证明的分支，
包括嵌套分支。每个输入只执行条件选中的子树。没有要求两臂消耗相同的步数。
[Whole](semantics/src/Whole.antt) 把它接到参数接收、栈检查和返回，推导实际执行步数。

- [Routing](lowering/src/Routing.antt) 覆盖有符号跳转范围内的近跳、前向预留槽和远跳。
  远跳先取反条件，第二条 B 从自身位置计算偏移。额外检查 BL、BR、BLR、RET、
  CBZ、CBNZ、TBZ 和 TBNZ 的编码、目标和链接寄存器。
- [Order](semantics/src/Order.antt) 与 [Choice](semantics/src/Choice.antt) 处理
  零扩展的 u32、u64 的六种比较与选择。加载右操作数时 x17 也可作大偏移寻址临时寄存器。
  通过 CMP、CSET、低字节插入、零扩展形成布尔值，保存并读回后执行双臂选择。
- [NarrowRoundTrip](lowering/src/NarrowRoundTrip.antt) 从实际取指开始，证明
  用缩放、非缩放或寄存器偏移存储，再用任一种方式从同一有效地址加载的结果，
  支持零扩展和合法的有符号扩展。数据按自然宽度对齐，底层地址映射以 8 字节为一格。
  [NarrowAccess](lowering/src/NarrowAccess.antt) 也证明无权限时该步进入 Fault。

以下实例读取 `arm64_min::minimum` 的实际文件映射与原版 MIR。初始 SP 固定为 0x40000，
函数地址为 0xc000，栈下限为 0x30000。所有 u64 输入对、初始内存、标志与其他寄存器均为变量。
负例分别将 B.EQ 改为 B.NE 和将 MIR 的小于改为小于等于。
这是函数级证明，整程序启动与运行仍由 `--case checked` 单独检查。

```sh
fixture=tests/arm64_elf/minimum
rattle build --crate-name arm64_min "${opts[@]}" --output "$out/min" \
    --antt "Lib.antt=$fixture/proofs/Lib.antt" "arm64_min=$fixture/src/main.rt"
rattle verdict --mir --crate-name arm64_min "${opts[@]}" --output "$out/min.mir" "$out/min.typed"
python3 tests/arm64_elf/machine.py --case branches --elf "$out/min" \
    --checked-mir "$out/min.mir" --negative --report "$out/branches.json"
```

### 寄存器运算与两臂合流

[RegisterMath](semantics/src/RegisterMath.antt) 证明从任意两处有效栈槽取数、执行
`ADD`、`ADDS`、`SUB` 或 `SUBS` 寄存器形式并写回的语义。u64 输入支持回绕，
严格运算需满足对应的范围。[Distance](semantics/src/Distance.antt) 使用比较结果推导
减法的范围，同时覆盖 `x < y` 和 `x ≥ y` 两条路径，对所有 u64 输入对得到绝对差。
负例单独将 SUBS 改为 ADDS，或将 MIR 真分支的左操作数改为错误的局部变量。

```sh
fixture=tests/arm64_elf/gap
rattle build --crate-name arm64_gap "${opts[@]}" --output "$out/gap" \
    --antt "Lib.antt=$fixture/proofs/Lib.antt" "arm64_gap=$fixture/src/main.rt"
rattle verdict --mir --crate-name arm64_gap "${opts[@]}" --output "$out/gap.mir" "$out/gap.typed"
python3 tests/arm64_elf/machine.py --case distance --elf "$out/gap" \
    --checked-mir "$out/gap.mir" --negative --report "$out/distance.json"
```

## 从函数字节自动选择指令

[SelectBody](semantics/src/SelectBody.antt) 直接递归读取原版 MIR 的 `Statement` 和 `Body`。
每个成功选择携带还原原语句的等式。操作包含 u64 常量赋值、局部复制、严格或回绕加减、比较、任意长度序列、
嵌套条件和最后的按局部变量返回。加减的右操作数可以是另一个寄存器或可编码的非负立即数。
[PlanSound](semantics/src/PlanSound.antt) 组合选择结果。[Selector](semantics/src/Selector.antt)
从函数类型推导每个栈槽和栈帧总大小，检查两侧分支、落栈、调用约定和实际返回序列。
[Direct](semantics/src/Direct.antt) 证明直接布局中两处不同有效局部变量的字节不会相互覆盖，
检查地址的读写权限。依赖动态表和间接存储的类型要用其他证明。

[LoadConstant](semantics/src/LoadConstant.antt) 将 MIR 的 u64 常量赋值关联到 X6 和目标栈槽。
[MaskSearch](semantics/src/MaskSearch.antt) 从常量推导重复周期、置位数和旋转量，
再用 [LogicalMask](src/LogicalMask.antt) 解码核对候选字段。若不能还原给定值，使用宽立即数序列。
[Materialize](src/Materialize.antt) 证明 MOVZ、MOVN、MOVK 组合或 ORR 都产生目标值。
检查器同时要求指令字与构造结果完全一致，不依赖搜索算法的完备性。
[tag](../../../../tests/arm64_elf/tag/src/main.rt) 的四个分支分别覆盖零、全一、周期掩码和四个半字。
下方 `selector/check.sh` 会编译这个例子并分别篡改四种立即数字段。

在完成源码合约和 `verdict --mir` 后，可对其他函数使用同一个入口。
`--symbol` 为 ELF 中定义的函数全名。存在多个非 main 函数时另给 `--function-id` 选择对应的 MIR 项。
只有这两项的字节进入证明。名称与编号的选择由调用者负责，不证明该函数从入口可达。
`--case checked` 另行验证整程序的实际调用路径。

```sh
fixture=tests/arm64_elf/selector
rattle build --crate-name arm64_clamp "${opts[@]}" --output "$out/clamp" \
    --antt "Lib.antt=$fixture/proofs/Lib.antt" "arm64_clamp=$fixture/src/main.rt"
rattle verdict --mir --crate-name arm64_clamp "${opts[@]}" --output "$out/clamp.mir" "$out/clamp.typed"
python3 tests/arm64_elf/machine.py --case selector --symbol arm64_clamp::clamp \
    --elf "$out/clamp" --checked-mir "$out/clamp.mir" --negative --report "$out/clamp.json"
```

[Correct](semantics/src/Correct.antt) 已消除单独提供 `live` 的要求。
对任何由选择器接受、参数和栈满足调用约定的函数，`dichotomy` 证明原版 MIR 进入故障，
或 ARM64 经过有限步返回与 MIR 相同的 u64 值。`preserves_result` 直接以
`run_function ctx fn args ≡ pure v` 为前提，推出寄存器中的位模式和还原的 v。
[PlanCase](semantics/src/PlanCase.antt) 逐层检查选中的路径，未初始化读取、类型不符、
严格溢出和下溢由原版故障树排除。这不保证传入非法参数时机器也会中止。
`minimum` 与 `gap` 另对任意两个 u64 参数证明具体返回值。

### 无循环函数的自动全输入证明

`--case total` 对选中的无循环函数额外执行静态检查。
[Defined](semantics/src/Defined.antt) 从参数建立已初始化的 u64 栈槽集合，
跟踪每次赋值和布尔槽，在分支汇合点仅保留两侧都能证明的信息。
[GuardFact](semantics/src/GuardFact.antt) 解释六种无符号比较的真假分支，
[GuardMath](semantics/src/GuardMath.antt) 用这些事实检查紧随其后的严格加减。
例如，在 `x < y` 的真分支中 `y - x` 一定安全，假分支中 `x - y` 一定安全。
任何写入都会清除之前的大小关系。比较还可给出立即数上下界。

[StaticPlan.sound](semantics/src/StaticPlan.antt) 从两侧分支的静态检查推出实际路径满足
`Ready`。[StaticTotal.total](semantics/src/StaticTotal.antt) 因而只需栈和参数符合调用约定，
即可推出原版函数正常返回且机器经过有限步返回同一个 u64。
[all_words](../../../../tests/arm64_elf/selector/TotalWords.antt.in) 用至多六个 u64 构造参数向量，
在 SP 为 `0x40000`、X27 为 `0x30000` 的入口证明栈空间足够，
再用整份链接程序证明以该函数为入口的 `MayEnd`。此实例要求无泛型、可按空内存初始化，
调用参数个数与函数签名一致。拒绝仅表示当前规则不能建立这个全称结论。

```sh
bash tests/arm64_elf/selector/check.sh "$out/selector-test"
elf="$out/selector-test/gap"
python3 tests/arm64_elf/machine.py --case total --symbol arm64_gap::gap \
    --elf "$elf" --checked-mir "$elf.mir" --negative
```

脚本为 `minimum`、`clamp`、`gap`、`tag` 和 [shift](../../../../tests/arm64_elf/shift/src/main.rt)
核对全输入定理，另验证 `plus` 能通过条件式检查器，但在缺少 `x < 1000` 的情况下
不能通过 `total`。后者必须在 `initialized` 处被 AnTT 拒绝。
[StaticTests](semantics/src/StaticTests.antt) 还检查失效比较、单侧初始化和交换分支等反例。

## 自动检查嵌套循环

`--case control` 从原版 MIR 函数字节和 ELF 符号直接检查基线后端生成的整数函数。
它沿用 `selector` 的算术和栈帧检查，另支持无 `else` 的条件和嵌套 `while`。
[SelectControl](semantics/src/SelectControl.antt) 区分分支末尾、函数返回和循环守卫，
成功时证明重建的语句等于原函数体。循环采用外层 `block` 包住 `loop`、
守卫为假时 `exit 1` 的形态。守卫前的计算和循环体都能包含已支持的控制流。
[Control](semantics/src/Control.antt) 从入口逐段推导地址，检查两个分支、出口和回跳。
整个检查与参数无关。函数体最后必须是从局部变量返回 u64。

[ControlCorrect.preserves_result](semantics/src/ControlCorrect.antt) 对每组满足
`Stack` 和 `Arguments` 的输入，以及任意自然数 k 和值 v，
从 `run_function ctx fn args ≡ later k (pure v)` 推出 `ReturnsAfter k`。
后者给出有限的机器执行、返回值和寄存器恢复。k 对应原版语义的内部步骤，
机器指令数由证明给出。[ObserveLoop](semantics/src/ObserveLoop.antt) 对观察深度归纳，
每次重启消耗一个内部步骤。[Delay](semantics/src/Delay.antt) 证明故障和超出观察深度的
执行都不能见证这次正常返回。这个通用结论不承诺任意循环都终止，也不描述故障后的机器行为。
符号与 MIR 编号仍由调用者配对，进程入口另用 `--case checked` 核对。

使用完整 SDK，在 `rattle/` 下运行下列命令。输出目录应为尚未创建的路径。
[debit](../../../../tests/arm64_elf/control/src/main.rt) 用双层循环和单臂条件实现饱和扣减。
脚本验证源码合约、解释执行、真实函数字节和整程序证书，在 ARM64 Linux 上也执行刚编译的程序。
测试会分别篡改两条回跳，并要求 AnTT 在 `place` 拒绝每一次错误。

```sh
bash tests/arm64_elf/control/check.sh "$out/debit-test"
python3 tests/arm64_elf/machine.py --case control --symbol arm64_debit::debit \
    --function-id 2752669733290446812 --elf "$out/debit-test/debit" \
    --checked-mir "$out/debit-test/debit.mir" --negative
```

### 递减循环的自动全输入证明

`--case counted` 同时检查机器码和源函数的终止性。它适用于形如
`while n != 0 { ...; n -= 1; }` 的 u64 循环。循环体可包含条件和同类嵌套循环。
[SelectCounted](semantics/src/SelectCounted.antt) 从 `control` 的选择结果中识别比较、
分支及末尾严格减一的源和目标，证明重建后的语句仍是原 MIR。
[CountedCheck](semantics/src/CountedCheck.antt) 检查其余语句的读取、严格算术、
守卫槽类型和写入位置，禁止在末尾减一前改写该计数器，包括经由内层循环的写入。
[TagOrder](semantics/src/TagOrder.antt) 证明每次重启都能恢复入口所需的初始化条件。

[CountedLoop](semantics/src/CountedLoop.antt) 对当前计数器归纳，允许每轮耗费不同的内部步骤。
[CountedTotal](semantics/src/CountedTotal.antt) 把得到的有限正常执行交给 `control` 的机器定理。
[all_words](../../../../tests/arm64_elf/control/TotalWords.antt.in) 使用和 `total` 相同的参数与栈约定，
对每组输入给出内部步数、u64 结果、原版 `MayEnd` 及机器返回的证据。检查不读样例的归纳证明，
也不要求提供循环次数或结果公式。无法识别的循环仍可单独尝试 `--case control`。

```sh
elf="$out/debit-test/debit"
python3 tests/arm64_elf/machine.py --case counted --symbol arm64_debit::debit \
    --function-id 2752669733290446812 --elf "$elf" --checked-mir "$elf.mir" --negative
```

[CountedTests](semantics/src/CountedTests.antt) 检查守卫不匹配、递减不同的变量、
自增、减零、额外写入和内外层重用同一个计数器等负例。

### 双层循环的全输入结论

`--case debit` 在同一份文件上另验一个无须假设源函数正常返回的定理。
[SourceRank](semantics/src/SourceRank.antt) 允许一次迭代本身包含有内部步骤的计算。
[Debit](../../../../tests/arm64_elf/control/Debit.antt) 分别对剩余扣款单位和剩余轮数归纳，
证明初始余额 x、轮数 y 和每轮扣款 z 任取 u64 时，原版函数恰好在
`y × (z + 1)` 次重启后返回 `max(x − y × z, 0)`。这里的乘法在自然数上计算。
[Total](../../../../tests/arm64_elf/control/Total.antt.in) 中的 `matches` 核对完整 MIR，
`computed` 将这一等式交给通用检查器，`unconditionally` 为每组参数构造满足栈及寄存器约定的入口，
推出 ARM64 在有限步内返回相同值。该结论没有机器执行步数上限。

用上面脚本生成的文件可以单独复查。负例将余额更新的 `SUBS #1` 改为 `SUBS #0`，
并独立篡改 MIR 中对应的常数。后者必须同时破坏 `place` 和 `matches`。
整程序的进程定理只针对 `main` 调用 `charged(11, 2, 3)` 并验证扣款为 6 的具体执行。

```sh
python3 tests/arm64_elf/machine.py --case debit --elf "$out/debit-test/debit" \
    --checked-mir "$out/debit-test/debit.mir" --negative
```

## 直接调用与原版机器

`--case invoke` 读取选定函数、指向它的外部 `BL` 以及完整的链接 MIR。
如果多个调用点指向同一个函数，可用 `--call-site` 指定指令的 ELF 虚拟地址。
`--function-id` 用来消除 MIR 函数编号歧义。

```sh
python3 tests/arm64_elf/machine.py --case invoke --symbol arm64_debit::debit \
    --function-id 2752669733290446812 --elf "$out/debit-test/debit" \
    --checked-mir "$out/debit-test/debit.mir" --negative
```

* [Invoke](semantics/src/Invoke.antt) 检查实际指令字、对齐、距离和跳转地址。
  返回时 PC 及 X30 指向 `BL` 后的指令，X6 携带结果，SP、X18、X27 和 X29 恢复。
  [Whole.CallerMemory](semantics/src/Whole.antt) 证明原始 SP 及以上每个地址的内存保持不变。
  `intact` 据此恢复调用者的栈槽关系和保存在栈里的原始 FP、LR。
* [CallStep](semantics/src/CallStep.antt) 对每次重启构造原版线程的一次选择。
  借助 [Complete](execution/src/Complete.antt) 和 [Enter](execution/src/Enter.antt)，
  调用可在任意调用栈和返回续体下完成。给定初始内存布局，还可推出
  `MayEnd`，使用被调用函数本身作为入口，外部事件轨迹为空。
* [Linked](../../../../tests/arm64_elf/control/Linked.antt.in) 用原版链接逻辑和
  实际类型深度检查全部 MIR 项、函数编号、参数实例化、结果类型及可用布局。
  [Invocation](../../../../tests/arm64_elf/control/Invocation.antt.in) 从 `BL` 前开始，假设满足调用约定、寄存器参数已就位且 MIR 正常返回。
  它不证明前序代码一定到达这里，也不要求进程 `main` 能传入所有参数。
  `--case debit` 额外验证 [all_calls](../../../../tests/arm64_elf/control/InvokeDebit.antt.in)，
  消除正常返回前提，证明任意三元组在已链接程序中的 `MayEnd` 和相同值的 ARM64 返回。
  负例把 `BL` 改为目标相同的 `B`，并单独用未链接的 MIR 编号替换函数编号。

### 从调用者入口到返回

`--case forward` 在同一个指令映射和链接程序中检查两个函数。从调用者的入口开始，
检查建帧、保存参数、按原顺序重载参数、直接调用、保存 X6、调用后的控制流及返回。
用 `--symbol` 与 `--function-id` 指定被调用函数，调用者的 ELF 范围由包含该
`BL` 的符号给出。可用 `--caller-id` 选定 MIR 调用者，有多个调用点时还需 `--call-site`。

```sh
elf="$out/debit-test/debit"
python3 tests/arm64_elf/machine.py --case forward --symbol arm64_debit::debit \
    --function-id 2752669733290446812 --caller-id 14080107602950755806 \
    --elf "$elf" --checked-mir "$elf.mir" --negative
python3 tests/arm64_elf/machine.py --case charged --elf "$elf" --checked-mir "$elf.mir" --negative
```

* [ForwardPlan](semantics/src/ForwardPlan.antt) 要求首条语句直接调用一个无泛型参数的函数，
  两者形参类型一致，实参是逐个按序复制的形参，调用结果存入一个 u64 槽。
  被调用函数和调用者的余下语句都使用 `control` 支持的子集。检查器同时核对调用目标的 MIR 编号和 ELF 地址。
* [ForwardSound.correct](semantics/src/ForwardSound.antt) 假设两层栈都有空间、入口参数满足约定、
  被调用函数及调用后的计算都在有限次内部步骤后正常返回。
  [ForwardSource](semantics/src/ForwardSource.antt) 用原版 MIR 的调用和回复组合线程执行，
  [FramePath](semantics/src/FramePath.antt) 将两层机器执行接起来，恢复调用者保存的返回地址。
  结论包含原版 `Completes`、机器运行、返回值一致和调用者上方栈内存保持。
  给定初始内存布局，[linked_caller](../../../../tests/arm64_elf/control/Forward.antt.in)
  得到以调用者为入口的原版 `MayEnd`。
* `--case charged` 包含 `debit` 的全部检查，并为这两个真实函数证明
  [all_charged](../../../../tests/arm64_elf/control/Charged.antt.in)。调用者读取跨调用保存的原余额，
  减去返回的余额。对任意 u64 三元组，使用 SP 为 `0x40000`、X27 为 `0x30000` 的入口，
  证明调用者在两台机器上都返回 `x − max(x − y × z, 0)`，无须假设两次计算正常结束。
  负例另行替换调用者编号、重复第二个参数、改坏重载和结果保存指令，并将最后的减法改为加法。

### 跨调用自动证明终止和严格算术安全

`--case forward-total` 在 `forward` 的两层调用约定下消除被调用函数和调用后代码的
正常返回前提。两段代码都可包含 `counted` 支持的循环。
[UpperBound](semantics/src/UpperBound.antt) 从结果槽向后分析哪些原参数能给出上界。
复制和严格减法保留上界，回绕减法会丢弃它。条件两侧必须指向同一来源。
[BoundLoop](semantics/src/BoundLoop.antt) 用循环归纳证明只要每轮结束时某个值都不增加，
循环结束时它就不会超过初值。
[ReplyInput](semantics/src/ReplyInput.antt) 把已证明的关系传给调用者，
[ForwardTotal](semantics/src/ForwardTotal.antt) 用这个关系证明调用后的计算安全。
即使分析得不到上界，不依赖它的后续计算仍可通过。

```sh
elf="$out/debit-test/debit"
python3 tests/arm64_elf/machine.py --case forward-total --symbol arm64_debit::debit \
    --function-id 2752669733290446812 --caller-id 14080107602950755806 \
    --elf "$elf" --checked-mir "$elf.mir" --negative
```

[all_words](../../../../tests/arm64_elf/control/ForwardTotal.antt.in) 对每组 u64 参数构造两层栈，
证明以调用者为入口的原版 `MayEnd` 与相同结果的 ARM64 有限执行。
这项检查不导入 `Debit` 或 `Charged` 的公式。
[同步反例](../../../../tests/arm64_elf/control/bad_balance.py) 在临时文件中同时把 MIR 和机器码
改成“每轮额度减剩余余额”。两边仍然一致，但对输入 `(10, 0, 1)` 会出现 `1 - 10`。
因此测试要求 `forward` 通过，`forward-total` 只能在 `initialized` 处失败。
[fee](../../../../tests/arm64_elf/fee/src/main.rt) 则测试上界来自第二个参数并跨越两个不同分支。

## 由终止证明构造进程级证书

开发分支增加了 `RATTLE_ARM64_PROOF=process`。使用本分支构建的完整驱动和同版证明库。
未设置时沿用 `replay`。显式选择的证明失败时拒绝输出，不会自动切换模式。
`process` 的[固定模板](../../../cli/rattle/src/arm64/process.rt) 以同一份 MIR 和候选 ELF 为输入，
证明 `(n : ℕ) × A64Replay.Sound.Preserved depth main_id crates file size n`。
这是回放所用的[同一命题](replay/src/Sound.antt)。函数终止证明给出存在的执行长度，
不需要按总指令数展开循环。0.20.0 的已发布驱动没有这个开关。

在 `rattle/` 下将 `RATTLE` 指向新的完整驱动。以下脚本还需要可用的 `antt`。
给脚本指定一个尚不存在的输出目录，以保留证书和复验报告。

```sh
out=$(mktemp -d)/process
RATTLE=/path/to/sdk/bin/rattle bash tests/arm64_elf/process/check.sh "$out"
python3 tests/arm64_elf/machine.py --case process --elf "$out/debit" \
    --checked-mir "$out/debit.mir" --certificate "$out/debit.certificate.antt" \
    --report "$out/process-negative.json" --negative
```

- [StackView](semantics/src/StackView.antt) 证明选用运行时栈后，对所有地址和指令，
  取指、读写权限和运行结果与原装载映射一致。[Screen](semantics/src/Screen.antt)
  在证明用的映射上把触及平台寄存器的指令替换为解码失败，证明任意成功退出路径
  在原始映射上逐条通过 `audit`，且 `find` 得到相同步数。映射的修改不写入 ELF。
- [MainPlan](semantics/src/MainPlan.antt) 从链接的 MIR 取函数编号和比较条件，
  用重定位表长度定位启动代码结束处，从实际的 `BL` 取目标。入口在 `main` 前 32 个指令字中
  定位调用，在返回后识别装载比较常量所用的零至四条指令。定位只提供候选，
  [Process](semantics/src/Process.antt) 仍需核对启动、取指、真实执行结果和两个后继。
  不依赖符号表、函数名、用户指定的地址或预期输出。
- [MainSource](semantics/src/MainSource.antt) 逐个核对寄存器中的 u64 常量实参。
  [Dispatch](semantics/src/Dispatch.antt) 支持直接调用一个叶函数，或经多层
  `forward-total` 形式的调用者转发。叶函数可用递减循环的全输入终止证明。
  对无循环的直接调用，[LiteralCall](semantics/src/LiteralCall.antt) 也可证明特定
  实参下的算术安全。例如 `plus(5)` 可以通过，`plus(u64::MAX)` 的严格加法溢出会被拒绝。
  该局部结论不改变 `--case total` 的全输入要求。
- [MainFrame](semantics/src/MainFrame.antt) 利用调用者内存不变性取回栈上的返回地址。
  [MainExit](semantics/src/MainExit.antt) 验证 `main` 以 u64 常量比较调用结果、
  从两个 u8 常量中选一个返回，以及随后退栈和执行退出系统调用的指令。
  [Construction](semantics/src/Construction.antt) 给出同一个退出值、对任意外部调用环境的
  原版 MIR 无事件 `MayEnd`、原机器的 `Exits`、`Protected` 与任意长度前缀的 `Every`。
  这是证书中的 `result`。同一份证书还要通过下面的 `uniform`。

### 多层直接调用与全输入证明

`RATTLE_ARM64_PROOF=chain` 要求完整的 `process` 证书，另加
[ChainFamily.All](semantics/src/ChainFamily.antt)。新增结论从 `main` 调用被测函数的真实
`BL` 出发。向该位置提供任意一组符合参数个数的 u64 后，原版 MIR 有一个无外部事件的
`MayEnd`，机器在有限步内返回同一个 u64。它保留调用者的栈内存、SP、FP、平台寄存器和栈限制，
并检查每条执行过的指令都没有使用 `x18`。进程级结论仍使用程序本身写下的实参。
例如 `plus(5)` 的具体调用可通过 `process`，严格加法无法覆盖所有 u64，因此 `chain` 拒绝它。

- [ChainPlan](semantics/src/ChainPlan.antt) 从链接后的函数表提取候选链。
  按 MIR 定义数限制搜索深度，耗尽时仍须通过不含调用的叶函数检查。遇到递归调用时检查失败。
  路径中的每个转发函数首先直接调用下一个函数，最多六个 u64 参数，次序不变。
  返回后的计算可含前述分支和递减循环。这个子集不含间接调用或同一层的第二个调用。
- [ChainProof.total](semantics/src/ChainProof.antt) 对调用链归纳，逐层检查 MIR 编号与类型、
  从实际指令得到的跳转目标、参数和返回值的栈槽以及恢复现场的指令。
  [ReplyBound.lift](semantics/src/ReplyBound.antt) 将局部槽上的上界换回原始参数编号。
  [购票样例](../../../../tests/arm64_elf/chain/src/main.rt) 的调用顺序为
  `main → spent → after_service → after_ticket`。最内层和服务费扣减都保留第二个参数给出的上界，
  最外层据此证明严格减法不会下溢。
- [ChainWords](semantics/src/ChainWords.antt) 设置实际调用点的 PC 和实参寄存器。
  运行时栈顶与页尾填充可任取。SP 与 `x27` 可取满足 [ChainSpace.Fits](semantics/src/ChainSpace.antt) 的任意值。
  其余寄存器、标志位和内存任取。[Screen.transfer](semantics/src/Screen.antt)
  把返回路径还原到未经筛选的机器映射。
- [ChainSpace.bytes](semantics/src/ChainSpace.antt) 对链上每层累加保存 FP 和 LR 的 16 字节及
  按 16 字节对齐的局部空间。定理 `frames` 证明实际调用点的栈满足要求，并给出检查器的精确边界。
  将栈限制设为调用时 SP 减去所需字节数仍能通过，再升高 1 字节就不能通过。
  这不表示所有拒绝的程序都会在实际运行中溢出。
  [ChainFamily.cutoff](semantics/src/ChainFamily.antt) 从实际调用点量出 `main` 已用的栈深。
  在保持该深度、`x27 = 0x3001d000` 和调用点 PC 的条件下，任意按 16 字节对齐且低于 2⁶³
  的栈顶都适用。通过整条链的帧检查，当且仅当可用栈大小达到 `main` 栈深与链上帧之和。
  启动代码能否到达该调用点由单独的证明检查。
- 复验使用 `antt nf --no-cache` 求出已验证的 `frame_bytes`。报告中 `stack_bytes` 仅计入
  从该 BL 开始的部分，`caller_bytes` 给出 `main` 的栈深，`frame_bytes` 给出合计。
  这些数值均不含运行时预留空间、保护区及初始进程栈。

| 程序 | 调用链 | `main` | 合计 |
|---|---:|---:|---:|
| 购票 | 384 | 112 | 496 |
| `charged`，包括 2⁶⁴ 次 MIR 重启的样例 | 288 | 112 | 400 |

用上面的集成测试生成文件后，在 `rattle/` 目录复验完整证书并测试反例。

```sh
python3 tests/arm64_elf/machine.py --case chain --elf "$out/chain" \
    --checked-mir "$out/chain.mir" --certificate "$out/chain.certificate.antt" \
    --report "$out/chain-negative.json" --negative
```

额外反例覆盖内层 `BL`、最深一层的栈分配和回指上层的跳转。
购票样例还配对修改 MIR 和机器码，分别制造自递归和错误的扣款来源。
两种修改都须同时破坏 `route`、`open_route` 与 `certified`。

### 任意初始寄存器和初始栈空闲单元

[Closed.sound](initial/src/Closed.antt) 在固定启动的 `Preserved` 之上构造
[Outcome.Uniform](initial/src/Outcome.antt)。它先确定同一个合法 MIR 退出字节，
再对每个 [Input](initial/src/Environment.antt) 证明 ARM64 进程会在有限步内
以该字节退出。每次都检查前六次请求的系统调用号、PC、SP、参数、信号处理信息和参数副本。
退出前所有可执行前缀都须符合 MIR，并保持 Android 的平台寄存器。

- 初始通用寄存器（包括 `x18` 和链接寄存器）、NZCV 标志位和初始栈空闲单元的取值任意。
  栈的可见区间为 `[sp - 0x4000, sp + 0x4000)` 中模型允许访问的 8 字节单元。固定的五个
  单元给出 `argc = 1`、首个参数指针、参数表结尾、空环境结尾和 `/app` 字符串。
- PC、栈指针、装载基址、映射与权限、文件数据、运行时栈和六次成功的内核回复保持原设定。
  仍限于无外部事件的 MIR 及上面的整数程序形状。这项结论不覆盖任意参数、内核行为或任意程序。
- [Common.value](semantics/src/Common.antt) 和 [Dispatch.uniform](semantics/src/Dispatch.antt)
  从链接程序取出一个返回值，再应用到所有实参相同且布局通过检查的调用现场。
  [Body.halt](initial/src/Body.antt) 对符号化的启动状态重新检查实际的调用前缀、寄存器实参、
  两个比较后继和 `exit_group`。证明不枚举寄存器值或循环迭代次数。

[集成测试](../../../../tests/arm64_elf/process/check.sh) 对小样例比较解释器和本机结果，
检查证书替换、证明库改动、模式拼写错误与成对修改的 MIR / ELF 算术边界。
大样例将参数设置为 `charged(11, 4294967296, 4294967295)`，使 `debit` 的 MIR 重启次数为
`4294967296 × (4294967295 + 1) = 2⁶⁴`。这里仅构造证书并复验，切勿执行该 ELF。
[反例](../../../../tests/arm64_elf/process_proof.py) 还包括未走到的分支字节、改变 MIR 结果
和用 `MOV XZR, X18` 代替 NOP。最后一项与 NOP 具有相同的正常状态效果，但读取了保留寄存器。
另三种突变保留固定启动的结果，却让启动请求依赖 `x19`、初始栈上的一个空闲单元或 Z 标志。
测试要求它们只在扩展检查中被拒绝。

### Linux 参数与装载后的 MIR

`process` 和 `chain` 的原生证书还包含 `linux_run`。它把固定的 `/app` 启动和上游
[linux_loader](../../../../logic/linux/inputs/src/Inputs.antt) 装载的 MIR 联系起来。
也可在上面的集成测试完成后，针对另一份启动配置生成独立的 `loaded_run`。

```sh
python3 tests/arm64_elf/machine.py --case initial --negative --report "$out/initial.json"
python3 tests/arm64_elf/machine.py --case chain --elf "$out/chain" \
    --checked-mir "$out/chain.mir" --certificate "$out/chain.certificate.antt" \
    --invocation tests/arm64_elf/chain/invocation.json --report "$out/ticket.json" --negative
```

[示例配置](../../../../tests/arm64_elf/chain/invocation.json) 采用 16 MiB 软栈限制。
其中 `RATTLE_STACK_BYTES` 选择 4 MiB 运行时栈。复制区申请 129 字节，栈映射申请 4,313,088 字节。

```json
{
  "stack_limit_bytes": 16777216,
  "argv": ["/app", "购票", "", "amount=9"],
  "envp": ["NOTE=服务费", "RATTLE_STACK_BYTES=4194304"]
}
```

- `argv` 和 `envp` 是按顺序给出的 UTF-8 字符串数组，可以含空字符串。必须提供 `argv[0]`，
  不允许内嵌零字节。指针表和字符串须满足 [Vectors.fits](initial/src/Vectors.antt) 的 4 KiB
  限制。`stack_limit_bytes` 是可选的无符号 64 位整数，对应 `prlimit64` 返回的软限制，
  缺省为 8 MiB。建模时成功应答的地址、信号处理方式等与参考启动相同。
- [StackPlan](initial/src/StackPlan.antt) 处理软限制的回退和最后一项 `RATTLE_STACK_BYTES`，
  栈空间向上对齐到 16 字节，另计 100 KiB 预留和 16 KiB 保护区。映射末端以 16 KiB 对齐。
  配置必须留下与初始栈互不重叠的成功映射。购票样例请求 481 字节，对齐后为 496 字节，
  可证明启动和退出。480 字节会使额外启动的 `execution` 证明失败。
- [Boot](initial/src/Boot.antt) 从任意初始寄存器、标志位和剩余栈单元出发，检查传给
  `linux_start` 的参数、全部六次系统调用、实际的分配大小和保护操作、两组指针和字符串副本、
  六个边界值以及平台寄存器。每段启动搜索至多 32,768 条指令，未找到所需 SVC 时拒绝。
  [Body.Located](initial/src/Body.antt) 还检查实际 BL、相对栈深与栈下界。
- [Linux.validate](initial/src/Linux.antt) 使用上游 `Verified.loaded` 和 `initial_memory`，
  以实际复制区和描述符地址构造 `Placement`。必须成功创建三个只读静态块。
  [LinuxView](initial/src/LinuxView.antt) 对照它们和调用点的地址、大小、数值字节，包含两个空指针，
  MIR 的指针来源信息仍在 MIR 内。[Loaded.stable](initial/src/Loaded.antt) 在新增静态数据的
  完整链接程序上重建 `Steps`，从这里核对过的同一份内存开始，得出 `StartsWith`、`MayEnd`、
  启动后每个执行前缀的行为以及与参考证书相同的退出字节。
- 外部复验器先逐字节核对可选的驱动证书，再用固定模板和十进制字节增加证明。
  `arm64.invocation` 记录配置与组合证明的摘要、数量和分配尺寸。请使用测试数据，
  配置的字节会写入临时证明源文件。测试还会清零字符串终点指针、把 `argc` 写死为 1、
  或使实际的栈设置失效。每项都须在对应声明处被拒绝。
- 结论针对接受的具体配置及前述不读取输入数据的整数程序。参数和环境的组合需要逐份复验。
  模型尚未包括任意装载基址上的执行、内核调用失败、任意带外部 I/O 的 MIR 或整个编译器。

### 进程行为与内存权限

两个结构化模式生成的证书都要求 [Process](behavior/src/Preservation.antt)。
默认的 `behavior` 对应 `/app`。提供启动配置后，外部复验器还检查 `profile_behavior`。
证明针对一次具体编译，检查的是证书中同一份 ELF 和已链接 MIR。提供给启动的参数、
环境和软栈限制固定后，初始寄存器、标志和未占用的初始栈内容仍全称量化。

1. [Startup.Trace](behavior/src/Startup.antt) 从 ELF 入口开始，用实际的系统调用状态
   串起六段执行。每次成功回复给出下一段的起始状态。[Protocol.Calls](behavior/src/Protocol.antt)
   逐项约束 PC、系统调用号、六个参数、`x18` 和忽略 SIGPIPE 的数据。
   顺序为 `prlimit64`、两次匿名映射、`rt_sigaction`、栈映射和保护区的 `mprotect`。
2. [Trace.Segment](behavior/src/Trace.antt) 覆盖这六段和主程序。每条执行过的指令都能
   从文件的 RX 段取出，能在模型中执行，不使用 `x18`，取指页与所有阶段的可写页分离。
   [History.prefix](behavior/src/History.antt) 对任意长度前缀证明，不能写入的单元保持原值。
   在同一映射阶段任意改动既不可读又不可写的单元，得到的结果只会相应改变这些隐藏单元。
   [逐指令证明](behavior/src/Instructions.antt) 覆盖模型的 53 种指令构造，包括窄存取、成对存取、
   异常和错误解码。映射改变后按新权限重新应用结论。
3. [Observe.watch](behavior/src/Observe.antt) 从第六次成功回复开始，按指令步数给出
   上游 [Behavior](../../refinement/behavior/src/Behavior.antt) 的快照。普通前缀显示运行中，
   实际 `SVC 0` 且 `x8 = 94` 才显示退出。其他系统调用、断点和故障显示崩溃。
   `Process.body` 的长度正好是快照首次显示退出的时刻。六次启动请求单独记录，
   这段程序执行期间没有用户事件、额外分配或拒绝记录。
4. [Agreement.explanation](behavior/src/Agreement.antt) 从已装载的 MIR 内存出发，
   将终止的 `Steps` 接上停机后的暂停，构造一条满足上游线程与写入公平性定义的无限运行。
   同一条运行解释全部快照。时钟单调不减且无上界，允许 MIR 与机器的指令步数不同。
   对每一种调用挂起条件都构造上游 `Explanation`，并推出 `Allows`。

执行模型仍只包含这里的单线程 ARM64 子集、固定地址和成功的内核回复。上述行为观察
从启动完成开始，未建模任意内核、信号、线程或用户 I/O。上游 x86-64 专用的
`IsCompiledFrom` 还要求对所有允许的宿主和启动进行证明。

```sh
python3 tests/arm64_elf/machine.py --case behavior --negative --report "$out/behavior.json"
```

反例包括错误的读写权限、混用 `exit` 和 `exit_group`、错开退出时刻、
把 MIR 时钟固定为零和缩小保护区。检查要求在指定定理上出现类型错误。

## 带度量的循环

[Iteration](semantics/src/Iteration.antt) 展开原版 `run_statement` 中的 `iterate`。
每次重启产生一个内部 `Tree.step`，退出时由外层块接住 `exit 0`。
[While](semantics/src/While.antt) 将谓词、条件跳转、循环体和回边连接到同一个内存关系。
[Rank](semantics/src/Rank.antt) 在一个自然数度量上归纳，每个正常迭代让度量减一，
零时退出。它允许不同输入走不同长度的机器路径。使用者必须提供归纳基、归纳步和状态不变量。
带内部步骤的嵌套片段也可用 [Timed](semantics/src/Timed.antt) 组合。
[CompareImmediate](semantics/src/CompareImmediate.antt) 覆盖六种无符号关系和 12 位比较立即数。

[Countdown](semantics/src/Countdown.antt) 证明 u32 和 u64 的原地递减循环，
包含条件存取、`SUBS #1`、两条回边跳转和出口复制。
[实例](../../../../tests/arm64_elf/drain/Instance.antt.in) 绑定 `arm64_drain::drain` 的
完整 MIR 函数字节及 ELF 符号。沿用上例的入口与栈地址，对任意 u64 初值 x，
原版函数的语义树在 x 次内部重启后返回 0，机器经过有限步返回 0，并恢复栈和受保护的寄存器。
函数定理没有搜索步数上限。整程序构建时另行验证具体的 `main` 调用 `drain(5)` 后返回 7。
两个负例分别将机器指令和 MIR 中的减数单独改为 0。

```sh
fixture=tests/arm64_elf/drain
rattle build --crate-name arm64_drain "${opts[@]}" --output "$out/drain" \
    --antt "Invariants.antt=$fixture/proofs/Invariants.antt" \
    --antt "Lib.antt=$fixture/proofs/Lib.antt" "arm64_drain=$fixture/src/main.rt"
rattle verdict --mir --crate-name arm64_drain "${opts[@]}" --output "$out/drain.mir" "$out/drain.typed"
python3 tests/arm64_elf/machine.py --case loop --elf "$out/drain" \
    --checked-mir "$out/drain.mir" --negative --report "$out/loop.json"
```

## 基线寄存器分配与栈帧

在 `rattle/` 下用 `python3 tests/arm64_elf/machine.py --case lowering --negative --report /tmp/lowering.json`
复查 [A64Lower](lowering/antt-project.json)。这里检查的是一族程序，命令不读取固定 ELF。
验证器提取 [number](../assembler/src/encode.rt) 的全部 16 个寄存器分支以及 SP、FP、LR 和两个临时寄存器的编号。
AnTT 检查这份表与 [Registers](lowering/src/Registers.antt) 逐项相等、分配单射且不占用 x18。
负例把 Rax 的物理编号从 6 改到 18，必须恰好在 `Binding.numbers` 得到类型不匹配。
表的文本提取和指令公式与编译器源程序之间的对应仍需信任。这里针对 Android 的基线后端，不包含其他后端的活跃区间分配器。

* [Homes](lowering/src/Homes.antt) 和 [Slots](lowering/src/Slots.antt) 证明任意长度的局部变量及备用槽布局。
  FP 下方先保留两个字。空类型没有可访问字节。固定大小对象占整数个字，间接对象保存指针。
  唯一性只针对分配在本帧内的地址，不推断两个指针指向的对象一定分离。
* [AddOffset](lowering/src/AddOffset.antt) 证明目标为通用寄存器的地址计算。覆盖直接、移位、拆分和
  借用 x16 的长偏移。[Displace](lowering/src/Displace.antt) 覆盖以 FP 为基址的负偏移访存，
  超过 256 字节时借用 x17。指令位域可参照 [Arm LDUR](https://support.arm.com/documentation/ddi0487/md/-Part-C-The-AArch64-Instruction-Set/-Chapter-C6-A64-Base-Instruction-Descriptions/-C6-2-Alphabetical-list-of-A64-base-instructions/-C6-2-259-LDUR)。
* [Allocation.simulate](lowering/src/Allocation.antt) 对任意合法读写序列归纳。每步从映像取指并执行，
  所有可访问的局部变量字以及每个逻辑寄存器的值均与 [抽象解释](lowering/src/Abstract.antt) 一致。
  [RoundTrip](lowering/src/RoundTrip.antt) 允许在保存与恢复间反复复用寄存器，中间写入需避开被保存的字。
* [StackFunction.function](lowering/src/StackFunction.antt) 把保存帧头、栈下界比较、分配、主体与返回连成一次
  `A64.Machine.run`。主体可以是任意长度的上述操作。结论包括返回地址、栈顶、x18、FP、LR、返回值及其他普通寄存器。
  [OpenFrame.denied](lowering/src/OpenFrame.antt) 证明空间不足时停在通往溢出处理代码的跳转处，尚未提交新栈顶。
  [Limit.decision](lowering/src/Limit.antt) 也处理减法借位。

前提包括头部可读写、地址位于下半空间、栈大小符合基线的范围与对齐、常量编码合法、指定机器字出现在对应取指地址。
主体目前只含对齐的 64 位读写，不能据此宣称任意 MIR 已获证。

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

第五版复验包内提供三份固定程序、一个字节返回程序、两个取小再选择的程序、九组常量的程序、全运行时入口样例及各证明所需的 MIR 输入。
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

第五版证明使用 0.19.2 SDK。`--case syscalls` 检查 [Rattle 运行时](../../runtime/src/arm64_linux.rt) 生成的入口。
`--case adapters` 检查 [兼容适配器](../../runtime/arm64_linux/compat.c) 的全部 53 个分派，其中 48 个入口继续检查到内核请求或本地返回，并核对条件返回。
`--case buffers` 检查余下五个入口的缓冲区操作、循环、错误处理与条件返回。
三者都只读取目标 ELF。用 `--sdk "$SDK"` 替换 `--elf elf/syscalls` 时会先调用 SDK，
以 `--incremental` 链接原有合约样例。这个链接模式保留全部运行时入口，无需让程序实际发出每种系统调用。

```sh
export ANTT="$SDK/bin/antt"
python3 tests/arm64_elf/machine.py --case syscalls --elf elf/syscalls --report calls.json
python3 tests/arm64_elf/machine.py --case adapters --elf elf/syscalls --report adapters.json
python3 tests/arm64_elf/machine.py --case buffers --elf elf/syscalls --report buffers.json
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
核对 15 个 `fcntl` 名称的参数位置和命令值，也核对 3 个 `epoll_ctl` 条目。三个入口的内部路径见下文。
[FileCalls](adapters/src/FileCalls.antt) 以入口的第二个参数经缩窄后等于指定命令为前提，
检查 27 步后发出调用 25 及参数 `(fd, cmd, arg, 0, 0, 0)`，再将返回路径接回原帧。
[Fcntl](adapters/src/Fcntl.antt) 对任意 64 位内核返回值证明以下三种行为。

| 命令与条件 | 内核应答后适配器的指令数 | 交给调用者的 `x6` |
| --- | ---: | --- |
| 其余 14 个命令 | 6 | 内核返回值 |
| `F_GETFL`，符号位为 1 | 7 | 原错误码 |
| `F_GETFL`，符号位为 0 | 15 | 按上述规格转换的文件标志 |

上游表的 15 个入口不含 `F_SETFL`，未证明任意来源的命令值、命令 4 或调用者遵守命令约束。

### 15 个按参数或返回值选择路径的入口

[分支证明](adapters/src/Branch.antt) 区分本地返回与发出系统调用。
[返回证明](adapters/src/Closure.antt) 检查返回地址、栈、`x18` 和调用者恢复指令。
以下均在真实导出函数的链接地址处核对。`SVC` 的执行停在请求处，内核结果作为输入给出。

| 入口 | 检查到的效果 |
| --- | --- |
| [dup2](adapters/src/Descriptors.antt) | 两个低 32 位描述符不同时调用 24，相同时用 25 检查有效性，出错保留原值，成功返回描述符 |
| [epoll_create](adapters/src/Descriptors.antt) | 非正的有符号 32 位参数直接返回 -22，否则调用 20 |
| [epoll_ctl_add、epoll_ctl_mod、epoll_ctl_del](adapters/src/EventLink.antt) | 调用 21。新增和修改可传空指针，非空时读 12 字节，在栈上组装 16 字节结构。删除不读取第四个参数所指的内存 |
| [stat、lstat、fstat、newfstatat](adapters/src/StatLink.antt) | 调用 79 或 80。仅在返回 0 时转换文件状态，检查两套寄存器分配、144 字节布局和未修改的单元 |
| [time](adapters/src/ClockLink.antt) | 调用 113，出错时跳过栈读取，成功时取秒数，按指针决定是否写回 |
| [poll](adapters/src/Poll.antt) | 调用 73。[乘法和移位](adapters/src/Millis.antt) 对全部 32 位值实现毫秒分解，负超时传空指针 |
| [utime](adapters/src/TimeLink.antt)、[utimes、futimesat](adapters/src/MicroLink.antt) | 调用 88。分别构造两组秒和纳秒。微秒越界时在本地返回 -22，首个微秒字段非法时不再读取下一组 |
| [select](adapters/src/SelectLink.antt) | 调用 72 或在本地返回 -22。仅成功或返回 -4 时写回时间。[有符号除法](adapters/src/SignedTime.antt) 对任意 64 位字向零截断 |

[原始接口表](../../../../logic/linux/signatures/src/Shapes.antt) 给出了这些参数的含义。
[Sizes](adapters/src/Sizes.antt) 对其中 11 行直接核对名称、顺序、大小和返回形式。
[空指针路径](adapters/src/Null.antt) 单独核对三个文件时间接口、`select` 和 `openat2`。
`epoll_ctl` 的三个入口还需满足 [Commands](adapters/src/Commands.antt) 给出的操作码。

[事件复制](adapters/src/Transfer.antt) 允许普通内存内的非对齐读取，并逐字节检查覆盖源数据的单元可读。
[其余缓冲区](adapters/src/Cells.antt) 使用按 8 字节自然对齐的单元。运行轨迹记录读写顺序及地址，
证明在同一映射中核对读取和写入权限。只读低 32 位时也要求整个单元可读。
假定所用缓冲区与寄存器保存区和临时栈分离。文件状态转换仅在成功时要求相应缓冲区可用。
所检查的调用者不会把原始 ELF 的所有内存默认视为可用，也不对无效指针、异步改写或并发访问给出保证。

### 五个涉及可变长度缓冲区的入口

`--case buffers` 与 `--case adapters` 从同一 ELF 取得 53 个入口和 `__a64_compat` 的指令表。
第二份报告的 `pending_returns` 正好对应第三份报告的 `buffer_names`。
合并前要比较三份报告的 `sha256`，再比较后两份报告的 `target`、`span`、`sites`、`image_sha256` 和 `slots_sha256`。
只统计下列给定前提下的路径。循环按任意合法长度归纳。

| 入口 | 机器码结论与输入条件 |
| --- | --- |
| [三种 epoll 等待](buffers/src/WaitLink.antt) | 低 32 位计数须在 1 到 134217727 之间。计数非法先返回 -22，计数合法但空指针返回 -14。分配为零或返回 Linux 错误字时返回 -12。核对 `mmap`、等待请求、`munmap` 与原等待结果。 |
| [openat2](buffers/src/HowLink.antt) | 空指针、长度小于 24 或大于 65536 时按原样转发。其余情况要求前三个对齐单元可读。首字交换两组标志位，`Q0` 搬运 mode 和 resolve。24 字节时传入栈副本。更长时验证分配、失败返回、从偏移 8 开始的字节复制和释放。 |
| [getdents](buffers/src/DirLink.antt) | 对 `getdents64` 的零或负返回值不读用户内存。正返回要求给定长度范围可读写，记录在该范围内。每条保留前 18 字节，名字与填充左移一字节，类型末置。有效前缀后若能读到下一条长度而该长度小于 20 或超过剩余空间，返回 -5，保留此前已转好的记录。 |

[事件批处理](buffers/src/BatchLink.antt) 在等待结果为正时要求结果不超过请求计数，且源、目标与寄存器保存区互不重叠。
逐条把 16 字节记录转成 12 字节，跳过 4 字节填充，支持非对齐目标。非正结果直接释放临时区。
[扩展副本](buffers/src/HowBytes.antt) 要求对齐、独立且可写的映射，分配后源中待复制字节不变。
两种需要释放的路径都将最初调用的结果交还给调用者，不用释放操作的返回码替代。

[逐字节循环](buffers/src/ByteLoop.antt) 分别处理按索引复制和重叠左移。
[目录循环](buffers/src/DirLoop.antt) 按原始回复中记录的长度推进。对总计 `n` 字节的 `r` 个完整记录，
循环执行的指令数满足 `steps + 76*r = 5*n`，不含系统调用和循环外的收尾。
异常路径需要下一条的偏移 16、17 可读。若回复只剩 1 到 17 字节，无法从回复自身的长度得到这个前提。
[字节模型](buffers/src/Bytes.antt) 从小端 64 位单元读写，要求覆盖相应字节的单元具有相应权限。证明包含写入区域以外的字节保持不变。

### 适用条件

本版适配器长 3,192 字节。最初 18 个参数转换入口和 15 个文件控制入口从进入适配器至发出请求共 25 至 32 步。证明采用加载偏移 `0x4000`，
在外层 192 字节之外另需 32 字节栈空间。若内核应答，PC 前进四字节，`x0`、内存和标志可变，
其余寄存器、SP 和帧中有效单元保持。每次返回都依赖相应的内核应答约定。覆盖率按当前运行时的 301 个符号计，包含共用实现的别名。
这不代表已经证明 301 个不同的 Linux 系统调用，也不推及任意 MIR。
没有执行或证明内核，也没有证明应用一定调用这些入口。

`--negative` 在整表检查中改变参数宽度、调用号、恢复来源、适配器分支及向量目标。
在适配器检查中，改 `pipe` 调用号应只使 `pipe` 失败，把共用的移位量 9 改成 8 应只使 `rmdir` 失败。
另分别改动 `open` 的插入源寄存器、`F_GETFL` 的返回寄存器和模型 72 的跳转目标，应各自拒绝对应定理。
第五版又改动 `dup2` 的条件码、事件数据的写入来源、三个状态调用共用的存储指令、`time` 的写回来源、
`poll` 的移位源、两个微秒接口的乘法目标和 `select` 判断错误状态的分支。仅报告预期声明的类型不匹配才计入拒绝。
缓冲区检查另改动事件存储源、向量读取基址、扩展字节来源、文件名字节来源和记录长度分支。
第五版的三份系统调用报告分别在 `arm64_syscalls`、`arm64_adapters`、`arm64_buffers` 中记录 5、12、5 个定向变异。
字节和向量读写参考 [LDRB](https://www.scs.stanford.edu/~zyedidia/arm64/ldrb_reg.html)、
[STRB](https://www.scs.stanford.edu/~zyedidia/arm64/strb_reg.html)、
[LDUR SIMD](https://www.scs.stanford.edu/~zyedidia/arm64/ldur_fpsimd.html) 和
[STUR SIMD](https://www.scs.stanford.edu/~zyedidia/arm64/stur_fpsimd.html)。
复验依赖同一编译器版本和元数据。寄存器对与位域指令参考
[STP SIMD](https://www.scs.stanford.edu/~zyedidia/arm64/stp_fpsimd.html)、
[LDP SIMD](https://www.scs.stanford.edu/~zyedidia/arm64/ldp_fpsimd.html)、
[LDP](https://www.scs.stanford.edu/~zyedidia/arm64/ldp_gen.html)、
[UBFIZ](https://www.scs.stanford.edu/~zyedidia/arm64/ubfiz_ubfm.html)、
[BFI](https://www.scs.stanford.edu/~zyedidia/arm64/bfi_bfm.html)、
[LSR](https://www.scs.stanford.edu/~zyedidia/arm64/lsr_ubfm.html)、
[AND](https://www.scs.stanford.edu/~zyedidia/arm64/and_log_imm.html) 和
[ORR](https://www.scs.stanford.edu/~zyedidia/arm64/orr_log_shift.html)。
新增的指令形式参考 [CMP](https://www.scs.stanford.edu/~zyedidia/arm64/cmp_subs_addsub_shift.html)、
[CSEL](https://www.scs.stanford.edu/~zyedidia/arm64/csel.html)、
[LDUR](https://www.scs.stanford.edu/~zyedidia/arm64/ldur_gen.html)、
[STR](https://www.scs.stanford.edu/~zyedidia/arm64/str_imm_gen.html)、
[STP](https://www.scs.stanford.edu/~zyedidia/arm64/stp_gen.html)、
[UMULL](https://www.scs.stanford.edu/~zyedidia/arm64/umull_umaddl.html)、
[MSUB](https://www.scs.stanford.edu/~zyedidia/arm64/msub.html)、
[SMULH](https://www.scs.stanford.edu/~zyedidia/arm64/smulh.html) 和
[ASR](https://www.scs.stanford.edu/~zyedidia/arm64/asr_sbfm.html)。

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
   独立的系统调用层有 102 项声明，适配器层有 573 项声明。
3. 原版程序证明使用 Linux x86-64 语义。这里建立了特定函数、指令模板与目标字节之间的联系。
   仍缺从任意已验证 MIR 到机器码的语义保持定理，超出已验证构建范围的程序仍需 `--unproved`。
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
