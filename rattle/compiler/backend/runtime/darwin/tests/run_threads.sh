#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# Builds threads.c, the shim and the twins of the macOS runtime's routines with clang for arm64, and
# runs their tests. The argument is a directory for the build (by default under $TMPDIR). With
# SANITIZE=1 it builds with AddressSanitizer and UndefinedBehaviorSanitizer instead; then a guard
# fault ends a child with ASan's abort, not SIGBUS.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-${TMPDIR:-/tmp}/rattle-threads-tests}
mkdir -p "$out"

flags=(-arch arm64 -Wall -Werror -O2 -g)
if [ "${SANITIZE:-}" = 1 ]; then
  flags=(-arch arm64 -Wall -Werror -O1 -g -fsanitize=address,undefined -fno-sanitize-recover=undefined
    -DRATTLE_TEST_SANITIZED)
fi
clang "${flags[@]}" -c "$here/../shim.c" -o "$out/shim.o"
clang "${flags[@]}" -Wextra -c "$here/../threads.c" -o "$out/threads.o"
clang -arch arm64 -c "$here/twins.S" -o "$out/twins.o"
clang "${flags[@]}" "$here/test_threads.c" "$out/twins.o" "$out/threads.o" "$out/shim.o" \
  -o "$out/test_threads"
"$out/test_threads"
