#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# From the backend checkout. The second input is an unchanged upstream test.
set -euo pipefail
cc=$(realpath "${1:?provide path to bin/rattle-native}")
tmp=$(mktemp -d)
trap 'rm -r -- "$tmp"' EXIT
check() {
    "$cc" --unproved --std "$1" -o "$tmp/test"
    local code=0
    timeout 10 "$tmp/test" || code=$?
    echo "$1 returned $code"
    test "$code" = "$2"
}
check tests/indexed/thread_runtime.rt 44
check ../../../tests/programs/tied/src/main.rt 42
