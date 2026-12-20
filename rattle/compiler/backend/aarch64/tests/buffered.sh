#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# From the backend checkout on Linux AArch64 with a matching --std bundle.
set -euo pipefail
ulimit -c 0
native=$(realpath "${1:?provide path to bin/rattle-native}")
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
"$native" --unproved examples/diverging.rt -o "$work/never"
status=0
timeout 10 "$work/never" || status=$?
test "$status" = 57

"$native" --unproved --std examples/buffered.rt -o "$work/report"
check_output() {
    local expected=$1 status=0
    shift
    timeout 10 "$work/report" "$@" >"$work/out" 2>"$work/err" || status=$?
    test "$status" = "$expected"
    # No trailing newline. The final five bytes require a flush.
    printf 'before\nafter' | cmp - "$work/out"
}
check_output 37
test ! -s "$work/err"
check_output 1 fail
printf 'Error: "broken"\n' | cmp - "$work/err"
check_output 132 fail panic
printf 'panicked: buffered panic\n' | cmp - "$work/err"
echo "Diverging main and std stream handling on success, error and panic checked"
