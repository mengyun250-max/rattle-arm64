#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Compare both selectors on one stream, then check two rejected programs.
set -euo pipefail
cc=$(realpath "${1:?provide path to rattle-aarch64}")
seed=$(realpath "${2:?provide path to rattle-a64-seed}")
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
check() {
    local example=$1 expected=$2 code binary
    "$cc" --unproved --emit-wire "examples/$example.rt" > "$work/sample.mir"
    "$cc" --unproved --from-wire "$work/sample.mir" -o "$work/stage0"
    "$seed" < "$work/sample.mir" > "$work/native"
    chmod 700 "$work/native"
    for binary in stage0 native; do
        code=0
        timeout 5 "$work/$binary" || code=$?
        echo "$binary $example returned $code"
        test "$code" = "$expected"
    done
}
check dyn 46
check dyn_mut 80
check dyn_layout 42
check dyn_none 43
cp "$work/stage0" "$work/saved"
sed 's/read(\&b)/read(\&2u8)/' examples/dyn.rt > "$work/missing.rt"
sed 's/x.weight() }/x.items }/' examples/dyn.rt > "$work/field.rt"
for bad in missing field; do
    if "$cc" --unproved "$work/$bad.rt" -o "$work/stage0" 2>"$work/log"; then
        echo "unexpected acceptance of $bad" >&2
        exit 1
    fi
    grep -Fq 'reference front end' "$work/log" || { cat "$work/log"; exit 1; }
    cmp "$work/saved" "$work/stage0"
    echo "rejected $bad and retained output"
done
