#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Tiny MIR-only regression for the layout sharing used by large enum matches.
set -euo pipefail
cc=$(realpath "${1:?provide path to rattle-aarch64}")
seed=$(realpath "${2:?provide path to rattle-a64-seed}")
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
check() {
    printf '%s\n' "$1" > "$work/locals.mir"
    "$cc" --unproved "${opts[@]}" --from-wire "$work/locals.mir" -o "$work/program"
}
bad() {
    if check "$1" >"$work/stdout" 2>"$work/stderr"; then
        echo "accepted invalid local layout or SIMD operands" >&2
        exit 1
    fi
    cmp "$work/saved" "$work/program"
}
for mode in host seed; do
    opts=()
    if [[ $mode == seed ]]; then opts=(--codegen "$seed");fi
    # The second local refers to the first. The return operand uses the second.
    good='1 0 0 8 0 2 8 510 0 2 1 510 1 63 0'
    check "4 0 0 1 $good"
    status=0
    "$work/program" || status=$?
    test "$status" = 63
    cp "$work/program" "$work/saved"
    # Self-reference, a stale slot from the previous function, nested and static types.
    bad '4 0 0 1 1 0 0 8 0 2 8 510 1 2 1 8 63 0'
    bad "4 0 0 2 $good 1 1 0 510 0 0 0 2 1 8 63 0"
    bad '4 0 0 1 1 0 0 8 0 2 8 502 1 510 0 2 1 8 63 0'
    bad "4 0 1 0 510 0 4 1 $good"
    # A valid scalar return does not make a malformed SIMD operation valid.
    # Reject a different array size, vector mask count, lane sign, or scalar mask size.
    main='4 0 0 1 1 0 0 8 0 2 509 16 8'
    ret='2 1 8 63 0'
    bad "$main 502 32 8 14 1 6 0 0 $ret"
    bad "$main 509 32 8 14 0 7 0 1 0 0 0 0 $ret"
    bad "$main 509 16 108 14 0 7 0 0 0 0 0 1 $ret"
    bad "$main 32 14 0 8 0 1 0 0 0 0 $ret"
done
echo 'Both backends resolved earlier local types and rejected four invalid references and four SIMD inputs'
