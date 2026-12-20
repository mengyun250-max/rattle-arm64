#!/usr/bin/env bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
# Link the hosted Rattle CLI against its original AnTT facade. None of this
# is invoked when compiling ordinary Rattle programs.
set -euo pipefail
host=${1:?use android or musl}
case $host in
    android) triple=aarch64-linux-android ;;
    musl) triple=aarch64-unknown-linux-musl ;;
    *) echo "Unknown host $host" >&2; exit 2 ;;
esac
work=$(realpath "${RATTLE_WORK:-$PWD/build/${RATTLE_TARGET:-aarch64-android}}")
test -s "$work/rattle.o" && test -s "$work/antt.shims" || {
    echo "Run bootstrap/arm64-elf.sh compiler first" >&2
    exit 1
}
image="$work/image"
mkdir -p "$image/staticlib"
ln -snf "$(realpath ../antt)" "$image/antt"
ln -snf "$PWD/compiler/antt-facade" "$image/facade"
awk '{ print } $0 == "[workspace]" { print "members = [\"staticlib\"]" }' \
    bootstrap/image/Cargo.toml > "$image/Cargo.toml"
cp -L bootstrap/image/{allocator.rs,main.rs} ../antt/Cargo.lock "$image/"
# Keep the original allocator and the generated shims. libc provides memory
# operations. The x86 import table and the x86-only SIMD module are omitted.
sed -e '/^#!\[no_main\]$/d' -e '/^mod memory;/d' -e '/^#\[link(name =/,+1d' \
    bootstrap/image/main.rs > "$image/image_lib.rs"
cp "$work/antt.shims" "$image/antt.shims"
cat > "$image/staticlib/Cargo.toml" <<'TOML'
[package]
name = "rattle-image"
edition = "2024"

[lib]
path = "../image_lib.rs"
crate-type = ["staticlib"]

[dependencies]
antt-facade = { path = ".." }
TOML
sed -n '/^\[dependencies\]/,/^\[/{/^antt-/p;}' bootstrap/image/Cargo.toml |
    sed 's|path = "antt/|path = "../antt/|' >> "$image/staticlib/Cargo.toml"

export CARGO_TARGET_DIR="$work/rust-target"
export CARGO_INCREMENTAL=0 CARGO_BUILD_JOBS=${JOBS:-2}
export CARGO_PROFILE_RELEASE_LTO=false CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
export CARGO_PROFILE_RELEASE_DEBUG=0 CARGO_PROFILE_RELEASE_OPT_LEVEL=2
export RUSTFLAGS="-C force-frame-pointers=yes -C panic=unwind -C relocation-model=pic"
(
    cd "$image"
    cargo build --lib --release --target "$triple" -p rattle-image
)
# The facade may use only the crates pinned by AnTT.
awk 'NR == FNR { known[$0]; next } /^(source|checksum) / && !($0 in known) { print; bad=1 }
    END { exit bad }' ../antt/Cargo.lock "$image/Cargo.lock"
archive="$CARGO_TARGET_DIR/$triple/release/librattle_image.a"
output="$work/rattle-$host"
if [[ $host == android ]]; then
    # An Android NDK compiler driver, e.g. aarch64-linux-android28-clang.
    "${ANDROID_CC:?set ANDROID_CC to the NDK AArch64 clang driver}" -pie -s \
        -Wl,-z,max-page-size=16384,-z,now,-z,relro,-z,noexecstack,--build-id=sha1,--gc-sections,--eh-frame-hdr \
        -o "$output" "$work/rattle.o" "$archive" -Wl,--as-needed -ldl -llog -lm
else
    # rust-std for the musl target contains its C startup, libc and unwinder.
    sysroot=$(rustc --print sysroot)
    build=$(rustc -vV | sed -n 's/^host: //p')
    musl="$sysroot/lib/rustlib/$triple/lib/self-contained"
    "$sysroot/lib/rustlib/$build/bin/rust-lld" -flavor gnu -m aarch64elf \
        -z max-page-size=16384 -z noexecstack --strip-all --build-id=sha1 --gc-sections --eh-frame-hdr \
        -pie --no-dynamic-linker -static -Bsymbolic -o "$output" \
        "$musl"/{rcrt1.o,crti.o,crtbeginS.o} "$work/rattle.o" \
        --start-group "$archive" "$musl"/{libc.a,libunwind.a} --end-group \
        "$musl"/{crtendS.o,crtn.o}
fi
sha256sum "$output"
