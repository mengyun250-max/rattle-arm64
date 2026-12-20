#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
cc=$(realpath "${1:?provide path to bin/rattle-native}")
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
"$cc" --unproved --std examples/dyn_error.rt -o "$work/issues"
status=0
timeout 5 "$work/issues" >"$work/out" 2>"$work/err" || status=$?
test "$status" = 1
printf 'stopped at 23 / Stopped(23)\n' | cmp - "$work/out"
printf 'Error: Stopped(17)\n' | cmp - "$work/err"
echo "Boxed error formatting, propagation and Termination passed"
