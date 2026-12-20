#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# Builds the shim and its C tests with clang for arm64, and runs them. The argument is a
# directory for the build and the tests' files (by default under $TMPDIR).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-${TMPDIR:-/tmp}/rattle-shim-tests}
mkdir -p "$out"

# Every name and number in the runtime's table of system calls, for the coverage test.
sed -nE 's/^ *\("([a-z0-9_]+)", ([0-9]+), [0-9]+\),.*/{"\1", \2},/p' \
  "$here/../../src/calls.rt" > "$out/calls.inc"
test -s "$out/calls.inc"

flags=(-arch arm64 -Wall -Werror -O2 -g)
clang "${flags[@]}" -c "$here/../shim.c" -o "$out/shim.o"
clang "${flags[@]}" -I"$out" "$here/test_shim.c" "$out/shim.o" -o "$out/test_shim"
"$out/test_shim" "$out"
