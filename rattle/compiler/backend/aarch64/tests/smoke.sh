#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run from the backend directory, with the matching antt on PATH.
set -euo pipefail
compiler=${1:-${CARGO_TARGET_DIR:-target}/release/rattle-aarch64}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
runner=()
if [[ $(uname -m) != aarch64 ]]; then
    runner=(qemu-aarch64)
fi

check() {
    local name=$1 want=$2 status=0
    "$compiler" --unproved "examples/$name.rt" -o "$work/$name"
    timeout 5 "${runner[@]}" "$work/$name" > "$work/$name.out" || status=$?
    if [[ $status != "$want" ]]; then
        echo "$name: got $status, expected $want" >&2
        return 1
    fi
    echo "$name: exit $status"
}
check exit 42
check calls 73
check signed 33
check recursive 12
check geometry 54
check stack_args 87
check impl_args 48
check impl_result 102
check point 24
check array 24
check generic 17
printf 'Rattle ARM64\n测试\000\377' > "$work/data"
check echo 0 < "$work/data"
cmp "$work/data" "$work/echo.out"
status=0
timeout 5 "${runner[@]}" "$work/echo" < "$work/data" >&- || status=$?
[[ $status == 2 ]]
echo 'echo: binary round trip and write failure OK'

cp "$work/exit" "$work/good"
printf 'fn main() -> u8 { unknown_name }\n' > "$work/bad.rt"
if "$compiler" --unproved "$work/bad.rt" -o "$work/exit" 2>"$work/error"; then
    echo "accepted an unknown identifier" >&2
    exit 1
fi
grep -q 'Rattle reference front end' "$work/error"
cmp "$work/good" "$work/exit"
echo 'invalid input rejected, previous image preserved'

"$compiler" --unproved --modules --crate scale=examples/multi/scale/lib.rt \
    examples/multi/app/main.rt -o "$work/multi"
status=0
timeout 5 "${runner[@]}" "$work/multi" || status=$?
[[ $status == 28 ]]
echo 'crate and module linking: exit 28'
check bytes 0
printf 'Rattle ARM64\n' | cmp - "$work/bytes.out"
check globals 0
printf 'Rattle\n' | cmp - "$work/globals.out"

"$compiler" --unproved examples/args.rt -o "$work/args"
printf '%s\0' "$work/args" harbor 海港 '' > "$work/expected"
env -i timeout 5 "${runner[@]}" "$work/args" harbor 海港 '' > "$work/got"
cmp "$work/got" "$work/expected"
echo 'argv boundaries: OK'
check plainunit 0
printf 'Test\n' | cmp - "$work/plainunit.out"
check repeat 129
check bulk 22
check rounding 24
check nan 75
check enum 48
check niche 38
check discriminants 19
check pages 49
check atomics 55
check wait 77
check bitops 59
check lanes 83
check lanes_compare 84
check lanes_select 85
check saturated 61
printf 'ABCdefgh' > "$work/scatter"
check iov 65 < "$work/scatter"
printf 'defghABC' | cmp - "$work/iov.out"
check wide 67
check int128 71
