#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Compare both writers in one ARM64 executable, including the fallback
# for unusual doubles. Pass an unpacked Linux or Android ARM64 SDK.
set -euo pipefail
sdk=$(realpath "${1:?supply an unpacked SDK path}")
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
args=()
for item in core os access heap global alloc std; do
    args+=("$item=$sdk/lib/$item.rti")
done
"$sdk/bin/rattle" build --unproved --target aarch64-android --threads 2 \
    --library-crates core,os,access,heap,global,alloc,std --crate-name records \
    --output "$work/rows" "${args[@]}" "records=$here/records/src/main.rt,core,std"
"$work/rows" reference >"$work/slow"
"$work/rows" >"$work/fast"
test -s "$work/fast"
test "$(wc -l <"$work/fast")" -eq 2765
cmp "$work/fast" "$work/slow"
printf 'ARM64 records match Display for all 2765 lines, %s bytes\n' "$(wc -c <"$work/fast")"
