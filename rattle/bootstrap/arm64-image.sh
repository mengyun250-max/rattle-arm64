#!/usr/bin/env bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
# Link the hosted Rattle CLI against its original AnTT facade. None of this
# is invoked when compiling ordinary Rattle programs.
set -euo pipefail
case ${RATTLE_RESUME:-0} in
    0) ;;
    1) exec python3 bootstrap/arm64_resume.py "image" "${1:?use android or musl}" ;;
    *) echo "RATTLE_RESUME must be 0 or 1" >&2; exit 2 ;;
esac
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
image=${RATTLE_IMAGE_DIR:-"$work/image"}
export CARGO_TARGET_DIR=${RATTLE_CARGO_TARGET_DIR:-"$work/rust-target"}
phase=${RATTLE_LINK_PREPARE:-0}
# Cargo uses source timestamps. Leave identical inputs in place on a retry.
copy_input() {
    cmp -s "$1" "$2" || cp -L "$1" "$2"
}
build_archive() {
    mkdir -p "$image/staticlib"
    ln -snf "$(realpath ../antt)" "$image/antt"
    ln -snf "$PWD/compiler/antt-facade" "$image/facade"
    awk '{ print } $0 == "[workspace]" { print "members = [\"staticlib\"]" }' \
        bootstrap/image/Cargo.toml > "$image/Cargo.toml"
    copy_input bootstrap/image/allocator.rs "$image/allocator.rs"
    copy_input bootstrap/image/main.rs "$image/main.rs"
    cp -L ../antt/Cargo.lock "$image/"
    # Keep the original allocator and the generated shims. libc provides memory
    # operations. The x86 import table and the x86-only SIMD module are omitted.
    sed -e '/^#!\[no_main\]$/d' -e '/^mod memory;/d' -e '/^#\[link(name =/,+1d' \
        bootstrap/image/main.rs > "$image/image_lib.rs.new"
    copy_input "$image/image_lib.rs.new" "$image/image_lib.rs"
    rm -f "$image/image_lib.rs.new"
    copy_input "$work/antt.shims" "$image/antt.shims"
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
        sed -e 's|path = "antt/|path = "../antt/|' \
            -e 's/^antt-elab = { /antt-elab = { features = ["rattle-elf-host"], /' \
            >> "$image/staticlib/Cargo.toml"

    export CARGO_INCREMENTAL=0 CARGO_BUILD_JOBS=${JOBS:-2}
    export CARGO_PROFILE_RELEASE_LTO=false CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16
    export CARGO_PROFILE_RELEASE_DEBUG=0 CARGO_PROFILE_RELEASE_OPT_LEVEL=2
    export RUSTFLAGS="-C force-frame-pointers=yes -C panic=unwind -C relocation-model=pic"
    (
        cd "$image"
        # Update the local package graph before checking it against the lock.
        cargo metadata --format-version 1 --filter-platform "$triple" >/dev/null
    )
    # The facade may use only the crates pinned by AnTT.
    awk 'NR == FNR { known[$0]; next } /^(source|checksum) / && !($0 in known) { print; bad=1 }
        END { exit bad }' ../antt/Cargo.lock "$image/Cargo.lock"
    (
        cd "$image"
        cargo build --locked --lib --release --target "$triple" -p rattle-image
    )
}
if [[ $phase != 2 ]]; then build_archive; fi
archive="$CARGO_TARGET_DIR/$triple/release/librattle_image.a"
output="$work/rattle-$host"
# Rust ships a native LLD even on hosts for which the NDK has no clang
# executable. Its sysroot and target runtime archives are host-independent.
sysroot=$(rustc --print sysroot)
build=$(rustc -vV | sed -n 's/^host: //p')
lld="$sysroot/lib/rustlib/$build/bin/rust-lld"
# The resume controller asks for the link closure only after Cargo
# successfully finishes. A retry checks it again immediately before linking.
link_inputs() {
    case $phase in
        0) return ;;
        1) sha256sum "$work/rattle.o" "$work/antt.shims" "$archive" "$@" > "$work/$host.link-inputs"
           exit 0 ;;
        2) sha256sum "$work/rattle.o" "$work/antt.shims" "$archive" "$@" | cmp - "$work/$host.link-inputs" ;;
        *) echo "Unknown ARM64 host phase" >&2; exit 2 ;;
    esac
}
if [[ $host == android && -n ${ANDROID_LIBDIR:-} ]]; then
    api=$ANDROID_LIBDIR
    rt=${ANDROID_RUNTIME:?set ANDROID_RUNTIME to NDK lib/clang/21/lib/linux}
    unwind="$rt/aarch64/libunwind.a"
    [[ -f $unwind ]] || unwind="$rt/libunwind.a"
    link_inputs "$lld" "$api"/{crtbegin_dynamic.o,crtend_android.o,libdl.so,liblog.so,libm.so,libc.so} \
        "$unwind" "$rt/libclang_rt.builtins-aarch64-android.a"
    "$lld" -flavor gnu -m aarch64linux -z max-page-size=16384 -z noexecstack \
        --build-id=sha1 --gc-sections --eh-frame-hdr --hash-style=both -z relro -z now \
        -pie --dynamic-linker /system/bin/linker64 -o "$output" "$api/crtbegin_dynamic.o" \
        --strip-all "$work/rattle.o" "$archive" -L"$api" --as-needed -ldl -llog -lm -lc \
        "$unwind" "$rt/libclang_rt.builtins-aarch64-android.a" "$api/crtend_android.o"
elif [[ $host == android ]]; then
    # An Android NDK compiler driver, e.g. aarch64-linux-android28-clang.
    link_inputs "$(command -v "${ANDROID_CC:?set ANDROID_CC to the NDK AArch64 clang driver}")"
    "$ANDROID_CC" -pie -s \
        -Wl,-z,max-page-size=16384,-z,now,-z,relro,-z,noexecstack,--build-id=sha1,--gc-sections,--eh-frame-hdr \
        -o "$output" "$work/rattle.o" "$archive" -Wl,--as-needed -ldl -llog -lm
else
    # rust-std for the musl target contains its C startup, libc and unwinder.
    musl="$sysroot/lib/rustlib/$triple/lib/self-contained"
    link_inputs "$lld" "$musl"/{rcrt1.o,crti.o,crtbeginS.o,libc.a,libunwind.a,crtendS.o,crtn.o}
    "$lld" -flavor gnu -m aarch64elf \
        -z max-page-size=16384 -z noexecstack --strip-all --build-id=sha1 --gc-sections --eh-frame-hdr \
        -pie --no-dynamic-linker -static -Bsymbolic -o "$output" \
        "$musl"/{rcrt1.o,crti.o,crtbeginS.o} "$work/rattle.o" \
        --start-group "$archive" "$musl"/{libc.a,libunwind.a} --end-group \
        "$musl"/{crtendS.o,crtn.o}
fi
sha256sum "$output"
