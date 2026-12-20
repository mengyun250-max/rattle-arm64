#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Run from the backend directory on Linux AArch64 with a matching --std bundle.
set -euo pipefail
native=$(realpath "${1:?provide path to bin/rattle-native}")
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
"$native" --unproved --std examples/termination.rt -o "$work/report"
status=0
timeout 10 "$work/report" >"$work/out" 2>"$work/err" || status=$?
test "$status" = 37
test ! -s "$work/out" && test ! -s "$work/err" || exit 1
status=0
timeout 10 "$work/report" fail >"$work/out" 2>"$work/err" || status=$?
test "$status" = 1
test ! -s "$work/out"
printf 'Error: "broken"\n' | cmp - "$work/err"
echo "Result<ExitCode, String> success and error match std::process"
