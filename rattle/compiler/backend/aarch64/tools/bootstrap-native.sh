#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Build a standalone source compiler from the checkout and upstream AnTT.
set -euo pipefail
if [[ $# -ne 2 || $1 != --unproved || -z $2 ]]; then
    echo "usage: tools/bootstrap-native.sh --unproved NEW_DIRECTORY" >&2
    exit 2
fi
if [[ $(uname -s) != Linux || $(uname -m) != aarch64 ]]; then
    echo "this bootstrap runs the generated Linux AArch64 executables" >&2
    exit 2
fi

out=$(realpath -m -- "$2")
here=$(cd "$(dirname "$0")/.." && pwd -P)
root=$(cd "$here/../../../.." && pwd -P)
export ANTT
ANTT=$(realpath -e "$(command -v "${ANTT:-antt}")")
export CARGO_TARGET_DIR
CARGO_TARGET_DIR=$(realpath -m "${CARGO_TARGET_DIR:-$here/target}")
driver="$CARGO_TARGET_DIR/release/rattle-aarch64"
umask 077
mkdir -- "$out"
cd "$here"
cargo build --locked --release --offline
"$ANTT" check --no-cache frontend/src
"$ANTT" check --no-cache proofs/src

echo '1/3 Bootstrap the MIR compiler'
"$driver" --unproved --emit-wire bootstrap/seed.rt > "$out/seed.mir"
"$driver" --unproved --from-wire "$out/seed.mir" -o "$out/first"
"$out/first" < "$out/seed.mir" > "$out/second"
chmod 700 "$out/second"
"$out/second" < "$out/seed.mir" > "$out/third"
cmp "$out/second" "$out/third"

echo '2/3 Compile the source driver and standalone linker with the Rattle generator'
"$driver" --unproved --codegen "$out/second" bootstrap/driver.rt -o "$out/driver"
"$driver" --unproved --codegen "$out/second" bootstrap/elf.rt -o "$out/elf"
"$driver" --unproved --modules --codegen "$out/second" bootstrap/std/main.rt -o "$out/stage"
mkdir -p "$out/local/bin" "$out/local/libexec"
# AnTT reads the reference sources through this link. Do not put the
# bootstrap Rust driver in the new compiler's directory.
ln -s "$root/rattle" "$out/local/rattle"
ln -s "$ANTT" "$out/local/bin/antt"
ln -s "$out/second" "$out/local/bin/rattle-a64-seed"
ln -s "$out/driver" "$out/local/libexec/rattle-native"
install -m 700 tools/rattle-native.sh "$out/local/bin/rattle-native"

echo '3/3 Regenerate the driver, generator and library tool, then run a multi-crate build'
native="$out/local/bin/rattle-native"
"$native" --unproved bootstrap/driver.rt -o "$out/regenerated-driver"
cmp "$out/driver" "$out/regenerated-driver"
"$out/regenerated-driver" "$out/local" --unproved bootstrap/seed.rt -o "$out/regenerated-seed"
cmp "$out/second" "$out/regenerated-seed"
"$native" --unproved --modules bootstrap/std/main.rt -o "$out/regenerated-stage"
cmp "$out/stage" "$out/regenerated-stage"
"$native" --unproved --modules --crate scale=examples/multi/scale/lib.rt \
    examples/multi/app/main.rt -o "$out/perimeter"
status=0
"$out/perimeter" || status=$?
test "$status" = 28
sha256sum "$out/driver" "$out/second" "$out/elf" "$out/stage"
echo "Bootstrapped trusted-source compiler at $native"
