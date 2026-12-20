#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Exercise first-class code addresses in read-only static data. The third
# argument is the optional Rattle ELF linker from the same bundle.
set -euo pipefail
cc=${1:?supply a path to rattle-aarch64}
seed=${2:?supply a path to the matching rattle-a64-seed}
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
runner=()
if [[ $(uname -m) != aarch64 ]]; then runner=(qemu-aarch64); fi
"$cc" --unproved --emit-wire examples/static_fn.rt >"$work/table.mir"
# One function (slot 0), and a code pointer to an absent slot or a
# pointer-sized relocation aimed at a byte.
printf '4 0 1 0 464 6 1 1 1 0 0 8 0 0 2 1 8 1 0\n' >"$work/missing.mir"
printf '4 0 1 0 8 6 0 1 1 0 0 8 0 0 2 1 8 1 0\n' >"$work/short.mir"
test_writer() {
    local status=0 bad
    "$cc" --unproved "$@" --from-wire "$work/table.mir" -o "$work/app"
    timeout 5 "${runner[@]}" "$work/app" || status=$?
    test "$status" = 47
    cp "$work/app" "$work/keep"
    for bad in missing short; do
        if "$cc" --unproved "$@" --from-wire "$work/$bad.mir" -o "$work/app" 2>"$work/error"; then
            echo "unexpected acceptance of $bad" >&2
            exit 1
        fi
        cmp "$work/app" "$work/keep"
    done
}
test_writer
test_writer --codegen "$seed"
if (( $# == 3 )); then test_writer --linker "$3"; fi
echo "Function array, repeated pointer, generic callback and two bad relocations checked"
