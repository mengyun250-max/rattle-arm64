# Rattle ARM64 ELF 移植、机器码证明与 0.20.0 运行库

这是一个独立维护的移植版本。起点为 [Anthropic Rattle 3237c149](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56)，
A64 指令编码、汇编器和构建调度参考了 [punnerud/rattle 的 arm64-macos 分支 cb2ebf0f](https://github.com/punnerud/rattle/tree/cb2ebf0f7f3bf5e59cddfd7fcca5cf2bfb5372b7)。
版权与来源见 [NOTICE](../../NOTICE)。这里的版本号标识本移植，和上游的版本独立。

## 当前分支的已验证构建

当前完整编译器提供[按程序检查 ARM64 机器码的路径](../compiler/backend/arm64/proofs/README.md#从验证后的-mir-直接构建)。
`build` 可以接收带证明的单个源码模块或 `typing` 产生的 `.typed` 文件。机器码检查未通过时返回失败。
[整数函数的归纳证明](../compiler/backend/arm64/proofs/README.md#从-mir-函数到返回指令)
覆盖指定的栈帧协议和任意长度的立即数加减序列，可用 `--case semantics` 和 `--case increment` 单独复查。
[分支与访存证明](../compiler/backend/arm64/proofs/README.md#条件汇合与按地址访问) 包括
`minimum` 对所有 u64 输入对的函数级验证，可用 `--case branches` 复查。
[循环证明](../compiler/backend/arm64/proofs/README.md#带度量的循环) 保留每次迭代的内部步骤，
并对 `drain` 的全部 u64 输入证明最终返回 0，可用 `--case loop` 复查。
[指令选择器](../compiler/backend/arm64/proofs/README.md#从函数字节自动选择指令)
支持用 `--case selector --symbol 模块::函数` 核对 u64 算术、比较和嵌套分支的 MIR 与机器码。
[嵌套循环检查](../compiler/backend/arm64/proofs/README.md#自动检查嵌套循环)
可用 `--case control --symbol 模块::函数` 对有任意有限次内部步骤的正常返回作函数级验证。
[`--case debit`](../compiler/backend/arm64/proofs/README.md#双层循环的全输入结论) 另证明每组 u64 输入的
饱和扣减结果，并给出原版语义的精确重启次数。
在完整 SDK 环境运行 `bash tests/arm64_elf/control/check.sh` 可复查双层循环和两条回跳的负例。
[`--case invoke`](../compiler/backend/arm64/proofs/README.md#直接调用与原版机器) 还核对实际 `BL`、
调用者栈内存的保持性，以及用原 MIR 编号在整个链接程序中发起的函数调用。
开发分支新增[结构化进程证明](../compiler/backend/arm64/proofs/README.md#由终止证明构造进程级证书)。
编译器和证明库需一起重建。在支持的整数调用和递减循环上，`RATTLE_ARM64_PROOF=process`
用函数终止证明构造退出行为，无需逐次展开长循环。对所有初始通用寄存器、标志位和初始栈空闲单元，
[扩展启动证明](../compiler/backend/arm64/proofs/README.md#任意初始寄存器和初始栈空闲单元)
保证相同的退出字节。程序参数、装载地址和内核回复仍受模型限制。默认模式为 `replay`。
`RATTLE_ARM64_PROOF=chain` 还要求[多层直接调用与全输入证明](../compiler/backend/arm64/proofs/README.md#多层直接调用与全输入证明)。
该结论从 `main` 的实际调用点开始，覆盖所有符合参数个数的 u64 向量，并给出同时在栈上的帧所需字节数。
[`--case layout`](../compiler/backend/arm64/proofs/README.md#elf-页权限与重定位)
可独立检查本移植布局的 ELF，覆盖 4 KiB / 16 KiB 页隔离及相对重定位的写入范围。
两个模式都包含[进程行为与内存权限](../compiler/backend/arm64/proofs/README.md#进程行为与内存权限)证明。
它检查从入口到退出每段执行的取指、数据访问和六次启动请求，并在启动完成后用上游
`RattleBehavior.Explanation` 和 `Allows` 证明整条无用户事件的退出行为。
使用 `RATTLE="$sdk/bin/rattle" bash tests/arm64_elf/process/check.sh` 复查三个模式。
下文关于拒绝 `verdict` 写可执行文件的记录仅适用于早期版本。

### 独立证明 SDK

在 `rattle/` 完成 `prepare`、完整编译器和宿主链接后，下面的命令给新的 SDK 安装验证依赖。
编译器放在 `$sdk/bin/rattle`。脚本只复制清单内的 AnTT 文件，解引用源码树里的链接，
检查原版内置库、ARM64 额外库及驱动列举的导入顺序。可以省略 `logic`，首次构建会在本地检查所需逻辑库。

```sh
sdk=$(mktemp -d)
mkdir -p "$sdk/bin"
install -m 755 "$RATTLE_WORK/rattle-musl" "$sdk/bin/rattle"
bash bootstrap/arm64-proof-sdk.sh "$sdk"
export RATTLE_ARM64_SDK="$sdk/share/verify"
"$sdk/bin/rattle" logic --crate-name logic --target aarch64-android --threads 4 \
    --output "$RATTLE_ARM64_SDK/checked"
out=$(mktemp -d)
fixture=tests/arm64_elf/minimum
RATTLE_ARM64_EMIT_CERTIFICATE=1 "$sdk/bin/rattle" build \
    --crate-name arm64_min --target aarch64-android --output "$out/min" \
    --antt "Lib.antt=$fixture/proofs/Lib.antt" "arm64_min=$fixture/src/main.rt"
"$sdk/bin/rattle" verdict --mir --crate-name arm64_min --target aarch64-android \
    --output "$out/min.mir" "$out/min.typed"
python3 tests/arm64_elf/machine.py --case branches --elf "$out/min" --checked-mir "$out/min.mir"
```

直接运行驱动时能从可执行文件的位置找到 `share/verify`。若通过显式动态加载器或模拟器启动，
可设置 `RATTLE_ARM64_SDK` 指向该目录。`checked` 是 `logic` 生成的缓存，只使用与完整驱动匹配的版本。
显式 `--logic` 与 `--logic-hashes` 保持优先。编译器对机器证明另起隔离的检查项目。
源程序编译通过后，`--output` 指定的才是可执行文件。同名 `.theorem`、`.typed` 是中间结果。
开发环境下的 Bionic 编译器用 AOSP 加载器运行，未安装到手机。

## 直接使用

两个发行包的目标均为 `aarch64-android`，包含同一个 Rattle 编译器入口、匹配的 7 个标准库模块、
独立证明检查器 `bin/antt`、例程和可以从源码重建编译器的 `bin/rattle-bootstrap`。Android 包使用 Bionic 和 `/system/bin/linker64`。
静态包使用 musl，适用于没有 Android 动态加载器的 ARM64 Linux 开发环境。
移动端需将压缩包解到允许执行的终端私有目录。使用可信来源的代码。

在解压后的工具包目录执行以下命令。`.rti`、`.rtc` 和 `.rto` 需同版本、同目标、同目录。

```sh
./bin/rattle --help
./bin/rattle build --unproved --target aarch64-android --threads 2 \
    --library-crates core,os,access,heap,global,alloc,std \
    --crate-name bank --output ./bank \
    core=lib/core.rti os=lib/os.rti access=lib/access.rti heap=lib/heap.rti \
    global=lib/global.rti alloc=lib/alloc.rti std=lib/std.rti \
    bank=examples/bank/src/main.rt,core,std
./bank > bank.txt
cmp bank.txt examples/bank/expected.txt
```

将上面的 `bank` 同时换成 `arm64_elf` 或 `arm64_io`，即可编译相应的目标平台或系统调用测试。
这两项在成功时返回 0。编译 Sculta-Rattle 时，将 `--crate-name` 设成 `sculta`、
`--output` 设成 `./sculta-rattle`，最后一项写成 `sculta=/path/to/Sculta-Rattle/src/main.rt,core,std`。
例如 `./sculta-rattle torus 4 1 16 8 > torus.obj`。

## 哪些代码生成了可执行文件

- 入口在 [compiler/cli/rattle](../compiler/cli/rattle/src/main.rt)。解析、类型检查、MIR、
  基线代码生成和链接仍在 Rattle 编译器中运行。原版的 AnTT 通过其 Rust 接口和编译器生成的
  `antt.shims` 链接。构建脚本只在重建编译器时使用。
- [A64 汇编器](../compiler/backend/arm64/assembler/src) 接收基线后端的指令和标签。
  [寄存器映射](../compiler/backend/arm64/assembler/src/encode.rt) 使前六个参数对应 x0 至 x5，
  内部返回寄存器为 x6。调用 C 时按 AAPCS64 转换。保留 Android 的 x18，
  用 ARMv8-A 的 NZCV、条件选择、独占读写和 CLREX 实现标志与原子操作。
  普通代码无需 FEAT_FlagM、FlagM2 或 LSE。
- [ELF 链接器](../compiler/backend/link/src/arm64_elf.rt) 处理分支范围、远跳和地址重定位。
  普通程序为 ELF64 小端、EM_AARCH64、ET_DYN 静态 PIE。入口在读静态指针之前应用
  R_AARCH64_RELATIVE。代码和可写数据分段，栈不可执行。LOAD 段按 16384 字节对齐，
  ADRP 仍以 4096 字节为寻址单位。
- 带外部 C 导入或导出的程序生成 [ET_REL 对象](../compiler/backend/link/src/arm64_elf/relocatable.rt)。
  例如将上例的输入改为需要 libc 的程序，输出命名为 `prog.o`，然后在 NDK 主机上运行
  `aarch64-linux-android28-clang -pie -Wl,-z,max-page-size=16384 -o prog prog.o`。
  自己声明的外部函数还需提供对应的目标文件或库。ELF 使用 AAPCS64 的栈槽、双寄存器对齐
  和可变参数规则。
- [运行时系统调用](../compiler/backend/runtime/src/arm64_linux.rt) 使用 x8 和 SVC。
  [编号表](../compiler/backend/runtime/src/arm64_linux/numbers.rt) 覆盖 212 个不同的模型调用号。
  其中 175 个直达内核，37 个经 [兼容层](../compiler/backend/runtime/arm64_linux/compat.c)
  处理参数、标志、旧系统调用或数据布局。可用性还受内核和平台权限影响。
  独立程序采用 clone 与 futex，调用 C 的程序采用 pthread。C 辅助例程编入后端，
  普通程序的编译无需 C 编译器。

ABI 依据包括 [Arm ELF 规范](https://github.com/ARM-software/abi-aa/blob/main/aaelf64/aaelf64.rst)、
[Android ABI 文档](https://developer.android.com/ndk/guides/abis)、
[Android 页大小说明](https://developer.android.com/guide/practices/page-sizes)
和 [Linux 系统调用编号表](https://github.com/torvalds/linux/blob/master/scripts/syscall.tbl)。

## 0.20.0 的 ARM64 优化

### ARM64 整程序 MIR 优化

本版完整编译器的 `build --unproved -O3 --whole-program` 可以在 ARM64 上运行 Rattle 自带的 MIR 重写、内联、特化和常量折叠。命令以完整程序为输入，保留原子操作，使用基线 ARM64 指令生成器、ARM64 启动代码和 AArch64 ELF 链接器。此路径保留特化函数的描述符、静态表初始化顺序与线程局部存储检查。工具不调用 rustc 来编译应用。

在解压的 SDK 根目录可以用 `bank` 例程试运行。七个库的 `.rtb` 是与 `.rti` 和 `.rtc` 同版的函数体。常规构建仍使用 `.rto`。

```bash
export RATTLE_STACK_BYTES=67108864
./bin/rattle build --unproved -O3 --whole-program --no-fallback \
  --target aarch64-android --threads 2 --crate-name bank --output ./bank \
  --library-crates core,os,access,heap,global,alloc,std \
  core=lib/core.rti os=lib/os.rti access=lib/access.rti heap=lib/heap.rti \
  global=lib/global.rti alloc=lib/alloc.rti std=lib/std.rti \
  bank=examples/bank/src/main.rt,core,std
./bank >bank.txt
cmp bank.txt examples/bank/expected.txt
```

这项优化增加了编译时间。错误会终止该次构建，不会自动改成基础编译。优化器仍按成本与语义约束决定哪些函数适合内联或特化。ARM64 上暂不支持单模块 `-O3`、优化器配置文件 `--profile` 和 `--fuel`。此模式不使用 x86 专用的指令选择器和寄存器分配器，不能用于 `verdict`、带证明构建或增量链接。带证明构建仍使用原有验证步骤。

从源码生成 SDK 时，先按下文完成标准库和静态宿主编译，保留该次构建的 `RATTLE_WORK`、目标和输入。例如，在仓库的 `rattle` 目录执行以下步骤。

```bash
bash bootstrap/arm64-mir.sh
mkdir -p "$RATTLE_WORK/bin"
install -m 755 "$RATTLE_WORK/rattle-musl" "$RATTLE_WORK/bin/rattle"
bash tests/arm64_elf/mir.sh "$RATTLE_WORK"
```

该检查会验证 ELF 类型、AArch64 机器号、小程序退出码、选项边界和数字输出。它是运行测试，不能替代对任意优化程序的语义证明。

### 局部变量和数字输出

这两项优化可以分别使用。

- 常规未证明构建的基线后端在同一段直线代码里跟踪寄存器和栈帧内对齐的 64 位局部变量。遇到标签、调用、控制流转移、可能有别名的写入或原子操作时放弃复用。所有内存写入仍然保留。普通汇编器实例和请求 `proved_only` 的函数不启用这项变换。
- ARM64 Linux 和 Android 上的 [StdoutRecords](../library/std/src/io/records/arm64.rt) 适用于独占标准输出的数值流。它将带前缀的一组三个双精度数或三、四个无符号整数写入 64 KiB 缓冲区。每个写入器拥有独立内存。完成时调用 `flush()`，以便发现写入错误。调用者应在写入器存活期间避免混用其他标准输出接口。

```rust
#![dialect(Rust)]
use std::io::records::StdoutRecords;

fn main() {
    let mut out = StdoutRecords::new();
    out.bytes(b"group coordinates\n");
    out.floats(b'p', 1.25, -2.5, 0.0);
    out.three(b't', 1, 2, 3);
    out.four(b'q', 4, 5, 6, 7);
    out.flush();
}
```

普通 `writeln!` 仍走原有格式化代码。要使用整行转换，应用需要调用这个显式接口。转换的 [freestanding C 实现](../compiler/backend/runtime/arm64_linux/numeric.c) 采用与 `core::str::print_float` 相同的舍入区间，使用整数乘法和移位。特殊值、十进制位数超出快速路径范围的值和需要额外一位的窄区间会交给标准格式化器。此时整行重新格式化，未提交的字节不会写出。

运行库通过现有的系统调用适配机制引用内部函数 `__numeric_record`，它没有 Linux 系统调用号。只在引用时链接本地 ARM64 指令和相对常量表。使用 SDK 编译时无需 C 编译器。重建适配器需要 Python 3 及 Zig 0.14.1 提供的 Clang，生成器拒绝不支持的重定位与 x18 寄存器使用。以下命令在仓库的 `rattle` 目录运行。

```bash
python3 compiler/backend/runtime/arm64_linux/embed_numeric.py \
    --cc 'zig cc -target aarch64-linux-musl -mcpu=generic' --check
bash tests/arm64_elf/records.sh "$sdk"
```

[测试程序](../tests/arm64_elf/records/src/main.rt) 比较相同输入的两条输出路径，包括舍入边界、无穷大、NaN、负零、无符号整数边界、跨缓冲写入和析构时的尾行。以上测试没有提供格式化器或任意 Rattle 程序的通用 AnTT 证明。使用此接口构建的示例需显式传入 `--unproved`。

## 从源码重建

在 ARM64 Linux 主机上准备 Bash、GNU 工具、Python 3、仓库指定的 Rust nightly
和一份可信的 ARM64 种子。以下示例从仓库根目录开始，路径请避免空格。

[下载 0.19.0 引导包](https://github.com/mengyun250-max/rattle-arm64/raw/refs/tags/aarch64-seed-v0.19.0/rattle/bootstrap/prebuilt/rattle-bootstrap-0.19.0-arm64.tar.gz)
或用 Git 取回独立的种子标签。以下命令在仓库根目录执行。引导包只含编译步骤，
日常的 `rattle build` 和证明步骤使用上面介绍的完整版。

```sh
git fetch origin tag aarch64-seed-v0.19.0
name=rattle-bootstrap-0.19.0-arm64.tar.gz
git show "aarch64-seed-v0.19.0:rattle/bootstrap/prebuilt/$name" > "$name"
echo "4d61a682ce15c800c0eb95b98963005792056da1e98a41808940c3489fcac906  $name" | sha256sum -c -
tar -xzf "$name"
export SDK="$PWD/rattle-bootstrap-0.19.0-arm64"
```

引导编译器只负责编译步骤。完整编译器也可以充当种子。

```sh
export RUSTUP_TOOLCHAIN=nightly-2026-08-15
rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal
rustup target add aarch64-linux-android aarch64-unknown-linux-musl
(cd antt && cargo build --locked --release -p antt)
export PATH="$PWD/antt/target/release:$PATH"
cd rattle
export RATTLE_TARGET=aarch64-android
export RATTLE_WORK="$PWD/build/arm64-release"
export RATTLE_SEED="$SDK/bin/rattle-bootstrap"
export JOBS=3
bash bootstrap/arm64-elf.sh prepare
bash bootstrap/arm64-elf.sh bootstrap
export RATTLE_SEED="$RATTLE_WORK/rattle-bootstrap"
bash bootstrap/arm64-elf.sh compiler
bash bootstrap/arm64-elf.sh library
```

`prepare` 从 AnTT 和仓库的定义生成 ABI 表、逻辑校验清单和源码版本。
`bootstrap` 生成独立的 58 模块编译器，`compiler` 生成 210 模块的
`rattle.o` 和 `antt.shims`。`library` 输出与种子文件格式匹配的 `lib/`。
源码版本变化后，应使用刚生成的引导编译器继续构建。需要 Linux 的 `cfg(target_os)` 时，
用独立工作目录将 `RATTLE_TARGET` 改为 `aarch64-linux` 并重建配套库。
跨工作目录的源码位置采用相对于 `rattle/` 的拼写，同一份源码可以复用相同的文件名。

### 链接宿主命令行

下列命令使用 NDK r29 的 API 28 目标库和 Rust 工具链附带的本机 LLD。
`PREBUILT` 指向 NDK 中含 `sysroot` 的目录。这里读取的是 ARM64 目标文件。

```sh
export PREBUILT=/path/to/android-ndk-r29/toolchains/llvm/prebuilt/linux-x86_64
export ANDROID_LIBDIR="$PREBUILT/sysroot/usr/lib/aarch64-linux-android/28"
export ANDROID_RUNTIME="$PREBUILT/lib/clang/21/lib/linux"
bash bootstrap/arm64-image.sh android
bash bootstrap/arm64-image.sh musl
```

也提供 `ANDROID_CC=/path/to/aarch64-linux-android28-clang` 的驱动入口。
在能运行该驱动的主机上可取消 `ANDROID_LIBDIR` 再使用它。本次验证的是直接调用 LLD 的路径。
最终文件位于 `$RATTLE_WORK/rattle-android` 和 `$RATTLE_WORK/rattle-musl`。

### 定向检查

```sh
bash tests/arm64_elf/assembler.sh
python3 compiler/backend/runtime/arm64_linux/embed.py \
    --cc 'zig cc -target aarch64-linux-musl -mcpu=cortex_a53' --check
```

汇编器用例通过真实的 `assembler`、`object`、`std` 等库检查
[plan.s](../compiler/backend/arm64/assembler/tests/stage0/plan.s) 的 39 条机器指令、
5 个逻辑重定位位置以及代码拼接。地址对在 ELF 中对应两条重定位。
`embed.py` 只在维护内核适配层时需要，使用 Zig 0.14.1 所带的 Clang 编译
9 个独立例程，核对受版本管理的指令字，拒绝存在代码段外部重定位的输入。

### 0.19.0 实测记录

编译器源码标识为 `2fca81d7b27b15f5`。在 ARM64 开发环境执行了以下检查。

| 检查 | 结果 |
| --- | --- |
| 引导编译器 | 58 个模块的 174 个构建步骤均通过 |
| 含 AnTT 接口的命令行 | 210 个模块的 630 个构建步骤均通过 |
| Android 编译器重新链接自己的 210 个模块 | 生成的 `rattle.o` 与引导编译器链接的文件逐字节相同 |
| 模块化标准库 | 7 个模块共 21 个接口和对象文件 |
| 三组上游 C 互操作示例 | `libc`、`values`、`wide_results` 经外部链接后在移植期间运行通过 |
| [Sculta-Rattle 几何命令行](https://github.com/ShuaixinHuang/sculta-rattle/tree/e6a02c60fc92f29e0bd5a2696163cb944dbc6f4d) | 直接编译原作者的 `src/main.rt`。10 种操作各取一个样例，顶点有限、面索引有效，OBJ 与 0.18 移植版的对应输出逐字节相同 |

`rattle.o` 的 SHA-256 为 `738f16fd5139c6aa8d096b806bb8de7eab57950586e735b1eaea158ffd937242`。
该比较只针对链接步骤。构建步骤数不代表语言功能覆盖率。

[最小合约检查](../tests/arm64_elf/contract/check.sh)要求 `main` 的返回值等于 7。
在前面的 `prepare` 和宿主链接完成后，从 `rattle/` 执行下列命令。

```sh
bash tests/arm64_elf/contract/check.sh "$RATTLE_WORK/rattle-musl"
```

本次实测通过 AOSP `linker64` 调用 Android 编译器。`logic` 处理 42 个逻辑库，
`theorem`、`typing`、`verdict --mir` 在独立进程中完成。`verdict --mir` 写整程序的验证结果。
`interpret` 读取 `mir` 生成的单模块文件。同一源程序的解释结果和单独用 `--unproved`
编译的 ARM64 可执行文件均返回 7。直接要求 `verdict` 生成已证明的 ARM64 程序被正确拒绝。

### 引导信任边界

本次移植最初使用 [punnerud 发布的 stage1b](https://github.com/punnerud/rattle/releases/tag/stage1b-arm64-macos-2026-12-19)
作为可信起点，其 SHA-256 为 `ed04ae30034c7e63659258f3a38b125de4ca09eb57d2631717e1c19b5360d891`。
开发期间曾使用临时 Mach-O 转换和系统调用适配来获得第一份可运行的 A64 编译器。
当前重建从已能直接生成 ELF 的 Rattle 种子开始，交付的编译器和用户程序均不依赖该转换过程。
从此种子重建和比较字节可以检查构建一致性，不能证明初始种子可信。

## 0.19.1 断点续编

0.19.1 更新构建脚本，继续使用 0.19.0 的种子、编译器与标准库。
恢复策略借鉴了 [Sculta-Rattle 的第 39 次合并](https://github.com/ShuaixinHuang/sculta-rattle/commit/e231cdebe0bac0642107daa95603416359445703)。
这里用 ARM64 已有的种子、模块调度器和系统链接器实现，保留原有 Rattle 编译流程。
默认不打开续编模式。

### 在 ARM64 主机恢复构建

完成上面的 AnTT 安装、`PATH` 设置和种子校验后，从 `rattle/` 执行以下命令。
`RATTLE_SEED` 始终指向可信的**输入**种子，避免指向工作目录内的输出文件。

```sh
export RATTLE_TARGET=aarch64-android
export RATTLE_WORK="$PWD/build/aarch64-android-resume-v1"
export RATTLE_SEED="$SDK/bin/rattle-bootstrap"
export RATTLE_RESUME=1 RATTLE_JOBS=2 RATTLE_JOB_GIB=2
bash bootstrap/arm64-elf.sh all
bash bootstrap/arm64-image.sh musl
```

Android 宿主需要上文的 NDK 目标库。配置 `ANDROID_LIBDIR` 和 `ANDROID_RUNTIME` 后运行
`bash bootstrap/arm64-image.sh android`。两种宿主可共用同一份 `rattle.o` 和 `antt.shims`。

如果命令被中断，保留源码目录、`RATTLE_WORK`、目标和原始种子，用相同命令重试。
`all` 涵盖 `prepare`、`bootstrap`、`compiler`、`library`。也可单独运行其中一步，
例如 `bash bootstrap/arm64-elf.sh library`。单步编译使用 `RATTLE_SEED`。
`all` 和两种宿主构建使用第一阶段产出的引导编译器编译后续模块。
宿主步骤会先恢复或补齐所需的 Rattle 产物，Cargo 负责复用 Rust 的编译缓存。
使用 `RATTLE_RESUME=0` 可按原方式独立运行各步骤。

| 变量 | 行为 |
| --- | --- |
| `RATTLE_JOBS` | 并行任务数上限。未设置时取 `JOBS`，再取当前进程可用 CPU 数 |
| `RATTLE_JOB_GIB` | 每个并行任务的初始内存预算，默认为 4 GiB。源码生成中的 AnTT 限额可用 `ANTT_MEMORY` 单独设置 |
| `RATTLE_PROGRESS_SECONDS` | 报告进度的间隔，默认为 30 秒 |

以上三个变量为 1 到 9999 的十进制整数。启动时读取 `MemAvailable` 和可读的 cgroup v2 余量，
取较小值后预留 1 GiB。调度器依据预算、CPU 和并发上限取最小值，至少保留一个任务。
预算不限制进程实际内存。修改并发数会调整调度，完整模块的内容校验仍然有效。
每轮定期报告三个计数，分别对应 `interface`、`codegen-interface` 和 `object`。
一个模块的接口完成后依赖方就可开始工作。

### 检查点和完整性

- 省略 `RATTLE_WORK` 时，续编目录默认为 `build/<target>-resume-v1`。将它放在可执行、支持原子重命名及文件锁的本地文件系统。
  源码树和工作目录分别持有进程锁。不同目标应使用各自的输出目录。
- `.arm64-resume-v1/<target>/store` 保存已完成步骤。键包括编译器字节、源文件、目标、选项和依赖的两类接口。
  每次复用都会复核相应产物的 SHA-256。链接也核对输入对象的内容及输出文件的校验值。
  中断时未完成的那一步会重跑。
- `snapshots` 下保存独立的完整阶段备份。先写临时目录并校验，再原子重命名。
  恢复时先核对身份、文件清单和所有校验值。若发现损坏，目录会移到 `bad-` 前缀的隔离区，再用有效模块补建。
  运行期间不要同时编辑源码、切换种子或运行其他构建命令写同一工作区。
- NDK 与 musl 的直接 LLD 路径同时检查静态库、链接器和系统启动文件。使用 `ANDROID_CC` 驱动时每次重新执行链接，
  以覆盖驱动可能隐式选择的库。只在可信工作目录使用本地快照，校验值不能代替来源认证。

### 恢复快检和独立重建

```sh
python3 tests/arm64_elf/resume.py "$RATTLE_SEED"
```

上面的快检会在临时目录生成一个返回 7 的 Rattle 程序，检查阶段中断、缓存损坏、输入变化和并发锁。
如需从独立缓存再构建一次完整编译器，使用能在本机直接运行的完整版作为校验编译器。

```sh
export RATTLE_VERIFY_SEED="$RATTLE_WORK/rattle-musl"
bash bootstrap/arm64-elf.sh verify
```

`verify` 使用独立的 `check/store` 和 `check/results`，逐字节比较两份 `rattle.o`、`antt.shims`
与 7 个库的 21 个文件。任何一处不同都返回失败。它不会把校验编译的输出安装到系统中。
这是构建一致性检查，机器码证明的适用范围见下文。

### 0.19.1 实测记录

在 Linux ARM64 开发环境以 `aarch64-android` 为目标，使用 0.19.0 的引导包和完整版编译器。

| 验证 | 结果 |
| --- | --- |
| 中断引导编译再继续 | 58 个模块共 174 步。收到 SIGTERM 前完成 6 步，重启后补完 168 步，已完成步骤无重复 |
| 从独立缓存编译 | 210 个模块执行 630 步，编译器对象、AnTT 接口和 21 个标准库文件与 0.19.0 逐字节一致 |
| 工作目录文件丢失 | 移走 `lib/alloc.rti` 和 Android 宿主，分别从已校验快照恢复，文件内容相同 |
| 生成宿主 | Android 与 Linux musl 版本均与 0.19.0 逐字节一致。Android 通过开发环境的 AOSP 加载器启动 |

移植沿用 ARM64 种子。上游仅适用于 x86-64 的 AnTT 首轮自举和 x86 优化阶段没有移入 ARM64 流程。

## 0.19.2 机器码证明

[独立 AnTT 工程](../compiler/backend/arm64/proofs/README.md)直接从 ELF64 文件取指。
它检查了三个程序的具体启动与退出路径，也在符号输入下证明了取小、加减、栈保护、参数复制、
相对重定位、原子比较交换和 `write` 的寄存器交接。构建脚本保留 0.19.1 的续编机制与原始引导种子。
本版重建了 58 个模块的引导编译器、210 个模块的命令行编译器和 7 个标准库模块。
源码指纹为 `4c492c8f1c6a60a0`。发行包同时提供从本仓库 `antt/` 构建的命令行检查器。
检查器使用原版工作区的 release 配置，启用 `antt-elab/rattle-elf-host` 以识别加载的二进制文件。

新增的 [MIR 语义工程](../compiler/backend/arm64/proofs/refinement) 使用 Rattle 本身的
`Grammar.function`、`Items.function_of` 和 `run_function`。它检查两份验证过的全程序 MIR 中的三个函数，
还有来自标准库和调用程序逐库 MIR 的四个函数。后一组没有整个源码程序的合约证明。
证明更新 `aarch64-v0.19.2-proofs.2` 沿用 0.19.2 SDK。新增两类从 ELF 入口到退出请求的参数化证明。
第一类把任意字节作为退出码。第二类调用 `minimum(x,y)` 后与常量 `k` 比较，按相等与否选择两个字节之一。
`x,y` 可取 0 至 65535，`k` 可取 0 至 4095。机器码结果与 MIR 计算结果一致。
另有定理覆盖任意 64 位常量的半字分解、宽立即数序列和有效逻辑掩码的单指令装入。

在 `rattle/` 中使用本版 SDK 检查真实链接结果。只读检查已有 ELF 的办法见上面的工程说明。

```sh
python3 tests/arm64_elf/machine.py --case all --sdk "$SDK" --report arm64.json
```

参考 [Android 的 arm64-v8a ABI](https://developer.android.com/ndk/guides/abis) 和
[LLVM 的 ShadowCallStack 说明](https://clang.llvm.org/docs/ShadowCallStack.html)，
Android 平台保留寄存器 `x18`。旧编译器生成的启动辅助函数有 49 条指令引用了 `x18` 或 `w18`。
指定 CPU 后，旧工具链单用 `-ffixed-x18` 仍会生成这些引用。
[生成器](../compiler/backend/runtime/arm64_linux/embed.py)显式启用 `+reserve-x18`，
在汇编前检查寄存器，并且只汇编已检查的文本。AnTT 对重新链接的 ELF 再检查一次。
旧文件因包含被禁止的操作数而无法通过本版检查。使用旧种子引导的项目应使用新编译器重新生成目标程序。

从同一个仓库检查其他本版 Rattle 程序的启动 ABI。请将 `APP` 设置为实际应用的路径。

```sh
export ANTT="$SDK/bin/antt"
python3 tests/arm64_elf/machine.py --case startup --elf "$APP" --report startup.json
python3 tests/arm64_elf/machine.py --case boot --elf "$APP" --report boot.json
```

`startup` 检查启动寄存器和返回后的退出约定。`boot` 从符号表独立取得 `main` 的目标，
核对重定位表，并按 [Script](../compiler/backend/arm64/proofs/src/Script.antt) 的单参数、
固定加载地址和六次约定系统调用应答，证明入口到该目标的执行。裸地址可由 `--main-offset` 指定。

0.20.0 的 [Entries.antt](../compiler/backend/arm64/proofs/boot/src/Entries.antt) 先对抽象输入拆出九项重定位条件，
再将结论用于具体 ELF 的每个表项，避免证明策略反复展开文件和启动状态。表项类型、顺序、读写权限与初值检查仍然保留。
可为上面的 `--case boot` 添加 `--negative`，检查篡改跳转或末条重定位类型后是否被拒绝。

本次使用 0.20.0 的 `--unproved -O3 --whole-program --no-fallback` 编译配套 Sculta Rattle 原生建模程序。
两个宿主生成相同的 605,032 字节 ELF，SHA-256 为 `d2c5d0a05898dfca9dbd4606401c313ef883ee1f02cd85f99195c3bb112db0b1`。
AnTT 另行检查了 316 个启动指令位置、从 `0x7d170` 到 `sculta::main` 的 `0x10030` 的 25 次相对重定位和 465 步执行。
两项定向变异均被拒绝。相同证明也通过了下文 835 次重定位的旧程序。启动检查的结论仅适用于指定文件和上述前提，
不能推及优化器、数值转换或几何算法。

第五版证明 `aarch64-v0.19.2-proofs.5` 继续使用同一份 SDK。
在 `rattle/` 中运行下列命令即可重建并检查带全部系统调用入口的增量链接程序。
三次构建采用同一个合约样例。复验包已提供 `elf/syscalls`，可用 `--elf elf/syscalls` 代替 `--sdk "$SDK"`。

```sh
python3 tests/arm64_elf/machine.py --case syscalls --sdk "$SDK" --report calls.json
python3 tests/arm64_elf/machine.py --case adapters --sdk "$SDK" --report adapters.json
python3 tests/arm64_elf/machine.py --case buffers --sdk "$SDK" --report buffers.json
```

### 本次开发环境验证

- 系统调用工程 13 个模块共 102 项声明，适配器内部路径工程 47 个模块共 573 项声明。
  经 Android 版 AnTT 检查，全部 301 个入口共 3,166 个指令位置。248 个直接入口检查到内核请求与条件返回。
  53 个兼容入口核对参数、栈帧和条件返回，也检查 37 个模型号在适配器内的分派。
  其中 18 个参数转换入口、遵守上游命令约束的 15 个 `fcntl` 入口和 15 个有分支的入口已检查到请求或本地返回，并验证条件返回。
  包括 `open`、`openat` 的文件标志、`F_GETFL` 的错误码、事件和文件状态结构转换、时间换算及 `select` 的中断写回。
  [缓冲区工程](../compiler/backend/arm64/proofs/buffers/src/Lib.antt) 的 38 个模块共 280 项声明，覆盖最后 5 个入口。
  它核对三种 `epoll` 等待、`openat2` 的固定与扩展长度，以及 `getdents` 的变长记录转换。
  这三个工程对同一份 ELF 合计拒绝 22 个定向变异。301 是已检查条件路径的运行时入口数，包含别名。
  内核须按约定应答，缓冲区须满足长度、权限和分离条件。异常目录记录至少要能读取长度字段。
  详见[入口定理与前提](../compiler/backend/arm64/proofs/README.md#从运行时符号检查系统调用)。
- Sculta-Rattle 的 `write` 和 `exit_group` 入口共 13 条指令另行通过检查。

- 三份 ELF 分别检查 329、376、1,978 个指令位置。机器码层 56 个模块共 1,145 项声明，
  语义层 19 个模块共 123 项声明。计数包含定义与定理。检查禁用缓存，无外加公理和未填写目标。
  机器码层启用 `nat`，语义层还使用原生 `char`、`string`。首版分别拒绝 29 处 ELF 变异和 2 处 MIR 变异。
  第二版单独检查字节返回、分支、常量、启动路径和平台寄存器的 9 处变异，均被拒绝。
- 返回 255 的合约、MIR 解释、原生执行和两个文件的一致性检查均通过。翻转立即数的一位会使
  `Instance.exact_word` 失败。另对 0 和 128 做了原生执行检查。
- 两个取小再选择的程序通过了源码合约、MIR 解释、机器码证明与原生执行，分别在 312 和 314 步后请求退出，状态码为 42 和 0。
- 在 0.19.2 配套的 Sculta-Rattle `e231cde` ARM64 原生 CLI 入口 `0xa32a0` 检查了 316 个启动指令位置。
  旧 CLI 未通过，新 CLI 通过。替入一条使用 `w18` 的指令也被拒绝。
  `boot` 另外证明从该入口经 835 条相对重定位到 `sculta::main` 的 `0xa0fb0` 共 7,755 步。
  `constants` 核对了启动辅助函数中的两处实际常量装入。上述检查不覆盖建模算法。
- `contract` 与 `minimum` 的源码检查、`verdict --mir` 与 MIR 解释通过。三个真实目标程序在 ARM64 开发环境均返回 7。
  通过 AOSP 加载器运行的 Android 编译器与 Linux musl 编译器生成了相同的 `contract` ELF。
- 第三份 ELF 的 AnTT 路径和独立 Unicorn 2.1.4 模拟都在 10,385 步后到达退出请求。复验无需 Unicorn。
  没有连接用户手机进行测试，也没有证明 Android 内核会按示例应答。

## 证明与限制

上游 AnTT 把自身源码标记和可执行文件的 GNU 构建标识一起写入缓存。
某些 ARM64 用户空间加载器使 `/proc/self/exe` 指向加载器。两个发行包均为静态链接 AnTT 的
宿主，启用 `rattle-elf-host` 后通过 [dl_iterate_phdr](https://man7.org/linux/man-pages/man3/dl_iterate_phdr.3.html)
定位包含当前回调的映像，只读取不可写的 PT_LOAD 内的 PT_NOTE。AnTT 自己解析 GNU 标识。
没有可用标识时沿用进程级隔离，跨进程复用仍会被拒绝。
该选项由 ARM64 宿主构建脚本开启，默认 AnTT 构建不启用它。

- 编译器包含原版解析器、类型检查和证明命令。0.19.2 生成可执行文件的路径仍需 `--unproved`。
  上游程序证明引用 Linux x86-64 语义，不能推出 ARM64 机器码或 Android 系统调用实现的正确性。
- ARM64 ELF 默认使用 baseline。0.20.0 增加了显式启用的整程序 MIR 优化。基于 x86-64 快速编码器的开发构建仍不可用。
  增量链接重新输出整个 ELF。`--image` 的 x86-64 镜像不能用于 ARM64。
- 目标程序在 ARM64 开发环境中运行，Android 版通过 [AOSP 的运行时](https://android.googlesource.com/platform/prebuilts/runtime/+/refs/heads/main/mainline/runtime/apex/)
  的 `linker64` 与 Bionic 验证。该开发环境没有系统生成的 `/linkerconfig/ld.config.txt`，
  直接调用加载器会显示对应警告。没有在用户手机上安装。实际内核页长为 4096 字节。
  尚未在 16 KiB 内核、所有 Android 版本或厂商沙箱下逐项验证。
- 核对过系统调用编号和适配分支的覆盖关系，运行用例覆盖文件状态、目录、管道、
  poll、epoll、时钟、线程、线程局部存储、原子操作和部分 C ABI。尚未对全部系统调用逐个做运行验证。
