# Rattle ARM64 移植包 0.20.0

本包面向 `aarch64-unknown-linux-musl`，默认编译目标为 `aarch64-android`。
移植源码为 [mengyun250-max/rattle-arm64 的 1a74fc53dc9b0c3fc5571b4aacc1f3b817d4e216](https://github.com/mengyun250-max/rattle-arm64/tree/1a74fc53dc9b0c3fc5571b4aacc1f3b817d4e216)。
0.20.0 是移植包版本。源码根目录的 NOTICE 说明了上游及 ARM64 移植来源。

## 选择和解压

- 使用 Android Bionic 终端时，选择 `android-arm64`。系统动态加载器路径为 `/system/bin/linker64`。
- 使用 ARM64 Linux 开发环境时，选择 `linux-arm64`。这个包的工具使用静态 musl。
- 将压缩包解压到当前终端可以执行文件的私有目录。Android 共享存储用来放归档，通常无法直接运行二进制。保留 `bin`、`lib` 和 `share` 的相对位置。

## 本版变化

- ARM64 基线的未证明构建可复用寄存器中的栈局部变量。带证明的构建仍使用原编码路径。
- 新增 `std::io::records::StdoutRecords`。独占标准输出时可逐行写入三个双精度数或三、四个无符号整数。见 `examples/arm64_records/src/main.rt`。落在快速转换范围之外的数字由标准库常规格式化器输出。
- 数字转换适配器的可编辑 C 源码、ARM64 嵌入脚本、测试和限制见源码包 `rattle/docs/ARM64_ELF.md`。使用本接口的应用仍须显式传入 `--unproved`。本接口没有通用机器码证明。

## ARM64 整程序 MIR 优化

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

## 运行带证明的例程

在解压后的 SDK 根目录执行。若终端支持，可先用 `ulimit -s 65536` 增加栈空间。

```sh
export RATTLE_STACK_BYTES=67108864
export RATTLE_ARM64_SDK="$PWD/share/verify"
out="$PWD/out"
mkdir -p "$out"
RATTLE_ARM64_EMIT_CERTIFICATE=1 ./bin/rattle build \
  --target aarch64-android --threads 2 --crate-name arm64_clamp \
  --output "$out/clamp" \
  --antt "Lib.antt=examples/arm64_clamp/proofs/Lib.antt" \
  "arm64_clamp=examples/arm64_clamp/src/main.rt"
./bin/rattle verdict --mir --target aarch64-android --threads 2 \
  --crate-name arm64_clamp --output "$out/clamp.mir" "$out/clamp.typed"
status=0
"$out/clamp" || status=$?
printf 'clamp exit = %s\n' "$status"
test "$status" = 7
```

例程将 12 限制在 3 到 7 之间，预期退出码为 7。驱动输出 `clamp`、`clamp.typed`、`clamp.theorem` 和检查缓存。示例开启了证书输出，`clamp.certificate.antt` 包含程序内容。`verdict --mir` 另存整程序 MIR。默认构建在证明失败时拒绝输出可执行文件。

## 复查函数级证明

如需从 MIR 和 ELF 检查函数的两个嵌套分支，解压同版源码包，保留符号链接。下例延用上一步的 `out`，在 SDK 根目录执行。将 `repo` 设为实际的源码根目录，需有 Python 3 和可用的临时目录。

```sh
repo="$HOME/rattle-arm64-0.20.0-source"
export ANTT="$PWD/bin/antt"
(
  cd "$repo/rattle" || exit 1
  python3 tests/arm64_elf/machine.py --case selector --symbol arm64_clamp::clamp \
    --checked-mir "$out/clamp.mir" --elf "$out/clamp" --report "$out/clamp-report.json"
)
```

## 包内文件和验证范围

- `bin/rattle` 是完整编译器，`bin/rattle-bootstrap` 用于源码自举，`bin/antt` 独立检查证明。标准库有 7 个模块，每个模块的 `.rti`、`.rtc`、`.rto` 和 `.rtb` 应配套使用。
- `share/verify` 包含本版的 42 个逻辑库、8 个机器码验证依赖和匹配的逻辑缓存。不要与其他编译器版本混用。
- 默认验证针对通过检查的闭合程序，采用固定装载模型、六次成功的启动回复和有限的执行步数。独立的函数级检查覆盖选定的 u64 运算和分支，要求栈、传参符合调用约定且 MIR 正常返回。任意 MIR、外部输入、并发程序的完整机器码语义保持仍未证明。编译器自举及部分应用仍使用 `--unproved`。
- 独立的 AnTT 检查依赖原生自然数、字符和字符串扩展。范围详见同版源码中的 `rattle/compiler/backend/arm64/proofs/README.md`。
- `REVISION` 和 `BUILD.txt` 提供版本与构建依据。执行 `sha256sum -c SHA256SUMS` 可核对包内文件。授权信息见 `LICENSE`、`NOTICE`、`licenses` 目录。
