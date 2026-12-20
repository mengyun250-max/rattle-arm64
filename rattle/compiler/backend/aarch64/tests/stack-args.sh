#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Source-to-execution calling convention tests for both instruction selectors.
# Run from the backend directory with a freshly built driver and seed.
set -euo pipefail
cc=${1:?supply path to rattle-aarch64}
seed=${2:?supply path to rattle-a64-seed}
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
runner=()
if [[ $(uname -m) != aarch64 ]]; then runner=(qemu-aarch64); fi

many() {
    local count=$1 i
    printf 'fn many('
    for ((i=0; i<count; i++)); do printf 'n%d: u16, ' "$i"; done
    printf ') -> u8 { if n0 == 1 && n7 == 8 && n8 == 9 && n112 == 113 && n%d == %d { 211 } else { 48 } }\n' "$((count-1))" "$count"
    printf 'fn main() -> u8 { many('
    for ((i=1; i<=count; i++)); do printf '%d, ' "$i"; done
    printf ') }\n'
}
many 256 > "$work/max.rt"
many 257 > "$work/too_many.rt"
for app in examples/stack_args "$work/max" "$work/too_many"; do
    "$cc" --unproved --emit-wire "$app.rt" >"$work/${app##*/}.mir"
done

run() {
    "$cc" --unproved "${options[@]}" --from-wire "$work/$1.mir" -o "$work/image"
}
expect() {
    local code=0
    run "$1"
    timeout 5 "${runner[@]}" "$work/image" || code=$?
    [[ $code == "$2" ]] || { echo "$1 returned $code instead of $2" >&2; exit 1; }
}
for mode in rust rattle; do
    options=()
    if [[ $mode == rattle ]]; then options=(--codegen "$seed"); fi
    expect stack_args 87
    expect max 211
    cp "$work/image" "$work/before"
    if run too_many 2>"$work/error"; then exit 1; fi
    grep -Eq '257 parameters|exit status: 32' "$work/error"
    cmp "$work/before" "$work/image"
    echo "$mode: mixed direct and indirect calls passed, 256 accepted, 257 rejected"
done
