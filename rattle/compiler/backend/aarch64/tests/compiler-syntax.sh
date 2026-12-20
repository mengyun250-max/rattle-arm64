#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run in the backend checkout with a compiler index prepared by compiler-index.sh.
set -euo pipefail
cc=$(realpath "${1:?provide path to bin/rattle-native}")
index=$(realpath "${2:?provide path to the compiler index}")
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
grep -qx syntax "$index/crates.txt"
"$cc" --unproved --std --core-index "$index" --extern syntax \
    tests/indexed/compiler_syntax.rt -o "$work/parser"
status=0
timeout 10 "$work/parser" || status=$?
test "$status" = 63
echo 'Upstream lexer, file parser and error handling checked on Linux AArch64'
