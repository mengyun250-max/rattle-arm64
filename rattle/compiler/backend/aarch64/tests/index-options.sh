#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Option validation requires no evaluation of the indexed library.
set -euo pipefail
dir=$(realpath "${1:?provide path to the extracted Linux ARM64 bundle}")
driver=${2:-"$dir/libexec/rattle-native"}
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
printf 'old\n' >"$work/saved"
cp "$work/saved" "$work/program"
mkdir -p "$work/new index/src"
printf 'core\nstd\nlimits\n' >"$work/new index/crates.txt"
touch "$work/new index/src/Every.antt" "$work/new index/src/Lib.antt" "$work/new index/antt-project.json"
printf 'invalid\n' >"$work/new index/stage0.native"
reject() {
    local fragment=$1
    shift
    if "$driver" "$dir" --unproved "$@" "$dir/examples/calls.rt" -o "$work/program" \
            >"$work/out" 2>"$work/log"; then
        echo "unexpected acceptance of $*" >&2
        exit 1
    fi
    grep -Fq "$fragment" "$work/log" || { cat "$work/log" >&2; exit 1; }
    cmp "$work/saved" "$work/program"
}
code=0
"$driver" "$dir" --unproved --std --core-index "$work/new index" --emit-wire \
    >"$work/missing" 2>"$work/log" || code=$?
test "$code" = 2
grep -Fq 'usage:' "$work/log"
reject 'usage:' --extern limits
reject 'usage:' --std --core-index relative
reject 'duplicate indexed crate' --std --extern std
reject 'duplicate indexed crate' --std --extern core
reject 'duplicate indexed crate' --std --extern app
reject 'duplicate indexed crate' --std --extern heap --extern heap
reject 'missing indexed crate lim' --std --core-index "$work/new index" --extern lim
reject 'missing indexed crate missing' --stage0-std "$work/cache" --extern missing
reject 'duplicate or reserved crate' --std --extern heap --crate heap=lib.rt
reject 'invalid library table' --std --core-index "$work/new index" --extern limits
if "$driver" "$dir" --unproved --std --core-index "$work/new index" "$dir/examples/calls.rt" \
        -o "$work/new index/src/Every.antt" >"$work/out" 2>"$work/log"; then exit 1;fi
grep -Fq 'distinct regular file' "$work/log"
echo 'Checked index selection, unknown and reserved names, duplicates and output preservation'
