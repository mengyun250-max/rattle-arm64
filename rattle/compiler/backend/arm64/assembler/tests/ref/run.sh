#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# Builds test.c (ref.c with the UB, overflow, shift and truncation sanitizers), runs its native JIT tests,
# then assembles the golden .s files with clang and diffs otool's words against the reference's, and lists
# the relocations of both. OUT defaults to a temporary folder.
set -euo pipefail
cd "$(dirname "$0")"
out=${OUT:-$(mktemp -d)}
mkdir -p "$out"
clang -std=c11 -O1 -g -Wall -Wno-unused-function \
  -fsanitize=undefined,unsigned-integer-overflow,implicit-conversion -fno-sanitize-recover=all \
  test.c -o "$out/test"
"$out/test" "$out"
status=0
for name in plan far; do
  clang -c -arch arm64 -march=armv8.5-a "$out/$name.s" -o "$out/$name.o"
  otool -t "$out/$name.o" | tail -n +3 | cut -f2- -d' ' | tr ' ' '\n' | grep -v '^$' > "$out/$name.got"
  if cmp -s "$out/$name.expect" "$out/$name.got"; then
    echo "clang $name: $(wc -l < "$out/$name.got") words match"
  else
    echo "clang $name: MISMATCH"
    diff "$out/$name.expect" "$out/$name.got" | head -20
    status=1
  fi
done
echo "relocations, reference:"
sed 's/^/  /' "$out/plan.relocs"
echo "relocations, clang:"
otool -r "$out/plan.o" | tail -n +3 | sed 's/^/  /'
exit $status
