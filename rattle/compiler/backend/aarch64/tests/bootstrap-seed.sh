#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Linux AArch64. Verify the compiler component using one set of reference MIR.
set -euo pipefail
cc=${1:-${CARGO_TARGET_DIR:-target}/release/rattle-aarch64}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
"$cc" --unproved --emit-wire bootstrap/seed.rt > "$work/seed.mir"
"$cc" --unproved --from-wire "$work/seed.mir" -o "$work/first"
"$cc" --unproved --from-wire "$work/seed.mir" --codegen "$work/first" -o "$work/second"
# The following invocation uses just the Rattle program, with no Rust driver.
"$work/second" < "$work/seed.mir" > "$work/third"
cmp "$work/second" "$work/third"
chmod 700 "$work/third"
echo "Rattle MIR to AArch64 compiler reached a byte-identical fixed point"
"$cc" --unproved --codegen "$work/third" examples/calls.rt -o "$work/calls"
status=0
"$work/calls" || status=$?
test "$status" = 73
"$cc" --unproved --codegen "$work/third" examples/echo.rt -o "$work/echo"
printf 'seed\0round trip\n' > "$work/input"
"$work/echo" < "$work/input" > "$work/actual"
cmp "$work/input" "$work/actual"
echo "Native calls, branches and binary echo passed"
for sample in lanes:83 lanes_compare:84 lanes_select:85 int128:71 enum:48 geometry:54; do
    name=${sample%:*}
    "$cc" --unproved --codegen "$work/third" "examples/$name.rt" -o "$work/$name"
    status=0
    "$work/$name" || status=$?
    test "$status" = "${sample#*:}"
    echo "$sample"
done
# A truncated stream cannot replace a previous executable.
printf '4 0 0 1 1 0 0 8' > "$work/short"
cp "$work/calls" "$work/before"
if "$cc" --unproved --codegen "$work/third" --from-wire "$work/short" \
    -o "$work/calls" 2>"$work/diagnostic"; then
    exit 1
fi
cmp "$work/before" "$work/calls"
grep -q 'native code generator returned' "$work/diagnostic"
echo "Truncated input rejected without overwriting the result"
